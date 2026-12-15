"""
Database Service Layer for Telegram Quiz Bot.
Manages Google Sheets connectivity using gspread and oauth2client,
with automatic tab and header initialization, default seeds, and dynamic caching.
"""

import os
import sys
import time
import json
import logging
import threading
import warnings
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any, Tuple
from dotenv import load_dotenv

# Suppress Google API library deprecation warnings for cleaner runtime logs
warnings.filterwarnings("ignore", category=FutureWarning)

import gspread
from oauth2client.service_account import ServiceAccountCredentials

# Load environment variables
load_dotenv()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] (%(name)s) %(message)s"
)
logger = logging.getLogger("db_service")

# Thread lock for concurrent Google Sheets access
_db_lock = threading.Lock()

# Constants
DEFAULT_SHEET_NAME = os.getenv("GOOGLE_SHEET_NAME", "Telegram_Quiz_DB")
CREDENTIALS_FILE = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "credentials.json")

# Sheet Tab Definitions
SHEET_TABS = {
    "Settings": ["Key", "Value"],
    "Users": [
        "User_ID", "Username", "Full_Name", "Date_Joined",
        "Total_Played", "Score", "Correct_Count", "Streak_Days", "Last_Played_Date"
    ],
    "Requests": ["User_ID", "Username", "Topic_Requested", "Date"],
    "Fallback_Quizzes": [
        "Category", "Question", "Option_A", "Option_B",
        "Option_C", "Option_D", "Correct_Index", "Explanation"
    ],
    "User_History": ["User_ID", "Recent_Questions_JSON", "Updated_At"],
    "User_Mistakes": ["User_ID", "Mistakes_JSON", "Updated_At"]
}

# Default settings to seed
DEFAULT_SETTINGS = {
    "TELEGRAM_BOT_TOKEN": os.getenv("TELEGRAM_BOT_TOKEN", ""),
    "GEMINI_API_KEY": os.getenv("GEMINI_API_KEY", ""),
    "GEMINI_MODEL": os.getenv("GEMINI_MODEL", "gemini-3.5-flash"),
    "AUTO_QUIZ_ENABLED": "false",
    "AUTO_QUIZ_INTERVAL_HOURS": "2",
    "AUTO_QUIZ_CATEGORY": "📚 ចំណេះដឹងទូទៅ",
    "AUTO_NEXT_DISABLED_USERS": ""
}

# Seed Fallback Quizzes (Culturally localized Khmer quizzes covering all 9 categories)
DEFAULT_FALLBACK_QUIZZES = [
    [
        "🎓 ត្រៀមមន្ត្រីក្រមការ (ភូមិន្ទរដ្ឋបាល)",
        "តើសាលាភូមិន្ទរដ្ឋបាល (ស.ភ.រ) បច្ចុប្បន្នស្ថិតនៅក្រោមអាណាព្យាបាលរបស់ក្រសួងណា?",
        "ក្រសួងមហាផ្ទៃ",
        "ក្រសួងមុខងារសាធារណៈ",
        "ក្រសួងអប់រំ យុវជន និងកីឡា",
        "ក្រសួងយុត្តិធម៌",
        1,
        "សាលាភូមិន្ទរដ្ឋបាលគឺជាគ្រឹះស្ថានសាធារណៈរដ្ឋបាលស្ថិតក្រោមការគ្រប់គ្រងរបស់ក្រសួងមុខងារសាធារណៈ។"
    ],
    [
        "🎓 ត្រៀមមន្ត្រីក្រមការ (ភូមិន្ទរដ្ឋបាល)",
        "យោងតាមសហលក្ខន្តិកៈមន្ត្រីរាជការស៊ីវិល តើក្របខណ្ឌមន្ត្រីរាជការត្រូវបានបែងចែកជាប៉ុន្មានប្រភេទធំៗ?",
        "២ ប្រភេទ (ក, ខ)",
        "៣ ប្រភេទ (ក, ខ, គ)",
        "៤ ប្រភេទ (ក, ខ, គ, ឃ)",
        "៥ ប្រភេទ",
        1,
        "មន្ត្រីរាជការស៊ីវិលត្រូវបានបែងចែកជា ៣ ប្រភេទធំៗ គឺប្រភេទ ក (ឧត្តម), ប្រភេទ ខ (មធ្យម) និងប្រភេទ គ (ក្រោម)។"
    ],
    [
        "🗿 ប្រវត្តិសាស្ត្រខ្មែរ",
        "តើប្រាសាទអង្គរវត្តត្រូវបានកសាងឡើងក្នុងរជ្ជកាលព្រះមហាក្សត្រអង្គណា?",
        "ព្រះបាទជ័យវរ្ម័នទី ៧",
        "ព្រះបាទសូរ្យវរ្ម័នទី ២",
        "ព្រះបាទយសោវរ្ម័នទី ១",
        "ព្រះបាទឥន្ទ្រវរ្ម័នទី ១",
        1,
        "ប្រាសាទអង្គរវត្តត្រូវបានកសាងឡើងនៅដើមសតវត្សរ៍ទី ១២ ដោយព្រះបាទសូរ្យវរ្ម័នទី ២ ដើម្បីឧទ្ទិសថ្វាយព្រះវិស្ណុ។"
    ],
    [
        "⚖️ ច្បាប់ និងរដ្ឋបាល",
        "យោងតាមរដ្ឋធម្មនុញ្ញនៃព្រះរាជាណាចក្រកម្ពុជា តើប្រព័ន្ធគ្រប់គ្រងរដ្ឋជាប្រព័ន្ធអ្វី?",
        "របបរាជាធិបតេយ្យអាស្រ័យរដ្ឋធម្មនុញ្ញ",
        "របបសាធារណរដ្ឋប្រធានាធិបតី",
        "របបសហព័ន្ធ",
        "របបសង្គមនិយម",
        0,
        "មាត្រា ១ នៃរដ្ឋធម្មនុញ្ញចែងថា ប្រទេសកម្ពុជាជារាជាណាចក្រ ដែលព្រះមហាក្សត្រទ្រង់គ្រងរាជ្យ ប៉ុន្តែមិនកាន់អំណាចឡើយ តាមរបបរាជាធិបតេយ្យអាស្រ័យរដ្ឋធម្មនុញ្ញ។"
    ],
    [
        "🏛️ ភូមិវិទ្យាកម្ពុជា",
        "តើភ្នំដែលខ្ពស់ជាងគេបំផុតនៅក្នុងព្រះរាជាណាចក្រកម្ពុជាមានឈ្មោះអ្វី?",
        "ភ្នំបូកគោ",
        "ភ្នំគូលែន",
        "ភ្នំឱរ៉ាល់",
        "ភ្នំត្បែង",
        2,
        "ភ្នំឱរ៉ាល់ គឺជាកំពូលភ្នំដែលខ្ពស់ជាងគេបំផុតនៅកម្ពុជា ដែលមានកម្ពស់ ១៨១៣ ម៉ែត្រ ស្ថិតនៅក្នុងខេត្តកំពង់ស្ពឺ។"
    ],
    [
        "📖 អក្សរសាស្ត្រ និងវប្បធម៌",
        "តើអ្នកនិពន្ធរឿង 'ទុំទាវ' ដ៏ល្បីល្បាញក្នុងអក្សរសិល្ប៍ខ្មែរគឺជានរណា?",
        "ភិក្ខុ សោម",
        "ក្រម ង៉ុយ",
        "ព្រះបាទអង្គឌួង",
        "លោក នូ ហាច",
        0,
        "រឿងទុំទាវជាស្នាដៃអក្សរសិល្ប៍ខ្មែរដ៏ប្រណីត បែបពាក្យកាព្យ ដែលត្រូវបាននិពន្ធឡើងដោយភិក្ខុ សោម នៅឆ្នាំ ១៩១៥។"
    ],
    [
        "💻 វិទ្យាសាស្ត្រ និងបច្ចេកវិទ្យា",
        "តើពាក្យកាត់ 'AI' នៅក្នុងវិស័យបច្ចេកវិទ្យាទំនើបតំណាងឱ្យអ្វី?",
        "Automated Internet",
        "Artificial Intelligence",
        "Advanced Information",
        "Applied Interface",
        1,
        "AI តំណាងឱ្យ Artificial Intelligence ឬ 'បញ្ញាសិប្បនិម្មិត' ដែលជាបច្ចេកវិទ្យាបង្កើតប្រព័ន្ធឆ្លាតវៃដូចមនុស្ស។"
    ],
    [
        "🌏 អាស៊ាន និងពិភពលោក",
        "តើប្រទេសកម្ពុជាបានចូលជាសមាជិកពេញសិទ្ធិនៃសមាគមប្រជាជាតិអាស៊ីអាគ្នេយ៍ (ASEAN) នៅឆ្នាំណា?",
        "ឆ្នាំ ១៩៩៧",
        "ឆ្នាំ ១៩៩៨",
        "ឆ្នាំ ១៩៩៩",
        "ឆ្នាំ ២០០០",
        2,
        "កម្ពុជាបានចូលជាសមាជិកពេញសិទ្ធិទី ១០ នៃសមាគមអាស៊ានជាផ្លូវការនៅថ្ងៃទី ៣០ ខែមេសា ឆ្នាំ ១៩៩៩ នៅទីក្រុងហាណូយ។"
    ],
    [
        "📚 ចំណេះដឹងទូទៅ",
        "តើបឹងទន្លេសាបជាបឹងទឹកសាបធំបំផុតនៅក្នុងតំបន់ណា?",
        "អាស៊ីបូព៌ា",
        "អាស៊ីខាងត្បូង",
        "អាស៊ីអាគ្នេយ៍",
        "អាស៊ីកណ្តាល",
        2,
        "បឹងទន្លេសាបគឺជាបឹងទឹកសាបធំជាងគេបង្អស់នៅក្នុងតំបន់អាស៊ីអាគ្នេយ៍ ដែលមានប្រព័ន្ធអេកូឡូស៊ីសម្បូរបែបបំផុត។"
    ],
    [
        "🎲 សំណួរចម្រុះ",
        "តើរូបិយប័ណ្ណផ្លូវការរបស់ព្រះរាជាណាចក្រកម្ពុជាមានឈ្មោះអ្វី?",
        "ដុល្លារ",
        "បាត",
        "រៀល",
        "ដុង",
        2,
        "ប្រាក់រៀលគឺជារូបិយប័ណ្ណផ្លូវការរបស់កម្ពុជា ដែលត្រូវបានបោះផ្សាយ និងគ្រប់គ្រងដោយធនាគារជាតិនៃកម្ពុជា។"
    ]
]


class DatabaseService:
    """Singleton-like service for Google Sheets database operations."""

    def __init__(self, credentials_path: str = CREDENTIALS_FILE, sheet_name: str = DEFAULT_SHEET_NAME):
        self.credentials_path = credentials_path
        self.sheet_name = sheet_name
        self.client: Optional[gspread.Client] = None
        self.spreadsheet: Optional[gspread.Spreadsheet] = None
        self.is_connected = False
        self.connection_error: Optional[str] = None
        
        # High-performance in-memory cache for settings, users & fallback bank (avoids Google Sheets 429 quota)
        self._settings_cache: Dict[str, str] = {}
        self._settings_cache_time: float = 0.0
        self._SETTINGS_TTL: float = 120.0  # 120 seconds TTL
        self._fallback_cache: List[Dict[str, Any]] = []
        self._fallback_cache_time: float = 0.0
        self._FALLBACK_TTL: float = 60.0  # 60 seconds TTL
        self._users_cache: List[Dict[str, Any]] = []
        self._users_cache_time: float = 0.0
        self._USERS_TTL: float = 25.0  # 25 seconds TTL
        self._user_mistakes_cache: Dict[str, List[Dict[str, Any]]] = {}
        
        # Connect & initialize
        self.connect()

    def connect(self) -> bool:
        """Authenticate with Google Sheets API and open the target spreadsheet."""
        with _db_lock:
            scope = [
                "https://spreadsheets.google.com/feeds",
                "https://www.googleapis.com/auth/drive"
            ]

            creds = None
            # 1. Attempt loading from environment variable JSON string (for cloud deployment)
            json_env = os.getenv("GOOGLE_CREDENTIALS_JSON") or os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON")
            if json_env:
                try:
                    cred_dict = json.loads(json_env)
                    creds = ServiceAccountCredentials.from_json_keyfile_dict(cred_dict, scope)
                    logger.info("Authenticated using GOOGLE_CREDENTIALS_JSON environment variable.")
                except Exception as json_err:
                    logger.warning(f"Failed to parse GOOGLE_CREDENTIALS_JSON environment variable: {json_err}")

            # 2. Attempt loading from file path
            if creds is None:
                if not os.path.exists(self.credentials_path):
                    self.connection_error = f"Credentials file '{self.credentials_path}' not found."
                    logger.warning(self.connection_error)
                    self.is_connected = False
                    return False
                try:
                    creds = ServiceAccountCredentials.from_json_keyfile_name(self.credentials_path, scope)
                except Exception as cred_err:
                    self.connection_error = f"Failed to load credentials from file: {cred_err}"
                    logger.error(self.connection_error)
                    self.is_connected = False
                    return False

            try:
                self.client = gspread.authorize(creds)

                # Open or auto-create spreadsheet
                try:
                    self.spreadsheet = self.client.open(self.sheet_name)
                    logger.info(f"Opened existing spreadsheet: '{self.sheet_name}'")
                except gspread.SpreadsheetNotFound:
                    logger.info(f"Spreadsheet '{self.sheet_name}' not found. Creating a new one...")
                    self.spreadsheet = self.client.create(self.sheet_name)
                    logger.info(f"Created new spreadsheet: '{self.sheet_name}' (ID: {self.spreadsheet.id})")

                self.is_connected = True
                self.connection_error = None
                self._initialize_sheets_and_headers()
                return True

            except Exception as e:
                self.connection_error = str(e)
                self.is_connected = False
                logger.error(f"Failed to connect to Google Sheets: {e}", exc_info=True)
                return False

    def _initialize_sheets_and_headers(self):
        """Auto-creates missing tabs, sets header columns, and seeds initial values."""
        if not self.spreadsheet:
            return

        try:
            existing_worksheets = {ws.title: ws for ws in self.spreadsheet.worksheets()}

            for tab_name, headers in SHEET_TABS.items():
                if tab_name not in existing_worksheets:
                    logger.info(f"Creating worksheet tab: '{tab_name}'")
                    ws = self.spreadsheet.add_worksheet(title=tab_name, rows=200, cols=len(headers) + 2)
                    ws.append_row(headers)
                    existing_worksheets[tab_name] = ws
                else:
                    ws = existing_worksheets[tab_name]
                    # Verify headers if sheet is empty or missing newly added columns
                    rows = ws.get_all_values()
                    if not rows:
                        logger.info(f"Adding headers to empty tab: '{tab_name}'")
                        ws.append_row(headers)
                    elif len(rows[0]) < len(headers):
                        logger.info(f"Extending headers on tab '{tab_name}' ({len(rows[0])} -> {len(headers)} cols)")
                        if ws.col_count < len(headers):
                            ws.resize(cols=len(headers) + 1)
                        ws.update(values=[headers], range_name="A1")

            # Auto-delete default 'Sheet1' if our tabs exist and Sheet1 is empty
            if "Sheet1" in existing_worksheets and len(existing_worksheets) > 1:
                try:
                    sheet1 = existing_worksheets["Sheet1"]
                    if not sheet1.get_all_values():
                        self.spreadsheet.del_worksheet(sheet1)
                except Exception:
                    pass

            # Seed Settings tab
            self._seed_settings(existing_worksheets["Settings"])

            # Seed Fallback_Quizzes tab
            self._seed_fallback_quizzes(existing_worksheets["Fallback_Quizzes"])

        except Exception as e:
            logger.error(f"Error during sheet initialization: {e}", exc_info=True)

    def _seed_settings(self, ws: gspread.Worksheet):
        """Seed default settings if the Settings tab has no entries."""
        try:
            records = ws.get_all_records()
            existing_keys = {str(r.get("Key")).strip() for r in records if "Key" in r}

            for key, val in DEFAULT_SETTINGS.items():
                if key not in existing_keys:
                    logger.info(f"Seeding default setting: {key}='{val}'")
                    ws.append_row([key, val])
        except Exception as e:
            logger.error(f"Error seeding settings: {e}")

    def _seed_fallback_quizzes(self, ws: gspread.Worksheet):
        """Seed initial Khmer fallback quizzes if tab has no quizzes."""
        try:
            records = ws.get_all_records()
            if not records:
                logger.info("Seeding initial Khmer fallback quizzes...")
                for quiz in DEFAULT_FALLBACK_QUIZZES:
                    ws.append_row(quiz)
        except Exception as e:
            logger.error(f"Error seeding fallback quizzes: {e}")

    # ==========================================================
    # SETTINGS HELPERS (HIGH-SPEED IN-MEMORY CACHED)
    # ==========================================================

    def _refresh_settings_cache(self) -> Dict[str, str]:
        """Fetch all settings from Google Sheets once and populate memory cache."""
        settings = dict(DEFAULT_SETTINGS)
        if not self.is_connected or not self.spreadsheet:
            self._settings_cache = settings
            self._settings_cache_time = time.time()
            return settings

        try:
            ws = self.spreadsheet.worksheet("Settings")
            records = ws.get_all_records()
            for r in records:
                k = str(r.get("Key", "")).strip()
                v = str(r.get("Value", "")).strip()
                if k:
                    settings[k] = v
            self._settings_cache = settings
            self._settings_cache_time = time.time()
            logger.debug(f"Refreshed settings cache with {len(settings)} items.")
        except Exception as e:
            logger.warning(f"Error refreshing settings cache: {e}")
            if not self._settings_cache:
                self._settings_cache = settings
        return self._settings_cache

    def invalidate_settings_cache(self):
        """Force the cache to expire so the next read fetches fresh data."""
        self._settings_cache_time = 0.0

    def get_setting(self, key: str, default: str = "") -> str:
        """Fetch a setting value by Key using instant in-memory cache (0ms latency)."""
        now = time.time()
        if not self._settings_cache or (now - self._settings_cache_time) > self._SETTINGS_TTL:
            with _db_lock:
                if not self._settings_cache or (time.time() - self._settings_cache_time) > self._SETTINGS_TTL:
                    self._refresh_settings_cache()

        val = self._settings_cache.get(key)
        if val is not None and str(val).strip() != "":
            return str(val).strip()
        return os.getenv(key, default)

    def set_setting(self, key: str, value: str) -> bool:
        """Update or insert a setting value in Google Sheets and update memory cache instantly."""
        val_str = str(value).strip()
        # Immediately update in-memory cache so all consumers see the new value with 0ms delay
        self._settings_cache[key] = val_str
        self._settings_cache_time = time.time()

        if not self.is_connected or not self.spreadsheet:
            return False

        with _db_lock:
            try:
                ws = self.spreadsheet.worksheet("Settings")
                cell = ws.find(key)
                if cell:
                    ws.update_cell(cell.row, 2, val_str)
                else:
                    ws.append_row([key, val_str])
                return True
            except Exception as e:
                logger.error(f"Error setting '{key}' in Google Sheet: {e}")
                return False

    def get_all_settings(self, force_refresh: bool = False) -> Dict[str, str]:
        """Fetch all settings as a key-value dictionary with high-speed caching."""
        now = time.time()
        if force_refresh or not self._settings_cache or (now - self._settings_cache_time) > self._SETTINGS_TTL:
            with _db_lock:
                self._refresh_settings_cache()
        return dict(self._settings_cache)

    # ==========================================================
    # USER & SCORING HELPERS (CACHED & BATCHED)
    # ==========================================================

    def _get_cached_users(self, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """Return all users using a 25s in-memory cache to avoid redundant Google Sheets reads."""
        if not self.is_connected or not self.spreadsheet:
            return list(self._users_cache)

        now = time.time()
        if not force_refresh and self._users_cache and (now - self._users_cache_time) < self._USERS_TTL:
            return [dict(u) for u in self._users_cache]

        with _db_lock:
            now = time.time()
            if not force_refresh and self._users_cache and (now - self._users_cache_time) < self._USERS_TTL:
                return [dict(u) for u in self._users_cache]
            try:
                ws = self.spreadsheet.worksheet("Users")
                records = ws.get_all_records()
                parsed = []
                for r in records:
                    uid = str(r.get("User_ID", "")).strip()
                    if uid:
                        played_val = int(r.get("Total_Played", 0) or 0)
                        score_val = int(r.get("Score", 0) or 0)
                        raw_correct = r.get("Correct_Count", "")
                        if raw_correct != "" and raw_correct is not None:
                            correct_val = int(raw_correct or 0)
                        else:
                            correct_val = min(played_val, score_val // 10)
                        streak_val = int(r.get("Streak_Days", 0) or 0)
                        last_date_val = str(r.get("Last_Played_Date", "") or "").strip()
                        parsed.append({
                            "User_ID": uid,
                            "Username": str(r.get("Username", "")),
                            "Full_Name": str(r.get("Full_Name", "")),
                            "Date_Joined": str(r.get("Date_Joined", "")),
                            "Total_Played": played_val,
                            "Score": score_val,
                            "Correct_Count": correct_val,
                            "Streak_Days": streak_val,
                            "Last_Played_Date": last_date_val
                        })
                self._users_cache = parsed
                self._users_cache_time = time.time()
                return [dict(u) for u in parsed]
            except Exception as e:
                logger.warning(f"Error refreshing Users cache (using last snapshot): {e}")
                return [dict(u) for u in self._users_cache]

    def register_user(self, user_id: int, username: str, full_name: str) -> bool:
        """Register a user in the Users tab if not already registered (single batch update)."""
        if not self.is_connected or not self.spreadsheet:
            return False

        user_id_str = str(user_id).strip()
        uname = username or ""
        fname = full_name or ""

        # Fast-path check against warm cache if user exists and metadata unchanged
        if self._users_cache and (time.time() - self._users_cache_time) < self._USERS_TTL:
            for cu in self._users_cache:
                if cu["User_ID"] == user_id_str and cu["Username"] == uname and cu["Full_Name"] == fname:
                    return True

        with _db_lock:
            try:
                ws = self.spreadsheet.worksheet("Users")
                records = ws.get_all_records()

                for idx, r in enumerate(records, start=2):
                    if str(r.get("User_ID", "")).strip() == user_id_str:
                        if (str(r.get("Username", "")) != uname) or (str(r.get("Full_Name", "")) != fname):
                            ws.update(values=[[uname, fname]], range_name=f"B{idx}:C{idx}")
                        for cu in self._users_cache:
                            if cu["User_ID"] == user_id_str:
                                cu["Username"] = uname
                                cu["Full_Name"] = fname
                        return True

                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                ws.append_row([user_id_str, uname, fname, now_str, 0, 0, 0, 0, ""])
                if self._users_cache:
                    self._users_cache.append({
                        "User_ID": user_id_str,
                        "Username": uname,
                        "Full_Name": fname,
                        "Date_Joined": now_str,
                        "Total_Played": 0,
                        "Score": 0,
                        "Correct_Count": 0,
                        "Streak_Days": 0,
                        "Last_Played_Date": ""
                    })
                logger.info(f"Registered new user: {user_id_str} ({fname})")
                return True
            except Exception as e:
                logger.error(f"Error registering user {user_id}: {e}")
                return False

    def get_user(self, user_id: int) -> Optional[Dict[str, Any]]:
        """Fetch a specific user record by User_ID using cached Users snapshot."""
        user_id_str = str(user_id).strip()
        for u in self._get_cached_users():
            if u["User_ID"] == user_id_str:
                return u
        return None

    @staticmethod
    def _compute_next_streak(last_played_date: str, current_streak: int) -> Tuple[int, str]:
        """Calculate updated daily streak count and today's YYYY-MM-DD date string."""
        today_str = datetime.now().strftime("%Y-%m-%d")
        yesterday_str = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
        clean_last = str(last_played_date or "").strip()
        if clean_last == today_str:
            return (max(1, int(current_streak or 0)), today_str)
        if clean_last == yesterday_str:
            return (max(1, int(current_streak or 0)) + 1, today_str)
        return (1, today_str)

    def update_user_score(self, user_id: int, is_correct: bool, points_if_correct: int = 10) -> Tuple[int, int]:
        """
        Increment Total_Played (+1), Score (+points_if_correct if is_correct else +0),
        exact Correct_Count, and Daily Streak using a single batch write.
        Returns tuple of (new_total_played, new_score).
        """
        if not self.is_connected or not self.spreadsheet:
            return (0, 0)

        user_id_str = str(user_id).strip()
        points_to_add = int(points_if_correct) if is_correct else 0

        with _db_lock:
            try:
                ws = self.spreadsheet.worksheet("Users")
                records = ws.get_all_records()

                target_row = None
                current_played = 0
                current_score = 0
                current_correct = 0
                current_streak = 0
                last_played_date = ""

                for idx, r in enumerate(records, start=2):
                    if str(r.get("User_ID", "")).strip() == user_id_str:
                        target_row = idx
                        current_played = int(r.get("Total_Played", 0) or 0)
                        current_score = int(r.get("Score", 0) or 0)
                        raw_corr = r.get("Correct_Count", "")
                        current_correct = int(raw_corr or 0) if raw_corr != "" and raw_corr is not None else min(current_played, current_score // 10)
                        current_streak = int(r.get("Streak_Days", 0) or 0)
                        last_played_date = str(r.get("Last_Played_Date", "") or "").strip()
                        break

                new_played = current_played + 1
                new_score = current_score + points_to_add
                new_correct = current_correct + (1 if is_correct else 0)
                new_streak, today_str = self._compute_next_streak(last_played_date, current_streak)

                if target_row:
                    # Single batch update for Col E..I (Total_Played, Score, Correct_Count, Streak_Days, Last_Played_Date)
                    ws.update(
                        values=[[new_played, new_score, new_correct, new_streak, today_str]],
                        range_name=f"E{target_row}:I{target_row}"
                    )
                else:
                    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    ws.append_row([user_id_str, "", "Anonymous", now_str, new_played, new_score, new_correct, new_streak, today_str])

                # Synchronize in-memory cache immediately
                found_in_cache = False
                for cu in self._users_cache:
                    if cu["User_ID"] == user_id_str:
                        cu["Total_Played"] = new_played
                        cu["Score"] = new_score
                        cu["Correct_Count"] = new_correct
                        cu["Streak_Days"] = new_streak
                        cu["Last_Played_Date"] = today_str
                        found_in_cache = True
                        break
                if not found_in_cache and self._users_cache:
                    self._users_cache.append({
                        "User_ID": user_id_str,
                        "Username": "",
                        "Full_Name": "Anonymous",
                        "Date_Joined": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "Total_Played": new_played,
                        "Score": new_score,
                        "Correct_Count": new_correct,
                        "Streak_Days": new_streak,
                        "Last_Played_Date": today_str
                    })

                return (new_played, new_score)
            except Exception as e:
                logger.error(f"Error updating score for user {user_id}: {e}")
                return (0, 0)

    def predict_and_queue_score_update(
        self,
        user_id: int,
        is_correct: bool,
        points_if_correct: int = 10
    ) -> Tuple[int, int]:
        """
        Optimistically increment user score, correct count & daily streak in memory in ~0ms
        so Auto-Next delivers instantly, while persisting the batch update in a daemon thread.
        """
        user_id_str = str(user_id).strip()
        points = int(points_if_correct) if is_correct else 0

        # Ensure cache is warm once
        users = self._get_cached_users()
        new_played = 1
        new_score = points

        with _db_lock:
            matched = False
            for cu in self._users_cache:
                if cu["User_ID"] == user_id_str:
                    cu["Total_Played"] = int(cu.get("Total_Played", 0) or 0) + 1
                    cu["Score"] = int(cu.get("Score", 0) or 0) + points
                    cu["Correct_Count"] = int(cu.get("Correct_Count", 0) or 0) + (1 if is_correct else 0)
                    ns, today_str = self._compute_next_streak(cu.get("Last_Played_Date", ""), cu.get("Streak_Days", 0))
                    cu["Streak_Days"] = ns
                    cu["Last_Played_Date"] = today_str
                    new_played = cu["Total_Played"]
                    new_score = cu["Score"]
                    matched = True
                    break
            if not matched:
                for u in users:
                    if u["User_ID"] == user_id_str:
                        new_played = u["Total_Played"] + 1
                        new_score = u["Score"] + points
                        break

        threading.Thread(
            target=self.update_user_score,
            args=(user_id, is_correct, points_if_correct),
            daemon=True
        ).start()
        return (new_played, new_score)

    def add_bonus_score_async(self, user_id: int, bonus_points: int) -> None:
        """Grant bonus points (e.g., passing Mock Exam) optimistically in cache and persist in background."""
        if bonus_points <= 0:
            return
        user_id_str = str(user_id).strip()
        with _db_lock:
            for cu in self._users_cache:
                if cu["User_ID"] == user_id_str:
                    cu["Score"] = int(cu.get("Score", 0) or 0) + int(bonus_points)
                    break
        threading.Thread(
            target=self.adjust_user_score,
            args=(user_id, int(bonus_points)),
            daemon=True
        ).start()

    def get_top_leaderboard(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Fetch the top users sorted descending by Score using cached Users snapshot."""
        users = self._get_cached_users()
        if not users:
            return []

        users.sort(key=lambda x: (x["Score"], x["Total_Played"]), reverse=True)
        for rank, u in enumerate(users, start=1):
            u["Rank"] = rank
        return users[:limit]

    def get_user_rank_and_stats(self, user_id: int) -> Tuple[Optional[int], int, int]:
        """
        Get specific user's (Rank, Total_Played, Score).
        Returns (rank, total_played, score).
        """
        user_id_str = str(user_id).strip()
        leaderboard = self.get_top_leaderboard(limit=10000)
        for u in leaderboard:
            if u["User_ID"] == user_id_str:
                return (u["Rank"], u["Total_Played"], u["Score"])
        return (None, 0, 0)

    def get_all_users(self) -> List[Dict[str, Any]]:
        """Fetch all user records for broadcasting & admin management."""
        return self._get_cached_users()

    # ==========================================================
    # REQUESTS & FALLBACKS
    # ==========================================================

    def add_fallback_quiz(
        self,
        category: str,
        question: str,
        opt_a: str,
        opt_b: str,
        opt_c: str,
        opt_d: str,
        correct_index: int,
        explanation: str
    ) -> bool:
        """Add a new quiz directly to the Fallback_Quizzes worksheet (prevents duplicates)."""
        if not self.is_connected or not self.spreadsheet:
            return False

        with _db_lock:
            try:
                ws = self.spreadsheet.worksheet("Fallback_Quizzes")
                clean_q = question.strip()
                # Check warm fallback cache first before hitting Sheets API
                if self._fallback_cache and (time.time() - self._fallback_cache_time) < self._FALLBACK_TTL:
                    existing_questions = [q.get("Question", "") for q in self._fallback_cache]
                else:
                    existing_questions = ws.col_values(2)

                if any(clean_q.lower() == str(eq).strip().lower() for eq in existing_questions):
                    logger.debug(f"Quiz already exists in sheet: '{clean_q[:40]}...'")
                    return False

                new_row = [
                    category.strip(),
                    clean_q,
                    opt_a.strip(),
                    opt_b.strip(),
                    opt_c.strip(),
                    opt_d.strip(),
                    int(correct_index),
                    explanation.strip()
                ]
                ws.append_row(new_row)
                if self._fallback_cache:
                    self._fallback_cache.append({
                        "Category": new_row[0],
                        "Question": new_row[1],
                        "Option_A": new_row[2],
                        "Option_B": new_row[3],
                        "Option_C": new_row[4],
                        "Option_D": new_row[5],
                        "Correct_Index": new_row[6],
                        "Explanation": new_row[7]
                    })
                else:
                    self._fallback_cache_time = 0.0
                logger.info(f"Successfully saved quiz to Google Sheet: '{clean_q[:40]}...'")
                return True
            except Exception as e:
                logger.error(f"Error adding quiz to sheet: {e}")
                return False

    def delete_fallback_quiz(self, question_text: str) -> bool:
        """Delete a fallback quiz by matching question text."""
        if not self.is_connected or not self.spreadsheet:
            return False

        with _db_lock:
            try:
                ws = self.spreadsheet.worksheet("Fallback_Quizzes")
                records = ws.get_all_records()
                for idx, r in enumerate(records, start=2):
                    if str(r.get("Question", "")).strip() == question_text.strip():
                        ws.delete_rows(idx)
                        self._fallback_cache_time = 0.0  # invalidate fallback cache
                        logger.info(f"Deleted fallback quiz: '{question_text[:40]}...'")
                        return True
                return False
            except Exception as e:
                logger.error(f"Error deleting fallback quiz: {e}")
                return False

    def adjust_user_score(self, user_id: int, score_delta: int) -> Optional[int]:
        """Adjust a user's score by a given delta (positive or negative)."""
        if not self.is_connected or not self.spreadsheet:
            return None

        user_id_str = str(user_id)
        with _db_lock:
            try:
                ws = self.spreadsheet.worksheet("Users")
                records = ws.get_all_records()
                for idx, r in enumerate(records, start=2):
                    if str(r.get("User_ID", "")).strip() == user_id_str:
                        current_score = int(r.get("Score", 0) or 0)
                        new_score = max(0, current_score + score_delta)
                        ws.update_cell(idx, 6, new_score)
                        self._users_cache_time = 0.0
                        return new_score
                return None
            except Exception as e:
                logger.error(f"Error adjusting score for {user_id}: {e}")
                return None

    def get_user_profile(self, user_id: int) -> Dict[str, Any]:
        """
        Calculate and return user profile details including rank,
        estimated accuracy percentage, and earned cultural badges in a single cached pass.
        """
        user_id_str = str(user_id).strip()
        leaderboard = self.get_top_leaderboard(limit=10000)
        user_record = None
        for u in leaderboard:
            if u["User_ID"] == user_id_str:
                user_record = u
                break

        rank = user_record["Rank"] if user_record else None
        played = user_record["Total_Played"] if user_record else 0
        score = user_record["Score"] if user_record else 0
        correct_count = min(played, user_record.get("Correct_Count", score // 10)) if user_record else 0
        streak_days = user_record.get("Streak_Days", 0) if user_record else 0
        last_played_date = user_record.get("Last_Played_Date", "") if user_record else ""

        accuracy = round((correct_count / played * 100), 1) if played > 0 else 0.0

        # Cultural Badges based on score
        if score >= 300:
            badge = "👑 បណ្ឌិតប្រាជ្ញា (Sage Master)"
        elif score >= 150:
            badge = "🥇 ជើងឯកចំណេះដឹង (Knowledge Champion)"
        elif score >= 50:
            badge = "🥈 អ្នកស្វែងយល់ (Avid Scholar)"
        elif score >= 10:
            badge = "🥉 អ្នកចាប់ផ្តើម (Promising Novice)"
        else:
            badge = "🌱 សមាជិកថ្មី (New Explorer)"

        return {
            "user_id": str(user_id),
            "full_name": user_record.get("Full_Name", "Anonymous") if user_record else "Anonymous",
            "username": user_record.get("Username", "") if user_record else "",
            "date_joined": user_record.get("Date_Joined", "ថ្មីៗនេះ") if user_record else "ថ្មីៗនេះ",
            "rank": rank,
            "total_played": played,
            "score": score,
            "correct_count": correct_count,
            "accuracy": accuracy,
            "streak_days": streak_days,
            "last_played_date": last_played_date,
            "badge": badge
        }

    def log_topic_request(self, user_id: int, username: str, topic: str) -> bool:
        """Log a new topic request from a user in the Requests tab."""
        if not self.is_connected or not self.spreadsheet:
            return False

        with _db_lock:
            try:
                ws = self.spreadsheet.worksheet("Requests")
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                ws.append_row([str(user_id), username or "", topic.strip(), now_str])
                logger.info(f"Logged topic request from {user_id}: '{topic}'")
                return True
            except Exception as e:
                logger.error(f"Error logging topic request: {e}")
                return False

    def get_all_requests(self) -> List[Dict[str, Any]]:
        """Fetch all topic requests submitted by users."""
        if not self.is_connected or not self.spreadsheet:
            return []

        with _db_lock:
            try:
                ws = self.spreadsheet.worksheet("Requests")
                return ws.get_all_records()
            except Exception as e:
                logger.error(f"Error getting requests: {e}")
                return []

    def delete_topic_request(self, user_id: str, topic_text: str) -> bool:
        """Delete a specific topic request matching user_id and topic_text."""
        if not self.is_connected or not self.spreadsheet:
            return False

        with _db_lock:
            try:
                ws = self.spreadsheet.worksheet("Requests")
                records = ws.get_all_records()
                for idx, r in enumerate(records, start=2):
                    if str(r.get("User_ID", "")).strip() == str(user_id).strip() and str(r.get("Topic_Requested", "")).strip() == str(topic_text).strip():
                        ws.delete_rows(idx)
                        logger.info(f"Deleted topic request from {user_id}: '{topic_text[:30]}'")
                        return True
                return False
            except Exception as e:
                logger.error(f"Error deleting topic request: {e}")
                return False

    def clear_all_topic_requests(self) -> bool:
        """Clear all topic requests while retaining headers."""
        if not self.is_connected or not self.spreadsheet:
            return False

        with _db_lock:
            try:
                ws = self.spreadsheet.worksheet("Requests")
                headers = SHEET_TABS["Requests"]
                ws.clear()
                ws.append_row(headers)
                logger.info("Cleared all topic requests from Requests tab.")
                return True
            except Exception as e:
                logger.error(f"Error clearing topic requests: {e}")
                return False

    def delete_user(self, user_id: int) -> bool:
        """Permanently delete a user from the Users tab."""
        if not self.is_connected or not self.spreadsheet:
            return False

        user_id_str = str(user_id).strip()
        with _db_lock:
            try:
                ws = self.spreadsheet.worksheet("Users")
                records = ws.get_all_records()
                for idx, r in enumerate(records, start=2):
                    if str(r.get("User_ID", "")).strip() == user_id_str:
                        ws.delete_rows(idx)
                        self._users_cache_time = 0.0
                        logger.info(f"Deleted user {user_id} from Users tab.")
                        return True
                return False
            except Exception as e:
                logger.error(f"Error deleting user {user_id}: {e}")
                return False

    def reset_user_score(self, user_id: int) -> bool:
        """Reset a user's Total_Played and Score back to 0."""
        if not self.is_connected or not self.spreadsheet:
            return False

        user_id_str = str(user_id).strip()
        with _db_lock:
            try:
                ws = self.spreadsheet.worksheet("Users")
                records = ws.get_all_records()
                for idx, r in enumerate(records, start=2):
                    if str(r.get("User_ID", "")).strip() == user_id_str:
                        ws.update(values=[[0, 0, 0, 0, ""]], range_name=f"E{idx}:I{idx}")
                        self._users_cache_time = 0.0
                        logger.info(f"Reset scores for user {user_id} to 0.")
                        return True
                return False
            except Exception as e:
                logger.error(f"Error resetting score for user {user_id}: {e}")
                return False

    def reset_all_leaderboard_scores(self) -> bool:
        """Reset Total_Played and Score to 0 for all users in Users tab."""
        if not self.is_connected or not self.spreadsheet:
            return False

        with _db_lock:
            try:
                ws = self.spreadsheet.worksheet("Users")
                records = ws.get_all_records()
                if not records:
                    return True
                num_rows = len(records)
                zero_data = [[0, 0, 0, 0, ""] for _ in range(num_rows)]
                ws.update(values=zero_data, range_name=f"E2:I{num_rows + 1}")
                self._users_cache_time = 0.0
                logger.info(f"Reset leaderboard scores for all {num_rows} users.")
                return True
            except Exception as e:
                logger.error(f"Error resetting all leaderboard scores: {e}")
                return False

    @staticmethod
    def _filter_quizzes_by_category(quizzes: List[Dict[str, Any]], category: Optional[str]) -> List[Dict[str, Any]]:
        """Filter fallback quizzes by category while supporting legacy aliases and mixed categories."""
        if not category or category in ("🎲 ចម្រុះ", "🎲 សំណួរចម្រុះ"):
            return quizzes

        alias_groups = {
            "⚖️ ច្បាប់ និងរដ្ឋបាល": {"⚖️ ច្បាប់ និងរដ្ឋបាល", "⚖️ ច្បាប់"},
            "⚖️ ច្បាប់": {"⚖️ ច្បាប់ និងរដ្ឋបាល", "⚖️ ច្បាប់"},
            "🎓 ត្រៀមមន្ត្រីក្រមការ (ភូមិន្ទរដ្ឋបាល)": {
                "🎓 ត្រៀមមន្ត្រីក្រមការ (ភូមិន្ទរដ្ឋបាល)",
                "🎓 ត្រៀមប្រឡងមន្ត្រីក្រមការ",
            },
        }
        accepted = alias_groups.get(category, {category})
        matching = [q for q in quizzes if q.get("Category", "").strip() in accepted]
        return matching if matching else quizzes

    def get_fallback_quizzes(self, category: Optional[str] = None) -> List[Dict[str, Any]]:
        """Fetch fallback quizzes with 60s in-memory caching to avoid Google Sheets 429 limits."""
        default_quizzes = [
            {
                "Category": item[0],
                "Question": item[1],
                "Option_A": item[2],
                "Option_B": item[3],
                "Option_C": item[4],
                "Option_D": item[5],
                "Correct_Index": int(item[6]),
                "Explanation": item[7]
            }
            for item in DEFAULT_FALLBACK_QUIZZES
        ]
        if not self.is_connected or not self.spreadsheet:
            return self._filter_quizzes_by_category(default_quizzes, category)

        now = time.time()
        if self._fallback_cache and (now - self._fallback_cache_time) < self._FALLBACK_TTL:
            return self._filter_quizzes_by_category(self._fallback_cache, category)

        with _db_lock:
            try:
                ws = self.spreadsheet.worksheet("Fallback_Quizzes")
                records = ws.get_all_records()
                formatted = [
                    {
                        "Category": str(r.get("Category", "")),
                        "Question": str(r.get("Question", "")),
                        "Option_A": str(r.get("Option_A", "")),
                        "Option_B": str(r.get("Option_B", "")),
                        "Option_C": str(r.get("Option_C", "")),
                        "Option_D": str(r.get("Option_D", "")),
                        "Correct_Index": int(r.get("Correct_Index", 0)),
                        "Explanation": str(r.get("Explanation", ""))
                    }
                    for r in records
                ]
                if formatted:
                    self._fallback_cache = formatted
                    self._fallback_cache_time = time.time()
                    return self._filter_quizzes_by_category(formatted, category)
                return self._filter_quizzes_by_category(default_quizzes, category)
            except Exception as e:
                logger.warning(f"Error refreshing fallback quizzes (using cache/default): {e}")
                pool = self._fallback_cache if self._fallback_cache else default_quizzes
                return self._filter_quizzes_by_category(pool, category)

    # ==========================================================
    # PERSISTENT USER QUIZ HISTORY
    # ==========================================================

    def get_user_question_history(self, user_id: int) -> List[Dict[str, str]]:
        """Load persisted asked-question history for a user from the User_History sheet."""
        if not self.is_connected or not self.spreadsheet or not user_id:
            return []

        user_id_str = str(user_id).strip()
        with _db_lock:
            try:
                try:
                    ws = self.spreadsheet.worksheet("User_History")
                except gspread.WorksheetNotFound:
                    ws = self.spreadsheet.add_worksheet(title="User_History", rows=200, cols=5)
                    ws.append_row(SHEET_TABS["User_History"])
                    return []

                records = ws.get_all_records()
                for r in records:
                    if str(r.get("User_ID", "")).strip() == user_id_str:
                        raw_json = str(r.get("Recent_Questions_JSON", "[]")).strip()
                        if not raw_json:
                            return []
                        parsed = json.loads(raw_json)
                        if isinstance(parsed, list):
                            return [item for item in parsed if isinstance(item, dict) and item.get("q")]
                        return []
                return []
            except Exception as e:
                logger.warning(f"Error loading User_History for {user_id}: {e}")
                return []

    def save_user_question_history(self, user_id: int, history_items: List[Dict[str, str]]) -> bool:
        """Persist a user's recent question history (last 120 items) to Google Sheets."""
        if not self.is_connected or not self.spreadsheet or not user_id:
            return False

        user_id_str = str(user_id).strip()
        # Keep compact entries under Google Sheets 50k char cell limit
        compact = [
            {"q": str(item.get("q", ""))[:160], "a": str(item.get("a", ""))[:60]}
            for item in history_items[-120:]
            if item.get("q")
        ]
        payload = json.dumps(compact, ensure_ascii=False)
        while len(payload) > 45000 and len(compact) > 10:
            compact = compact[10:]
            payload = json.dumps(compact, ensure_ascii=False)

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with _db_lock:
            try:
                try:
                    ws = self.spreadsheet.worksheet("User_History")
                except gspread.WorksheetNotFound:
                    ws = self.spreadsheet.add_worksheet(title="User_History", rows=200, cols=5)
                    ws.append_row(SHEET_TABS["User_History"])

                col_ids = ws.col_values(1)
                target_row = None
                for idx, val in enumerate(col_ids, start=1):
                    if idx == 1:
                        continue
                    if str(val).strip() == user_id_str:
                        target_row = idx
                        break

                if target_row:
                    ws.update(values=[[payload, now_str]], range_name=f"B{target_row}:C{target_row}")
                else:
                    ws.append_row([user_id_str, payload, now_str])
                return True
            except Exception as e:
                logger.warning(f"Error saving User_History for {user_id}: {e}")
                return False

    # ==========================================================
    # PERSISTENT USER MISTAKES BANK (REVIEW WRONG ANSWERS)
    # ==========================================================

    def get_user_mistakes(self, user_id: int, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """Load persisted wrong-answer quizzes for a user (cached in memory)."""
        if not user_id:
            return []
        user_id_str = str(user_id).strip()
        if not force_refresh and user_id_str in self._user_mistakes_cache:
            return [dict(m) for m in self._user_mistakes_cache[user_id_str]]

        if not self.is_connected or not self.spreadsheet:
            return []

        with _db_lock:
            try:
                try:
                    ws = self.spreadsheet.worksheet("User_Mistakes")
                except gspread.WorksheetNotFound:
                    ws = self.spreadsheet.add_worksheet(title="User_Mistakes", rows=200, cols=5)
                    ws.append_row(SHEET_TABS["User_Mistakes"])
                    self._user_mistakes_cache[user_id_str] = []
                    return []

                records = ws.get_all_records()
                for r in records:
                    if str(r.get("User_ID", "")).strip() == user_id_str:
                        raw_json = str(r.get("Mistakes_JSON", "[]")).strip()
                        parsed = json.loads(raw_json) if raw_json else []
                        valid = [
                            m for m in parsed
                            if isinstance(m, dict) and m.get("question") and isinstance(m.get("options"), list) and len(m["options"]) == 4
                        ]
                        self._user_mistakes_cache[user_id_str] = valid[-40:]
                        return [dict(m) for m in self._user_mistakes_cache[user_id_str]]

                self._user_mistakes_cache[user_id_str] = []
                return []
            except Exception as e:
                logger.warning(f"Error loading User_Mistakes for {user_id}: {e}")
                return []

    def _save_user_mistakes_to_sheet(self, user_id: int, mistakes: List[Dict[str, Any]]) -> bool:
        """Persist up to 40 compact mistake quizzes to Google Sheets User_Mistakes tab."""
        if not self.is_connected or not self.spreadsheet or not user_id:
            return False

        user_id_str = str(user_id).strip()
        compact = [
            {
                "category": str(m.get("category", "🎲 សំណួរចម្រុះ"))[:60],
                "question": str(m.get("question", ""))[:260],
                "options": [str(opt)[:95] for opt in m.get("options", [])[:4]],
                "correct_option_id": int(m.get("correct_option_id", 0)),
                "explanation": str(m.get("explanation", ""))[:195],
            }
            for m in mistakes[-40:]
            if m.get("question") and isinstance(m.get("options"), list) and len(m["options"]) == 4
        ]
        payload = json.dumps(compact, ensure_ascii=False)
        while len(payload) > 45000 and len(compact) > 5:
            compact = compact[5:]
            payload = json.dumps(compact, ensure_ascii=False)

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with _db_lock:
            try:
                try:
                    ws = self.spreadsheet.worksheet("User_Mistakes")
                except gspread.WorksheetNotFound:
                    ws = self.spreadsheet.add_worksheet(title="User_Mistakes", rows=200, cols=5)
                    ws.append_row(SHEET_TABS["User_Mistakes"])

                col_ids = ws.col_values(1)
                target_row = None
                for idx, val in enumerate(col_ids, start=1):
                    if idx == 1:
                        continue
                    if str(val).strip() == user_id_str:
                        target_row = idx
                        break

                if target_row:
                    ws.update(values=[[payload, now_str]], range_name=f"B{target_row}:C{target_row}")
                else:
                    ws.append_row([user_id_str, payload, now_str])
                return True
            except Exception as e:
                logger.warning(f"Error saving User_Mistakes for {user_id}: {e}")
                return False

    def record_user_mistake(self, user_id: int, quiz_data: Dict[str, Any], persist: bool = True) -> int:
        """Save a wrongly answered quiz into the user's mistakes bank and return total count."""
        if not user_id or not quiz_data or not quiz_data.get("question"):
            return 0
        options = quiz_data.get("options", [])
        if not isinstance(options, list) or len(options) != 4:
            return 0

        user_id_str = str(user_id).strip()
        existing = self.get_user_mistakes(user_id)
        q_clean = str(quiz_data["question"]).strip()

        # Deduplicate by exact question text (keep latest at end)
        filtered = [m for m in existing if str(m.get("question", "")).strip() != q_clean]
        filtered.append({
            "category": str(quiz_data.get("category", "🎲 សំណួរចម្រុះ")),
            "question": q_clean,
            "options": [str(opt) for opt in options],
            "correct_option_id": int(quiz_data.get("correct_option_id", 0)),
            "explanation": str(quiz_data.get("explanation", "")),
        })
        filtered = filtered[-40:]
        self._user_mistakes_cache[user_id_str] = filtered

        if persist:
            threading.Thread(
                target=self._save_user_mistakes_to_sheet,
                args=(user_id, list(filtered)),
                daemon=True
            ).start()
        return len(filtered)

    def remove_user_mistake(self, user_id: int, question_text: str, persist: bool = True) -> int:
        """Remove a mastered question from the user's mistakes bank and return remaining count."""
        if not user_id or not question_text:
            return 0
        user_id_str = str(user_id).strip()
        existing = self.get_user_mistakes(user_id)
        q_clean = str(question_text).strip()
        remaining = [m for m in existing if str(m.get("question", "")).strip() != q_clean]
        self._user_mistakes_cache[user_id_str] = remaining

        if persist and len(remaining) != len(existing):
            threading.Thread(
                target=self._save_user_mistakes_to_sheet,
                args=(user_id, list(remaining)),
                daemon=True
            ).start()
        return len(remaining)

    # ==========================================================
    # STATS HELPERS
    # ==========================================================

    def get_stats(self) -> Dict[str, Any]:
        """Fetch dashboard statistics."""
        stats = {
            "total_users": 0,
            "total_questions_answered": 0,
            "total_requests": 0,
            "is_connected": self.is_connected,
            "connection_error": self.connection_error
        }

        if not self.is_connected or not self.spreadsheet:
            return stats

        try:
            user_records = self._get_cached_users()
            stats["total_users"] = len(user_records)
            stats["total_questions_answered"] = sum(
                int(r.get("Total_Played", 0) or 0) for r in user_records
            )

            with _db_lock:
                req_ws = self.spreadsheet.worksheet("Requests")
                stats["total_requests"] = len(req_ws.get_all_records())
        except Exception as e:
            logger.error(f"Error calculating stats: {e}")

        return stats


# Global database instance
db = DatabaseService()

