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
    logger.info("Database service test passed.\n")


def test_ai_service_fallback_and_validation():
    logger.info("=== 3. Testing AI Service & Strict Validation ===")
    import ai_service

    # Test clean_json_response
    raw_markdown = '```json\n{"question": "សាកល្បង?", "options": ["១", "២", "៣", "៤"], "correct_option_id": 0, "explanation": "ច្បាស់"}\n```'
    cleaned = ai_service.clean_json_response(raw_markdown)
    assert cleaned.startswith("{") and cleaned.endswith("}"), "Markdown fences should be completely stripped!"
    logger.info("Markdown JSON fence stripper: PASSED")

    # Test strict foreign script rejection (Thai, Arabic, Vietnamese)
    dirty_vn = {"question": "រង្វង់ nền ពណ៌ស?", "options": ["១", "២", "៣", "៤"], "explanation": "ល្អ"}
    assert ai_service.validate_quiz_khmer_purity(dirty_vn) is False, "Must reject Vietnamese characters!"
    dirty_th = {"question": "សំណួរ กษัตริย์?", "options": ["១", "២", "៣", "៤"], "explanation": "ល្អ"}
    assert ai_service.validate_quiz_khmer_purity(dirty_th) is False, "Must reject Thai characters!"
    logger.info("Foreign script purity rejection (VN/TH): PASSED")

    # Test semantic & answer-concept deduplication
    hist = [{"q": "តើសាលាភូមិន្ទរដ្ឋបាល ដែលជាគ្រឹះស្ថានបណ្ដុះបណ្ដាលមន្ត្រីរាជការសាធារណៈ ត្រូវបានបង្កើតឡើងដំបូងក្នុងឈ្មោះ 'សាលាក្រមការ' នៅឆ្នាំណា?", "a": "ឆ្នាំ១៩១៤"}]
    paraphrased_q = "តើសាលាភូមិន្ទរដ្ឋបាលត្រូវបានបង្កើតឡើងដំបូងក្នុងឈ្មោះ 'សាលាក្រមការ' នៅឆ្នាំណា?"
    assert ai_service.is_question_duplicate(paraphrased_q, "ឆ្នាំ ១៩១៤", hist) is True, "Must reject paraphrased duplicate!"
    asean_hist = [{"q": "តើប្រទេសសមាជិកអាស៊ានមួយណាដែលមានរាជធានីឈ្មោះថា ណៃពិដោ?", "a": "មីយ៉ាន់ម៉ា"}]
    diff_asean_q = "តើប្រទេសសមាជិកអាស៊ានមួយណាដែលមានរាជធានីឈ្មោះថា វៀងច័ន្ទន៍?"
    assert ai_service.is_question_duplicate(diff_asean_q, "ឡាវ", asean_hist) is False, "Must allow distinct answers!"
    logger.info("Semantic + answer deduplication check: PASSED")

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
    assert ai_service.validate_quiz_khmer_purity(quiz) is True, "Generated quiz must pass Khmer purity!"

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

    # Test Auto-Next toggle & poll action keyboards
    assert bot_service.is_user_auto_next(test_user_id) is True, "Auto-Next should default to True"
    toggled_off = bot_service.toggle_user_auto_next(test_user_id)
    assert toggled_off is False, "Toggle should turn Auto-Next False"
    kb_off = bot_service.create_poll_action_keyboard("era", "medium", test_user_id, score=250)
    assert any("បើក Auto" in btn.text for row in kb_off.keyboard for btn in row), "Paused poll keyboard must show បើក Auto"
    assert any("250" in btn.text for row in kb_off.keyboard for btn in row), "Poll keyboard must show live score badge"
    toggled_on = bot_service.toggle_user_auto_next(test_user_id)
    assert toggled_on is True, "Toggle should turn Auto-Next back to True"
    kb_on = bot_service.create_poll_action_keyboard("era", "medium", test_user_id, score=260)
    assert any("បិទ Auto" in btn.text for row in kb_on.keyboard for btn in row), "Active poll keyboard must show បិទ Auto"
    logger.info("Auto-Next toggle & poll keyboard checks: PASSED")

    # Test Leaderboard formatting in Khmer
    lb_text = bot_service.build_leaderboard_text(user_id=test_user_id)
    assert "តារាងពិន្ទុ" in lb_text, "Leaderboard header missing"
    assert "ព័ត៌មានផ្ទាល់ខ្លួនរបស់អ្នក" in lb_text, "User personal stats section missing"
    logger.info("Leaderboard message format:\n" + lb_text)
    logger.info("Bot logic test passed.\n")


def run_all():
    logger.info("Starting Telegram Quiz Bot Verification Suite...")
    start_time = time.time()
    try:
        test_environment()
        test_database_service()
        test_ai_service_fallback_and_validation()
        test_bot_cooldown_and_leaderboard()
        elapsed = time.time() - start_time
        logger.info(f"🎉 ALL TESTS COMPLETED SUCCESSFULLY IN {elapsed:.2f}s!")
    except Exception as e:
        logger.error(f"❌ TEST SUITE FAILED: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    run_all()

