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

DIFFICULTY_POINTS = {
    "easy": 10,
    "medium": 15,
    "hard": 20,
    "review": 10
}


def get_points_for_difficulty(diff_key: str) -> int:
    """Return points awarded for a correct answer by difficulty tier."""
    return DIFFICULTY_POINTS.get(str(diff_key or "medium").lower(), 10)


# Active per-user Mock Exam sessions: user_id -> session state dict
_active_mock_sessions: Dict[int, Dict[str, Any]] = {}
_mock_lock = threading.Lock()


def build_mock_exam_summary(session: Dict[str, Any], bonus_points: int = 0) -> str:
    """Format an official-exam style pass/fail scorecard and wrong-answer recap."""
    total = max(1, int(session.get("total", 10)))
    correct = int(session.get("correct", 0))
    pct = round((correct / total) * 100.0, 1)
    elapsed_sec = max(1, int(time.time() - float(session.get("start_time", time.time()))))
    mins, secs = divmod(elapsed_sec, 60)
    cat_name = escape_markdown(CATEGORY_MAP.get(session.get("cat_key", "era"), "🎲 សំណួរចម្រុះ"))

    if pct >= 85.0:
        grade = "🏆 និទ្ទេស A — ល្អប្រសើរ (ជាប់ជាស្ថាពរ!)"
    elif pct >= 70.0:
        grade = "🥈 និទ្ទេស B — ល្អ (ជាប់ស្ដង់ដារប្រឡង!)"
    elif pct >= 50.0:
        grade = "✅ និទ្ទេស C — ជាប់មធ្យម"
    else:
        grade = "📚 មិនទាន់ជាប់ — សូមរំលឹកចំណុចខុសបន្ថែម!"

    bonus_line = f"🎁 ពិន្ទុលើកទឹកចិត្ត (Pass Bonus): *+{bonus_points} ពិន្ទុ*\n" if bonus_points > 0 else ""
    text = (
        f"📋 *លទ្ធផលប្រឡងសាកល្បង (Mock Exam Report)*\n"
        f"──────────────────────────────\n"
        f"📂 វិញ្ញាសា៖ *{cat_name}*\n"
        f"🎯 ឆ្លើយត្រូវ៖ *{correct} / {total}* (*{pct}%*)\n"
        f"🏅 វាយតម្លៃ៖ *{grade}*\n"
        f"⏱️ រយៈពេល៖ *{mins} នាទី {secs} វិនាទី*\n"
        f"{bonus_line}"
    )

    wrong_items = session.get("wrong_items", [])
    if wrong_items:
        text += "──────────────────────────────\n"
        text += f"📌 *សង្ខេបចំណុចដែលឆ្លើយខុស ({len(wrong_items)} សំណួរ — បានរក្សាទុកក្នុងបញ្ជីរំលឹក)៖*\n"
        for idx, item in enumerate(wrong_items[:5], start=1):
            q_short = escape_markdown(str(item.get("question", ""))[:75])
            ans_short = escape_markdown(str(item.get("correct_answer", ""))[:65])
            text += f"{idx}. {q_short}...\n   ✅ ចម្លើយត្រូវ៖ *{ans_short}*\n"
        if len(wrong_items) > 5:
            text += f"_(និង {len(wrong_items) - 5} សំណួរទៀតក្នុងប៊ូតុង '🔁 រំលឹកសំណួរធ្លាប់ខុស')_\n"
    else:
        text += "──────────────────────────────\n🌟 *អស្ចារ្យណាស់! អ្នកឆ្លើយត្រូវ ១០០% គ្មានកំហុសសូម្បី ១ សំណួរ!* 🎉\n"

    return text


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
    btn_mock = types.InlineKeyboardButton("📝 ប្រឡងសាកល្បង (Mock Exam)", callback_data="btn:mock_exam")
    btn_review = types.InlineKeyboardButton("🔁 រំលឹកសំណួរធ្លាប់ខុស", callback_data="btn:review_mistakes")
    btn_rank = types.InlineKeyboardButton("🏆 តារាងពិន្ទុកំពូល", callback_data="btn:rank")
    btn_prof = types.InlineKeyboardButton("👤 ប្រវត្តិរូប & មេដាយ", callback_data="btn:profile")
    btn_help = types.InlineKeyboardButton("💡 របៀបលេង", callback_data="btn:help")
    btn_req = types.InlineKeyboardButton("🙏 ស្នើសុំប្រធានបទថ្មី", callback_data="btn:request")

    markup.add(btn_start)
    markup.add(btn_mock)
    markup.add(btn_review)
    markup.add(btn_rank, btn_prof)
    markup.add(btn_help, btn_req)
    return markup


def create_category_keyboard(prefix: str = "cat") -> types.InlineKeyboardMarkup:
    """Create category selection keyboard with 9 rich Khmer categories including ERA Kromka."""
    markup = types.InlineKeyboardMarkup(row_width=2)
    btn_era = types.InlineKeyboardButton("🎓 ត្រៀមមន្ត្រីក្រមការ (ភូមិន្ទរដ្ឋបាល)", callback_data=f"{prefix}:era")
    btn_hist = types.InlineKeyboardButton("🗿 ប្រវត្តិសាស្ត្រខ្មែរ", callback_data=f"{prefix}:history")
    btn_law = types.InlineKeyboardButton("⚖️ ច្បាប់ & រដ្ឋបាល", callback_data=f"{prefix}:law")

    btn_geo = types.InlineKeyboardButton("🏛️ ភូមិវិទ្យាកម្ពុជា", callback_data=f"{prefix}:geography")
    btn_lit = types.InlineKeyboardButton("📖 អក្សរសាស្ត្រ & វប្បធម៌", callback_data=f"{prefix}:literature")

    btn_tech = types.InlineKeyboardButton("💻 វិទ្យាសាស្ត្រ & AI", callback_data=f"{prefix}:technology")
    btn_asean = types.InlineKeyboardButton("🌏 អាស៊ាន & ពិភពលោក", callback_data=f"{prefix}:asean")

    btn_gen = types.InlineKeyboardButton("📚 ចំណេះដឹងទូទៅ", callback_data=f"{prefix}:general")
    btn_rand = types.InlineKeyboardButton("🎲 សំណួរចម្រុះ", callback_data=f"{prefix}:random")

    btn_back = types.InlineKeyboardButton("🏠 ត្រឡប់ទៅម៉ឺនុយដើម", callback_data="btn:home")

    markup.add(btn_era)
    markup.add(btn_hist, btn_law)
    markup.add(btn_geo, btn_lit)
    markup.add(btn_tech, btn_asean)
    markup.add(btn_gen, btn_rand)
    markup.add(btn_back)
    return markup


def create_mock_length_keyboard(cat_key: str) -> types.InlineKeyboardMarkup:
    """Create Mock Exam question count & rigor selection keyboard."""
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(types.InlineKeyboardButton("⚡ ៥ សំណួរ — តេស្តរហ័ស (🟡 មធ្យម | +15/សំណួរ)", callback_data=f"mockstart:{cat_key}:medium:5"))
    markup.add(types.InlineKeyboardButton("📝 ១០ សំណួរ — ប្រឡងស្ដង់ដារ (🟡 មធ្យម | Bonus +20)", callback_data=f"mockstart:{cat_key}:medium:10"))
    markup.add(types.InlineKeyboardButton("🏆 ២០ សំណួរ — ប្រឡងពិតកម្រិតខ្ពស់ (🔴 ពិបាក | Bonus +30)", callback_data=f"mockstart:{cat_key}:hard:20"))
    markup.add(types.InlineKeyboardButton("🏠 ត្រឡប់ទៅម៉ឺនុយដើម", callback_data="btn:home"))
    return markup


def create_mock_poll_keyboard(current_num: int, total_num: int) -> types.InlineKeyboardMarkup:
    """Create compact inline progress & cancel controls beneath a Mock Exam poll."""
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton(f"📝 សំណួរ {current_num}/{total_num}", callback_data="btn:mock_noop"),
        types.InlineKeyboardButton("❌ បញ្ឈប់ប្រឡង", callback_data="btn:cancel_mock")
    )
    return markup


# Backward compatibility alias
create_main_keyboard = create_main_menu_keyboard


def create_difficulty_keyboard(cat_key: str) -> types.InlineKeyboardMarkup:
    """Create difficulty selection keyboard showing tiered points per level."""
    markup = types.InlineKeyboardMarkup(row_width=3)
    btn_easy = types.InlineKeyboardButton("🟢 ងាយ (+១០)", callback_data=f"diff:{cat_key}:easy")
    btn_med = types.InlineKeyboardButton("🟡 មធ្យម (+១៥)", callback_data=f"diff:{cat_key}:medium")
    btn_hard = types.InlineKeyboardButton("🔴 ពិបាក (+២០)", callback_data=f"diff:{cat_key}:hard")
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
                types.BotCommand("mock", "📝 ប្រឡងសាកល្បងស្ដង់ដារ (៥/១០/២០ សំណួរ)"),
                types.BotCommand("review", "🔁 រំលឹកសំណួរធ្លាប់ឆ្លើយខុសឡើងវិញ"),
                types.BotCommand("topics", "📂 មើលបញ្ជីប្រធានបទទាំង ៩ (រួមទាំងភូមិន្ទរដ្ឋបាល)"),
                types.BotCommand("auto", "⚡ បើក/បិទ មុខងារបន្តសំណួរស្វ័យប្រវត្តិ (Auto Next)"),
                types.BotCommand("rank", "🏆 តារាងពិន្ទុកំពូល Top 5"),
                types.BotCommand("profile", "👤 ប្រវត្តិរូប, Streak និងមេដាយកិត្តិយស"),
                types.BotCommand("help", "💡 របៀបលេង និងច្បាប់នៃការតេស្ត"),
            ])
        except Exception as e:
            logger.debug(f"Could not register Telegram bot commands: {e}")

        """Register all message, command, callback, and poll handlers."""

        help_text_shared = (
            "💡 *របៀបលេង និងច្បាប់នៃការតេស្តសមត្ថភាព (Rules & Guide)*\n"
            "──────────────────────────────\n"
            "១. *វិញ្ញាសាស្ដង់ដារប្រឡង៖* មាន ៩ ប្រធានបទសំខាន់ៗ (រួមទាំង *🎓 ត្រៀមមន្ត្រីក្រមការ ភូមិន្ទរដ្ឋបាល*) ជាមួយ ៣ កម្រិត។\n"
            "២. *ប្រព័ន្ធពិន្ទុតាមកម្រិត & Streak៖*\n"
            "   • 🟢 ងាយ៖ *+១០ ពិន្ទុ*  |  🟡 មធ្យម៖ *+១៥ ពិន្ទុ*  |  🔴 ពិបាក៖ *+២០ ពិន្ទុ*\n"
            "   • ឆ្លើយខុស៖ *+០ ពិន្ទុ* (រក្សាទុកក្នុងបញ្ជីរំលឹក `/review` ស្វ័យប្រវត្តិ)\n"
            "   • 🔥 លេងជាប់គ្នារាល់ថ្ងៃដើម្បីបង្កើន *Daily Streak* របស់អ្នក!\n"
            "៣. *ប្រឡងសាកល្បង (`/mock`)៖* ជ្រើស ៥, ១០ ឬ ២០ សំណួរ ដើម្បីទទួលបានតារាងលទ្ធផលជាប់/ធ្លាក់ និងពិន្ទុ Bonus បន្ថែម (+១០ ដល់ +៣០)។\n"
            "៤. *មុខងារ Auto សំណួរបន្ទាប់៖* ឆ្លើយរួច Bot ផ្ញើសំណួរថ្មីស្វ័យប្រវត្តិ (បើក/បិទតាម `/auto` ឬប៊ូតុងក្រោម Poll)។\n"
            "──────────────────────────────\n"
            "សូមជូនពរឱ្យអ្នកទទួលបានចំណេះដឹងថ្មីៗ និងប្រឡងជាប់ជាស្ថាពរ! 🙏💪"
        )

        def _send_quiz_poll_to_chat(
            target_chat_id: int,
            target_user_id: int,
            cat_key: str,
            diff_key: str,
            score: Optional[int] = None,
            mock_progress: Optional[Tuple[int, int]] = None
        ):
            """Deliver a quiz poll cleanly (normal or Mock Exam mode) and warm up the next one."""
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
                        "⏳ សូមរង់ចាំបន្តិចណា ខ្ញុំកំពុងរៀបចំសំណួរស្ដង់ដារប្រឡងជូន... 🙏"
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
            display_question = quiz_data["question"]
            if mock_progress:
                cur_n, tot_n = mock_progress
                prefix = f"📝 [{cur_n}/{tot_n}] "
                display_question = (prefix + display_question)[:295]
                action_kb = create_mock_poll_keyboard(cur_n, tot_n)
            else:
                action_kb = create_poll_action_keyboard(cat_key, diff_key, target_user_id, score=score)

            try:
                poll_msg = bot.send_poll(
                    chat_id=target_chat_id,
                    question=display_question,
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
                        "mode": "mock" if mock_progress else "normal",
                        "auto_sent": False
                    }
                )

                # Silently pre-generate the NEXT question while user answers this poll
                need_prefetch = True
                if mock_progress and mock_progress[0] >= mock_progress[1]:
                    need_prefetch = False
                if need_prefetch:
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

        def _send_review_mistake_poll(target_chat_id: int, target_user_id: int):
            """Send the user's next saved wrong-answer quiz as an interactive review poll."""
            mistakes = db.get_user_mistakes(target_user_id)
            if not mistakes:
                _safe_send_message(
                    bot,
                    target_chat_id,
                    "🎉 *អបអរសាទរ! អ្នកមិនមានសំណួរធ្លាប់ឆ្លើយខុសនៅសល់សម្រាប់រំលឹកឡើយ!* 👏\n"
                    "សូមសាកល្បងធ្វើតេស្តថ្មី ឬចូលប្រឡងសាកល្បងដើម្បីពង្រឹងសមត្ថភាពបន្ត៖",
                    reply_markup=types.InlineKeyboardMarkup(row_width=1).add(
                        types.InlineKeyboardButton("📝 ប្រឡងសាកល្បង (Mock Exam)", callback_data="btn:mock_exam"),
                        types.InlineKeyboardButton("🎯 ចាប់ផ្ដើមតេស្តសមត្ថភាព", callback_data="btn:start_quiz"),
                        types.InlineKeyboardButton("🏠 ត្រឡប់ទៅម៉ឺនុយដើម", callback_data="btn:home")
                    ),
                    parse_mode="Markdown"
                )
                return

            raw_quiz = dict(mistakes[0])
            shuffled = ai_service.shuffle_quiz_options(ai_service.sanitize_quiz_data(raw_quiz))
            prefix = f"🔁 [រំលឹក • សល់ {len(mistakes)}] "
            display_q = (prefix + shuffled["question"])[:295]
            review_kb = types.InlineKeyboardMarkup(row_width=2).add(
                types.InlineKeyboardButton("⏭️ សំណួរខុសបន្ទាប់", callback_data="btn:review_mistakes"),
                types.InlineKeyboardButton("🏠 ម៉ឺនុយដើម", callback_data="btn:home")
            )
            try:
                poll_msg = bot.send_poll(
                    chat_id=target_chat_id,
                    question=display_q,
                    options=shuffled["options"],
                    type="quiz",
                    correct_option_id=shuffled["correct_option_id"],
                    explanation=shuffled["explanation"],
                    is_anonymous=False,
                    reply_markup=review_kb
                )
                _register_active_poll(
                    poll_msg.poll.id,
                    {
                        "correct_option_id": shuffled["correct_option_id"],
                        "options": shuffled["options"],
                        "question": raw_quiz["question"],
                        "explanation": shuffled["explanation"],
                        "cat_key": REVERSE_CATEGORY_MAP.get(raw_quiz.get("category", ""), "era"),
                        "diff_key": "review",
                        "chat_id": target_chat_id,
                        "mode": "review",
                        "auto_sent": False
                    }
                )
            except ApiTelegramException as ex:
                logger.error(f"Telegram API Error sending review poll: {ex}")
                bot.send_message(
                    target_chat_id,
                    "សូមអភ័យទោស មិនអាចផ្ញើសំណួររំលឹកបានទេ។ សូមសាកល្បងម្តងទៀត! 🙏",
                    reply_markup=create_main_keyboard()
                )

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

            prof = db.get_user_profile(user.id)
            rank_display = f"លេខ {prof['rank']}" if prof["rank"] else "មិនទាន់មាន"
            streak_days = prof.get("streak_days", 0)
            mistakes_cnt = len(db.get_user_mistakes(user.id))

            welcome_msg = (
                f"សួស្ដីបាទ/ចាស *{safe_full_name}* 🙏🇰🇭\n"
                f"សូមស្វាគមន៍មកកាន់ *ប្រព័ន្ធតេស្តសមត្ថភាព និងត្រៀមប្រឡងមន្ត្រីរាជការ*! ✨\n"
                f"──────────────────────────────\n"
                f"👤 *ព័ត៌មានផ្ទាល់ខ្លួនរបស់អ្នក៖*\n"
                f"⭐ ពិន្ទុសរុប៖ *{prof['score']}* ពិន្ទុ  |  🎯 ឆ្លើយបាន៖ *{prof['total_played']}* ដង\n"
                f"🏅 ចំណាត់ថ្នាក់៖ *{rank_display}*  |  🔥 Streak៖ *{streak_days} ថ្ងៃ*\n"
                f"🔁 សំណួរត្រូវរំលឹក៖ *{mistakes_cnt}* សំណួរ\n"
                f"──────────────────────────────\n"
                f"💡 សូមជ្រើសរើស *តេស្តធម្មតា*, *📝 ប្រឡងសាកល្បង (Mock Exam)* ឬ *🔁 រំលឹកសំណួរធ្លាប់ខុស* ខាងក្រោម៖"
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
            mistakes_cnt = len(db.get_user_mistakes(user.id))

            profile_text = (
                f"👤 *ព័ត៌មានប្រវត្តិរូបផ្ទាល់ខ្លួន (User Profile)*\n"
                f"──────────────────────────────\n"
                f"📛 ឈ្មោះ: *{safe_name}*\n"
                f"🎖️ មេដាយកិត្តិយស: *{safe_badge}*\n"
                f"🏅 ចំណាត់ថ្នាក់បច្ចុប្បន្ន: *{rank_str}*\n"
                f"🎯 ចំនួនឆ្លើយសរុប: *{prof['total_played']}* ដង\n"
                f"✅ ឆ្លើយត្រូវពិតប្រាកដ: *{prof['correct_count']}* ដង ({prof['accuracy']}%)\n"
                f"⭐ ពិន្ទុសរុប: *{prof['score']}* ពិន្ទុ\n"
                f"🔥 លេងជាប់គ្នា (Daily Streak): *{prof.get('streak_days', 0)} ថ្ងៃ*\n"
                f"🔁 សំណួរធ្លាប់ខុសត្រូវរំលឹក: *{mistakes_cnt}* សំណួរ\n"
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
        # /mock Command (Official Mock Exam Mode)
        # ------------------------------------------------------
        @bot.message_handler(commands=["mock", "exam"])
        def handle_mock_command(message: types.Message):
            user = message.from_user
            full_name = f"{user.first_name or ''} {user.last_name or ''}".strip()
            db.register_user(user.id, user.username or "", full_name)
            _safe_send_message(
                bot,
                message.chat.id,
                "📝 *មុខងារប្រឡងសាកល្បងស្ដង់ដារ (Mock Exam Mode)*\n"
                "សូមជ្រើសរើសប្រធានបទវិញ្ញាសាដែលអ្នកចង់ប្រឡងសាកល្បង៖ 🎯",
                reply_markup=create_category_keyboard(prefix="mockcat"),
                parse_mode="Markdown"
            )

        # ------------------------------------------------------
        # /review Command (Review Wrong Answers Bank)
        # ------------------------------------------------------
        @bot.message_handler(commands=["review", "mistakes"])
        def handle_review_command(message: types.Message):
            _send_review_mistake_poll(message.chat.id, message.from_user.id)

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

            # 0b. Mock Exam Menu -> Choose Mock Category
            if data == "btn:mock_exam":
                mock_prompt = (
                    "📝 *ប្រឡងសាកល្បងស្ដង់ដារ (Mock Exam Mode)*\n"
                    "សូមជ្រើសរើសប្រធានបទវិញ្ញាសាដែលអ្នកចង់ប្រឡង៖ 🎯"
                )
                try:
                    _safe_edit_message_text(
                        bot,
                        mock_prompt,
                        chat_id=chat_id,
                        message_id=message_id,
                        reply_markup=create_category_keyboard(prefix="mockcat"),
                        parse_mode="Markdown"
                    )
                except Exception:
                    _safe_send_message(
                        bot,
                        chat_id,
                        mock_prompt,
                        reply_markup=create_category_keyboard(prefix="mockcat"),
                        parse_mode="Markdown"
                    )
                return

            # 0c. Mock Exam Category Selected -> Choose Question Count
            if data.startswith("mockcat:"):
                m_cat_key = data.split(":")[1]
                m_cat_name = escape_markdown(CATEGORY_MAP.get(m_cat_key, "🎲 សំណួរចម្រុះ"))
                len_prompt = (
                    f"📝 *ប្រឡងសាកល្បង៖* *{m_cat_name}*\n"
                    f"សូមជ្រើសរើសចំនួនសំណួរប្រឡងខាងក្រោម (ឆ្លើយត្រូវ >=៧០% ទទួលបានពិន្ទុ Bonus បន្ថែម)៖"
                )
                try:
                    _safe_edit_message_text(
                        bot,
                        len_prompt,
                        chat_id=chat_id,
                        message_id=message_id,
                        reply_markup=create_mock_length_keyboard(m_cat_key),
                        parse_mode="Markdown"
                    )
                except Exception:
                    _safe_send_message(
                        bot,
                        chat_id,
                        len_prompt,
                        reply_markup=create_mock_length_keyboard(m_cat_key),
                        parse_mode="Markdown"
                    )
                return

            # 0d. Start Mock Exam Session
            if data.startswith("mockstart:"):
                parts = data.split(":")
                m_cat_key = parts[1] if len(parts) > 1 else "era"
                m_diff_key = parts[2] if len(parts) > 2 else "medium"
                try:
                    m_total = max(3, min(20, int(parts[3]))) if len(parts) > 3 else 10
                except ValueError:
                    m_total = 10

                with _mock_lock:
                    _active_mock_sessions[user_id] = {
                        "cat_key": m_cat_key,
                        "diff_key": m_diff_key,
                        "total": m_total,
                        "answered": 0,
                        "correct": 0,
                        "wrong_items": [],
                        "start_time": time.time(),
                        "chat_id": chat_id
                    }

                m_cat_name = escape_markdown(CATEGORY_MAP.get(m_cat_key, "🎲 សំណួរចម្រុះ"))
                _safe_send_message(
                    bot,
                    chat_id,
                    f"🚀 *ចាប់ផ្ដើមការប្រឡងសាកល្បង ({m_total} សំណួរ)* — *{m_cat_name}*\n"
                    f"សូមផ្តោតអារម្មណ៍ និងជ្រើសរើសចម្លើយដែលត្រឹមត្រូវបំផុត! សំណាងល្អ! 💪",
                    parse_mode="Markdown"
                )
                _send_quiz_poll_to_chat(chat_id, user_id, m_cat_key, m_diff_key, mock_progress=(1, m_total))
                return

            if data == "btn:mock_noop":
                return

            if data == "btn:cancel_mock":
                with _mock_lock:
                    cancelled = _active_mock_sessions.pop(user_id, None)
                if cancelled:
                    _safe_send_message(
                        bot,
                        chat_id,
                        "🛑 *បានបញ្ឈប់ការប្រឡងសាកល្បងហើយ។*\nសូមត្រឡប់ទៅម៉ឺនុយដើមដើម្បីជ្រើសរើសមុខងារផ្សេងទៀត៖",
                        reply_markup=create_main_menu_keyboard(),
                        parse_mode="Markdown"
                    )
                return

            # 0e. Review Wrong Answers
            if data == "btn:review_mistakes":
                _send_review_mistake_poll(chat_id, user_id)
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
                mistakes_cnt = len(db.get_user_mistakes(user_id))
                profile_text = (
                    f"👤 *ព័ត៌មានប្រវត្តិរូបផ្ទាល់ខ្លួន (User Profile)*\n"
                    f"──────────────────────────────\n"
                    f"📛 ឈ្មោះ: *{safe_name}*\n"
                    f"🎖️ មេដាយកិត្តិយស: *{safe_badge}*\n"
                    f"🏅 ចំណាត់ថ្នាក់បច្ចុប្បន្ន: *{rank_str}*\n"
                    f"🎯 ចំនួនឆ្លើយសរុប: *{prof['total_played']}* ដង\n"
                    f"✅ ឆ្លើយត្រូវពិតប្រាកដ: *{prof['correct_count']}* ដង ({prof['accuracy']}%)\n"
                    f"⭐ ពិន្ទុសរុប: *{prof['score']}* ពិន្ទុ\n"
                    f"🔥 លេងជាប់គ្នា (Daily Streak): *{prof.get('streak_days', 0)} ថ្ងៃ*\n"
                    f"🔁 សំណួរធ្លាប់ខុសត្រូវរំលឹក: *{mistakes_cnt}* សំណួរ\n"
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
                elif cmd in ("/mock", "/exam"):
                    handle_mock_command(message)
                elif cmd in ("/review", "/mistakes"):
                    handle_review_command(message)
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
            poll_mode = "normal"
            poll_question = ""
            with _polls_lock:
                poll_info = _active_polls.get(poll_id)
                last_pref = _user_last_quiz_prefs.get(user.id, ("era", "medium"))
                if poll_info:
                    if isinstance(poll_info, dict):
                        correct_option_id = poll_info.get("correct_option_id", 0)
                        options = poll_info.get("options", [])
                        poll_question = poll_info.get("question", "")
                        explanation = poll_info.get("explanation", "")
                        cat_key = poll_info.get("cat_key", "general")
                        diff_key = poll_info.get("diff_key", "medium")
                        chat_id = poll_info.get("chat_id", user.id)
                        poll_mode = poll_info.get("mode", "normal")
                        if (poll_mode == "mock" or auto_enabled) and not poll_info.get("auto_sent", False):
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
            earned_points = get_points_for_difficulty(diff_key)
            # Zero-latency optimistic score, exact correct count & daily streak update
            new_played, new_score = db.predict_and_queue_score_update(
                user.id,
                is_correct,
                points_if_correct=earned_points
            )
            logger.info(
                f"User {user.id} ({user.first_name}) answered poll {poll_id} [{poll_mode}/{diff_key}]: "
                f"Correct={is_correct} (+{earned_points if is_correct else 0}) | TotalPlayed={new_played} | Score={new_score}"
            )

            # Reset anti-spam cooldown since user took time to answer the poll
            _user_cooldowns[user.id] = 0.0

            target_chat_id = chat_id if chat_id else user.id
            cat_name = CATEGORY_MAP.get(cat_key, "🎲 សំណួរចម្រុះ")
            diff_name = DIFFICULTY_MAP.get(diff_key, "🟡 មធ្យម")

            # Automatically save wrong answers into persistent User_Mistakes bank
            if not is_correct and poll_question and len(options) == 4:
                db.record_user_mistake(user.id, {
                    "category": cat_name,
                    "question": poll_question,
                    "options": options,
                    "correct_option_id": correct_option_id,
                    "explanation": explanation,
                })

            # --------------------------------------------------
            # MODE A: MOCK EXAM SESSION
            # --------------------------------------------------
            if poll_mode == "mock":
                completed_session = None
                next_progress = None
                with _mock_lock:
                    session = _active_mock_sessions.get(user.id)
                    if session:
                        session["answered"] += 1
                        if is_correct:
                            session["correct"] += 1
                        else:
                            corr_ans = options[correct_option_id] if options and correct_option_id < len(options) else ""
                            session["wrong_items"].append({
                                "question": poll_question,
                                "correct_answer": corr_ans,
                                "explanation": explanation,
                            })
                        if session["answered"] >= session["total"]:
                            completed_session = _active_mock_sessions.pop(user.id)
                        else:
                            next_progress = (session["answered"] + 1, session["total"])

                if completed_session:
                    pct = (completed_session["correct"] / max(1, completed_session["total"])) * 100.0
                    bonus = 0
                    if pct >= 70.0:
                        bonus = 30 if completed_session["total"] >= 20 else (20 if completed_session["total"] >= 10 else 10)
                        db.add_bonus_score_async(user.id, bonus)
                    summary_text = build_mock_exam_summary(completed_session, bonus_points=bonus)
                    summary_kb = types.InlineKeyboardMarkup(row_width=1)
                    if completed_session.get("wrong_items"):
                        summary_kb.add(types.InlineKeyboardButton("🔁 រំលឹកសំណួរធ្លាប់ខុសឥឡូវនេះ", callback_data="btn:review_mistakes"))
                    summary_kb.add(types.InlineKeyboardButton("📝 ប្រឡងសាកល្បងម្តងទៀត", callback_data="btn:mock_exam"))
                    summary_kb.add(types.InlineKeyboardButton("🏠 ត្រឡប់ទៅម៉ឺនុយដើម", callback_data="btn:home"))
                    _safe_send_message(bot, target_chat_id, summary_text, reply_markup=summary_kb, parse_mode="Markdown")
                    return

                if next_progress:
                    _send_quiz_poll_to_chat(target_chat_id, user.id, cat_key, diff_key, mock_progress=next_progress)
                    return

            # --------------------------------------------------
            # MODE B: REVIEW WRONG ANSWERS
            # --------------------------------------------------
            if poll_mode == "review":
                if is_correct:
                    rem = db.remove_user_mistake(user.id, poll_question)
                    if rem == 0:
                        _safe_send_message(
                            bot,
                            target_chat_id,
                            f"🏆 *អបអរសាទរ! (+{earned_points} ពិន្ទុ)* អ្នកបានយល់ច្បាស់ និងសម្អាតសំណួរធ្លាប់ខុសទាំងអស់ហើយ! 🎉",
                            reply_markup=create_main_menu_keyboard(),
                            parse_mode="Markdown"
                        )
                        return
                    if auto_enabled:
                        _send_review_mistake_poll(target_chat_id, user.id)
                        return
                    _safe_send_message(
                        bot,
                        target_chat_id,
                        f"🎉 *ត្រឹមត្រូវ! (+{earned_points} ពិន្ទុ)* បានដកសំណួរនេះចេញពីបញ្ជីខុសហើយ (នៅសល់ *{rem}* សំណួរ)។",
                        reply_markup=types.InlineKeyboardMarkup(row_width=2).add(
                            types.InlineKeyboardButton("🔁 រំលឹកសំណួរបន្ទាប់", callback_data="btn:review_mistakes"),
                            types.InlineKeyboardButton("🏠 ម៉ឺនុយដើម", callback_data="btn:home")
                        ),
                        parse_mode="Markdown"
                    )
                    return

                raw_correct_text = options[correct_option_id] if options and correct_option_id < len(options) else "ជម្រើសត្រឹមត្រូវ"
                correct_text = escape_markdown(ai_service.sanitize_khmer_text(raw_correct_text))
                sanitized_exp = escape_markdown(ai_service.sanitize_khmer_text(explanation))
                explanation_text = f"\n💡 *ការពន្យល់៖* {sanitized_exp}" if sanitized_exp else ""
                _safe_send_message(
                    bot,
                    target_chat_id,
                    f"❌ *មិនទាន់ត្រឹមត្រូវទេ!* (សំណួរនេះនៅរក្សាទុកក្នុងបញ្ជីរំលឹក)\n"
                    f"──────────────────────────────\n"
                    f"✅ *ចម្លើយដែលត្រឹមត្រូវគឺ៖* *{correct_text}*{explanation_text}",
                    reply_markup=types.InlineKeyboardMarkup(row_width=2).add(
                        types.InlineKeyboardButton("🔁 រំលឹកបន្ត", callback_data="btn:review_mistakes"),
                        types.InlineKeyboardButton("🏠 ម៉ឺនុយដើម", callback_data="btn:home")
                    ),
                    parse_mode="Markdown"
                )
                return

            # --------------------------------------------------
            # MODE C: STANDARD CONTINUOUS QUIZ MODE
            # --------------------------------------------------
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
                    f"🎉 *ត្រឹមត្រូវ! (+{earned_points} ពិន្ទុ)* 👏  |  ⭐ ពិន្ទុសរុប៖ *{new_score}* ពិន្ទុ\n"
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

