"""
Comprehensive Test and Verification Suite for Telegram Quiz Bot.
Run this script to verify:
1. Environment variables and configuration
2. Database connectivity / Fallback handling
3. AI Service JSON parsing and validation
4. Anti-spam cooldown mechanism
5. Leaderboard formatting and scoring logic
"""

import os
import sys
import time
import logging
from datetime import datetime

# Setup test logger
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("test_suite")


def test_environment():
    logger.info("=== 1. Testing Environment Configuration ===")
    from dotenv import load_dotenv
    load_dotenv()

    admin_pwd = os.getenv("ADMIN_PASSWORD")
    sheet_name = os.getenv("GOOGLE_SHEET_NAME")
    creds_file = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "credentials.json")

    logger.info(f"ADMIN_PASSWORD: {'[SET]' if admin_pwd else '[NOT SET]'}")
    logger.info(f"GOOGLE_SHEET_NAME: {sheet_name or 'Telegram_Quiz_DB'}")
    logger.info(f"Credentials JSON File: {creds_file} (Exists: {os.path.exists(creds_file)})")
    logger.info("Environment test passed.\n")


def test_database_service():
    logger.info("=== 2. Testing Database Service Layer ===")
    import db_service

    db = db_service.db
    logger.info(f"Google Sheets Connected: {db.is_connected}")
    if not db.is_connected:
        logger.info(f"Offline / Connection Note: {db.connection_error}")
        logger.info("Verifying fallback mode for offline environments...")

    # Test settings fallback
    val = db.get_setting("AUTO_QUIZ_INTERVAL_HOURS", "2")
    logger.info(f"Sample Setting (AUTO_QUIZ_INTERVAL_HOURS): {val}")

    # Test fallback quizzes retrieval
    quizzes = db.get_fallback_quizzes("🗿 ប្រវត្តិសាស្ត្រខ្មែរ")
    assert len(quizzes) > 0, "Fallback quizzes should return at least one quiz!"
    logger.info(f"Retrieved {len(quizzes)} fallback quiz(zes) for Khmer History.")
    logger.info(f"Sample Question: {quizzes[0]['Question']}")

    era_quizzes = db.get_fallback_quizzes("🎓 ត្រៀមមន្ត្រីក្រមការ (ភូមិន្ទរដ្ឋបាល)")
    assert len(era_quizzes) >= 2, "ERA Kromka quizzes should return seeded ERA questions!"
    logger.info(f"Retrieved {len(era_quizzes)} fallback quiz(zes) for ERA Kromka.")

    for required_cat in (
        "🏛️ ភូមិវិទ្យាកម្ពុជា",
        "📖 អក្សរសាស្ត្រ និងវប្បធម៌",
        "💻 វិទ្យាសាស្ត្រ និងបច្ចេកវិទ្យា",
    ):
        cat_q = db.get_fallback_quizzes(required_cat)
        assert len(cat_q) >= 1, f"Category {required_cat} must have fallback quizzes!"
        logger.info(f"Retrieved {len(cat_q)} fallback quiz(zes) for {required_cat}.")

    all_users = db.get_all_users()
    if all_users:
        assert "Date_Joined" in all_users[0], "get_all_users() must include Date_Joined!"
    logger.info("Database service test passed.\n")


def test_ai_service_fallback_and_validation():
    logger.info("=== 3. Testing AI Service & Strict Validation ===")
    import ai_service

    # Test clean_json_response
    raw_markdown = '```json\n{"question": "សាកល្បង?", "options": ["១", "២", "៣", "៤"], "correct_option_id": 0, "explanation": "ច្បាស់"}\n```'
    cleaned = ai_service.clean_json_response(raw_markdown)
    assert cleaned.startswith("{") and cleaned.endswith("}"), "Markdown fences should be completely stripped!"
    logger.info("Markdown JSON fence stripper: PASSED")

    # Test strict foreign script rejection (Thai, Arabic, Vietnamese) & Quality Gate
    dirty_vn = {"question": "រង្វង់ nền ពណ៌ស?", "options": ["១", "២", "៣", "៤"], "explanation": "ល្អ"}
    assert ai_service.validate_quiz_khmer_purity(dirty_vn) is False, "Must reject Vietnamese characters!"
    dirty_th = {"question": "សំណួរ กษัตริย์?", "options": ["១", "២", "៣", "៤"], "explanation": "ល្អ"}
    assert ai_service.validate_quiz_khmer_purity(dirty_th) is False, "Must reject Thai characters!"
    logger.info("Foreign script purity rejection (VN/TH): PASSED")

    # Test Quality Gate (glitched Latin+Khmer, stacked vowels, self-answering, typo safety, and shuffling)
    assert ai_service.sanitize_khmer_text("ជាធាតុផ្សំនៃនីត្យានុកូលភាព") == "ជាធាតុផ្សំនៃនីត្យានុកូលភាព", "Must preserve valid នៃន..."
    glitch_quiz = {
        "question": "តើរឿងផ្កាស្រពោនឆ្លុះបញ្ចាំងពីអ្វី?",
        "options": ["ក", "ខ", "គ", "ឃ"],
        "correct_option_id": 0,
        "explanation": "រឿងផ្កាស្រពោនរបស់អ្នកនិgetDescription នូ ហាច។",
    }
    ok_glitch, reason_glitch = ai_service.validate_quiz_quality(glitch_quiz)
    assert ok_glitch is False and "glitched" in reason_glitch, f"Must catch joined Latin+Khmer glitch, got {reason_glitch}"

    stacked_vowel_quiz = {
        "question": "តើរាជធានីប្រទេសព្រុយណេឈ្មោះអ្វី?",
        "options": ["បានដាសឺីបេកាវ៉ាន", "ម៉ានីល", "ហ្សាកាតា", "វៀងចន្ទន៍"],
        "correct_option_id": 0,
        "explanation": "រាជធានីរបស់ប្រទេសព្រុយណេគឺទីក្រុងបង់ដាសេរីបេហ្គាវ៉ាន់។",
    }
    ok_stacked, reason_stacked = ai_service.validate_quiz_quality(stacked_vowel_quiz)
    assert ok_stacked is False and "stacked" in reason_stacked, f"Must catch stacked invalid Khmer vowels, got {reason_stacked}"

    self_ans_quiz = {
        "question": "តើប្រទេសសិង្ហបុរីមានរាជធានីឈ្មោះសិង្ហបុរីជាប្រទេសណា?",
        "options": ["សិង្ហបុរី", "ម៉ាឡេស៊ី", "ហ្វីលីពីន", "ព្រុយណេ"],
        "correct_option_id": 0,
        "explanation": "សិង្ហបុរីគឺជារដ្ឋទីក្រុងតែមួយគត់ក្នុងតំបន់អាស៊ាន។",
    }
    ok_self, reason_self = ai_service.validate_quiz_quality(self_ans_quiz)
    assert ok_self is False and reason_self == "self_answering_question", f"Must reject self-answering stem, got {reason_self}"

    sample_shuffle_quiz = {
        "question": "តើស្នាដៃរឿង 'ផ្កាស្រពោន' និពន្ធដោយអ្នកណា?",
        "options": ["លោក នូ ហាច", "លោក ញ៉ុក ថែម", "លោក រីម គីន", "ព្រះភិក្ខុសោម"],
        "correct_option_id": 0,
        "explanation": "រឿងផ្កាស្រពោនត្រូវបាននិពន្ធដោយលោក នូ ហាច នៅឆ្នាំ ១៩៤៧។",
    }
    shuffled = ai_service.shuffle_quiz_options(sample_shuffle_quiz)
    assert shuffled["options"][shuffled["correct_option_id"]] == "លោក នូ ហាច", "Shuffle must preserve correct option!"
    assert ai_service.sanitize_khmer_text("រាជធានីចតុម្មុខ") == "រាជធានីចតុមុខ", "Must auto-fix ចតុម្មុខ typo!"
    alias_conflict_quiz = {
        "question": "តើព្រះមហាក្សត្រខ្មែរអង្គណាដែលបានស្ថាបនាបន្ទាយលង្វែក?",
        "options": ["ព្រះបាទចន្ទរាជា", "ព្រះបាទអង្គចន្ទទី ១", "ព្រះបាទសត្ថាទី ១", "ព្រះបាទជ័យជេដ្ឋាទី ២"],
        "correct_option_id": 1,
        "explanation": "ព្រះបាទអង្គចន្ទទី ១ (ចន្ទរាជា) បានកសាងបន្ទាយលង្វែកនៅឆ្នាំ ១៥២៨។",
    }
    ok_alias, reason_alias = ai_service.validate_quiz_quality(alias_conflict_quiz)
    assert ok_alias is False and reason_alias == "conflicting_alias_options", f"Must reject conflicting alias choices, got {reason_alias}"
    assert ai_service.DEFAULT_MODEL == "gemini-3.5-flash", "Default model must be gemini-3.5-flash!"
    logger.info("Quality Gate, alias conflict guard, typo safety & option shuffling: PASSED")

    # Test semantic & answer-concept deduplication
    hist = [{"q": "តើសាលាភូមិន្ទរដ្ឋបាល ដែលជាគ្រឹះស្ថានបណ្ដុះបណ្ដាលមន្ត្រីរាជការសាធារណៈ ត្រូវបានបង្កើតឡើងដំបូងក្នុងឈ្មោះ 'សាលាក្រមការ' នៅឆ្នាំណា?", "a": "ឆ្នាំ១៩១៤"}]
    paraphrased_q = "តើសាលាភូមិន្ទរដ្ឋបាលត្រូវបានបង្កើតឡើងដំបូងក្នុងឈ្មោះ 'សាលាក្រមការ' នៅឆ្នាំណា?"
    assert ai_service.is_question_duplicate(paraphrased_q, "ឆ្នាំ ១៩១៤", hist) is True, "Must reject paraphrased duplicate!"
    asean_hist = [{"q": "តើប្រទេសសមាជិកអាស៊ានមួយណាដែលមានរាជធានីឈ្មោះថា ណៃពិដោ?", "a": "មីយ៉ាន់ម៉ា"}]
    diff_asean_q = "តើប្រទេសសមាជិកអាស៊ានមួយណាដែលមានរាជធានីឈ្មោះថា វៀងច័ន្ទន៍?"
    assert ai_service.is_question_duplicate(diff_asean_q, "ឡាវ", asean_hist) is False, "Must allow distinct answers!"
    unesco_hist = [{"q": "តើប្រាសាទព្រះវិហារត្រូវបានចុះក្នុងបញ្ជីបេតិកភណ្ឌពិភពលោករបស់ UNESCO នៅឆ្នាំណា?", "a": "ឆ្នាំ ២០០៨"}]
    unesco_2022_q = "តើក្បាច់គុនបុរាណខ្មែរ 'គុនល្បុក្កតោ' ត្រូវបានចុះក្នុងបញ្ជីបេតិកភណ្ឌវប្បធម៌អរូបីនៃមនុស្សជាតិរបស់ UNESCO នៅឆ្នាំណា?"
    assert ai_service.is_question_duplicate(unesco_2022_q, "ឆ្នាំ ២០២២", unesco_hist) is False, "Must distinguish different numeric years!"
    logger.info("Semantic + answer deduplication check (incl. numeric year distinction): PASSED")

    # Test non-repeating shuffled subtopic deck
    era_cat = "🎓 ត្រៀមមន្ត្រីក្រមការ (ភូមិន្ទរដ្ឋបាល)"
    total_era_subtopics = len(ai_service.CATEGORY_SUBTOPICS[era_cat])
    drawn = [ai_service._pop_next_subtopic(888888888, era_cat) for _ in range(total_era_subtopics)]
    assert len(set(drawn)) == total_era_subtopics, "Subtopic deck must yield all unique topics before repeating!"
    logger.info(f"Shuffled non-repeating subtopic deck ({total_era_subtopics}/{total_era_subtopics} unique): PASSED")

    # Test quiz generation (either through Gemini or fallback) for ERA Kromka
    quiz = ai_service.generate_quiz(category="🎓 ត្រៀមមន្ត្រីក្រមការ (ភូមិន្ទរដ្ឋបាល)", difficulty="🟡 មធ្យម")
    assert "question" in quiz, "Quiz missing 'question' key"
    assert "options" in quiz and len(quiz["options"]) == 4, "Quiz options must have 4 items"
    assert "correct_option_id" in quiz and quiz["correct_option_id"] in (0, 1, 2, 3), "Invalid correct_option_id"
    assert "explanation" in quiz, "Quiz missing 'explanation' key"
    q_ok, q_err = ai_service.validate_quiz_quality(quiz)
    assert q_ok is True, f"Generated quiz must pass Quality Gate ({q_err})!"

    logger.info(f"Quiz Generation result: Category='{quiz.get('category')}', is_fallback={quiz.get('is_fallback')}")
    logger.info(f"Question: {quiz['question']}")
    for i, opt in enumerate(quiz['options']):
        mark = "✓" if i == quiz["correct_option_id"] else " "
        logger.info(f"  [{mark}] Option {i}: {opt}")
    logger.info(f"Explanation: {quiz['explanation']}")
    logger.info("AI service test passed.\n")


def test_bot_cooldown_and_leaderboard():
    logger.info("=== 4. Testing Bot Cooldown & Leaderboard Formatter ===")
    import bot_service

    test_user_id = 999999999

    # Test Cooldown
    allowed_1, remaining_1 = bot_service.check_and_set_cooldown(test_user_id)
    assert allowed_1 is True, "First call must be allowed"
    allowed_2, remaining_2 = bot_service.check_and_set_cooldown(test_user_id)
    assert allowed_2 is False, "Second rapid call must be blocked by cooldown"
    assert remaining_2 > 0, "Remaining seconds must be greater than 0"
    logger.info(f"Cooldown check: First={allowed_1}, Second={allowed_2} (Wait {remaining_2}s) -> PASSED")

    # Test Auto-Next toggle & poll action keyboards (without writing test user ID to live Sheet)
    assert bot_service.is_user_auto_next(test_user_id) is True, "Auto-Next should default to True"
    toggled_off = bot_service.toggle_user_auto_next(test_user_id, persist=False)
    assert toggled_off is False, "Toggle should turn Auto-Next False"
    kb_off = bot_service.create_poll_action_keyboard("era", "medium", test_user_id, score=250)
    assert any("បើក Auto" in btn.text for row in kb_off.keyboard for btn in row), "Paused poll keyboard must show បើក Auto"
    assert any("250" in btn.text for row in kb_off.keyboard for btn in row), "Poll keyboard must show live score badge"
    toggled_on = bot_service.toggle_user_auto_next(test_user_id, persist=False)
    assert toggled_on is True, "Toggle should turn Auto-Next back to True"
    kb_on = bot_service.create_poll_action_keyboard("era", "medium", test_user_id, score=260)
    assert any("បិទ Auto" in btn.text for row in kb_on.keyboard for btn in row), "Active poll keyboard must show បិទ Auto"
    logger.info("Auto-Next toggle & poll keyboard checks: PASSED")

    # Test Markdown escaping & bounded _active_polls memory cap
    escaped = bot_service.escape_markdown("Ly_Nouphoeung *Admin* `code` [link]\\")
    assert "\\_" in escaped and "\\*" in escaped and "\\`" in escaped and "\\[" in escaped
    assert not escaped.endswith("\\"), "Trailing backslash must be stripped to protect closing Markdown entities!"
    for idx in range(bot_service.MAX_ACTIVE_POLLS + 25):
        bot_service._register_active_poll(f"test_poll_{idx}", {"correct_option_id": 0})
    assert len(bot_service._active_polls) <= bot_service.MAX_ACTIVE_POLLS, "_active_polls must not exceed MAX_ACTIVE_POLLS!"
    bot_service._active_polls.clear()
    logger.info("Markdown escaping & bounded _active_polls memory cap: PASSED")

    # Test difficulty-tiered points, Mock Exam summary & Review Wrong Answers bank
    assert bot_service.get_points_for_difficulty("easy") == 10
    assert bot_service.get_points_for_difficulty("medium") == 15
    assert bot_service.get_points_for_difficulty("hard") == 20
    main_kb = bot_service.create_main_menu_keyboard()
    main_btn_texts = [btn.text for row in main_kb.keyboard for btn in row]
    assert any("Mock Exam" in t for t in main_btn_texts), "Main menu must include Mock Exam button"
    assert any("រំលឹកសំណួរធ្លាប់ខុស" in t for t in main_btn_texts), "Main menu must include Review Mistakes button"

    mock_summary = bot_service.build_mock_exam_summary({
        "cat_key": "era",
        "total": 10,
        "correct": 8,
        "start_time": time.time() - 95,
        "wrong_items": [
            {"question": "តើសាលាភូមិន្ទរដ្ឋបាលបង្កើតឡើងនៅឆ្នាំណា?", "correct_answer": "ឆ្នាំ ១៩១៤", "explanation": "..."}
        ]
    }, bonus_points=20)
    assert "8 / 10" in mock_summary and "80.0%" in mock_summary and "+20" in mock_summary

    # Test Daily Streak calculation & in-memory User_Mistakes record/remove
    import db_service
    from datetime import timedelta
    today_s = datetime.now().strftime("%Y-%m-%d")
    yest_s = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    assert db_service.DatabaseService._compute_next_streak("", 0)[0] == 1
    assert db_service.DatabaseService._compute_next_streak(today_s, 3)[0] == 3
    assert db_service.DatabaseService._compute_next_streak(yest_s, 3)[0] == 4

    cnt1 = db_service.db.record_user_mistake(test_user_id, {
        "category": "🎓 ត្រៀមមន្ត្រីក្រមការ (ភូមិន្ទរដ្ឋបាល)",
        "question": "សំណួរសាកល្បងរំលឹក?",
        "options": ["ក", "ខ", "គ", "ឃ"],
        "correct_option_id": 1,
        "explanation": "ពន្យល់សាកល្បង។"
    }, persist=False)
    assert cnt1 >= 1
    cnt2 = db_service.db.remove_user_mistake(test_user_id, "សំណួរសាកល្បងរំលឹក?", persist=False)
    assert cnt2 == cnt1 - 1
    logger.info("Tiered scoring, Daily Streak, Mock Exam summary & Review Mistakes bank: PASSED")

    # Test Leaderboard formatting in Khmer
    lb_text = bot_service.build_leaderboard_text(user_id=test_user_id)
    assert "តារាងពិន្ទុ" in lb_text, "Leaderboard header missing"
    assert "ព័ត៌មានផ្ទាល់ខ្លួនរបស់អ្នក" in lb_text, "User personal stats section missing"
    logger.info("Leaderboard message format:\n" + lb_text)
    logger.info("Bot logic test passed.\n")


def test_runtime_and_streamlit_ui():
    logger.info("=== 5. Testing Unified Runtime Scheduler & Headless Streamlit Admin UI ===")
    os.environ["DISABLE_AUTO_BOT_START"] = "1"
    import runtime_service

    rt1 = runtime_service.get_runtime()
    rt2 = runtime_service.get_runtime()
    assert rt1 is rt2, "get_runtime() must return the same process-wide singleton!"
    assert rt1.scheduler.running is True, "APScheduler must be running in background!"

    # Test brute-force login rate limiter & reset
    runtime_service.record_login_attempt(success=True)
    for _ in range(runtime_service.MAX_FAILED_ATTEMPTS):
        runtime_service.record_login_attempt(success=False)
    locked, wait_s = runtime_service.check_login_lockout()
    assert locked is True and wait_s > 0, "Login must lock out after MAX_FAILED_ATTEMPTS!"
    runtime_service.record_login_attempt(success=True)
    locked_after, _ = runtime_service.check_login_lockout()
    assert locked_after is False, "Successful login reset must clear lockout!"
    logger.info("Unified runtime scheduler & login brute-force rate limiter: PASSED")

    # Headless Streamlit AppTest verification (login screen + authenticated 8-tab dashboard)
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file("app.py", default_timeout=30)
    at.run()
    assert not at.exception, f"Streamlit login screen threw exception: {at.exception}"

    at.session_state["authenticated"] = True
    at.run()
    assert not at.exception, f"Authenticated Streamlit Admin Dashboard threw exception: {at.exception}"
    assert len(at.tabs) == 8, f"Expected 8 Admin tabs, got {len(at.tabs)}"
    logger.info("Headless Streamlit AppTest (Login + 8 Admin Tabs): PASSED\n")


def run_all():
    logger.info("Starting Telegram Quiz Bot Verification Suite...")
    start_time = time.time()
    try:
        test_environment()
        test_database_service()
        test_ai_service_fallback_and_validation()
        test_bot_cooldown_and_leaderboard()
        test_runtime_and_streamlit_ui()
        elapsed = time.time() - start_time
        logger.info(f"🎉 ALL TESTS COMPLETED SUCCESSFULLY IN {elapsed:.2f}s!")
    except Exception as e:
        logger.error(f"❌ TEST SUITE FAILED: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    run_all()

