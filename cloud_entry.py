"""
Cloud Entrypoint for Render / Railway / Docker deployments.
Starts the Telegram Bot polling thread immediately on container boot (without
waiting for a browser WebSocket connection) and then launches the Streamlit Admin UI.
"""

import os
import sys
import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] (%(name)s) %(message)s"
)
logger = logging.getLogger("cloud_entry")


def main():
    # 1. Start Telegram Bot & APScheduler runtime immediately on container boot
    try:
        from bot_service import bot_manager
        from runtime_service import get_runtime

        token = bot_manager.get_token()
        if token:
            ok, msg = bot_manager.start()
            logger.info(f"Cloud boot Telegram Bot start: {ok} ({msg})")
        else:
            logger.warning("No TELEGRAM_BOT_TOKEN found on cloud boot; waiting for Admin UI setup.")

        runtime = get_runtime()
        runtime.sync_schedule_from_db()
        logger.info("Cloud boot SystemRuntime scheduler synchronized.")
    except Exception as e:
        logger.error(f"Error starting Telegram Bot / Scheduler on cloud boot: {e}", exc_info=True)

    # 2. Launch Streamlit Web Server bound to cloud $PORT
    port = os.getenv("PORT", "8501")
    from streamlit.web import cli as stcli

    sys.argv = [
        "streamlit",
        "run",
        "app.py",
        f"--server.port={port}",
        "--server.address=0.0.0.0",
        "--server.headless=true",
        "--server.fileWatcherType=none",
    ]
    sys.exit(stcli.main())


if __name__ == "__main__":
    main()
