"""
Process-wide Background Runtime & Security Helpers.
Manages the shared APScheduler singleton (so scheduled auto-quiz broadcasts run
on cloud container boot even before any browser opens Streamlit) and global
Admin Dashboard login brute-force rate limiting.
"""

import time
import logging
import threading
from datetime import datetime
from typing import Optional, Tuple

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from db_service import db
from bot_service import bot_manager

logger = logging.getLogger("runtime_service")


class SystemRuntime:
    """Process-wide singleton holding APScheduler and coordinating background jobs."""

    def __init__(self):
        self.scheduler: BackgroundScheduler = BackgroundScheduler(daemon=True)
        self.scheduler_running = False
        self.last_auto_broadcast_time: Optional[datetime] = None
        self.last_auto_broadcast_status: str = "មិនទាន់ដំណើរការ"
        self._lock = threading.Lock()
        self._init_scheduler()

    def _init_scheduler(self):
        """Initialize APScheduler and register the auto-quiz job."""
        with self._lock:
            if not self.scheduler.running:
                self.scheduler.start()
                self.scheduler_running = True
                logger.info("APScheduler initialized and started in background.")

        self.sync_schedule_from_db()

    def auto_quiz_job(self):
        """Job executed by APScheduler to broadcast quizzes automatically."""
        logger.info("APScheduler triggered auto_quiz_job...")
        enabled_str = db.get_setting("AUTO_QUIZ_ENABLED", "false").lower()
        if enabled_str not in ("true", "1", "yes"):
            logger.info("Auto quiz is disabled in settings. Skipping broadcast.")
            self.last_auto_broadcast_status = f"ផ្អាក (Disabled) នៅម៉ោង {datetime.now().strftime('%H:%M:%S')}"
            return

        if not bot_manager.is_running:
            logger.warning("Auto quiz triggered while bot is offline. Skipping broadcast.")
            self.last_auto_broadcast_status = f"រំលង (Bot Offline) នៅម៉ោង {datetime.now().strftime('%H:%M:%S')}"
            return

        category = db.get_setting("AUTO_QUIZ_CATEGORY", "📚 ចំណេះដឹងទូទៅ")
        result = bot_manager.broadcast_quiz(category=category, difficulty="🟡 មធ្យម")
        self.last_auto_broadcast_time = datetime.now()
        self.last_auto_broadcast_status = (
            f"បានផ្ញើទៅ {result.get('sent', 0)} នាក់ (បរាជ័យ {result.get('failed', 0)} នាក់) នៅ "
            f"{self.last_auto_broadcast_time.strftime('%Y-%m-%d %H:%M:%S')}"
        )
        logger.info(f"Auto quiz broadcast completed: {self.last_auto_broadcast_status}")

    def sync_schedule_from_db(self):
        """Read settings from Google Sheets and reconfigure the APScheduler job."""
        with self._lock:
            try:
                enabled_str = db.get_setting("AUTO_QUIZ_ENABLED", "false").lower()
                enabled = enabled_str in ("true", "1", "yes")

                interval_str = db.get_setting("AUTO_QUIZ_INTERVAL_HOURS", "2")
                try:
                    interval_hours = float(interval_str)
                    if interval_hours <= 0:
                        interval_hours = 2.0
                except ValueError:
                    interval_hours = 2.0

                job_id = "auto_quiz_broadcast"
                if self.scheduler.get_job(job_id):
                    self.scheduler.remove_job(job_id)

                if enabled and bot_manager.is_running:
                    self.scheduler.add_job(
                        self.auto_quiz_job,
                        trigger=IntervalTrigger(hours=interval_hours),
                        id=job_id,
                        name="Auto Khmer Quiz Broadcast",
                        replace_existing=True
                    )
                    logger.info(f"APScheduler configured: Every {interval_hours} hour(s) [Active]")
                else:
                    logger.info("APScheduler auto quiz broadcast job is currently paused/disabled.")

            except Exception as e:
                logger.error(f"Error configuring scheduler job: {e}")


_runtime_instance: Optional[SystemRuntime] = None
_runtime_singleton_lock = threading.Lock()


def get_runtime() -> SystemRuntime:
    """Return the process-wide SystemRuntime singleton (thread-safe across cloud_entry and Streamlit)."""
    global _runtime_instance
    if _runtime_instance is None:
        with _runtime_singleton_lock:
            if _runtime_instance is None:
                _runtime_instance = SystemRuntime()
    return _runtime_instance


# ==============================================================
# ADMIN LOGIN BRUTE-FORCE RATE LIMITER (Process-Wide)
# ==============================================================

_login_lock = threading.Lock()
_failed_login_attempts: int = 0
_lockout_until_ts: float = 0.0
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_SECONDS = 60.0


def check_login_lockout() -> Tuple[bool, int]:
    """Return (is_locked_out, remaining_seconds)."""
    with _login_lock:
        now = time.time()
        if now < _lockout_until_ts:
            return True, int(_lockout_until_ts - now) + 1
        return False, 0


def record_login_attempt(success: bool) -> Tuple[int, int]:
    """
    Record an Admin login attempt.
    Returns (remaining_attempts_before_lockout, lockout_seconds_if_triggered).
    """
    global _failed_login_attempts, _lockout_until_ts
    with _login_lock:
        if success:
            _failed_login_attempts = 0
            _lockout_until_ts = 0.0
            return MAX_FAILED_ATTEMPTS, 0

        _failed_login_attempts += 1
        if _failed_login_attempts >= MAX_FAILED_ATTEMPTS:
            _lockout_until_ts = time.time() + LOCKOUT_SECONDS
            _failed_login_attempts = 0
            logger.warning(f"Admin login locked out for {int(LOCKOUT_SECONDS)}s after repeated failed attempts.")
            return 0, int(LOCKOUT_SECONDS)

        return MAX_FAILED_ATTEMPTS - _failed_login_attempts, 0
