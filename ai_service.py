"""
AI Service Layer for Telegram Quiz Bot.
Integrates with Google Gemini API using high-intelligence, culturally-tuned models
(gemini-3.5-flash, gemini-3.8-flash) with strict JSON validation, zero-Thai character
enforcement, anti-repetition memory per user, and automatic fallback mechanisms.
"""

import os
import threading
import re
import json
import random
import logging
import warnings
from typing import Dict, Any, Optional, List, Tuple, Set

# Suppress library deprecation warnings for cleaner logs
warnings.filterwarnings("ignore", category=FutureWarning)

import requests
from db_service import db

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] (%(name)s) %(message)s"
)
logger = logging.getLogger("ai_service")

# Priority list of models (Default to Gemini 3.5 Flash: ~2.5s with Fact Anchors; Lite/3.8 as fallbacks)
DEFAULT_MODEL = "gemini-3.5-flash"

ACTIVE_MODELS = [
    "gemini-3.5-flash",        # Fast (~2.5s) + high exam accuracy with Verified Fact Anchors
    "gemini-3.5-flash-lite",   # Ultra-fast (~1.5s) fallback
    "gemini-3.8-flash",        # Deep reasoning fallback
    "gemini-3.7-flash",        # Secondary Flash fallback
    "gemini-flash-latest",     # Stable endpoint fallback
]

# Thread-safe anti-duplication & non-repeating subtopic deck per user
_history_lock = threading.Lock()
_user_asked_history: Dict[int, List[Dict[str, str]]] = {}
_user_history_loaded: Set[int] = set()
_user_subtopic_decks: Dict[Tuple[int, str], List[str]] = {}
MAX_USER_HISTORY = 120

# Category descriptions to guide Gemini prompt accuracy & realism
CATEGORY_PROMPTS = {
    "🎓 ត្រៀមមន្ត្រីក្រមការ (ភូមិន្ទរដ្ឋបាល)": (
        "វិញ្ញាសាប្រឡងជ្រើសរើសសិស្សមន្ត្រីក្រមការ ចូលរៀននៅសាលាភូមិន្ទរដ្ឋបាល (ERA / ស.ភ.រ)៖ "
        "ប្រវត្តិ និងបេសកកម្មសាលាភូមិន្ទរដ្ឋបាល ច្បាប់ស្ដីពីសហលក្ខន្តិកៈមន្ត្រីរាជការស៊ីវិល (ក្របខណ្ឌ ក ខ គ វិន័យ និវត្តន៍ "
        "ដោយស្ថានភាពទំនេរគ្មានបៀវត្សមិនគិតអតីតភាពឡើងថ្នាក់ទេ) រដ្ឋបាលសាធារណៈ និងនីតិរដ្ឋបាល "
        "ឋានានុក្រមលិខិតបទដ្ឋានគតិយុត្ត ច្បាប់គ្រប់គ្រងរដ្ឋបាលថ្នាក់ក្រោមជាតិ (ខេត្ត/ក្រុង/ស្រុក/ឃុំ) "
        "យុទ្ធសាស្ត្របញ្ចកោណ ដំណាក់កាលទី១ (បាវចនា ៥៖ កំណើន ការងារ សមធម៌ ប្រសិទ្ធភាព ចីរភាព) "
        "ហិរញ្ញវត្ថុសាធារណៈ អភិបាលកិច្ចល្អ ម៉ាក្រូសេដ្ឋកិច្ច និងកិច្ចការអាស៊ាន"
    ),
    "🗿 ប្រវត្តិសាស្ត្រខ្មែរ": (
        "ប្រវត្តិសាស្ត្រខ្មែរគ្រប់សម័យកាល (សម័យហ្វូណន ចេនឡា អង្គរ សម័យកណ្តាល ឧដុង្គ លង្វែក "
        "សម័យសង្គមរាស្ត្រនិយម និងសម័យទំនើប) ព្រះមហាក្សត្រខ្មែរ ប្រាសាទបុរាណ វីរបុរសជាតិ និងវប្បធម៌ខ្មែរ"
    ),
    "⚖️ ច្បាប់ និងរដ្ឋបាល": (
        "ច្បាប់ និងរដ្ឋបាលសាធារណៈនៃព្រះរាជាណាចក្រកម្ពុជា រួមមាន៖ រដ្ឋធម្មនុញ្ញ ច្បាប់ស្ដីពីការគ្រប់គ្រងរដ្ឋបាលឃុំ-សង្កាត់ "
        "ច្បាប់ចរាចរណ៍ផ្លូវគោក ច្បាប់ការងារ និងមូលដ្ឋានគ្រឹះនៃក្រមរដ្ឋប្បវេណី និងក្រមព្រហ្មទណ្ឌ"
    ),
    "⚖️ ច្បាប់": (
        "ច្បាប់ និងរដ្ឋបាលសាធារណៈនៃព្រះរាជាណាចក្រកម្ពុជា រួមមាន៖ រដ្ឋធម្មនុញ្ញ ច្បាប់រដ្ឋបាលឃុំ-សង្កាត់ ច្បាប់ចរាចរណ៍"
    ),
    "🏛️ ភូមិវិទ្យាកម្ពុជា": (
        "ភូមិវិទ្យានៃព្រះរាជាណាចក្រកម្ពុជា៖ រាជធានី-ខេត្តទាំង២៥ ស្រុក-ក្រុង ជួរភ្នំក្រវាញ ភ្នំដងរែក កំពូលភ្នំឱរ៉ាល់ "
        "ទន្លេមេគង្គ ទន្លេសាប បឹងទន្លេសាប ឆ្នេរសមុទ្រ កោះ និងតំបន់ទេសចរណ៍ធម្មជាតិសំខាន់ៗ"
    ),
    "📖 អក្សរសាស្ត្រ និងវប្បធម៌": (
        "អក្សរសាស្ត្រ វប្បធម៌ និងសិល្បៈខ្មែរ៖ អក្សរសិល្ប៍រឿងព្រេងបុរាណខ្មែរ (ទុំទាវ ធនញ្ជ័យ រាមកេរ្តិ៍ ភូមិតិរច្ឆាន) "
        "របាំព្រះរាជទ្រព្យ ល្ខោនខោល ឧបករណ៍ភ្លេងបុរាណ ទំនៀមទម្លាប់ ប្រពៃណី ពិធីបុណ្យជាតិ និងភាសាខ្មែរ"
    ),
    "💻 វិទ្យាសាស្ត្រ និងបច្ចេកវិទ្យា": (
        "វិទ្យាសាស្ត្រ និងបច្ចេកវិទ្យាទំនើប៖ មូលដ្ឋានគ្រឹះវិទ្យាសាស្ត្រ ប្រព័ន្ធកុំព្យូទ័រ អ៊ីនធឺណិត "
        "បញ្ញាសិប្បនិម្មិត (AI) ទូរស័ព្ទស្មាតហ្វូន សុវត្ថិភាពឌីជីថល (Cybersecurity) និងរបកគំហើញបច្ចេកវិទ្យា"
    ),
    "🌏 អាស៊ាន និងពិភពលោក": (
        "បណ្តាប្រទេសអាស៊ាន (ASEAN) និងព្រឹត្តិការណ៍ពិភពលោក៖ ប្រទេសសមាជិកអាស៊ានទាំង១០ រាជធានី ទង់ជាតិ "
        "អង្គការសហប្រជាជាតិ (UN) ភូមិវិទ្យាពិភពលោក និងប្រវត្តិសាស្ត្រអន្តរជាតិសំខាន់ៗ"
    ),
    "📚 ចំណេះដឹងទូទៅ": (
        "ចំណេះដឹងទូទៅទាក់ទងនឹង វិទ្យាសាស្ត្រ ភូមិវិទ្យា អក្សរសាស្ត្រ សេដ្ឋកិច្ច សុខភាព កីឡាជាតិ-អន្តរជាតិ "
        "និងព្រឹត្តិការណ៍សំខាន់ៗជុំវិញពិភពលោក"
    ),
    "🎲 សំណួរចម្រុះ": (
        "សំណួរចម្រុះបញ្ចូលគ្នាគ្រប់វិញ្ញាសាទាំងអស់៖ ប្រវត្តិសាស្ត្រខ្មែរ ច្បាប់ ភូមិវិទ្យា អក្សរសាស្ត្រ "
        "វិទ្យាសាស្ត្រ អាស៊ាន និងចំណេះដឹងទូទៅ"
    ),
    "🎲 ចម្រុះ": (
        "ចម្រុះបញ្ចូលគ្នាទាំង ប្រវត្តិសាស្ត្រខ្មែរ ច្បាប់កម្ពុជា ភូមិវិទ្យា អាស៊ាន វិទ្យាសាស្ត្រ និងចំណេះដឹងទូទៅ"
    )
}


# Granular sub-topics to guarantee infinite variety & prevent question repetitions
CATEGORY_SUBTOPICS: Dict[str, List[str]] = {
    "🎓 ត្រៀមមន្ត្រីក្រមការ (ភូមិន្ទរដ្ឋបាល)": [
        "បេសកកម្ម និងតួនាទីសាលាភូមិន្ទរដ្ឋបាលក្នុងការបណ្តុះបណ្តាលសិស្សមន្ត្រី និងវិក្រឹត្យការមន្ត្រីរាជការ",
        "ក្របខណ្ឌសិស្សមន្ត្រីជាន់ខ្ពស់ និងសិស្សមន្ត្រីក្រមការ (លក្ខខណ្ឌសញ្ញាបត្រ និងការចាត់តាំងក្របខណ្ឌ)",
        "ចំណាត់ថ្នាក់ក្របខណ្ឌមន្ត្រីរាជការស៊ីវិល (ប្រភេទ ក, ខ, គ) និងចំនួនថ្នាក់ក្នុងឋានន្តរស័ក្តិ",
        "ការឡើងថ្នាក់ និងការឡើងឋានន្តរស័ក្តិរបស់មន្ត្រីរាជការស៊ីវិល (តាមអតីតភាព និងតាមការជ្រើសរើស)",
        "ស្ថានភាពកំពុងបម្រើការងារ និងស្ថានភាពស្ថិតនៅក្រៅក្របខណ្ឌដើម (Out of Original Framework)",
        "ស្ថានភាពទំនេរគ្មានបៀវត្ស (Leave Without Pay) និងផលវិបាកលើប្រាក់បៀវត្ស និងអតីតភាព",
        "ទណ្ឌកម្មខាងវិន័យថ្នាក់ទី១ និងថ្នាក់ទី២ នៃច្បាប់សហលក្ខន្តិកៈមន្ត្រីរាជការស៊ីវិល",
        "លក្ខខណ្ឌចូលនិវត្តន៍មន្ត្រីរាជការ (អាយុ ៦០ឆ្នាំ អតីតភាព ២០ឆ្នាំ ឬចូលនិវត្តន៍មុនអាយុ ៣០ឆ្នាំ)",
        "សិទ្ធិ និងកាតព្វកិច្ចរបស់មន្ត្រីរាជការស៊ីវិល (ការរក្សាការសម្ងាត់វិជ្ជាជីវៈ និងគោរពឋានានុក្រម)",
        "ព្រះរាជក្រម និងព្រះរាជក្រឹត្យ (ភាពខុសគ្នា នីតិវិធីចេញផ្សាយ និងដែនអនុវត្ត)",
        "អនុក្រឹត្យ ប្រកាស សារាចរ និងដីការដ្ឋបាល (អ្នកចុះហត្ថលេខា និងឋានានុក្រមគតិយុត្ត)",
        "ស្ថាប័ននីតិបញ្ញត្តិ៖ រដ្ឋសភា និងព្រឹទ្ធសភា (សមាសភាព អាណត្តិ និងនីតិវិធីអនុម័តច្បាប់)",
        "ក្រុមប្រឹក្សាធម្មនុញ្ញ និងឧត្តមក្រុមប្រឹក្សានៃអង្គចៅក្រម (សមាសភាព និងសមត្ថកិច្ច)",
        "គណៈរដ្ឋមន្ត្រី និងតួនាទីទីស្តីការគណៈរដ្ឋមន្ត្រី (នីតិវិធីស្នើសេចក្តីព្រាងច្បាប់)",
        "គណៈកម្មាធិការជាតិរៀបចំការបោះឆ្នោត (គ.ជ.ប) និងប្រព័ន្ធបោះឆ្នោតសកល/អសកលនៅកម្ពុជា",
        "ច្បាប់ស្ដីពីការគ្រប់គ្រងរដ្ឋបាលរាជធានី ខេត្ត ក្រុង ស្រុក ខណ្ឌ (សមត្ថកិច្ចក្រុមប្រឹក្សា និងគណៈអភិបាល)",
        "ច្បាប់ស្ដីពីការគ្រប់គ្រងរដ្ឋបាលឃុំ-សង្កាត់ (ការបោះឆ្នោតជ្រើសរើសក្រុមប្រឹក្សា និងតួនាទីមេឃុំ)",
        "គោលនយោបាយវិមជ្ឈការ និងវិសហមជ្ឈការ (គ.ជ.អ.ប / NCDD និងការផ្ទេរមុខងារ)",
        "លិខិតរដ្ឋបាលឯកតោភាគី និងកិច្ចសន្យារដ្ឋបាល (លក្ខខណ្ឌនីត្យានុកូលភាពក្នុងនីតិរដ្ឋបាល)",
        "បណ្តឹងរដ្ឋបាល (បណ្តឹងតវ៉ាទៅស្ថាប័នសាមី និងបណ្តឹងឋានានុក្រម)",
        "សសរស្តម្ភ និងមុំទាំង ៥ នៃយុទ្ធសាស្ត្របញ្ចកោណ ដំណាក់កាលទី១ (២០២៣-២០២៨)",
        "បាវចនា ៥ (កំណើន ការងារ សមធម៌ ប្រសិទ្ធភាព ចីរភាព) និងអាទិភាពគន្លឹះ ៥ នៃយុទ្ធសាស្ត្របញ្ចកោណ",
        "ចក្ខុវិស័យកម្ពុជាឆ្នាំ ២០៣០ និងឆ្នាំ ២០៥០ (ប្រទេសចំណូលមធ្យមកម្រិតខ្ពស់ និងចំណូលខ្ពស់)",
        "គោលការណ៍អភិបាលកិច្ចល្អ (គណនេយ្យភាព តម្លាភាព នីតិរដ្ឋ និងការចូលរួម)",
        "ច្បាប់ស្ដីពីការប្រឆាំងអំពើពុករលួយ និងតួនាទីអង្គភាពប្រឆាំងអំពើពុករលួយ (ACU)",
        "ច្បាប់ស្ដីពីប្រព័ន្ធហិរញ្ញវត្ថុសាធារណៈ (អាណាប័ក គណនេយ្យករសាធារណៈ និងឆ្នាំថវិកា)",
        "ចំណូលសារពើពន្ធ និងចំណូលមិនមែនសារពើពន្ធក្នុងថវិកាជាតិកម្ពុជា",
        "ប្រព័ន្ធបច្ចេកវិទ្យាព័ត៌មានសម្រាប់ការគ្រប់គ្រងហិរញ្ញវត្ថុសាធារណៈ (FMIS) និងលទ្ធកម្មសាធារណៈ",
        "ម៉ាក្រូសេដ្ឋកិច្ចកម្ពុជា៖ ផលិតផលក្នុងស្រុកសរុប (GDP), អតិផរណា និងតុល្យភាពពាណិជ្ជកម្ម",
        "គោលនយោបាយរូបិយវត្ថុរបស់ធនាគារជាតិនៃកម្ពុជា និងការលើកកម្ពស់ប្រាក់រៀល",
        "ការិយាល័យច្រកចេញចូលតែមួយ (OWSO) និងអ្នកសម្របសម្រួលកិច្ចការរដ្ឋបាល",
        "កម្មវិធីជាតិកែទម្រង់រដ្ឋបាលសាធារណៈ និងការប្រឡងជ្រើសរើសមន្ត្រីផ្អែកលើគុណាធិបតេយ្យ",
        "របបសន្តិសុខសង្គមសម្រាប់មន្ត្រីសាធារណៈ (ប.ស.ស / ប្រាក់សោធន និងហានិភ័យការងារ)",
        "តួនាទីរបស់កម្ពុជាក្នុងអាស៊ាន (ធម្មនុញ្ញអាស៊ាន សសរស្តម្ភទាំង ៣ និងកិច្ចប្រជុំកំពូល)",
        "ទំនាក់ទំនងអន្តរជាតិ (អង្គការសហប្រជាជាតិ UN, WTO, RCEP និងកិច្ចព្រមព្រៀងពាណិជ្ជកម្មសេរី)",
        "រដ្ឋធម្មនុញ្ញកម្ពុជា ជំពូកទី៣៖ សិទ្ធិ និងករណីយកិច្ចរបស់ប្រជាពលរដ្ឋខ្មែរ"
    ],
    "🗿 ប្រវត្តិសាស្ត្រខ្មែរ": [
        "សម័យនគរភ្នំ (ហ្វូណន) ព្រះបាទហ៊ុនទៀន ព្រះនាងលីវយី កំពង់ផែអូរកែវ",
        "សម័យចេនឡា (ចេនឡាដីគោក និងទឹកលិច) ព្រះបាទឦសានវរ្ម័នទី១ ប្រាសាទសំបូរព្រៃគុក",
        "ព្រះបាទជ័យវរ្ម័នទី២ និងការប្រកាសឯករាជ្យនៅភ្នំគូលែន ឆ្នាំ៨០២",
        "ព្រះបាទយសោវរ្ម័នទី១ និងការស្ថាបនារាជធានីយសោធរបុរៈ ប្រាសាទភ្នំបាខែង",
        "ព្រះបាទជ័យវរ្ម័នទី៤ និងរាជធានីកោះកេរ ប្រាសាទប្រាង្គ៧ជាន់",
        "ព្រះបាទរាជេន្ទ្រវរ្ម័នទី២ ប្រាសាទប្រែរូប មេបុណ្យខាងកើត",
        "ព្រះបាទសូរ្យវរ្ម័នទី១ ប្រាសាទព្រះវិហារ ភ្នំជីសូរ វត្តឯកភ្នំ",
        "ព្រះបាទសូរ្យវរ្ម័នទី២ និងការកសាងប្រាសាទអង្គរវត្ត ប្រាសាទបឹងមាលា",
        "ព្រះបាទជ័យវរ្ម័នទី៧ ប្រាសាទបាយ័ន តាព្រហ្ម ព្រះខ័ន មន្ទីរពេទ្យ១០២ ធម្មសាលា",
        "ព្រះអគ្គមហេសី ព្រះនាងឥន្ទ្រទេវី និងព្រះនាងជយរាជចូឌាមណី",
        "សម័យចតុមុខ ព្រះបាទពញាយ៉ាត លោកយាយដូនពេញ និងការកសាងវត្តភ្នំ",
        "សម័យលង្វែក ព្រះបាទអង្គចន្ទទី១ សង្គ្រាមទ័ពសៀម បន្ទាយលង្វែក",
        "សម័យឧដុង្គ ព្រះបាទជ័យជេដ្ឋាទី២ ព្រះបាទអង្គឌួង និងស្នាដៃអក្សរសិល្ប៍",
        "សម័យអាណានិគមបារាំង (១៨៦៣-១៩៥៣) ព្រះបាទនរោត្តម ព្រះបាទស៊ីសុវត្ថិ កិច្ចព្រមព្រៀងការពារ",
        "ការទាមទារឯករាជ្យជាតិ ៩ វិច្ឆិកា ១៩៥៣ និងព្រះរាជបូជនីយកិច្ចព្រះបាទនរោត្តម សីហនុ",
        "សម័យសង្គមរាស្ត្រនិយម (១៩៥៥-១៩៧០) សមិទ្ធផលជាតិ កីឡដ្ឋានអូឡាំពិក ស្ថាបត្យកម្មវណ្ណម៉ូលីវណ្ណ",
        "វីរបុរសជាតិខ្មែរ ក្រឡាហោមគង់ ឧកញ៉ាសឺនគុយ អាចារ្យហែមចៀវ",
        "ប្រាសាទបុរាណបន្ទាយឆ្មារ ប្រាសាទព្រះខ័នកំពង់ស្វាយ ប្រាសាទបន្ទាយស្រី"
    ],
    "⚖️ ច្បាប់ និងរដ្ឋបាល": [
        "រដ្ឋធម្មនុញ្ញកម្ពុជាឆ្នាំ១៩៩៣ របបរាជាធិបតេយ្យអាស្រ័យរដ្ឋធម្មនុញ្ញ និងសិទ្ធិពលរដ្ឋ",
        "អំណាចនីតិបញ្ញត្តិ រដ្ឋសភា ព្រឹទ្ធសភា ការអនុម័តច្បាប់",
        "អំណាចនីតិប្រតិបត្តិ រាជរដ្ឋាភិបាល នាយករដ្ឋមន្ត្រី ទីស្តីការគណៈរដ្ឋមន្ត្រី",
        "អំណាចតុលាការ ក្រុមប្រឹក្សាធម្មនុញ្ញ ឧត្តមក្រុមប្រឹក្សានៃអង្គចៅក្រម តុលាការកំពូល",
        "ច្បាប់ស្ដីពីការគ្រប់គ្រងរដ្ឋបាលឃុំ សង្កាត់ ក្រុមប្រឹក្សាឃុំ-សង្កាត់ ការបោះឆ្នោតឃុំ",
        "ច្បាប់ស្ដីពីការគ្រប់គ្រងរដ្ឋបាលរាជធានី ខេត្ត ក្រុង ស្រុក ខណ្ឌ (វិមជ្ឈការ និងវិសហមជ្ឈការ)",
        "ច្បាប់ចរាចរណ៍ផ្លូវគោក ស្លាកសញ្ញាចរាចរណ៍ ល្បឿនកំណត់ ការពាក់មួកសុវត្ថិភាព",
        "ច្បាប់ចរាចរណ៍ផ្លូវគោក ការត្រួតពិនិត្យជាតិស្រវឹង ការបើកបរប្រឡងយកប័ណ្ណបើកបរ",
        "ច្បាប់ការងារ ប្រាក់ឈ្នួលអប្បបរមា ថ្ងៃឈប់សម្រាកប្រចាំឆ្នាំ កិច្ចសន្យាការងារ",
        "មូលដ្ឋានគ្រឹះនៃក្រមព្រហ្មទណ្ឌ បទល្មើស ស្ថានទម្ងន់ទោស អាជ្ញាយុកាល",
        "មូលដ្ឋានគ្រឹះនៃក្រមរដ្ឋប្បវេណី សិទ្ធិលើអចលនវត្ថុ ប័ណ្ណកម្មសិទ្ធិដីធ្លី កិច្ចសន្យា",
        "សញ្ជាតិខ្មែរ សិទ្ធិបោះឆ្នោត ការចុះបញ្ជីអត្រានុកូលដ្ឋាន (សំបុត្រកំណើត អាពាហ៍ពិពាហ៍ មរណភាព)"
    ],
    "⚖️ ច្បាប់": [
        "រដ្ឋធម្មនុញ្ញកម្ពុជា របបរាជាធិបតេយ្យអាស្រ័យរដ្ឋធម្មនុញ្ញ",
        "ច្បាប់ចរាចរណ៍ផ្លូវគោក ស្លាកសញ្ញា ល្បឿន ការបើកបរ",
        "ច្បាប់រដ្ឋបាលឃុំ-សង្កាត់ និងការគ្រប់គ្រងរដ្ឋបាលរាជធានី-ខេត្ត",
        "ច្បាប់ការងារ និងសិទ្ធិបុគ្គលិក កម្មករ"
    ],
    "🏛️ ភូមិវិទ្យាកម្ពុជា": [
        "រាជធានី-ខេត្តទាំង២៥ និងទីរួមខេត្តនៃប្រទេសកម្ពុជា",
        "កំពូលភ្នំឱរ៉ាល់ ជួរភ្នំក្រវាញ ជួរភ្នំដងរែក ភ្នំគូលែន ភ្នំបូកគោ",
        "ទន្លេមេគង្គ ទន្លេសាប ទន្លេបាសាក់ និងទន្លេសេកុង សេសាន ស្រែពក",
        "បឹងទន្លេសាប ប្រព័ន្ធអេកូឡូស៊ី ត្រីទឹកសាប និងព្រៃលិចទឹក",
        "តំបន់ឆ្នេរសមុទ្រ ខេត្តព្រះសីហនុ កំពត កែប កោះកុង",
        "កោះសមុទ្រខ្មែរ (កោះរ៉ុង កោះរ៉ុងសន្លឹម កោះស្តេច កោះកុងក្រៅ កោះទន្សាយ)",
        "ខេត្តតំបន់ខ្ពង់រាប និងឦសាន (រតនគិរី មណ្ឌលគិរី ស្ទឹងត្រែង ក្រចេះ)",
        "រមណីយដ្ឋានធម្មជាតិ និងទឹកធ្លាក់ (ទឹកធ្លាក់ប៊ូស្រា គិរីរម្យ អូរសោម)",
        "ឧទ្យានជាតិ និងដែនជម្រកសត្វព្រៃនៅកម្ពុជា (ឧទ្យានជាតិបុទុមសាគរ វីរជ័យ)",
        "ព្រំប្រទល់ប្រទេសជិតខាង (ថៃ ឡាវ វៀតណាម) និងច្រកទ្វារអន្តរជាតិ (ប៉ោយប៉ែត បាវិត ចាំយាម)"
    ],
    "📖 អក្សរសាស្ត្រ និងវប្បធម៌": [
        "ស្នាដៃអក្សរសិល្ប៍រឿង 'ទុំទាវ' របស់ភិក្ខុ សោម",
        "ស្នាដៃអក្សរសិល្ប៍រឿង 'ធនញ្ជ័យ' និងប្រាជ្ញាខ្មែរបុរាណ",
        "រឿងរាមកេរ្តិ៍ខ្មែរ តួអង្គព្រះរាម ព្រះលក្សណ៍ នាងសិតា ហនុមាន ទសមុខ",
        "ស្នាដៃអក្សរសិល្ប៍រឿង 'ភូមិតិរច្ឆាន' និងរឿង 'គូលីភ្នំពេញ'",
        "ស្នាដៃកំណាព្យ និងទូន្មានរបស់ក្រម ង៉ុយ",
        "របាំព្រះរាជទ្រព្យ របាំអប្សរា គ្រឿងអលង្ការ និងកាយវិការសិល្បៈ",
        "ល្ខោនខោលវត្តស្វាយអណ្តែត និងប្រវត្តិសិល្បៈពាក់ក្បាំង",
        "ឧបករណ៍ភ្លេងបុរាណខ្មែរ (ភ្លេងពិណពាទ្យ ភ្លេងមហោរី ភ្លេងការបុរាណ)",
        "ពិធីបុណ្យប្រពៃណីជាតិ (ចូលឆ្នាំថ្មី ភ្ជុំបិណ្ឌ អុំទូក ច្រត់ព្រះនង្គ័ល)",
        "ល្បែងប្រជាប្រិយខ្មែរ (ចោលឈូង បោះអង្គញ់ ទាញព្រ័ត្រ លាក់កន្សែង)",
        "ក្បួនវេយ្យាករណ៍ និងអក្ខរាវិរុទ្ធវចនានុក្រមសម្តេចព្រះសង្ឃរាជ ជួន ណាត",
        "ក្បាច់គុនបុរាណខ្មែរ គុនល្បុក្កតោ និងគុនខ្មែរ"
    ],
    "💻 វិទ្យាសាស្ត្រ និងបច្ចេកវិទ្យា": [
        "មូលដ្ឋានគ្រឹះបញ្ញាសិប្បនិម្មិត (AI) និង Machine Learning",
        "ប្រព័ន្ធកុំព្យូទ័រ Hardware, CPU, RAM, Storage (SSD, HDD)",
        "បណ្តាញអ៊ីនធឺណិត IP Address, DNS, Wi-Fi, 5G",
        "សុវត្ថិភាពឌីជីថល (Cybersecurity) ពាក្យសម្ងាត់ Phishing Antivirus",
        "ប្រព័ន្ធប្រតិបត្តិការ (Windows, Android, iOS, macOS, Linux)",
        "ប្រព័ន្ធទូទាត់ឌីជីថលកម្ពុជា បាគង (Bakong) និង KHQR",
        "បច្ចេកវិទ្យាស្មាតហ្វូន និងកម្មវិធីទូរស័ព្ទ (Mobile Apps)",
        "បច្ចេកវិទ្យាពពក (Cloud Computing) និងទិន្នន័យ (Big Data)",
        "វិទ្យាសាស្ត្រលំហ និងប្រព័ន្ធផ្កាយរណប (Satellites, GPS)",
        "ថាមពលកកើតឡើងវិញ ពន្លឺព្រះអាទិត្យ ខ្យល់ និងឡានអគ្គិសនី (EV)"
    ],
    "🌏 អាស៊ាន និងពិភពលោក": [
        "សមាគមប្រជាជាតិអាស៊ីអាគ្នេយ៍ (ASEAN) ប្រទេសសមាជិកទាំង១០ និងប្រវត្តិបង្កើត",
        "រាជធានី និងទង់ជាតិនៃបណ្តាប្រទេសសមាជិកអាស៊ាន",
        "អង្គការសហប្រជាជាតិ (UN) មហាសន្និបាត និងក្រុមប្រឹក្សាសន្តិសុខ",
        "អង្គការយូណេស្កូ (UNESCO) និងបេតិកភណ្ឌពិភពលោកនៅកម្ពុជា",
        "រាជធានីល្បីៗលើពិភពលោក (តូក្យូ ប៉ារីស វ៉ាស៊ីនតោន ឡុងដ៍ ប៉េកាំង)",
        "ទ្វីបទាំង៧ និងមហាសមុទ្រទាំង៥ លើផែនដី",
        "ព្រឹត្តិការណ៍កីឡាអន្តរជាតិ (Olympic Games, FIFA World Cup, SEA Games)",
        "រូបិយប័ណ្ណសំខាន់ៗលើពិភពលោក (ដុល្លារ អឺរ៉ូ យ៉េន យន់)",
        "អច្ឆរិយវត្ថុទាំង ៧ លើពិភពលោក"
    ],
    "📚 ចំណេះដឹងទូទៅ": [
        "ប្រវត្តិរូបិយប័ណ្ណប្រាក់រៀល និងធនាគារជាតិនៃកម្ពុជា",
        "វិញ្ញាសាប្រឡងបាក់ឌុប (BacII) និងចំណេះដឹងវិទ្យាសាស្ត្រសង្គម",
        "សុខភាពទូទៅ អាហារូបត្ថម្ភ វីតាមីន និងប្រព័ន្ធការពាររាងកាយ",
        "កីឡាស៊ីហ្គេមលើកទី៣២ ឆ្នាំ២០២៣ ដែលកម្ពុជាធ្វើជាម្ចាស់ផ្ទះ",
        "សត្វ និងរុក្ខជាតិតំណាងជាតិកម្ពុជា (គោព្រៃ ត្នោត ផ្ការំដួល ត្រីគល់រាំង អណ្តើកហ្លួង)",
        "របកគំហើញវិទ្យាសាស្ត្រសំខាន់ៗក្នុងប្រវត្តិសាស្ត្រមនុស្សជាតិ",
        "បរិស្ថាន ការប្រែប្រួលអាកាសធាតុ និងការកាត់បន្ថយប្លាស្ទិក"
    ],
    "🎲 សំណួរចម្រុះ": [
        "វិញ្ញាសាត្រៀមប្រឡងមន្ត្រីក្រមការ សាលាភូមិន្ទរដ្ឋបាល និងរដ្ឋបាលសាធារណៈ",
        "ប្រវត្តិសាស្ត្រខ្មែរ ព្រះមហាក្សត្រ ឬប្រាសាទបុរាណ",
        "ច្បាប់កម្ពុជា រដ្ឋបាល ឬចរាចរណ៍ផ្លូវគោក",
        "ភូមិវិទ្យាកម្ពុជា ខេត្តក្រុង ភ្នំ ឬទន្លេ",
        "អក្សរសាស្ត្រ វប្បធម៌ ឬប្រពៃណីខ្មែរ",
        "វិទ្យាសាស្ត្រ បច្ចេកវិទ្យា ឬ AI",
        "អាស៊ាន និងប្រទេសលើពិភពលោក",
        "ចំណេះដឹងទូទៅ សេដ្ឋកិច្ច ឬកីឡា"
    ],
    "🎲 ចម្រុះ": [
        "ប្រវត្តិសាស្ត្រខ្មែរ ព្រះមហាក្សត្រ ឬប្រាសាទបុរាណ",
        "ច្បាប់កម្ពុជា រដ្ឋបាល ឬចរាចរណ៍ផ្លូវគោក",
        "ភូមិវិទ្យាកម្ពុជា ខេត្តក្រុង ភ្នំ ឬទន្លេ",
        "អក្សរសាស្ត្រ វប្បធម៌ ឬប្រពៃណីខ្មែរ",
        "វិទ្យាសាស្ត្រ បច្ចេកវិទ្យា ឬ AI",
        "អាស៊ាន និងប្រទេសលើពិភពលោក"
    ]
}

DIFFICULTY_MAPPING = {
    "🟢 ងាយ": "កម្រិតងាយ (Easy - មូលដ្ឋានច្បាស់លាស់ សាមញ្ញ និងទំនង)",
    "🟡 មធ្យម": "កម្រិតមធ្យម (Medium - ទាមទារការចងចាំ និងការវិភាគកម្រិតបង្គួរ)",
    "🔴 ពិបាក": "កម្រិតពិបាក (Hard - ស៊ីជម្រៅ សំណួរប្រឡងក្របខណ្ឌរដ្ឋ ឬការចងចាំលម្អិត)",
    "Easy": "កម្រិតងាយ",
    "Medium": "កម្រិតមធ្យម",
    "Hard": "កម្រិតពិបាក"
}


def get_gemini_api_key() -> str:
    """Fetch Gemini API Key dynamically from database Settings or environment."""
    key = db.get_setting("GEMINI_API_KEY", "").strip()
    if not key:
        key = os.getenv("GEMINI_API_KEY", "").strip()
    return key


def get_preferred_model() -> str:
    """Fetch configured Gemini model or default to gemini-3.5-flash."""
    configured = db.get_setting("GEMINI_MODEL", DEFAULT_MODEL).strip()
    return configured if configured else DEFAULT_MODEL


THAI_TO_KHMER_REPLACEMENTS = {
    "จูฑាមណី": "ចូឌាមណី",
    "จูฑាមณี": "ចូឌាមណី",
    "จูฑា": "ចូឌា",
    "มณี": "មណី",
    "มណី": "មណី",
    "ขับขี่": "បើកបរ",
    "ราช": "រាជ",
    "ชัย": "ជ័យ",
    "วัด": "វត្ត",
    "นคร": "នគរ",
    "พระ": "ព្រះ",
    "กษัตริย์": "ក្សត្រ",
    "ประเทศ": "ប្រទេស",
    "เขមរ": "ខ្មែរ",
    "เขមរ": "ខ្មែរ",
    "เขมរ": "ខ្មែរ",
    "กัมพูชา": "កម្ពុជា",
}

KHMER_TYPO_CORRECTIONS = {
    "ណាមຶ່ງ": "ណាមួយ",
    "មួយចំនូន": "មួយចំនួន",
    "ចំនូន": "ចំនួន",
    "កំុ": "កុំ",
    "សំនួរ": "សំណួរ",
    "ក្រុមប្រឹក្សធម្មនុញ្ញ": "ក្រុមប្រឹក្សាធម្មនុញ្ញ",
    "ក្រុមប្រឹក្សារដ្ឋធម្មនុញ្ញ": "ក្រុមប្រឹក្សាធម្មនុញ្ញ",
    "អាជ្ញាធរធារណៈ": "អាជ្ញាធរសាធារណៈ",
    "តម្លនៃ": "តម្លៃនៃ",
    "ប្រុយណេ": "ព្រុយណេ",
    "ចតុម្មុខ": "ចតុមុខ",
    "ត្រូវ បាន": "ត្រូវបាន",
}

# Unicode ranges for foreign non-Khmer, non-ASCII scripts:
# Arabic/Persian/Urdu (e.g. آی پی), Thai, Lao, Burmese, Vietnamese/Latin-Extended (e.g. nền), Devanagari, Bengali, Cyrillic, CJK
FOREIGN_SCRIPTS_PATTERN = re.compile(
    r"["
    r"\u00C0-\u024F\u1E00-\u1EFF"  # Vietnamese & accented Latin Extended (e.g. ề, đ, ư, ơ)
    r"\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF"  # Arabic, Persian, Urdu
    r"\u0E00-\u0E7F"  # Thai
    r"\u0E80-\u0EFF"  # Lao
    r"\u1000-\u109F"  # Burmese
    r"\u0900-\u097F"  # Devanagari / Hindi
    r"\u0980-\u09FF"  # Bengali
    r"\u0400-\u04FF"  # Cyrillic
    r"\u4E00-\u9FFF"  # Chinese Han
    r"\u3040-\u309F\u30A0-\u30FF"  # Japanese
    r"\uAC00-\uD7AF"  # Korean Hangul
    r"\u0B80-\u0BFF"  # Tamil
    r"\u0C00-\u0C7F"  # Telugu
    r"\u0D00-\u0D7F"  # Malayalam
    r"]"
)


def contains_foreign_characters(text: str) -> bool:
    """
    Detect if any foreign scripts (Thai, Arabic, Persian, Chinese, etc.) exist in text.
    Only Khmer, Latin (English terms), digits, and standard punctuation are allowed.
    """
    if not text:
        return False
    return bool(FOREIGN_SCRIPTS_PATTERN.search(str(text)))


# Backward-compatible alias
contains_thai_characters = contains_foreign_characters


def sanitize_khmer_text(text: str, strip_foreign: bool = True) -> str:
    """
    Auto-correct known slips into pure Khmer,
    and optionally strip away any foreign non-Khmer scripts.
    Guarantees 100% pure, natural, correctly spelled Khmer text.
    """
    if not text:
        return ""
    result = str(text)

    # 1. Regex replacements for mixed Thai-Khmer historical tokens
    result = re.sub(r"จูฑ[\u0E32\u17B6]?", "ចូឌា", result)
    result = re.sub(r"มណ[\u0E35\u17B8]?", "មណី", result)
    result = re.sub(r"มณี", "មណី", result)

    # 2. Known full Thai words to Khmer
    for thai_w, khmer_w in THAI_TO_KHMER_REPLACEMENTS.items():
        result = result.replace(thai_w, khmer_w)

    # 3. Common Khmer typo corrections (and standalone ៃន -> នៃ without touching នៃន...)
    for typo, correct in KHMER_TYPO_CORRECTIONS.items():
        result = result.replace(typo, correct)
    result = re.sub(r"(?<![\u1780-\u17A2\u17D2])ៃន", "នៃ", result)

    # 4. Strip any unmapped foreign scripts when requested (Thai, Arabic, Persian, Vietnamese, etc.)
    if strip_foreign:
        result = FOREIGN_SCRIPTS_PATTERN.sub("", result)

    # 5. Clean up duplicate consecutive Khmer vowel signs (e.g. ាា -> ា, ីី -> ី)
    result = re.sub(r"([\u17B6-\u17C5])\1+", r"\1", result)

    # 6. Deduplicate repeated words (e.g. ចូឌាចូឌា -> ចូឌា)
    result = re.sub(r"(ចូឌា)+", "ចូឌា", result)
    result = re.sub(r"(ជយរាជ)+", "ជយរាជ", result)

    # 7. Normalize multi-spaces
    result = re.sub(r"\s{2,}", " ", result)

    return result.strip()


def sanitize_quiz_data(quiz_data: Dict[str, Any], strip_foreign: bool = True) -> Dict[str, Any]:
    """Ensure all textual fields in the quiz are sanitized into 100% pure Khmer."""
    cleaned = dict(quiz_data)
    cleaned["question"] = sanitize_khmer_text(quiz_data.get("question", ""), strip_foreign=strip_foreign)
    cleaned["explanation"] = sanitize_khmer_text(quiz_data.get("explanation", ""), strip_foreign=strip_foreign)
    if "options" in quiz_data and isinstance(quiz_data["options"], list):
        cleaned["options"] = [sanitize_khmer_text(opt, strip_foreign=strip_foreign) for opt in quiz_data["options"]]
    return cleaned


def validate_quiz_khmer_purity(quiz_data: Dict[str, Any]) -> bool:
    """
    Verify that question, options, and explanation are strictly free of ANY foreign scripts.
    Returns True if 100% pure, False if any foreign script character is detected.
    """
    fields_to_check = [
        quiz_data.get("question", ""),
        quiz_data.get("explanation", "")
    ]
    fields_to_check.extend(quiz_data.get("options", []))

    for field in fields_to_check:
        if contains_foreign_characters(str(field)):
            logger.warning(f"Detected foreign script in field: '{field}'")
            return False

    # Ensure all 4 options are distinct, valid, non-empty options
    opts = [str(opt).strip() for opt in quiz_data.get("options", [])]
    if len(set(opts)) != 4 or any(len(opt) < 1 for opt in opts):
        logger.warning(f"Options invalid after sanitization: {opts}")
        return False

    return True


_STACKED_KHMER_VOWELS_RE = re.compile(
    r"[\u17B7-\u17C0][\u17B7-\u17C0]|\u17B6\u17B6|[\u17C1-\u17C5][\u17B6-\u17C0]"
)
_GLITCH_KHMER_LATIN_RE = re.compile(
    r"[\u1780-\u17D3][A-Za-z]{2,}[\u1780-\u17D3]|[\u1780-\u17D3][a-z]{3,}|[a-z]{3,}[\u1780-\u17D3]"
)
_NON_SHUFFLE_MARKERS = ("ខាងលើ", "ទាំងអស់", "ទាំង ក", "ទាំងក", "ខាងក្រោម", "all of the above")

# Historical/literary double-name aliases that must NOT appear together as competing choices
_ALIAS_CONFLICT_GROUPS: Tuple[Tuple[str, ...], ...] = (
    ("ចន្ទរាជា", "អង្គចន្ទទី១", "អង្គចន្ទទី ១", "ពញាចន្ទ"),
    ("ក្រមង៉ុយ", "អ៊ូហៅង៉ុយ", "ភិរម្យភាសាអ៊ូ"),
    ("ព្រះបាទជ័យវរ្ម័នទី៧", "ជ័យវរ្ម័នទី៧"),
    ("នរោត្តមសីហនុ", "ព្រះបរមរតនកោដ្ឋ"),
    ("មហិន្ទ្របព៌ត", "ភ្នំគូលែន"),
)


def _has_conflicting_alias_options(options: List[str]) -> bool:
    """Detect if two distinct options accidentally refer to the same historical figure/place."""
    compact_opts = [re.sub(r"\s+", "", opt) for opt in options]
    for group in _ALIAS_CONFLICT_GROUPS:
        matched_option_indices: Set[int] = set()
        for idx, opt in enumerate(compact_opts):
            if any(alias in opt for alias in group):
                matched_option_indices.add(idx)
        if len(matched_option_indices) >= 2:
            return True
    return False


def validate_quiz_quality(quiz_data: Dict[str, Any]) -> Tuple[bool, str]:
    """
    Comprehensive Official-Exam Quality Gate for generated and curated quizzes:
    - Pure Khmer / no foreign scripts
    - Minimum Khmer character presence in question and explanation
    - No stacked invalid Khmer vowels or glitched Latin+Khmer joined tokens
    - No conflicting alias options naming the same person/place in multiple choices
    - No self-answering question stems (answer leaked verbatim in question)
    - Strict option length parity to prevent answer-length giveaways
    """
    if not validate_quiz_khmer_purity(quiz_data):
        return False, "foreign_script_or_duplicate_options"

    question = str(quiz_data.get("question", "")).strip()
    explanation = str(quiz_data.get("explanation", "")).strip()
    options = [str(opt).strip() for opt in quiz_data.get("options", [])]
    try:
        corr_idx = int(quiz_data.get("correct_option_id", -1))
    except (TypeError, ValueError):
        return False, "invalid_correct_index"

    if corr_idx not in (0, 1, 2, 3) or len(options) != 4:
        return False, "invalid_options_structure"

    # Require substantive Khmer text in question & explanation
    if len(re.findall(r"[\u1780-\u17FF]", question)) < 8:
        return False, "insufficient_khmer_in_question"
    if len(re.findall(r"[\u1780-\u17FF]", explanation)) < 10:
        return False, "insufficient_khmer_in_explanation"

    # Detect malformed Unicode vowel sequences & glitched English/Khmer token merges (e.g. អ្នកនិgetDescription)
    for label, text_val in [("question", question), ("explanation", explanation)] + [
        (f"option_{i}", opt) for i, opt in enumerate(options)
    ]:
        if _STACKED_KHMER_VOWELS_RE.search(text_val):
            return False, f"stacked_khmer_vowels_in_{label}"
        if _GLITCH_KHMER_LATIN_RE.search(text_val):
            return False, f"glitched_latin_khmer_in_{label}"

    # Reject options where two different choices name the exact same figure/place
    if _has_conflicting_alias_options(options):
        return False, "conflicting_alias_options"

    # Detect self-answering questions where core answer text appears verbatim inside the question
    correct_opt = options[corr_idx]
    core_answer = re.sub(r"\(.*?\)", "", correct_opt).strip()
    if len(core_answer) >= 5 and core_answer in question:
        return False, "self_answering_question"

    # Reject severe length giveaways where the correct option stands out visually
    distractor_lens = [len(opt) for i, opt in enumerate(options) if i != corr_idx]
    max_distractor_len = max(distractor_lens) if distractor_lens else 0
    if len(correct_opt) > 28 and max_distractor_len > 0 and len(correct_opt) > max_distractor_len * 2.0:
        return False, "extreme_correct_option_length_bias"

    return True, "ok"


def shuffle_quiz_options(quiz_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Randomize option order (A/B/C/D) while accurately updating correct_option_id.
    Skips shuffling when options explicitly reference relative positions (e.g. 'ទាំងអស់ខាងលើ').
    """
    options = quiz_data.get("options")
    corr_idx = quiz_data.get("correct_option_id")
    if not isinstance(options, list) or len(options) != 4 or corr_idx not in (0, 1, 2, 3):
        return quiz_data

    if any(any(marker in str(opt).lower() for marker in _NON_SHUFFLE_MARKERS) for opt in options):
        return quiz_data

    indexed = list(enumerate(options))
    random.shuffle(indexed)

    new_options = [opt for _, opt in indexed]
    new_corr_idx = next(new_i for new_i, (orig_i, _) in enumerate(indexed) if orig_i == corr_idx)

    updated = dict(quiz_data)
    updated["options"] = new_options
    updated["correct_option_id"] = new_corr_idx
    return updated

def clean_json_response(raw_text: str) -> str:
    """Strip markdown code fences and extraneous text around JSON."""
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    text = text.strip()

    match = re.search(r"(\{.*\})", text, re.DOTALL)
    if match:
        return match.group(1).strip()
    return text



def _save_ai_quiz_to_sheet(quiz_data: Dict[str, Any]):
    """Save newly generated AI quiz into Google Sheets only after passing Quality Gate and model trust."""
    try:
        model_used = str(quiz_data.get("model_used", "")).lower()
        if "lite" in model_used:
            logger.debug(f"Skipping Fallback_Quizzes persistence for lightweight model '{model_used}'.")
            return

        is_valid, reason = validate_quiz_quality(quiz_data)
        if not is_valid:
            logger.debug(f"Skipping Fallback_Quizzes persistence; quality check failed ({reason}).")
            return

        options = quiz_data.get("options", [])
        if len(options) != 4:
            return
        cat = quiz_data.get("category", "🎲 ចម្រុះ")
        q_text = quiz_data.get("question", "")
        corr_idx = int(quiz_data.get("correct_option_id", 0))
        ans_text = options[corr_idx] if 0 <= corr_idx < 4 else options[0]

        existing = db.get_fallback_quizzes(cat)
        opt_keys = ["Option_A", "Option_B", "Option_C", "Option_D"]
        existing_items = [
            {
                "q": str(row.get("Question", "")),
                "a": str(row.get(opt_keys[int(row.get("Correct_Index", 0))] if 0 <= int(row.get("Correct_Index", 0)) < 4 else "Option_A", ""))
            }
            for row in existing
        ]
        if is_question_duplicate(q_text, ans_text, existing_items):
            logger.debug(f"Skipping sheet save; semantically similar question already exists: '{q_text[:40]}...'")
            return

        db.add_fallback_quiz(
            category=cat,
            question=q_text,
            opt_a=options[0],
            opt_b=options[1],
            opt_c=options[2],
            opt_d=options[3],
            correct_index=corr_idx,
            explanation=quiz_data.get("explanation", "")
        )
    except Exception as e:
        logger.debug(f"Could not async-save AI quiz to sheet: {e}")

_KHMER_BOILERPLATE = (
    "យោងតាម", "ស្របតាម", "នៅក្នុង", "ក្នុង", "តើ", "ណាមួយ", "ណាខ្លះ", "អ្វីខ្លះ",
    "ដូចម្តេច", "ដូចម្ដេច", "យ៉ាងណា", "យ៉ាងដូចម្ដេច", "នៃព្រះរាជាណាចក្រកម្ពុជា",
    "នៅប្រទេសកម្ពុជា", "នៅកម្ពុជា", "របស់", "ដែល", "និង", "សម្រាប់", "ខាងក្រោមនេះ",
    "ខាងក្រោម", "ជាអ្វី", "មានអ្វីខ្លះ", "មានប៉ុន្មាន", "នៅឆ្នាំណា", "ក្នុងឆ្នាំណា"
)


def _normalize_khmer_for_similarity(text: str) -> str:
    """Normalize Khmer text by removing question boilerplate, spaces, and punctuation."""
    if not text:
        return ""
    res = str(text).lower().strip()
    for phrase in _KHMER_BOILERPLATE:
        res = res.replace(phrase, "")
    res = re.sub(r"[\s\?\!\.,;:'\"()\[\]«»។៖ៗ\-_]+", "", res)
    return res


def _char_ngrams(text: str, n: int = 3) -> Set[str]:
    """Build character n-gram set for language-agnostic Khmer similarity matching."""
    if len(text) < n:
        return {text} if text else set()
    return {text[i:i + n] for i in range(len(text) - n + 1)}


def _extract_digit_tokens(text: str) -> Tuple[str, ...]:
    """Normalize Khmer numerals (០-៩) to ASCII digits and extract numeric sequences."""
    khmer_to_ascii = str.maketrans("០១២៣៤៥៦៧៨៩", "0123456789")
    normalized = str(text or "").translate(khmer_to_ascii)
    return tuple(re.findall(r"\d+", normalized))


def is_question_duplicate(
    new_question: str,
    new_answer: str,
    history_items: List[Dict[str, str]]
) -> bool:
    """
    Detect exact, paraphrased, or same-concept/same-answer duplicate questions.
    Prevents asking the same question with slightly reworded phrasing while avoiding
    false positives when numeric years/counts or distinct royal names differ.
    """
    clean_q = (new_question or "").strip()
    clean_a = (new_answer or "").strip()
    if not clean_q or not history_items:
        return False

    norm_new_q = _normalize_khmer_for_similarity(clean_q)
    norm_new_a = _normalize_khmer_for_similarity(clean_a)
    new_ngrams = _char_ngrams(norm_new_q, 3)
    new_ans_digits = _extract_digit_tokens(clean_a)

    for item in history_items:
        prev_q = str(item.get("q", "")).strip()
        prev_a = str(item.get("a", "")).strip()
        if not prev_q:
            continue

        if clean_q == prev_q:
            return True

        norm_prev_q = _normalize_khmer_for_similarity(prev_q)
        if not norm_new_q or not norm_prev_q:
            continue

        if norm_new_q == norm_prev_q:
            return True

        prev_ngrams = _char_ngrams(norm_prev_q, 3)
        union_len = len(new_ngrams | prev_ngrams)
        if union_len == 0:
            continue
        jaccard = len(new_ngrams & prev_ngrams) / union_len

        # Check if answers are identical or strongly overlapping
        same_or_similar_ans = False
        has_both_answers = bool(norm_new_a and prev_a)
        if has_both_answers:
            norm_prev_a = _normalize_khmer_for_similarity(prev_a)
            prev_ans_digits = _extract_digit_tokens(prev_a)
            # Distinct numeric values (e.g. 2008 vs 2022, 5 years vs 6 years, King II vs King VII) are distinct answers
            if new_ans_digits and prev_ans_digits and new_ans_digits != prev_ans_digits:
                same_or_similar_ans = False
            elif norm_prev_a:
                same_or_similar_ans = (norm_new_a == norm_prev_a)
                if not same_or_similar_ans and len(norm_new_a) >= 4 and len(norm_prev_a) >= 4:
                    ans_ng_new = _char_ngrams(norm_new_a, 3)
                    ans_ng_prev = _char_ngrams(norm_prev_a, 3)
                    ans_union = len(ans_ng_new | ans_ng_prev)
                    if ans_union > 0 and (len(ans_ng_new & ans_ng_prev) / ans_union) >= 0.68:
                        same_or_similar_ans = True

        # Same/similar answer + shared topic stem -> same fact tested twice
        if same_or_similar_ans and jaccard >= 0.24:
            return True

        # Distinct answers -> only reject if nearly word-for-word identical
        stem_threshold = 0.86 if has_both_answers else 0.58
        if jaccard >= stem_threshold:
            return True

    return False


def get_user_history_items(user_id: Optional[int]) -> List[Dict[str, str]]:
    """
    Retrieve asked question+answer history for the user, lazily hydrating
    from Google Sheets User_History once per process boot so restarts never forget.
    """
    if not user_id:
        return []

    need_load = False
    with _history_lock:
        if user_id not in _user_history_loaded:
            _user_history_loaded.add(user_id)
            need_load = True

    if need_load:
        try:
            persisted = db.get_user_question_history(user_id)
            if persisted:
                with _history_lock:
                    existing = _user_asked_history.get(user_id, [])
                    merged = persisted + [e for e in existing if e not in persisted]
                    _user_asked_history[user_id] = merged[-MAX_USER_HISTORY:]
                logger.info(f"Hydrated {len(persisted)} persisted history items for user {user_id}.")
        except Exception as e:
            logger.debug(f"Could not hydrate history for user {user_id}: {e}")

    with _history_lock:
        return list(_user_asked_history.get(user_id, []))


def get_user_history(user_id: Optional[int]) -> List[str]:
    """Retrieve list of recently asked question strings for the user."""
    return [item.get("q", "") for item in get_user_history_items(user_id) if item.get("q")]


def record_user_question(user_id: Optional[int], question_text: str, answer_text: str = ""):
    """Remember recently asked questions+answers and persist asynchronously to Google Sheets."""
    if not user_id or not question_text:
        return

    # Ensure persisted history is hydrated first so we don't overwrite prior history
    get_user_history_items(user_id)

    entry = {"q": question_text.strip(), "a": str(answer_text or "").strip()}
    with _history_lock:
        if user_id not in _user_asked_history:
            _user_asked_history[user_id] = []
        _user_asked_history[user_id].append(entry)
        if len(_user_asked_history[user_id]) > MAX_USER_HISTORY:
            _user_asked_history[user_id] = _user_asked_history[user_id][-MAX_USER_HISTORY:]
        snapshot = list(_user_asked_history[user_id])

    # Async persist so quiz delivery stays instant
    threading.Thread(
        target=db.save_user_question_history,
        args=(user_id, snapshot),
        daemon=True
    ).start()


def _pop_next_subtopic(user_id: Optional[int], category: str) -> Optional[str]:
    """
    Draw the next subtopic from a per-user shuffled non-repeating deck.
    Guarantees every subtopic in the category is visited before any repeats.
    """
    subtopics = CATEGORY_SUBTOPICS.get(category, CATEGORY_SUBTOPICS.get("🎲 សំណួរចម្រុះ", []))
    if not subtopics:
        return None

    deck_key = (int(user_id or 0), category)
    with _history_lock:
        deck = _user_subtopic_decks.get(deck_key)
        if not deck:
            deck = list(subtopics)
            random.shuffle(deck)
            _user_subtopic_decks[deck_key] = deck
        return deck.pop()


def get_fallback_quiz(category: str = "🎲 ចម្រុះ", user_id: Optional[int] = None) -> Dict[str, Any]:
    """
    Retrieve an unrepeated fallback quiz from the Google Sheets database.
    Uses semantic + answer deduplication so users do not see repeated concepts.
    """
    logger.info(f"Retrieving clean fallback quiz for category '{category}' (User: {user_id})...")
    quizzes = db.get_fallback_quizzes(category)
    if not quizzes:
        quizzes = db.get_fallback_quizzes()  # all categories

    # Filter out any quiz that might have foreign characters
    clean_quizzes = [
        q for q in quizzes
        if not contains_foreign_characters(q.get("Question", ""))
        and not any(contains_foreign_characters(q.get(k, "")) for k in ["Option_A", "Option_B", "Option_C", "Option_D", "Explanation"])
    ]
    if not clean_quizzes:
        clean_quizzes = quizzes

    if clean_quizzes:
        history_items = get_user_history_items(user_id)
        opt_keys = ["Option_A", "Option_B", "Option_C", "Option_D"]

        def _ans_for(q_row: Dict[str, Any]) -> str:
            idx = int(q_row.get("Correct_Index", 0))
            return str(q_row.get(opt_keys[idx] if 0 <= idx < 4 else "Option_A", ""))

        unseen_quizzes = [
            q for q in clean_quizzes
            if not is_question_duplicate(q.get("Question", ""), _ans_for(q), history_items)
        ]

        # If all quizzes in this category were seen, try pulling unseen quizzes from any category
        if not unseen_quizzes and len(clean_quizzes) < 25:
            all_quizzes = db.get_fallback_quizzes()
            unseen_other = [
                q for q in all_quizzes
                if not contains_foreign_characters(q.get("Question", ""))
                and not is_question_duplicate(q.get("Question", ""), _ans_for(q), history_items)
            ]
            if unseen_other and category in ("🎲 ចម្រុះ", "🎲 សំណួរចម្រុះ"):
                unseen_quizzes = unseen_other

        pool = unseen_quizzes if unseen_quizzes else clean_quizzes
        selected = random.choice(pool)

        q_text = selected.get("Question", "តើប្រទេសកម្ពុជាមានរាជធានីឈ្មោះអ្វី?")
        ans_text = _ans_for(selected)
        record_user_question(user_id, q_text, ans_text)

        quiz_payload = {
            "question": q_text,
            "options": [
                selected.get("Option_A", "សៀមរាប"),
                selected.get("Option_B", "ភ្នំពេញ"),
                selected.get("Option_C", "បាត់ដំបង"),
                selected.get("Option_D", "កំពត")
            ],
            "correct_option_id": int(selected.get("Correct_Index", 1)),
            "explanation": selected.get("Explanation", "រាជធានីភ្នំពេញជារាជធានី និងជាបេះដូងនៃព្រះរាជាណាចក្រកម្ពុជា។"),
            "is_fallback": True,
            "category": selected.get("Category", category)
        }
        return shuffle_quiz_options(quiz_payload)

    # Safe in-memory fallback
    q_text = "តើប្រាសាទអង្គរវត្តត្រូវបានកសាងឡើងក្នុងរជ្ជកាលព្រះមហាក្សត្រអង្គណា?"
    ans_text = "ព្រះបាទសូរ្យវរ្ម័នទី ២"
    record_user_question(user_id, q_text, ans_text)
    return shuffle_quiz_options({
        "question": q_text,
        "options": [
            "ព្រះបាទជ័យវរ្ម័នទី ៧",
            "ព្រះបាទសូរ្យវរ្ម័នទី ២",
            "ព្រះបាទយសោវរ្ម័នទី ១",
            "ព្រះបាទឥន្ទ្រវរ្ម័នទី ១"
        ],
        "correct_option_id": 1,
        "explanation": "ប្រាសាទអង្គរវត្តត្រូវបានកសាងឡើងនៅដើមសតវត្សរ៍ទី ១២ ដោយព្រះបាទសូរ្យវរ្ម័នទី ២ ដើម្បីឧទ្ទិសថ្វាយព្រះវិស្ណុ។",
        "is_fallback": True,
        "category": "🗿 ប្រវត្តិសាស្ត្រខ្មែរ"
    })


def call_gemini_api(model_name: str, api_key: str, prompt: str) -> Optional[str]:
    """Execute direct HTTPS POST to Gemini REST API with low 0.25 temperature for official-exam accuracy."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
    gen_config: Dict[str, Any] = {
        "responseMimeType": "application/json",
        "temperature": 0.25,
        "maxOutputTokens": 750
    }
    # Disable thinking overhead on Flash models so Gemini 3.8/3.7/3.5 Flash answer cleanly in ~2-7s
    if "flash" in model_name.lower() and "lite" not in model_name.lower():
        gen_config["thinkingConfig"] = {"thinkingBudget": 0}

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": gen_config
    }
    req_timeout = 10.0 if ("flash" in model_name.lower() and "lite" not in model_name.lower()) else 6.0
    try:
        response = requests.post(url, json=payload, timeout=req_timeout)
        if response.status_code == 200:
            data = response.json()
            candidates = data.get("candidates", [])
            if candidates:
                parts = candidates[0].get("content", {}).get("parts", [])
                if parts:
                    return parts[0].get("text", "")
        elif response.status_code == 429:
            logger.info(f"Model {model_name} quota limit exceeded (429). Fast-cascading...")
        else:
            logger.warning(f"Gemini API model {model_name} returned status {response.status_code}: {response.text[:120]}")
    except requests.exceptions.Timeout:
        logger.warning(f"Model {model_name} call timed out (>{req_timeout:.1f}s). Fast-cascading...")
    except Exception as ex:
        logger.warning(f"Model {model_name} error: {ex}")
    return None


# Verified Official Exam Fact Anchors to prevent legal/historical hallucinations
EXAM_REFERENCE_FACTS: Dict[str, str] = {
    "🎓 ត្រៀមមន្ត្រីក្រមការ (ភូមិន្ទរដ្ឋបាល)": (
        "- ស.ភ.រ (ERA)៖ បង្កើតឆ្នាំ១៩១៤ ('សាលាក្រមការ'), ប្តូរឈ្មោះឆ្នាំ១៩៥៦, ស្ថិតក្រោមក្រសួងមុខងារសាធារណៈ។ ក្រមការត្រូវមានបរិញ្ញាបត្ររង/បាក់ឌុប+២ ឡើង។\n"
        "- សហលក្ខន្តិកៈមន្ត្រីរាជការ (ឆ្នាំ១៩៩៤)៖ មាត្រា៦ ចែកជា ៣ ប្រភេទ (ក ឧត្តម/ជាន់ខ្ពស់, ខ មធ្យម/ក្រមការ, គ ក្រោម); ស្ថានភាព ៣ (កំពុងបម្រើការ, ក្រៅក្របខណ្ឌដើម, ទំនេរគ្មានបៀវត្ស — ទំនេរគ្មានបៀវត្សមិនគិតអតីតភាពទេ); មាត្រា៤០ វិន័យថ្នាក់ទី១ (ស្តីបន្ទោស, ស្តីបន្ទោសមានចំណារក្នុងសំណុំលិខិត, ផ្លាស់ដោយបង្ខំ, លុបឈ្មោះឡើងថ្នាក់) និងថ្នាក់ទី២ (ស្តីបន្ទោសជាទម្ងន់, ទំនេរគ្មានបៀវត្ស<=១ឆ្នាំ, បន្ថយថ្នាក់, បណ្តេញចេញ); និវត្តន៍អាយុ ៦០ឆ្នាំ + អតីតភាព >=២០ឆ្នាំ (ឬ ៣០ឆ្នាំមុនអាយុ)។\n"
        "- រដ្ឋធម្មនុញ្ញ៖ មាត្រា៧ ព្រះមហាក្សត្រគ្រងរាជ្យតែមិនកាន់អំណាច; មាត្រា៧៨ រដ្ឋសភាអាណត្តិ ៥ឆ្នាំ; មាត្រា១០២ ព្រឹទ្ធសភាអាណត្តិ ៦ឆ្នាំ; មាត្រា១១៣ ព្រឹទ្ធសភាពិនិត្យច្បាប់យ៉ាងយូរ ១ខែ (បន្ទាន់ ៥ថ្ងៃ), រដ្ឋសភាពិនិត្យឡើងវិញក្រោយ ១ខែ (ថវិកា ១០ថ្ងៃ, បន្ទាន់ ២ថ្ងៃ) អនុម័តលើកទី២ ដោយមតិភាគច្រើនដាច់ខាត; មាត្រា១១៨ គណៈរដ្ឋមន្ត្រីជារាជរដ្ឋាភិបាល; ក្រុមប្រឹក្សាធម្មនុញ្ញមានសមាជិក ៩រូប អាណត្តិ ៩ឆ្នាំ។\n"
        "- ឋានានុក្រមគតិយុត្ត៖ រដ្ឋធម្មនុញ្ញ > ច្បាប់/ព្រះរាជក្រម > ព្រះរាជក្រឹត្យ > អនុក្រឹត្យ (នាយករដ្ឋមន្ត្រី) > ប្រកាស (រដ្ឋមន្ត្រី) > ដីកា។\n"
        "- យុទ្ធសាស្ត្របញ្ចកោណ ដំណាក់កាលទី១៖ ស្នូល 'កែទម្រង់ និងពង្រឹងអភិបាលកិច្ច'; បាវចនា ៥ 'កំណើន ការងារ សមធម៌ ប្រសិទ្ធភាព ចីរភាព'; អាទិភាព ៥ 'មនុស្ស ផ្លូវ ទឹក ភ្លើង បច្ចេកវិទ្យា'។\n"
        "- ហិរញ្ញវត្ថុសាធារណៈ៖ ឆ្នាំថវិកា ១មករា–៣១ធ្នូ; អាណាប័ក (បញ្ជាចំណាយ) និងគណនេយ្យករសាធារណៈ (បើក/កាន់លុយ) មានវិសមិតភាពនឹងគ្នា។"
    ),
    "⚖️ ច្បាប់ និងរដ្ឋបាល": (
        "- រដ្ឋធម្មនុញ្ញឆ្នាំ១៩៩៣ (ប្រកាស ២៤ កញ្ញា ១៩៩៣)៖ របបរាជាធិបតេយ្យអាស្រ័យរដ្ឋធម្មនុញ្ញ; សិទ្ធិបោះឆ្នោតអាយុ >=១៨ឆ្នាំ, ឈរឈ្មោះតំណាងរាស្ត្រ >=២៥ឆ្នាំ, ព្រឹទ្ធសមាជិក >=៤០ឆ្នាំ។\n"
        "- ច្បាប់ការងារ៖ មាត្រា១៦៦ ឈប់សម្រាកប្រចាំឆ្នាំ ១,៥ថ្ងៃ/ខែ = ១៨ថ្ងៃ/ឆ្នាំ; មាត្រា១៨២ សម្រាកលំហែមាតុភាព ៩០ថ្ងៃ (បៀវត្ស ៥០%); ម៉ោងធ្វើការស្តង់ដារ ៨ម៉ោង/ថ្ងៃ ឬ ៤៨ម៉ោង/សប្តាហ៍។\n"
        "- ក្រមព្រហ្មទណ្ឌ៖ បទល្មើសមាន ៣ ប្រភេទ (បទឧក្រិដ្ឋ, បទមជ្ឈិម, បទលហុ)។\n"
        "- ច្បាប់ចរាចរណ៍ផ្លូវគោក៖ អត្រាជាតិស្រវឹងពិន័យចាប់ពី ០,២៥ mg/L ខ្យល់ (០,៥០ g/L ឈាម)។"
    ),
    "🗿 ប្រវត្តិសាស្ត្រខ្មែរ": (
        "- សម័យបុរេអង្គរ-អង្គរ៖ ហ្វូណន (ហ៊ុនទៀន-លីវយី, អូរកែវ); ចេនឡា (ឦសានវរ្ម័នទី១, សំបូរព្រៃគុក); ជ័យវរ្ម័នទី២ (ឯករាជ្យពីជ្វា ឆ្នាំ៨០២, ភ្នំគូលែន/មហិន្ទ្របព៌ត); យសោវរ្ម័នទី១ (ភ្នំបាខែង/យសោធរបុរៈ); សូរ្យវរ្ម័នទី២ (អង្គរវត្ត); ជ័យវរ្ម័នទី៧ (អង្គរធំ, បាយ័ន, មន្ទីរពេទ្យ១០២, ធម្មសាលា១២១, ឥន្ទ្រទេវី)។\n"
        "- សម័យក្រោយអង្គរ-ទំនើប៖ ពញាយ៉ាតប្តូរមក 'ចតុមុខ' ឆ្នាំ១៤៣៤; សម័យលង្វែក ព្រះបាទអង្គចន្ទទី១/ចន្ទរាជា ១៥២៨ (ហាមដាក់ អង្គចន្ទទី១ និង ចន្ទរាជា ជាជម្រើសប្រជែងគ្នាព្រោះជាស្ដេចតែមួយអង្គ!); ឧដុង្គ (ជ័យជេដ្ឋាទី២ ១៦២០); អាណាព្យាបាលបារាំង ១១ សីហា ១៨៦៣; ឯករាជ្យ ៩ វិច្ឆិកា ១៩៥៣; កិច្ចព្រមព្រៀងប៉ារីស ២៣ តុលា ១៩៩១។"
    ),
    "📖 អក្សរសាស្ត្រ និងវប្បធម៌": (
        "- ស្នាដៃអក្សរសិល្ប៍៖ 'ទុំទាវ' (ព្រះភិក្ខុសោម ១៩១៥); 'សូផាត' (រីម គីន ១៩៣៨); 'កុលាបប៉ៃលិន' (ញ៉ុក ថែម ១៩៤៣); 'ផ្កាស្រពោន' (នូ ហាច ១៩៤៧); 'ភូមិតិរច្ឆាន' (ឌឹក គាម និង ឌឿក អំ ១៩៧១); កវីក្រមង៉ុយ (អ៊ូ ហៅ ង៉ុយ ១៨៦៥–១៩៣៦ — ជាមនុស្សតែម្នាក់ ហាមដាក់ទាំងពីរជាជម្រើសប្រជែងគ្នា)។\n"
        "- UNESCO៖ អង្គរ (១៩៩២), របាំព្រះរាជទ្រព្យ (៧ វិច្ឆិកា ២០០៣), ល្ខោនស្បែកធំ (២៥ វិច្ឆិកា ២០០៥), ព្រះវិហារ (៧ កក្កដា ២០០៨), ល្បែងទាញព្រ័ត្រ (២ ធ្នូ ២០១៥), ចាប៉ីដងវែង (៣០ វិច្ឆិកា ២០១៦), សំបូរព្រៃគុក (៨ កក្កដា ២០១៧), ល្ខោនខោល (២៨ វិច្ឆិកា ២០១៨), គុនល្បុក្កតោ (២៩ វិច្ឆិកា ២០២២), កោះកេរ (១៧ កញ្ញា ២០២៣)។"
    ),
}

EXAM_QUESTION_FORMATS = (
    "វិភាគមាត្រាច្បាប់ ឬគោលការណ៍ជាក់លាក់ (ឧ. 'យោងតាមមាត្រា...', 'ស្របតាមច្បាប់...')",
    "សំណួរករណីសិក្សា ឬស្ថានភាពជាក់ស្តែង (Case Scenario: លើកឧទាហរណ៍ស្ថានភាពមន្ត្រី/ពលរដ្ឋ/ប្រវត្តិសាស្ត្រ ឱ្យអ្នកលេងវិភាគរកចម្លើយត្រូវ)",
    "សំណួរកំណត់ករណីលើកលែង ឬភាពខុសគ្នា (Contrast/Exclusion: 'ខាងក្រោមនេះសុទ្ធតែជា... លើកលែងតែចំណុចណាមួយ?')",
    "សំណួរប្រៀបធៀបតួនាទី សមត្ថកិច្ច ឬអក្ខរាវិរុទ្ធតាមស្តង់ដារប្រឡងជាតិ",
)


def _build_quiz_prompt(
    category: str,
    category_detail: str,
    difficulty_label: str,
    chosen_subtopic: Optional[str],
    history_items: List[Dict[str, str]]
) -> str:
    """Build official Cambodian civil-service / national exam standard Khmer prompt with verified fact anchors."""
    subtopic_directive = ""
    if chosen_subtopic:
        subtopic_directive = (
            f"\n🎯 ប្រធានបទរងជាក់លាក់ (Exam Sub-Topic Focus)៖ «{chosen_subtopic}»\n"
            f"(សូមតាក់តែងសំណួរឱ្យត្រូវនឹងប្រធានបទរងនេះដោយផ្ទាល់ មិនឱ្យជាន់សំណួរ ឬចម្លើយចាស់ឡើយ)\n"
        )

    exam_format = random.choice(EXAM_QUESTION_FORMATS)
    fact_anchor = EXAM_REFERENCE_FACTS.get(
        category,
        EXAM_REFERENCE_FACTS.get("🎓 ត្រៀមមន្ត្រីក្រមការ (ភូមិន្ទរដ្ឋបាល)", "")
        if category in ("🎲 សំណួរចម្រុះ", "🎲 ចម្រុះ")
        else ""
    )
    if category == "⚖️ ច្បាប់":
        fact_anchor = EXAM_REFERENCE_FACTS["⚖️ ច្បាប់ និងរដ្ឋបាល"]

    fact_block = (
        f"\n📚 ឯកសារយោងការពិតផ្លូវការ (VERIFIED EXAM FACTS — ហាមបង្កើតតួលេខ/មាត្រាខុសពីការពិតនេះ)៖\n{fact_anchor}\n"
        if fact_anchor
        else ""
    )

    exclusion_text = ""
    if history_items:
        sample_recent = history_items[-40:]
        formatted_q = "\n".join(f"- {item.get('q', '')}" for item in sample_recent if item.get("q"))
        recent_answers = []
        for item in history_items[-25:]:
            ans = str(item.get("a", "")).strip()
            if ans and ans not in recent_answers:
                recent_answers.append(ans)
        ans_block = ""
        if recent_answers:
            ans_block = "\n🚫 ហាមបង្កើតសំណួរដែលមានចម្លើយដដែលដូចខាងក្រោម (ប្ដូរប្រធានបទ/មុខវិជ្ជាថ្មី)៖ " + ", ".join(recent_answers) + "\n"
        exclusion_text = (
            f"\n⚠️ បម្រាមដាច់ខាត៖ ហាមបង្កើតសំណួរដែលដដែលៗ ស្រដៀង ឬគ្រាន់តែប្តូរពាក្យពីសំណួរខាងក្រោមនេះជាដាច់ខាត៖\n"
            f"{formatted_q}\n{ans_block}"
        )

    return f"""អ្នកគឺជាសមាជិកគណៈកម្មការតាក់តែងវិញ្ញាសាប្រឡងកម្រិតជាតិ (សាលាភូមិន្ទរដ្ឋបាល, ក្រសួងមុខងារសាធារណៈ និងក្រសួងអប់រំ យុវជន និងកីឡា) នៃព្រះរាជាណាចក្រកម្ពុជា។
សូមតាក់តែងសំណួរពហុជ្រើសរើស **ស្ដង់ដារនៃការប្រឡងផ្លូវការ (Official Exam Standard)** ដ៏ស៊ីជម្រៅ ច្បាស់លាស់ និងត្រឹមត្រូវបំផុត ១ សំណួរ៖

- ប្រធានបទ / Category: {category} ({category_detail})
- កម្រិតវិញ្ញាសា / Level: {difficulty_label}
- ទម្រង់វិញ្ញាសាគោលដៅ / Exam Style: {exam_format}
{subtopic_directive}{fact_block}
🛑 បទដ្ឋានគុណភាពវិញ្ញាសាប្រឡងដាច់ខាត (OFFICIAL EXAM RULES):
1. **ភាសាខ្មែរស្តង់ដារផ្លូវការ៖** ប្រើភាសាខ្មែររដ្ឋបាល/វិជ្ជាជីវៈ ១០០% ត្រឹមត្រូវតាមវចនានុក្រមសម្តេចព្រះសង្ឃរាជ ជួន ណាត (ឧ. 'ចតុមុខ' មិនមែន 'ចតុម្មុខ', 'ក្រុមប្រឹក្សាធម្មនុញ្ញ' មិនមែន 'ក្រុមប្រឹក្សារដ្ឋធម្មនុញ្ញ')។
2. **🛑 ហាមដាច់ខាតអក្សរបរទេស (NO FOREIGN SCRIPTS)៖** ហាមថៃ (U+0E00-U+0E7F) វៀតណាម (nền, đ, ơ, ư...) អារ៉ាប់/ភឺសៀន (آی پی) ឡាវ ភូមា ឬចិន សូម្បី ១ តួ។ ពាក្យបច្ចេកទេសបន្ថែមអង់គ្លេសដាក់ក្នុងវង់ក្រចកតែប៉ុណ្ណោះ ដូចជា 'អាសយដ្ឋាន អាយភី (IP Address)'។
3. **សុក្រឹតភាពផ្លូវការ ១០០% (ZERO HALLUCINATION)៖**
   - ហាមប្រឌិតលេខមាត្រា កាលបរិច្ឆេទ ឬឈ្មោះអ្នកនិពន្ធ។ បើមិនប្រាកដលេខមាត្រាជាក់លាក់ សូមសរសេរថា 'យោងតាមច្បាប់ស្ដីពី...' ជំនួសឱ្យការស្មានលេខមាត្រាខុស។
   - ហាមដាក់ឈ្មោះមនុស្សតែម្នាក់ដែលមានងារពីរជាជម្រើសប្រជែងគ្នា (ដូចជា 'ព្រះបាទចន្ទរាជា' និង 'ព្រះបាទអង្គចន្ទទី១' ឬ 'ក្រមង៉ុយ' និង 'អ៊ូ ហៅ ង៉ុយ')។
4. **រចនាសម្ព័ន្ធជម្រើស ៤ កម្រិតប្រឡង (Exam-Grade Distractors)៖**
   - សំណួរត្រូវសួរដោយប្រើការគិតវិភាគ ឬស្ថានភាពករណីសិក្សា ហាមដាក់ពាក្យគន្លឹះនៃចម្លើយចូលក្នុងសំណួរ (ហាមសួរងាយពេកដូច 'ប្រទេសណាមានរាជធានីសិង្ហបុរី')។
   - ជម្រើសទាំង ៤ ត្រូវស្ថិតក្នុងប្រភេទ ទម្រង់វេយ្យាករណ៍ និង **ប្រវែងប្រហាក់ប្រហែលគ្នា**។ ចម្លើយបោកទាំង ៣ ត្រូវទំនងជិតដូចចម្លើយពិតដើម្បីវាស់សមត្ថភាពបេក្ខជនពិតប្រាកដ (មិនមែនជម្រើសឆ្គង ឬសំណើចទេ)។
   - ការពន្យល់ (`explanation`) ត្រូវសង្ខេបច្បាស់ដូចគន្លឹះដោះស្រាយវិញ្ញាសាប្រឡង (ប្រាប់មូលហេតុ/ច្បាប់/មាត្រាត្រឹមត្រូវ)។
5. ហាមប្រើសញ្ញាសម្រង់ពីរជាន់ ("...") ក្នុងអត្ថបទសំណួរ ឬជម្រើសឡើយ ប្រសិនបើចង់សរសេរឈ្មោះ សូមប្រើសញ្ញាសម្រង់ទោល ('...')។

⚠️ ដែនកំណត់របស់ Telegram Poll:
- សំណួរ (question): <= ២១០ តួអក្សរ។
- ជម្រើសនីមួយៗ (options): <= ៧៥ តួអក្សរ។
- ការពន្យល់ (explanation): <= ១៨០ តួអក្សរ។
{exclusion_text}
សូមបញ្ចេញជា STRICT JSON តែមួយគត់៖
{{
  "question": "ខ្លឹមសារសំណួរស្ដង់ដារប្រឡងនៅទីនេះ?",
  "options": ["ជម្រើសទី ១", "ជម្រើសទី ២", "ជម្រើសទី ៣", "ជម្រើសទី ៤"],
  "correct_option_id": {random.randint(0, 3)},
  "explanation": "ការពន្យល់តាមឯកសារផ្លូវការ..."
}}
"""


def generate_quiz(
    category: str = "📚 ចំណេះដឹងទូទៅ",
    difficulty: str = "🟡 មធ្យម",
    user_id: Optional[int] = None
) -> Dict[str, Any]:
    """
    Generate an official-exam standard, non-repeating Khmer quiz question using Gemini API.
    Uses a per-user shuffled subtopic deck, verified fact anchors, and semantic deduplication.
    """
    api_key = get_gemini_api_key()
    if not api_key:
        logger.warning("Gemini API key is not configured. Falling back to local/sheet quiz.")
        return get_fallback_quiz(category, user_id=user_id)

    category_detail = CATEGORY_PROMPTS.get(category, CATEGORY_PROMPTS["🎲 ចម្រុះ"])
    difficulty_label = DIFFICULTY_MAPPING.get(difficulty, difficulty)
    history_items = get_user_history_items(user_id)

    preferred_model = get_preferred_model()
    # Cascade through flagship Flash -> high-precision Flash -> fast Flash -> Lite backup
    models_to_try = [preferred_model] + [m for m in ACTIVE_MODELS if m != preferred_model]
    models_to_try = models_to_try[:4]

    for model_name in models_to_try:
        try:
            # Draw a fresh, unvisited subtopic on EVERY attempt so retries never repeat the same topic
            chosen_subtopic = _pop_next_subtopic(user_id, category)
            prompt = _build_quiz_prompt(
                category=category,
                category_detail=category_detail,
                difficulty_label=difficulty_label,
                chosen_subtopic=chosen_subtopic,
                history_items=history_items
            )

            logger.info(f"Generating quiz using model '{model_name}' for '{category}' [{difficulty}]...")
            raw_response = call_gemini_api(model_name, api_key, prompt)

            if not raw_response:
                continue

            cleaned_text = clean_json_response(raw_response)
            data = json.loads(cleaned_text)

            question = str(data.get("question", "")).strip()
            options = data.get("options", [])
            correct_option_id = data.get("correct_option_id", None)
            explanation = str(data.get("explanation", "")).strip()

            if not question or not isinstance(options, list) or len(options) != 4:
                continue

            cleaned_options = [str(opt).strip()[:90] for opt in options]
            if any(not opt for opt in cleaned_options):
                continue

            if not isinstance(correct_option_id, int) or correct_option_id not in (0, 1, 2, 3):
                continue

            candidate_quiz = {
                "question": question[:250],
                "options": cleaned_options,
                "correct_option_id": correct_option_id,
                "explanation": explanation[:190] if explanation else "ចម្លើយនេះជាចម្លើយត្រឹមត្រូវ!",
                "is_fallback": False,
                "category": category,
                "model_used": model_name
            }

            # Auto-sanitize known historical slips & typos WITHOUT stripping unknown foreign characters yet
            candidate_quiz = sanitize_quiz_data(candidate_quiz, strip_foreign=False)

            # STRICT QUALITY & PURITY GATE: Reject foreign scripts, stacked vowels, glitched merges,
            # self-answering stems, or extreme length giveaways
            is_quality_ok, fail_reason = validate_quiz_quality(candidate_quiz)
            if not is_quality_ok:
                logger.warning(f"Model '{model_name}' failed Quality Gate ({fail_reason})! Rejecting and retrying...")
                continue

            # Shuffle options (A/B/C/D) before deduplication/persistence/delivery to eliminate position bias
            candidate_quiz = shuffle_quiz_options(candidate_quiz)
            shuffled_corr_idx = candidate_quiz["correct_option_id"]

            # SEMANTIC + ANSWER ANTI-DUPLICATION CHECK against latest user history
            latest_history = get_user_history_items(user_id)
            clean_new_q = candidate_quiz["question"].strip()
            clean_new_ans = candidate_quiz["options"][shuffled_corr_idx].strip()
            if is_question_duplicate(clean_new_q, clean_new_ans, latest_history):
                logger.info(
                    f"Generated question '{clean_new_q[:40]}...' is semantically/conceptually duplicate "
                    f"for user {user_id}. Switching subtopic and regenerating..."
                )
                history_items = latest_history
                continue

            # Record question + answer to persistent user history
            record_user_question(user_id, clean_new_q, clean_new_ans)

            # Auto-save new AI quiz into Google Sheets only if not semantically duplicate in sheet
            threading.Thread(
                target=_save_ai_quiz_to_sheet,
                args=(candidate_quiz,),
                daemon=True
            ).start()

            logger.info(f"Successfully generated pure, unique Khmer quiz with model '{model_name}'.")
            return candidate_quiz

        except Exception as e:
            logger.warning(f"Model '{model_name}' failed: {e}")

    logger.warning("All Gemini models failed or produced duplicates. Falling back to clean sheet quiz.")
    return get_fallback_quiz(category, user_id=user_id)
