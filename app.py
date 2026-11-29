"""
Streamlit Web Admin Dashboard & Telegram Quiz Bot Controller.
Combines dark-mode Khmer royal aesthetics, background bot polling lifecycle,
APScheduler for automated quiz broadcasting, and Google Sheets synchronization.
"""

import os
import sys
import time
import logging
from datetime import datetime
from typing import Optional

import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

# Local application services
from db_service import db
import ai_service
from bot_service import bot_manager, build_leaderboard_text

# Load environment configuration
load_dotenv()

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] (%(name)s) %(message)s"
)
logger = logging.getLogger("app")

# Admin authentication configuration
# Admin authentication configuration
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "your_password")

# Expanded 9 Khmer Quiz Categories (Includes ERA Kromka Civil Servant Exam)
ALL_QUIZ_CATEGORIES = [
    "🎓 ត្រៀមមន្ត្រីក្រមការ (ភូមិន្ទរដ្ឋបាល)",
    "🗿 ប្រវត្តិសាស្ត្រខ្មែរ",
    "⚖️ ច្បាប់ និងរដ្ឋបាល",
    "🏛️ ភូមិវិទ្យាកម្ពុជា",
    "📖 អក្សរសាស្ត្រ និងវប្បធម៌",
    "💻 វិទ្យាសាស្ត្រ និងបច្ចេកវិទ្យា",
    "🌏 អាស៊ាន និងពិភពលោក",
    "📚 ចំណេះដឹងទូទៅ",
    "🎲 សំណួរចម្រុះ"
]


# ==============================================================
# SCHEDULER & BACKGROUND RUNTIME MANAGER (Streamlit Singleton)
# ==============================================================

class SystemRuntime:
    """Persistent singleton holding the APScheduler and coordinating background jobs."""

    def __init__(self):
        self.scheduler: BackgroundScheduler = BackgroundScheduler(daemon=True)
        self.scheduler_running = False
        self.last_auto_broadcast_time: Optional[datetime] = None
        self.last_auto_broadcast_status: str = "មិនទាន់ដំណើរការ"
        self._init_scheduler()

    def _init_scheduler(self):
        """Initialize APScheduler and register the auto-quiz job."""
        if not self.scheduler.running:
            self.scheduler.start()
            self.scheduler_running = True
            logger.info("APScheduler initialized and started in background.")

        # Sync schedule from database settings
        self.sync_schedule_from_db()

    def auto_quiz_job(self):
        """Job executed by APScheduler to broadcast quizzes automatically."""
        logger.info("APScheduler triggered auto_quiz_job...")
        enabled_str = db.get_setting("AUTO_QUIZ_ENABLED", "false").lower()
        if enabled_str not in ("true", "1", "yes"):
            logger.info("Auto quiz is disabled in settings. Skipping broadcast.")
            self.last_auto_broadcast_status = f"ផ្អាក (Disabled) នៅម៉ោង {datetime.now().strftime('%H:%M:%S')}"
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

            # Remove existing job if present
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


@st.cache_resource
def get_system_runtime() -> SystemRuntime:
    """Streamlit cache_resource ensures the bot and scheduler initialize once and persist."""
    logger.info("Instantiating Streamlit cached SystemRuntime singleton...")
    runtime = SystemRuntime()

    # Automatically attempt to start bot on application launch if token is set
    token = bot_manager.get_token()
    if token:
        success, msg = bot_manager.start()
        logger.info(f"Initial Bot startup: {success} ({msg})")
        runtime.sync_schedule_from_db()
    else:
        logger.warning("No TELEGRAM_BOT_TOKEN found on initial startup.")

    return runtime


# Initialize background runtime
runtime = get_system_runtime()


# ==============================================================
# STREAMLIT UI CONFIGURATION & AUTHENTIC KHMER THEME STYLING
# ==============================================================

st.set_page_config(
    page_title="Telegram Quiz Bot Admin",
    page_icon="🇰🇭",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Custom Dark Mode with Khmer Royal Gold & Midnight Slate Aesthetics
st.markdown("""
<style>
    @import url('https://fonts.googleapis.com/css2?family=Kantumruy+Pro:wght@300;400;500;600;700&family=Moul&display=swap');

    html, body, p, label, input, select, textarea, .stMarkdown, .stText, h1, h2, h3, h4, h5, h6 {
        font-family: 'Kantumruy Pro', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    }

    /* Protect Streamlit & Glide Data Grid Material Icons from font overrides */
    [data-testid="stIconMaterial"], 
    .material-symbols-rounded, 
    .material-symbols-outlined, 
    .material-symbols-sharp, 
    .material-icons, 
    [class*="material-symbols"], 
    [class*="material-icons"],
    [data-baseweb="icon"] {
        font-family: 'Material Symbols Rounded', 'Material Symbols Outlined', 'Material Icons' !important;
        font-feature-settings: 'liga' 1 !important;
    }

    /* Overall Dark Theme Background */
    .stApp {
        background-color: #070B14 !important;
        color: #F8FAFC !important;
    }

    /* Strict Dark Sidebar with High-Contrast Typography */
    [data-testid="stSidebar"], section[data-testid="stSidebar"] {
        background-color: #0D1424 !important;
        border-right: 1px solid rgba(245, 158, 11, 0.25) !important;
    }
    [data-testid="stSidebar"] * {
        color: #F1F5F9 !important;
    }
    [data-testid="stSidebar"] hr {
        border-color: rgba(245, 158, 11, 0.25) !important;
    }
    [data-testid="stSidebar"] button {
        background-color: #1A243B !important;
        color: #FFFFFF !important;
        border: 1px solid rgba(245, 158, 11, 0.35) !important;
        font-weight: 600 !important;
        transition: all 0.2s ease-in-out;
    }
    [data-testid="stSidebar"] button:hover {
        background-color: #263554 !important;
        border-color: #F59E0B !important;
        color: #FBBF24 !important;
    }
    [data-testid="stSidebar"] button:disabled {
        background-color: rgba(26, 36, 59, 0.35) !important;
        color: #64748B !important;
        border: 1px solid rgba(255, 255, 255, 0.08) !important;
        cursor: not-allowed !important;
        box-shadow: none !important;
        opacity: 0.55 !important;
    }

    /* Top Khmer Branding Header */
    .khmer-hero-banner {
        background: linear-gradient(135deg, rgba(26, 36, 60, 0.85) 0%, rgba(13, 20, 36, 0.95) 100%);
        border: 1px solid rgba(245, 158, 11, 0.35);
        border-radius: 16px;
        padding: 24px 30px;
        margin-bottom: 25px;
        box-shadow: 0 10px 30px rgba(0, 0, 0, 0.5), inset 0 1px 0 rgba(245, 158, 11, 0.25);
        display: flex;
        align-items: center;
        justify-content: space-between;
    }
    .khmer-hero-title {
        font-family: 'Kantumruy Pro', sans-serif;
        font-size: 1.85rem;
        font-weight: 700;
        color: #FEF3C7 !important;
        margin: 0;
        text-shadow: 0 2px 10px rgba(245, 158, 11, 0.35);
    }
    .khmer-hero-subtitle {
        color: #CBD5E1 !important;
        font-size: 0.96rem;
        margin-top: 6px;
    }

    /* Metric Card Styling with Royal Khmer Gold Trim */
    .metric-card {
        background: linear-gradient(135deg, #131B2E 0%, #0D1424 100%);
        border: 1px solid rgba(245, 158, 11, 0.3);
        border-radius: 14px;
        padding: 22px 18px;
        box-shadow: 0 8px 24px rgba(0, 0, 0, 0.4);
        text-align: center;
        transition: all 0.25s ease-in-out;
        position: relative;
        overflow: hidden;
    }
    .metric-card:hover {
        transform: translateY(-4px);
        border-color: #F59E0B;
        box-shadow: 0 12px 30px rgba(245, 158, 11, 0.3);
    }
    .metric-title {
        color: #E2E8F0 !important;
        font-size: 0.94rem;
        font-weight: 600;
        margin-bottom: 10px;
        letter-spacing: 0.3px;
    }
    .metric-value {
        color: #FFFFFF !important;
        font-size: 2.2rem;
        font-weight: 700;
        text-shadow: 0 2px 8px rgba(0,0,0,0.5);
    }

    /* All Input Fields & Select Boxes in Dark Mode */
    input, textarea, [data-baseweb="input"], [data-baseweb="select"] {
        background-color: #131B2E !important;
        color: #FFFFFF !important;
        border: 1px solid #334155 !important;
        border-radius: 8px !important;
    }
    input:focus, textarea:focus {
        border-color: #F59E0B !important;
        box-shadow: 0 0 10px rgba(245, 158, 11, 0.35) !important;
    }

    /* Crisp High-Contrast Widget Labels */
    label, [data-testid="stWidgetLabel"] p, .stMarkdown p {
        color: #F1F5F9 !important;
        font-size: 0.98rem !important;
        font-weight: 600 !important;
    }
    h1, h2, h3, h4, h5, h6 {
        color: #FEF3C7 !important;
        font-family: 'Kantumruy Pro', sans-serif !important;
        font-weight: 700 !important;
    }

    /* Status Badges */
    .badge-online {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        background: rgba(16, 185, 129, 0.2);
        color: #34D399 !important;
        padding: 6px 14px;
        border-radius: 30px;
        font-size: 0.9rem;
        font-weight: 700;
        border: 1px solid rgba(16, 185, 129, 0.5);
        box-shadow: 0 0 14px rgba(16, 185, 129, 0.3);
    }
    .badge-offline {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        background: rgba(239, 68, 68, 0.2);
        color: #F87171 !important;
        padding: 6px 14px;
        border-radius: 30px;
        font-size: 0.9rem;
        font-weight: 700;
        border: 1px solid rgba(239, 68, 68, 0.5);
        box-shadow: 0 0 14px rgba(239, 68, 68, 0.3);
    }

    /* Profile Badge */
    .khmer-badge {
        display: inline-block;
        padding: 4px 10px;
        border-radius: 8px;
        font-size: 0.85rem;
        font-weight: 600;
        background: rgba(245, 158, 11, 0.2);
        color: #FBBF24 !important;
        border: 1px solid rgba(245, 158, 11, 0.4);
    }

    /* Streamlit Tab Enhancements */
    .stTabs [data-baseweb="tab-list"] {
        gap: 8px;
        background-color: rgba(13, 20, 36, 0.8) !important;
        padding: 8px 12px;
        border-radius: 12px;
        border: 1px solid #1E293B;
    }
    .stTabs [data-baseweb="tab"] {
        border-radius: 8px;
        color: #94A3B8 !important;
        font-weight: 500;
        padding: 8px 16px;
    }
    .stTabs [aria-selected="true"] {
        background-color: rgba(245, 158, 11, 0.2) !important;
        color: #FBBF24 !important;
        font-weight: 700 !important;
        border: 1px solid rgba(245, 158, 11, 0.45) !important;
    }

    /* Streamlit Dataframe Glide-Data-Grid Popover & Tooltip Fixes */
    [data-baseweb="popover"], [data-baseweb="menu"], ul[role="listbox"], [data-testid="stPopoverBody"] {
        background-color: #0F172A !important;
        border: 1px solid rgba(245, 158, 11, 0.4) !important;
        border-radius: 10px !important;
        box-shadow: 0 10px 30px rgba(0, 0, 0, 0.8) !important;
        color: #F1F5F9 !important;
    }
    [data-baseweb="menu"] li {
        background-color: transparent !important;
        color: #F1F5F9 !important;
        font-size: 0.88rem !important;
    }
    [data-baseweb="menu"] li:hover {
        background-color: rgba(245, 158, 11, 0.18) !important;
        color: #FBBF24 !important;
    }
    div[data-testid="stDataFrame"] {
        border: 1px solid rgba(245, 158, 11, 0.25) !important;
        border-radius: 10px !important;
        overflow: hidden;
        background-color: #0D1424 !important;
    }
</style>
""", unsafe_allow_html=True)


# ==============================================================
# AUTHENTICATION GATEWAY
# ==============================================================

if "authenticated" not in st.session_state:
    st.session_state.authenticated = False

def render_login_screen():
    st.markdown("<br><br>", unsafe_allow_html=True)
    col1, col2, col3 = st.columns([1, 2, 1])
    with col2:
        st.markdown("""
        <div style="text-align: center; padding: 35px; background: linear-gradient(135deg, #131a2c 0%, #0c1220 100%); border-radius: 20px; border: 1px solid rgba(245, 158, 11, 0.3); box-shadow: 0 12px 40px rgba(0,0,0,0.6);">
            <div style="font-size: 3rem; margin-bottom: 10px;">🇰🇭</div>
            <h2 style="color: #fef3c7; margin-bottom: 6px; font-weight: 700;">ប្រព័ន្ធគ្រប់គ្រង Quiz Bot</h2>
            <p style="color: #94a3b8; font-size: 0.95rem;">សូមបញ្ចូលលេខកូដសម្ងាត់ Admin ដើម្បីចូលប្រើប្រាស់</p>
        </div>
        """, unsafe_allow_html=True)
        st.markdown("<br>", unsafe_allow_html=True)

        pwd = st.text_input("🔑 លេខកូដសម្ងាត់ (Admin Password)", type="password", key="login_pwd")
        if st.button("🚪 ចូលប្រព័ន្ធ (Login)", use_container_width=True, type="primary"):
            if pwd == ADMIN_PASSWORD:
                st.session_state.authenticated = True
                st.success("ចូលប្រព័ន្ធបានជោគជ័យ! 🎉")
                st.rerun()
            else:
                st.error("❌ លេខកូដសម្ងាត់មិនត្រឹមត្រូវឡើយ! សូមព្យាយាមម្តងទៀត។")

if not st.session_state.authenticated:
    render_login_screen()
    st.stop()


# ==============================================================
# SIDEBAR CONTROLLER & DIAGNOSTICS
# ==============================================================

with st.sidebar:
    st.markdown("""
    <div style="display: flex; align-items: center; gap: 10px; margin-bottom: 15px;">
        <span style="font-size: 2rem;">🇰🇭</span>
        <div>
            <div style="font-weight: 700; color: #fef3c7; font-size: 1.18rem; letter-spacing: 0.3px;">Quiz Bot Admin</div>
            <div style="font-size: 0.82rem; color: #E2E8F0; font-weight: 500;">ប្រព័ន្ធគ្រប់គ្រងកម្រិតជាតិ 🇰🇭</div>
        </div>
    </div>
    """, unsafe_allow_html=True)
    st.markdown("---")

    # Unified single-source-of-truth bot status
    bot_is_online = bot_manager.is_running
    if bot_is_online:
        st.markdown('<span class="badge-online">🟢 BOT ONLINE (កំពុងដំណើរការ)</span>', unsafe_allow_html=True)
    else:
        st.markdown('<span class="badge-offline">🔴 BOT OFFLINE (បានផ្អាក)</span>', unsafe_allow_html=True)

    if not bot_is_online and bot_manager.last_error:
        st.markdown(f"<div style='color: #F87171; font-size: 0.8rem; margin-top: 6px;'>⚠️ {bot_manager.last_error}</div>", unsafe_allow_html=True)

    st.markdown("<br>", unsafe_allow_html=True)

    # Bot Control Actions
    col_sb1, col_sb2 = st.columns(2)
    with col_sb1:
        if st.button("▶️ ចាប់ផ្តើម", disabled=bot_is_online, use_container_width=True):
            with st.spinner("កំពុងចាប់ផ្តើម Bot..."):
                ok, msg = bot_manager.start()
                runtime.sync_schedule_from_db()
                if ok:
                    st.success("Bot បានចាប់ផ្តើម!")
                else:
                    st.error(f"បរាជ័យ: {msg}")
                time.sleep(1)
                st.rerun()
    with col_sb2:
        if st.button("⏹️ បញ្ឈប់", disabled=not bot_is_online, use_container_width=True):
            with st.spinner("កំពុងបញ្ឈប់ Bot..."):
                bot_manager.stop()
                runtime.sync_schedule_from_db()
                st.warning("Bot ត្រូវបានបញ្ឈប់!")
                time.sleep(1)
                st.rerun()

    # Restart Bot Button
    if st.button("🔄 Restart / Reload Bot", use_container_width=True, type="secondary"):
        with st.spinner("កំពុងដំណើរការ Bot ឡើងវិញ..."):
            ok, msg = bot_manager.restart()
            runtime.sync_schedule_from_db()
            if ok:
                st.success("Bot ដំណើរការឡើងវិញជោគជ័យ!")
            else:
                st.error(f"កំហុស: {msg}")
            time.sleep(1)
            st.rerun()

    st.markdown("---")

    # Google Sheets Connection Status
    st.markdown("#### 📊 ស្ថានភាពទិន្នន័យ")
    if db.is_connected:
        st.markdown("🟢 **Google Sheets:** ភ្ជាប់រួចរាល់")
        st.caption(f"Sheet Name: `{db.sheet_name}`")
    else:
        st.markdown("🔴 **Google Sheets:** មិនទាន់ភ្ជាប់")
        if db.connection_error:
            st.caption(f"កំហុស: {db.connection_error}")
        if st.button("🔌 ព្យាយាមភ្ជាប់ឡើងវិញ", use_container_width=True):
            db.connect()
            st.rerun()

    # Model in use badge
    current_model = db.get_setting("GEMINI_MODEL", "gemini-3.5-flash-lite")
    st.markdown(f"🧠 **AI Model:** `{current_model}`")

    # Upload credentials.json shortcut if missing
    if not os.path.exists("credentials.json"):
        st.warning("⚠️ រកមិនឃើញ credentials.json")
        uploaded_creds = st.file_uploader("📥 Upload credentials.json", type=["json"], key="cred_uploader")
        if uploaded_creds is not None:
            with open("credentials.json", "wb") as f:
                f.write(uploaded_creds.getbuffer())
            st.success("រក្សាទុក credentials.json រួចរាល់! កំពុងភ្ជាប់...")
            db.connect()
            time.sleep(1)
            st.rerun()

    st.markdown("---")
    if st.button("🔒 ចាកចេញ (Logout)", use_container_width=True):
        st.session_state.authenticated = False
        st.rerun()


# ==============================================================
# MAIN DASHBOARD HERO & STATS CARDS
# ==============================================================

st.markdown("""
<div class="khmer-hero-banner">
    <div>
        <div class="khmer-hero-title">🇰🇭 ប្រព័ន្ធគ្រប់គ្រង Telegram Quiz Bot</div>
        <div class="khmer-hero-subtitle">តេស្តសមត្ថភាព ចំណេះដឹងទូទៅ ប្រវត្តិសាស្ត្រខ្មែរ និងច្បាប់នៃព្រះរាជាណាចក្រកម្ពុជា</div>
    </div>
    <div style="font-size: 2.2rem; filter: drop-shadow(0 0 10px rgba(245, 158, 11, 0.5));">
        🏛️
    </div>
</div>
""", unsafe_allow_html=True)

stats = db.get_stats()
col_m1, col_m2, col_m3, col_m4 = st.columns(4)

with col_m1:
    st.markdown(f"""
    <div class="metric-card">
        <div class="metric-title">👥 អ្នកលេងសរុប (Total Users)</div>
        <div class="metric-value">{stats['total_users']:,}</div>
    </div>
    """, unsafe_allow_html=True)

with col_m2:
    st.markdown(f"""
    <div class="metric-card">
        <div class="metric-title">🎯 សំណួរបានឆ្លើយ (Questions Answered)</div>
        <div class="metric-value">{stats['total_questions_answered']:,}</div>
    </div>
    """, unsafe_allow_html=True)

with col_m3:
    st.markdown(f"""
    <div class="metric-card">
        <div class="metric-title">💡 សំណូមពរប្រធានបទ (Requests)</div>
        <div class="metric-value">{stats['total_requests']:,}</div>
    </div>
    """, unsafe_allow_html=True)

with col_m4:
    badge = '<span class="badge-online">ONLINE</span>' if bot_is_online else '<span class="badge-offline">OFFLINE</span>'
    st.markdown(f"""
    <div class="metric-card">
        <div class="metric-title">🤖 ស្ថានភាព Bot (Status)</div>
        <div class="metric-value" style="font-size: 1.45rem; margin-top: 8px;">{badge}</div>
    </div>
    """, unsafe_allow_html=True)

st.markdown("<br>", unsafe_allow_html=True)


# ==============================================================
# TAB NAVIGATION (8 COMPREHENSIVE SECTIONS)
# ==============================================================

tab_overview, tab_settings, tab_scheduler, tab_leaderboard, tab_fallback_mgr, tab_users_mgr, tab_broadcast, tab_requests = st.tabs([
    "📊 ទិដ្ឋភាពទូទៅ & ស្ថិតិ",
    "🔑 កំណត់ API & ម៉ូដែល AI",
    "⏰ កាលវិភាគអូតូ (Scheduler)",
    "🏆 តារាងពិន្ទុ & ប្រកាសលទ្ធផល",
    "📝 ឃ្លាំងសំណួរ Fallback",
    "👥 គ្រប់គ្រងអ្នកលេង & ពិន្ទុ",
    "📢 ផ្ញើសារផ្សាយដំណឹង",
    "💡 សំណូមពរពីអ្នកលេង"
])


# ==============================================================
# TAB 1: 📊 OVERVIEW & CHARTS
# ==============================================================
with tab_overview:
    st.subheader("📊 ស្ថិតិ និងទិន្នន័យនៃការលេង (Analytics Overview)")

    top_users_chart_data = db.get_top_leaderboard(limit=10)
    if top_users_chart_data:
        col_c1, col_c2 = st.columns([2, 1])
        with col_c1:
            st.markdown("##### 📈 តារាងប្រៀបធៀបពិន្ទុរបស់អ្នកលេងកំពូលទាំង ១០ (Top 10 Players)")
            df_chart = pd.DataFrame(top_users_chart_data)
            df_chart["Player"] = df_chart["Full_Name"].fillna(df_chart["Username"])
            df_chart["Player"] = df_chart["Player"].apply(lambda x: x if x else "User")
            chart_data = df_chart.set_index("Player")[["Score", "Total_Played"]].rename(columns={
                "Score": "ពិន្ទុសរុប",
                "Total_Played": "ចំនួនឆ្លើយ"
            })
            st.bar_chart(chart_data)

        with col_c2:
            st.markdown("##### 📌 សេចក្តីសង្ខេបប្រព័ន្ធ")
            avg_score = round(sum(u["Score"] for u in top_users_chart_data) / max(1, len(top_users_chart_data)), 1)
            st.info(f"**ពិន្ទុមធ្យមនៃ Top Players:** {avg_score} ពិន្ទុ")
            st.info(f"**គម្លាតម៉ោង auto-quiz:** រៀងរាល់ {db.get_setting('AUTO_QUIZ_INTERVAL_HOURS', '2')} ម៉ោង")
            st.info(f"**ម៉ូដែល AI សកម្ម:** `{ai_service.get_preferred_model()}`")
            st.caption("ប្រព័ន្ធត្រូវបានរៀបចំឡើងដើម្បីការពារកុំឱ្យមានការជាន់សំណួរដដែលៗ និងជៀសវាងអក្សរថៃ ១០០%។")
    else:
        st.info("មិនទាន់មានទិន្នន័យអ្នកលេងគ្រប់គ្រាន់ដើម្បីគូរក្រាហ្វិកនៅឡើយទេ។")


# ==============================================================
# TAB 2: 🔑 API, TOKEN & MODEL SETTINGS
# ==============================================================
with tab_settings:
    st.subheader("🔑 កំណត់ API, Token & ម៉ូដែល AI (AI Engine Settings)")
    st.markdown("កំណត់ Bot Token ពី Telegram និងជ្រើសរើសម៉ូដែល AI ជំនាន់ចុងក្រោយសម្រាប់បង្កើតសំណួរជាភាសាខ្មែរ។")

    current_settings = db.get_all_settings()
    current_bot_token = current_settings.get("TELEGRAM_BOT_TOKEN", os.getenv("TELEGRAM_BOT_TOKEN", ""))
    current_gemini_key = current_settings.get("GEMINI_API_KEY", os.getenv("GEMINI_API_KEY", ""))
    current_model = current_settings.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

    MODEL_OPTIONS = [
        "gemini-3.5-flash-lite",
        "gemini-3.5-flash",
        "gemini-3.1-pro-preview",
        "gemini-pro-latest",
        "gemini-3.8-flash"
    ]
    model_idx = MODEL_OPTIONS.index(current_model) if current_model in MODEL_OPTIONS else 0

    MODEL_LABELS = {
        "gemini-3.5-flash-lite": "gemini-3.5-flash-lite — ⚡ Ultra-Fast (~1s) ណែនាំខ្ពស់បំផុត (ឆ្លើយតបលឿន & ភាសាខ្មែរសុទ្ធ)",
        "gemini-3.5-flash": "gemini-3.5-flash — 🌟 Standard Flash (សំណួរពិបាកស៊ីជម្រៅ)",
        "gemini-3.1-pro-preview": "gemini-3.1-pro-preview — 👑 Flagship Pro (ខ្លាំងបំផុត [ត្រូវការ Paid/Billing Key])",
        "gemini-pro-latest": "gemini-pro-latest — ⚡ Latest Pro Model",
        "gemini-3.8-flash": "gemini-3.8-flash — 🚀 Flash 3.8 (Advanced Reasoning)"
    }

    with st.form("settings_form"):
        new_bot_token = st.text_input(
            "🤖 Telegram Bot Token",
            value=current_bot_token,
            type="password",
            help="ទទួលបានពី @BotFather លើ Telegram"
        )
        new_gemini_key = st.text_input(
            "✨ Google Gemini API Key",
            value=current_gemini_key,
            type="password",
            help="ទទួលបានពី Google AI Studio (aistudio.google.com)"
        )

        st.markdown("#### 🧠 ជម្រើសម៉ូដែល AI (AI Model Selection)")
        selected_model = st.selectbox(
            "ជ្រើសរើសម៉ូដែល AI សម្រាប់បង្កើតសំណួរ៖",
            MODEL_OPTIONS,
            index=model_idx,
            format_func=lambda m: MODEL_LABELS.get(m, m),
            help="ជ្រើសរើសម៉ូដែល AI តាមតម្រូវការ។ ម៉ូដែល Pro ត្រូវការ API Key ដែលមានភ្ជាប់ Billing។"
        )
        st.caption("💡 **ចំណាំអំពី Model Pro:** ប្រសិនបើបងជ្រើសរើស `gemini-3.1-pro-preview` ប៉ុន្តែ API Key របស់បងជា Free Tier (ដែល Google កំណត់ Quota = 0) ប្រព័ន្ធនឹងស្វ័យប្រវត្តទៅប្រើ `gemini-3.5-flash` ជំនួសវិញ ដើម្បីធានាថាមិនរអាក់រអួលឡើយ។")

        submit_settings = st.form_submit_button("💾 រក្សាទុកការកំណត់ (Save Configuration)", type="primary")

        if submit_settings:
            db.set_setting("TELEGRAM_BOT_TOKEN", new_bot_token.strip())
            db.set_setting("GEMINI_API_KEY", new_gemini_key.strip())
            db.set_setting("GEMINI_MODEL", selected_model.strip())
            st.success("បានរក្សាទុកការកំណត់ចូល Google Sheets ដោយជោគជ័យ! 🎉")

            if new_bot_token.strip() != current_bot_token:
                st.info("Token ត្រូវបានផ្លាស់ប្តូរ កំពុងដំណើរការ Bot ឡើងវិញ...")
                bot_manager.restart()
                runtime.sync_schedule_from_db()
            st.rerun()

    # Gemini API Connection Test
    st.markdown("---")
    st.markdown("#### 🧪 សាកល្បងតេស្តគុណភាពសំណួរ & ផ្ទៀងផ្ទាត់អក្សរថៃ (Live AI Quality Tester)")
    col_t1, col_t2 = st.columns([2, 1])
    with col_t1:
        test_cat = st.selectbox(
            "ជ្រើសរើសប្រធានបទសាកល្បង៖",
            ALL_QUIZ_CATEGORIES,
            key="test_cat"
        )
    with col_t2:
        st.markdown("<div style='margin-top: 28px;'></div>", unsafe_allow_html=True)
        if st.button("🚀 បង្កើតសំណួរតេស្តភ្លាមៗ", use_container_width=True):
            with st.spinner("AI កំពុងបង្កើតសំណួរ និងផ្ទៀងផ្ទាត់ភាពសុទ្ធនៃភាសាខ្មែរ..."):
                sample_quiz = ai_service.generate_quiz(category=test_cat, difficulty="🟡 មធ្យម")
                st.json(sample_quiz)

                has_thai = ai_service.contains_thai_characters(str(sample_quiz))
                if has_thai:
                    st.error("❌ ប្រព័ន្ធបានរកឃើញអក្សរថៃ! (នឹងត្រូវបានច្រានចោលដោយស្វ័យប្រវត្តិ)")
                else:
                    st.success("✅ គ្មានអក្សរថៃឡើយ! ភាសាខ្មែរសុទ្ធសាធ ១០០% ត្រឹមត្រូវតាមក្បួនខ្នាត។")


# ==============================================================
# TAB 3: ⏰ AUTO-QUIZ SCHEDULER
# ==============================================================
with tab_scheduler:
    st.subheader("⏰ កាលវិភាគផ្ញើសំណួរអូតូ (Auto-Quiz Scheduler)")
    st.markdown("ប្រព័ន្ធនឹងបង្កើតសំណួរថ្មីពី Gemini AI និងផ្ញើ Poll ស្វ័យប្រវត្តទៅកាន់អ្នកលេងទាំងអស់តាមម៉ោងដែលបានកំណត់។")

    auto_enabled_str = db.get_setting("AUTO_QUIZ_ENABLED", "false").lower()
    auto_enabled = auto_enabled_str in ("true", "1", "yes")

    interval_val = 2
    try:
        interval_val = int(db.get_setting("AUTO_QUIZ_INTERVAL_HOURS", "2"))
    except ValueError:
        interval_val = 2

    current_cat = db.get_setting("AUTO_QUIZ_CATEGORY", "📚 ចំណេះដឹងទូទៅ")
    category_list = ALL_QUIZ_CATEGORIES
    cat_index = category_list.index(current_cat) if current_cat in category_list else 0

    col_sch1, col_sch2 = st.columns(2)
    with col_sch1:
        new_enabled = st.toggle("🔔 បើកដំណើរការផ្ញើសំណួរស្វ័យប្រវត្ត (Enable Auto-Quiz)", value=auto_enabled)
        new_interval = st.number_input("⏳ គម្លាតម៉ោងនៃការផ្ញើ (Interval Hours)", min_value=1, max_value=48, value=interval_val)
        new_category = st.selectbox("📂 ប្រធានបទសំណួរស្វ័យប្រវត្ត (Category)", category_list, index=cat_index)

        if st.button("💾 រក្សាទុកការកំណត់កាលវិភាគ", type="primary"):
            db.set_setting("AUTO_QUIZ_ENABLED", "true" if new_enabled else "false")
            db.set_setting("AUTO_QUIZ_INTERVAL_HOURS", str(new_interval))
            db.set_setting("AUTO_QUIZ_CATEGORY", new_category)
            runtime.sync_schedule_from_db()
            st.success("បានធ្វើបច្ចុប្បន្នភាពកាលវិភាគជោគជ័យ! 🎉")
            st.rerun()

    with col_sch2:
        st.markdown("#### ℹ️ ស្ថានភាពកាលវិភាគបច្ចុប្បន្ន")
        st.info(f"**ស្ថានភាពចុងក្រោយ៖** {runtime.last_auto_broadcast_status}")
        st.markdown(f"**ចន្លោះពេល៖** រៀងរាល់ `{interval_val}` ម៉ោងម្តង")
        st.markdown(f"**ប្រធានបទ៖** `{current_cat}`")
        st.markdown(f"**ការដំណើរការ៖** `{'✅ កំពុងដំណើរការ' if auto_enabled and bot_manager.is_running else '⏸️ បានផ្អាក'}`")

        st.markdown("---")
        st.markdown("#### ⚡ តេស្តផ្ញើសំណួរភ្លាមៗ")
        if st.button("⚡ បង្កើត & ផ្ញើសំណួរទៅគ្រប់គ្នាឥឡូវនេះ (Broadcast Quiz Now)", use_container_width=True, type="secondary"):
            if not bot_manager.is_running:
                st.error("សូមបើក Bot ជាមុនសិន មុននឹងផ្ញើសំណួរ!")
            else:
                with st.spinner("កំពុងបង្កើតសំណួរ និងផ្ញើទៅកាន់អ្នកលេងទាំងអស់..."):
                    res = bot_manager.broadcast_quiz(category=new_category, difficulty="🟡 មធ្យម")
                    st.success(f"បានផ្ញើសំណួរទៅកាន់ {res['sent']} នាក់! (បរាជ័យ {res['failed']} នាក់)")
                    if res.get("quiz"):
                        with st.expander("👀 មើលសំណួរដែលបានផ្ញើ"):
                            st.write(f"**សំណួរ:** {res['quiz']['question']}")
                            for i, opt in enumerate(res['quiz']['options']):
                                mark = "✅" if i == res['quiz']['correct_option_id'] else "⚪"
                                st.write(f"{mark} {opt}")
                            st.caption(f"ការពន្យល់: {res['quiz']['explanation']}")


# ==============================================================
# TAB 4: 🏆 LEADERBOARD & BROADCAST
# ==============================================================
with tab_leaderboard:
    st.subheader("🏆 តារាងពិន្ទុ & ការប្រកាសចំណាត់ថ្នាក់ (Leaderboard)")
    st.markdown("បញ្ជីឈ្មោះអ្នកលេងដែលមានពិន្ទុខ្ពស់បំផុត និងមុខងារប្រកាសចំណាត់ថ្នាក់ជាផ្លូវការ។")

    top_users = db.get_top_leaderboard(limit=50)

    if top_users:
        df_users = pd.DataFrame(top_users)
        df_display = df_users[["Rank", "Full_Name", "Username", "Score", "Total_Played"]].rename(columns={
            "Rank": "ចំណាត់ថ្នាក់",
            "Full_Name": "ឈ្មោះពេញ",
            "Username": "Username",
            "Score": "ពិន្ទុសរុប",
            "Total_Played": "ចំនួនឆ្លើយ"
        })
        st.dataframe(df_display, use_container_width=True, hide_index=True)

        # CSV Download Button
        csv_data = df_display.to_csv(index=False).encode('utf-8-sig')
        st.download_button(
            "📥 ទាញយកតារាងពិន្ទុជា CSV (Export Leaderboard)",
            data=csv_data,
            file_name=f"leaderboard_{datetime.now().strftime('%Y%m%d')}.csv",
            mime="text/csv"
        )
    else:
        st.info("មិនទាន់មានទិន្នន័យអ្នកលេងនៅក្នុងប្រព័ន្ធនៅឡើយទេ។")

    st.markdown("---")
    st.markdown("#### 📢 ប្រកាសចំណាត់ថ្នាក់កំពូលទៅកាន់អ្នកលេងទាំងអស់")
    st.caption("ប្រព័ន្ធនឹងរៀបចំសារលើកទឹកចិត្តជាភាសាខ្មែរ ដោយបង្ហាញ Top 5 Players (🥇, 🥈, 🥉) និងផ្ញើទៅគ្រប់អ្នកលេង។")

    with st.expander("👀 មើលទម្រង់សារប្រកាសគំរូជាមុន (Preview Announcement Message)"):
        st.markdown(build_leaderboard_text())

    if st.button("🏆 ប្រកាសចំណាត់ថ្នាក់ទៅកាន់អ្នកលេងទាំងអស់ (Broadcast Leaderboard)", type="primary"):
        if not bot_manager.is_running:
            st.error("សូមបើក Bot ជាមុនសិន មុននឹងធ្វើការប្រកាស!")
        else:
            with st.spinner("កំពុងផ្សាយដំណឹងចំណាត់ថ្នាក់ទៅកាន់អ្នកលេងទាំងអស់..."):
                leaderboard_msg = build_leaderboard_text()
                result = bot_manager.broadcast_message(leaderboard_msg)
                st.success(f"ការប្រកាសបានជោគជ័យ! ផ្ញើទៅកាន់ {result['sent']} នាក់ (បរាជ័យ {result['failed']} នាក់)។ 🎉")

    # Leaderboard Reset Option for Admin
    with st.expander("⚠️ កំណត់ពិន្ទុតារាងឡើងវិញទាំងអស់ (Reset All Scores for New Season)"):
        st.warning("សកម្មភាពនេះនឹងកំណត់ពិន្ទុ និងចំនួនឆ្លើយរបស់អ្នកលេងទាំងអស់ទៅជា 0 ឡើងវិញសម្រាប់ចាប់ផ្តើមរដូវកាលថ្មី (New Season / New Month)!")
        confirm_reset_all = st.checkbox("ខ្ញុំយល់ព្រម និងបញ្ជាក់ការកំណត់ពិន្ទុឡើងវិញទាំងអស់", key="chk_reset_all_leaderboard")
        if st.button("🧹 កំណត់ពិន្ទុទាំងអស់ទៅ 0 ឥឡូវនេះ (Reset All Scores)", type="primary", disabled=not confirm_reset_all):
            with st.spinner("កំពុងកំណត់ពិន្ទុឡើងវិញ..."):
                if db.reset_all_leaderboard_scores():
                    st.success("បានកំណត់ពិន្ទុតារាងទាំងអស់ទៅ 0 ដោយជោគជ័យ! 🎉")
                    time.sleep(1)
                    st.rerun()
                else:
                    st.error("មានបញ្ហាក្នុងការកំណត់ពិន្ទុឡើងវិញ។")


# ==============================================================
# TAB 5: 📝 FALLBACK QUIZZES MANAGER
# ==============================================================
with tab_fallback_mgr:
    st.subheader("📝 ឃ្លាំងគ្រប់គ្រងសំណួរ Fallback (Question Bank Manager)")
    st.markdown("សំណួរទាំងនេះនឹងត្រូវប្រើប្រាស់នៅពេលដែលប្រព័ន្ធ AI ជួបបញ្ហាអ៊ីនធឺណិត ឬ Rate Limit ដើម្បីធានាថាអ្នកលេងមិនរអាក់រអួល។")

    all_fallback = db.get_fallback_quizzes()
    if all_fallback:
        df_fb = pd.DataFrame(all_fallback)
        st.markdown(f"**ចំនួនសំណួរបច្ចុប្បន្ន:** `{len(df_fb)}` សំណួរ")
        df_display_fb = df_fb[["Category", "Question", "Option_A", "Option_B", "Option_C", "Option_D", "Correct_Index"]].rename(columns={
            "Category": "ប្រធានបទ",
            "Question": "សំណួរ",
            "Option_A": "ជម្រើស A",
            "Option_B": "ជម្រើស B",
            "Option_C": "ជម្រើស C",
            "Option_D": "ជម្រើស D",
            "Correct_Index": "ចម្លើយត្រូវ (Index)"
        })
        st.dataframe(df_display_fb, use_container_width=True, hide_index=True)

        st.markdown("---")
        st.markdown("#### 🗑️ លុបសំណួរ Fallback ចេញពីប្រព័ន្ធ (Delete Fallback Quiz)")
        col_dfb1, col_dfb2 = st.columns([3, 1])
        with col_dfb1:
            fb_options = [f"[{q.get('Category')}] {q.get('Question')}" for q in all_fallback]
            selected_fb_idx = st.selectbox("ជ្រើសរើសសំណួរដែលចង់លុប៖", range(len(fb_options)), format_func=lambda i: fb_options[i], key="sel_del_fb")
        with col_dfb2:
            st.markdown("<div style='margin-top: 28px;'></div>", unsafe_allow_html=True)
            if st.button("🗑️ លុបសំណួរនេះ", type="primary", use_container_width=True, key="btn_del_fb"):
                target_q = all_fallback[selected_fb_idx].get("Question", "")
                if db.delete_fallback_quiz(target_q):
                    st.success("បានលុបសំណួរ Fallback ដោយជោគជ័យ! 🎉")
                    time.sleep(1)
                    st.rerun()
                else:
                    st.error("មិនអាចលុបសំណួរបានទេ។")
    else:
        st.info("មិនទាន់មានសំណួរ Fallback នៅឡើយទេ។")

    st.markdown("---")
    st.markdown("#### ➕ បញ្ចូលសំណួរថ្មីទៅក្នុង Google Sheets")
    with st.form("add_fallback_form"):
        col_fb1, col_fb2 = st.columns([1, 2])
        with col_fb1:
            fb_cat = st.selectbox("📂 ប្រធានបទ", ALL_QUIZ_CATEGORIES)
        with col_fb2:
            fb_q = st.text_input("❓ ខ្លឹមសារសំណួរ", placeholder="តើ...?")

        col_o1, col_o2 = st.columns(2)
        with col_o1:
            fb_a = st.text_input("ជម្រើស A")
            fb_b = st.text_input("ជម្រើស B")
        with col_o2:
            fb_c = st.text_input("ជម្រើស C")
            fb_d = st.text_input("ជម្រើស D")

        col_ans1, col_ans2 = st.columns([1, 2])
        with col_ans1:
            fb_correct = st.selectbox("✅ ចម្លើយត្រឹមត្រូវ", [0, 1, 2, 3], format_func=lambda x: ["ជម្រើស A (0)", "ជម្រើស B (1)", "ជម្រើស C (2)", "ជម្រើស D (3)"][x])
        with col_ans2:
            fb_exp = st.text_input("💡 ការពន្យល់ខ្លីៗ")

        submit_fb = st.form_submit_button("💾 រក្សាទុកសំណួរថ្មី", type="primary")
        if submit_fb:
            if not fb_q.strip() or not fb_a.strip() or not fb_b.strip():
                st.warning("សូមបំពេញសំណួរ និងជម្រើសឱ្យបានពេញលេញ!")
            else:
                ok = db.add_fallback_quiz(fb_cat, fb_q, fb_a, fb_b, fb_c, fb_d, fb_correct, fb_exp)
                if ok:
                    st.success("បានបញ្ចូលសំណួរថ្មីចូល Google Sheets ដោយជោគជ័យ! 🎉")
                    st.rerun()
                else:
                    st.error("មិនអាចបញ្ចូលសំណួរបានទេ សូមពិនិត្យមើលការភ្ជាប់ Google Sheets។")


# ==============================================================
# TAB 6: 👥 USER MANAGEMENT & SCORE ADJUSTMENT
# ==============================================================
with tab_users_mgr:
    st.subheader("👥 គ្រប់គ្រងអ្នកលេង & កែសម្រួលពិន្ទុ (User Management)")
    st.markdown("ស្វែងរកអ្នកលេង មើលមេដាយកិត្តិយស និងកែសម្រួលពិន្ទុផ្ទាល់ខ្លួន។")

    all_users = db.get_all_users()
    if all_users:
        df_all_u = pd.DataFrame(all_users)
        df_display_u = df_all_u.rename(columns={
            "User_ID": "អត្តសញ្ញាណ (User ID)",
            "Username": "ឈ្មោះគណនី (Username)",
            "Full_Name": "ឈ្មោះពេញ (Full Name)",
            "Date_Joined": "កាលបរិច្ឆេទចូលរួម",
            "Total_Played": "ចំនួនឆ្លើយសរុប",
            "Score": "ពិន្ទុសរុប"
        })
        st.dataframe(df_display_u, use_container_width=True, hide_index=True)

        st.markdown("---")
        st.markdown("#### 🔍 ស្វែងរក & កែសម្រួលពិន្ទុអ្នកលេង")
        user_ids = [u["User_ID"] for u in all_users]
        col_u1, col_u2 = st.columns(2)
        with col_u1:
            selected_uid = st.selectbox("ជ្រើសរើសអ្នកលេង (User ID)", user_ids, format_func=lambda uid: f"{uid} - {[u['Full_Name'] for u in all_users if u['User_ID'] == uid][0]}")
            if selected_uid:
                prof = db.get_user_profile(int(selected_uid))
                st.markdown(f"**ឈ្មោះ:** `{prof['full_name']}`")
                st.markdown(f"**មេដាយ:** `{prof['badge']}`")
                st.markdown(f"**ពិន្ទុបច្ចុប្បន្ន:** `{prof['score']}` ពិន្ទុ | **ឆ្លើយ:** `{prof['total_played']}` ដង")
                st.markdown(f"**អត្រាត្រឹមត្រូវ:** `{prof['accuracy']}%`")

        with col_u2:
            st.markdown("##### ➕ បន្ថែម ឬដកពិន្ទុ (Adjust Score)")
            score_delta = st.number_input("ចំនួនពិន្ទុដែលត្រូវកែសម្រួល (+/-)", value=10, step=10)
            if st.button("💾 អនុវត្តការកែសម្រួលពិន្ទុ", type="primary"):
                new_s = db.adjust_user_score(int(selected_uid), int(score_delta))
                if new_s is not None:
                    st.success(f"បានកែប្រែពិន្ទុជោគជ័យ! ពិន្ទុថ្មីគឺ៖ {new_s} ពិន្ទុ 🎉")
                    st.rerun()
                else:
                    st.error("បរាជ័យក្នុងការកែប្រែពិន្ទុ។")

            st.markdown("---")
            st.markdown("##### 🗑️ សកម្មភាពលុប & កំណត់ឡើងវិញ (User Actions)")
            col_u_act1, col_u_act2 = st.columns(2)
            with col_u_act1:
                if st.button("🔄 កំណត់ពិន្ទុ User នេះទៅ 0", use_container_width=True, key=f"btn_reset_u_{selected_uid}"):
                    if db.reset_user_score(int(selected_uid)):
                        st.success(f"បានកំណត់ពិន្ទុ User {selected_uid} ទៅ 0 រួចរាល់! 🎉")
                        time.sleep(1)
                        st.rerun()
                    else:
                        st.error("មិនអាចកំណត់ពិន្ទុបានទេ។")
            with col_u_act2:
                with st.popover("🗑️ លុបអ្នកលេងនេះចេញ", use_container_width=True):
                    st.warning(f"តើអ្នកពិតជាចង់លុប User `{selected_uid}` ចេញពី Google Sheets មែនទេ?")
                    confirm_del_u = st.checkbox("ខ្ញុំយល់ព្រមលុប", key=f"chk_del_u_{selected_uid}")
                    if st.button("⚠️ បញ្ជាក់ការលុបអ្នកលេង", type="primary", disabled=not confirm_del_u, key=f"btn_confirm_del_u_{selected_uid}"):
                        if db.delete_user(int(selected_uid)):
                            st.success(f"បានលុបអ្នកលេង {selected_uid} ចេញពីប្រព័ន្ធជោគជ័យ! 🎉")
                            time.sleep(1)
                            st.rerun()
                        else:
                            st.error("មិនអាចលុបអ្នកលេងបានទេ។")

        # CSV Export
        csv_users = df_all_u.to_csv(index=False).encode('utf-8-sig')
        st.download_button(
            "📥 ទាញយកបញ្ជីអ្នកលេងទាំងអស់ជា CSV (Export Users)",
            data=csv_users,
            file_name=f"users_{datetime.now().strftime('%Y%m%d')}.csv",
            mime="text/csv"
        )
    else:
        st.info("មិនទាន់មានអ្នកលេងបានចុះឈ្មោះនៅឡើយទេ។")


# ==============================================================
# TAB 7: 📢 CUSTOM BROADCAST
# ==============================================================
with tab_broadcast:
    st.subheader("📢 ផ្ញើសារផ្សាយដំណឹងទូទៅ (Custom Broadcast)")
    st.markdown("ផ្ញើសារផ្ទាល់ខ្លួន សេចក្តីជូនដំណឹង ឬការលើកទឹកចិត្តទៅកាន់អ្នកប្រើប្រាស់ទាំងអស់ដែលបានចុះឈ្មោះ។")

    custom_text = st.text_area(
        "📝 ខ្លឹមសារសារ (គាំទ្រទម្រង់ Markdown ដូចជា *អក្សរដិត* ឬ _អក្សរទ្រេត_)៖",
        height=160,
        placeholder="សួស្ដីបងប្អូនទាំងអស់គ្នា 🙏 ក្រុមការងារមានកម្រងសំណួរថ្មីៗ..."
    )

    col_bc1, col_bc2 = st.columns([1, 3])
    with col_bc1:
        confirm_broadcast = st.checkbox("ខ្ញុំបញ្ជាក់ថាចង់ផ្ញើសារនេះទៅកាន់មនុស្សទាំងអស់")
    with col_bc2:
        if st.button("🚀 ផ្ញើសារឥឡូវនេះ (Send Broadcast)", type="primary", disabled=not confirm_broadcast):
            if not custom_text.strip():
                st.warning("សូមបញ្ចូលខ្លឹមសារសារជាមុនសិន!")
            elif not bot_manager.is_running:
                st.error("សូមបើក Bot ជាមុនសិន!")
            else:
                with st.spinner("កំពុងផ្ញើសារទៅកាន់អ្នកលេងទាំងអស់..."):
                    bc_res = bot_manager.broadcast_message(custom_text)
                    st.success(f"បានផ្ញើសាររួចរាល់! ជោគជ័យ៖ {bc_res['sent']} នាក់ | បរាជ័យ៖ {bc_res['failed']} នាក់")


# ==============================================================
# TAB 8: 💡 USER TOPIC REQUESTS
# ==============================================================
with tab_requests:
    st.subheader("💡 បញ្ជីសំណូមពរប្រធានបទពីអ្នកលេង (User Topic Requests)")
    st.markdown("ប្រធានបទ និងមតិយោបល់ដែលអ្នកលេងបានស្នើសុំតាមរយៈប៊ូតុង **'🙏 ស្នើសុំប្រធានបទថ្មី'**។")

    requests_list = db.get_all_requests()
    if requests_list:
        df_req = pd.DataFrame(requests_list)
        df_display_req = df_req.rename(columns={
            "User_ID": "អត្តសញ្ញាណ (User ID)",
            "Username": "ឈ្មោះគណនី (Username)",
            "Topic_Requested": "ប្រធានបទស្នើសុំ (Topic Requested)",
            "Date": "កាលបរិច្ឆេទ (Date)"
        })
        st.dataframe(df_display_req, use_container_width=True, hide_index=True)

        col_dl, _ = st.columns([1, 1])
        with col_dl:
            csv_req = df_display_req.to_csv(index=False).encode('utf-8-sig')
            st.download_button(
                "📥 ទាញយកសំណូមពរជា CSV",
                data=csv_req,
                file_name=f"topic_requests_{datetime.now().strftime('%Y%m%d')}.csv",
                mime="text/csv",
                use_container_width=True
            )

        st.markdown("---")
        st.markdown("#### 🗑️ គ្រប់គ្រង & លុបសំណូមពរ (Manage & Delete Requests)")
        col_req1, col_req2 = st.columns([3, 1])
        with col_req1:
            req_options = [
                f"{r.get('User_ID')} | {r.get('Username') or 'No User'} | {r.get('Topic_Requested')} ({r.get('Date')})"
                for r in requests_list
            ]
            selected_req_idx = st.selectbox("ជ្រើសរើសសំណូមពរដែលចង់លុប៖", range(len(req_options)), format_func=lambda i: req_options[i], key="sel_req_del")
        with col_req2:
            st.markdown("<div style='margin-top: 28px;'></div>", unsafe_allow_html=True)
            if st.button("🗑️ លុបសំណូមពរនេះ", type="primary", use_container_width=True, key="btn_del_req_one"):
                target_r = requests_list[selected_req_idx]
                ok = db.delete_topic_request(str(target_r.get("User_ID")), str(target_r.get("Topic_Requested")))
                if ok:
                    st.success("បានលុបសំណូមពរដោយជោគជ័យ! 🎉")
                    time.sleep(1)
                    st.rerun()
                else:
                    st.error("មិនអាចលុបបានទេ សូមព្យាយាមម្តងទៀត។")

        with st.expander("⚠️ សម្អាតបញ្ជីសំណូមពរទាំងអស់ (Clear All Requests)"):
            st.warning("សកម្មភាពនេះនឹងលុបរាល់សំណូមពរទាំងអស់ចេញពី Google Sheets ទាំងស្រុង!")
            confirm_clear_req = st.checkbox("ខ្ញុំយល់ព្រម និងបញ្ជាក់ការលុបសំណូមពរទាំងអស់", key="chk_clear_all_requests")
            if st.button("🧹 សម្អាតសំណូមពរទាំងអស់ឥឡូវនេះ", disabled=not confirm_clear_req, type="primary", key="btn_confirm_clear_all_req"):
                if db.clear_all_topic_requests():
                    st.success("បានសម្អាតសំណូមពរទាំងអស់រួចរាល់! 🎉")
                    time.sleep(1)
                    st.rerun()
                else:
                    st.error("មិនអាចសម្អាតសំណូមពរបានឡើយ។")
    else:
        st.info("មិនទាន់មានសំណូមពរប្រធានបទពីអ្នកលេងនៅឡើយទេ។")
