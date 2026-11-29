# 🚀 ការណែនាំអំពីការ Hosting Telegram Quiz Bot (Local & Cloud 24/7)

ឯកសារនេះណែនាំលម្អិតអំពីជម្រើសនៃការ Hosting និងដំណើរការ Telegram Quiz Bot ទាំងនៅលើកុំព្យូទ័រផ្ទាល់ខ្លួន (Local) និងនៅលើ Cloud (Online 24/7 ឥតគិតថ្លៃ)។

---

## 💻 ជម្រើសទី ១៖ Local Hosting (ដំណើរការលើកុំព្យូទ័រផ្ទាល់ខ្លួន)

### វិធីទី ១៖ ដំណើរការតាម Admin Dashboard (ពេញលេញ)
1. ចុចពីរដង (Double-click) លើ file `run.bat`
2. បើក Browser ទៅកាន់៖ **[http://localhost:8501](http://localhost:8501)**
3. បញ្ចូលលេខកូដសម្ងាត់ Admin Password (ស្រង់ចេញពី file `.env`)
4. Telegram Bot នឹងដំណើរការស្វ័យប្រវត្តិតាមរយៈ Background Polling Thread ហើយលោកអ្នកអាចគ្រប់គ្រង Dashboard, កំណត់ម៉ោងផ្ញើសំណួរ (Scheduler), និងមើលស្ថិតិបានភ្លាមៗ។

### វិធីទី ២៖ ដំណើរការតែ Telegram Bot សុទ្ធ (Standalone Worker)
ប្រសិនបើលោកអ្នកចង់ឱ្យ Bot ដើរដោយមិនបាច់បើក Web Dashboard៖
```powershell
.\.venv\Scripts\python.exe bot_service.py
```
*(ចុច `Ctrl + C` ដើម្បីបញ្ឈប់ Bot វិញនៅពេលណាដែលចង់ផ្អាក)*

---

## ☁️ ជម្រើសទី ២៖ Cloud Hosting 24/7 (ឥតគិតថ្លៃ មិនបាច់បើកកុំព្យូទ័រចោល)

### 🌟 ជម្រើសល្អបំផុត៖ Render.com (ឥតគិតថ្លៃ ១០០%)
Render គាំទ្រការ Hosting ឥតគិតថ្លៃ (Free Tier Web Service) ដែលស័ក្តិសមបំផុតសម្រាប់ Telegram Bot និង Streamlit Dashboard។

#### ជំហានទី ១៖ បង្កើត GitHub Repository
1. បង្កើត Git Repository ថ្មីមួយនៅលើ GitHub (ឧ. `telegram-quiz-bot`)
2. Push កូដទាំងអស់ទៅកាន់ GitHub៖
```bash
git init
git add .
git commit -m "Deploy Telegram Quiz Bot"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/telegram-quiz-bot.git
git push -u origin main
```
*(ចំណាំ៖ File `credentials.json` មិនបាច់ push ឡើង GitHub ឡើយ ព្រោះយើងប្រើ Environment Variable សុវត្ថិភាពជំនួសវិញ)*

#### ជំហានទី ២៖ បង្កើត Service លើ Render
1. ចូលទៅកាន់គេហទំព័រ [Render.com](https://render.com) ហើយ Login
2. ចុចប៊ូតុង **"New +"** $\rightarrow$ ជ្រើសរើស **"Web Service"**
3. ភ្ជាប់ (Connect) ជាមួយ GitHub Repository ដែលបាន Push អម្បាញ់មិញ
4. កំណត់ Settings ដូចខាងក្រោម៖
   - **Name**: `telegram-quiz-bot`
   - **Region**: Singapore (ឬជិតកម្ពុជាបំផុត)
   - **Branch**: `main`
   - **Runtime**: `Python 3`
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `python cloud_entry.py`
   - **Instance Type**: `Free`

#### ជំហានទី ៣៖ បញ្ចូល Environment Variables លើ Render
នៅត្រង់ផ្ទាំង **Environment Variables** លើ Render សូមចុច **"Add Environment Variable"** ហើយបញ្ចូលតម្លៃខាងក្រោម៖
| Key | Value | ការពន្យល់ |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | `8256033069:AAGidh...` | Token របស់ Bot |
| `GEMINI_API_KEY` | `AIzaSy...` | Gemini API Key |
| `ADMIN_PASSWORD` | លេខកូដសម្ងាត់របស់អ្នក | សម្រាប់ Login ចូល Dashboard |
| `GOOGLE_SHEET_NAME` | `Telegram_Quiz_DB` | ឈ្មោះ Google Sheet |
| `GOOGLE_CREDENTIALS_JSON` | `{...ខ្លឹមសារ JSON ទាំងមូល...}` | បើក file `credentials.json` ចម្លង text ទាំងអស់មកបិទភ្ជាប់ត្រង់នេះ |

5. ចុច **"Create Web Service"** $\rightarrow$ រង់ចាំ Render ដំឡើងប្រមាណ ២ ទៅ ៣ នាទី ជាការស្រេច! Bot នឹង Online ២៤ ម៉ោងលើ ២៤ ម៉ោង!

---

### 🐳 ជម្រើសទី ៣៖ Hosting លើ Cloud VPS (Ubuntu Server / Docker)
ប្រសិនបើលោកអ្នកមាន Server ផ្ទាល់ខ្លួន (DigitalOcean, Contabo, AWS, etc.)៖

1. ដំឡើង Docker & Docker Compose
2. Clone កូដចូល Server
3. បង្កើត file `.env` និងចម្លង `credentials.json` ចូល
4. ដំណើរការដោយពាក្យបញ្ជាតែមួយ៖
```bash
docker compose up -d
```
5. ត្រួតពិនិត្យដំណើរការ៖
```bash
docker compose logs -f
```

---

## 🎯 ការផ្ទៀងផ្ទាត់ក្រោយពេល Hosting
* ចូលទៅកាន់ Telegram ហើយស្វែងរក Bot របស់អ្នក (@NP_DOWNLOADER_bot)
* ផ្ញើពាក្យ `/start` ឬ `/quiz`
* បើ Bot ឆ្លើយតប និងបញ្ចេញសំណួរភ្លាមៗ មានន័យថាការ Hosting ទទួលបានជោគជ័យជាស្ថាពរ! 🎉

