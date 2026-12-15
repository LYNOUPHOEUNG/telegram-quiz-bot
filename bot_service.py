"""
Telegram Bot Service Layer for Khmer Localization Quiz Bot.
Handles commands, callbacks, interactive quizzes, anti-spam cooldowns,
scoring, topic requests, group support, and background polling management.
"""

import os
import time
import logging
import threading
from collections import OrderedDict
from typing import Dict, Any, Optional, Tuple, List, Set

import telebot
from telebot import types
from telebot.apihelper import ApiTelegramException

from db_service import db
import ai_service

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] (%(name)s) %(message)s"
)
logger = logging.getLogger("bot_service")

# Admin Configuration
ADMIN_TELEGRAM_ID = 1259379225

# Anti-spam cooldown tracking (user_id -> last_timestamp)
_user_cooldowns: Dict[int, float] = {}
COOLDOWN_SECONDS = 3.0

# Per-user Auto-Next Question preference (defaults to True for seamless continuous play)
_user_auto_next: Dict[int, bool] = {}
_auto_next_loaded: bool = False
_auto_next_lock = threading.Lock()


def _ensure_auto_next_loaded() -> None:
    """Lazy-load persisted Auto-Next opt-outs from Settings once per process."""
    global _auto_next_loaded
    if _auto_next_loaded:
        return
    with _auto_next_lock:
        if _auto_next_loaded:
            return
        try:
            raw = db.get_setting("AUTO_NEXT_DISABLED_USERS", "")
            if raw:
                for token in str(raw).split(","):
                    token = token.strip()
                    if token.isdigit():
                        uid = int(token)
                        if uid not in _user_auto_next:
                            _user_auto_next[uid] = False
        except Exception as e:
            logger.debug(f"Could not load AUTO_NEXT_DISABLED_USERS: {e}")
        finally:
            _auto_next_loaded = True


def _persist_auto_next_async() -> None:
    """Persist disabled Auto-Next user IDs to Google Sheets Settings in background."""
    def _worker():
        with _auto_next_lock:
            disabled_ids = [
                str(uid) for uid, enabled in sorted(_user_auto_next.items()) if not enabled
            ]
            serialized = ",".join(disabled_ids)
        try:
            db.set_setting("AUTO_NEXT_DISABLED_USERS", serialized)
        except Exception as e:
            logger.debug(f"Could not persist AUTO_NEXT_DISABLED_USERS: {e}")

    threading.Thread(target=_worker, daemon=True).start()


def is_user_auto_next(user_id: int) -> bool:
    """Return whether Auto-Next Question is enabled for this user (default: True)."""
    _ensure_auto_next_loaded()
    return _user_auto_next.get(user_id, True)


def toggle_user_auto_next(user_id: int, persist: bool = True) -> bool:
    """Toggle Auto-Next Question mode for this user and return the new state."""
    _ensure_auto_next_loaded()
    with _auto_next_lock:
        new_state = not _user_auto_next.get(user_id, True)
        _user_auto_next[user_id] = new_state
    if persist:
        _persist_auto_next_async()
    return new_state


def escape_markdown(text: Any) -> str:
    """Escape Telegram legacy Markdown v1 special characters (_, *, `, [) in dynamic strings."""
    if text is None:
        return ""
    s = str(text).rstrip("\\")
    for ch in ("_", "*", "`", "["):
        s = s.replace(ch, f"\\{ch}")
    return s


def _safe_send_message(bot: telebot.TeleBot, chat_id: Any, text: str, **kwargs):
    """Send a Telegram message, automatically falling back to plain text on Markdown entity errors."""
    try:
        return bot.send_message(chat_id, text, **kwargs)
    except ApiTelegramException as ex:
        if kwargs.get("parse_mode") and ("can't parse entities" in str(ex).lower() or "bad request" in str(ex).lower()):
            fallback_kwargs = {k: v for k, v in kwargs.items() if k != "parse_mode"}
            plain_text = text.replace("\\_", "_").replace("\\*", "*").replace("\\`", "`").replace("\\[", "[")
            return bot.send_message(chat_id, plain_text, **fallback_kwargs)
        raise


def _safe_edit_message_text(bot: telebot.TeleBot, text: str, chat_id: Any, message_id: int, **kwargs):
    """Edit a Telegram message, automatically falling back to plain text on Markdown entity errors."""
    try:
        return bot.edit_message_text(text, chat_id=chat_id, message_id=message_id, **kwargs)
    except ApiTelegramException as ex:
        if "message is not modified" in str(ex).lower():
            return None
        if kwargs.get("parse_mode") and ("can't parse entities" in str(ex).lower() or "bad request" in str(ex).lower()):
            fallback_kwargs = {k: v for k, v in kwargs.items() if k != "parse_mode"}
            plain_text = text.replace("\\_", "_").replace("\\*", "*").replace("\\`", "`").replace("\\[", "[")
            return bot.edit_message_text(plain_text, chat_id=chat_id, message_id=message_id, **fallback_kwargs)
        raise


# Bounded in-memory mapping for active polls: poll_id -> poll metadata dict
MAX_ACTIVE_POLLS = 500
_active_polls: "OrderedDict[str, Any]" = OrderedDict()
_polls_lock = threading.Lock()

# Remember each user's last selected (cat_key, diff_key) to recover gracefully after restarts
_user_last_quiz_prefs: "OrderedDict[int, Tuple[str, str]]" = OrderedDict()


def _register_active_poll(poll_id: str, metadata: Dict[str, Any]) -> None:
    """Store active poll metadata while bounding memory usage to MAX_ACTIVE_POLLS."""
    with _polls_lock:
        _active_polls[poll_id] = metadata
        _active_polls.move_to_end(poll_id)
        while len(_active_polls) > MAX_ACTIVE_POLLS:
            _active_polls.popitem(last=False)


def _record_user_quiz_pref(user_id: int, cat_key: str, diff_key: str) -> None:
    """Remember user's last quiz category and difficulty (bounded to 1000 users)."""
    with _polls_lock:
        _user_last_quiz_prefs[user_id] = (cat_key, diff_key)
        _user_last_quiz_prefs.move_to_end(user_id)
        while len(_user_last_quiz_prefs) > 1000:
            _user_last_quiz_prefs.popitem(last=False)

# High-speed background pre-fetching cache: (user_id, category, difficulty) -> pre-generated quiz
_prefetched_quizzes: Dict[Tuple[int, str, str], Dict[str, Any]] = {}
_prefetch_in_progress: Set[Tuple[int, str, str]] = set()
_prefetch_lock = threading.Lock()


def _prefetch_quiz_background(user_id: int, category_name: str, difficulty_name: str):
    """Silently pre-generate the next quiz in a background thread for near-instant (0.05s) delivery."""
    key = (user_id, category_name, difficulty_name)
    with _prefetch_lock:
        if key in _prefetched_quizzes or key in _prefetch_in_progress:
            return
        _prefetch_in_progress.add(key)

    try:
        quiz = ai_service.generate_quiz(category_name, difficulty_name, user_id=user_id)
        if quiz:
            with _prefetch_lock:
                _prefetched_quizzes[key] = quiz
            logger.info(f"⚡ Pre-fetched next quiz for user {user_id} ({category_name} - {difficulty_name}) ready!")
    except Exception as e:
        logger.debug(f"Prefetch background task error: {e}")
    finally:
        with _prefetch_lock:
            _prefetch_in_progress.discard(key)

# Mapping category keys to display names
CATEGORY_MAP = {
    "era": "🎓 ត្រៀមមន្ត្រីក្រមការ (ភូមិន្ទរដ្ឋបាល)",
    "history": "🗿 ប្រវត្តិសាស្ត្រខ្មែរ",
    "law": "⚖️ ច្បាប់ និងរដ្ឋបាល",
    "geography": "🏛️ ភូមិវិទ្យាកម្ពុជា",
    "literature": "📖 អក្សរសាស្ត្រ និងវប្បធម៌",
    "technology": "💻 វិទ្យាសាស្ត្រ និងបច្ចេកវិទ្យា",
    "asean": "🌏 អាស៊ាន និងពិភពលោក",
    "general": "📚 ចំណេះដឹងទូទៅ",
    "random": "🎲 សំណួរចម្រុះ"
}

# Compatibility aliases
CATEGORY_ALIASES = {
    "⚖️ ច្បាប់": "⚖️ ច្បាប់ និងរដ្ឋបាល",
    "🎲 ចម្រុះ": "🎲 សំណួរចម្រុះ",
    "🎓 ត្រៀមប្រឡងមន្ត្រីក្រមការ": "🎓 ត្រៀមមន្ត្រីក្រមការ (ភូមិន្ទរដ្ឋបាល)"
}

REVERSE_CATEGORY_MAP = {v: k for k, v in CATEGORY_MAP.items()}

DIFFICULTY_MAP = {
    "easy": "🟢 ងាយ",
    "medium": "🟡 មធ្យម",
    "hard": "🔴 ពិបាក"
}


def check_and_set_cooldown(user_id: int) -> Tuple[bool, int]:
    """
    Enforce 3-second cooldown per user.
    Returns (is_allowed, remaining_seconds).
    """
    now = time.time()
    if len(_user_cooldowns) > 1000:
        cutoff = now - 60.0
        stale = [uid for uid, ts in list(_user_cooldowns.items()) if ts < cutoff]
        for uid in stale:
            _user_cooldowns.pop(uid, None)

    last = _user_cooldowns.get(user_id, 0.0)
    elapsed = now - last
    if elapsed < COOLDOWN_SECONDS:
        remaining = int(COOLDOWN_SECONDS - elapsed) + 1
        return False, remaining
    _user_cooldowns[user_id] = now
    return True, 0


def create_main_menu_keyboard() -> types.InlineKeyboardMarkup:
    """Create the culturally localized Khmer main home keyboard."""
    markup = types.InlineKeyboardMarkup(row_width=2)
    btn_start = types.InlineKeyboardButton("🎯 ចាប់ផ្ដើមតេស្តសមត្ថភាព", callback_data="btn:start_quiz")
    btn_rank = types.InlineKeyboardButton("🏆 តារាងពិន្ទុកំពូល", callback_data="btn:rank")
    btn_prof = types.InlineKeyboardButton("👤 ប្រវត្តិរូប & មេដាយ", callback_data="btn:profile")
    btn_help = types.InlineKeyboardButton("💡 របៀបលេង", callback_data="btn:help")
    btn_req = types.InlineKeyboardButton("🙏 ស្នើសុំប្រធានបទថ្មី", callback_data="btn:request")

    markup.add(btn_start)
    markup.add(btn_rank, btn_prof)
    markup.add(btn_help, btn_req)
    return markup


def create_category_keyboard() -> types.InlineKeyboardMarkup:
    """Create category selection keyboard with 9 rich Khmer categories including ERA Kromka."""
    markup = types.InlineKeyboardMarkup(row_width=2)
    btn_era = types.InlineKeyboardButton("🎓 ត្រៀមមន្ត្រីក្រមការ (ភូមិន្ទរដ្ឋបាល)", callback_data="cat:era")
    btn_hist = types.InlineKeyboardButton("🗿 ប្រវត្តិសាស្ត្រខ្មែរ", callback_data="cat:history")
    btn_law = types.InlineKeyboardButton("⚖️ ច្បាប់ & រដ្ឋបាល", callback_data="cat:law")
    
    btn_geo = types.InlineKeyboardButton("🏛️ ភូមិវិទ្យាកម្ពុជា", callback_data="cat:geography")
    btn_lit = types.InlineKeyboardButton("📖 អក្សរសាស្ត្រ & វប្បធម៌", callback_data="cat:literature")
    
    btn_tech = types.InlineKeyboardButton("💻 វិទ្យាសាស្ត្រ & AI", callback_data="cat:technology")
    btn_asean = types.InlineKeyboardButton("🌏 អាស៊ាន & ពិភពលោក", callback_data="cat:asean")
    
    btn_gen = types.InlineKeyboardButton("📚 ចំណេះដឹងទូទៅ", callback_data="cat:general")
    btn_rand = types.InlineKeyboardButton("🎲 សំណួរចម្រុះ", callback_data="cat:random")
    
    btn_back = types.InlineKeyboardButton("🏠 ត្រឡប់ទៅម៉ឺនុយដើម", callback_data="btn:home")

    markup.add(btn_era)
    markup.add(btn_hist, btn_law)
    markup.add(btn_geo, btn_lit)
    markup.add(btn_tech, btn_asean)
    markup.add(btn_gen, btn_rand)
    markup.add(btn_back)
    return markup


# Backward compatibility alias
create_main_keyboard = create_main_menu_keyboard


def create_difficulty_keyboard(cat_key: str) -> types.InlineKeyboardMarkup:
    """Create difficulty selection keyboard for the chosen category."""
    markup = types.InlineKeyboardMarkup(row_width=3)
    btn_easy = types.InlineKeyboardButton("🟢 ងាយ", callback_data=f"diff:{cat_key}:easy")
    btn_med = types.InlineKeyboardButton("🟡 មធ្យម", callback_data=f"diff:{cat_key}:medium")
    btn_hard = types.InlineKeyboardButton("🔴 ពិបាក", callback_data=f"diff:{cat_key}:hard")
    btn_back = types.InlineKeyboardButton("🏠 ត្រឡប់ទៅម៉ឺនុយដើម", callback_data="btn:home")

    markup.add(btn_easy, btn_med, btn_hard)
    markup.add(btn_back)
    return markup


def create_navigation_keyboard(cat_key: str, diff_key: str, user_id: Optional[int] = None) -> types.InlineKeyboardMarkup:
    """Create follow-up keyboard after sending a quiz with direct topic switching and Auto toggle."""
    markup = types.InlineKeyboardMarkup(row_width=2)
    btn_next = types.InlineKeyboardButton("▶️ សំណួរបន្ទាប់ (Next Question)", callback_data=f"diff:{cat_key}:{diff_key}")
    auto_on = is_user_auto_next(user_id) if user_id else True
    auto_label = "⏸️ បិទ Auto" if auto_on else "▶️ បើក Auto"
    btn_auto = types.InlineKeyboardButton(auto_label, callback_data=f"toggle:auto:{cat_key}:{diff_key}")
    btn_change_topic = types.InlineKeyboardButton("🎯 ប្តូរប្រធានបទ", callback_data="btn:start_quiz")
    btn_home = types.InlineKeyboardButton("🏠 ត្រឡប់ទៅម៉ឺនុយដើម", callback_data="btn:home")
    markup.add(btn_next, btn_auto)
    markup.add(btn_change_topic, btn_home)
    return markup


def create_poll_action_keyboard(
    cat_key: str,
    diff_key: str,
    user_id: int,
    score: Optional[int] = None
) -> types.InlineKeyboardMarkup:
    """Create compact inline action controls directly underneath each Quiz Poll."""
    markup = types.InlineKeyboardMarkup(row_width=2)
    auto_on = is_user_auto_next(user_id)
    auto_label = "⏸️ បិទ Auto" if auto_on else "▶️ បើក Auto"
    btn_auto = types.InlineKeyboardButton(auto_label, callback_data=f"toggle:auto:{cat_key}:{diff_key}")
    btn_next = types.InlineKeyboardButton("▶️ សំណួរបន្ទាប់", callback_data=f"diff:{cat_key}:{diff_key}")
    btn_change_topic = types.InlineKeyboardButton("🎯 ប្តូរប្រធានបទ", callback_data="btn:start_quiz")
    btn_home = types.InlineKeyboardButton("🏠 ម៉ឺនុយដើម", callback_data="btn:home")

    markup.add(btn_auto, btn_next)
    if score is not None:
        btn_score = types.InlineKeyboardButton(f"⭐ ពិន្ទុ៖ {score}", callback_data="btn:profile")
        markup.add(btn_score, btn_change_topic, btn_home)
    else:
        markup.add(btn_change_topic, btn_home)
    return markup


def build_leaderboard_text(user_id: Optional[int] = None) -> str:
    """Format an inspiring, polite Khmer announcement highlighting Top players."""
    top_users = db.get_top_leaderboard(limit=5)
    
    text = "🏆 *តារាងពិន្ទុ និងចំណាត់ថ្នាក់កំពូល (Top 5 Leaderboard)*\n"
    text += "──────────────────────────────\n"

    if not top_users:
        text += "មិនទាន់មានទិន្នន័យអ្នកលេងនៅឡើយទេ! សូមក្លាយជាអ្នកលេងដំបូងគេ! 🎉\n"
    else:
        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        for u in top_users:
            rank = u["Rank"]
            medal = medals.get(rank, f"{rank}.")
            raw_name = u["Full_Name"] or u["Username"] or f"User_{str(u['User_ID'])[:4]}"
            name = escape_markdown(raw_name)
            played = u["Total_Played"]
            score = u["Score"]
            text += f"{medal} *{name}* — {score} ពិន្ទុ (ឆ្លើយ {played} ដង)\n"

    text += "──────────────────────────────\n"

    # User personal stats if user_id is provided
    if user_id:
        rank, played, score = db.get_user_rank_and_stats(user_id)
        rank_display = f"លេខ {rank}" if rank else "មិនទាន់មាន"
        text += f"👤 *ព័ត៌មានផ្ទាល់ខ្លួនរបស់អ្នក៖*\n"
        text += f"🏅 ចំណាត់ថ្នាក់: *{rank_display}*\n"
        text += f"🎯 សរុបសំណួរដែលបានលេង: *{played}* ដង\n"
        text += f"⭐ ពិន្ទុសរុប: *{score}* ពិន្ទុ\n\n"

    text += "សូមបន្តខិតខំប្រឹងប្រែងដើម្បីឈានទៅកាន់កំពូលតារាង! 🙏💪"
    return text


class TelegramBotManager:
    """Manages the TeleBot instance, background polling thread, and handlers."""

    def __init__(self):
        self.bot: Optional[telebot.TeleBot] = None
        self.polling_thread: Optional[threading.Thread] = None
        self._is_running = False
        self.current_token: Optional[str] = None
        self.last_error: Optional[str] = None
        self.lock = threading.Lock()

    @property
    def is_running(self) -> bool:
        """Dynamically verify if the polling thread is actually running and alive."""
        return bool(self._is_running and self.polling_thread and self.polling_thread.is_alive())

    @is_running.setter
    def is_running(self, val: bool):
        self._is_running = bool(val)

    def get_token(self) -> str:
        """Fetch Telegram token from database Settings or environment."""
        token = db.get_setting("TELEGRAM_BOT_TOKEN", "").strip()
        if not token:
            token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        return token

    def setup_handlers(self, bot: telebot.TeleBot):
        # Register native Telegram bot commands for interactive menu
        try:
            bot.set_my_commands([
                types.BotCommand("start", "🏠 ម៉ឺនុយដើម & ព័ត៌មានផ្ទាល់ខ្លួន"),
                types.BotCommand("quiz", "🎯 ចាប់ផ្តើមធ្វើតេស្តសំណួរភ្លាមៗ"),
                types.BotCommand("topics", "📂 មើលបញ្ជីប្រធានបទទាំង ៩ (រួមទាំងភូមិន្ទរដ្ឋបាល)"),
                types.BotCommand("auto", "⚡ បើក/បិទ មុខងារបន្តសំណួរស្វ័យប្រវត្តិ (Auto Next)"),
                types.BotCommand("rank", "🏆 តារាងពិន្ទុកំពូល Top 5"),
                types.BotCommand("profile", "👤 ប្រវត្តិរូប និងមេដាយកិត្តិយស"),
                types.BotCommand("help", "💡 របៀបលេង និងច្បាប់នៃការតេស្ត"),
            ])
        except Exception as e:
            logger.debug(f"Could not register Telegram bot commands: {e}")

        """Register all message, command, callback, and poll handlers."""

        help_text_shared = (
            "💡 *របៀបលេង និងច្បាប់នៃការតេស្តសមត្ថភាព (Rules & Guide)*\n"
            "──────────────────────────────\n"
            "១. *ការជ្រើសរើសវិញ្ញាសា៖* មាន ៩ ប្រធានបទសំខាន់ៗ (រួមទាំងវិញ្ញាសា *🎓 ត្រៀមមន្ត្រីក្រមការ ភូមិន្ទរដ្ឋបាល*) ជាមួយ ៣ កម្រិត (🟢 ងាយ, 🟡 មធ្យម, 🔴 ពិបាក)។\n"
            "២. *ប្រព័ន្ធពិន្ទុ៖*\n"
            "   • ឆ្លើយត្រឹមត្រូវ៖ ទទួលបាន *+១០ ពិន្ទុ* 👏\n"
            "   • ឆ្លើយមិនត្រឹមត្រូវ៖ *+០ ពិន្ទុ* (មិនមានការដកពិន្ទុឡើយ) ❌\n"
            "៣. *មុខងារ Auto សំណួរបន្ទាប់៖* ពេលអ្នកឆ្លើយរួច Bot នឹងបញ្ជូនសំណួរបន្ទាប់ដោយស្វ័យប្រវត្តិ (អាចចុចប៊ូតុង *⏸️ បិទ Auto* ឬវាយ `/auto` ដើម្បីបើក/បិទបាន)។\n"
            "៤. *ការប្រកួតចំណាត់ថ្នាក់៖* ពិន្ទុរបស់អ្នកនឹងត្រូវបូកបញ្ចូលស្វ័យប្រវត្តិក្នុង *តារាងពិន្ទុកំពូល Top 5*។\n"
            "──────────────────────────────\n"
            "សូមជូនពរឱ្យអ្នកទទួលបានចំណេះដឹងថ្មីៗ និងឈានទៅកាន់កំពូលតារាង! 🙏💪"
        )

        def _send_quiz_poll_to_chat(
            target_chat_id: int,
            target_user_id: int,
            cat_key: str,
            diff_key: str,
            score: Optional[int] = None
        ):
            """Deliver a quiz poll cleanly (using prefetch when ready) and warm up the next one."""
            category_name = CATEGORY_MAP.get(cat_key, "🎲 សំណួរចម្រុះ")
            difficulty_name = DIFFICULTY_MAP.get(diff_key, "🟡 មធ្យម")
            _record_user_quiz_pref(target_user_id, cat_key, diff_key)
            prefetch_key = (target_user_id, category_name, difficulty_name)

            prefetched_quiz = None
            with _prefetch_lock:
                prefetched_quiz = _prefetched_quizzes.pop(prefetch_key, None)

            # If a background prefetch is already nearly finished, wait briefly instead of firing a duplicate AI call
            if not prefetched_quiz:
                with _prefetch_lock:
                    in_progress = prefetch_key in _prefetch_in_progress
                if in_progress:
                    for _ in range(25):
                        time.sleep(0.1)
                        with _prefetch_lock:
                            prefetched_quiz = _prefetched_quizzes.pop(prefetch_key, None)
                            still_running = prefetch_key in _prefetch_in_progress
                        if prefetched_quiz or not still_running:
                            break

            if prefetched_quiz:
                logger.info(f"⚡ Delivering pre-fetched quiz instantly to user {target_user_id}!")
                quiz_data = prefetched_quiz
            else:
                loading_msg = None
                try:
                    loading_msg = bot.send_message(
                        target_chat_id,
                        "⏳ សូមរង់ចាំបន្តិចណា ខ្ញុំកំពុងរៀបចំសំណួរពិសេសជូន... 🙏"
                    )
                except Exception:
                    pass

                quiz_data = ai_service.generate_quiz(category_name, difficulty_name, user_id=target_user_id)

                if loading_msg:
                    try:
                        bot.delete_message(target_chat_id, loading_msg.message_id)
                    except Exception as e:
                        logger.debug(f"Could not delete loading message: {e}")

            quiz_data = ai_service.sanitize_quiz_data(quiz_data)
            action_kb = create_poll_action_keyboard(cat_key, diff_key, target_user_id, score=score)
            try:
                poll_msg = bot.send_poll(
                    chat_id=target_chat_id,
                    question=quiz_data["question"],
                    options=quiz_data["options"],
                    type="quiz",
                    correct_option_id=quiz_data["correct_option_id"],
                    explanation=quiz_data["explanation"],
                    is_anonymous=False,
                    reply_markup=action_kb
                )

                _register_active_poll(
                    poll_msg.poll.id,
                    {
                        "correct_option_id": quiz_data["correct_option_id"],
                        "options": quiz_data["options"],
                        "question": quiz_data["question"],
                        "explanation": quiz_data["explanation"],
                        "cat_key": cat_key,
                        "diff_key": diff_key,
                        "chat_id": target_chat_id,
                        "auto_sent": False
                    }
                )

                # Silently pre-generate the NEXT question while user answers this poll
                threading.Thread(
                    target=_prefetch_quiz_background,
                    args=(target_user_id, category_name, difficulty_name),
                    daemon=True
                ).start()

            except ApiTelegramException as ex:
                logger.error(f"Telegram API Error sending poll: {ex}")
                try:
                    bot.send_message(
                        target_chat_id,
                        "សូមអភ័យទោស ប្រព័ន្ធមានបញ្ហាក្នុងការផ្ញើសំណួរមួយនេះ។ សូមសាកល្បងម្តងទៀត! 🙏",
                        reply_markup=create_main_keyboard()
                    )
                except Exception:
                    pass

        # ------------------------------------------------------
        # /start Command
        # ------------------------------------------------------
        @bot.message_handler(commands=["start"])
        def handle_start(message: types.Message):
            user = message.from_user
            full_name = f"{user.first_name or ''} {user.last_name or ''}".strip() or "មិត្តអ្នកលេង"
            username = user.username or ""

            # Register user in Google Sheets without duplicates
            db.register_user(user.id, username, full_name)
            safe_full_name = escape_markdown(full_name)

            rank, played, score = db.get_user_rank_and_stats(user.id)
            rank_display = f"លេខ {rank}" if rank else "មិនទាន់មាន"

            welcome_msg = (
                f"សួស្ដីបាទ/ចាស *{safe_full_name}* 🙏🇰🇭\n"
                f"សូមស្វាគមន៍មកកាន់ *ប្រព័ន្ធតេស្តសមត្ថភាព និងត្រៀមប្រឡងមន្ត្រីរាជការ*! ✨\n"
                f"──────────────────────────────\n"
                f"👤 *ព័ត៌មានផ្ទាល់ខ្លួនរបស់អ្នក៖*\n"
                f"⭐ ពិន្ទុសរុប៖ *{score}* ពិន្ទុ  |  🎯 ឆ្លើយបាន៖ *{played}* ដង\n"
                f"🏅 ចំណាត់ថ្នាក់៖ *{rank_display}*\n"
                f"──────────────────────────────\n"
                f"💡 សូមចុច *'🎯 ចាប់ផ្ដើមតេស្តសមត្ថភាព'* ដើម្បីជ្រើសរើសវិញ្ញាសាទាំង ៩ ប្រធានបទ (រួមទាំង *🎓 ត្រៀមមន្ត្រីក្រមការ*)៖"
            )
            _safe_send_message(
                bot,
                message.chat.id,
                welcome_msg,
                reply_markup=create_main_menu_keyboard(),
                parse_mode="Markdown"
            )

        # ------------------------------------------------------
        # /rank & /leaderboard Commands
        # ------------------------------------------------------
        @bot.message_handler(commands=["rank", "leaderboard"])
        def handle_rank_command(message: types.Message):
            leaderboard_text = build_leaderboard_text(message.from_user.id)
            _safe_send_message(
                bot,
                message.chat.id,
                leaderboard_text,
                reply_markup=types.InlineKeyboardMarkup().add(
                    types.InlineKeyboardButton("🏠 ត្រឡប់ទៅម៉ឺនុយដើម", callback_data="btn:home")
                ),
                parse_mode="Markdown"
            )

        # ------------------------------------------------------
        # /profile & /me Commands
        # ------------------------------------------------------
        @bot.message_handler(commands=["profile", "me"])
        def handle_profile_command(message: types.Message):
            user = message.from_user
            prof = db.get_user_profile(user.id)
            rank_str = f"លេខ {prof['rank']}" if prof["rank"] else "មិនទាន់មានចំណាត់ថ្នាក់"
            safe_name = escape_markdown(prof["full_name"])
            safe_badge = escape_markdown(prof["badge"])
            safe_joined = escape_markdown(prof["date_joined"])

            profile_text = (
                f"👤 *ព័ត៌មានប្រវត្តិរូបផ្ទាល់ខ្លួន (User Profile)*\n"
                f"──────────────────────────────\n"
                f"📛 ឈ្មោះ: *{safe_name}*\n"
                f"🎖️ មេដាយកិត្តិយស: *{safe_badge}*\n"
                f"🏅 ចំណាត់ថ្នាក់បច្ចុប្បន្ន: *{rank_str}*\n"
                f"🎯 ចំនួនឆ្លើយសរុប: *{prof['total_played']}* ដង\n"
                f"✅ ឆ្លើយត្រូវប្រមាណ: *{prof['correct_count']}* ដង ({prof['accuracy']}%)\n"
                f"⭐ ពិន្ទុសរុប: *{prof['score']}* ពិន្ទុ\n"
                f"📅 ចូលរួមតាំងពី: {safe_joined}\n"
                f"──────────────────────────────\n"
                f"សូមបន្តសាកល្បងចំណេះដឹងរបស់អ្នកជារៀងរាល់ថ្ងៃ! 🙏✨"
            )
            _safe_send_message(
                bot,
                message.chat.id,
                profile_text,
                reply_markup=types.InlineKeyboardMarkup().add(
                    types.InlineKeyboardButton("🏠 ត្រឡប់ទៅម៉ឺនុយដើម", callback_data="btn:home")
                ),
                parse_mode="Markdown"
            )

        # ------------------------------------------------------
        # /quiz Command (Group Chat & Private Support)
        # ------------------------------------------------------
        @bot.message_handler(commands=["quiz"])
        def handle_quiz_command(message: types.Message):
            user = message.from_user
            full_name = f"{user.first_name or ''} {user.last_name or ''}".strip()
            db.register_user(user.id, user.username or "", full_name)

            prompt_msg = "🎯 សូមជ្រើសរើសប្រធានបទដែលអ្នកចង់សាកល្បងសមត្ថភាពខាងក្រោម៖ 🙏"
            bot.send_message(
                message.chat.id,
                prompt_msg,
                reply_markup=create_category_keyboard()
            )

        # ------------------------------------------------------
        # /request Command
        # ------------------------------------------------------
        @bot.message_handler(commands=["request"])
        def handle_request_command(message: types.Message):
            cancel_kb = types.InlineKeyboardMarkup().add(
                types.InlineKeyboardButton("❌ បោះបង់ (Cancel)", callback_data="btn:cancel_request")
            )
            msg = bot.send_message(
                message.chat.id,
                "🙏 សូមមេត្តាវាយបញ្ចូលប្រធានបទ ឬចំណេះដឹងដែលអ្នកចង់ឱ្យមាននៅក្នុងកម្រងសំណួរនេះ៖\n"
                "(ឧទាហរណ៍៖ ប្រវត្តិប្រាសាទបាយ័ន, ច្បាប់ពន្ធដារ, ឬរូបវិទ្យា)",
                reply_markup=cancel_kb
            )
            bot.register_next_step_handler(msg, process_topic_request)

        # ------------------------------------------------------
        # /help Command
        # ------------------------------------------------------
        @bot.message_handler(commands=["help"])
        def handle_help_command(message: types.Message):
            bot.send_message(
                message.chat.id,
                help_text_shared,
                reply_markup=types.InlineKeyboardMarkup().add(
                    types.InlineKeyboardButton("🎯 ចាប់ផ្ដើមតេស្តសមត្ថភាព", callback_data="btn:start_quiz"),
                    types.InlineKeyboardButton("🏠 ម៉ឺនុយដើម", callback_data="btn:home")
                ),
                parse_mode="Markdown"
            )

        # ------------------------------------------------------
        # /topics & /categories Commands
        # ------------------------------------------------------
        @bot.message_handler(commands=["topics", "categories"])
        def handle_topics_command(message: types.Message):
            prompt_msg = "📂 *បញ្ជីប្រធានបទទាំង ៩ នៃកម្រងសំណួរ៖*\nសូមជ្រើសរើសប្រធានបទដែលអ្នកចង់សាកល្បងសមត្ថភាព៖ 🎯"
            bot.send_message(
                message.chat.id,
                prompt_msg,
                reply_markup=create_category_keyboard(),
                parse_mode="Markdown"
            )

        # ------------------------------------------------------
        # /auto Command (Toggle Auto Next Question)
        # ------------------------------------------------------
        @bot.message_handler(commands=["auto"])
        def handle_auto_command(message: types.Message):
            new_state = toggle_user_auto_next(message.from_user.id)
            if new_state:
                msg_text = "⚡ *បានបើកមុខងារ Auto សំណួរបន្ទាប់!* ✅\nពេលអ្នកឆ្លើយរួច Bot នឹងផ្ញើសំណួរបន្ទាប់ជូនដោយស្វ័យប្រវត្តិ។"
            else:
                msg_text = "⏸️ *បានបិទមុខងារ Auto សំណួរបន្ទាប់!* 🛑\nអ្នកអាចចុចប៊ូតុង '▶️ សំណួរបន្ទាប់' ដោយខ្លួនឯង ឬវាយ `/auto` ដើម្បីបើកវិញ។"
            bot.send_message(
                message.chat.id,
                msg_text,
                reply_markup=types.InlineKeyboardMarkup().add(
                    types.InlineKeyboardButton("🎯 ចាប់ផ្ដើមតេស្តសមត្ថភាព", callback_data="btn:start_quiz"),
                    types.InlineKeyboardButton("🏠 ម៉ឺនុយដើម", callback_data="btn:home")
                ),
                parse_mode="Markdown"
            )

        # ------------------------------------------------------
        # Callback Queries Handler
        # ------------------------------------------------------
        @bot.callback_query_handler(func=lambda call: True)
        def handle_callback_query(call: types.CallbackQuery):
            data = call.data
            chat_id = call.message.chat.id
            user_id = call.from_user.id
            message_id = call.message.message_id

            # Clear any pending next-step handler (such as /request) when user clicks any inline button
            try:
                bot.clear_step_handler_by_chat_id(chat_id)
            except Exception:
                pass

            if data == "btn:cancel_request":
                bot.answer_callback_query(call.id, "បានបោះបង់ការស្នើសុំប្រធានបទ។")
                home_msg = (
                    "🏠 *ម៉ឺនុយដើម (Main Menu)*\n\n"
                    "💡 សូមចុច *'🎯 ចាប់ផ្ដើមតេស្ដសមត្ថភាព'* ដើម្បីចាប់ផ្តើមលេង ឬពិនិត្យមើលពិន្ទុរបស់អ្នក៖ 🙏"
                )
                try:
                    _safe_edit_message_text(
                        bot,
                        home_msg,
                        chat_id=chat_id,
                        message_id=message_id,
                        reply_markup=create_main_menu_keyboard(),
                        parse_mode="Markdown"
                    )
                except Exception:
                    _safe_send_message(
                        bot,
                        chat_id,
                        home_msg,
                        reply_markup=create_main_menu_keyboard(),
                        parse_mode="Markdown"
                    )
                return

            # Toggle Auto Next Question directly from any Poll or feedback message
            if data.startswith("toggle:auto:"):
                parts = data.split(":")
                t_cat_key = parts[2] if len(parts) > 2 else "era"
                t_diff_key = parts[3] if len(parts) > 3 else "medium"
                new_state = toggle_user_auto_next(user_id)
                toast = "✅ បានបើក Auto សំណួរបន្ទាប់!" if new_state else "⏸️ បានបិទ Auto សំណួរបន្ទាប់!"
                bot.answer_callback_query(call.id, toast)
                try:
                    is_poll_msg = bool(getattr(call.message, "poll", None))
                    updated_kb = (
                        create_poll_action_keyboard(t_cat_key, t_diff_key, user_id)
                        if is_poll_msg
                        else create_navigation_keyboard(t_cat_key, t_diff_key, user_id)
                    )
                    bot.edit_message_reply_markup(
                        chat_id=chat_id,
                        message_id=message_id,
                        reply_markup=updated_kb
                    )
                except Exception as e:
                    logger.debug(f"Could not update toggle keyboard markup: {e}")
                return

            # Cooldown check for requesting quiz
            if data.startswith("diff:"):
                allowed, remaining = check_and_set_cooldown(user_id)
                if not allowed:
                    bot.answer_callback_query(
                        call.id,
                        f"🙏 សូមមេត្តារង់ចាំ {remaining} វិនាទីសិន មុននឹងស្នើសុំសំណួរបន្តទៀតបាទ/ចាស!",
                        show_alert=True
                    )
                    return

            bot.answer_callback_query(call.id)

            # 0. Start Quiz -> Show Category Keyboard
            if data == "btn:start_quiz":
                cat_prompt = "🎯 សូមជ្រើសរើសប្រធានបទដែលអ្នកចង់សាកល្បងសមត្ថភាពខាងក្រោម៖ 🙏"
                try:
                    bot.edit_message_text(
                        cat_prompt,
                        chat_id=chat_id,
                        message_id=message_id,
                        reply_markup=create_category_keyboard()
                    )
                except Exception:
                    bot.send_message(
                        chat_id,
                        cat_prompt,
                        reply_markup=create_category_keyboard()
                    )
                return

            # 1. Back to Home Menu
            if data == "btn:home":
                home_msg = (
                    "🏠 *ម៉ឺនុយដើម (Main Menu)*\n\n"
                    "💡 សូមចុច *'🎯 ចាប់ផ្ដើមតេស្ដសមត្ថភាព'* ដើម្បីចាប់ផ្តើមលេង ឬពិនិត្យមើលពិន្ទុរបស់អ្នក៖ 🙏"
                )
                try:
                    bot.edit_message_text(
                        home_msg,
                        chat_id=chat_id,
                        message_id=message_id,
                        reply_markup=create_main_menu_keyboard(),
                        parse_mode="Markdown"
                    )
                except Exception:
                    bot.send_message(
                        chat_id,
                        home_msg,
                        reply_markup=create_main_menu_keyboard(),
                        parse_mode="Markdown"
                    )
                return

            # 2. View Rank / Leaderboard
            if data == "btn:rank":
                leaderboard_text = build_leaderboard_text(user_id)
                try:
                    _safe_edit_message_text(
                        bot,
                        leaderboard_text,
                        chat_id=chat_id,
                        message_id=message_id,
                        reply_markup=types.InlineKeyboardMarkup().add(
                            types.InlineKeyboardButton("🏠 ត្រឡប់ទៅម៉ឺនុយដើម", callback_data="btn:home")
                        ),
                        parse_mode="Markdown"
                    )
                except Exception:
                    _safe_send_message(
                        bot,
                        chat_id,
                        leaderboard_text,
                        reply_markup=types.InlineKeyboardMarkup().add(
                            types.InlineKeyboardButton("🏠 ត្រឡប់ទៅម៉ឺនុយដើម", callback_data="btn:home")
                        ),
                        parse_mode="Markdown"
                    )
                return

            # 2b. View Profile & Badges
            if data == "btn:profile":
                prof = db.get_user_profile(user_id)
                rank_str = f"លេខ {prof['rank']}" if prof["rank"] else "មិនទាន់មានចំណាត់ថ្នាក់"
                safe_name = escape_markdown(prof["full_name"])
                safe_badge = escape_markdown(prof["badge"])
                safe_joined = escape_markdown(prof["date_joined"])
                profile_text = (
                    f"👤 *ព័ត៌មានប្រវត្តិរូបផ្ទាល់ខ្លួន (User Profile)*\n"
                    f"──────────────────────────────\n"
                    f"📛 ឈ្មោះ: *{safe_name}*\n"
                    f"🎖️ មេដាយកិត្តិយស: *{safe_badge}*\n"
                    f"🏅 ចំណាត់ថ្នាក់បច្ចុប្បន្ន: *{rank_str}*\n"
                    f"🎯 ចំនួនឆ្លើយសរុប: *{prof['total_played']}* ដង\n"
                    f"✅ ឆ្លើយត្រូវប្រមាណ: *{prof['correct_count']}* ដង ({prof['accuracy']}%)\n"
                    f"⭐ ពិន្ទុសរុប: *{prof['score']}* ពិន្ទុ\n"
                    f"📅 ចូលរួមតាំងពី: {safe_joined}\n"
                    f"──────────────────────────────\n"
                    f"សូមបន្តសាកល្បងចំណេះដឹងរបស់អ្នកជារៀងរាល់ថ្ងៃ! 🙏✨"
                )
                try:
                    _safe_edit_message_text(
                        bot,
                        profile_text,
                        chat_id=chat_id,
                        message_id=message_id,
                        reply_markup=types.InlineKeyboardMarkup().add(
                            types.InlineKeyboardButton("🏠 ត្រឡប់ទៅម៉ឺនុយដើម", callback_data="btn:home")
                        ),
                        parse_mode="Markdown"
                    )
                except Exception:
                    _safe_send_message(
                        bot,
                        chat_id,
                        profile_text,
                        reply_markup=types.InlineKeyboardMarkup().add(
                            types.InlineKeyboardButton("🏠 ត្រឡប់ទៅម៉ឺនុយដើម", callback_data="btn:home")
                        ),
                        parse_mode="Markdown"
                    )
                return

            # 2c. Help / Rules
            if data == "btn:help":
                try:
                    bot.edit_message_text(
                        help_text_shared,
                        chat_id=chat_id,
                        message_id=message_id,
                        reply_markup=types.InlineKeyboardMarkup().add(
                            types.InlineKeyboardButton("🎯 ចាប់ផ្ដើមតេស្តសមត្ថភាព", callback_data="btn:start_quiz"),
                            types.InlineKeyboardButton("🏠 ម៉ឺនុយដើម", callback_data="btn:home")
                        ),
                        parse_mode="Markdown"
                    )
                except Exception:
                    bot.send_message(
                        chat_id,
                        help_text_shared,
                        reply_markup=types.InlineKeyboardMarkup().add(
                            types.InlineKeyboardButton("🎯 ចាប់ផ្ដើមតេស្តសមត្ថភាព", callback_data="btn:start_quiz"),
                            types.InlineKeyboardButton("🏠 ម៉ឺនុយដើម", callback_data="btn:home")
                        ),
                        parse_mode="Markdown"
                    )
                return

            # 3. Topic Request Button
            if data == "btn:request":
                cancel_kb = types.InlineKeyboardMarkup().add(
                    types.InlineKeyboardButton("❌ បោះបង់ (Cancel)", callback_data="btn:cancel_request")
                )
                msg = bot.send_message(
                    chat_id,
                    "🙏 សូមមេត្តាវាយបញ្ចូលប្រធានបទ ឬចំណេះដឹងដែលអ្នកចង់ឱ្យមាននៅក្នុងកម្រងសំណួរនេះ៖\n"
                    "(ឧទាហរណ៍៖ ប្រវត្តិប្រាសាទបាយ័ន, ច្បាប់ពន្ធដារ, ឬរូបវិទ្យា)",
                    reply_markup=cancel_kb
                )
                bot.register_next_step_handler(msg, process_topic_request)
                return

            # 4. Category Selected -> Show Difficulty
            if data.startswith("cat:"):
                cat_key = data.split(":")[1]
                cat_name = escape_markdown(CATEGORY_MAP.get(cat_key, "🎲 ចម្រុះ"))
                diff_prompt = (
                    f"លោកអ្នកបានជ្រើសរើសប្រធានបទ៖ *{cat_name}*\n"
                    f"សូមជ្រើសរើសកម្រិតលំបាកនៃសំណួរ៖ 🎯"
                )
                try:
                    _safe_edit_message_text(
                        bot,
                        diff_prompt,
                        chat_id=chat_id,
                        message_id=message_id,
                        reply_markup=create_difficulty_keyboard(cat_key),
                        parse_mode="Markdown"
                    )
                except Exception:
                    _safe_send_message(
                        bot,
                        chat_id,
                        diff_prompt,
                        reply_markup=create_difficulty_keyboard(cat_key),
                        parse_mode="Markdown"
                    )
                return

            # 5. Difficulty Selected -> Generate & Send Quiz Poll (Instant Prefetch Enabled)
            if data.startswith("diff:"):
                parts = data.split(":")
                cat_key = parts[1]
                diff_key = parts[2]
                _send_quiz_poll_to_chat(chat_id, user_id, cat_key, diff_key)

        # ------------------------------------------------------
        # Topic Request Next Step Handler
        # ------------------------------------------------------
        def process_topic_request(message: types.Message):
            topic = (message.text or "").strip()
            if not topic:
                bot.send_message(
                    message.chat.id,
                    "មិនមានអត្ថបទត្រូវបានរកឃើញឡើយ។ ត្រឡប់ទៅម៉ឺនុយដើមវិញ។",
                    reply_markup=create_main_keyboard()
                )
                return

            # Guard against logging slash commands if the user changed their mind
            if topic.startswith("/"):
                cmd = topic.split()[0].split("@")[0].lower()
                if cmd == "/start":
                    handle_start(message)
                elif cmd == "/quiz":
                    handle_quiz_command(message)
                elif cmd in ("/rank", "/leaderboard"):
                    handle_rank_command(message)
                elif cmd in ("/profile", "/me"):
                    handle_profile_command(message)
                elif cmd == "/help":
                    handle_help_command(message)
                elif cmd in ("/topics", "/categories"):
                    handle_topics_command(message)
                elif cmd == "/auto":
                    handle_auto_command(message)
                else:
                    bot.send_message(
                        message.chat.id,
                        "បានបោះបង់ការស្នើសុំប្រធានបទ។ ត្រឡប់ទៅម៉ឺនុយដើមវិញ។ 🙏",
                        reply_markup=create_main_keyboard()
                    )
                return

            user = message.from_user
            db.log_topic_request(user.id, user.username or "", topic)

            bot.send_message(
                message.chat.id,
                "សូមអរគុណច្រើនសម្រាប់សំណូមពររបស់អ្នក! 🙏 ក្រុមការងារនឹងពិនិត្យមើល។\n"
                "តើអ្នកចង់លេងសំណួរបន្តទៀតដែរឬទេ?",
                reply_markup=create_main_keyboard()
            )

        # ------------------------------------------------------
        # Poll Answer Handler (Real-Time Score Tracking & Answer Reveal)
        # ------------------------------------------------------
        @bot.poll_answer_handler()
        def handle_poll_answer(poll_answer: types.PollAnswer):
            poll_id = poll_answer.poll_id
            user = poll_answer.user
            chosen_options = poll_answer.option_ids

            if not chosen_options:
                return

            chosen_option = chosen_options[0]

            # Support both integer and dict stored in _active_polls
            should_auto_send = False
            auto_enabled = is_user_auto_next(user.id)
            with _polls_lock:
                poll_info = _active_polls.get(poll_id)
                last_pref = _user_last_quiz_prefs.get(user.id, ("era", "medium"))
                if poll_info:
                    if isinstance(poll_info, dict):
                        correct_option_id = poll_info.get("correct_option_id", 0)
                        options = poll_info.get("options", [])
                        explanation = poll_info.get("explanation", "")
                        cat_key = poll_info.get("cat_key", "general")
                        diff_key = poll_info.get("diff_key", "medium")
                        chat_id = poll_info.get("chat_id", user.id)
                        if auto_enabled and not poll_info.get("auto_sent", False):
                            poll_info["auto_sent"] = True
                            should_auto_send = True
                    else:
                        correct_option_id = poll_info
                        options = []
                        explanation = ""
                        cat_key = "general"
                        diff_key = "medium"
                        chat_id = user.id
                        should_auto_send = auto_enabled

            # Graceful recovery if user answered an older poll created before a server restart
            if not poll_info:
                rec_cat, rec_diff = last_pref
                _user_cooldowns[user.id] = 0.0
                if auto_enabled:
                    _send_quiz_poll_to_chat(user.id, user.id, rec_cat, rec_diff)
                else:
                    try:
                        bot.send_message(
                            user.id,
                            "👉 សូមចុចប៊ូតុងខាងក្រោមដើម្បីបន្តសំណួរថ្មី៖",
                            reply_markup=create_navigation_keyboard(rec_cat, rec_diff, user.id)
                        )
                    except Exception:
                        pass
                return

            is_correct = (chosen_option == correct_option_id)
            # Zero-latency optimistic score update + background Google Sheets persistence
            new_played, new_score = db.predict_and_queue_score_update(user.id, is_correct)
            logger.info(
                f"User {user.id} ({user.first_name}) answered poll {poll_id}: "
                f"Correct={is_correct} | TotalPlayed={new_played} | Score={new_score} | AutoNext={should_auto_send}"
            )

            # Reset anti-spam cooldown since user took time to answer the poll
            _user_cooldowns[user.id] = 0.0

            target_chat_id = chat_id if chat_id else user.id
            cat_name = CATEGORY_MAP.get(cat_key, "🎲 សំណួរចម្រុះ")
            diff_name = DIFFICULTY_MAP.get(diff_key, "🟡 មធ្យម")

            # If Auto-Next is OFF, warm up the next question in background
            if not should_auto_send:
                threading.Thread(
                    target=_prefetch_quiz_background,
                    args=(user.id, cat_name, diff_name),
                    daemon=True
                ).start()

            if is_correct:
                # When User answers CORRECTLY: DO NOT repeat the answer or explanation box!
                if should_auto_send:
                    _send_quiz_poll_to_chat(target_chat_id, user.id, cat_key, diff_key, score=new_score)
                    return

                # Manual mode (Auto-Next OFF): compact 1-line score confirmation + next button
                nav_keyboard = create_navigation_keyboard(cat_key, diff_key, user.id)
                feedback_msg = (
                    f"🎉 *ត្រឹមត្រូវ! (+១០ ពិន្ទុ)* 👏  |  ⭐ ពិន្ទុសរុប៖ *{new_score}* ពិន្ទុ\n"
                    f"👉 *ចុចប៊ូតុងខាងក្រោមដើម្បីបន្ត ឬបើក Auto៖*"
                )
                try:
                    _safe_send_message(bot, target_chat_id, feedback_msg, reply_markup=nav_keyboard, parse_mode="Markdown")
                except Exception:
                    try:
                        _safe_send_message(bot, user.id, feedback_msg, reply_markup=nav_keyboard, parse_mode="Markdown")
                    except Exception as e:
                        logger.debug(f"Could not send compact feedback to {user.id}: {e}")
                return

            # When User answers WRONG: briefly reveal the correct answer & explanation so they learn
            raw_correct_text = options[correct_option_id] if options and correct_option_id < len(options) else "ជម្រើសត្រឹមត្រូវ"
            correct_text = escape_markdown(ai_service.sanitize_khmer_text(raw_correct_text))
            sanitized_exp = escape_markdown(ai_service.sanitize_khmer_text(explanation))
            explanation_text = f"\n💡 *ការពន្យល់៖* {sanitized_exp}" if sanitized_exp else ""

            if should_auto_send:
                feedback_msg = (
                    f"❌ *ចម្លើយមិនទាន់ត្រឹមត្រូវទេ!* (+០ ពិន្ទុ)\n"
                    f"──────────────────────────────\n"
                    f"✅ *ចម្លើយដែលត្រឹមត្រូវគឺ៖* *{correct_text}*"
                    f"{explanation_text}\n"
                    f"──────────────────────────────\n"
                    f"⭐ ពិន្ទុសរុប៖ *{new_score}* ពិន្ទុ  |  ⏳ _កំពុងបន្តទៅសំណួរបន្ទាប់..._"
                )
                try:
                    _safe_send_message(bot, target_chat_id, feedback_msg, parse_mode="Markdown")
                except Exception:
                    try:
                        _safe_send_message(bot, user.id, feedback_msg, parse_mode="Markdown")
                    except Exception as e:
                        logger.debug(f"Could not send wrong-answer feedback to {user.id}: {e}")

                time.sleep(1.0)
                _send_quiz_poll_to_chat(target_chat_id, user.id, cat_key, diff_key, score=new_score)
            else:
                nav_keyboard = create_navigation_keyboard(cat_key, diff_key, user.id)
                feedback_msg = (
                    f"❌ *ចម្លើយមិនទាន់ត្រឹមត្រូវទេ!* (+០ ពិន្ទុ)\n"
                    f"──────────────────────────────\n"
                    f"✅ *ចម្លើយដែលត្រឹមត្រូវគឺ៖* *{correct_text}*"
                    f"{explanation_text}\n"
                    f"──────────────────────────────\n"
                    f"⭐ ពិន្ទុសរុបរបស់អ្នកពេលនេះគឺ៖ *{new_score}* ពិន្ទុ\n\n"
                    f"👉 *សូមចុចប៊ូតុងខាងក្រោមដើម្បីបន្ត ឬប្តូរប្រធានបទ៖*"
                )
                try:
                    _safe_send_message(bot, target_chat_id, feedback_msg, reply_markup=nav_keyboard, parse_mode="Markdown")
                except Exception:
                    try:
                        _safe_send_message(bot, user.id, feedback_msg, reply_markup=nav_keyboard, parse_mode="Markdown")
                    except Exception as e:
                        logger.debug(f"Could not send answer feedback to {user.id}: {e}")

    def start(self) -> Tuple[bool, str]:
        """Start the Telegram Bot in a background thread."""
        with self.lock:
            if self.is_running:
                return True, "Bot is already running."

            token = self.get_token()
            if not token:
                logger.warning("TELEGRAM_BOT_TOKEN is missing. Bot cannot start.")
                return False, "TELEGRAM_BOT_TOKEN is missing or empty."

            try:
                self.bot = telebot.TeleBot(token, threaded=True)
                self.setup_handlers(self.bot)
                self.current_token = token
                self.is_running = True

                def run_polling():
                    logger.info("Starting Telegram Bot infinity_polling thread...")
                    try:
                        self.last_error = None
                        self.bot.infinity_polling(timeout=15, long_polling_timeout=10)
                    except ApiTelegramException as ate:
                        if "409" in str(ate):
                            self.last_error = "Conflict: មាន Process ផ្សេងទៀតកំពុងប្រើប្រាស់ Bot Token នេះ!"
                            logger.warning("Telegram Bot 409 Conflict: another instance is running with this token.")
                        else:
                            self.last_error = str(ate)
                            logger.error(f"Telegram API polling error: {ate}")
                    except Exception as e:
                        self.last_error = str(e)
                        logger.error(f"Telegram polling thread stopped with error: {e}")
                    finally:
                        self.is_running = False
                        logger.info("Telegram polling thread terminated.")

                self.polling_thread = threading.Thread(target=run_polling, daemon=True, name="TelegramBotPolling")
                self.polling_thread.start()
                logger.info("Telegram Bot started successfully.")
                return True, "Bot started successfully."

            except Exception as e:
                self.is_running = False
                logger.error(f"Failed to start bot: {e}", exc_info=True)
                return False, str(e)

    def stop(self) -> Tuple[bool, str]:
        """Stop the Telegram Bot polling cleanly."""
        with self.lock:
            if not self.is_running or not self.bot:
                self.is_running = False
                return True, "Bot is not running."

            try:
                logger.info("Stopping Telegram Bot polling...")
                self.bot.stop_polling()
                self.is_running = False
                if self.polling_thread and self.polling_thread.is_alive():
                    self.polling_thread.join(timeout=3)
                logger.info("Telegram Bot stopped cleanly.")
                return True, "Bot stopped cleanly."
            except Exception as e:
                logger.error(f"Error stopping bot: {e}")
                self.is_running = False
                return False, str(e)

    def restart(self) -> Tuple[bool, str]:
        """Restart the bot with updated configuration, reloading modules & clearing stale caches."""
        self.stop()
        time.sleep(1)
        try:
            import importlib
            importlib.reload(ai_service)
            logger.info("Successfully reloaded ai_service module on bot restart.")
        except Exception as e:
            logger.warning(f"Could not reload ai_service: {e}")

        with _prefetch_lock:
            _prefetched_quizzes.clear()
            _prefetch_in_progress.clear()

        return self.start()

    def broadcast_message(self, text: str) -> Dict[str, Any]:
        """Broadcast a custom text message to all registered users."""
        if not self.is_running or not self.bot:
            return {"success": False, "sent": 0, "failed": 0, "message": "Bot is not running."}

        users = db.get_all_users()
        sent_count = 0
        failed_count = 0

        for u in users:
            uid = u.get("User_ID")
            if not uid:
                continue
            try:
                _safe_send_message(self.bot, uid, text, parse_mode="Markdown")
                sent_count += 1
                time.sleep(0.05)  # gentle rate limit
            except ApiTelegramException as ex:
                failed_count += 1
                logger.warning(f"Failed to send broadcast to {uid}: {ex}")
            except Exception as e:
                failed_count += 1
                logger.error(f"Unexpected broadcast error to {uid}: {e}")

        return {
            "success": True,
            "sent": sent_count,
            "failed": failed_count,
            "total": len(users)
        }

    def broadcast_quiz(self, category: str = "📚 ចំណេះដឹងទូទៅ", difficulty: str = "🟡 មធ្យម") -> Dict[str, Any]:
        """Generate and broadcast a quiz poll to all registered users."""
        if not self.is_running or not self.bot:
            return {"success": False, "sent": 0, "failed": 0, "message": "Bot is not running."}

        quiz = ai_service.generate_quiz(category, difficulty)
        users = db.get_all_users()
        sent_count = 0
        failed_count = 0

        cat_key = REVERSE_CATEGORY_MAP.get(category, "general")
        diff_key = "medium"

        for u in users:
            uid = u.get("User_ID")
            if not uid:
                continue
            try:
                poll_msg = self.bot.send_poll(
                    chat_id=uid,
                    question=f"📢 [សំណួរស្វ័យប្រវត្ត] {quiz['question']}",
                    options=quiz["options"],
                    type="quiz",
                    correct_option_id=quiz["correct_option_id"],
                    explanation=quiz["explanation"],
                    is_anonymous=False
                )
                _register_active_poll(
                    poll_msg.poll.id,
                    {
                        "correct_option_id": quiz["correct_option_id"],
                        "options": quiz["options"],
                        "question": quiz["question"],
                        "explanation": quiz["explanation"],
                        "cat_key": cat_key,
                        "diff_key": diff_key,
                        "chat_id": uid,
                        "auto_sent": False
                    }
                )
                sent_count += 1
                time.sleep(0.05)
            except ApiTelegramException as ex:
                failed_count += 1
                logger.warning(f"Failed to broadcast quiz to {uid}: {ex}")
            except Exception as e:
                failed_count += 1
                logger.error(f"Unexpected quiz broadcast error to {uid}: {e}")

        return {
            "success": True,
            "sent": sent_count,
            "failed": failed_count,
            "total": len(users),
            "quiz": quiz
        }


# Global Bot Manager Instance
bot_manager = TelegramBotManager()

if __name__ == "__main__":
    import sys
    print("=" * 60)
    print("🚀 ចាប់ផ្ដើមដំណើរការ Telegram Quiz Bot (Standalone Mode)...")
    print("=" * 60)
    
    ok, msg = bot_manager.start()
    if not ok:
        print(f"❌ បរាជ័យក្នុងការចាប់ផ្ដើម Bot: {msg}")
        sys.exit(1)
        
    print(f"✅ Bot កំពុងដំណើរការដោយជោគជ័យ! ({msg})")
    print("💡 ចុច Ctrl + C ដើម្បីបញ្ឈប់ Bot។\n")
    
    try:
        while bot_manager.is_running:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n⏳ កំពុងបញ្ឈប់ Bot...")
        bot_manager.stop()
        print("✅ Bot ត្រូវបានបញ្ឈប់ដោយជោគជ័យ។")

