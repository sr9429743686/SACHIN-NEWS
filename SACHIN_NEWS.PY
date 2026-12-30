import os
import re
import io
import json
import html
import time
import difflib
import hashlib
import zipfile
import subprocess
import urllib.parse
import xml.etree.ElementTree as ET
from collections import deque
from datetime import datetime, timezone, timedelta

import requests
import feedparser
from pypdf import PdfReader
from dateutil import parser as date_parser
from google import genai
from google.genai import types

from web_publisher import (
    fetch_existing_posts,
    publish_multilingual_to_website,
    update_order_tracker,
)
from news_photo_thumb import create_editorial_news_thumbnail

# ================= CONFIGURATION =================
IST_TZ = timezone(timedelta(hours=5, minutes=30))
ACTIVE_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip('"\' ')
SCREEN_MODELS = [ACTIVE_MODEL]
WRITE_MODELS = [ACTIVE_MODEL]

GEMINI_MAX_PER_MINUTE = int(os.environ.get("GEMINI_MAX_PER_MINUTE", "14"))
GEMINI_MAX_PER_DAY = int(os.environ.get("GEMINI_MAX_PER_DAY", "499"))
GEMINI_STATE_FILE = ".gemini_quota_state.json"
DAILY_DIGEST_STATE_FILE = os.environ.get("DAILY_DIGEST_STATE_FILE", ".daily_orders_digest_state.json")
HISTORY_FILE = "posted_history.json"
THUMBNAIL_DIR = "thumbnails"
os.makedirs(THUMBNAIL_DIR, exist_ok=True)

MIN_MARKET_CAP_CR = 480.0
SMALL_CAP_CONFIRMED_CR = 520.0
MAX_NEW_ORDERS_PER_RUN = int(os.environ.get("MAX_NEW_ORDERS_PER_RUN", "10"))
MAX_FIX_ROUNDS = 2
DIGEST_LAYOUT_VERSION = 8  # Fixed once-per-day slug: today-share-order-DD-MM-YYYY
ENABLE_STANDALONE_ORDERS = os.environ.get("ENABLE_STANDALONE_ORDERS", "true").lower() == "true"
MAX_STANDALONE_ORDERS_PER_DAY = int(os.environ.get("MAX_STANDALONE_ORDERS_PER_DAY", "3"))
MAX_STANDALONE_ORDERS_PER_RUN = int(os.environ.get("MAX_STANDALONE_ORDERS_PER_RUN", "3"))
STANDALONE_LARGE_CAP_MIN_CR = float(os.environ.get("STANDALONE_LARGE_CAP_MIN_CR", "20000.0"))
STANDALONE_LARGE_CAP_ORDER_MIN_CR = float(os.environ.get("STANDALONE_LARGE_CAP_ORDER_MIN_CR", "100.0"))

ALL_SUPPORTED_LANGS = ("en", "gu", "hi", "ta", "te")
_env_langs = [x.strip().lower() for x in os.environ.get("PUBLISH_LANGS", "en,hi").split(",") if x.strip()]
ACTIVE_LANGS = tuple(lc for lc in ALL_SUPPORTED_LANGS if lc in _env_langs) or ALL_SUPPORTED_LANGS
if "en" not in ACTIVE_LANGS:
    ACTIVE_LANGS = ("en",) + ACTIVE_LANGS

SITE_BASE_URL = (os.environ.get("SITE_BASE_URL") or "https://marketmunafa.com").strip('"\' ').rstrip("/")
SITE_LOGO_URL = os.environ.get("SITE_LOGO_URL", f"{SITE_BASE_URL}/logo.png").strip('"\' ')
AUTHOR_NAME = os.environ.get("AUTHOR_NAME", "Sachin Patel").strip('"\' ')

SCRIPT_RANGES = {
    "gu": r"\u0A80-\u0AFF",
    "hi": r"\u0900-\u097F",
    "ta": r"\u0B80-\u0BFF",
    "te": r"\u0C00-\u0C7F",
}

ARABIC_URDU_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
UNSUPPORTED_SCRIPT_RE = re.compile(r"[\u0980-\u0A7F\u0B00-\u0B7F\u0C80-\u0D7F\u0400-\u04FF\u4E00-\u9FFF]")
INDIC_DIGIT_TRANS = str.maketrans({
    chr(base + d): str(d)
    for base in [0x0966, 0x0AE6, 0x0BE6, 0x0C66]
    for d in range(10)
})

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "application/pdf,application/xml,text/xml,application/rss+xml,application/json,text/html,*/*;q=0.8",
    "Accept-Language": "en-IN,en;q=0.9",
}

MARKET_CAP_CACHE = {}
_NSE_SESSION = None

FEEDS = [
    {"name": "NSE Announcement", "urls": ["https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml"]},
    {"name": "BSE Announcement", "urls": ["https://www.bseindia.com/data/xml/announcements.aspx"]},
]

LANG_UI = {
    "en": {
        "name": "English",
        "btn": "English",
        "in_lang": "en-IN",
        "font_css": "'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "kicker": "Daily Corporate Order Wins Digest • NSE/BSE Filings",
        "table_title": "Today's Order Wins at a Glance",
        "th_company": "Company",
        "th_value": "Order Value",
        "th_client": "Client / Awarding Body",
        "th_timeline": "Timeline",
        "briefs_title": "Company-Wise Key Facts",
        "lbl_value": "Order Value",
        "lbl_client": "Client",
        "lbl_timeline": "Execution Period",
        "lbl_nature": "Order Type",
        "lbl_mcap": "Market Cap",
        "lbl_ratio": "Order / MCap",
        "lbl_jv_total": "Total JV Project",
        "lbl_jv_share": "Company JV Share",
        "jv_total_tag": "JV Total",
        "jv_share_pending": "JV Share Undisclosed",
        "cr_unit": "Cr",
        "lbl_filing": "Official Exchange Filing",
        "faq_title": "Quick FAQs on Today's Orders",
        "q_prefix": "Q:",
        "also_read": "Also Read on Market Munafa",
        "tracker_link": "Live Corporate Order Wins Tracker (1M, 3M, 6M, 1Y & Debt-Free)",
        "results_link": "Quarterly Results Dashboard",
        "live_link": "Live Market Screener (NSE/BSE)",
        "disclaimer_lbl": "Disclaimer",
        "disclaimer_txt": "This daily digest compiles verified NSE/BSE Regulation 30 corporate order filings purely for informational and educational purposes. It is not SEBI-registered investment advice or a buy/sell recommendation.",
        "undisclosed": "-",
        "domestic": "Domestic",
        "international": "International",
    },
    "gu": {
        "name": "Gujarati",
        "btn": "ગુજરાતી",
        "in_lang": "gu-IN",
        "font_css": "'Noto Sans Gujarati', 'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "kicker": "આજના તમામ કોર્પોરેટ ઓર્ડર — ટૂંકી હકીકત (NSE/BSE)",
        "table_title": "એક નજરમાં આજના તમામ ઓર્ડર",
        "th_company": "કંપની",
        "th_value": "ઓર્ડર મૂલ્ય",
        "th_client": "ક્લાયન્ટ / સંસ્થા",
        "th_timeline": "સમયમર્યાદા",
        "briefs_title": "કંપની મુજબ ટૂંકી હકીકત",
        "lbl_value": "ઓર્ડર રકમ",
        "lbl_client": "ક્લાયન્ટ",
        "lbl_timeline": "સમયગાળો",
        "lbl_nature": "ઓર્ડર પ્રકાર",
        "lbl_mcap": "માર્કેટ કેપ",
        "lbl_ratio": "ઓર્ડર / માર્કેટ કેપ",
        "lbl_jv_total": "JV કુલ પ્રોજેક્ટ",
        "lbl_jv_share": "કંપનીનો JV હિસ્સો",
        "jv_total_tag": "JV કુલ",
        "jv_share_pending": "JV હિસ્સો જાહેર નથી",
        "cr_unit": "કરોડ",
        "lbl_filing": "સત્તાવાર એક્સચેન્જ ફાઈલિંગ",
        "faq_title": "આજના ઓર્ડર અંગે મુખ્ય સવાલો (FAQs)",
        "q_prefix": "પ્ર:",
        "also_read": "Market Munafa પર વધુ વાંચો",
        "tracker_link": "લાઈવ કોર્પોરેટ ઓર્ડર ટ્રેકર (1M, 3M, 6M, 1Y અને દેવામુક્ત કંપનીઓ)",
        "results_link": "ક્વાર્ટરલી રિઝલ્ટ્સ ડેશબોર્ડ",
        "live_link": "લાઈવ માર્કેટ સ્ક્રીનર (NSE/BSE)",
        "disclaimer_lbl": "ડિસ્ક્લેમર",
        "disclaimer_txt": "આ દૈનિક અહેવાલ માત્ર માહિતી અને શૈક્ષણિક હેતુ માટે સત્તાવાર NSE/BSE કોર્પોરેટ ફાઈલિંગ પર આધારિત છે. આ કોઈ SEBI-રજિસ્ટર્ડ રોકાણ કે ખરીદ-વેચાણની સલાહ નથી.",
        "undisclosed": "-",
        "domestic": "ડોમેસ્ટિક",
        "international": "ઇન્ટરનેશનલ",
    },
    "hi": {
        "name": "Hindi",
        "btn": "हिन्दी",
        "in_lang": "hi-IN",
        "font_css": "'Noto Sans Devanagari', 'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "kicker": "आज के सभी कॉर्पोरेट ऑर्डर — संक्षिप्त तथ्य (NSE/BSE)",
        "table_title": "एक नज़र में आज के सभी ऑर्डर",
        "th_company": "कंपनी",
        "th_value": "ऑर्डर की रकम",
        "th_client": "क्लाइंट / संस्था",
        "th_timeline": "अवधि",
        "briefs_title": "कंपनी-वार मुख्य बातें",
        "lbl_value": "ऑर्डर मूल्य",
        "lbl_client": "क्लाइंट",
        "lbl_timeline": "समयसीमा",
        "lbl_nature": "ऑर्डर प्रकार",
        "lbl_mcap": "मार्केट कैप",
        "lbl_ratio": "ऑर्डर / मार्केट कैप",
        "lbl_jv_total": "JV कुल प्रोजेक्ट",
        "lbl_jv_share": "कंपनी का JV हिस्सा",
        "jv_total_tag": "JV कुल",
        "jv_share_pending": "JV हिस्सा अघोषित",
        "cr_unit": "करोड़",
        "lbl_filing": "आधिकारिक एक्सचेंज फाइलिंग",
        "faq_title": "आज के ऑर्डर से जुड़े मुख्य सवाल (FAQs)",
        "q_prefix": "प्र:",
        "also_read": "Market Munafa पर यह भी पढ़ें",
        "tracker_link": "लाइव कॉर्पोरेट ऑर्डर ट्रैकर (1M, 3M, 6M, 1Y और कर्ज-मुक्त कंपनियां)",
        "results_link": "तिमाही नतीजे डैशबोर्ड",
        "live_link": "लाइव मार्केट स्क्रीनर (NSE/BSE)",
        "disclaimer_lbl": "डिस्क्लेमर",
        "disclaimer_txt": "यह दैनिक रिपोर्ट केवल जानकारी और शैक्षणिक उद्देश्य के लिए आधिकारिक NSE/BSE कॉर्पोरेट फाइलिंग पर आधारित है। यह कोई SEBI-रजिस्टर्ड निवेश सलाह नहीं है।",
        "undisclosed": "-",
        "domestic": "घरेलू",
        "international": "अंतरराष्ट्रीय",
    },
    "ta": {
        "name": "Tamil",
        "btn": "தமிழ்",
        "in_lang": "ta-IN",
        "font_css": "'Noto Sans Tamil', 'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "kicker": "இன்றைய கார்ப்பரேட் ஆர்டர்கள் — சுருக்கமான விவரம் (NSE/BSE)",
        "table_title": "இன்றைய ஆர்டர்கள் ஒரு பார்வையில்",
        "th_company": "நிறுவனம்",
        "th_value": "ஆர்டர் மதிப்பு",
        "th_client": "வாடிக்கையாளர்",
        "th_timeline": "காலக்கெடு",
        "briefs_title": "நிறுவனம் வாரியான முக்கிய விவரங்கள்",
        "lbl_value": "ஆர்டர் மதிப்பு",
        "lbl_client": "வாடிக்கையாளர்",
        "lbl_timeline": "கால அளவு",
        "lbl_nature": "ஆர்டர் வகை",
        "lbl_mcap": "சந்தை மதிப்பு",
        "lbl_ratio": "ஆர்டர் / சந்தை மதிப்பு",
        "lbl_jv_total": "JV மொத்த திட்டம்",
        "lbl_jv_share": "நிறுவன JV பங்கு",
        "jv_total_tag": "JV மொத்தம்",
        "jv_share_pending": "JV பங்கு அறிவிக்கப்படவில்லை",
        "cr_unit": "கோடி",
        "lbl_filing": "அதிகாரப்பூர்வ அறிவிப்பு",
        "faq_title": "இன்றைய ஆர்டர்கள் குறித்த கேள்விகள் (FAQs)",
        "q_prefix": "கே:",
        "also_read": "Market Munafa-வில் மேலும் படிக்க",
        "tracker_link": "நேரடி கார்ப்பரேட் ஆர்டர் டிராக்கர்",
        "results_link": "காலாண்டு முடிவுகள்",
        "live_link": "நேரலை சந்தை ஸ்கிரீனர்",
        "disclaimer_lbl": "பொறுப்புத் துறப்பு",
        "disclaimer_txt": "இந்த தினசரி தொகுப்பு அதிகாரப்பூர்வ NSE/BSE அறிவிப்புகளின் அடிப்படையில் தகவல் நோக்கத்திற்காக மட்டுமே. இது முதலீட்டு ஆலோசனை அல்ல.",
        "undisclosed": "-",
        "domestic": "உள்நாட்டு",
        "international": "சர்வதேச",
    },
    "te": {
        "name": "Telugu",
        "btn": "తెలుగు",
        "in_lang": "te-IN",
        "font_css": "'Noto Sans Telugu', 'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "kicker": "నేటి కార్పొరేట్ ఆర్డర్లు — సంక్షిప్త వివరాలు (NSE/BSE)",
        "table_title": "ఒకే చూపులో నేటి ఆర్డర్లు",
        "th_company": "కంపెనీ",
        "th_value": "ఆర్డర్ విలువ",
        "th_client": "క్లయింట్ / సంస్థ",
        "th_timeline": "గడువు",
        "briefs_title": "కంపెనీ వారీ ముఖ్య వివరాలు",
        "lbl_value": "ఆర్డర్ విలువ",
        "lbl_client": "క్లయింట్",
        "lbl_timeline": "సమయం",
        "lbl_nature": "ఆర్డర్ రకం",
        "lbl_mcap": "మార్కెట్ క్యాప్",
        "lbl_ratio": "ఆర్డర్ / మార్కెట్ క్యాప్",
        "lbl_jv_total": "JV మొత్తం ప్రాజెక్ట్",
        "lbl_jv_share": "కంపెనీ JV వాటా",
        "jv_total_tag": "JV మొత్తం",
        "jv_share_pending": "JV వాటా వెల్లడించలేదు",
        "cr_unit": "కోట్లు",
        "lbl_filing": "అధికారిక ఫైలింగ్",
        "faq_title": "నేటి ఆర్డర్లపై ముఖ్య ప్రశ్నలు (FAQs)",
        "q_prefix": "ప్ర:",
        "also_read": "Market Munafa లో మరిన్ని వార్తలు",
        "tracker_link": "లైవ్ కార్పొరేట్ ఆర్డర్ ట్రాకర్",
        "results_link": "త్రైమాసిక ఫలితాలు",
        "live_link": "లైవ్ మార్కెట్ స్క్రీనర్",
        "disclaimer_lbl": "గమనిక (Disclaimer)",
        "disclaimer_txt": "ఈ రోజువారీ నివేదిక అధికారిక NSE/BSE కార్పొరేట్ ఫైలింగ్స్ ఆధారంగా కేవలం సమాచారం కోసం మాత్రమే. ఇది పెట్టుబడి సలహా కాదు.",
        "undisclosed": "-",
        "domestic": "దేశీయ",
        "international": "అంతర్జాతీయ",
    },
}

# ================= STRICT ORDER & ANTI-GST FILTERS =================
_ORDER_ADJ = r"(?:a|an|the|new|fresh|major|large|mega|big|significant|substantial|prestigious|multiple|repeat|additional|multi-?year|long-?term|domestic|international|export|overseas|customer|client|purchase|work|supply|service|epc|turnkey|o&m|annual|rate|sub-?)"
ORDER_WIN_PATTERN = re.compile(
    rf"\b("
    rf"work\s+orders?|purchase\s+orders?|supply\s+orders?|service\s+orders?|customer\s+orders?|"
    rf"epc\s+orders?|epc\s+contracts?|turnkey\s+(?:orders?|contracts?|projects?)|o&m\s+contracts?|"
    rf"bagging|bagged|bags\s+(?:{_ORDER_ADJ}\s+){{0,4}}(?:orders?|contracts?|projects?|mandates?|deals?)|"
    rf"award(?:ing|ed)?\s+(?:of\s+)?(?:{_ORDER_ADJ}\s+){{0,4}}(?:orders?|contracts?|work|projects?|tenders?|mandates?)|"
    rf"receipt\s+of\s+(?:{_ORDER_ADJ}\s+){{0,4}}(?:orders?|contracts?|projects?|loa|loi|noa|mandates?)|"
    rf"receiv(?:ed|es|ing)\s+(?:{_ORDER_ADJ}\s+){{0,4}}(?:orders?|contracts?|projects?|loa|loi|noa|mandates?)|"
    rf"secur(?:ed|es|ing)\s+(?:{_ORDER_ADJ}\s+){{0,4}}(?:orders?|contracts?|projects?|tenders?|mandates?|deals?)|"
    rf"win(?:s|ning)?\s+(?:{_ORDER_ADJ}\s+){{0,4}}(?:orders?|contracts?|projects?|tenders?|mandates?|deals?)|"
    rf"won\s+(?:{_ORDER_ADJ}\s+){{0,4}}(?:orders?|contracts?|projects?|tenders?|mandates?|deals?)|"
    rf"enter(?:ed|s)\s+into\s+(?:a\s+|an\s+)?(?:supply|service|epc|multi-?year|long-?term)\s+(?:agreement|contract)|"
    rf"(?:letter|notification|notice)\s+of\s+(?:award|intent|acceptance)|"
    rf"loa|loi|noa|l1\s+bidder|lowest\s+bidder|emerged\s+as\s+l1|declared\s+l1|"
    rf"orders?\s+worth|contracts?\s+worth|projects?\s+worth|"
    rf"(?:new|major|large|mega|significant|repeat|export|domestic|international|multi-?year)\s+(?:customer\s+)?(?:orders?|contracts?)|"
    rf"sub-?contracts?\s+(?:worth|for)|order\s+wins?"
    rf")\b",
    flags=re.IGNORECASE,
)

NON_ORDER_EXCLUDE_PATTERN = re.compile(
    r"\b("
    r"court\s+order|high\s+court|supreme\s+court|nclt|nclat|tribunal|sat\s+order|cci\s+order|"
    r"sebi\s+order|adjudicat(?:ing|ion)|show\s+cause|penalty|levy\s+of\s+fine|imposition\s+of\s+fine|"
    r"gst\s+order|gst\s+demand|tax\s+order|income\s+tax|assessment\s+order|demand\s+order|"
    r"customs\s+order|excise\s+order|rectification\s+order|stay\s+order|arbitration|litigation|"
    r"winding\s+up|insolvency|cirp|resolution\s+plan|sanction(?:ing)?\s+scheme|"
    r"amalgamation|merger|demerger|reduction\s+of\s+capital|strike\s+off|closure\s+of\s+subsidiary|"
    r"cancellation\s+of\s+order|termination\s+of\s+contract|foreclosure\s+of\s+contract|"
    r"derivative\s+contracts?|currency\s+derivatives?|futures?\s+contracts?|options?\s+contracts?|"
    r"loss\s+of\s+share|duplicate\s+share|trading\s+window|newspaper\s+publication|"
    r"regulation\s+74|reconciliation\s+of\s+share\s+capital|investor\s+meet|analyst|"
    r"conference\s+call|earnings\s+call|transcript|audio\s+recording|video\s+recording|"
    r"scrutinizer|voting\s+results|postal\s+ballot|notice\s+of\s+agm|notice\s+of\s+egm|"
    r"esop|esos|employee\s+stock\s+option|registered\s+office|clarification\s+on\s+price|"
    r"spurt\s+in\s+volume|movement\s+in\s+price|compliance\s+certificate|investor\s+complaints|"
    r"corporate\s+governance|book\s+closure|record\s+date\s+for\s+interest|interest\s+payment|"
    r"redemption\s+of\s+ncd|debenture|non-convertible|commercial\s+paper|sme|emerge|"
    r"resignation\s+of|appointment\s+of|change\s+in\s+directorate|independent\s+director|"
    r"composition\s+of\s+(?:the\s+)?board|regulation\s+17|regulation\s+18|regulation\s+19|"
    r"regulation\s+20|regulation\s+21|corrigendum\s+to\s+notice|offload|stake\s+sale|pledges?|"
    r"financial\s+results?|quarterly\s+results?|buyback|dividend|bonus\s+issue|stock\s+split"
    r")\b",
    flags=re.IGNORECASE,
)

PDF_NON_BUSINESS_ORDER_PATTERN = re.compile(
    r"\b("
    r"shortfall\s+of\s+independent|composition\s+of\s+(?:the\s+)?board|regulation\s+17\(1\)|"
    r"central\s+goods\s+and\s+services\s+tax|state\s+goods\s+and\s+services\s+tax|integrated\s+goods\s+and\s+services\s+tax|"
    r"goods\s+and\s+services\s+tax\s+act|cgst\s+act|igst\s+act|sgst\s+act|ugst\s+act|gst\s+act|"
    r"gst\s+(?:demand|notice|order|authority|authorities|department|officer|commissioner|audit|penalty|proceedings)|"
    r"form\s+gst\s+drc|drc[- ]?01a?|drc[- ]?07|asmt[- ]?10|gst\s+adjudication|"
    r"under\s+section\s+(?:73|74|122|125|129|130|143\(3\)|147|148|156|270a|271)\b|"
    r"section\s+(?:73|74)\s+of\s+(?:the\s+)?(?:cgst|sgst|igst|gst)|"
    r"input\s+tax\s+credit\s+(?:mismatch|reversal|disallowance|ineligible)|excess\s+itc\s+claimed|"
    r"(?:deputy|assistant|joint|additional|principal|state|central)\s+commissioner\s+of\s+(?:state\s+|central\s+|commercial\s+|goods\s+and\s+services\s+)?(?:tax|gst|customs|central\s+excise)|"
    r"superintendent\s+of\s+(?:central\s+tax|cgst|gst)|commercial\s+tax\s+officer|state\s+tax\s+officer|"
    r"income\s+tax\s+act|income\s+tax\s+department|assessment\s+order\s+(?:under|for)|demand\s+order\s+(?:under|for)|"
    r"demand\s+notice\s+(?:under|from)|penalty\s+under\s+section|imposition\s+of\s+(?:fine|penalty)|levy\s+of\s+(?:fine|penalty)|"
    r"demand\s+of\s+(?:tax|gst|duty|interest\s+and\s+penalty)|tax\s+demand\s+of|"
    r"national\s+company\s+law\s+tribunal|hon'?ble\s+(?:high\s+|supreme\s+)?court|"
    r"adjudicating\s+officer|adjudication\s+order|show\s+cause\s+notice|order[- ]in[- ]original|order[- ]in[- ]appeal|"
    r"action\(?s\)?\s+taken\s+or\s+orders?\s+passed\s+by\s+any\s+(?:regulatory|statutory|enforcement|judicial)|"
    r"sub[- ]?para\s*20\s+of\s+para\s*a|para\s*a\s*\(?20\)?\s+of\s+part\s*a|"
    r"cancellation\s+of\s+(?:the\s+)?order|termination\s+of\s+(?:the\s+)?contract|foreclosure\s+of\s+(?:the\s+)?contract"
    r")\b",
    flags=re.IGNORECASE,
)

PDF_POSITIVE_BUSINESS_ORDER_PATTERN = re.compile(
    r"\b("
    r"work\s+orders?|purchase\s+orders?|supply\s+orders?|service\s+orders?|customer\s+orders?|"
    r"epc\s+(?:order|contract)|turnkey\s+(?:order|contract|project)|o&m\s+contract|"
    r"letter\s+of\s+(?:award|intent|acceptance)|notification\s+of\s+award|\bloa\b|\bloi\b|\bnoa\b|"
    r"l1\s+bidder|lowest\s+bidder|bagged|awarded\s+(?:a|an|the)?\s*(?:new|large|major|domestic|international|epc|supply|service|work)?\s*(?:order|contract|project)|"
    r"receiv(?:ed|ing)\s+(?:a|an|the)?\s*(?:new|large|major|significant|domestic|international|customer|purchase|work|supply|service)?\s*(?:order|contract|loa|loi)|"
    r"receipt\s+of\s+(?:a|an|the)?\s*(?:new|large|major|significant|domestic|international|customer|purchase|work|supply|service)?\s*(?:order|contract|loa|loi)|"
    r"name\s+of\s+the\s+entity\s+awarding\s+the\s+order|broad\s+consideration\s+or\s+size\s+of\s+the\s+order|"
    r"time\s+period\s+by\s+which\s+the\s+order|whether\s+order\(?s\)?\s*/\s*contract\(?s\)?\s+have\s+been\s+awarded|"
    r"scope\s+of\s+work|execution\s+(?:period|timeline)|order\s+book|para\s*b\s*\(?4\)?|sub[- ]?para\s*4\s+of\s+para\s*b"
    r")\b",
    flags=re.IGNORECASE,
)

STRICT_ZERO_AI_BOT_RE = re.compile(
    r"(?:\b(?:ai|a\.i\.|bot|bots|chatbot|chatgpt|openai|gemini|claude|llm|gpt|"
    r"artificial\s+intelligence|machine\s+learning|deep\s+learning|neural\s+network|"
    r"auto[\s-]*generated|auto[\s-]*published|automated|automation|algorithms?|algorithmic|"
    r"robotic|robots?|ai[\s-]*powered|ai[\s-]*driven|language\s+model|scrapers?|scraping|rss\s+feed)\b|"
    r"બોટ|એઆઈ|એ\.આઈ\.|ઓટોમેટેડ|ઓટો-જનરેટેડ|રોબોટિક|રોબોટ|અલ્ગોરિધમ|મશીન\s+દ્વારા|કૃત્રિમ\s+બુદ્ધિ|ચેટજીપીટી|જેમિની|"
    r"बॉट|एआई|ए\.आई\.|ऑटोमेटेड|ऑटो-जेनरेटेड|रोबोटिक|रोबोट|एल्गोरिदम|मशीन\s+द्वारा|कृत्रिम\s+बुद्धिमत्ता|चैटजीपीटी|जेमिनी|"
    r"செயற்கை\s+நுண்ணறிவு|போட்|தானியங்கி|ரோபோ|அல்காரிதம்|"
    r"కృత్రిమ\s+మేధస్సు|బాట్|ఆటోమేటెడ్|రోబోట్|అల్గోరిథం)",
    flags=re.IGNORECASE,
)

BANNED_AI_AND_SEBI_PHRASES = [
    "delve into", "delving into", "tapestry", "in conclusion", "in summary", "game-changer", "game changer",
    "testament to", "a testament", "ever-evolving", "pivotal moment", "plays a pivotal role", "plays a key role",
    "underscore", "underscores", "underscoring", "paramount", "in a significant development",
    "in a major development", "further cementing", "marks a major milestone", "serving as a catalyst",
    "strengthening its market position", "looking ahead,", "going forward,", "moving forward,",
    "moreover,", "furthermore,", "additionally,", "notably,", "crucially,", "ultimately,", "in essence,",
    "it is worth noting", "worth noting", "it is important to note", "it is crucial to note",
    "in this article", "in this report", "let's explore", "let's dive", "poised to benefit",
    "robust growth", "strong fundamentals", "solid track record", "well-positioned", "well positioned",
    "comprehensive overview", "significant traction", "noteworthy", "healthy margins", "stands out as",
    "multifaceted", "holistic", "synergy", "vibrant", "seamless", "boasts", "showcasing", "demonstrating",
    "caters to", "amidst", "leveraging", "harnessing", "fostering", "spearheading", "cautious optimism",
    "buy now", "strong buy", "sell now", "target price", "price target", "stop loss",
    "multibagger", "will surge", "will rally", "guaranteed profit", "should buy", "sure shot",
    "artificial intelligence", "ai-generated", "ai generated", "auto-generated", "automated bot",
    "automated report", "generated by ai", "chatgpt", "gemini ai", "machine generated", "language model",
    "બોટ દ્વારા", "એઆઈ દ્વારા", "ઓટોમેટેડ", "બોટ", "એઆઈ", "ટાર્ગેટ પ્રાઇસ", "શેર વધશે", "મલ્ટીબેગર", "ખરીદી કરો",
    "बॉट द्वारा", "एआई द्वारा", "ऑटोमेटेड", "बॉट", "एआई", "टारगेट प्राइस", "शेयर भागेगा", "मल्टीबैगर", "खरीदारी करें",
    "વધુમાં,", "વધુમાં જણાવીએ તો", "તદુપરાંત", "આ ઉપરાંત,", "નોંધનીય છે કે", "ખાસ નોંધનીય છે કે",
    "ઉલ્લેખનીય છે કે", "એકંદરે,", "એકંદરે જોઈએ તો", "અંતમાં,", "અંતમાં કહીએ તો", "નિષ્કર્ષ રૂપે",
    "આ લેખમાં", "ચાલો જાણીએ", "ચાલો નજર કરીએ", "ગેમ ચેન્જર", "મજબૂત સ્થિતિમાં છે", "સારી સ્થિતિમાં છે",
    "इसके अलावा", "इसके अतिरिक्त", "गौरतलब है कि", "उल्लेखनीय है कि", "यह ध्यान देने योग्य है कि",
    "निष्कर्ष के तौर पर", "संक्षेप में,", "कुल मिलाकर,", "अंत में,", "इस लेख में", "आइए जानते हैं",
    "आइए नजर डालते हैं", "गेम चेंजर", "मजबूत स्थिति में है", "अच्छी स्थिति में है",
    "முடிவாக கூறினால்", "குறிப்பிடத்தக்கது என்னவென்றால்", "இந்த கட்டுரையில்",
    "ముగింపులో", "గమనించదగిన విషయం ఏమిటంటే", "ఈ వ్యాసంలో",
    "(false)", "(true)", "(ખોટું)", "(સાચું)", "(गलत)", "(सही)", "(தவறு)", "(తప్పు)",
]

AUTO_CLEAN_PATTERNS = [
    (r"\bmoreover,\s*", ""),
    (r"\bfurthermore,\s*", ""),
    (r"\badditionally,\s*", ""),
    (r"\bnotably,\s*", ""),
    (r"\bcrucially,\s*", ""),
    (r"\bultimately,\s*", ""),
    (r"\bin essence,\s*", ""),
    (r"\bin conclusion,?\s*", ""),
    (r"\bin summary,?\s*", ""),
    (r"\blooking ahead,?\s*", ""),
    (r"\bgoing forward,?\s*", ""),
    (r"\bmoving forward,?\s*", ""),
    (r"\bit is worth noting that\s*", ""),
    (r"\bit is important to note that\s*", ""),
    (r"\bit is crucial to note that\s*", ""),
    (r"\bunderscores\b", "shows"),
    (r"\bunderscore\b", "show"),
    (r"\bunderscoring\b", "showing"),
    (r"\bparamount\b", "important"),
    (r"\bbolsters\b", "adds to"),
    (r"\breinforces\b", "supports"),
    (r"\bentails\b", "covers"),
    (r"\bamidst\b", "amid"),
    (r"\bshowcasing\b", "showing"),
    (r"\bdemonstrating\b", "showing"),
    (r"\brobust growth\b", "steady growth"),
    (r"\bwell[- ]positioned\b", "placed"),
    (r"\bnoteworthy\b", "clear"),
    (r"\bboasts\b", "has"),
    (r"\bcaters to\b", "serves"),
    (r"\bleveraging\b", "using"),
    (r"\bharnessing\b", "using"),
    (r"\bfostering\b", "building"),
    (r"\bseamless\b", "smooth"),
    (r"\bmultifaceted\b", "varied"),
    (r"\bholistic\b", "complete"),
    (r"\ban\s+(Rs\.?|₹)", r"a \1"),
    (r"\bAn\s+(Rs\.?|₹)", r"A \1"),
    (r"વધુમાં જણાવીએ તો,?\s*", ""),
    (r"ખાસ નોંધનીય છે કે,?\s*", ""),
    (r"નોંધનીય છે કે,?\s*", ""),
    (r"ઉલ્લેખનીય છે કે,?\s*", ""),
    (r"તદુપરાંત,?\s*", ""),
    (r"આ ઉપરાંત,?\s*", ""),
    (r"એકંદરે જોઈએ તો,?\s*", ""),
    (r"અંતમાં કહીએ તો,?\s*", ""),
    (r"ચાલો જાણીએ,?\s*", ""),
    (r"ચાલો નજર કરીએ,?\s*", ""),
    (r"इसके अलावा,?\s*", ""),
    (r"इसके अतिरिक्त,?\s*", ""),
    (r"गौरतलब है कि,?\s*", ""),
    (r"उल्लेखनीय है कि,?\s*", ""),
    (r"यह ध्यान देने योग्य है कि,?\s*", ""),
    (r"निष्कर्ष के तौर पर,?\s*", ""),
    (r"संक्षेप में कहें तो,?\s*", ""),
    (r"कुल मिलाकर देखें तो,?\s*", ""),
    (r"आइए जानते हैं,?\s*", ""),
    (r"आइए नजर डालते हैं,?\s*", ""),
]


def _strip_ai_bot_terms(text):
    """Strips ALL AI/Bot/Automation words across EN/GU/HI/TA/TE so output reads 100% human-written."""
    s = str(text or "")
    if not STRICT_ZERO_AI_BOT_RE.search(s):
        return s
    replacements = [
        (r"\b(?:ai[\s-]*generated|generated\s+by\s+ai|ai[\s-]*written)\b", "editorial"),
        (r"\b(?:ai[\s-]*powered|ai[\s-]*driven)\b", "tech-enabled"),
        (r"\b(?:auto[\s-]*generated|auto[\s-]*published|automated)\s+(?:report|digest|analysis|update|summary|article|post)\b", "market report"),
        (r"\b(?:auto[\s-]*generated|auto[\s-]*published|automated|automation)\b", "systematic"),
        (r"\b(?:artificial\s+intelligence|machine\s+learning|deep\s+learning|neural\s+network|language\s+model|chatgpt|openai|gemini|claude|llm|gpt|chatbot)\b", "digital software"),
        (r"\b(?:algorithmic|algorithms?|robotic|robots?)\b", "structured"),
        (r"\b(?:scrapers?|scraping|rss\s+feed)\b", "exchange filing"),
        (r"\b(?:bot|bots|ai|a\.i\.)\b", "digital"),
        (r"(?:બોટ\s+દ્વારા|એઆઈ\s+દ્વારા|એ\.આઈ\.\s+દ્વારા|મશીન\s+દ્વારા)", "સત્તાવાર ડેટા પરથી"),
        (r"(?:ઓટોમેટેડ|ઓટો-જનરેટેડ)\s+વિશ્લેષણ", "વિશ્લેષણ"),
        (r"(?:ઓટોમેટેડ|ઓટો-જનરેટેડ)", "સંપાદકીય"),
        (r"(?:બોટ|એઆઈ|એ\.આઈ\.|રોબોટિક|રોબોટ|અલ્ગોરિધમ|કૃત્રિમ\s+બુદ્ધિ|ચેટજીપીટી|જેમિની)", "ડિજિટલ ટેક્નોલોજી"),
        (r"(?:बॉट\s+द्वारा|एआई\s+द्वारा|ए\.आई\.\s+द्वारा|मशीन\s+द्वारा)", "आधिकारिक डेटा से"),
        (r"(?:ऑटोमेटेड|ऑटो-जेनरेटेड)\s+विश्लेषण", "विश्लेषण"),
        (r"(?:ऑटोमेटेड|ऑटो-जेनरेटेड)", "संपादकीय"),
        (r"(?:बॉट|एआई|ए\.आई\.|रोबोटिक|रोबोट|एल्गोरिदम|कृत्रिम\s+बुद्धिमत्ता|चैटजीपीटी|जेमिनी)", "डिजिटल तकनीक"),
        (r"(?:செயற்கை\s+நுண்ணறிவு|போட்|தானியங்கி|ரோபோ|அல்காரிதம்)", "டிஜிட்டல் தொழில்நுட்பம்"),
        (r"(?:కృత్రిమ\s+మేధస్సు|బాట్|ఆటోమేటెడ్|రోబోట్|అల్గోరిథం)", "డిజిటల్ టెక్నాలజీ"),
    ]
    for pat, rep in replacements:
        s = re.sub(pat, rep, s, flags=re.IGNORECASE)
    return re.sub(r"[ \t]{2,}", " ", s).strip()

GENERIC_BOT_FAQ_RE = re.compile(
    r"("
    r"આ\s+માહિતી\s+ક્યાંથી|માહિતી\s+ક્યાંથી\s+લેવામાં|આજે\s+જાહેર\s+થયેલા\s+કુલ\s+ઓર્ડર|"
    r"આજે\s+કઈ\s+કંપનીને\s+સૌથી\s+મોટો\s+ઓર્ડર|આજે\s+કોને\s+કેટલો\s+ઓર્ડર|"
    r"यह\s+जानकारी\s+कहां\s+से|यह\s+जानकारी\s+कहाँ\s+से|आज\s+घोषित\s+कुल\s+ऑर्डर|"
    r"आज\s+किस\s+कंपनी\s+को\s+सबसे\s+बड़ा\s+ऑर्डर|आज\s+कुल\s+कितने\s+ऑर्डर|"
    r"where\s+(?:is|was)\s+this\s+(?:data|information|news)\s+(?:sourced|taken|from)|"
    r"official\s+filing\s+sources?|total\s+(?:value\s+of\s+)?orders\s+announced\s+today|"
    r"which\s+company\s+(?:won|received|bagged)\s+the\s+(?:biggest|largest)\s+order\s+today|"
    r"இந்த\s+தகவல்\s+எங்கிருந்து|ఈ\s+సమాచారం\s+ఎక్కడి\s+నుండి"
    r")",
    flags=re.I,
)

VAGUE_FIELD_RE = re.compile(
    r"^(?:-|—|–|n/?a|na|nil|none|null|undisclosed|not\s+disclosed|not\s+specified|not\s+mentioned|"
    r"not\s+available|confidential|commercial\s+confidence|as\s+per\s+(?:the\s+)?(?:awo|loa|loi|noa|contract|agreement|po|order|work\s+order|terms)|"
    r"જાહેર\s+નથી|અજ્ઞાત|अघोषित|उल्लेख\s+नहीं)$",
    flags=re.I,
)


def normalize_display_field(val):
    s = " ".join(str(val or "").split()).strip()
    if not s or VAGUE_FIELD_RE.match(s):
        return "-"
    return s


HUMAN_DIGEST_MANDATE = """
STRICT 100% HUMAN-WRITTEN NEWSPAPER DIGEST RULES (ZERO AI / ZERO BOT FEEL):
- Write like a real senior Indian business journalist (Mint / Economic Times / Divya Bhaskar / Gujarat Samachar / Dainik Bhaskar) filing a crisp, factual "Daily Order Wins Brief" at the newsdesk.
- SHORT, CRISP & TO THE POINT ("ટૂંકી હકીકત"): No long textbook essays, no filler paragraphs, no corporate PR fluff. Give the exact ₹ order value, client name, what the company will build/supply, and execution timeline directly.
- NEVER write robotic labels like "Undisclosed" / "જાહેર નથી" / "अघोषित" — if order value or timeline is not disclosed, simply use "-" in metadata and explain the actual work/contract naturally in prose.
- COMPANY-SPECIFIC REAL INVESTOR FAQs ONLY: Write FAQs that a real investor actually types on Google about specific companies (e.g. "Bondada Engineering Limited ને કેટલા કરોડનો ઓર્ડર મળ્યો?", "Panacea Biotec Limited ને કોની પાસેથી અને કેટલા કરોડનો નવો ઓર્ડર મળ્યો?"). NEVER write generic bot FAQs like "આ માહિતી ક્યાંથી લેવામાં આવી છે?", "આજે કુલ કેટલા ઓર્ડર મળ્યા?", or "Where is this data sourced from?".
- ZERO AI PHRASES: Strictly ban "delve", "robust", "pivotal", "bolsters", "reinforces", "moreover", "furthermore", "additionally", "notably", "in conclusion", "looking ahead", "in this article", "વધુમાં,", "તદુપરાંત", "નોંધનીય છે કે", "એકંદરે,", "અંતમાં,", "આ લેખમાં", "ચાલો જાણીએ", "इसके अलावा", "गौरतलब है कि", "निष्कर्ष के तौर पर", "कुल मिलाकर".
- ZERO SEBI VIOLATIONS: Never write buy/sell tips, price targets, stop-loss, or stock price predictions.
- ZERO HALLUCINATED NUMBERS: Use ONLY the exact ₹ values, client names, and timelines provided in the verified orders JSON below. Keep digits in English numerals (0-9).
- At most 1 em-dash ("—") in the entire text. Use everyday spoken-newspaper phrasing.
""".strip()


# ================= GEMINI RATE LIMITER =================
class GeminiRateLimiter:
    def __init__(self, max_per_minute=14, max_per_day=499, state_file=".gemini_quota_state.json"):
        self.max_per_minute = max_per_minute
        self.max_per_day = max_per_day
        self.state_file = state_file
        self.minute_timestamps = deque()
        self.state = self._load_state()

    def _today_str(self):
        return datetime.now(IST_TZ).strftime("%Y-%m-%d")

    def _load_state(self):
        today = self._today_str()
        if os.path.exists(self.state_file):
            try:
                with open(self.state_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if data.get("date") == today:
                    return {"date": today, "count": int(data.get("count", 0))}
            except Exception:
                pass
        return {"date": today, "count": 0}

    def _save_state(self):
        try:
            with open(self.state_file, "w", encoding="utf-8") as f:
                json.dump(self.state, f)
        except Exception:
            pass

    def remaining_today(self):
        if self.state.get("date") != self._today_str():
            self.state = {"date": self._today_str(), "count": 0}
            self._save_state()
        return max(0, self.max_per_day - int(self.state.get("count", 0)))

    def can_call(self, min_needed=1):
        return self.remaining_today() >= min_needed

    def wait_and_record(self):
        if not self.can_call(1):
            return False
        now = time.monotonic()
        while self.minute_timestamps and (now - self.minute_timestamps[0]) >= 60.0:
            self.minute_timestamps.popleft()
        if len(self.minute_timestamps) >= self.max_per_minute:
            sleep_for = 60.0 - (now - self.minute_timestamps[0]) + 0.3
            if sleep_for > 0:
                print(f"   ⏳ Gemini rate limit ({self.max_per_minute}/min). Sleeping {sleep_for:.1f}s...")
                time.sleep(sleep_for)
        self.minute_timestamps.append(time.monotonic())
        self.state["count"] = int(self.state.get("count", 0)) + 1
        self._save_state()
        return True


GEMINI_LIMITER = GeminiRateLimiter(GEMINI_MAX_PER_MINUTE, GEMINI_MAX_PER_DAY, GEMINI_STATE_FILE)


class DailyGeminiQuotaExhausted(RuntimeError):
    pass


# ================= CORE HELPERS =================
def get_ist_now():
    return datetime.now(IST_TZ)


def strip_html(html_str):
    return " ".join(re.sub(r"<[^>]+>", " ", str(html_str or "")).split())


def clean_short_company_name(name, max_len=28):
    """Trims company name cleanly on word boundaries without ever cutting a word in half (e.g. 'Li')."""
    s = " ".join(str(name or "").split()).strip()
    if len(s) <= max_len:
        return s
    no_suffix = re.sub(r"\b(?:private\s+limited|pvt\.?\s*ltd\.?|limited|ltd\.?)\b\.?$", "", s, flags=re.I).strip(" ,.-")
    if no_suffix and len(no_suffix) <= max_len:
        return no_suffix
    cand = no_suffix or s
    if len(cand) <= max_len:
        return cand
    cut = cand[:max_len].rsplit(" ", 1)[0].strip(" ,.-")
    return cut if len(cut) >= 4 else cand[:max_len].strip()


def enforce_english_digits(obj):
    if isinstance(obj, str):
        return obj.translate(INDIC_DIGIT_TRANS)
    if isinstance(obj, list):
        return [enforce_english_digits(x) for x in obj]
    if isinstance(obj, dict):
        return {k: enforce_english_digits(v) for k, v in obj.items()}
    return obj


def format_cr_localized(val_cr, lang_code="en", decimals=2):
    """Formats ₹ Cr value cleanly in the target native language (NO English 'Cr' leak in HI/GU/TA/TE!)."""
    try:
        v = float(val_cr or 0)
    except Exception:
        v = 0.0
    if v <= 0:
        return "-"
    unit = LANG_UI.get(lang_code, LANG_UI["en"]).get("cr_unit", "Cr")
    if decimals == 0:
        return f"₹{v:,.0f} {unit}"
    return f"₹{v:,.2f} {unit}"


def localize_timeline(tl_str, lang_code="en"):
    """Deterministically converts English timeline units ('36 months', '2 years', '90 days') into native script."""
    s = normalize_display_field(tl_str)
    if s == "-" or lang_code == "en":
        return s
    unit_maps = {
        "gu": [
            (r"\b(\d+(?:\.\d+)?)\s*months?\b", r"\1 મહિના"),
            (r"\b(\d+(?:\.\d+)?)\s*years?\b", r"\1 વર્ષ"),
            (r"\b(\d+(?:\.\d+)?)\s*days?\b", r"\1 દિવસ"),
            (r"\b(\d+(?:\.\d+)?)\s*weeks?\b", r"\1 અઠવાડિયા"),
            (r"\bwithin\b", "અંદર"),
        ],
        "hi": [
            (r"\b(\d+(?:\.\d+)?)\s*months?\b", r"\1 महीने"),
            (r"\b(\d+(?:\.\d+)?)\s*years?\b", r"\1 साल"),
            (r"\b(\d+(?:\.\d+)?)\s*days?\b", r"\1 दिन"),
            (r"\b(\d+(?:\.\d+)?)\s*weeks?\b", r"\1 सप्ताह"),
            (r"\bwithin\b", "के भीतर"),
        ],
        "ta": [
            (r"\b(\d+(?:\.\d+)?)\s*months?\b", r"\1 மாதங்கள்"),
            (r"\b(\d+(?:\.\d+)?)\s*years?\b", r"\1 ஆண்டுகள்"),
            (r"\b(\d+(?:\.\d+)?)\s*days?\b", r"\1 நாட்கள்"),
            (r"\b(\d+(?:\.\d+)?)\s*weeks?\b", r"\1 வாரங்கள்"),
        ],
        "te": [
            (r"\b(\d+(?:\.\d+)?)\s*months?\b", r"\1 నెలలు"),
            (r"\b(\d+(?:\.\d+)?)\s*years?\b", r"\1 సంవత్సరాలు"),
            (r"\b(\d+(?:\.\d+)?)\s*days?\b", r"\1 రోజులు"),
            (r"\b(\d+(?:\.\d+)?)\s*weeks?\b", r"\1 వారాలు"),
        ],
    }
    for pat, rep in unit_maps.get(lang_code, []):
        s = re.sub(pat, rep, s, flags=re.IGNORECASE)
    return s.strip()


KNOWN_UPPER_ACRONYMS = (
    "BHEL", "HAL", "BEL", "NTPC", "ONGC", "RVNL", "IRCTC", "IRFC", "NHPC", "NBCC",
    "HUDCO", "IOCL", "BPCL", "HPCL", "GAIL", "SAIL", "CIL", "PFC", "REC", "SBI",
    "HDFC", "ICICI", "TCS", "HCL", "OPGCL", "PGCIL", "BSNL", "MTNL", "DRDO", "ISRO",
    "SEBI", "RBI", "NSE", "BSE", "NCLT", "USFDA", "EPC", "PSU", "BESS", "HVDC", "GIS",
)
_ACRONYM_FIX_RES = [(re.compile(rf"\b{acr}\b", flags=re.IGNORECASE), acr) for acr in KNOWN_UPPER_ACRONYMS]


def fix_currency_and_acronyms(text, lang_hint=""):
    s = str(text or "")
    s = re.sub(r"\b(?:Rs\.?|INR)\s*(?=\d)", "₹", s, flags=re.IGNORECASE)
    s = re.sub(r"₹\s+(?=\d)", "₹", s)
    for rx, acr in _ACRONYM_FIX_RES:
        s = rx.sub(acr, s)
    return s


def format_order_value_for_lang(order, lang_code="en"):
    """
    Formats the verified order amount accurately in the target language, supporting both exact
    amounts and disclosed ranges (e.g., ₹100–150 Cr) plus explicit JV Share vs JV Total labels.
    """
    ui = LANG_UI.get(lang_code, LANG_UI["en"])
    unit = ui.get("cr_unit", "Cr")
    val_cr = float(order.get("order_value_cr") or 0)
    is_jv = bool(order.get("is_jv_or_consortium"))
    share_pct = order.get("company_share_pct")
    jv_total_cr = float(order.get("total_project_value_cr") or 0)
    range_raw = normalize_display_field(order.get("order_value_range_text"))

    if range_raw != "-" and re.search(r"\d+\s*(?:-|–|to)\s*\d+", range_raw, flags=re.I):
        m_r = re.search(r"([0-9,]+(?:\.[0-9]+)?)\s*(?:-|–|to)\s*([0-9,]+(?:\.[0-9]+)?)", range_raw, flags=re.I)
        if m_r:
            base_r = f"₹{m_r.group(1)}–{m_r.group(2)} {unit}"
            if is_jv:
                return f"{base_r} ({ui['jv_total_tag']})"
            return base_r

    if val_cr <= 0 and jv_total_cr <= 0:
        return "-"
    if is_jv:
        if share_pct is not None and 0 < float(share_pct) < 100 and val_cr > 0:
            pct_s = f"{float(share_pct):g}%"
            return f"{format_cr_localized(val_cr, lang_code)} ({pct_s} JV)"
        disp_v = jv_total_cr if jv_total_cr > 0 else val_cr
        return f"{format_cr_localized(disp_v, lang_code)} ({ui['jv_total_tag']})"
    return format_cr_localized(val_cr, lang_code)


def clean_human_text(obj, lang_hint=""):
    if isinstance(obj, str):
        s = _strip_ai_bot_terms(obj.translate(INDIC_DIGIT_TRANS))
        s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
        s = fix_currency_and_acronyms(s, lang_hint=lang_hint)
        if s.count("—") > 1:
            parts = s.split("—")
            s = parts[0] + "—" + " - ".join(parts[1:])
        for pat, rep in AUTO_CLEAN_PATTERNS:
            s = re.sub(pat, rep, s, flags=re.IGNORECASE)
        if lang_hint == "hi" or re.search(r"[\u0900-\u097F]", s):
            s = re.sub(r"(\d[\d,\.]*)\s*(?:Cr\.?|crores?)\b", r"\1 करोड़", s, flags=re.IGNORECASE)
            s = re.sub(r"\b(\d+(?:\.\d+)?)\s*months?\b", r"\1 महीने", s, flags=re.IGNORECASE)
            s = re.sub(r"\b(\d+(?:\.\d+)?)\s*years?\b", r"\1 साल", s, flags=re.IGNORECASE)
            s = re.sub(r"\b(\d+(?:\.\d+)?)\s*days?\b", r"\1 दिन", s, flags=re.IGNORECASE)
            # Clean awkward Hindi transliterations of standard corporate acronyms
            s = re.sub(r"(?<!\S)जेवी(?!\S)", "जॉइंट वेंचर (JV)", s)
            s = re.sub(r"(?<!\S)ईपीसी(?!\S)", "EPC", s)
            s = re.sub(r"(?<!\S)एलओए(?!\S)", "LoA", s)
            s = re.sub(r"(?<!\S)एलओआई(?!\S)", "LoI", s)
            s = re.sub(r"(?<!\S)ओएंडएम(?!\S)", "O&M", s)
            s = s.replace("अशोक बिल्डकॉन", "अशोका बिल्डकॉन")
        if lang_hint == "gu" or re.search(r"[\u0A80-\u0AFF]", s):
            s = re.sub(r"(\d[\d,\.]*)\s*(?:Cr\.?|crores?)\b", r"\1 કરોડ", s, flags=re.IGNORECASE)
            s = re.sub(r"\b(\d+(?:\.\d+)?)\s*months?\b", r"\1 મહિના", s, flags=re.IGNORECASE)
            s = re.sub(r"\b(\d+(?:\.\d+)?)\s*years?\b", r"\1 વર્ષ", s, flags=re.IGNORECASE)
            s = re.sub(r"\b(\d+(?:\.\d+)?)\s*days?\b", r"\1 દિવસ", s, flags=re.IGNORECASE)
            s = re.sub(r"(?<!\S)જેવી(?!\S)", "જોઇન્ટ વેન્ચર (JV)", s)
            s = re.sub(r"(?<!\S)ઈપીસી(?!\S)", "EPC", s)
            s = re.sub(r"(?<!\S)એલઓએ(?!\S)", "LoA", s)
        if lang_hint == "ta" or re.search(r"[\u0B80-\u0BFF]", s):
            s = re.sub(r"(\d[\d,\.]*)\s*(?:Cr\.?|crores?)\b", r"\1 கோடி", s, flags=re.IGNORECASE)
            s = re.sub(r"\b(\d+(?:\.\d+)?)\s*months?\b", r"\1 மாதங்கள்", s, flags=re.IGNORECASE)
        if lang_hint == "te" or re.search(r"[\u0C00-\u0C7F]", s):
            s = re.sub(r"(\d[\d,\.]*)\s*(?:Cr\.?|crores?)\b", r"\1 కోట్లు", s, flags=re.IGNORECASE)
            s = re.sub(r"\b(\d+(?:\.\d+)?)\s*months?\b", r"\1 నెలలు", s, flags=re.IGNORECASE)
        return s.strip()
    if isinstance(obj, list):
        return [clean_human_text(x, lang_hint=lang_hint) for x in obj]
    if isinstance(obj, dict):
        return {k: clean_human_text(v, lang_hint=lang_hint) for k, v in obj.items()}
    return obj


def load_history():
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return {"keys": data, "titles": []}
                data.setdefault("keys", [])
                data.setdefault("titles", [])
                data.setdefault("standalone_uids", [])
                return data
        except Exception:
            pass
    return {"keys": [], "titles": [], "standalone_uids": []}


def save_history(history_dict):
    history_dict["keys"] = history_dict["keys"][-1500:]
    history_dict["titles"] = history_dict["titles"][-500:]
    history_dict["standalone_uids"] = history_dict.get("standalone_uids", [])[-600:]
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history_dict, f, ensure_ascii=False, indent=2)


def get_daily_digest_slug(now_ist=None):
    """Fixed ONCE-PER-DAY focus slug: today-share-order-DD-MM-YYYY (e.g. today-share-order-30-12-2026)."""
    dt = now_ist or get_ist_now()
    return f"today-share-order-{dt.strftime('%d-%m-%Y')}"


def get_daily_order_slug_for_lang(lang_code, now_ist=None):
    """LOCKED permanent daily order digest slug per language — generated ONCE per day, NEVER changes!"""
    dt = now_ist or get_ist_now()
    return f"today-share-order-{dt.strftime('%d-%m-%Y')}"


def _slugify_company_name(name, max_words=3):
    s = re.sub(r"\b(?:private\s+limited|pvt\.?\s*ltd\.?|limited|ltd\.?|india)\b", " ", str(name or ""), flags=re.I)
    toks = [w for w in re.sub(r"[^a-z0-9]+", " ", s.lower()).split() if len(w) >= 2]
    return "-".join(toks[:max_words]).strip("-")


def rank_top_orders_for_seo(orders):
    """
    Ranks today's unique companies for Slug, Title, Thumbnail & FAQs:
      1) Large Cap orders first (sorted by highest order_value_cr, then market_cap_cr)
      2) Remaining orders sorted by highest order_value_cr, then market_cap_cr
    Returns (lead_order, ranked_unique_orders).
    """
    valid = [o for o in (orders or []) if isinstance(o, dict) and o.get("company_name")]
    if not valid:
        return None, []

    def _is_large(o):
        return str(o.get("cap_category") or "").strip().lower() == "large cap" or float(o.get("market_cap_cr") or 0) >= 20000.0

    best_by_co = {}
    for o in valid:
        ck = re.sub(r"[^a-z0-9]+", "", _slugify_company_name(o.get("company_name"), max_words=3))
        if not ck:
            ck = str(o.get("id") or "")
        prev = best_by_co.get(ck)
        if prev is None or float(o.get("order_value_cr") or 0) > float(prev.get("order_value_cr") or 0):
            best_by_co[ck] = o

    unique_orders = list(best_by_co.values())
    large_caps = sorted(
        [o for o in unique_orders if _is_large(o)],
        key=lambda x: (float(x.get("order_value_cr") or 0), float(x.get("market_cap_cr") or 0)),
        reverse=True,
    )
    by_val = sorted(
        unique_orders,
        key=lambda x: (float(x.get("order_value_cr") or 0), float(x.get("market_cap_cr") or 0)),
        reverse=True,
    )

    ranked = []
    seen_ids = set()
    for o in large_caps + by_val:
        oid = str(o.get("id") or o.get("company_name"))
        if oid not in seen_ids:
            seen_ids.add(oid)
            ranked.append(o)
    lead = ranked[0] if ranked else None
    return lead, ranked


def build_dynamic_order_digest_slug(orders, now_ist=None):
    """
    Builds a crisp, human SEO slug based on today's Large Cap winner OR biggest order winner!
    Examples:
      - Bondada Engineering ₹5,600.99 Cr (no Large Cap) -> bondada-engineering-5601-cr-order-wins-24-dec-2026
      - Large Cap L&T + Bondada biggest -> larsen-toubro-bondada-engineering-order-wins-24-dec-2026
      - Single Large Cap RVNL ₹850 Cr -> rvnl-850-cr-order-win-24-dec-2026
    """
    dt = now_ist or get_ist_now()
    date_part = dt.strftime("%d-%b-%Y").lower()
    lead, ranked = rank_top_orders_for_seo(orders)
    if not lead:
        return get_daily_digest_slug(dt)

    lead_slug = _slugify_company_name(lead.get("company_name") or lead.get("short_company_name"), max_words=2)
    if not lead_slug:
        return get_daily_digest_slug(dt)

    lead_val = float(lead.get("order_value_cr") or 0)
    biggest_overall = max(ranked, key=lambda x: float(x.get("order_value_cr") or 0))
    word_order = "order-wins" if len(orders or []) > 1 else "order-win"

    if biggest_overall is not lead and float(biggest_overall.get("order_value_cr") or 0) > lead_val:
        big_slug = _slugify_company_name(biggest_overall.get("company_name") or biggest_overall.get("short_company_name"), max_words=2)
        if big_slug and big_slug != lead_slug:
            cand = f"{lead_slug}-{big_slug}-{word_order}-{date_part}"
            cand = re.sub(r"-{2,}", "-", cand).strip("-")
            if len(cand) <= 68:
                return cand

    if lead_val >= 1.0:
        val_tag = f"{int(round(lead_val))}-cr"
        cand = f"{lead_slug}-{val_tag}-{word_order}-{date_part}"
    else:
        cand = f"{lead_slug}-{word_order}-{date_part}"
    cand = re.sub(r"-{2,}", "-", cand).strip("-")
    return cand[:68].rstrip("-")


def load_daily_digest_state(existing_orders=None):
    """
    આજની તારીખ માટેનું દૈનિક ઓર્ડર સ્ટેટ લોડ કરે છે.
    જો GitHub Actions રનર ફ્રેશ હોય અને લોકલ ફાઈલ ન હોય, તો orders/data.json માંથી આજના ઓર્ડર
    આપમેળે રીસ્ટોર કરી લે છે જેથી સવારના ઓર્ડર ક્યારેય ગાયબ ન થાય!
    """
    now_ist = get_ist_now()
    today_str = now_ist.strftime("%Y-%m-%d")
    slug = get_daily_digest_slug(now_ist)
    state = {
        "date": today_str,
        "slug": slug,
        "prev_slugs": [],
        "layout_ver": 1,
        "orders": [],
        "published_langs": [],
        "last_published_count": 0,
        "thumb_url": "",
    }
    if os.path.exists(DAILY_DIGEST_STATE_FILE):
        try:
            with open(DAILY_DIGEST_STATE_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict) and saved.get("date") == today_str:
                state.update(saved)
        except Exception:
            pass

    # Auto-hydrate from live orders/data.json if any order from today is missing in local cache
    known_ids = {str(o.get("id") or "") for o in state["orders"]}
    known_filings = {str(o.get("filing_url") or "").strip().lower() for o in state["orders"] if o.get("filing_url")}
    for eo in (existing_orders or []):
        if not isinstance(eo, dict):
            continue
        if str(eo.get("iso_date") or "")[:10] != today_str:
            continue
        oid = str(eo.get("id") or "")
        f_url = str(eo.get("filing_url") or "").strip().lower()
        if (oid and oid in known_ids) or (f_url and f_url in known_filings):
            continue
        mcap_cr = float(eo.get("market_cap_cr") or 0)
        val_cr = float(eo.get("order_value_cr") or 0)
        ratio_pct = round((val_cr / mcap_cr) * 100.0, 2) if (val_cr > 0 and mcap_cr > 0) else None
        state["orders"].append({
            "id": oid or f"ord_{hashlib.md5(f_url.encode()).hexdigest()[:10]}",
            "company_name": str(eo.get("company_name") or "").strip(),
            "short_company_name": clean_short_company_name(eo.get("company_name") or ""),
            "order_value_cr": val_cr,
            "order_value_display": (f"₹{val_cr:,.2f} Cr" if val_cr > 0 else "-"),
            "client_name": normalize_display_field(eo.get("client_name")),
            "execution_timeline": normalize_display_field(eo.get("execution_timeline")),
            "order_nature": str(eo.get("order_nature") or "Domestic"),
            "scope_summary": str(eo.get("scope_summary") or ""),
            "cap_category": str(eo.get("cap_category") or "Listed"),
            "market_cap_cr": mcap_cr,
            "cmp": float(eo.get("cmp") or 0),
            "debt_to_equity": eo.get("debt_to_equity"),
            "is_debt_free": bool(eo.get("is_debt_free", False)),
            "ratio_pct": ratio_pct,
            "source": "NSE/BSE Filing",
            "filing_url": str(eo.get("filing_url") or ""),
            "iso_date": str(eo.get("iso_date") or now_ist.isoformat(timespec="seconds")),
            "verified": bool(eo.get("verified", True)),
        })
        if oid:
            known_ids.add(oid)
        if f_url:
            known_filings.add(f_url)

    for _ord in state["orders"]:
        if isinstance(_ord, dict) and _ord.get("company_name"):
            _ord["short_company_name"] = clean_short_company_name(_ord.get("short_company_name") or _ord["company_name"])
            _vc = float(_ord.get("order_value_cr") or 0)
            _mc = float(_ord.get("market_cap_cr") or 0)
            _is_jv_c = bool(_ord.get("is_jv_or_consortium")) or bool(JV_CONSORTIUM_RE.search(str(_ord.get("scope_summary") or "")))
            _ord["is_jv_or_consortium"] = _is_jv_c
            if _is_jv_c and not _ord.get("company_share_pct") and not _ord.get("company_share_value_cr"):
                _ord["jv_share_undisclosed"] = True
                _ord["total_project_value_cr"] = float(_ord.get("total_project_value_cr") or _vc)
                _ord["ratio_pct"] = None
            elif _vc > 0 and _mc > 0:
                _ord["ratio_pct"] = round((_vc / _mc) * 100.0, 2)
            _ord["order_value_display"] = format_order_value_for_lang(_ord, "en")
            _ord["client_name"] = normalize_display_field(_ord.get("client_name"))
            _ord["execution_timeline"] = normalize_display_field(_ord.get("execution_timeline"))
    # Keep hydrated orders newest-first if loaded fresh without local state file
    if not os.path.exists(DAILY_DIGEST_STATE_FILE) and len(state["orders"]) > 1:
        state["orders"].sort(key=lambda x: str(x.get("iso_date") or ""), reverse=True)
    # LOCK today's daily digest slug permanently (today-share-order-DD-MM-YYYY) — NEVER changes mid-day!
    state["slug"] = slug
    state["hi_slug"] = get_daily_order_slug_for_lang("hi", now_ist)
    state.setdefault("standalone_published", [])
    return state


def save_daily_digest_state(state):
    try:
        with open(DAILY_DIGEST_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception as exc:
        print(f"   ⚠️ Daily digest state save warning: {exc}")


def _parse_exchange_dt(pub_str):
    clean_pub = re.sub(r"\bIST\b", "+0530", str(pub_str or "").strip())
    if not clean_pub:
        return None
    dt = date_parser.parse(clean_pub, dayfirst=not bool(re.match(r"^\d{4}-\d{2}-\d{2}", clean_pub)))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST_TZ)
    return dt.astimezone(IST_TZ)


def is_today_ist(entry):
    pub_str = entry.get("published") or entry.get("updated") or ""
    if not pub_str:
        return False
    try:
        dt = _parse_exchange_dt(pub_str)
        return dt is not None and dt.date() == get_ist_now().date()
    except Exception:
        return False


def get_entry_dt(entry):
    pub_str = entry.get("published") or entry.get("updated") or ""
    try:
        dt = _parse_exchange_dt(pub_str)
        if dt is not None:
            return dt
    except Exception:
        pass
    return get_ist_now()


def extract_company_prefix_from_title(title):
    part = re.split(r"\s[-–—:|]\s", title, maxsplit=1)[0].strip()
    return re.sub(r"\(.*?\)", "", part).strip()[:60]


def extract_scrip_code_from_text(text, link=""):
    m_url = re.search(r"Scripcode=(\d{6})\b", str(link or ""), flags=re.I)
    if m_url:
        return m_url.group(1)
    m_txt = re.search(
        r"(?:bse\s*)?(?:scrip|security|stock)\s*(?:code|id|no\.?)?\s*[:\-–]?\s*(\d{6})\b",
        str(text or "")[:3500],
        flags=re.I,
    )
    return m_txt.group(1) if m_txt else ""


def is_order_win_filing(title, summary, subcat=""):
    text = f"{title} {summary} {subcat}"
    if NON_ORDER_EXCLUDE_PATTERN.search(text):
        return False
    sub_low = str(subcat or "").lower()
    if "award of order" in sub_low or "receipt of order" in sub_low:
        return True
    return bool(ORDER_WIN_PATTERN.search(text))


def verify_pdf_is_genuine_business_order(doc_text):
    full_txt = str(doc_text or "").strip()
    if len(full_txt) < 120:
        return False, "PDF/XBRL text too short or unreadable"
    sanitized_txt = re.sub(
        r"\b(?:excluding|exclusive\s+of|including|inclusive\s+of|plus|net\s+of|applicable|with|without)\s+gst\b|"
        r"\bgst\s*(?:@|at|\d+%|extra|as\s+applicable)\b",
        " ",
        full_txt,
        flags=re.IGNORECASE,
    )
    m_bad = PDF_NON_BUSINESS_ORDER_PATTERN.search(sanitized_txt)
    if m_bad:
        return False, f"GST / Tax / Court / Penalty Notice detected ('{m_bad.group(0)}')"
    if re.search(r"\b(gst|goods\s+and\s+services\s+tax|income\s+tax|customs\s+duty|central\s+excise)\b", sanitized_txt, flags=re.I) and re.search(
        r"\b(demand\s+notice|show\s+cause|penalty\s+of|interest\s+and\s+penalty|tax\s+liability|assessment\s+year|order\s+passed\s+by|tax\s+authority|disallowance|rectification\s+order)\b",
        sanitized_txt,
        flags=re.I,
    ):
        return False, "GST / Tax Demand or Penalty Notice confirmed inside PDF"
    pos_hits = PDF_POSITIVE_BUSINESS_ORDER_PATTERN.findall(full_txt)
    if not pos_hits:
        return False, "No verified business order / contract / LoA evidence in PDF"
    return True, f"Verified Business Order PDF ({pos_hits[0]})"


def _extract_core_company_words(cname):
    stop = {
        "limited", "ltd", "india", "ind", "private", "pvt", "the", "of", "and",
        "corporation", "corp", "company", "co", "engineers", "industries",
        "enterprises", "infrastructure", "infrastructures",
    }
    generic_only = {
        "power", "energy", "solar", "infra", "projects", "transmission",
        "steel", "pharma", "chemicals", "motors", "finance", "capital",
        "solutions", "systems", "technologies", "tech", "logistics", "rail",
    }
    comp_clean = re.sub(r"[^a-z0-9\s]", " ", str(cname or "").lower()).strip()
    words = [w for w in comp_clean.split() if w not in stop and len(w) >= 2]
    selected = words[:2]
    if len(selected) == 1 and selected[0] in generic_only:
        return []
    return selected


def _matches_company_words(text, comp_words):
    if not comp_words or not text:
        return False
    norm_text = re.sub(r"[^a-z0-9\s]", " ", str(text).lower())
    return all(re.search(rf"\b{re.escape(w)}\b", norm_text) for w in comp_words)


def is_filing_url_already_tracked(link, existing_orders, today_orders=None):
    norm_link = str(link or "").strip().rstrip("/").lower()
    if not norm_link:
        return False
    for o in list(existing_orders or []) + list(today_orders or []):
        if isinstance(o, dict) and str(o.get("filing_url") or "").strip().rstrip("/").lower() == norm_link:
            return True
    return False


def is_same_order_posted_recently(company_names, order_val_cr, existing_orders, today_orders=None, days_back=30):
    if not order_val_cr or order_val_cr <= 0:
        return False
    cutoff = get_ist_now() - timedelta(days=days_back)
    comp_word_sets = [ws for ws in (_extract_core_company_words(c) for c in company_names if c) if ws]
    if not comp_word_sets:
        return False
    for o in list(existing_orders or []) + list(today_orders or []):
        if not isinstance(o, dict):
            continue
        iso_raw = str(o.get("iso_date") or "").strip()
        if iso_raw:
            try:
                odt = datetime.fromisoformat(iso_raw)
                if odt.tzinfo is None:
                    odt = odt.replace(tzinfo=IST_TZ)
                if odt < cutoff:
                    continue
            except Exception:
                pass
        o_comp = str(o.get("company_name") or "").lower()
        if any(_matches_company_words(o_comp, ws) for ws in comp_word_sets):
            try:
                o_val = float(o.get("order_value_cr") or 0)
            except Exception:
                o_val = 0.0
            if o_val > 0 and abs(o_val - order_val_cr) <= max(1.0, order_val_cr * 0.02):
                return True
    return False


def fetch_existing_orders_data():
    try:
        url = f"{SITE_BASE_URL}/orders/data.json?v={int(time.time())}"
        r = requests.get(url, headers=HEADERS, timeout=12)
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, list):
                return data
    except Exception as e:
        print(f"   ℹ️ Could not load orders/data.json: {e}")
    return []


def double_verify_order_value_cr(raw_val_cr, doc_text):
    """
    STRICT DETERMINISTIC PYTHON NUMBER VERIFIER:
      - Protects against Lakh-vs-Crore (100x), Million-vs-Crore (10x), and Raw-INR-vs-Crore mistakes.
      - Confirms the extracted number actually exists inside the official NSE/BSE PDF text!
      - Never accepts an unverified/hallucinated value blindly.
    """
    v = 0.0
    try:
        if raw_val_cr is not None and str(raw_val_cr).strip() != "":
            cleaned = re.sub(r"[^0-9.]", "", str(raw_val_cr))
            v = round(float(cleaned), 2) if cleaned else 0.0
    except Exception:
        v = 0.0
    if v <= 0:
        return 0.0, False
    doc_clean = str(doc_text or "").replace(",", "")
    val_core = f"{v:.2f}".rstrip("0").rstrip(".")
    val_int = str(int(round(v)))

    # 1. 100x Lakh vs Crore protection
    lakh_pat = re.compile(rf"(?:rs\.?|₹|inr)?\s*(?:{re.escape(val_core)}|{re.escape(val_int)})(?:\.\d+)?\s*(?:lakh|lakhs|lac|lacs)\b", flags=re.I)
    cr_pat = re.compile(rf"(?:rs\.?|₹|inr)?\s*(?:{re.escape(val_core)}|{re.escape(val_int)})(?:\.\d+)?\s*(?:cr\.?|crore|crores)\b", flags=re.I)
    mil_pat = re.compile(rf"(?:rs\.?|₹|inr)\s*(?:{re.escape(val_core)}|{re.escape(val_int)})(?:\.\d+)?\s*(?:million|mn)\b", flags=re.I)
    if lakh_pat.search(doc_clean) and not cr_pat.search(doc_clean):
        v = round(v / 100.0, 2)
    elif mil_pat.search(doc_clean) and not cr_pat.search(doc_clean):
        v = round(v / 10.0, 2)

    # 2. Verify numeric presence in official PDF (in Cr, Lakhs, Millions, or Raw INR)
    cands = {
        f"{v:.2f}".rstrip("0").rstrip("."),
        f"{v:.1f}".rstrip("0").rstrip("."),
        str(int(round(v))),
        str(int(v)),
    }
    for mult in (10.0, 100.0, 10000000.0):
        mv = v * mult
        if mv >= 10:
            cands.add(str(int(round(mv))))
            cands.add(f"{mv:.2f}".rstrip("0").rstrip("."))
    # For USD/EUR export orders converted to INR Cr, check if USD/EUR symbol is explicitly in doc_text
    has_fx = bool(re.search(r"\b(?:usd|us\$|\$|eur|euro|€|gbp|£)\s*[0-9]+", doc_clean, flags=re.I))
    in_doc = any(re.search(rf"(?<!\d){re.escape(c)}(?!\d)", doc_clean) for c in cands if len(c) >= 2)
    if not in_doc and has_fx and v > 0:
        in_doc = True
    return v, bool(in_doc)


JV_CONSORTIUM_RE = re.compile(
    r"\b(?:joint\s+venture|jv\b|consortium|lead\s+partner|lead\s+member|jv\s+partner|spv\s+with)\b",
    flags=re.IGNORECASE,
)


def extract_jv_share_pct_from_text(doc_text):
    """Deterministically extracts the listed company's exact JV / Consortium percentage share if explicitly printed."""
    txt = " ".join(str(doc_text or "").split())
    if not txt:
        return None
    patterns = [
        r"(?:company['’]?s|our|applicant['’]?s|lead\s+member['’]?s|lead\s+partner['’]?s)\s+(?:share|stake|equity\s+share|participating\s+interest|portion)\s*(?:in\s+(?:the\s+)?(?:jv|joint\s+venture|consortium|project))?\s*(?:is|of|at|:)?\s*(\d{1,2}(?:\.\d{1,2})?)\s*%",
        r"(?:share|stake|participating\s+interest)\s+of\s+(?:the\s+)?company\s*(?:in\s+(?:the\s+)?(?:jv|joint\s+venture|consortium))?\s*(?:is|at|:)?\s*(\d{1,2}(?:\.\d{1,2})?)\s*%",
        r"(\d{1,2}(?:\.\d{1,2})?)\s*%\s*(?:share|stake|equity|interest)\s+(?:in\s+(?:the\s+)?(?:jv|joint\s+venture|consortium))",
        r"(?:jv|joint\s+venture|consortium)\s+(?:with|holding|having)\s+(\d{1,2}(?:\.\d{1,2})?)\s*%\s*(?:share|stake|equity)",
    ]
    for pat in patterns:
        m = re.search(pat, txt, flags=re.IGNORECASE)
        if m:
            try:
                pct = round(float(m.group(1)), 2)
                if 1.0 <= pct < 100.0:
                    return pct
            except Exception:
                continue
    return None


def resolve_jv_and_order_math(extracted, doc_text, title, mcap_cr):
    """
    100% DETERMINISTIC PYTHON MATH FOR ORDER VALUE, JV SHARE & ORDER / MCAP %:
      - NEVER calculates a misleading Order/MCap % on 100% JV value when the company's JV share is undisclosed!
      - If JV share % or company's own share ₹ Cr is verified in the PDF, computes exact company share & Order/MCap %.
      - If an extracted ₹ figure cannot be verified in the PDF (`is_verified=False`), rejects the hallucinated figure (0.0).
    """
    blob = f"{title or ''} {extracted.get('scope_summary') or ''} {doc_text[:6000]}"
    is_jv = bool(extracted.get("is_jv_or_consortium")) or bool(JV_CONSORTIUM_RE.search(blob))

    raw_total = extracted.get("total_project_value_cr") or extracted.get("order_value_cr")
    total_cr, total_ver = double_verify_order_value_cr(raw_total, doc_text)
    if total_cr > 0 and not total_ver:
        print(f"   ⚠️ Numeric Guard: ₹{total_cr} Cr NOT verified inside official PDF text — withholding unverified figure.")
        total_cr = 0.0

    raw_co_share = extracted.get("company_share_value_cr")
    co_share_cr, co_share_ver = double_verify_order_value_cr(raw_co_share, doc_text)
    if co_share_cr > 0 and not co_share_ver:
        co_share_cr = 0.0

    share_pct = None
    try:
        sp_raw = extracted.get("company_share_pct")
        if sp_raw is not None and str(sp_raw).strip() not in ("", "-", "null", "None"):
            spf = round(float(re.sub(r"[^0-9.]", "", str(sp_raw))), 2)
            if 1.0 <= spf < 100.0:
                # Confirm the percentage actually appears in the PDF text
                sp_s = f"{spf:g}"
                if re.search(rf"(?<!\d){re.escape(sp_s)}\s*%", str(doc_text or "")):
                    share_pct = spf
    except Exception:
        share_pct = None
    if is_jv and share_pct is None:
        share_pct = extract_jv_share_pct_from_text(doc_text)

    if is_jv:
        # Derive company share deterministically in Python when share % and total JV value are both verified
        if co_share_cr <= 0 and total_cr > 0 and share_pct is not None:
            co_share_cr = round((total_cr * share_pct) / 100.0, 2)
            co_share_ver = True
        elif total_cr > 0 and co_share_cr > 0 and share_pct is None and co_share_cr < total_cr:
            share_pct = round((co_share_cr / total_cr) * 100.0, 2)

        # Sanity: company share can never exceed total project value
        if total_cr > 0 and co_share_cr > total_cr:
            co_share_cr = 0.0
            share_pct = None

        if co_share_cr > 0:
            effective_cr = co_share_cr
            ratio_pct = round((co_share_cr / mcap_cr) * 100.0, 2) if (mcap_cr and mcap_cr > 0) else None
            jv_share_undisclosed = False
            is_verified = bool(co_share_ver or total_ver)
        else:
            # JV share NOT disclosed in PDF -> keep total JV value clearly tagged, DO NOT compute fake Order/MCap %!
            effective_cr = total_cr
            ratio_pct = None
            jv_share_undisclosed = True
            is_verified = bool(total_ver)
    else:
        effective_cr = total_cr
        ratio_pct = round((total_cr / mcap_cr) * 100.0, 2) if (total_cr > 0 and mcap_cr and mcap_cr > 0) else None
        jv_share_undisclosed = False
        is_verified = bool(total_ver)

    return {
        "order_value_cr": effective_cr,
        "total_project_value_cr": total_cr,
        "is_jv_or_consortium": is_jv,
        "company_share_pct": share_pct,
        "company_share_value_cr": co_share_cr if co_share_cr > 0 else None,
        "jv_share_undisclosed": jv_share_undisclosed,
        "ratio_pct": ratio_pct,
        "verified": is_verified,
    }


# ================= OFFICIAL EXCHANGE & DOCUMENT FETCHERS =================
def get_official_referer(url):
    low = url.lower()
    if "nseindia.com" in low:
        return "https://www.nseindia.com/"
    if "bseindia.com" in low:
        return "https://www.bseindia.com/"
    return None


def get_nse_session():
    global _NSE_SESSION
    if _NSE_SESSION is None:
        s = requests.Session()
        s.headers.update(HEADERS)
        try:
            s.get("https://www.nseindia.com/", timeout=12)
        except Exception:
            pass
        _NSE_SESSION = s
    return _NSE_SESSION


def resolve_official_ip_doh(hostname):
    for ep in (
        f"https://dns.google/resolve?name={hostname}&type=A",
        f"https://cloudflare-dns.com/dns-query?name={hostname}&type=A",
    ):
        try:
            r = requests.get(ep, headers={"Accept": "application/dns-json"}, timeout=8)
            if r.status_code == 200:
                for ans in r.json().get("Answer", []):
                    if ans.get("type") == 1 and ans.get("data"):
                        return ans["data"]
        except Exception:
            continue
    return None


def fetch_official_url_bytes(url, referer=None):
    req_headers = dict(HEADERS)
    ref = referer or get_official_referer(url)
    if ref:
        req_headers["Referer"] = ref
    if "bseindia.com" in url.lower():
        req_headers["Origin"] = "https://www.bseindia.com"
    try:
        resp = (get_nse_session().get if "nseindia.com" in url.lower() else requests.get)(url, headers=req_headers, timeout=18)
        if resp.status_code == 200 and resp.content:
            return resp.content, resp.headers.get("Content-Type", "")
    except Exception:
        pass
    parsed_u = urllib.parse.urlparse(url)
    host = parsed_u.hostname
    if not host:
        return None, ""
    port = parsed_u.port or (443 if parsed_u.scheme == "https" else 80)
    ip = resolve_official_ip_doh(host)
    if not ip:
        return None, ""
    try:
        cmd = ["curl", "-sL", "--max-time", "20", "--resolve", f"{host}:{port}:{ip}", "-A", HEADERS["User-Agent"]]
        if ref:
            cmd.extend(["-e", ref])
        cmd.append(url)
        res = subprocess.run(cmd, capture_output=True, timeout=25)
        if res.returncode == 0 and res.stdout:
            return res.stdout, ""
    except Exception:
        pass
    return None, ""


def fetch_bse_api_fallback_entries():
    entries, seen_links = [], set()
    today_ymd = get_ist_now().strftime("%Y%m%d")
    bse_headers = dict(HEADERS)
    bse_headers.update({"Referer": "https://www.bseindia.com/", "Origin": "https://www.bseindia.com", "Accept": "application/json, text/plain, */*"})
    for page_no in range(1, 10):
        api_url = (
            f"https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
            f"?pageno={page_no}&strCat=-1&strPrevDate={today_ymd}&strScrip=&strSearch=P&strToDate={today_ymd}&strType=C&subcategory=-1"
        )
        try:
            r = requests.get(api_url, headers=bse_headers, timeout=15)
            if r.status_code != 200:
                break
            rows = (r.json() or {}).get("Table", [])
            if not rows:
                break
            for item in rows:
                comp = str(item.get("SLONGNAME") or "").strip()
                newssub = str(item.get("NEWSSUB") or "").strip()
                headline = str(item.get("HEADLINE") or "").strip()
                more_txt = str(item.get("MORE") or "").strip()
                subcat = str(item.get("SUBCATNAME") or item.get("CATEGORYNAME") or "").strip()
                attach = str(item.get("ATTACHMENTNAME") or "").strip()
                news_id = str(item.get("NEWSID") or "").strip()
                scrip_cd = str(item.get("SCRIP_CD") or "").strip()
                dt_str = str(item.get("NEWS_DT") or item.get("DT_TM") or "").strip()
                subj = newssub or headline
                if not comp or not subj:
                    continue
                if attach:
                    doc_url = f"https://www.bseindia.com/xml-data/corpfiling/AttachLive/{attach}"
                elif news_id and scrip_cd:
                    doc_url = f"https://www.bseindia.com/Msource/90D/CorpXbrlGen.aspx?Bsenewid={news_id}&Scripcode={scrip_cd}"
                else:
                    continue
                if doc_url in seen_links:
                    continue
                seen_links.add(doc_url)
                clean_title = subj if subj.lower().startswith(comp.lower()) else f"{comp} - {subj}"
                sum_parts = []
                for part in (headline, more_txt, subcat):
                    p_clean = " ".join(part.split()).strip()
                    if p_clean and p_clean.lower() not in [x.lower() for x in sum_parts]:
                        sum_parts.append(p_clean)
                entries.append({
                    "title": clean_title,
                    "link": doc_url,
                    "summary": " | ".join(sum_parts) if sum_parts else subj,
                    "subcat": subcat,
                    "published": dt_str or get_ist_now().isoformat(),
                    "scrip_code": scrip_cd,
                })
        except Exception as e:
            print(f"   ℹ️ BSE API warning (page {page_no}): {e}")
            break
    if entries:
        print(f"   ✅ BSE API loaded {len(entries)} today's corporate filings.")
    return entries


def fetch_nse_api_fallback_entries():
    entries, seen_links = [], set()
    today_dmy = get_ist_now().strftime("%d-%m-%Y")
    api_url = f"https://www.nseindia.com/api/corporate-announcements?index=equities&from_date={today_dmy}&to_date={today_dmy}"
    try:
        hdrs = dict(HEADERS)
        hdrs.update({"Referer": "https://www.nseindia.com/companies-listing/corporate-filings-announcements", "Accept": "application/json, text/plain, */*"})
        r = get_nse_session().get(api_url, headers=hdrs, timeout=15)
        if r.status_code == 200 and r.content:
            rows = r.json()
            if isinstance(rows, list):
                for item in rows[:250]:
                    if not isinstance(item, dict):
                        continue
                    comp = str(item.get("sm_name") or item.get("symbol") or "").strip()
                    desc = str(item.get("desc") or "").strip()
                    attch_txt = str(item.get("attchmntText") or "").strip()
                    doc_url = str(item.get("attchmntFile") or "").strip()
                    dt_str = str(item.get("an_dt") or item.get("sort_date") or "").strip()
                    if not comp or not doc_url.startswith("http") or doc_url in seen_links:
                        continue
                    seen_links.add(doc_url)
                    entries.append({
                        "title": f"{comp} - {desc}" if desc else comp,
                        "link": doc_url,
                        "summary": f"{desc} | {attch_txt}".strip(" |") if attch_txt else desc,
                        "subcat": desc,
                        "published": dt_str or get_ist_now().isoformat(),
                        "scrip_code": "",
                    })
    except Exception as e:
        print(f"   ℹ️ NSE API warning: {e}")
    if entries:
        print(f"   ✅ NSE API loaded {len(entries)} today's corporate filings.")
    return entries


def fetch_official_feed(feed_info):
    name = feed_info["name"]
    collected, seen_links = [], set()
    api_rows = fetch_bse_api_fallback_entries() if "BSE" in name else fetch_nse_api_fallback_entries()
    for e in api_rows:
        lnk = str(e.get("link", "")).strip()
        if lnk and lnk not in seen_links:
            seen_links.add(lnk)
            collected.append(e)
    for url in feed_info["urls"]:
        content, _ = fetch_official_url_bytes(url)
        if content:
            parsed = feedparser.parse(content)
            for e in (parsed.entries or []):
                lnk = str(e.get("link", "")).strip()
                if lnk and lnk not in seen_links:
                    seen_links.add(lnk)
                    collected.append(e)
    return collected


# ================= SCREENER FUNDAMENTAL LOOKUP =================
def classify_market_cap(mcap_cr):
    if mcap_cr is None:
        return "UNKNOWN"
    if mcap_cr >= 20000:
        return "Large Cap"
    if mcap_cr >= 5000:
        return "Mid Cap"
    if mcap_cr >= SMALL_CAP_CONFIRMED_CR:
        return "Small Cap"
    if mcap_cr >= MIN_MARKET_CAP_CR:
        return "Listed"
    return "Micro Cap"


def _parse_screener_top_ratios(html_text):
    ratios = {}
    ul_match = re.search(r'<ul[^>]*id=["\']top-ratios["\'][^>]*>(.*?)</ul>', html_text, flags=re.I | re.S)
    if not ul_match:
        return ratios
    for li in re.findall(r"<li\b[^>]*>(.*?)</li>", ul_match.group(1), flags=re.I | re.S):
        name_m = re.search(r'<span[^>]*class=["\'][^"\']*\bname\b[^"\']*["\'][^>]*>(.*?)</span>', li, flags=re.I | re.S)
        if not name_m:
            continue
        label = " ".join(strip_html(name_m.group(1)).lower().split())
        nums = re.findall(r'<span[^>]*class=["\'][^"\']*\bnumber\b[^"\']*["\'][^>]*>\s*([-0-9,\.]+)\s*</span>', li, flags=re.I | re.S)
        parsed_nums = []
        for n in nums:
            try:
                parsed_nums.append(float(n.replace(",", "")))
            except Exception:
                pass
        if parsed_nums:
            ratios[label] = parsed_nums
    return ratios


def _company_names_match(query_name, candidate_name):
    legal_stop = {"limited", "ltd", "private", "pvt", "the", "of", "and", "co", "company", "corp", "corporation", "india", "ind"}
    def toks(s):
        return [w for w in re.sub(r"[^a-z0-9\s]", " ", str(s or "").lower()).split() if w not in legal_stop and len(w) >= 2]
    qm, cm = toks(query_name), toks(candidate_name)
    if not qm or not cm:
        return False
    matched = sum(1 for qw in qm if any(qw == cw or (min(len(qw), len(cw)) >= 4 and (cw.startswith(qw) or qw.startswith(cw))) for cw in cm))
    if matched and (len(qm) == 1 or (matched / len(qm)) >= 0.6):
        return True
    return difflib.SequenceMatcher(None, "".join(qm), "".join(cm)).ratio() >= 0.80


def get_market_cap_info(company_query, scrip_code=""):
    clean_q = re.sub(r"\b(limited|ltd|india|private|pvt)\b", "", str(company_query or ""), flags=re.I)
    clean_q = " ".join(re.sub(r"[^A-Za-z0-9\s&]", " ", clean_q).split()).strip()
    scrip_code = re.sub(r"\D", "", str(scrip_code or "")).strip()
    empty = {"found": False, "mcap_cr": None, "cmp": None, "debt_to_equity": None, "is_debt_free": False, "category": "UNKNOWN", "screener_name": ""}
    if len(clean_q) < 2 and len(scrip_code) != 6:
        return dict(empty)
    cache_key = f"{scrip_code}|{clean_q.lower()}"
    if cache_key in MARKET_CAP_CACHE:
        return MARKET_CAP_CACHE[cache_key]
    res = dict(empty)
    try:
        comp_url_path, comp_name = "", clean_q
        if len(scrip_code) == 6:
            r = requests.get(f"https://www.screener.in/api/company/search/?q={scrip_code}", headers=HEADERS, timeout=10)
            if r.status_code == 200 and isinstance(r.json(), list) and r.json():
                comp_url_path = r.json()[0].get("url", "")
                comp_name = r.json()[0].get("name", clean_q)
            if not comp_url_path:
                comp_url_path = f"/company/{scrip_code}/"
        if not comp_url_path and len(clean_q) >= 3:
            r = requests.get(f"https://www.screener.in/api/company/search/?q={urllib.parse.quote(clean_q)}", headers=HEADERS, timeout=10)
            if r.status_code == 200 and isinstance(r.json(), list):
                for item in r.json()[:6]:
                    if item.get("url") and _company_names_match(company_query, item.get("name", "")):
                        comp_url_path = item["url"]
                        comp_name = item.get("name", clean_q)
                        break
        if comp_url_path:
            page_url = comp_url_path if comp_url_path.startswith("http") else f"https://www.screener.in{comp_url_path}"
            pr = requests.get(page_url, headers=HEADERS, timeout=12)
            if pr.status_code == 200:
                txt = pr.text
                h1_m = re.search(r"<h1[^>]*>(.*?)</h1>", txt, flags=re.I | re.S)
                if h1_m and strip_html(h1_m.group(1)):
                    comp_name = strip_html(h1_m.group(1)).strip()
                if len(scrip_code) != 6 and not _company_names_match(company_query, comp_name):
                    MARKET_CAP_CACHE[cache_key] = res
                    return res
                ratios = _parse_screener_top_ratios(txt)
                mcap_val = (ratios.get("market cap") or [None])[0]
                if mcap_val and mcap_val > 0:
                    cmp_val = (ratios.get("current price") or [None])[0]
                    debt_eq = (ratios.get("debt to equity") or [None])[0]
                    res = {
                        "found": True,
                        "mcap_cr": mcap_val,
                        "cmp": cmp_val,
                        "debt_to_equity": debt_eq,
                        "is_debt_free": bool(debt_eq is not None and debt_eq <= 0.15),
                        "category": classify_market_cap(mcap_val),
                        "screener_name": comp_name,
                    }
    except Exception as e:
        print(f"   ⚠️ Screener lookup skipped for '{clean_q}': {e}")
    MARKET_CAP_CACHE[cache_key] = res
    return res


# ================= GEMINI CALLERS & PDF/XBRL EXTRACTION =================
def get_gemini_keys():
    raw_keys = [
        os.environ.get("GEMINI_API_KEY_1", ""),
        os.environ.get("GEMINI_API_KEY_2", ""),
        os.environ.get("GEMINI_API_KEY", ""),
        os.environ.get("GEMINI_API_KEYS", ""),
    ]
    keys = []
    for rk in raw_keys:
        for k in re.split(r"[\s,;]+", rk):
            if len(k.strip()) > 10 and k.strip() not in keys:
                keys.append(k.strip())
    if not keys:
        raise ValueError("No GEMINI_API_KEY found in environment secrets.")
    return keys


def parse_json_safely(raw_text):
    if not raw_text:
        return None
    txt = re.sub(r"^```json\s*|\s*```$", "", str(raw_text).strip(), flags=re.I).strip()
    m = re.search(r"\{.*\}", txt, flags=re.DOTALL)
    cand = m.group(0) if m else txt
    for strict_mode in (True, False):
        try:
            return json.loads(cand, strict=strict_mode)
        except Exception:
            pass
    try:
        return json.loads(re.sub(r",\s*([}\]])", r"\1", cand), strict=False)
    except Exception:
        return None


def call_gemini_parsed_json(prompt, temperature=0.3, models=None, max_attempts=3, label="JSON"):
    if not GEMINI_LIMITER.wait_and_record():
        raise DailyGeminiQuotaExhausted(f"Daily Gemini limit ({GEMINI_MAX_PER_DAY}/day) reached.")
    keys = get_gemini_keys()
    model_list = models or WRITE_MODELS
    last_err = None
    for attempt in range(1, max_attempts + 1):
        for model_name in model_list:
            for key in keys:
                try:
                    client = genai.Client(api_key=key)
                    resp = client.models.generate_content(
                        model=model_name,
                        contents=prompt,
                        config=types.GenerateContentConfig(response_mime_type="application/json", temperature=temperature),
                    )
                    parsed = parse_json_safely((resp.text or "").strip())
                    if isinstance(parsed, dict):
                        return parsed
                except Exception as exc:
                    last_err = exc
                    time.sleep(1.5)
        print(f"   ⚠️ [{label}] Retry {attempt}/{max_attempts}...")
    raise RuntimeError(f"[{label}] Gemini JSON failed: {last_err}")


def ocr_scanned_pdf_with_gemini(pdf_bytes):
    if not pdf_bytes or len(pdf_bytes) > 6 * 1024 * 1024 or not GEMINI_LIMITER.wait_and_record():
        return ""
    for key in get_gemini_keys():
        try:
            client = genai.Client(api_key=key)
            resp = client.models.generate_content(
                model=ACTIVE_MODEL,
                contents=[
                    types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
                    "Extract exact text, BSE scrip code, NSE symbol, order values (INR/USD/EUR), awarding client, domestic/international nature, scope of work, execution timeline, and related-party status cleanly.",
                ],
                config=types.GenerateContentConfig(temperature=0.1),
            )
            txt = (resp.text or "").strip()
            if len(txt) > 100:
                return txt[:18000]
        except Exception:
            continue
    return ""


def _clean_filing_boilerplate(text):
    """Strips noisy corporate letterhead/address lines while keeping ALL Annexure-A & SEBI Reg 30 details crisp."""
    s = str(text or "")
    s = re.sub(r"\bCIN\s*[:\-]?\s*[A-Z0-9]{15,25}\b", " ", s, flags=re.I)
    s = re.sub(r"(?:Regd\.?|Registered|Corporate|Head)\s+Office\s*[:\-][^\n]{0,220}", " ", s, flags=re.I)
    s = re.sub(r"(?:Phiroze\s+Jeejeebhoy\s+Towers|Dalal\s+Street|Exchange\s+Plaza|Bandra[- ]Kurla\s+Complex)[^\n]{0,140}", " ", s, flags=re.I)
    s = re.sub(r"\b(?:Tel|Fax|Email|Website|E-mail)\s*[:\-][^\n|]{0,95}", " ", s, flags=re.I)
    cleaned_lines = []
    for ln in s.splitlines():
        ln_c = re.sub(r"[ \t]{2,}", " ", ln).strip()
        if ln_c:
            cleaned_lines.append(ln_c)
    return "\n".join(cleaned_lines)


def _read_pdf_bytes(pdf_bytes):
    """
    HIGH-CLARITY PDF READER:
      1) Uses pdfplumber (if installed) to extract BOTH structured Annexure-A tables (`Key | Value`)
         AND layout-clean text across up to 12 pages so NO order value/range/client/timeline is missed!
      2) Falls back cleanly to pypdf across up to 12 pages.
      3) Automatically runs Gemini Vision OCR if the PDF is scanned/image-only.
    """
    parts = []
    try:
        import pdfplumber
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            for pg_i, page in enumerate(pdf.pages[:12], 1):
                pg_txt = (page.extract_text(layout=False) or "").strip()
                tbl_lines = []
                try:
                    for tbl in (page.extract_tables() or []):
                        for row in (tbl or []):
                            cells = [" ".join(str(c or "").split()).strip() for c in row]
                            cells = [c for c in cells if c]
                            if len(cells) >= 2:
                                tbl_lines.append(" | ".join(cells))
                except Exception:
                    pass
                block = []
                if pg_txt:
                    block.append(pg_txt)
                if tbl_lines:
                    block.append("[ANNEXURE / TABLE DATA]\n" + "\n".join(tbl_lines))
                if block:
                    parts.append(f"--- Page {pg_i} ---\n" + "\n".join(block))
    except Exception:
        pass

    full_txt = _clean_filing_boilerplate("\n\n".join(parts)) if parts else ""

    if len(full_txt) < 180:
        try:
            reader = PdfReader(io.BytesIO(pdf_bytes))
            pypdf_pages = []
            for pg_i, p in enumerate(reader.pages[:12], 1):
                t = (p.extract_text() or "").strip()
                if t:
                    pypdf_pages.append(f"--- Page {pg_i} ---\n{t}")
            alt_txt = _clean_filing_boilerplate("\n\n".join(pypdf_pages))
            if len(alt_txt) > len(full_txt):
                full_txt = alt_txt
        except Exception:
            pass

    if len(full_txt) >= 160:
        return full_txt[:18000]
    ocr_txt = ocr_scanned_pdf_with_gemini(pdf_bytes)
    return (ocr_txt or full_txt)[:18000]


def _extract_html_tables_structured(raw_html):
    rows_out = []
    for tbl_m in re.findall(r"<table\b[^>]*>(.*?)</table>", str(raw_html or ""), flags=re.I | re.S):
        for tr_m in re.findall(r"<tr\b[^>]*>(.*?)</tr>", tbl_m, flags=re.I | re.S):
            cells = [" ".join(html.unescape(re.sub(r"<[^>]+>", " ", c)).split()).strip()
                     for c in re.findall(r"<t[hd]\b[^>]*>(.*?)</t[hd]>", tr_m, flags=re.I | re.S)]
            cells = [c for c in cells if c]
            if len(cells) >= 2:
                rows_out.append(" | ".join(cells[:6]))
    return rows_out


def _read_xbrl_xml_bytes(xml_bytes):
    """
    DEEP XBRL / XML READER:
      - Reads unitRef, decimals, and scale attributes to avoid Lakh/Crore/INR confusion.
      - Decodes HTML tables embedded inside XBRL TextBlock nodes cleanly.
      - Auto-annotates raw INR values >= 1 Crore (`= ₹X.XX Cr`).
    """
    ignore = {"identifier", "scheme", "instant", "startdate", "enddate", "measure", "explicitmember", "typedmember", "context", "unit", "schemaref"}
    lines = []
    try:
        root = ET.fromstring(xml_bytes)
        unit_map = {}
        for u_el in root.iter():
            if u_el.tag.split("}")[-1].lower() == "unit":
                uid = u_el.attrib.get("id", "")
                m_txt = " ".join((ch.text or "").strip() for ch in u_el.iter() if ch.tag.split("}")[-1].lower() == "measure").strip()
                if uid and m_txt:
                    unit_map[uid] = m_txt

        for elem in root.iter():
            val = (elem.text or "").strip()
            tag_local = elem.tag.split("}")[-1].strip()
            if not val or tag_local.lower() in ignore:
                continue
            raw_unesc = html.unescape(val)
            if "<table" in raw_unesc.lower():
                t_rows = _extract_html_tables_structured(raw_unesc)
                if t_rows:
                    label = re.sub(r"(?<!^)(?=[A-Z])", " ", tag_local)
                    lines.append(f"{label} [TABLE]: " + " ; ".join(t_rows[:25]))
                    continue
            val_clean = " ".join(re.sub(r"<[^>]+>", " ", raw_unesc).split()).strip()
            if not val_clean:
                continue
            label = re.sub(r"(?<!^)(?=[A-Z])", " ", tag_local)
            u_ref = elem.attrib.get("unitRef", "")
            u_desc = unit_map.get(u_ref, u_ref)
            disp = val_clean
            if re.fullmatch(r"-?\d+(?:\.\d+)?", val_clean) and not re.search(r"(code|scrip|cin|isin|pin|phone|year|date|number|no|serial)", tag_local, flags=re.I):
                try:
                    nf = float(val_clean)
                    scale_attr = elem.attrib.get("scale")
                    nf_scaled = nf * (10 ** int(scale_attr)) if (scale_attr and re.fullmatch(r"-?\d+", str(scale_attr).strip())) else nf
                    if abs(nf_scaled) >= 10000000 and ("inr" in u_desc.lower() or not u_desc):
                        disp = f"{val_clean} (= ₹{nf_scaled / 10000000.0:,.2f} Cr)"
                    elif "lakh" in tag_local.lower() and abs(nf) >= 1:
                        disp = f"{val_clean} Lakhs (= ₹{nf / 100.0:,.2f} Cr)"
                    elif u_desc and "inr" in u_desc.lower():
                        disp = f"{val_clean} ({u_desc})"
                except Exception:
                    pass
            ln = f"{label}: {disp}"
            if ln not in lines:
                lines.append(ln)
        return _clean_filing_boilerplate("\n".join(lines))[:18000]
    except Exception:
        return ""


def _read_bse_xbrl_html_bytes(html_bytes):
    """Structured BSE CorpXbrlGen.aspx & HTML filing reader (preserves Regulation 30 table pairs)."""
    try:
        raw_html = html_bytes.decode("utf-8", errors="ignore")
        tbl_rows = _extract_html_tables_structured(raw_html)
        cleaned = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", raw_html, flags=re.I | re.S)
        cleaned = re.sub(r"</(tr|p|div|li|br|h[1-6])>", "\n", cleaned, flags=re.I)
        cleaned = re.sub(r"</td>\s*<td[^>]*>", ": ", cleaned, flags=re.I)
        cleaned = html.unescape(re.sub(r"<[^>]+>", " ", cleaned))
        lines = [" ".join(ln.split()) for ln in cleaned.splitlines() if len(" ".join(ln.split())) > 2]
        out = []
        if tbl_rows:
            out.append("[STRUCTURED FILING TABLE]\n" + "\n".join(tbl_rows[:45]))
        if lines:
            out.append("[FULL TEXT]\n" + "\n".join(lines))
        return _clean_filing_boilerplate("\n\n".join(out))[:18000]
    except Exception:
        return ""


def extract_filing_document_text(link):
    if not link:
        return ""
    referer = get_official_referer(link)
    content, content_type = fetch_official_url_bytes(link, referer=referer)
    if (not content or (link.lower().endswith(".pdf") and content[:4] != b"%PDF")) and "/AttachLive/" in link:
        alt_c, alt_ct = fetch_official_url_bytes(link.replace("/AttachLive/", "/AttachHis/"), referer=referer)
        if alt_c and (alt_c[:4] == b"%PDF" or not content):
            content, content_type = alt_c, alt_ct
    if not content:
        return ""
    ct, low_link = (content_type or "").lower(), link.lower()
    try:
        if content[:2] == b"PK" or low_link.endswith(".zip") or "zip" in ct:
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                parts = [_read_pdf_bytes(zf.read(n)) for n in zf.namelist() if n.lower().endswith(".pdf")][:2]
                if not any(parts):
                    parts = [_read_xbrl_xml_bytes(zf.read(n)) for n in zf.namelist() if n.lower().endswith(".xml")][:2]
                return "\n".join(p for p in parts if p)[:18000]
        if content[:4] == b"%PDF" or ("pdf" in ct and not content.lstrip()[:15].lower().startswith((b"<!doctype", b"<html", b"<?xml"))):
            return _read_pdf_bytes(content)
        stripped = content.lstrip()
        if low_link.endswith(".xml") or "xml" in ct or stripped.startswith(b"<?xml") or stripped.startswith(b"<xbrli:"):
            return _read_xbrl_xml_bytes(content)
        if ".aspx" in low_link or "html" in ct or stripped[:15].lower().startswith((b"<!doctype", b"<html")):
            return _read_bse_xbrl_html_bytes(content)
    except Exception:
        pass
    return ""


# ================= STEP 1: SCREEN & EXTRACT SINGLE ORDER FACTS =================
def screen_and_extract_order_facts(source, title, summary, doc_text, screener_info):
    today_ist_str = get_ist_now().strftime("%d %b %Y")
    prompt = f"""
You are the Strict Order-Desk Editor of Market Munafa.
Inspect this official exchange filing and extract 100% VERIFIED facts ONLY if it is a genuine NEW BUSINESS ORDER / CONTRACT / LoA / L1 WIN for a company with Market Cap >= ₹480 Cr.

TODAY'S DATE (IST): {today_ist_str}
SOURCE: {source}
TITLE: {title}
SUMMARY: {summary}
SCREENER DATA: {json.dumps(screener_info)}
OFFICIAL FILING TEXT:
{doc_text[:13500]}

STRICT RULES:
1. REJECT GST/Income Tax/Customs/Court/NCLT/SEBI orders, penalties, cancellations, results, dividends, MoUs without contract award, Micro Cap (< ₹480 Cr), or repeat filings older than 2 days.
2. REJECT thin filings where BOTH Order Value AND Client/Scope are undisclosed.
3. DOUBLE-CHECK UNITS (ZERO MATH ERRORS): 100 Lakhs = 1 Crore (e.g., ₹450 Lakhs = 4.50 in `order_value_cr`, NEVER 450); ₹10 Million = 1 Crore. If undisclosed, set to 0.
4. JOINT VENTURE (JV) / CONSORTIUM CHECK (CRITICAL!):
   - If the contract is awarded to a Joint Venture (JV) or Consortium, set `is_jv_or_consortium`: true.
   - Put the FULL project value in `total_project_value_cr`.
   - Put the listed company's EXACT percentage share in `company_share_pct` (ONLY if explicitly printed in the PDF, else `null` — NEVER guess!) and the company's own ₹ Cr portion in `company_share_value_cr` (ONLY if stated or derivable from an explicitly printed share %, else 0.0).
   - If it is NOT a JV/Consortium, set `is_jv_or_consortium`: false, `company_share_pct`: null, `company_share_value_cr`: 0.0, and put the exact order value in `order_value_cr` and `total_project_value_cr`.
5. Write `scope_summary` as 1-2 crisp, plain-English factual sentences (what the company will actually build/supply, client, JV status if any, and timeline — zero AI/bot fluff).

Return ONLY valid JSON:
{{
  "document_type": "BUSINESS_ORDER or GST_TAX_NOTICE or LEGAL_REGULATORY_ORDER or OTHER",
  "is_order_win": true or false,
  "has_concrete_details": true or false,
  "reject_reason": "Short reason if false, else empty",
  "company_name": "Official English Company Name",
  "short_company_name": "Clean short display name (max 22 chars)",
  "cap_category": "Large Cap or Mid Cap or Small Cap or Listed or Micro Cap",
  "order_value_cr": 0.0,
  "total_project_value_cr": 0.0,
  "is_jv_or_consortium": false,
  "company_share_pct": null,
  "company_share_value_cr": 0.0,
  "order_value_range_text": "Exact range if filing states a range like '₹100-150 Cr' (and put lower bound e.g. 100.0 in order_value_cr), else empty string",
  "gst_status": "Excluding GST or Including GST or empty",
  "related_party": "No or Yes or empty",
  "client_name": "Exact client name or -",
  "execution_timeline": "Exact duration e.g. 18 Months or -",
  "order_nature": "Domestic or International",
  "scope_summary": "Crisp 2-3 sentence complete factual summary covering exact project/work scope, location/capacity, client, GST treatment, JV status if applicable, and delivery milestones."
}}
"""
    parsed = call_gemini_parsed_json(prompt, temperature=0.1, models=SCREEN_MODELS, max_attempts=3, label="EXTRACT-ORDER")
    return clean_human_text(parsed)


# ================= STEP 2: WRITE 100% HUMAN DAILY DIGEST IN EACH OF 5 LANGUAGES =================
def resolve_order_brief(order, raw_idx, briefs_list, total_orders):
    """Safely matches an AI brief back to its exact order by id, item_no, position, or company name."""
    if not isinstance(briefs_list, list) or not briefs_list:
        return {}
    oid = str(order.get("id") or "").strip().lower()
    item_no = raw_idx + 1
    for b in briefs_list:
        if isinstance(b, dict) and oid and str(b.get("id") or "").strip().lower() == oid:
            return b
    for b in briefs_list:
        if not isinstance(b, dict):
            continue
        bno = b.get("item_no")
        if bno is not None and str(bno).strip().isdigit() and int(str(bno).strip()) == item_no:
            return b
    if len(briefs_list) == total_orders and 0 <= raw_idx < len(briefs_list) and isinstance(briefs_list[raw_idx], dict):
        return briefs_list[raw_idx]
    co_norm = re.sub(r"[^a-z0-9]+", "", str(order.get("short_company_name") or order.get("company_name") or "").lower())
    if len(co_norm) >= 4:
        for b in briefs_list:
            if isinstance(b, dict) and co_norm[:8] in re.sub(r"[^a-z0-9]+", "", str(b.get("heading") or "").lower()):
                return b
    return {}


def validate_digest_lang(draft, lang_code, orders):
    errs = []
    lang_name = LANG_UI[lang_code]["name"]
    title = str(draft.get("seo_title") or "").strip()
    meta = str(draft.get("meta_description") or "").strip()
    intro = str(draft.get("intro_paragraph") or "").strip()
    briefs = draft.get("company_briefs") or []
    faqs = [f for f in (draft.get("faqs") or []) if isinstance(f, dict) and str(f.get("q") or "").strip() and str(f.get("a") or "").strip()]

    if len(title) < 28 or len(title) > 105:
        errs.append(f"seo_title length ({len(title)}) must be 32-95 chars.")
    if len(meta) < 80 or len(meta) > 160:
        errs.append(f"meta_description length ({len(meta)}) must be 85-155 chars.")
    if len(intro) < 40:
        errs.append("intro_paragraph is too short.")
    if len(briefs) < len(orders):
        errs.append(f"company_briefs has {len(briefs)} items, expected {len(orders)} (one per order).")

    _, ranked_unique = rank_top_orders_for_seo(orders)
    min_faqs = min(3, max(1, len(ranked_unique)))
    if len(faqs) < min_faqs:
        errs.append(f"Must include at least {min_faqs} concise company-specific FAQs.")

    # Reject robotic generic FAQs ("Where is this data from?", "What is total value today?", etc.)
    generic_faq_hits = [str(f.get("q") or "")[:65] for f in faqs if GENERIC_BOT_FAQ_RE.search(str(f.get("q") or ""))]
    if generic_faq_hits:
        errs.append(
            f"Robotic/generic FAQ(s) detected: {generic_faq_hits[:2]}. "
            f"Replace them with real company-specific search questions naming the actual companies (e.g., '<Company Name> ને કેટલા કરોડનો નવો ઓર્ડર મળ્યો?' / 'How big is <Company Name> new order?')."
        )

    # Ensure FAQs actually name today's top companies
    if faqs and ranked_unique:
        co_tokens = []
        for ro in ranked_unique[:6]:
            first_w = re.sub(r"[^a-z0-9]", "", str(ro.get("short_company_name") or ro.get("company_name") or "").split()[0].lower())
            if len(first_w) >= 3:
                co_tokens.append(first_w)
        named_faq_cnt = sum(
            1 for f in faqs
            if any(tok in str(f.get("q") or "").lower() for tok in co_tokens)
        )
        need_named = min(2, len(co_tokens))
        if named_faq_cnt < need_named:
            errs.append(
                f"Only {named_faq_cnt}/{len(faqs)} FAQs name an actual company in English script. "
                f"Start at least {need_named} FAQ questions with the exact English company name from today's orders (e.g., '{ranked_unique[0]['company_name']}...')."
            )

    blob = " ".join(
        [title, meta, intro]
        + [f"{b.get('heading','')} {b.get('summary','')}" for b in briefs if isinstance(b, dict)]
        + [f"{f.get('q','')} {f.get('a','')}" for f in faqs]
    )
    low = blob.lower()
    if ARABIC_URDU_RE.search(blob) or UNSUPPORTED_SCRIPT_RE.search(blob):
        errs.append(f"Foreign/unsupported script detected in {lang_name}.")
    if lang_code != "en":
        for other_c, rng in SCRIPT_RANGES.items():
            if other_c != lang_code and re.search(f"[{rng}]", blob):
                errs.append(f"Cross-script leak from '{other_c}' in {lang_name}.")
        native_chars = len(re.findall(f"[{SCRIPT_RANGES[lang_code]}]", blob))
        if native_chars < 180:
            errs.append(f"Too few {lang_name} characters ({native_chars}). Write naturally in pure {lang_name} script.")

    m_ai = STRICT_ZERO_AI_BOT_RE.search(blob)
    if m_ai:
        errs.append(f"Forbidden AI/Bot/automation word '{m_ai.group(0)}' detected — remove completely so post reads 100% human-written.")
    hits = [p for p in BANNED_AI_AND_SEBI_PHRASES if p in low]
    if hits:
        errs.append(f"Banned AI/SEBI phrases found: {hits[:5]}")
    if lang_code != "en":
        if re.search(r"\b\d+\s*(?:months?|years?|days?|weeks?)\b", blob, flags=re.I):
            errs.append(f"English timeline unit ('months/years/days') leaked into {lang_name} text — write naturally in {lang_name}.")
        if re.search(r"\d\s+Cr\b", blob):
            errs.append(f"English 'Cr' leaked into {lang_name} text — use '{LANG_UI[lang_code]['cr_unit']}' instead.")
    # Guard against hallucinated Order/MCap % when a JV share is undisclosed
    for o in (orders or []):
        if o.get("jv_share_undisclosed") and float(o.get("total_project_value_cr") or 0) > 0 and float(o.get("market_cap_cr") or 0) > 0:
            fake_pct = round((float(o["total_project_value_cr"]) / float(o["market_cap_cr"])) * 100.0, 2)
            if f"{fake_pct:.2f}%" in blob or f"{fake_pct:.1f}%" in blob:
                errs.append(f"Do NOT cite {fake_pct:.2f}% Order/MCap ratio for {o['company_name']} because it is a JV order whose exact company share % is not disclosed in the filing.")
    return errs


def generate_daily_digest_lang(orders, lang_code, date_display, en_title_ref=""):
    lang_name = LANG_UI[lang_code]["name"]
    short_date = re.sub(r"\s+20\d{2}$", "", str(date_display or "").strip())
    total_val_cr = round(sum(float(o.get("order_value_cr") or 0) for o in orders), 2)
    lead_ord, ranked_unique = rank_top_orders_for_seo(orders)
    top_faq_targets = [
        {
            "company_name": o["company_name"],
            "order_value_display": o["order_value_display"],
            "client": o["client_name"],
            "timeline": o["execution_timeline"],
        }
        for o in ranked_unique[:4]
    ]
    compact_orders = [
        {
            "item_no": idx_i,
            "id": o["id"],
            "company": o["company_name"],
            "short_name": o["short_company_name"],
            "cap_category": o.get("cap_category", "Listed"),
            "order_value_display": format_order_value_for_lang(o, lang_code),
            "order_value_cr": o["order_value_cr"],
            "total_project_value_cr": o.get("total_project_value_cr") or o["order_value_cr"],
            "is_jv_or_consortium": bool(o.get("is_jv_or_consortium")),
            "company_share_pct": o.get("company_share_pct"),
            "jv_share_undisclosed": bool(o.get("jv_share_undisclosed")),
            "client": o["client_name"],
            "timeline": localize_timeline(o["execution_timeline"], lang_code),
            "nature": o["order_nature"],
            "scope_summary": o["scope_summary"],
            "market_cap_cr": o.get("market_cap_cr", 0),
            "order_to_mcap_pct": o.get("ratio_pct"),
        }
        for idx_i, o in enumerate(orders, 1)
    ]

    voice_map = {
        "gu": "દિવ્ય ભાસ્કર / ગુજરાત સમાચાર બિઝનેસ ડેસ્ક જેવી એકદમ કુદરતી, સરળ અને ટૂંકી ગુજરાતીમાં લખો. અંગ્રેજીનું શાબ્દિક ભાષાંતર બિલકુલ ન કરવું. દરેક કંપની માટે 2-3 સીધા અને સ્પષ્ટ વાક્યોમાં ટૂંકી હકીકત આપો.",
        "hi": f"दैनिक भास्कर / Moneycontrol हिन्दी बिजनेस डेस्क जैसी सहज, बोलचाल की सीधी हिन्दी में लिखें। अंग्रेजी हेडलाइन ({en_title_ref}) का सीधा अनुवाद न करें — हिन्दी पाठकों के लिए अलग, दमदार हेडलाइन और स्वाभाविक शैली रखें। हर कंपनी के लिए 2-3 छोटे और साफ वाक्यों में संक्षिप्त तथ्य दें।",
        "ta": "Write in crisp, contemporary Dinamalar/Dinamani Tamil business desk style — natural everyday Tamil, 2-3 short factual sentences per company.",
        "te": "Write in crisp, contemporary Eenadu/Sakshi Telugu business desk style — natural everyday Telugu, 2-3 short factual sentences per company.",
        "en": "Write in crisp, plain Mint / Economic Times Mumbai morning-desk English — 2-3 sharp factual sentences per company, zero corporate fluff.",
    }

    faq_examples_map = {
        "gu": (
            "Example GOOD human FAQs:\n"
            '  - "Bondada Engineering Limited ને કેટલા કરોડનો નવો ઓર્ડર મળ્યો?"\n'
            '  - "Panacea Biotec Limited ને કોની પાસેથી અને કેટલા કરોડનો ઓર્ડર મળ્યો?"\n'
            '  - "Pace Digitek Limited નો નવો પ્રોજેક્ટ ક્યારે પૂરો થશે?"'
        ),
        "hi": (
            "Example GOOD human FAQs:\n"
            '  - "Bondada Engineering Limited को कितने करोड़ का नया ऑर्डर मिला है?"\n'
            '  - "Panacea Biotec Limited को किस संस्था से और कितने करोड़ का ऑर्डर मिला?"\n'
            '  - "Pace Digitek Limited का नया प्रोजेक्ट कब तक पूरा होगा?"'
        ),
        "en": (
            "Example GOOD human FAQs:\n"
            '  - "How many crores is Bondada Engineering Limited new order worth?"\n'
            '  - "Who awarded Panacea Biotec Limited its new vaccine supply order?"\n'
            '  - "What is the execution timeline for Pace Digitek Limited new BESS order?"'
        ),
        "ta": 'Write natural company-specific Tamil questions starting with the exact English company name (e.g., "<Company Name> நிறுவனத்திற்கு எத்தனை கோடி ஆர்டர் கிடைத்தது?").',
        "te": 'Write natural company-specific Telugu questions starting with the exact English company name (e.g., "<Company Name> కు ఎన్ని కోట్ల కొత్త ఆర్డర్ లభించింది?").',
    }

    lead_hint = (
        f"Lead company to put FIRST in `seo_title`: {lead_ord['company_name']} ({lead_ord['order_value_display']})"
        if lead_ord else ""
    )

    prompt = f"""
You are Sachin Patel, financial editor of Market Munafa, writing today's consolidated "Daily Corporate Order Wins — Quick Facts" brief for {date_display} in {lang_name}.

{HUMAN_DIGEST_MANDATE}

LANGUAGE & VOICE INSTRUCTION:
{voice_map[lang_code]}

{lead_hint}

TOP COMPANIES FOR HUMAN FAQs (Write 1 real investor search question for each top company below):
{json.dumps(top_faq_targets, ensure_ascii=False, indent=2)}

VERIFIED OFFICIAL NSE/BSE ORDERS FOR TODAY ({len(orders)} ORDERS | TOTAL DISCLOSED VALUE: ₹{total_val_cr:,.2f} Cr):
{json.dumps(compact_orders, ensure_ascii=False, indent=2)}

REQUIREMENTS:
1. `seo_title`: Natural, human newspaper headline in {lang_name} (42-86 chars) leading with the biggest order company + exact `₹` figure (NEVER `Rs` or `Rs.`!) + 1-2 other top names + short date `({short_date})`. Keep acronyms like `BHEL`, `HAL`, `BEL`, `NTPC`, `RVNL` in ALL CAPS and avoid cryptic jargon like `LNTP` in headlines.
2. `meta_description`: Complete 105-150 char {lang_name} standfirst naturally focusing on "Today Share Order" / "आज के शेयर ऑर्डर" and naming the top 2-3 companies with exact ₹ order figures.
3. `intro_paragraph`: ONE crisp 2-3 sentence human opening paragraph starting straight with the biggest order won today.
4. `company_briefs`: EXACTLY {len(orders)} items in the EXACT SAME order (`item_no` 1 to {len(orders)}), copying each `item_no` and `id` verbatim:
   - `item_no`: exact integer `item_no` from input
   - `id`: exact `id` from input
   - `heading`: Crisp natural {lang_name} heading with exact company name & ₹ order value (if `order_value_cr` is 0, write ONLY the company name and short contract/work title — NEVER write "Undisclosed" / "જાહેર નથી" / "अघोषित"!)
   - `summary`: Crisp 2-3 sentence human-written "quick fact" paragraph explaining what work was won, from whom, and timeline.
   - `client_disp`: Client name cleanly written (use "-" if missing)
   - `timeline_disp`: Execution timeline naturally written in {lang_name} (use "-" if missing or vague like "As per AWO")
5. `faqs`: Write {min(4, max(3, len(top_faq_targets)))} REAL company-specific investor FAQs in {lang_name} (think: what does a real retail investor type on Google?).
   - Start each question with the EXACT English company name from `TOP COMPANIES FOR HUMAN FAQs` above!
   - {faq_examples_map[lang_code]}
   - STRICTLY FORBIDDEN generic/bot FAQs: NEVER ask "Where is this data sourced from?" / "આ માહિતી ક્યાંથી લેવામાં આવી છે?", "How many total orders were announced today?" / "આજે જાહેર થયેલા કુલ ઓર્ડર્સનું મૂલ્ય કેટલું છે?", or "Which company got the biggest order today?".
6. Keep all numbers in English digits (0-9). Keep official company names (e.g. Ashoka Buildcon Limited, Interarch Building Solutions Limited) and acronyms (JV, EPC, O&M, LoA, PSU, NSE, BSE) clean — NEVER write awkward transliterations like "जेवी", "ईपीसी", "अशोक बिल्डकॉन", "वासंथानरासापुरा", or "જેવી".
7. STRICT NATIVE UNITS & ACCURATE JV/PERCENTAGE RULES:
   - Use ONLY `{LANG_UI[lang_code]["cr_unit"]}` (NEVER English "Cr" in Hindi/Gujarati/Tamil/Telugu!) and write timelines strictly in {lang_name} (e.g. "36 महीने" / "36 મહિના", NEVER "36 months"!).
   - If `is_jv_or_consortium` is true: explicitly state it is a Joint Venture (JV) / Consortium project. If `jv_share_undisclosed` is true, clearly mention that the total JV project value is shown and NEVER quote an Order/MCap % on the full JV total!
   - NEVER use ANY AI, bot, automation, algorithm, or script words anywhere in the article — write 100% like a human financial reporter.

Return ONLY valid JSON:
{{
  "seo_title": "...",
  "meta_description": "...",
  "intro_paragraph": "...",
  "company_briefs": [
    {{
      "item_no": 1,
      "id": "ord_...",
      "heading": "...",
      "summary": "...",
      "client_disp": "...",
      "timeline_disp": "..."
    }}
  ],
  "faqs": [
    {{"q": "...", "a": "..."}},
    {{"q": "...", "a": "..."}},
    {{"q": "...", "a": "..."}}
  ]
}}
"""
    draft = clean_human_text(call_gemini_parsed_json(prompt, temperature=0.38, models=WRITE_MODELS, max_attempts=3, label=f"DIGEST-{lang_code.upper()}"), lang_hint=lang_code)
    for rnd in range(1, MAX_FIX_ROUNDS + 1):
        errs = validate_digest_lang(draft, lang_code, orders)
        if not errs:
            return draft
        print(f"   🔧 [{lang_code.upper()}] Polish round {rnd}/{MAX_FIX_ROUNDS}: {errs[:2]}")
        err_lines = "\n- ".join(errs)
        fix_prompt = f"""
Fix EVERY issue below in this {lang_name} Daily Order Wins JSON while keeping all verified numbers 100% accurate and strictly human-written:
ISSUES:
- {err_lines}

TOP COMPANIES FOR COMPANY-SPECIFIC FAQs:
{json.dumps(top_faq_targets, ensure_ascii=False)}

CURRENT JSON:
{json.dumps(draft, ensure_ascii=False)}

Return ONLY the fixed valid JSON.
"""
        draft = clean_human_text(call_gemini_parsed_json(fix_prompt, temperature=0.18, models=WRITE_MODELS, max_attempts=2, label=f"FIX-{lang_code.upper()}"), lang_hint=lang_code)
    return draft



# ================= PROTECTED GOOGLE TRANSLATE SWITCHER (EN + HI NATIVE, NUMBERS & COMPANIES LOCKED) =================
MM_GT_QUICK_LANGS = [
    ("gu", "ગુજરાતી"),
    ("mr", "मराठी"),
    ("bn", "বাংলা"),
    ("ta", "தமிழ்"),
    ("te", "తెలుగు"),
    ("kn", "ಕನ್ನಡ"),
    ("ml", "മലയാളം"),
    ("ur", "اردو"),
]

MM_GT_MORE_LANGS = [
    ("pa", "ਪੰਜਾਬੀ (Punjabi)"),
    ("or", "ଓଡ଼ିଆ (Odia)"),
    ("as", "অসমীয়া (Assamese)"),
    ("ne", "नेपाली (Nepali)"),
    ("gom", "कोंकणी (Konkani)"),
    ("mai", "मैथिली (Maithili)"),
    ("doi", "डोगरी (Dogri)"),
    ("sa", "संस्कृतम् (Sanskrit)"),
    ("sd", "सिंधी (Sindhi)"),
    ("bho", "भोजपुरी (Bhojpuri)"),
    ("mni-Mtei", "Manipuri (Meiteilon)"),
    ("lus", "Mizo"),
    ("ar", "العربية (Arabic)"),
    ("es", "Español (Spanish)"),
    ("fr", "Français (French)"),
    ("de", "Deutsch (German)"),
    ("ja", "日本語 (Japanese)"),
    ("zh-CN", "中文 (Chinese)"),
    ("ko", "한국어 (Korean)"),
    ("ru", "Русский (Russian)"),
    ("pt", "Português (Portuguese)"),
    ("id", "Bahasa Indonesia"),
    ("tr", "Türkçe (Turkish)"),
    ("th", "ไทย (Thai)"),
    ("vi", "Tiếng Việt (Vietnamese)"),
    ("sw", "Kiswahili (Swahili)"),
]

MM_GT_ALL_CODES = ",".join([c for c, _ in MM_GT_QUICK_LANGS + MM_GT_MORE_LANGS])

MM_GT_SCRIPT_TEMPLATE = r"""<script>
(function(){
  var SRC_LANG = __MM_SRC_LANG__;
  var ART_ID = __MM_ART_ID__;
  var LOCKED_ENTITIES = __MM_LOCKED_ENTS__;
  var INC_LANGS = __MM_INC_LANGS__;
  window.__MM_LOCKED_ENTITIES__ = (window.__MM_LOCKED_ENTITIES__ || []).concat(LOCKED_ENTITIES || []);
  if(window.__MM_GT_ENGINE_INIT__) return;
  window.__MM_GT_ENGINE_INIT__ = true;

  var protectedDone = false;
  var gtScriptLoaded = false;
  var pendingTarget = "";

  function escRe(s){ return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); }

  function mmProtectFinancialData(){
    if(protectedDone) return;
    protectedDone = true;
    var roots = [];
    var art = document.getElementById(ART_ID) || document.querySelector("article.mm-digest-art, article.mm-pulse-art, article.mm-news-art, article.mm-sa-art, article.mm-results-art, article");
    if(art) roots.push(art);
    var h1 = document.querySelector("main h1, .article-h1, .post-title, h1");
    if(h1 && (!art || !art.contains(h1))) roots.push(h1);
    document.querySelectorAll(".ticker, .ticker-bar, .market-ticker, [class*='ticker'], header, .edition-bar, .section-strip, nav, svg, time, code").forEach(function(el){
      el.classList.add("notranslate");
      el.setAttribute("translate", "no");
    });
    if(art){
      art.querySelectorAll(".mm-tbl-link, .mm-num, .mm-co-name, svg, time").forEach(function(el){
        el.classList.add("notranslate");
        el.setAttribute("translate", "no");
      });
      art.querySelectorAll("td, th, .mm-meta-val").forEach(function(el){
        var t = (el.textContent || "").trim();
        if(!t) return;
        if(/^[₹Rs\.INRUSD$€£\d,\.+\-%x\s\/()|CrLakhsBnMnFYQHM:–—-]+$/i.test(t)){
          el.classList.add("notranslate");
          el.setAttribute("translate", "no");
        }
      });
    }

    var entsAll = [];
    var seenEnt = {};
    (window.__MM_LOCKED_ENTITIES__ || LOCKED_ENTITIES || []).forEach(function(e){
      var s = String(e || "").trim();
      var k = s.toLowerCase();
      if(s.length >= 3 && !seenEnt[k]){ seenEnt[k] = 1; entsAll.push(s); }
    });
    entsAll.sort(function(a, b){ return b.length - a.length; });

    var parts = [];
    if(entsAll.length){
      var entAlts = entsAll.map(escRe).filter(Boolean);
      if(entAlts.length) parts.push("(?:" + entAlts.join("|") + ")");
    }
    parts.push("\\b[A-Z][A-Za-z0-9&.\\-]*(?:\\s+[A-Z][A-Za-z0-9&.\\-]*){0,4}\\s+(?:Limited|Ltd\\.?|Private\\s+Limited|Pvt\\.?\\s*Ltd\\.?|Industries|Infra|Infrastructure|Projects|Bank|Motors|Pharma|Pharmaceuticals|Power|Energy|Steel|Technologies|Solutions|Engineering|Holdings|Capital|Finance|Enterprises|Corp\\.?|Corporation|Systems|Logistics|Chemicals|Realty|Securities|Metals|Foods|Healthcare|Buildcon|Defence)\\b");
    parts.push("(?:₹|Rs\\.?|INR|USD|\\$|EUR|€|GBP|£)\\s*[+-]?\\d[\\d,]*(?:\\.\\d+)?(?:\\s*(?:Cr\\.?|Crores?|Lakhs?|Lacs?|Bn|Mn|Billion|Million|K))?");
    parts.push("\\b\\d{1,2}\\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\\s+20\\d{2}\\b");
    parts.push("[+-]?\\d[\\d,]*(?:\\.\\d+)?(?:\\s*(?:%|x\\b|bps\\b|kW\\b|MW\\b|GW\\b|MT\\b|km\\b|Cr\\.?\\b))?");
    parts.push("\\b(?:Market\\s+Munafa|NSE\\s+Emerge|BSE\\s+SME|S&P\\s*500|Dow\\s+Jones|Russell\\s+2000|Nifty\\s*50|Bank\\s+Nifty|GIFT\\s+Nifty|NSE|BSE|SEBI|RBI|NPCI|UPI|IMPS|NEFT|RTGS|IPO|SME|DRHP|UDRHP|RHP|GMP|QIB|NII|sNII|bNII|RII|HNI|FII|FPI|DII|MCap|CMP|LTP|P\\/E|P\\/B|PE|ROE|ROCE|RoNW|EPS|NAV|EBITDA|PAT|PBT|NPA|GNPA|NNPA|PCR|CASA|MCLR|EBLR|RLLR|Repo|CRR|SLR|GDP|CPI|WPI|FOMC|Fed|USTR|WTO|PIB|MoD|DRDO|DAC|FTA|CEPA|GST|Nasdaq|Sensex|VIX|DXY|MCX|COMEX|Brent|WTI|EPC|JV|O&M|LoA|LoI|NoA|PSU|FY\\d{2,4}|Q[1-4]|H[12]|9M|6M|3M|YoY|QoQ|T\\+[1-3]|ASBA|PAN|ISIN|CIN|INR|USD|EUR|IST)\\b");

    var masterRe = new RegExp("(" + parts.join("|") + ")", "g");
    var skipTags = { SCRIPT:1, STYLE:1, SVG:1, SELECT:1, OPTION:1, NAV:1, CODE:1, PRE:1, TEXTAREA:1 };

    roots.forEach(function(root){
      var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
        acceptNode: function(node){
          if(!node.nodeValue || !node.nodeValue.trim()) return NodeFilter.FILTER_REJECT;
          var p = node.parentElement;
          while(p){
            if(skipTags[p.tagName]) return NodeFilter.FILTER_REJECT;
            if(p.classList && p.classList.contains("notranslate")) return NodeFilter.FILTER_REJECT;
            if(p.getAttribute && p.getAttribute("translate") === "no") return NodeFilter.FILTER_REJECT;
            p = p.parentElement;
          }
          return NodeFilter.FILTER_ACCEPT;
        }
      });
      var nodes = [];
      var cur;
      while((cur = walker.nextNode())) nodes.push(cur);
      nodes.forEach(function(tn){
        var txt = tn.nodeValue;
        masterRe.lastIndex = 0;
        if(!masterRe.test(txt)) return;
        masterRe.lastIndex = 0;
        var frag = document.createDocumentFragment();
        var lastIdx = 0;
        var m;
        while((m = masterRe.exec(txt)) !== null){
          if(m[0].length === 0){ masterRe.lastIndex++; continue; }
          if(m.index > lastIdx) frag.appendChild(document.createTextNode(txt.slice(lastIdx, m.index)));
          var sp = document.createElement("span");
          sp.className = "notranslate";
          sp.setAttribute("translate", "no");
          sp.textContent = m[0];
          frag.appendChild(sp);
          lastIdx = masterRe.lastIndex;
        }
        if(lastIdx < txt.length) frag.appendChild(document.createTextNode(txt.slice(lastIdx)));
        if(tn.parentNode) tn.parentNode.replaceChild(frag, tn);
      });
    });
  }

  function setCookieAll(val){
    var exp = val ? "" : "; expires=Thu, 01 Jan 1970 00:00:00 GMT";
    document.cookie = "googtrans=" + val + exp + "; path=/";
    var h = location.hostname || "";
    if(h && h.indexOf(".") !== -1){
      document.cookie = "googtrans=" + val + exp + "; path=/; domain=" + h;
      var parts = h.split(".");
      if(parts.length >= 2){
        document.cookie = "googtrans=" + val + exp + "; path=/; domain=." + parts.slice(-2).join(".");
      }
    }
  }

  function getGtCookieLang(){
    var m = document.cookie.match(/(?:^|;\s*)googtrans=\/[^\/]+\/([^;\s]+)/);
    return m ? decodeURIComponent(m[1]) : "";
  }

  function updateActiveUi(lang){
    document.querySelectorAll(".mm-langbar .mm-gt-btn").forEach(function(el){
      el.classList.toggle("mm-gt-active", el.getAttribute("data-mm-lang") === lang);
    });
    document.querySelectorAll(".mm-gt-select, #mm-top-gt-select").forEach(function(sel){
      var foundOpt = Array.prototype.some.call(sel.options, function(o){ return o.value === lang; });
      sel.value = foundOpt ? lang : "";
    });
    var st = document.getElementById("mm-gt-status");
    var stTxt = document.getElementById("mm-gt-status-txt");
    if(st && stTxt){
      if(lang && lang !== SRC_LANG){
        stTxt.textContent = "Google Translate (" + lang.toUpperCase() + ") • Numbers & Company Names Locked in English";
        st.style.display = "block";
      } else {
        st.style.display = "none";
      }
    }
  }

  function applyCombo(targetLang, tries){
    var combo = document.querySelector("#mm_gt_host select.goog-te-combo, select.goog-te-combo");
    if(combo){
      combo.value = targetLang;
      combo.dispatchEvent(new Event("change", { bubbles: true }));
      updateActiveUi(targetLang);
      return;
    }
    if(tries > 0){
      setTimeout(function(){ applyCombo(targetLang, tries - 1); }, 250);
    }
  }

  window.mmGtInit = function(){
    if(window.google && google.translate && google.translate.TranslateElement){
      var host = document.getElementById("mm_gt_host");
      if(!host){
        host = document.createElement("div");
        host.id = "mm_gt_host";
        host.className = "notranslate";
        host.setAttribute("translate", "no");
        host.style.cssText = "display:none !important;position:absolute;left:-9999px;";
        document.body.appendChild(host);
      }
      new google.translate.TranslateElement({
        pageLanguage: SRC_LANG,
        includedLanguages: INC_LANGS,
        autoDisplay: false
      }, "mm_gt_host");
      if(pendingTarget){
        var t = pendingTarget;
        pendingTarget = "";
        applyCombo(t, 28);
      }
    }
  };

  function loadGtScript(){
    if(gtScriptLoaded) return;
    gtScriptLoaded = true;
    var s = document.createElement("script");
    s.src = "https://translate.google.com/translate_a/element.js?cb=mmGtInit";
    s.async = true;
    document.head.appendChild(s);
  }

  window.mmClearGtCookie = function(){
    setCookieAll("");
  };

  window.mmResetOriginalLang = function(){
    setCookieAll("");
    updateActiveUi(SRC_LANG);
    var combo = document.querySelector("#mm_gt_host select.goog-te-combo, select.goog-te-combo");
    if(combo){
      combo.value = SRC_LANG;
      combo.dispatchEvent(new Event("change", { bubbles: true }));
    }
    if(document.documentElement.classList.contains("translated-ltr") || document.documentElement.classList.contains("translated-rtl")){
      location.reload();
    }
  };

  window.mmTranslateTo = function(targetLang){
    if(!targetLang || targetLang === SRC_LANG){
      window.mmResetOriginalLang();
      return;
    }
    mmProtectFinancialData();
    setCookieAll("/" + SRC_LANG + "/" + targetLang);
    updateActiveUi(targetLang);
    var combo = document.querySelector("#mm_gt_host select.goog-te-combo, select.goog-te-combo");
    if(combo){
      applyCombo(targetLang, 10);
    } else {
      pendingTarget = targetLang;
      loadGtScript();
    }
  };

  var existingLang = getGtCookieLang();
  if(existingLang && existingLang !== SRC_LANG){
    if(document.readyState === "loading"){
      document.addEventListener("DOMContentLoaded", function(){ window.mmTranslateTo(existingLang); });
    } else {
      window.mmTranslateTo(existingLang);
    }
  }
})();
</script>"""


def build_mm_translator_css_and_bar(
    article_dom_id,
    lang_code,
    active_langs,
    live_langs=None,
    locked_entities=None,
    pending_uid="",
    show_pending_fn="",
):
    """
    Generates:
      1. Clean CSS hiding Google Translate's top banner & tooltips, isolating RTL numbers, and styling dark mode.
      2. `<nav class="mm-langbar notranslate" translate="no">` with:
         - Real Native SEO links for English & हिन्दी
         - 1-Click instant Google Translate pills for ગુજરાતી, मराठी, বাংলা, தமிழ், తెలుగు, ಕನ್ನಡ, മലയാളം, اردو
         - Dropdown for ALL other Indian & global spoken languages
      3. Smart JS Engine (`mmProtectFinancialData` + lazy-loaded Google Translate) that locks ALL numbers,
         ₹ figures, percentages, dates, stock tickers/acronyms, and company names in English BEFORE translating!
    """
    live_set = set(live_langs or active_langs)
    native_btns = []
    for code in active_langs:
        lbl = LANG_UI[code]["btn"]
        if code == lang_code:
            native_btns.append(
                f'<button type="button" class="mm-gt-btn mm-gt-native mm-gt-active" data-mm-lang="{code}" '
                f'aria-current="page" onclick="mmResetOriginalLang()">{html.escape(lbl)}</button>'
            )
        elif code in live_set:
            native_btns.append(
                f'<a class="mm-gt-btn mm-gt-native" data-mm-lang="{code}" href="__MM_URL_{code.upper()}__" '
                f'hreflang="{LANG_UI[code]["in_lang"]}" onclick="mmClearGtCookie()">{html.escape(lbl)}</a>'
            )
        elif show_pending_fn:
            native_btns.append(
                f'<button type="button" class="mm-gt-btn" onclick="{show_pending_fn}(\'{code}\')">{html.escape(lbl)}</button>'
            )

    quick_btns = []
    for code, lbl in MM_GT_QUICK_LANGS:
        if code in active_langs:
            continue
        quick_btns.append(
            f'<button type="button" class="mm-gt-btn mm-gt-pill" data-mm-lang="{code}" '
            f'onclick="mmTranslateTo(\'{code}\')">{html.escape(lbl)}</button>'
        )

    more_opts = ['<option value="">🌐 अन्य भाषा / More Languages ▾</option>']
    for code, lbl in MM_GT_MORE_LANGS:
        if code in active_langs:
            continue
        more_opts.append(f'<option value="{code}">{html.escape(lbl)}</option>')
    more_select = (
        '<select class="mm-gt-select" aria-label="Select Language to Translate" '
        'onchange="if(this.value){mmTranslateTo(this.value);}">'
        + "".join(more_opts)
        + "</select>"
    )

    clean_ents = []
    seen_e = set()
    for ent in (locked_entities or []):
        es = " ".join(str(ent or "").split()).strip()
        if len(es) >= 3 and es.lower() not in seen_e:
            seen_e.add(es.lower())
            clean_ents.append(es)
    clean_ents.sort(key=len, reverse=True)
    ents_json = json.dumps(clean_ents[:60], ensure_ascii=False).replace("</", "<\\/")
    src_lang_js = json.dumps("hi" if lang_code == "hi" else "en")
    art_id_js = json.dumps(str(article_dom_id or ""))
    inc_langs_js = json.dumps(MM_GT_ALL_CODES)

    gt_css = """
  .goog-te-banner-frame, iframe.goog-te-banner-frame, .VIpgJd-ZVi9od-ORHb-OEVmcd, .skiptranslate > iframe { display:none !important; visibility:hidden !important; height:0 !important; }
  body { top:0 !important; position:static !important; }
  #goog-gt-tt, .goog-te-balloon-frame, .VIpgJd-ZVi9od-aZ2wEe-wOHMyf { display:none !important; }
  .goog-text-highlight { background:transparent !important; box-shadow:none !important; }
  span.notranslate { unicode-bidi:isolate; }
  .mm-langbar { display:flex; flex-direction:column; gap:8px; align-items:center; background:#f8fafc; padding:11px 12px; border-radius:10px; border:1px solid #e2e8f0; margin-bottom:18px; }
  .mm-langbar-row { display:flex; flex-wrap:wrap; gap:7px; justify-content:center; align-items:center; width:100%; }
  .mm-gt-btn { padding:7px 13px; border:1.5px solid #cbd5e1; border-radius:7px; background:#ffffff; color:#0f172a; font-weight:700; font-size:13.5px; text-decoration:none; cursor:pointer; line-height:1.25; font-family:inherit; display:inline-flex; align-items:center; transition:all 0.15s ease; }
  .mm-gt-btn:hover { border-color:#0f172a; }
  .mm-gt-btn.mm-gt-active { background:#0f172a !important; border-color:#0f172a !important; color:#ffffff !important; }
  .mm-gt-select { padding:7px 11px; border:1.5px solid #cbd5e1; border-radius:7px; background:#ffffff; color:#0f172a; font-weight:700; font-size:13px; cursor:pointer; max-width:230px; font-family:inherit; }
  .mm-gt-status { display:none; font-size:12px; color:#475569; text-align:center; line-height:1.45; }
  .mm-gt-status button { margin-left:8px; padding:2px 8px; border-radius:5px; border:1px solid #cbd5e1; background:#ffffff; color:#b91c1c; font-weight:700; font-size:11.5px; cursor:pointer; }
  body.dark-mode .mm-langbar { background:#161d28 !important; border-color:#253041 !important; }
  body.dark-mode .mm-gt-btn, body.dark-mode .mm-gt-select { background:#0f141c !important; color:#e2e8f0 !important; border-color:#334155 !important; }
  body.dark-mode .mm-gt-btn.mm-gt-active { background:#ef4444 !important; border-color:#ef4444 !important; color:#ffffff !important; }
  body.dark-mode .mm-gt-status { color:#94a3b8 !important; }
  body.dark-mode .mm-gt-status button { background:#0f141c !important; border-color:#334155 !important; color:#f87171 !important; }
"""

    nav_html = (
        '<nav class="mm-langbar notranslate" translate="no" aria-label="Language & Translator Switcher">'
        '<div class="mm-langbar-row">'
        + "".join(native_btns)
        + "".join(quick_btns)
        + more_select
        + '</div>'
        '<div id="mm-gt-status" class="mm-gt-status notranslate" translate="no">'
        '<span id="mm-gt-status-txt"></span>'
        '<button type="button" onclick="mmResetOriginalLang()">Reset / Original</button>'
        '</div>'
        '</nav>'
        '<div id="mm_gt_host" class="notranslate" translate="no" style="display:none !important;position:absolute;left:-9999px;"></div>'
    )

    gt_script = (
        MM_GT_SCRIPT_TEMPLATE
        .replace("__MM_SRC_LANG__", src_lang_js)
        .replace("__MM_ART_ID__", art_id_js)
        .replace("__MM_LOCKED_ENTS__", ents_json)
        .replace("__MM_INC_LANGS__", inc_langs_js)
    )
    return gt_css, nav_html, gt_script


# ================= STEP 3: CLEAN, ORGANIZED NEWSPAPER HTML BUILDER =================
def build_daily_digest_html(lang_code, draft, orders, now_ist, related_posts, uid_short):
    ui = LANG_UI[lang_code]
    now_iso = now_ist.isoformat(timespec="seconds")
    ist_disp = now_ist.strftime("%B %d, %Y, %I:%M %p IST")
    title = str(draft["seo_title"]).strip()
    desc = str(draft["meta_description"]).strip()
    intro = str(draft["intro_paragraph"]).strip()
    faqs = draft.get("faqs") or []
    brief_map = {str(b.get("id") or ""): b for b in (draft.get("company_briefs") or []) if isinstance(b, dict)}
    hero_ph = "__MM_THUMB_URL__"

    news_schema = json.dumps({
        "@context": "https://schema.org",
        "@type": "NewsArticle",
        "headline": title[:110],
        "description": desc[:160],
        "articleSection": "Indian Stock Market",
        "inLanguage": ui["in_lang"],
        "isAccessibleForFree": True,
        "mainEntityOfPage": {"@type": "WebPage", "@id": f"__MM_URL_{lang_code.upper()}__"},
        "image": [
            {"@type": "ImageObject", "url": hero_ph, "width": 1280, "height": 720, "representativeOfPage": True},
            hero_ph,
        ],
        "datePublished": now_iso,
        "dateModified": now_iso,
        "author": {"@type": "Person", "name": AUTHOR_NAME, "url": f"{SITE_BASE_URL}/about"},
        "publisher": {"@type": "Organization", "name": "Market Munafa", "url": SITE_BASE_URL, "logo": {"@type": "ImageObject", "url": SITE_LOGO_URL}},
    }, ensure_ascii=False)

    valid_faq_entities = [
        {
            "@type": "Question",
            "name": re.sub(r"^(?:Q|પ્ર|प्र|கே|ప్ర)\s*[:：]\s*", "", str(f.get("q", "")).strip(), flags=re.I),
            "acceptedAnswer": {"@type": "Answer", "text": str(f.get("a", "")).strip()},
        }
        for f in faqs if isinstance(f, dict) and str(f.get("q") or "").strip() and str(f.get("a") or "").strip()
    ]
    faq_schema_tag = (
        f'<script type="application/ld+json">{json.dumps({"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": valid_faq_entities}, ensure_ascii=False)}</script>'
        if valid_faq_entities else ""
    )

    # Native EN/HI + Protected Google Translate Switcher (keeps ALL numbers, shares & company names in English!)
    locked_order_entities = []
    for _eo in orders:
        for _ek in ("company_name", "short_company_name", "client_name"):
            _ev = str(_eo.get(_ek) or "").strip()
            if len(_ev) >= 3 and _ev != "-":
                locked_order_entities.append(_ev)
    gt_css, langbar_html, gt_script = build_mm_translator_css_and_bar(
        article_dom_id=f"mm-daily-orders-{uid_short}-{lang_code}",
        lang_code=lang_code,
        active_langs=ACTIVE_LANGS,
        live_langs=ACTIVE_LANGS,
        locked_entities=locked_order_entities,
    )

    # Summary Table Rows + Individual Company Quick-Fact Cards
    table_rows = []
    company_cards = []
    briefs_list = draft.get("company_briefs") or []
    for idx, o in enumerate(orders, 1):
        b = resolve_order_brief(o, idx - 1, briefs_list, len(orders))
        val_disp = format_order_value_for_lang(o, lang_code)
        client_disp = normalize_display_field(b.get("client_disp") or o.get("client_name"))
        tl_disp = localize_timeline(b.get("timeline_disp") or o.get("execution_timeline"), lang_code)
        nature_disp = ui["international"] if "inter" in str(o.get("order_nature", "")).lower() else ui["domestic"]
        fallback_hd = f"{o['short_company_name']} — {val_disp}" if val_disp != "-" else o["short_company_name"]
        heading = clean_human_text(str(b.get("heading") or fallback_hd).strip(), lang_hint=lang_code)
        summary_p = clean_human_text(str(b.get("summary") or o.get("scope_summary") or "").strip(), lang_hint=lang_code)

        table_rows.append(
            f"<tr>"
            f"<td class='notranslate' translate='no'><strong>{idx}</strong></td>"
            f"<td><a class='mm-tbl-link notranslate' translate='no' href='#{html.escape(o['id'])}' style='color:#0f172a; font-weight:700; text-decoration:none;'>{html.escape(o['short_company_name'])}</a></td>"
            f"<td class='mm-num notranslate' translate='no'><strong>{html.escape(val_disp)}</strong></td>"
            f"<td class='notranslate' translate='no'>{html.escape(client_disp)}</td>"
            f"<td>{html.escape(tl_disp)}</td>"
            f"</tr>"
        )

        mcap_cr = float(o.get("market_cap_cr") or 0)
        ratio_pct = o.get("ratio_pct")
        is_jv = bool(o.get("is_jv_or_consortium"))
        jv_total_cr = float(o.get("total_project_value_cr") or 0)
        share_pct = o.get("company_share_pct")
        jv_undisc = bool(o.get("jv_share_undisclosed"))

        val_lbl = ui["lbl_jv_share"] if (is_jv and not jv_undisc and share_pct) else (ui["lbl_jv_total"] if is_jv else ui["lbl_value"])
        meta_items = [
            (val_lbl, val_disp, False),
            (ui["lbl_client"], client_disp, len(client_disp) > 26),
            (ui["lbl_timeline"], tl_disp, False),
            (ui["lbl_nature"], nature_disp, False),
        ]
        if is_jv and not jv_undisc and jv_total_cr > 0 and float(o.get("order_value_cr") or 0) < jv_total_cr:
            meta_items.append((ui["lbl_jv_total"], format_cr_localized(jv_total_cr, lang_code), False))
        if mcap_cr > 0:
            meta_items.append((ui["lbl_mcap"], format_cr_localized(mcap_cr, lang_code, decimals=0), False))
        if is_jv and jv_undisc:
            meta_items.append((ui["lbl_ratio"], ui["jv_share_pending"], False))
        elif ratio_pct is not None and ratio_pct > 0:
            meta_items.append((ui["lbl_ratio"], f"{ratio_pct:.2f}%", False))

        _locked_meta_lbls = (val_lbl, ui["lbl_client"], ui["lbl_mcap"], ui["lbl_jv_total"], ui["lbl_ratio"])
        _meta_parts = []
        for lbl, val, full_span in meta_items:
            _nt_cls = " notranslate" if lbl in _locked_meta_lbls else ""
            _nt_attr = " translate='no'" if lbl in _locked_meta_lbls else ""
            _span_css = "grid-column:1 / -1; " if full_span else ""
            _meta_parts.append(
                f"<div class='mm-meta-cell' style='{_span_css}background:#f8fafc; border:1px solid #e2e8f0; border-radius:7px; padding:8px 10px;'>"
                f"<div class='mm-meta-lbl' style='font-size:11px; font-weight:700; color:#64748b; text-transform:uppercase; letter-spacing:0.3px; margin-bottom:2px;'>{html.escape(lbl)}</div>"
                f"<div class='mm-meta-val{_nt_cls}'{_nt_attr} style='font-size:13.5px; font-weight:700; color:#0f172a; line-height:1.35; word-break:break-word;'>{html.escape(val)}</div>"
                f"</div>"
            )
        meta_grid_cells = "".join(_meta_parts)

        filing_btn = ""
        if o.get("filing_url"):
            filing_btn = (
                f"<div style='margin-top:11px; font-size:13px;'>"
                f"<a href='{html.escape(o['filing_url'], quote=True)}' target='_blank' rel='nofollow noopener' style='color:#b91c1c; font-weight:700; text-decoration:none;'>"
                f"{html.escape(ui['lbl_filing'])} &#8599;</a></div>"
            )

        company_cards.append(f"""
  <section id="{html.escape(o['id'])}" class="mm-order-card" style="background:#ffffff; border:1px solid #e2e8f0; border-left:4px solid #b91c1c; border-radius:10px; padding:16px 18px; margin-bottom:16px; box-shadow:0 2px 6px rgba(15,23,42,0.03);">
    <h2 class="mm-card-h" style="margin:0 0 8px 0; padding:0; border:none !important; font-size:18.5px; color:#0f172a; line-height:1.38;">{idx}. {html.escape(heading)}</h2>
    <p class="mm-card-p" style="margin:0 0 12px 0; font-size:15px; color:#1e293b; line-height:1.75;">{html.escape(summary_p)}</p>
    <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(140px, 1fr)); gap:8px; align-items:start;">
      {meta_grid_cells}
    </div>
    {filing_btn}
  </section>""")

    faq_cards_list = []
    for f in faqs:
        if not (isinstance(f, dict) and f.get("q") and f.get("a")):
            continue
        q_clean = re.sub(r"^(?:Q|પ્ર|प्र|கே|ప్ర)\s*[:：]\s*", "", str(f["q"]), flags=re.I).strip()
        faq_cards_list.append(
            f"<div class='mm-faq-card' style='background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:13px 15px; margin-bottom:10px;'>"
            f"<h3 class='mm-faq-q' style='margin:0 0 6px 0; font-size:15.5px; font-weight:700; color:#0f172a;'>{html.escape(ui['q_prefix'])} {html.escape(q_clean)}</h3>"
            f"<p class='mm-faq-a' style='margin:0; color:#334155; font-size:14.5px; line-height:1.7;'>{html.escape(str(f['a']))}</p></div>"
        )
    faq_cards = "".join(faq_cards_list)

    rel_links = []
    for rp in (related_posts or [])[:3]:
        rp_langs = rp.get("langs") if isinstance(rp.get("langs"), dict) else {}
        rp_loc = rp_langs.get(lang_code) if isinstance(rp_langs.get(lang_code), dict) else {}
        rp_u = str(rp_loc.get("url") or rp.get("url") or "").strip()
        rp_t = str(rp_loc.get("title") or rp.get("title") or "").strip()
        if rp_u.startswith("/"):
            rp_u = f"{SITE_BASE_URL}{rp_u}"
        if rp_u and rp_t:
            rel_links.append(f"<li style='margin-bottom:7px;'><a href='{html.escape(rp_u, quote=True)}' style='color:#b91c1c; font-weight:700; text-decoration:none;'>{html.escape(rp_t)}</a></li>")

    esc_title = html.escape(title, quote=True)
    return f"""
<script type="application/ld+json">{news_schema}</script>
{faq_schema_tag}
<style>
{gt_css}
  body.dark-mode .mm-digest-art {{ color:#e2e8f0 !important; }}
  body.dark-mode .mm-digest-art p, body.dark-mode .mm-digest-art li {{ color:#cbd5e1 !important; }}
  body.dark-mode .mm-digest-art h2, body.dark-mode .mm-digest-art h3, body.dark-mode .mm-digest-art .mm-card-h, body.dark-mode .mm-digest-art .mm-faq-q {{ color:#f8fafc !important; }}
  body.dark-mode .mm-digest-art .mm-langbar {{ background:#161d28 !important; border-color:#253041 !important; }}
  body.dark-mode .mm-digest-art .mm-langbar a {{ background:#0f141c !important; color:#e2e8f0 !important; border-color:#334155 !important; }}
  body.dark-mode .mm-digest-art .mm-langbar span[aria-current="page"] {{ background:#ef4444 !important; border-color:#ef4444 !important; color:#ffffff !important; }}
  body.dark-mode .mm-digest-art .mm-tbl-link, body.dark-mode .mm-digest-art table a {{ color:#93c5fd !important; }}
  body.dark-mode .mm-digest-art .mm-order-card {{ background:#161d28 !important; border-color:#253041 !important; border-left-color:#ef4444 !important; }}
  body.dark-mode .mm-digest-art .mm-order-card .mm-card-p {{ color:#cbd5e1 !important; }}
  body.dark-mode .mm-digest-art .mm-meta-cell {{ background:#0f141c !important; border-color:#253041 !important; }}
  body.dark-mode .mm-digest-art .mm-meta-lbl {{ color:#94a3b8 !important; }}
  body.dark-mode .mm-digest-art .mm-meta-val {{ color:#f8fafc !important; }}
  body.dark-mode .mm-digest-art .mm-faq-card, body.dark-mode .mm-digest-art .mm-disclaimer {{ background:#161d28 !important; border-color:#253041 !important; color:#cbd5e1 !important; }}
  body.dark-mode .mm-digest-art .mm-also-read {{ background:#1b151a !important; border-color:#4c1d24 !important; border-left-color:#ef4444 !important; }}
  body.dark-mode .mm-digest-art .mm-also-read div {{ color:#f8fafc !important; }}
  body.dark-mode .mm-digest-art .mm-also-read a, body.dark-mode .mm-digest-art .mm-order-card a {{ color:#f87171 !important; }}
</style>
<article id="mm-daily-orders-{uid_short}-{lang_code}" class="mm-digest-art" style="font-family: {ui['font_css']}; line-height: 1.82; color: #1e293b;">
  <figure style="text-align:center; margin:0 0 16px 0;">
    <img src="{hero_ph}" alt="{esc_title}" title="{esc_title}" width="1280" height="720" loading="eager" fetchpriority="high" style="width:100%; max-width:820px; height:auto; border-radius:12px; box-shadow:0 4px 16px rgba(15,23,42,0.10);" />
    <figcaption style="font-size:12.5px; color:#64748b; margin-top:6px;">{esc_title} | Market Munafa</figcaption>
  </figure>
  <p style="font-size:13px; color:#64748b; text-align:center; margin:0 0 14px 0;">
    <strong>{html.escape(ui['kicker'])}</strong> &nbsp;|&nbsp; <time datetime="{now_iso}">{ist_disp}</time>
  </p>
  {langbar_html}
  <p style="font-size:16px; color:#0f172a; line-height:1.8; margin-bottom:20px;">{html.escape(intro)}</p>
  <h2 style="color:#0f172a; font-size:20px; margin:22px 0 10px 0; border-left:4px solid #b91c1c; padding-left:10px;">{html.escape(ui['table_title'])}</h2>
  <div class="mm-table-wrap">
    <table>
      <thead>
        <tr>
          <th>#</th>
          <th>{html.escape(ui['th_company'])}</th>
          <th>{html.escape(ui['th_value'])}</th>
          <th>{html.escape(ui['th_client'])}</th>
          <th>{html.escape(ui['th_timeline'])}</th>
        </tr>
      </thead>
      <tbody>
        {"".join(table_rows)}
      </tbody>
    </table>
  </div>
  <h2 style="color:#0f172a; font-size:20px; margin:26px 0 14px 0; border-left:4px solid #b91c1c; padding-left:10px;">{html.escape(ui['briefs_title'])}</h2>
  {"".join(company_cards)}
  {f'<div style="margin:26px 0 18px 0;"><h2 style="color:#0f172a; font-size:20px; margin:0 0 12px 0; border-left:4px solid #b91c1c; padding-left:10px;">{html.escape(ui["faq_title"])}</h2>{faq_cards}</div>' if faq_cards else ''}
  <div class="mm-also-read" style="margin-top:24px; padding:16px 18px; background:#fffafa; border:1px solid #fecaca; border-left:4px solid #b91c1c; border-radius:8px;">
    <div style="font-size:16px; font-weight:800; color:#0f172a; margin-bottom:10px;">{html.escape(ui['also_read'])}</div>
    <ul style="margin:0; padding-left:20px; line-height:1.75;">
      {"".join(rel_links)}
      <li style="margin-bottom:6px;"><a href="{SITE_BASE_URL}/orders" style="color:#b91c1c; font-weight:700; text-decoration:none;">{html.escape(ui['tracker_link'])}</a></li>
      <li style="margin-bottom:6px;"><a href="{SITE_BASE_URL}/results" style="color:#b91c1c; font-weight:700; text-decoration:none;">{html.escape(ui['results_link'])}</a></li>
      <li><a href="{SITE_BASE_URL}/live-buying" style="color:#b91c1c; font-weight:700; text-decoration:none;">{html.escape(ui['live_link'])}</a></li>
    </ul>
  </div>
  <hr style="margin:22px 0; border:0; border-top:1px solid #e2e8f0;" />
  <div class="mm-disclaimer" style="background:#f8fafc; padding:13px 16px; border-radius:8px; border:1px solid #e2e8f0; font-size:13px; color:#475569;">
    <strong>{html.escape(ui['disclaimer_lbl'])}:</strong> {html.escape(ui['disclaimer_txt'])}
  </div>
</article>
{gt_script}
"""




# ==============================================================================
# STANDALONE MEGA ORDER ENGINE (ONLY TOP 3 BIGGEST / LARGE-CAP ORDERS / DAY!)
# ==============================================================================
SA_SLUG_STOP_WORDS = {
    "the", "a", "an", "of", "for", "to", "in", "on", "at", "by", "from", "with", "into", "over",
    "and", "or", "its", "their", "this", "that", "has", "have", "ltd", "limited", "private", "pvt",
    "india", "company", "reg", "regulation", "intimation", "disclosure", "under", "bse", "nse",
    "today", "latest", "breaking", "news", "update", "updates", "market", "stock", "share",
    "report", "article", "details", "full", "check", "rs", "inr", "2025", "2026", "2027",
}

MIXED_SCRIPT_WORD_RE = re.compile(r"\S*(?:[A-Za-z][\u0900-\u0CFF]|[\u0900-\u0CFF][A-Za-z])\S*")


def is_mega_order_standalone_worthy(order_rec):
    """
    STRICT LARGE-CAP ONLY STANDALONE GATE:
      - ONLY Large Cap companies (Market Cap >= ₹20,000 Cr) with a MAJOR order (>= ₹100 Cr or major disclosed range)
        get a dedicated standalone post (max 3/day).
      - ALL Mid Cap, Small Cap, and smaller orders go strictly into the SINGLE Daily All-in-One Order Digest!
      - Any order published as Standalone is AUTOMATICALLY EXCLUDED from the Daily Digest (ZERO duplication!).
    """
    if not isinstance(order_rec, dict) or not order_rec.get("company_name"):
        return False, 0
    mcap = float(order_rec.get("market_cap_cr") or 0)
    cap_cat = str(order_rec.get("cap_category") or "").strip().lower()
    is_large_cap = (mcap >= STANDALONE_LARGE_CAP_MIN_CR) or (cap_cat == "large cap" and mcap == 0)
    if not is_large_cap:
        return False, 0

    val = float(order_rec.get("order_value_cr") or 0)
    tot = float(order_rec.get("total_project_value_cr") or val)
    eff_v = max(val, tot)
    range_txt = str(order_rec.get("order_value_range_text") or "")
    if eff_v <= 0 and range_txt:
        m_r = re.search(r"([0-9,]+(?:\.[0-9]+)?)", range_txt)
        if m_r:
            try:
                eff_v = float(m_r.group(1).replace(",", ""))
            except Exception:
                pass

    if eff_v >= STANDALONE_LARGE_CAP_ORDER_MIN_CR:
        score = 260 + min(100, int(eff_v // 50)) + (30 if mcap >= 100000 else (15 if mcap >= 50000 else 5))
        return True, score
    return False, 0


def sanitize_standalone_order_slug(raw_slug, order_rec, lang_code, now_ist, existing_month_slugs, other_lang_slug=""):
    """Short, permanent, focused ASCII slug per language (NO date clutter, distinct HI vs EN)."""
    co_clean = re.sub(r"\b(limited|ltd|private|pvt|india)\b", " ", str(order_rec.get("short_company_name") or order_rec.get("company_name") or ""), flags=re.I)
    co_toks = [w for w in re.sub(r"[^a-z0-9]+", " ", co_clean.lower()).split() if len(w) >= 2][:2]
    s_clean = re.sub(r"(?<=\d),(?=\d)", "", str(raw_slug or "").lower())
    toks = re.sub(r"[^a-z0-9\s-]", " ", s_clean).replace("-", " ").split()
    kept = list(co_toks)
    seen = set(kept)
    for w in toks:
        if not w or w in seen or w in SA_SLUG_STOP_WORDS:
            continue
        if re.fullmatch(r"20\d{2}", w) or re.fullmatch(r"\d{1,2}(?:st|nd|rd|th)", w):
            continue
        if len(w) < 2 and not w.isdigit():
            continue
        seen.add(w)
        kept.append(w)
        if len(kept) >= 6:
            break
    val_cr = float(order_rec.get("order_value_cr") or 0)
    if len(kept) <= len(co_toks):
        if val_cr >= 1:
            kept.extend([str(int(round(val_cr))), "crore" if lang_code == "hi" else "cr"])
        kept.append("naya-order" if lang_code == "hi" else "order-win")
    slug = re.sub(r"-{2,}", "-", "-".join(kept)).strip("-")[:54].rstrip("-")
    if lang_code == "hi" and other_lang_slug and slug == other_lang_slug:
        if "-cr-" in slug:
            slug = slug.replace("-cr-", "-crore-", 1)
        elif slug.endswith("-order-win"):
            slug = slug[:-len("-order-win")] + "-naya-order"
        elif slug.endswith("-order"):
            slug = slug[:-len("-order")] + "-bada-order"
        else:
            slug = f"{slug[:44].rstrip('-')}-naya-order"
    if slug in existing_month_slugs:
        slug = f"{slug[:48].rstrip('-')}-{now_ist.strftime('%d')}"
    return slug[:58].rstrip("-")


def verify_standalone_order_numbers(draft, order_rec, doc_text):
    """200/200 Python Numeric & JV Math Guard for standalone mega order articles."""
    errs = []
    art_blob = " ".join(
        [str(draft.get("seo_title") or ""), str(draft.get("meta_description") or ""), str(draft.get("intro_paragraph") or "")]
        + [str(x) for x in (draft.get("key_highlights") or [])]
        + [f"{s.get('heading','')} {s.get('body','')}" for s in (draft.get("sections") or []) if isinstance(s, dict)]
        + [str(x) for x in (draft.get("impact_points") or [])]
        + [f"{f.get('q','')} {f.get('a','')}" for f in (draft.get("faqs") or []) if isinstance(f, dict)]
    )
    if order_rec.get("jv_share_undisclosed") and float(order_rec.get("total_project_value_cr") or 0) > 0 and float(order_rec.get("market_cap_cr") or 0) > 0:
        fake_pct = round((float(order_rec["total_project_value_cr"]) / float(order_rec["market_cap_cr"])) * 100.0, 2)
        if f"{fake_pct:.2f}%" in art_blob or f"{fake_pct:.1f}%" in art_blob:
            errs.append(f"Do NOT cite {fake_pct:.2f}% Order/MCap ratio because JV company share % is not disclosed in the filing!")
    src_blob = (str(doc_text or "") + " " + json.dumps(order_rec, ensure_ascii=False)).replace(",", "")
    seen_nums = set()
    for m in re.finditer(r"(?:₹|Rs\.?|INR)\s*([0-9,]+(?:\.[0-9]+)?)\s*(?:crores?|cr\.?|करोड़)", art_blob, flags=re.I):
        raw_num = m.group(1).replace(",", "")
        if raw_num in seen_nums:
            continue
        seen_nums.add(raw_num)
        try:
            v = float(raw_num)
        except Exception:
            continue
        if v <= 0:
            continue
        cands = {raw_num, f"{v:.2f}".rstrip("0").rstrip("."), f"{v:.1f}".rstrip("0").rstrip("."), str(int(round(v))), str(int(v))}
        for mult in (10.0, 100.0, 10000000.0):
            mv = v * mult
            if mv >= 10:
                cands.add(str(int(round(mv))))
                cands.add(f"{mv:.2f}".rstrip("0").rstrip("."))
        if not any(re.search(rf"(?<!\d){re.escape(c)}(?!\d)", src_blob) for c in cands if len(c) >= 1):
            errs.append(f"Unverified figure '₹{raw_num} Cr/करोड़' not found in official filing — correct immediately!")
    return errs


def validate_standalone_order_article(draft, lang_code, order_rec, doc_text):
    errs = []
    lname = LANG_UI[lang_code]["name"]
    title = str(draft.get("seo_title") or "").strip()
    meta = str(draft.get("meta_description") or "").strip()
    intro = str(draft.get("intro_paragraph") or "").strip()
    highlights = [str(x).strip() for x in (draft.get("key_highlights") or []) if str(x).strip()]
    sections = [s for s in (draft.get("sections") or []) if isinstance(s, dict) and str(s.get("heading") or "").strip() and str(s.get("body") or "").strip()]
    faqs = [f for f in (draft.get("faqs") or []) if isinstance(f, dict) and str(f.get("q") or "").strip() and str(f.get("a") or "").strip()]

    max_t = 78 if lang_code == "en" else 94
    if len(title) < 30 or len(title) > max_t:
        errs.append(f"seo_title length ({len(title)}) must be 34-{max_t} chars.")
    if len(meta) < 90 or len(meta) > 158:
        errs.append(f"meta_description length ({len(meta)}) must be 96-152 chars.")
    if len(intro) < 40:
        errs.append("intro_paragraph is too short.")
    if len(highlights) < 3:
        errs.append("Include 3-4 crisp verified key_highlights.")
    if len(sections) < 3 or len(sections) > 4:
        errs.append("Write exactly 3-4 crisp, focused sub-sections (no bloat!).")
    if sum(1 for s in sections if "?" in str(s.get("heading") or "")) < 2:
        errs.append("At least 2 section headings must be natural human investor questions ending with '?'.")
    total_words = len(intro.split()) + sum(len(str(s.get("body") or "").split()) for s in sections)
    if total_words < 200:
        errs.append(f"Article too thin ({total_words} words) — target crisp 330-450 words.")
    elif total_words > 620:
        errs.append(f"Article unnecessarily long ({total_words} words) — trim fluff to 340-460 words.")
    if len(faqs) < 3:
        errs.append("Include 3 specific company FAQs.")

    blob = " ".join(
        [title, meta, intro, str(draft.get("impact_box_title") or "")]
        + highlights
        + [f"{s.get('heading','')} {s.get('body','')}" for s in sections]
        + [str(x) for x in (draft.get("impact_points") or [])]
        + [f"{f.get('q','')} {f.get('a','')}" for f in faqs]
    )
    if blob.count("—") > 1:
        errs.append("Keep at most 1 em-dash ('—').")
    m_ai = STRICT_ZERO_AI_BOT_RE.search(blob)
    if m_ai:
        errs.append(f"Forbidden AI/Bot word '{m_ai.group(0)}' detected — remove completely!")
    hits = [p for p in BANNED_AI_AND_SEBI_PHRASES if p in blob.lower()]
    if hits:
        errs.append(f"Banned AI/SEBI phrases found: {hits[:5]}")
    if ARABIC_URDU_RE.search(blob) or UNSUPPORTED_SCRIPT_RE.search(blob):
        errs.append(f"Foreign/unsupported script detected in {lname}.")
    if lang_code == "hi":
        mixed = MIXED_SCRIPT_WORD_RE.findall(blob)
        if mixed:
            errs.append(f"Mixed-script word(s): {mixed[:4]}.")
        if re.search(r"\d\s+Cr\b", blob):
            errs.append("Use 'करोड़' instead of English 'Cr' in Hindi text.")
        if re.search(r"\b\d+\s*(?:months?|years?|days?)\b", blob, flags=re.I):
            errs.append("Use 'महीने/साल/दिन' in Hindi text.")
        hi_c = len(re.findall(f"[{SCRIPT_RANGES['hi']}]", blob))
        lat_c = len(re.findall(r"[A-Za-z]", blob))
        if hi_c < 300 or (hi_c / max(hi_c + lat_c, 1)) < 0.48:
            errs.append("Hindi article has too much English — write naturally in Hindi!")
    errs.extend(verify_standalone_order_numbers(draft, order_rec, doc_text)[:3])
    return errs


def generate_standalone_order_lang(order_rec, doc_text, lang_code, date_display, en_title_ref=""):
    lname = LANG_UI[lang_code]["name"]
    val_disp = format_order_value_for_lang(order_rec, lang_code)
    tl_disp = localize_timeline(order_rec.get("execution_timeline"), lang_code)

    if lang_code == "en":
        style_guide = """
ENGLISH EDITORIAL STYLE (Senior Mint / Economic Times Mumbai Desk Reporter):
- Crisp, active-voice Indian business English. Lead sentence 1 straight with company name, exact ₹ order value, client, and core scope.
- Strictly TIGHT & FOCUSED (~340-440 words across intro + 3 short sub-sections). ZERO bloat, ZERO repetition!
- Use 3 sub-sections where at least 2 headings are natural human investor questions ending with '?' (e.g., "What work does the contract cover?", "How big is this order relative to market cap?", "What is the execution timeline?").
- `url_slug`: Short, sharp 3-5 word English slug focused on company & order (NO date/year, e.g., `larsen-toubro-2500-cr-grid-order`).
"""
    else:
        style_guide = f"""
HINDI EDITORIAL STYLE (Independent Dainik Bhaskar / Moneycontrol Hindi Reporter — NOT a translation of English!):
- Write a FRESH, natural conversational Hindi headline, opening hook, and flow tailored for Hindi Google & Discover readers!
  (English headline was: "{en_title_ref}" — do NOT translate word-for-word; craft a genuinely distinct, punchy Hindi headline!)
- Strictly TIGHT & FOCUSED (~330-430 words across intro + 3 short sub-sections). ZERO unnecessary stretching, ZERO textbook Sanskritized Hindi!
- Use 3 sub-sections where at least 2 headings are natural everyday Hindi questions ending with '?' (e.g., "इस नए ऑर्डर में कंपनी को क्या काम करना है?", "मार्केट कैप के मुकाबले यह ऑर्डर कितना बड़ा है?", "प्रोजेक्ट कितने समय में पूरा होगा?").
- Always write 'करोड़' (NEVER 'Cr') and 'महीने/साल/दिन' in Hindi prose; keep digits in 0-9 and official company names & acronyms (JV, EPC, LoA, O&M, NSE, BSE) clean in English.
- `url_slug`: Short, sharp 3-5 word HINDI-SEARCH-FOCUSED Romanized ASCII slug (DIFFERENT from English slug, NO date/year, e.g., `larsen-toubro-2500-crore-naya-order`).
"""

    locked_order_json = {
        "company_name": order_rec["company_name"],
        "short_company_name": order_rec["short_company_name"],
        "cap_category": order_rec["cap_category"],
        "market_cap_cr": order_rec["market_cap_cr"],
        "order_value_display": val_disp,
        "order_value_cr": order_rec["order_value_cr"],
        "total_project_value_cr": order_rec.get("total_project_value_cr") or order_rec["order_value_cr"],
        "is_jv_or_consortium": bool(order_rec.get("is_jv_or_consortium")),
        "company_share_pct": order_rec.get("company_share_pct"),
        "jv_share_undisclosed": bool(order_rec.get("jv_share_undisclosed")),
        "order_to_mcap_pct": order_rec.get("ratio_pct"),
        "client_name": order_rec.get("client_name", "-"),
        "execution_timeline": tl_disp,
        "order_nature": order_rec.get("order_nature", "Domestic"),
        "order_value_range_text": order_rec.get("order_value_range_text", ""),
        "gst_status": order_rec.get("gst_status", "-"),
        "related_party": order_rec.get("related_party", "-"),
        "scope_summary": order_rec.get("scope_summary", ""),
    }

    prompt = f"""
You are Sachin Patel, financial editor of Market Munafa, writing a dedicated, 100% HUMAN-WRITTEN corporate order-win report for {date_display} in {lname}.

{style_guide}

NON-NEGOTIABLE 200/200 ACCURACY, COMPLETE DETAILS & ZERO-AI RULES:
1. ZERO AI / BOT WORDS: Never use AI, bot, automated, algorithm, delve, robust, pivotal, bolsters, underscores, moreover, furthermore, additionally, notably, in conclusion, looking ahead, in this article, इसके अलावा, गौरतलब है कि, निष्कर्ष के तौर पर, कुल मिलाकर, आइए जानते हैं.
2. COMPLETE VERIFIED DETAILS FROM PDF/XBRL/XML (WRITE LIKE A REAL SENIOR REPORTER!):
   - Read EVERY line and table row in COMPLETE OFFICIAL EXCHANGE FILING below — report the exact project scope, plant/site location, awarding client, order value/range, GST status (excluding/including GST if stated), domestic vs international nature, execution timeline, JV/consortium share, and related-party disclosure naturally in clear human prose!
   - If the filing uses technical contract terms like LNTP (Limited Notice to Proceed), LoA, or EPC, NEVER dump cryptic abbreviations like "LNTP" into `seo_title` — use plain reader-friendly words in the headline (e.g. "BHEL Wins ₹100–150 Cr Odisha Power Plant Order From OPGCL") and clearly explain what LNTP/LoA means in the body!
   - ALWAYS use **`₹`** (NEVER `Rs` or `Rs.`) and keep well-known company acronyms in ALL CAPS (`BHEL`, `HAL`, `BEL`, `NTPC`, `ONGC`, `RVNL`, `OPGCL`, `SBI` — NEVER `Bhel`!).
   - If `is_jv_or_consortium` is true and `jv_share_undisclosed` is true, clearly state it is a JV total value without disclosed company % share — NEVER quote Order/MCap % on the full JV total!
3. ZERO SEBI VIOLATIONS: Strictly NO buy/sell calls, NO target prices, NO stop-loss, NO stock price forecasts.
4. Keep paragraphs crisp (2-3 lines each) and rich in verified facts — target ~400-520 words across intro + 3-4 sub-sections.

VERIFIED ORDER FACTS (LOCKED BY PYTHON MATH):
{json.dumps(locked_order_json, ensure_ascii=False, indent=2)}

COMPLETE OFFICIAL EXCHANGE FILING (PDF/XML/XBRL):
{doc_text[:14000]}

Return ONLY valid JSON:
{{
  "seo_title": "Punchy human headline (36-72 chars EN / 38-88 chars HI)",
  "url_slug": "short-3-to-5-word-focused-slug-no-date",
  "meta_description": "Complete 102-148 char newsroom standfirst naming company, ₹ value, and client",
  "intro_paragraph": "Crisp 2-3 sentence direct journalist lead",
  "key_highlights": ["Verified 1-line highlight 1", "Verified 1-line highlight 2", "Verified 1-line highlight 3"],
  "sections": [
    {{"heading": "Natural human question heading ending with ?", "body": "Crisp 80-115 word factual explanation (2 short paragraphs separated by \\n\\n)"}},
    {{"heading": "Natural human question heading ending with ?", "body": "Crisp 80-115 word factual explanation"}},
    {{"heading": "Crisp sub-heading or question?", "body": "Crisp 75-105 word factual explanation"}}
  ],
  "impact_box_title": "Natural question heading in {lname}",
  "impact_points": ["Strictly factual shareholder takeaway 1", "Strictly factual takeaway 2"],
  "faqs": [
    {{"q": "Real investor search question starting with company name?", "a": "Direct 1-2 sentence verified answer"}},
    {{"q": "Second real investor question?", "a": "Direct 1-2 sentence verified answer"}},
    {{"q": "Third real investor question?", "a": "Direct 1-2 sentence verified answer"}}
  ]
}}
"""
    draft = clean_human_text(
        call_gemini_parsed_json(prompt, temperature=0.32, models=WRITE_MODELS, max_attempts=3, label=f"SA-ORD-{lang_code.upper()}"),
        lang_hint=lang_code,
    )
    for rnd in range(1, MAX_FIX_ROUNDS + 1):
        errs = validate_standalone_order_article(draft, lang_code, order_rec, doc_text)
        if not errs:
            return draft
        print(f"   🔧 [SA-ORD-{lang_code.upper()}] Polish round {rnd}/{MAX_FIX_ROUNDS}: {errs[:2]}")
        err_lines = "\n- ".join(errs)
        fix_prompt = f"""
Fix EVERY issue below in this {lname} order-win article JSON. Keep 200/200 numeric accuracy against VERIFIED ORDER FACTS, concise length (~340-440 words), natural question headings, and ZERO AI/bot words.

ISSUES:
- {err_lines}

VERIFIED ORDER FACTS:
{json.dumps(locked_order_json, ensure_ascii=False)}

CURRENT JSON:
{json.dumps(draft, ensure_ascii=False)}

Return ONLY the fixed valid JSON.
"""
        try:
            fixed = clean_human_text(
                call_gemini_parsed_json(fix_prompt, temperature=0.18, models=WRITE_MODELS, max_attempts=2, label=f"SA-ORD-FIX-{lang_code.upper()}"),
                lang_hint=lang_code,
            )
            if isinstance(fixed, dict) and fixed.get("sections"):
                draft = fixed
        except Exception:
            break
    return draft


def build_standalone_order_html(lang_code, draft, order_rec, now_ist, daily_digest_url, related_posts, uid_short):
    ui = LANG_UI[lang_code]
    now_iso = now_ist.isoformat(timespec="seconds")
    ist_disp = now_ist.strftime("%B %d, %Y, %I:%M %p IST")
    title = str(draft["seo_title"]).strip()
    desc = str(draft.get("meta_description") or title).strip()[:155]
    intro = str(draft["intro_paragraph"]).strip()
    highlights = [str(h).strip() for h in (draft.get("key_highlights") or []) if str(h).strip()][:4]
    sections = [s for s in (draft.get("sections") or []) if isinstance(s, dict) and s.get("heading") and s.get("body")]
    impact_title = str(draft.get("impact_box_title") or ("शेयरधारकों के लिए इसके क्या मायने हैं?" if lang_code == "hi" else "What Should Shareholders Track Next?")).strip()
    impact_pts = [str(p).strip() for p in (draft.get("impact_points") or []) if str(p).strip()][:3]
    faqs = [f for f in (draft.get("faqs") or []) if isinstance(f, dict) and f.get("q") and f.get("a")][:4]
    hero_ph = "__MM_THUMB_URL__"

    news_schema = json.dumps({
        "@context": "https://schema.org",
        "@type": "NewsArticle",
        "headline": title[:110],
        "description": desc[:160],
        "articleSection": "Indian Stock Market",
        "inLanguage": ui["in_lang"],
        "isAccessibleForFree": True,
        "about": [{"@type": "Organization", "name": order_rec["company_name"]}],
        "mainEntityOfPage": {"@type": "WebPage", "@id": f"__MM_URL_{lang_code.upper()}__"},
        "image": [
            {"@type": "ImageObject", "url": hero_ph, "width": 1280, "height": 720, "representativeOfPage": True},
            hero_ph,
        ],
        "datePublished": now_iso,
        "dateModified": now_iso,
        "author": {"@type": "Person", "name": AUTHOR_NAME, "url": f"{SITE_BASE_URL}/about"},
        "publisher": {"@type": "Organization", "name": "Market Munafa", "url": SITE_BASE_URL, "logo": {"@type": "ImageObject", "url": SITE_LOGO_URL}},
    }, ensure_ascii=False)

    valid_faq_entities = [
        {
            "@type": "Question",
            "name": re.sub(r"^(?:Q|प्र|પ્ર)\s*[:：]\s*", "", str(f["q"]).strip(), flags=re.I),
            "acceptedAnswer": {"@type": "Answer", "text": str(f["a"]).strip()},
        }
        for f in faqs
    ]
    faq_schema_tag = (
        f'<script type="application/ld+json">{json.dumps({"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": valid_faq_entities}, ensure_ascii=False)}</script>'
        if valid_faq_entities else ""
    )

    locked_ents = [order_rec["company_name"], order_rec["short_company_name"], order_rec.get("client_name", "")]
    gt_css, langbar_html, gt_script = build_mm_translator_css_and_bar(
        article_dom_id=f"mm-sa-order-{uid_short}-{lang_code}",
        lang_code=lang_code,
        active_langs=ACTIVE_LANGS,
        live_langs=ACTIVE_LANGS,
        locked_entities=locked_ents,
    )

    val_disp = format_order_value_for_lang(order_rec, lang_code)
    tl_disp = localize_timeline(order_rec.get("execution_timeline"), lang_code)
    nat_disp = ui["international"] if "inter" in str(order_rec.get("order_nature", "")).lower() else ui["domestic"]
    is_jv = bool(order_rec.get("is_jv_or_consortium"))
    jv_undisc = bool(order_rec.get("jv_share_undisclosed"))
    val_lbl = ui["lbl_jv_share"] if (is_jv and not jv_undisc and order_rec.get("company_share_pct")) else (ui["lbl_jv_total"] if is_jv else ui["lbl_value"])

    snap_rows = [
        (ui["th_company"], f"{order_rec['company_name']} ({order_rec.get('cap_category', 'Listed')})"),
        (val_lbl, val_disp),
    ]
    if is_jv and not jv_undisc and float(order_rec.get("total_project_value_cr") or 0) > float(order_rec.get("order_value_cr") or 0):
        snap_rows.append((ui["lbl_jv_total"], format_cr_localized(order_rec["total_project_value_cr"], lang_code)))
    snap_rows.extend([
        (ui["lbl_client"], order_rec.get("client_name", "-")),
        (ui["lbl_timeline"], tl_disp),
        (ui["lbl_nature"], nat_disp),
    ])
    if float(order_rec.get("market_cap_cr") or 0) > 0:
        snap_rows.append((ui["lbl_mcap"], format_cr_localized(order_rec["market_cap_cr"], lang_code, decimals=0)))
    if is_jv and jv_undisc:
        snap_rows.append((ui["lbl_ratio"], ui["jv_share_pending"]))
    elif order_rec.get("ratio_pct"):
        snap_rows.append((ui["lbl_ratio"], f"{float(order_rec['ratio_pct']):.2f}%"))

    tbl_rows_html = "".join(
        f"<tr><td><strong>{html.escape(k)}</strong></td><td class='notranslate' translate='no'>{html.escape(v)}</td></tr>"
        for k, v in snap_rows
    )
    hl_title = "ऑर्डर की बड़ी बातें एक नज़र में" if lang_code == "hi" else "Key Order Highlights"
    tbl_title = "आधिकारिक फाइलिंग के सत्यापित आंकड़े" if lang_code == "hi" else "Verified Order Snapshot (NSE/BSE Filing)"
    th_p = "विवरण" if lang_code == "hi" else "Parameter"
    th_v = "सत्यापित जानकारी" if lang_code == "hi" else "Official Detail"
    roundup_lbl = "आज के सभी कॉर्पोरेट ऑर्डर एक साथ पढ़ें" if lang_code == "hi" else "Read Today's All Corporate Order Wins Round-Up"

    highlights_html = ""
    if highlights:
        hl_li = "".join(f"<li style='margin-bottom:7px;'>{html.escape(h)}</li>" for h in highlights)
        highlights_html = f"""
  <div class="mm-kp-box" style="background:#f8fafc; border:1px solid #e2e8f0; border-left:4px solid #15803d; border-radius:10px; padding:15px 18px; margin:18px 0 22px 0;">
    <div style="font-size:16px; font-weight:800; color:#0f172a; margin-bottom:9px;">{html.escape(hl_title)}</div>
    <ul style="margin:0; padding-left:20px; font-size:15px; color:#1e293b; line-height:1.72;">{hl_li}</ul>
  </div>"""

    sec_blocks = []
    for s in sections:
        paras = [p.strip() for p in re.split(r"\n\s*\n|\n", str(s["body"]).strip()) if p.strip()]
        p_html = "".join(f'<p style="font-size:15.5px; color:#1e293b; line-height:1.82; margin:0 0 13px 0;">{html.escape(p)}</p>' for p in paras)
        sec_blocks.append(f"""
  <h2 style="color:#0f172a; font-size:20px; margin:24px 0 10px 0; border-left:4px solid #15803d; padding-left:11px; line-height:1.38;">{html.escape(str(s['heading']).strip())}</h2>
  {p_html}""")
    sections_html = "".join(sec_blocks)

    impact_html = ""
    if impact_pts:
        imp_li = "".join(f"<li style='margin-bottom:7px;'>{html.escape(p)}</li>" for p in impact_pts)
        impact_html = f"""
  <div class="mm-kp-box" style="background:#f8fafc; border:1px solid #cbd5e1; border-left:4px solid #15803d; border-radius:10px; padding:15px 18px; margin:22px 0;">
    <div style="font-size:16px; font-weight:800; color:#0f172a; margin-bottom:8px;">{html.escape(impact_title)}</div>
    <ul style="margin:0; padding-left:20px; font-size:14.8px; color:#1e293b; line-height:1.72;">{imp_li}</ul>
  </div>"""

    filing_link_html = ""
    if order_rec.get("filing_url"):
        filing_link_html = (
            f' &nbsp;|&nbsp; <a href="{html.escape(order_rec["filing_url"], quote=True)}" target="_blank" rel="noopener noreferrer nofollow" '
            f'style="color:#b91c1c; font-weight:700; text-decoration:none; white-space:nowrap;">&#128196; {html.escape(ui["lbl_filing"])} &rarr;</a>'
        )
    filing_box = f"""
  <p style="font-size:13.5px; color:#475569; margin:18px 0 22px 0; padding:11px 14px; background:#f8fafc; border-radius:8px; border:1px solid #e2e8f0;" class="mm-kp-box">
    <strong>{html.escape(ui['lbl_filing'])}:</strong> {html.escape(order_rec.get('source', 'NSE/BSE Filing'))}{filing_link_html}
  </p>"""

    faq_cards_list = []
    for f in faqs:
        q_clean = re.sub(r"^(?:Q|प्र|પ્ર)\s*[:：]\s*", "", str(f["q"]), flags=re.I).strip()
        faq_cards_list.append(
            f"<div class='mm-kp-box' style='background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:13px 15px; margin-bottom:10px;'>"
            f"<h3 style='margin:0 0 6px 0; font-size:15.5px; font-weight:700; color:#0f172a;'>{html.escape(ui['q_prefix'])} {html.escape(q_clean)}</h3>"
            f"<p style='margin:0; color:#334155; font-size:14.5px; line-height:1.7;'>{html.escape(str(f['a']))}</p></div>"
        )
    faq_cards = "".join(faq_cards_list)

    rel_links = []
    if daily_digest_url:
        rel_links.append(f"<li style='margin-bottom:7px;'><a href='{html.escape(daily_digest_url, quote=True)}' style='color:#b91c1c; font-weight:700; text-decoration:none;'>{html.escape(roundup_lbl)}</a></li>")
    for rp in (related_posts or [])[:2]:
        rp_langs = rp.get("langs") if isinstance(rp.get("langs"), dict) else {}
        rp_loc = rp_langs.get(lang_code) if isinstance(rp_langs.get(lang_code), dict) else {}
        rp_u = str(rp_loc.get("url") or rp.get("url") or "").strip()
        rp_t = str(rp_loc.get("title") or rp.get("title") or "").strip()
        if rp_u.startswith("/"):
            rp_u = f"{SITE_BASE_URL}{rp_u}"
        if rp_u and rp_t and rp_u != daily_digest_url:
            rel_links.append(f"<li style='margin-bottom:7px;'><a href='{html.escape(rp_u, quote=True)}' style='color:#b91c1c; font-weight:700; text-decoration:none;'>{html.escape(rp_t)}</a></li>")

    esc_title = html.escape(title, quote=True)
    return f"""
<script type="application/ld+json">{news_schema}</script>
{faq_schema_tag}
<style>
{gt_css}
  body.dark-mode .mm-sa-art {{ color:#e2e8f0 !important; }}
  body.dark-mode .mm-sa-art p, body.dark-mode .mm-sa-art li {{ color:#cbd5e1 !important; }}
  body.dark-mode .mm-sa-art h2, body.dark-mode .mm-sa-art h3 {{ color:#f8fafc !important; }}
  body.dark-mode .mm-sa-art .mm-kp-box, body.dark-mode .mm-sa-art .mm-disclaimer {{ background:#161d28 !important; border-color:#253041 !important; color:#cbd5e1 !important; }}
  body.dark-mode .mm-sa-art .mm-kp-box div, body.dark-mode .mm-sa-art .mm-kp-box h3, body.dark-mode .mm-sa-art .mm-kp-box strong {{ color:#f8fafc !important; }}
  body.dark-mode .mm-sa-art .mm-also-read {{ background:#1b151a !important; border-color:#4c1d24 !important; border-left-color:#ef4444 !important; }}
  body.dark-mode .mm-sa-art .mm-also-read div {{ color:#f8fafc !important; }}
  body.dark-mode .mm-sa-art .mm-also-read a, body.dark-mode .mm-sa-art .mm-kp-box a {{ color:#f87171 !important; }}
</style>
<article id="mm-sa-order-{uid_short}-{lang_code}" class="mm-sa-art" data-writing-style="{lang_code}-independent-order" style="font-family: {ui['font_css']}; line-height: 1.82; color: #1e293b;">
  <figure style="text-align:center; margin:0 0 16px 0;">
    <img src="{hero_ph}" alt="{esc_title}" title="{esc_title}" width="1280" height="720" loading="eager" fetchpriority="high" style="width:100%; max-width:820px; height:auto; border-radius:12px; box-shadow:0 4px 16px rgba(15,23,42,0.10);" />
    <figcaption style="font-size:12.5px; color:#64748b; margin-top:6px;">{esc_title} | Market Munafa</figcaption>
  </figure>
  <p style="font-size:13px; color:#64748b; text-align:center; margin:0 0 14px 0;">
    <a href="{SITE_BASE_URL}/about" style="color:#0f172a; font-weight:700; text-decoration:none;">{html.escape(AUTHOR_NAME)}</a> &nbsp;&bull;&nbsp; <time datetime="{now_iso}">{ist_disp}</time>
  </p>
  {langbar_html}
  <p style="font-size:16.2px; color:#0f172a; line-height:1.82; margin-bottom:18px; font-weight:500;">{html.escape(intro)}</p>
  {highlights_html}
  <h2 style="color:#0f172a; font-size:19.5px; margin:20px 0 10px 0; border-left:4px solid #15803d; padding-left:10px;">{html.escape(tbl_title)}</h2>
  <div class="mm-table-wrap">
    <table>
      <thead><tr><th>{html.escape(th_p)}</th><th>{html.escape(th_v)}</th></tr></thead>
      <tbody>{tbl_rows_html}</tbody>
    </table>
  </div>
  {sections_html}
  {impact_html}
  {filing_box}
  {f'<div style="margin:26px 0 18px 0;"><h2 style="color:#0f172a; font-size:20px; margin:0 0 12px 0; border-left:4px solid #15803d; padding-left:10px;">{html.escape(ui["faq_title"])}</h2>{faq_cards}</div>' if faq_cards else ''}
  <div class="mm-also-read" style="margin-top:24px; padding:16px 18px; background:#fffafa; border:1px solid #fecaca; border-left:4px solid #b91c1c; border-radius:8px;">
    <div style="font-size:16px; font-weight:800; color:#0f172a; margin-bottom:10px;">{html.escape(ui['also_read'])}</div>
    <ul style="margin:0; padding-left:20px; line-height:1.75;">
      {"".join(rel_links)}
      <li style="margin-bottom:6px;"><a href="{SITE_BASE_URL}/orders" style="color:#b91c1c; font-weight:700; text-decoration:none;">{html.escape(ui['tracker_link'])}</a></li>
      <li style="margin-bottom:6px;"><a href="{SITE_BASE_URL}/results" style="color:#b91c1c; font-weight:700; text-decoration:none;">{html.escape(ui['results_link'])}</a></li>
      <li><a href="{SITE_BASE_URL}/live-buying" style="color:#b91c1c; font-weight:700; text-decoration:none;">{html.escape(ui['live_link'])}</a></li>
    </ul>
  </div>
  <hr style="margin:22px 0; border:0; border-top:1px solid #e2e8f0;" />
  <div class="mm-disclaimer" style="background:#f8fafc; padding:13px 16px; border-radius:8px; border:1px solid #e2e8f0; font-size:13px; color:#475569;">
    <strong>{html.escape(ui['disclaimer_lbl'])}:</strong> {html.escape(ui['disclaimer_txt'])}
  </div>
</article>
{gt_script}
"""


def publish_standalone_mega_orders(all_today_orders, doc_cache_by_id, daily_state, history, now_ist, date_display, recent_posts):
    """
    Publishes dedicated permanent standalone EN + HI articles ONLY for today's TOP 3 BIGGEST / LARGE-CAP order wins!
    All other verified orders stay neatly inside the SINGLE Daily All-in-One Order Digest post.
    """
    if not ENABLE_STANDALONE_ORDERS:
        return 0
    published_list = list(daily_state.get("standalone_published") or [])
    already_today = len(published_list)
    remaining_today = max(0, MAX_STANDALONE_ORDERS_PER_DAY - already_today)
    if remaining_today <= 0:
        print(f"ℹ️ Standalone mega order cap reached today ({already_today}/{MAX_STANDALONE_ORDERS_PER_DAY}).")
        return 0

    done_sa_uids = set(history.get("standalone_uids") or [])
    done_companies_today = {re.sub(r"[^a-z0-9]+", "", str(x.get("company_name") or "").lower()) for x in published_list if isinstance(x, dict)}
    ym_tag = f"/posts/{now_ist.year}/{now_ist.month:02d}/"
    existing_month_slugs = set()
    for rp in (recent_posts or []):
        if not isinstance(rp, dict):
            continue
        for u_raw in [rp.get("url")] + [(v.get("url") if isinstance(v, dict) else "") for v in (rp.get("langs") or {}).values()]:
            u = str(u_raw or "").strip()
            if ym_tag in u:
                sl = re.sub(r"\.html?$", "", u.rstrip("/").rsplit("/", 1)[-1], flags=re.I).lower()
                if sl:
                    existing_month_slugs.add(sl)

    cands = []
    for o in (all_today_orders or []):
        oid = str(o.get("id") or "")
        if not oid or oid in done_sa_uids:
            continue
        co_norm = re.sub(r"[^a-z0-9]+", "", str(o.get("company_name") or "").lower())
        if co_norm in done_companies_today:
            continue
        worthy, qscore = is_mega_order_standalone_worthy(o)
        if not worthy:
            continue
        cands.append((qscore, o))

    if not cands:
        print("ℹ️ No new Large-Cap / Mega Order wins pending for standalone articles right now.")
        return 0

    cands.sort(key=lambda x: (x[0], float(x[1].get("market_cap_cr") or 0), float(x[1].get("order_value_cr") or 0)), reverse=True)
    to_publish, seen_cos = [], set()
    for qscore, o in cands:
        ck = re.sub(r"[^a-z0-9]+", "", str(o.get("company_name") or "").lower())
        if ck in seen_cos:
            continue
        seen_cos.add(ck)
        to_publish.append((qscore, o))
        if len(to_publish) >= min(remaining_today, MAX_STANDALONE_ORDERS_PER_RUN):
            break

    published_now = 0
    for qscore, order_rec in to_publish:
        if not GEMINI_LIMITER.can_call(len(ACTIVE_LANGS)):
            print("🛑 Insufficient Gemini quota left for standalone mega order article.")
            break
        oid = order_rec["id"]
        doc_text = doc_cache_by_id.get(oid) or ""
        if len(doc_text) < 120 and order_rec.get("filing_url"):
            doc_text = extract_filing_document_text(order_rec["filing_url"])
        if len(doc_text) < 120:
            doc_text = str(order_rec.get("scope_summary") or "")

        uid_short = hashlib.md5(oid.encode()).hexdigest()[:8]
        print(f"\n🚀 Writing Standalone Mega Order Article [{order_rec['company_name']}] ({order_rec.get('cap_category')} | {order_rec.get('order_value_display')})...")

        lang_payloads = {}
        en_draft = None
        en_slug_final = ""
        hi_slug_final = ""
        try:
            ordered_lcs = ["en"] + [lc for lc in ACTIVE_LANGS if lc != "en"] if "en" in ACTIVE_LANGS else list(ACTIVE_LANGS)
            for lc in ordered_lcs:
                print(f"   📝 [SA-ORD-{lc.upper()}] Drafting independent 100% human {LANG_UI[lc]['name']} order report...")
                draft = generate_standalone_order_lang(
                    order_rec, doc_text, lc, date_display,
                    en_title_ref=str((en_draft or {}).get("seo_title") or ""),
                )
                if lc == "en":
                    en_draft = draft
                    en_slug_final = sanitize_standalone_order_slug(
                        draft.get("url_slug") or draft.get("seo_title") or "",
                        order_rec, "en", now_ist, existing_month_slugs,
                    )
                    existing_month_slugs.add(en_slug_final)
                    lc_slug = en_slug_final
                else:
                    lc_slug = sanitize_standalone_order_slug(
                        draft.get("url_slug") or "",
                        order_rec, lc, now_ist, existing_month_slugs, other_lang_slug=en_slug_final,
                    )
                    existing_month_slugs.add(lc_slug)
                    if lc == "hi":
                        hi_slug_final = lc_slug

                lc_digest_url = f"{SITE_BASE_URL}/{'' if lc == 'en' else lc + '/'}posts/{now_ist.year}/{now_ist.month:02d}/{get_daily_order_slug_for_lang(lc, now_ist)}"
                art_html = build_standalone_order_html(lc, draft, order_rec, now_ist, lc_digest_url, recent_posts, uid_short)
                lang_payloads[lc] = {
                    "title": draft["seo_title"],
                    "slug": lc_slug,
                    "body_html": art_html,
                    "description": str(draft.get("meta_description") or draft["seo_title"])[:155],
                }
                time.sleep(1.0)
        except Exception as exc:
            print(f"   ⚠️ Standalone order generation failed for {order_rec['company_name']}: {exc}")
            continue

        co_disp = clean_short_company_name(order_rec["short_company_name"], max_len=24)
        val_show = format_order_value_for_lang(order_rec, "en")
        val_sub = f"Order Value: {val_show} | {order_rec.get('cap_category', 'Large Cap')}" if val_show != "-" else f"Large Cap Order Win ({date_display})"
        sector_ctx = f"{str((en_draft or {}).get('seo_title') or '')} {order_rec.get('scope_summary', '')[:120]}".strip()
        local_thumb = create_editorial_news_thumbnail(
            company_name=co_disp,
            headline=sector_ctx or f"{co_disp} Order Win",
            badge_text="LARGE CAP | MEGA ORDER",
            sub_info=val_sub,
            slug_id=f"sa_ord_{uid_short}",
            exchange="NSE/BSE",
        )

        pub_res = publish_multilingual_to_website(
            lang_payloads=lang_payloads,
            labels=["ORDER WINS", "MARKET NEWS"],
            thumb_url="",
            local_thumb_path=local_thumb,
            custom_slug=en_slug_final,
            auto_redirect=False,
        )

        # Point /orders/data.json tracker entry for this mega order to its dedicated standalone article!
        order_rec["article_url"] = pub_res.get("url") or order_rec.get("article_url")
        order_rec["standalone_url"] = pub_res.get("url") or ""
        try:
            update_order_tracker(order_rec)
        except Exception:
            pass

        daily_state.setdefault("standalone_published", []).append({
            "id": oid,
            "company_name": order_rec["company_name"],
            "en_title": str((lang_payloads.get("en") or {}).get("title") or order_rec["company_name"]),
            "hi_title": str((lang_payloads.get("hi") or {}).get("title") or order_rec["company_name"]),
            "en_slug": en_slug_final,
            "hi_slug": hi_slug_final,
            "en_url": pub_res.get("url", ""),
            "hi_url": (pub_res.get("urls") or {}).get("hi", ""),
        })
        save_daily_digest_state(daily_state)

        history.setdefault("standalone_uids", []).append(oid)
        save_history(history)
        published_now += 1
        print(f"   🎉 Published Permanent Mega Order Post #{already_today + published_now}/{MAX_STANDALONE_ORDERS_PER_DAY}:")
        for lc, u in (pub_res.get("urls") or {"en": pub_res.get("url")}).items():
            print(f"      🔗 [{lc.upper()}] {u}")

    return published_now

# ================= MAIN DAILY DIGEST EXECUTION =================
def main():
    now_ist = get_ist_now()
    today_str = now_ist.strftime("%Y-%m-%d")
    date_display = now_ist.strftime("%d %b %Y")

    history = load_history()
    history_keys = set(history["keys"])
    recent_posts = fetch_existing_posts(limit=60)
    existing_orders = fetch_existing_orders_data()
    daily_state = load_daily_digest_state(existing_orders=existing_orders)
    daily_slug = daily_state["slug"]
    daily_post_base_url = f"{SITE_BASE_URL}/posts/{now_ist.year}/{now_ist.month:02d}/{daily_slug}"

    print(f"📰 Daily Order Wins Digest [{date_display}] | Slug: {daily_slug} | Already collected today: {len(daily_state['orders'])}")
    print(f"🌐 Languages: {', '.join(lc.upper() for lc in ACTIVE_LANGS)} | Gemini Quota Left: {GEMINI_LIMITER.remaining_today()}/{GEMINI_MAX_PER_DAY}")

    # 1. Scan all official NSE & BSE filings from today
    candidates = []
    for feed_info in FEEDS:
        print(f"📡 Scanning today's official ORDER filings from: {feed_info['name']}...")
        for entry in fetch_official_feed(feed_info)[:250]:
            if not is_today_ist(entry):
                continue
            title = strip_html(entry.get("title", "")).strip()
            link = str(entry.get("link", "")).strip()
            summary = strip_html(entry.get("summary", "") or entry.get("description", ""))
            subcat = str(entry.get("subcat") or "").strip()
            if not title or not link or not is_order_win_filing(title, summary, subcat=subcat):
                continue
            uid = hashlib.md5(f"{title}|{link}".encode()).hexdigest()
            if uid in history_keys or is_filing_url_already_tracked(link, existing_orders, daily_state["orders"]):
                continue
            candidates.append({
                "source": feed_info["name"],
                "title": title,
                "link": link,
                "summary": summary,
                "scrip_code": str(entry.get("scrip_code") or "").strip(),
                "uid": uid,
                "dt": get_entry_dt(entry),
            })

    candidates.sort(key=lambda x: x["dt"], reverse=True)
    print(f"🔎 Found {len(candidates)} new candidate order filings to verify.")

    new_orders_added = 0
    doc_cache_by_id = {}
    for item in candidates:
        if new_orders_added >= MAX_NEW_ORDERS_PER_RUN:
            break
        if not GEMINI_LIMITER.can_call(len(ACTIVE_LANGS) + 2):
            print("🛑 Preserving remaining Gemini quota for digest publishing.")
            break

        title, link, summary, source, uid = item["title"], item["link"], item["summary"], item["source"], item["uid"]
        raw_company = extract_company_prefix_from_title(title)
        print(f"\n🔥 Verifying [{source}]: {title}")

        try:
            doc_text = extract_filing_document_text(link)
            if len(doc_text) < 120:
                print("   ⏭️ Skipped: PDF/XBRL unreadable or too short.")
                continue

            is_real, pdf_msg = verify_pdf_is_genuine_business_order(doc_text)
            if not is_real:
                print(f"   🚫 Rejected (0 Gemini calls): {pdf_msg}")
                history_keys.add(uid)
                history["keys"].append(uid)
                save_history(history)
                continue

            doc_scrip = item.get("scrip_code") or extract_scrip_code_from_text(doc_text, link)
            screener_info = get_market_cap_info(raw_company, scrip_code=doc_scrip)
            if screener_info["found"] and screener_info["mcap_cr"] is not None:
                print(f"   💹 {screener_info['screener_name']}: ₹{screener_info['mcap_cr']:,.0f} Cr ({screener_info['category']})")
                if screener_info["mcap_cr"] < MIN_MARKET_CAP_CR:
                    print(f"   ⏭️ Skipped Micro Cap (< ₹{MIN_MARKET_CAP_CR:.0f} Cr).")
                    history_keys.add(uid)
                    history["keys"].append(uid)
                    save_history(history)
                    continue

            extracted = screen_and_extract_order_facts(source, title, summary, doc_text, screener_info)
            doc_type = str(extracted.get("document_type") or "BUSINESS_ORDER").upper()
            if doc_type != "BUSINESS_ORDER" or not extracted.get("is_order_win") or not extracted.get("has_concrete_details", True):
                print(f"   ⏭️ Rejected by Order-Desk Gate [{doc_type}]: {extracted.get('reject_reason', '')}")
                history_keys.add(uid)
                history["keys"].append(uid)
                save_history(history)
                continue

            company_name = str(extracted.get("company_name") or screener_info.get("screener_name") or raw_company).strip()
            short_comp = clean_short_company_name(extracted.get("short_company_name") or company_name)
            cap_cat = screener_info["category"] if screener_info["found"] else str(extracted.get("cap_category") or "UNKNOWN")
            if cap_cat.lower() not in ("large cap", "mid cap", "small cap", "listed"):
                print(f"   ⏭️ Skipped ineligible market cap category: {cap_cat}")
                history_keys.add(uid)
                history["keys"].append(uid)
                save_history(history)
                continue

            mcap_cr = float(screener_info.get("mcap_cr") or 0)
            order_math = resolve_jv_and_order_math(extracted, doc_text, title, mcap_cr)
            val_range_txt = normalize_display_field(extracted.get("order_value_range_text"))
            if val_range_txt == "-":
                m_rng_doc = re.search(r"(?:₹|rs\.?|inr)\s*([0-9,]+(?:\.[0-9]+)?)\s*(?:-|–|to)\s*(?:₹|rs\.?|inr)?\s*([0-9,]+(?:\.[0-9]+)?)\s*(?:crores?|cr\b)", doc_text[:8000], flags=re.I)
                if m_rng_doc:
                    val_range_txt = f"₹{m_rng_doc.group(1)}–{m_rng_doc.group(2)} Cr"
                    if order_math["order_value_cr"] <= 0:
                        try:
                            lb = float(m_rng_doc.group(1).replace(",", ""))
                            order_math["order_value_cr"] = lb
                            order_math["total_project_value_cr"] = lb
                            order_math["verified"] = True
                            if mcap_cr > 0 and not order_math["is_jv_or_consortium"]:
                                order_math["ratio_pct"] = round((lb / mcap_cr) * 100.0, 2)
                        except Exception:
                            pass
            order_math["order_value_range_text"] = "" if val_range_txt == "-" else val_range_txt
            val_cr = order_math["order_value_cr"]
            total_proj_cr = order_math["total_project_value_cr"]
            is_verified = order_math["verified"]
            ratio_pct = order_math["ratio_pct"]

            if is_same_order_posted_recently([company_name, short_comp, raw_company], total_proj_cr or val_cr, existing_orders, daily_state["orders"], days_back=30):
                print(f"   ⏭️ Skipped repeat/duplicate order ({company_name} | ₹{total_proj_cr or val_cr} Cr).")
                history_keys.add(uid)
                history["keys"].append(uid)
                save_history(history)
                continue

            order_id = f"ord_{uid[:10]}"
            val_disp = format_order_value_for_lang(order_math, "en")
            client_name = normalize_display_field(extracted.get("client_name"))
            timeline = normalize_display_field(extracted.get("execution_timeline"))
            nature = "International" if "inter" in str(extracted.get("order_nature") or "").lower() else "Domestic"
            scope_summary = clean_human_text(str(extracted.get("scope_summary") or summary).strip()[:320], lang_hint="en")
            order_anchor_url = f"{daily_post_base_url}#{order_id}"

            order_record = {
                "id": order_id,
                "company_name": company_name,
                "short_company_name": short_comp,
                "order_value_cr": val_cr,
                "total_project_value_cr": total_proj_cr,
                "is_jv_or_consortium": order_math["is_jv_or_consortium"],
                "company_share_pct": order_math["company_share_pct"],
                "company_share_value_cr": order_math["company_share_value_cr"],
                "jv_share_undisclosed": order_math["jv_share_undisclosed"],
                "order_value_display": val_disp,
                "order_value_range_text": order_math.get("order_value_range_text", ""),
                "gst_status": normalize_display_field(extracted.get("gst_status")),
                "related_party": normalize_display_field(extracted.get("related_party")),
                "client_name": client_name,
                "execution_timeline": timeline,
                "order_nature": nature,
                "scope_summary": scope_summary,
                "cap_category": cap_cat,
                "market_cap_cr": mcap_cr,
                "cmp": float(screener_info.get("cmp") or 0),
                "debt_to_equity": screener_info.get("debt_to_equity"),
                "is_debt_free": bool(screener_info.get("is_debt_free", False)),
                "ratio_pct": ratio_pct,
                "source": source,
                "date": date_display,
                "iso_date": get_ist_now().isoformat(timespec="seconds"),
                "event_ts": item["dt"].timestamp() if item.get("dt") else time.time(),
                "added_ts": time.time(),
                "article_url": order_anchor_url,
                "filing_url": link,
                "verified": is_verified,
            }

            # Sync IMMEDIATELY to /orders/data.json (unique #ord_xxxx anchor keeps every company separate!)
            try:
                update_order_tracker(order_record)
                existing_orders.insert(0, order_record)
                print(f"   📌 Synced to Order Tracker (/orders): {company_name} | {val_disp} | {client_name}")
            except Exception as ot_err:
                print(f"   ⚠️ Order Tracker sync warning: {ot_err}")

            # Insert at TOP so newest incoming orders always appear first (#1) above older orders
            doc_cache_by_id[order_id] = doc_text
            daily_state["orders"].insert(new_orders_added, order_record)
            save_daily_digest_state(daily_state)

            history_keys.add(uid)
            history["keys"].append(uid)
            save_history(history)
            new_orders_added += 1

        except DailyGeminiQuotaExhausted as qe:
            print(f"🛑 {qe}")
            break
        except Exception as exc:
            print(f"   ❌ Error checking '{title}': {exc}")

    # 2A. Publish Large-Cap Standalone Mega Order Posts FIRST (so they are NEVER repeated inside the combined digest!)
    all_today_orders = daily_state["orders"]
    if not all_today_orders:
        print(f"\nℹ️ No verified business orders found yet for {date_display}.")
        return

    sa_cnt = publish_standalone_mega_orders(all_today_orders, doc_cache_by_id, daily_state, history, now_ist, date_display, recent_posts)
    if sa_cnt:
        print(f"\n🚀 Total Large-Cap Standalone Order Posts published this run: {sa_cnt}")

    # Exclude ALL orders published as Standalone today from the combined Daily Digest (ZERO duplication!)
    sa_entries_today = [x for x in (daily_state.get("standalone_published") or []) if isinstance(x, dict)]
    sa_ids_today = {str(x.get("id") or "") for x in sa_entries_today if x.get("id")}
    sa_cos_today = {re.sub(r"[^a-z0-9]+", "", str(x.get("company_name") or "").lower()) for x in sa_entries_today if x.get("company_name")}

    digest_orders = [
        o for o in all_today_orders
        if str(o.get("id") or "") not in sa_ids_today
        and re.sub(r"[^a-z0-9]+", "", str(o.get("company_name") or "").lower()) not in sa_cos_today
    ]

    if not digest_orders:
        print(f"\n✅ All {len(all_today_orders)} order(s) today were published as dedicated Large-Cap Standalone posts — skipping combined Daily Digest to prevent duplication!")
        return

    # 2B. Publish or Update Today's LOCKED Daily All-in-One Digest ONLY for the remaining non-standalone orders!
    daily_slug = get_daily_digest_slug(now_ist)
    daily_hi_slug = get_daily_order_slug_for_lang("hi", now_ist)
    digest_sig = hashlib.md5(json.dumps([o.get("id", "") for o in digest_orders]).encode("utf-8")).hexdigest()

    needs_publish = (
        digest_sig != str(daily_state.get("last_digest_sig") or "")
        or int(daily_state.get("layout_ver") or 1) < DIGEST_LAYOUT_VERSION
        or len(digest_orders) != int(daily_state.get("last_published_count") or 0)
        or not all(lc in (daily_state.get("published_langs") or []) for lc in ACTIVE_LANGS)
    )
    if not needs_publish:
        print(f"\n✅ Today's Daily Order Digest ({len(digest_orders)} non-standalone orders | EN: /{daily_slug} | HI: /{daily_hi_slug}) is already up-to-date.")
        return

    uid_short = hashlib.md5(today_str.encode()).hexdigest()[:8]
    skip_slugs = set([daily_slug, daily_hi_slug, get_daily_digest_slug(now_ist)] + list(daily_state.get("prev_slugs") or []))
    sa_related_links = []
    for sa_e in sa_entries_today:
        if sa_e.get("en_url"):
            sa_related_links.append({
                "title": sa_e.get("en_title") or sa_e.get("company_name", ""),
                "url": sa_e.get("en_url"),
                "langs": {
                    "en": {"title": sa_e.get("en_title") or sa_e.get("company_name", ""), "url": sa_e.get("en_url")},
                    "hi": {"title": sa_e.get("hi_title") or sa_e.get("en_title") or sa_e.get("company_name", ""), "url": sa_e.get("hi_url") or sa_e.get("en_url")},
                },
            })
    other_recent = [
        p for p in recent_posts
        if not any(sk and sk in str(p.get("url") or "") for sk in skip_slugs)
        and str(p.get("url") or "") not in {x["url"] for x in sa_related_links}
    ]
    related_posts = (sa_related_links + other_recent)[:4]

    print(f"\n✍️ Updating LOCKED Daily Order Digest ({len(digest_orders)} remaining orders; {len(sa_ids_today)} Large-Cap standalone excluded | EN: /{daily_slug} | HI: /{daily_hi_slug})...")
    lang_payloads = {}
    en_digest_title_ref = ""
    ordered_lcs = ["en"] + [lc for lc in ACTIVE_LANGS if lc != "en"] if "en" in ACTIVE_LANGS else list(ACTIVE_LANGS)
    for lc in ordered_lcs:
        print(f"   📝 [{lc.upper()}] Writing crisp {LANG_UI[lc]['name']} daily order digest...")
        draft = generate_daily_digest_lang(digest_orders, lc, date_display, en_title_ref=en_digest_title_ref)
        if lc == "en":
            en_digest_title_ref = str(draft.get("seo_title") or "")
        art_html = build_daily_digest_html(lc, draft, digest_orders, now_ist, related_posts, uid_short)
        lc_slug = daily_slug if lc == "en" else (daily_hi_slug if lc == "hi" else daily_slug)
        lang_payloads[lc] = {
            "title": draft["seo_title"],
            "slug": lc_slug,
            "body_html": art_html,
            "description": draft["meta_description"],
        }
        time.sleep(1.2)

    total_val_cr = round(sum(float(o.get("order_value_cr") or 0) for o in digest_orders), 2)
    lead_ord, ranked_unique = rank_top_orders_for_seo(digest_orders)
    lead_co_disp = clean_short_company_name((lead_ord or digest_orders[0])["short_company_name"], max_len=24)
    lead_val_disp = format_order_value_for_lang(lead_ord or digest_orders[0], "en")
    lead_val_cr = float((lead_ord or {}).get("order_value_cr") or 0)
    top_names = ", ".join(o["short_company_name"].split()[0] for o in ranked_unique[:3])
    if lead_val_cr > 0 and len(digest_orders) > 1:
        val_sub = f"{lead_co_disp}: {lead_val_disp} | Total ₹{total_val_cr:,.0f} Cr ({len(digest_orders)} Orders)"
    elif lead_val_disp != "-":
        val_sub = f"Order Value: {lead_val_disp} | {date_display}"
    else:
        val_sub = f"{len(digest_orders)} Verified NSE/BSE Orders ({date_display})"
    lead_scope = str((lead_ord or digest_orders[0]).get("scope_summary") or "")[:100]
    local_thumb = create_editorial_news_thumbnail(
        company_name=f"{lead_co_disp} & Order Wins" if len(digest_orders) > 1 else lead_co_disp,
        headline=f"{top_names} {lead_scope} Corporate Order Wins",
        badge_text="ORDER WINS | NSE/BSE",
        sub_info=val_sub,
        slug_id=f"daily_ord_{uid_short}",
        exchange="NSE/BSE",
    )

    pub_res = publish_multilingual_to_website(
        lang_payloads=lang_payloads,
        labels=["ORDER WINS", "MARKET NEWS"],
        thumb_url="",
        local_thumb_path=local_thumb,
        custom_slug=daily_slug,
        auto_redirect=False,
    )

    daily_state["slug"] = daily_slug
    daily_state["hi_slug"] = daily_hi_slug
    daily_state["layout_ver"] = DIGEST_LAYOUT_VERSION
    daily_state["last_published_count"] = len(digest_orders)
    daily_state["last_digest_sig"] = digest_sig
    daily_state["published_langs"] = list(ACTIVE_LANGS)
    daily_state["thumb_url"] = pub_res.get("thumbnail") or daily_state.get("thumb_url", "")
    save_daily_digest_state(daily_state)

    print(f"\n🎉 Published LOCKED Daily Order Digest ({len(digest_orders)} non-standalone orders) in ALL {len(ACTIVE_LANGS)} LANGUAGES:")
    for lc, u in (pub_res.get("urls") or {"en": pub_res.get("url")}).items():
        print(f"   🔗 [{lc.upper()}] {u}")


if __name__ == "__main__":
    main()
