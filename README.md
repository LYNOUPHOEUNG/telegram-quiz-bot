# 🇰🇭 Telegram Quiz Bot with Streamlit Admin Dashboard & Gemini AI

A complete, production-ready, culturally localized (Khmer) Telegram Quiz Bot integrated with a **Streamlit Dark-Mode Admin Dashboard**, **Google Gemini AI**, and **Google Sheets Database**.

---

## 🌟 Key Features

1. **Culturally Localized Khmer Experience**:
   - Polite, respectful Khmer language throughout with cultural emojis (`🙏`, `🎉`, `👏`, `⏳`, `💡`).
   - 4 Specialized Quiz Categories:
     - ⚖️ **ច្បាប់ (Law)**: Cambodian administrative law (រដ្ឋបាលឃុំ-សង្កាត់), constitution, traffic law, basic civil/criminal law.
     - 🗿 **ប្រវត្តិសាស្ត្រខ្មែរ (Khmer History)**: Pre-Angkor, Angkor, Post-Angkor eras, kings, temples, and national heroes.
     - 📚 **ចំណេះដឹងទូទៅ (General Knowledge)**: Science, geography, ASEAN, Khmer literature, and world facts.
     - 🎲 **ចម្រុះ (Random Mix)**: Combined dynamic questions.
   - 3 Difficulty levels: `🟢 ងាយ` (Easy), `🟡 មធ្យម` (Medium), `🔴 ពិបាក` (Hard).

2. **Google Gemini AI Engine (`gemini-3.5-flash-lite`)**:
   - Generates culturally rich, unique multiple-choice questions on demand.
   - **Anti-Repetition Tracking**: Remembers questions previously asked to each user so they never receive duplicate questions.
   - Strict JSON output format matching Telegram Poll API limits.
   - **Automatic Fallback Mechanism**: If Gemini API times out or hits quota limits, the bot automatically selects an unrepeated quiz from the `Fallback_Quizzes` Google Sheet tab.
   - **Clear Answer Reveal**: When users answer incorrectly, the bot immediately reveals the correct answer and explanation, without forcing them to answer again, and provides a direct "▶️ សំណួរបន្ទាប់" button.

3. **Google Sheets Database (`gspread` & `oauth2client`)**:
   - Auto-checks and creates 4 worksheets and column headers on first run:
     - `Settings`: Columns `[Key, Value]`
     - `Users`: Columns `[User_ID, Username, Full_Name, Date_Joined, Total_Played, Score]`
     - `Requests`: Columns `[User_ID, Username, Topic_Requested, Date]`
     - `Fallback_Quizzes`: Columns `[Category, Question, Option_A, Option_B, Option_C, Option_D, Correct_Index, Explanation]` (Pre-seeded with 4 default Khmer questions)
   - Real-time scoring: +10 points for correct answers, +1 Total Played per quiz.

4. **Streamlit Web Admin Dashboard (`app.py`)**:
   - Dark-mode, responsive web UI with Khmer typography support (`Kantumruy Pro`).
   - Password-protected authentication (`ADMIN_PASSWORD`).
   - Background thread management: Runs Telegram Bot polling (`infinity_polling`) and `APScheduler` in the same process—ideal for single-container hosting (Render, Railway, VPS).
   - Live Stats cards (Total Users, Questions Answered, Topic Requests, Online/Offline status).
   - Dynamic API Token configuration: Update `TELEGRAM_BOT_TOKEN` and `GEMINI_API_KEY` live without editing code.
   - Auto-Quiz Scheduler: Automatically generates and broadcasts quizzes to all registered players at customizable intervals (e.g. every 2 hours).
   - Leaderboard & Broadcast: View top players and broadcast formatted Top 5 Leaderboard announcements with a single click.
   - Topic Requests manager.

5. **Anti-Spam & Group Chat Support**:
   - Enforces a 5-second cooldown per user to prevent API flooding.
   - Seamless `/quiz` command support in both Telegram Groups and Private Chats.

---

## 📁 Project Structure

```
Telegram_Quiz_Bot/
├── .env.example              # Sample environment configuration
├── .env                      # Active environment variables
├── requirements.txt          # Python dependencies
├── credentials.json          # Google Service Account Key (Place here)
├── db_service.py             # Google Sheets database layer & auto-initialization
├── ai_service.py             # Gemini AI quiz generator & fallback handler
├── bot_service.py            # Telegram Bot handlers, scoring, and background runner
├── app.py                    # Streamlit Dashboard & APScheduler entry point
└── README.md                 # Documentation
```

---

## 🚀 Quick Setup & Installation

### 1. Clone or Open the Repository
```bash
cd Telegram_Quiz_Bot
```

### 2. Set Up Virtual Environment & Dependencies
```bash
python -m venv .venv

# On Windows PowerShell:
.\.venv\Scripts\Activate.ps1

# On Linux / macOS:
source .venv/bin/activate

# Install dependencies:
pip install -r requirements.txt
```

### 3. Google Service Account Setup (`credentials.json`)
1. Go to the [Google Cloud Console](https://console.cloud.google.com/).
2. Create a project and enable both:
   - **Google Drive API**
   - **Google Sheets API**
3. Create a **Service Account** and download its JSON key file.
4. Rename this file to `credentials.json` and place it in the project root folder.
5. Create a Google Sheet named `Telegram_Quiz_DB` (or let the app create it).
6. **Share the spreadsheet with your service account email** (e.g., `telegram-quiz-bot@your-project.iam.gserviceaccount.com`) with **Editor** permissions.

### 4. Configure Environment Variables (`.env`)
Copy `.env.example` to `.env`:
```bash
cp .env.example .env
```
Ensure `.env` contains:
```ini
ADMIN_PASSWORD=your_password
GOOGLE_SHEET_NAME=Telegram_Quiz_DB
GOOGLE_APPLICATION_CREDENTIALS=credentials.json
```
*(You can also set `TELEGRAM_BOT_TOKEN` and `GEMINI_API_KEY` here, or configure them later through the Streamlit Web Dashboard).*

---

## 🖥️ Running the Application

Launch the unified Streamlit Admin Dashboard and Telegram Bot:
```bash
streamlit run app.py
```
Open your browser at `http://localhost:8501`.

1. Enter your `ADMIN_PASSWORD` (default: `your_password`).
2. Go to the **🔑 កំណត់ API & Token** tab.
3. Paste your:
   - **Telegram Bot Token** (from [@BotFather](https://t.me/BotFather))
   - **Gemini API Key** (from [Google AI Studio](https://aistudio.google.com/))
4. Click **"💾 រក្សាទុកការកំណត់"** and the Telegram bot will start polling immediately!

---

## 🤖 Telegram Bot Commands

| Command | Description |
|---|---|
| `/start` | Welcome message, user registration, and main Khmer category menu |
| `/quiz` | Start a quiz poll (works in Private chats & Groups) |
| `/rank` or `/leaderboard` | Show user rank, score, questions answered, and Top 5 Leaderboard |
| `/request` | Submit a request for a new quiz topic or subject |

---

## ☁️ Deployment on Render / Railway / Cloud VPS

This project is optimized to run as a single web service:

- **Start Command**: `streamlit run app.py --server.port $PORT --server.address 0.0.0.0`
- **Environment Variables**:
  - `ADMIN_PASSWORD`: Your secret admin password
  - `GOOGLE_SHEET_NAME`: Name of your Google Sheet
  - `GOOGLE_APPLICATION_CREDENTIALS`: `credentials.json`
- **Credentials**: You can either place `credentials.json` in the project or upload it through the file uploader in the sidebar of the Streamlit dashboard on initial boot.

