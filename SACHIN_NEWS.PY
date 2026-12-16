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
import requests
import feedparser
from pypdf import PdfReader
from datetime import datetime, timezone, timedelta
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
DRAFT_CACHE_FILE = os.environ.get("ORDER_DRAFT_CACHE", ".order_draft_cache.json")

REQUIRED_TOTAL_SCORE = 200   # 100 (Hard Python Gate) + 100 (Editorial Audit)
MAX_FIX_ROUNDS = 4           # દરેક ભાષા માટે અલગ ઓટો-ફિક્સ રાઉન્ડ્સ
MIN_MARKET_CAP_CR = 480.0       # >= ₹480 Cr માન્ય (< ₹480 Cr Micro Cap બ્લોક)
SMALL_CAP_CONFIRMED_CR = 520.0  # ₹480-₹519 Cr બોર્ડરલાઇન કંપનીઓમાં Small Cap કે Micro Cap લેબલ નહીં લખાય
MIN_ENGLISH_WORDS = 460      # ફાલતુ ફિલર વગર 480-620 શબ્દોનું ઊંડાણપૂર્વકનું માણસે લખેલું આંકડાકીય વિશ્લેષણ
MAX_POSTS_PER_RUN = int(os.environ.get("MAX_POSTS_PER_RUN", "4"))

ALL_SUPPORTED_LANGS = ("en", "gu", "hi", "ta", "te")
_env_langs = [x.strip().lower() for x in os.environ.get("PUBLISH_LANGS", "en,gu,hi,ta,te").split(",") if x.strip()]
ACTIVE_LANGS = tuple(lc for lc in ALL_SUPPORTED_LANGS if lc in _env_langs) or ALL_SUPPORTED_LANGS
if "en" not in ACTIVE_LANGS:
    ACTIVE_LANGS = ("en",) + ACTIVE_LANGS

SITE_BASE_URL = (
    os.environ.get("SITE_BASE_URL")
    or "https://marketmunafa.com"
).strip('"\' ').rstrip("/")

SITE_LOGO_URL = os.environ.get(
    "SITE_LOGO_URL",
    f"{SITE_BASE_URL}/logo.png",
).strip('"\' ')

AUTHOR_NAME = os.environ.get("AUTHOR_NAME", "Sachin Patel").strip('"\' ')

# 5 ભાષાના યુનિકોડ રેન્જ
SCRIPT_RANGES = {
    "gu": r"\u0A80-\u0AFF",
    "hi": r"\u0900-\u097F",
    "ta": r"\u0B80-\u0BFF",
    "te": r"\u0C00-\u0C7F",
}

# ભારતીય ભાષાઓના સ્ક્રિપ્ટ-રેશિયો ચેકમાં સ્ટાન્ડર્ડ માર્કેટ/ટેકનિકલ શબ્દોને ખોટી ભૂલ ન ગણવા માટે
ALLOWED_MARKET_LATIN_RE = re.compile(
    r"\b(nse|bse|sebi|psu|gst|epc|hvac|cpu|loa|loi|l1|o&m|amc|cmp|mcap|capex|ebitda|pat|"
    r"pe|roe|roce|eps|yoy|qoq|fy\d{2}|cr|rs|inr|usd|eur|sar|aed|mn|bn|ist|b2b|b2g|jv|spv|"
    r"large|mid|small|cap|order|orders|win|contract|project|limited|ltd|india|infra|"
    r"infrastructure|industries|enterprises|technologies|solutions|systems|engineering|"
    r"power|energy|rail|metro|solar|defence|defense|steel|pharma|chemicals|logistics|"
    r"jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|am|pm|52w|faq|faqs)\b",
    flags=re.I,
)

LANG_DISPLAY = {
    "en": {
        "name": "English",
        "btn": "English",
        "in_lang": "en-IN",
        "font_css": "'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "source_lbl": "Source",
        "cat_lbl": "Category",
        "type_lbl": "Filing Type",
        "event_lbl": "Order / Contract Filing",
        "snapshot_lbl": "Filing Snapshot",
        "disclosure_lbl": "Official NSE/BSE Corporate Disclosure",
        "summary_lbl": "Quick Take",
        "highlights_lbl": "Key Details to Know",
        "also_read": "Also Read on Market Munafa",
        "ref_lbl": "Official Reference",
        "ref_suffix": "Filing Document",
        "disclaimer_lbl": "Disclaimer",
        "disclaimer_txt": "This report is based on official exchange disclosures (NSE/BSE) and public financial data for informational and educational purposes only. It is not SEBI-registered investment advice; consult a SEBI-registered advisor before making any investment decision.",
        "tracker_link": "Live Corporate Order Wins Tracker (1M, 3M, 6M, 1Y & Debt-Free)",
        "research_link": "Free Stock Research Tool & Fundamental Data Check",
        "calc_link": "Stock Average, Pivot Point, SIP & Profit/Loss Calculators",
    },
    "gu": {
        "name": "Gujarati",
        "btn": "ગુજરાતી",
        "in_lang": "gu-IN",
        "font_css": "'Noto Sans Gujarati', 'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "source_lbl": "સ્ત્રોત",
        "cat_lbl": "કેટેગરી",
        "type_lbl": "ફાઇલિંગ પ્રકાર",
        "event_lbl": "ઓર્ડર / કોન્ટ્રાક્ટ ફાઇલિંગ",
        "snapshot_lbl": "ફાઇલિંગ સમય",
        "disclosure_lbl": "સત્તાવાર NSE/BSE કોર્પોરેટ જાહેરાત",
        "summary_lbl": "ટૂંકમાં",
        "highlights_lbl": "જાણવા જેવી મુખ્ય વિગતો",
        "also_read": "Market Munafa પર વધુ વાંચો",
        "ref_lbl": "સત્તાવાર સંદર્ભ",
        "ref_suffix": "ફાઇલિંગ દસ્તાવેજ",
        "disclaimer_lbl": "ડિસ્ક્લેમર",
        "disclaimer_txt": "આ અહેવાલ માત્ર માહિતી અને શૈક્ષણિક હેતુ માટે સત્તાવાર એક્સચેન્જ ફાઇલિંગ (NSE/BSE) અને પબ્લિક ડેટા પર આધારિત છે. આ કોઈ SEBI-રજિસ્ટર્ડ રોકાણ સલાહ નથી; રોકાણ કરતાં પહેલાં તમારા નાણાકીય સલાહકારની સલાહ લો.",
        "tracker_link": "લાઈવ કોર્પોરેટ ઓર્ડર ટ્રેકર (1M, 3M, 6M, 1Y અને દેવામુક્ત કંપનીઓ)",
        "research_link": "ફ્રી સ્ટોક રિસર્ચ ટૂલ અને ફંડામેન્ટલ ડેટા ચેક",
        "calc_link": "સ્ટોક એવરેજ, પિવોટ પોઈન્ટ, SIP અને પ્રોફિટ/લોસ કેલ્ક્યુલેટર",
    },
    "hi": {
        "name": "Hindi",
        "btn": "हिन्दी",
        "in_lang": "hi-IN",
        "font_css": "'Noto Sans Devanagari', 'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "source_lbl": "स्रोत",
        "cat_lbl": "कैटेगरी",
        "type_lbl": "फाइलिंग प्रकार",
        "event_lbl": "ऑर्डर / कॉन्ट्रैक्ट फाइलिंग",
        "snapshot_lbl": "फाइलिंग समय",
        "disclosure_lbl": "आधिकारिक NSE/BSE कॉर्पोरेट जानकारी",
        "summary_lbl": "संक्षेप में",
        "highlights_lbl": "जानने लायक मुख्य बातें",
        "also_read": "Market Munafa पर यह भी पढ़ें",
        "ref_lbl": "आधिकारिक संदर्भ",
        "ref_suffix": "फाइलिंग दस्तावेज़",
        "disclaimer_lbl": "डिस्क्लेमर",
        "disclaimer_txt": "यह रिपोर्ट केवल जानकारी और शैक्षणिक उद्देश्य के लिए आधिकारिक एक्सचेंज फाइलिंग (NSE/BSE) और पब्लिक डेटा पर आधारित है। यह कोई SEBI-रजिस्टर्ड निवेश सलाह नहीं है; निवेश से पहले अपने वित्तीय सलाहकार से परामर्श लें।",
        "tracker_link": "लाइव कॉर्पोरेट ऑर्डर ट्रैकर (1M, 3M, 6M, 1Y और कर्ज-मुक्त कंपनियां)",
        "research_link": "फ्री स्टॉक रिसर्च टूल और फंडामेंटल डेटा चेक",
        "calc_link": "स्टॉक एवरेज, पिवट पॉइंट, SIP और प्रॉफिट/लॉस कैलकुलेटर",
    },
    "ta": {
        "name": "Tamil",
        "btn": "தமிழ்",
        "in_lang": "ta-IN",
        "font_css": "'Noto Sans Tamil', 'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "source_lbl": "ஆதாரம்",
        "cat_lbl": "பிரிவு",
        "type_lbl": "அறிவிப்பு வகை",
        "event_lbl": "ஆர்டர் / ஒப்பந்த அறிவிப்பு",
        "snapshot_lbl": "அறிவிப்பு நேரம்",
        "disclosure_lbl": "அதிகாரப்பூர்வ NSE/BSE பங்குச்சந்தை அறிவிப்பு",
        "summary_lbl": "சுருக்கமாக",
        "highlights_lbl": "தெரிந்துகொள்ள வேண்டிய முக்கிய விவரங்கள்",
        "also_read": "Market Munafa-வில் மேலும் படிக்க",
        "ref_lbl": "அதிகாரப்பூர்வ ஆவணம்",
        "ref_suffix": "அறிவிப்பு ஆவணம்",
        "disclaimer_lbl": "பொறுப்புத் துறப்பு",
        "disclaimer_txt": "இந்தச் செய்தி அதிகாரப்பூர்வ NSE/BSE பங்குச்சந்தை அறிவிப்புகள் மற்றும் பொது நிதித் தரவுகளின் அடிப்படையில் தகவல் மற்றும் கல்வி நோக்கத்திற்காக மட்டுமே வழங்கப்படுகிறது. இது SEBI பதிவு செய்யப்பட்ட முதலீட்டு ஆலோசனை அல்ல.",
        "tracker_link": "நேரடி கார்ப்பரேட் ஆர்டர் டிராக்கர் (1M, 3M, 6M, 1Y & கடன் இல்லாத நிறுவனங்கள்)",
        "research_link": "இலவச பங்கு ஆராய்ச்சி கருவி & அடிப்படைத் தரவு சோதனை",
        "calc_link": "பங்கு சராசரி, பிவோட் பாயிண்ட், SIP & லாப/நஷ்ட கால்குலேட்டர்கள்",
    },
    "te": {
        "name": "Telugu",
        "btn": "తెలుగు",
        "in_lang": "te-IN",
        "font_css": "'Noto Sans Telugu', 'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "source_lbl": "మూలం",
        "cat_lbl": "వర్గం",
        "type_lbl": "ఫైలింగ్ రకం",
        "event_lbl": "ఆర్డర్ / కాంట్రాక్ట్ ఫైలింగ్",
        "snapshot_lbl": "ఫైలింగ్ సమయం",
        "disclosure_lbl": "అధికారిక NSE/BSE కార్పొరేట్ ప్రకటన",
        "summary_lbl": "సంక్షిప్తంగా",
        "highlights_lbl": "తెలుసుకోవాల్సిన ముఖ్య వివరాలు",
        "also_read": "Market Munafa లో మరిన్ని వార్తలు",
        "ref_lbl": "అధికారిక ఆధారం",
        "ref_suffix": "ఫైలింగ్ పత్రం",
        "disclaimer_lbl": "గమనిక (Disclaimer)",
        "disclaimer_txt": "ఈ నివేదిక అధికారిక NSE/BSE ఎక్స్ఛేంజ్ ప్రకటనలు మరియు పబ్లిక్ డేటా ఆధారంగా కేవలం సమాచారం మరియు అవగాహన కోసం మాత్రమే రూపొందించబడింది. ఇది SEBI-నమోదిత పెట్టుబడి సలహా కాదు.",
        "tracker_link": "లైవ్ కార్పొరేట్ ఆర్డర్ ట్రాకర్ (1M, 3M, 6M, 1Y & రుణ రహిత కంపెనీలు)",
        "research_link": "ఉచిత స్టాక్ రీసెర్చ్ టూల్ & ఫండమెంటల్ డేటా చెక్",
        "calc_link": "స్టాక్ యావరేజ్, పివోట్ పాయింట్, SIP & లాభ/నష్ట కాలిక్యులేటర్లు",
    },
}

PENDING_LANG_MESSAGES = {
    "en": "⏳ Please wait — the English article is currently being written and verified. Please check back in a few minutes.",
    "gu": "⏳ ઉભા રહો — ગુજરાતી આર્ટિકલ હાલ લખાઈ રહ્યો છે. થોડી જ મિનિટોમાં અહીં ઉપલબ્ધ થઈ જશે.",
    "hi": "⏳ कृपया थोड़ा रुकें — हिन्दी आर्टिकल अभी लिखा जा रहा है। कुछ ही मिनटों में यहाँ उपलब्ध हो जाएगा।",
    "ta": "⏳ சற்று காத்திருக்கவும் — தமிழ் கட்டுரை தற்போது எழுதப்பட்டு வருகிறது. சில நிமிடங்களில் இங்கே கிடைக்கும்.",
    "te": "⏳ దయచేసి కొంచెం ఆగండి — తెలుగు ఆర్టికల్ ప్రస్తుతం రాయబడుతోంది. కొద్ది నిమిషాల్లో ఇక్కడ అందుబాటులో ఉంటుంది.",
}

# માત્ર NSE અને BSE Corporate Announcements
FEEDS = [
    {"name": "NSE Announcement", "urls": ["https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml"]},
    {"name": "BSE Announcement", "urls": ["https://www.bseindia.com/data/xml/announcements.aspx"]},
]

# RSS/API ફાઈલિંગમાંથી સાચા બિઝનેસ ઓર્ડર/કોન્ટ્રેક્ટ ઓળખવા માટે (અંગ્રેજી વિશેષણો સાથે, દા.ત. "receipt of large customer order")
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

TITLE_ORDER_CHECK_PATTERN = re.compile(
    r"\b(orders?|contracts?|loa|loi|noa|l1|projects?|tenders?|deals?|epc|supply\s+agreement)\b",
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


def verify_pdf_is_genuine_business_order(doc_text, title="", summary=""):
    """
    PDF-FIRST VERIFICATION GUARD (ZERO GEMINI CALLS):
    Opens and inspects the FULL extracted official PDF/XBRL text BEFORE Screener/Gemini/Publishing to verify:
      1) Is it actually a GST Notice / GST Demand / Income Tax / Customs / Court / NCLT / SEBI Penalty / Cancellation filing?
         (Safely ignores normal tax clauses like 'excluding GST', 'inclusive of GST', 'plus applicable GST' inside real orders!)
      2) Does the PDF genuinely contain positive business-order / contract-win evidence (Work Order, Purchase Order, Customer Order,
         LoA/LoI, EPC Contract, Awarding Entity, Scope of Work, or SEBI Reg 30 Para B(4) disclosure)?
    Returns (is_genuine_order: bool, reason: str).
    """
    full_txt = str(doc_text or "").strip()
    if len(full_txt) < 120:
        return False, "PDF/XBRL document text too short or unreadable"

    # Strip benign commercial GST pricing clauses before checking for GST notices/demands
    sanitized_txt = re.sub(
        r"\b(?:excluding|exclusive\s+of|including|inclusive\s+of|plus|net\s+of|applicable|with|without)\s+gst\b|"
        r"\bgst\s*(?:@|at|\d+%|extra|as\s+applicable)\b",
        " ",
        full_txt,
        flags=re.IGNORECASE,
    )

    m_bad = PDF_NON_BUSINESS_ORDER_PATTERN.search(sanitized_txt)
    if m_bad:
        return False, f"GST / Tax / Court / Regulatory Penalty Notice detected in PDF ('{m_bad.group(0)}')"

    # Additional strong GST/Tax authority combo guard: mentions GST/Tax + Notice/Demand/Penalty/Order passed by authority
    if re.search(r"\b(gst|goods\s+and\s+services\s+tax|income\s+tax|customs\s+duty|central\s+excise)\b", sanitized_txt, flags=re.I) and re.search(
        r"\b(demand\s+notice|show\s+cause|penalty\s+of|interest\s+and\s+penalty|tax\s+liability|assessment\s+year|order\s+passed\s+by|tax\s+authority|tax\s+authorities|disallowance|rectification\s+order)\b",
        sanitized_txt,
        flags=re.I,
    ):
        return False, "GST / Tax Demand or Penalty Notice confirmed inside PDF"

    # Must show real business-order evidence inside the PDF itself (not just a random press release)
    pos_hits = PDF_POSITIVE_BUSINESS_ORDER_PATTERN.findall(full_txt)
    if not pos_hits:
        return False, "PDF opened & scanned, but contains NO verified business order / contract / LoA evidence"

    return True, f"Verified Business Order PDF ({pos_hits[0]})"

# રોબોટિક ટેમ્પલેટ H2 હેડિંગ્સ બ્લોક
BANNED_TEMPLATE_HEADINGS = [
    "project scope, client background",
    "company profile, sector tailwinds",
    "execution checkpoints & frequently asked",
    "breakdown of the exchange filing",
    "business and sector context",
    "operational footprint and execution roadmap",
    "contract specifications and statutory disclosures",
    "business model and market standing",
    "navigating material costs",
    "navigating execution",
    "looking ahead",
    "ઓપરેશનલ ફૂટપ્રિન્ટ",
    "એક્ઝિક્યુશન રોડમેપ",
    "બિઝનેસ મોડેલ અને બજારમાં સ્થિતિ",
    "परिचालन पदचिह्न",
    "निष्पादन रोडमैप",
    "बिजनेस मॉडल और बाजार में स्थिति",
    "की वास्तविकताओं",
    "project scope and execution timeline",
    "project execution and operational scope",
    "technical specifications and integration details",
    "financial impact and order book integration",
    "financial performance overview",
    "executive summary",
    "key takeaways",
    "ઓર્ડરની વિગતો અને અમલીકરણ",
    "प्रोजेक्ट का दायरा और समयसीमा",
]

# AI સિગ્નેચર શબ્દો, SEBI-અસુરક્ષિત શબ્દો, ટાઈપો, શાબ્દિક અનુવાદ અને કાલ્પનિક ક્વોટ બ્લોક
BANNED_AI_PHRASES = [
    "delve into", "tapestry", "in conclusion", "in summary", "game-changer",
    "testament to", "ever-evolving", "rollercoaster", "pivotal moment",
    "in a significant development", "in a major development", "further cementing",
    "marks a major milestone", "marks a significant milestone", "serving as a catalyst",
    "strengthening its market position", "as the company moves forward",
    "looking ahead,", "underscores the importance", "underscores the firm's expanding footprint",
    "prominent small-cap corporate entity", "robust balance-sheet footing",
    "robust balance sheet flexibility", "bolsters the company's execution pipeline",
    "reinforcing its footprint", "reinforces the company's position", "continues to navigate",
    "stakeholders and market participants will monitor",
    "market participants tracking the counter", "market participants tracking",
    "capital-intensive sector where", "steady operational visibility",
    "predictable service fee inflows", "transparent regulatory disclosures",
    "remains to be seen", "double-edged sword", "landscape of", "in today's fast-paced",
    "it is worth noting", "it is crucial to note", "paving the way",
    "poised for", "poised to benefit", "all eyes are on", "only time will tell",
    "analysts say", "experts say", "market experts believe",
    "guaranteed profit", "guaranteed return", "buy now", "strong buy", "sell now",
    "target price", "price target", "multibagger", "will surge", "will rally",
    "buy recommendation", "should buy", "must buy",
    "(false)", "(true)", "(ખોટું)", "(સાચું)", "(गलत)", "(सही)", "(தவறு)", "(తప్పు)",
    "ટાર્ગેટ પ્રાઇસ", "શેર વધશે", "મલ્ટીબેગર", "ખરીદી કરો",
    "टारगेट प्राइस", "शेयर भागेगा", "मल्टीबैगर", "खरीदारी करें",
    "विकास ऑर्डर", "बाजार आदेश", "पॉड ऐश", "पॉड एश",
    "ई-नीलामी वास्तुकला", "अनुसूचित इवेंट्स", "परिचालन दृश्यता", "परिचालन अनुपात",
    "इस काउंटर पर नजर रखने वाले", "तार्किक चुनौती", "तार्किक चुनौति",
    "बाजार के जानकारों का कहना है", "मार्केट एक्सपर्ट्स का कहना है",
    "विद्युत ग्रिड एकीकरण", "बैलेंस शीट लचीलेपन",
    "यह ध्यान देने योग्य है", "यह उल्लेखनीय है कि", "निष्कर्ष के तौर पर",
    "અંતમાં કહીએ તો", "સારાંશમાં કહીએ તો", "એ નોંધવું મહત્વપૂર્ણ છે",
    "નોંધનીય છે કે", "ગેરંટીડ નફો", "formal ઘોષણા", "થયેલું વ્યવહાર",
    "જીવવામાં આવેલા", "કરવાનો સમયમર્યાદા", "કરવાનો સમયપત્રક",
    "ઓર્ડર બુક રિપ્લેનિશમેન્ટ", "લેબર ડિપ્લોયમેન્ટ", "બેલેન્સ શીટ ફ્લેક્સિબિલિટી",
    "આ કાઉન્ટર પર નજર રાખતા", "ઓપરેશનલ દ્રશ્યતા", "આદેશનો અમલ", "ઈ-ઓક્શનની આવર્તન",
    "બૌર્સીસ", "વિંડોઝમાં", "રિયલૅઝેશન", "રોકડ પ્રવાહનું ઉત્પાદન", "નૂર ફુગાવા",
    "મૂડી-સઘન", "ઓપરેશનલ ગુણોત્તર",
    "முடிவாக கூறினால்", "குறிப்பிடத்தக்கது என்னவென்றால்",
    "ముగింపులో", "గమనించదగిన విషయం ఏమిటంటే",
    "rss", "rss સારાંશ", "શરૂઆતી rss", "પ્રાથમિક નોટિફિકેશન",
    "प्राथमिक नोटिफिकेशन", "आरएसएस", "initial rss", "rss summary",
    "વધુ વિગતવાર ખુલાસાઓની રાહ", "awaiting further details", "not mentioned in rss",
    "investors reacted positively", "investors have responded positively",
    "સકારાત્મક પ્રતિક્રિયા આપી", "मजबूत प्रतिक्रिया दी", "सकारात्मक प्रतिक्रिया दी",
    # Fake / unverified attributions (zero hallucination policy)
    "market observers note", "market observers say", "market observers point out",
    "company officials confirmed", "officials confirmed", "company sources said",
    "industry watchers", "industry observers", "analysts note", "experts point out",
    "trade pundits", "according to sources", "sources say",
    "બજારના નિરીક્ષકો", "કંપનીના અધિકારીઓએ પુષ્ટિ કરી", "નિષ્ણાતોનું માનવું છે",
    "बाजार पर्यवेक्षकों", "कंपनी के अधिकारियों ने पुष्टि की", "विशेषज्ञों का मानना है",
    # Heavy AI thesaurus / robotic phrasing
    "flight platforms", "nocturnal and diurnal", "diurnal reconnaissance",
    "inclement weather", "supplant the older", "merging of advanced",
    "necessitating the phased", "liquidity pools", "augmenting nocturnal",
    "mandate targets", "technical scope entail", "undue pressure on",
    "baseline financial parameters", "position the company comfortably",
    "strategic tailwinds", "noteworthy milestone", "substantial boost to",
    "significant addition to", "reflects its strong execution",
    "demonstrates the company's ability", "smoothly absorb", "trajectory of growth",
    # Subtle AI connectors & corporate fillers that make text feel bot-written
    "moreover,", "furthermore,", "additionally,", "notably,", "crucially,",
    "in essence,", "ultimately,", "to sum up,", "key takeaways", "executive summary",
    "let's dive", "dive into", "vibrant", "synergy", "cutting-edge", "seamless",
    "unlock the potential", "in the realm of", "spearhead", "boasts",
    "operational efficiency", "cost optimization", "growth trajectory",
    "disciplined capital allocation", "meaningful expansion", "healthy momentum",
    "showcasing its", "demonstrating its", "underscoring its", "amidst a",
    "વધુમાં જણાવીએ તો", "ખાસ નોંધનીય છે કે", "એકંદરે જોઈએ તો", "સરવાળે કહીએ તો",
    "इसके अलावा,", "अधिक महत्वपूर्ण बात यह है", "संक्षेप में कहें तो", "कुल मिलाकर देखें तो",
    "crucial level to watch", "pivotal session", "cautious optimism", "heightened volatility",
    "awaits fresh triggers", "market participants", "remains crucial", "it is important to note",
    "in this context", "on the other hand", "traders should closely monitor",
    "એક મહત્વપૂર્ણ સ્તર", "બજારના સહભાગીઓ", "મહત્વની ભૂમિકા ભજવશે",
    "बाजार के प्रतिभागियों", "महत्वपूर्ण भूमिका निभाएगा", "यह देखना दिलचस्प होगा",
    # Zero AI / Bot / Automation self-disclosure (AdSense / Discover / News / GSC safe)
    "artificial intelligence", "ai-generated", "ai generated", "automated bot",
    "automated report", "generated by ai", "chatgpt", "gemini ai", "machine generated",
    "બોટ દ્વારા", "એઆઈ દ્વારા", "ઓટોમેટેડ રિપોર્ટ", "બૉટ દ્વારા",
    "बॉट द्वारा", "एआई द्वारा", "ऑटोमेटेड रिपोर्ट",
    # Subtle AI phrasing tells & robotic regional calques
    "robust growth", "strong fundamentals", "solid track record", "well-positioned",
    "well positioned", "strategic expansion", "comprehensive overview", "plays a pivotal role",
    "noteworthy", "stands out as", "not only", "in today's", "caters to", "boasts a",
    "multifaceted", "holistic", "ever-changing", "rapidly evolving", "in this article",
    "in this report", "here is a look at", "let's take a look", "it is important to remember",
    "bears testament", "clearly outlined in", "essential for investors to understand",
    "આ લેખમાં", "ચાલો જાણીએ", "ચાલો નજર કરીએ", "તદુપરાંત", "ઉલ્લેખનીય છે કે",
    "સાબિત થઈ શકે છે", "હિતાવહ છે", "મજબૂત સ્થિતિમાં છે", "સારી સ્થિતિમાં છે",
    "વિષય બની શકે છે", "ગતિશીલ બજાર", "મજબૂત ફંડામેન્ટલ્સ", "સંતુલિત ચિત્ર રજૂ કરે છે",
    "इस लेख में", "आइए जानते हैं", "आइए नजर डालते हैं", "गौरतलब है कि", "इसके अतिरिक्त",
    "साबित हो सकता है", "अच्छी स्थिति में है", "मजबूत स्थिति में है", "मजबूत फंडामेंटल",
    "संतुलित तस्वीर पेश करता है", "இந்த கட்டுரையில்", "ఈ వ్యాసంలో",
    # Extra strict AI / Bot / Robotic phrases across EN, GU, HI, TA, TE
    "not only", "but also", "whether it's", "ranging from", "serves as a",
    "highlights the company's", "reflects the company's", "underscores the",
    "fortify", "fortifies", "solidifying", "catalyze", "leveraging", "leverage",
    "paramount", "imperative", "endeavor", "facilitate", "utilize", "commence",
    "subsequently", "consequently", "interestingly,", "importantly,", "significantly,",
    "undoubtedly,", "needless to say", "going forward,", "moving forward,",
    "at the end of the day", "all things considered", "keep a close eye",
    "closely monitor", "take a closer look", "let's break down", "let's examine",
    "let's explore", "here's what you need to know", "without further ado",
    "navigating the", "navigate the", "investors should carefully evaluate",
    "investors should keep an eye", "auto-generated", "generated automatically",
    "language model", "algorithm", "ai analysis", "bot report",
    # Extra Gujarati robotic / translated / AI phrases
    "વધુમાં,", "આ ઉપરાંત,", "એકંદરે,", "અંતમાં,", "નિષ્કર્ષ રૂપે", "સારાંશમાં",
    "પરિણામ સ્વરૂપે", "આ અહેવાલમાં", "આ રિપોર્ટમાં", "ચાલો સમજીએ",
    "મહત્વપૂર્ણ ભૂમિકા ભજવે છે", "એક મહત્વપૂર્ણ વળાંક", "એક મહત્વપૂર્ણ પગલું",
    "નોંધપાત્ર વૃદ્ધિ", "સાક્ષી પૂરે છે", "નાણાકીય સ્વાસ્થ્ય", "ઓપરેશનલ કાર્યક્ષમતા",
    "વૃદ્ધિનો માર્ગ", "હિસ્સેદારો", "રોકાણકારોએ સાવચેત રહેવું",
    "સમજી વિચારીને નિર્ણય", "આવનારા સમયમાં ખબર પડશે", "ઓટોમેટેડ",
    # Extra Hindi robotic / translated / AI phrases
    "इसके अलावा", "संक्षेप में,", "कुल मिलाकर,", "अंत में,", "परिणामस्वरूप",
    "इस रिपोर्ट में", "आइए समझते हैं", "एक अहम मोड़", "एक महत्वपूर्ण कदम",
    "अहम भूमिका निभाता है", "अहम भूमिका निभाती है", "उल्लेखनीय वृद्धि",
    "साक्षी है", "वित्तीय स्वास्थ्य", "तेजी से बदलते", "परिचालन दक्षता",
    "विकास की गति", "हितधारकों", "सोच-समझकर फैसला", "आने वाले समय में पता चलेगा",
    "ऑटोमेटेड",
    # Extra Tamil & Telugu AI phrases
    "குறிப்பாக கூற வேண்டுமானால்", "மேலும் கூறுவதென்றால்", "சுருக்கமாக கூறினால்",
    "ముఖ్యంగా చెప్పాలంటే", "అదనంగా చెప్పాలంటే", "సంక్షిప్తంగా చెప్పాలంటే",
]

STRICT_HUMAN_NEWSROOM_MANDATE = """
ABSOLUTE 100% HUMAN-WRITTEN, ORGANIC JOURNALISM MANDATE (STRICT ZERO-AI / ZERO-BOT BAN):
Every single sentence MUST read as if written manually by a real senior Indian business journalist at Divya Bhaskar / Gujarat Samachar / Mint / Economic Times / Dainik Bhaskar — NEVER like ChatGPT, Gemini, an AI summary, or a corporate PR bot.

1. START STRAIGHT WITH THE REAL STORY — ZERO TEXTBOOK OR PR INTROS:
   - NEVER open with "XYZ Limited, a leading company..." / "XYZ લિમિટેડ એક અગ્રણી કંપની છે..." / "XYZ लिमिटेड एक प्रमुख कंपनी है...".
   - Lead immediately with the concrete order value, client, and what the company will actually build or supply:
     * ENGLISH GOOD: "RVNL has bagged a ₹472 crore railway electrification contract from Central Railway, with 24 months on the clock to finish the job."
     * GUJARATI GOOD: "RVNL ને સેન્ટ્રલ રેલવે તરફથી ₹472 કરોડનો રેલવે ઇલેક્ટ્રિફિકેશન ઓર્ડર મળ્યો છે, જેનું કામ 24 મહિનામાં પૂરું કરવાનું છે."
     * HINDI GOOD: "RVNL को सेंट्रल रेलवे से ₹472 करोड़ का रेलवे इलेक्ट्रिफिकेशन कॉन्ट्रैक्ट मिला है, जिसे 24 महीने में पूरा करना है।"

2. ORGANIC EVERYDAY HUMAN LANGUAGE — STRICTLY BAN ALL AI / BOT PHRASES:
   - Use plain spoken-newspaper words and active verbs (won, bagged, signed, will supply, has to finish | મળ્યો છે, મેળવ્યો છે, પૂરો પાડશે, કામ પૂરું કરશે | मिला है, सप्लाई करेगी, काम पूरा करेगी).
   - STRICTLY BANNED in English: "delve", "tapestry", "robust", "seamless", "pivotal", "bolsters", "reinforces", "underscores", "testament", "catalyst", "trajectory", "footprint", "leverage", "noteworthy", "moreover", "furthermore", "additionally", "notably", "crucially", "consequently", "in conclusion", "in summary", "looking ahead", "going forward", "moving forward", "not only ... but also", "in this article", "let's explore", "market participants", "stakeholders", "investors should carefully evaluate".
   - STRICTLY BANNED in Gujarati (ZERO translated/robotic Gujarati!): "વધુમાં,", "વધુમાં જણાવીએ તો", "તદુપરાંત", "આ ઉપરાંત,", "નોંધનીય છે કે", "ખાસ નોંધનીય છે કે", "ઉલ્લેખનીય છે કે", "એકંદરે,", "અંતમાં,", "નિષ્કર્ષ રૂપે", "આ લેખમાં", "ચાલો જાણીએ", "ચાલો નજર કરીએ", "સારી સ્થિતિમાં છે", "મજબૂત સ્થિતિમાં છે", "સાબિત થઈ શકે છે", "હિતાવહ છે", "વિષય બની શકે છે", "ઓપરેશનલ દ્રશ્યતા", "રોકાણકારોએ સાવચેત રહેવું".
   - STRICTLY BANNED in Hindi (ZERO translated/robotic Hindi!): "इसके अलावा", "इसके अतिरिक्त", "गौरतलब है कि", "उल्लेखनीय है कि", "यह ध्यान देने योग्य है कि", "निष्कर्ष के तौर पर", "संक्षेप में", "कुल मिलाकर", "अंत में", "इस लेख में", "आइए जानते हैं", "अच्छी स्थिति में है", "मजबूत स्थिति में है", "साबित हो सकता है", "सोच-समझकर फैसला".

3. NATURAL HUMAN RHYTHM (ZERO ROBOTIC PATTERNS):
   - Mix crisp 8–12 word punchy sentences with 17–23 word factual context sentences (never monotonous flat-length sentences).
   - Keep paragraphs short (2–3 sentences, max 75 words). NEVER start 2 consecutive paragraphs with the same words, and NEVER start 3 consecutive sentences with the same word.
   - Use AT MOST 1 em-dash ("—") in the entire article; prefer normal commas and full stops.
   - NEVER use numbered headings ("1. ...", "2. ...") or robotic wrap-up closings ("Overall...", "In conclusion...", "એકંદરે...", "અંતમાં...", "कुल मिलाकर..."). End naturally on a concrete delivery milestone, billing cycle, or raw-material checkpoint.
   - ZERO self-disclosure of AI, bot, script, automated feed, or RSS. ZERO preachy gyaan, ZERO price targets, ZERO buy/sell/hold advice.
""".strip()

DANGLING_META_ENDINGS = {
    "for", "of", "the", "a", "an", "to", "in", "on", "at", "by", "from", "with",
    "and", "or", "worth", "under", "as", "into", "over", "across", "via", "about",
    "advanced", "modern", "new", "major", "indian", "domestic", "international",
    "various", "key", "total", "fresh", "upgraded", "latest", "official", "specific",
    "enhanced", "extended", "critical", "important", "significant", "technical",
    "operational", "financial", "strategic", "comprehensive", "multiple", "several",
    "certain", "additional", "specialized", "indigenous", "robust", "strong",
}

LEAKED_ENGLISH_IN_INDIC_WORDS = {
    "parameter", "details", "domestic", "international", "awarding", "entity", "entities",
    "formal", "extendable", "disclosure", "transaction", "promoter", "interest", "nature",
    "scope", "timeline", "period", "value", "client", "related", "party", "crore", "crores",
    "lakh", "lakhs", "undertaking", "ministry", "transportation", "contract", "months",
    "another", "inclusive", "exclusive", "length", "announced", "confirmed",
    "false", "true", "thane", "mumbai", "delhi", "pune", "gujarat", "maharashtra",
    "bengaluru", "bangalore", "chennai", "hyderabad", "kolkata", "ahmedabad", "noida",
    "gurugram", "rajasthan", "karnataka", "kerala", "odisha", "bihar", "assam",
}

AUTO_REPLACE_CLICHES = [
    (r"\btestament to\b", "reflection of"),
    (r"\bpaving the way for\b", "opening room for"),
    (r"\bpaving the way\b", "creating room"),
    (r"\bgame-changer\b", "major boost"),
    (r"\bdelve into\b", "look at"),
    (r"\bin a significant development,?\s*", ""),
    (r"\bin a major development,?\s*", ""),
    (r"\bit is worth noting that\b", ""),
    (r"\bit is worth noting\b", ""),
    (r"\bit is crucial to note that\b", ""),
    (r"\bit is crucial to note\b", ""),
    (r"\bin conclusion,?\s*", ""),
    (r"\bin summary,?\s*", ""),
    (r"\blooking ahead,?\s*", ""),
    (r"\bpoised for\b", "positioned for"),
    (r"\bpoised to benefit\b", "well placed to benefit"),
    (r"\ball eyes are on\b", "investors are watching"),
    (r"\bonly time will tell\b", "execution over the coming quarters will matter"),
    (r"\bever-evolving\b", "changing"),
    (r"\bpivotal moment\b", "key milestone"),
    (r"\bunderscores the importance of\b", "highlights"),
    (r"\blandscape of\b", "sector of"),
    (r"\brobust balance sheet flexibility\b", "a healthy balance sheet"),
    (r"\brobust balance-sheet footing\b", "a healthy balance sheet"),
    (r"\bbolsters the company's execution pipeline\b", "adds to the company's order book"),
    (r"\breinforcing its footprint in\b", "expanding its work in"),
    (r"\bsteady operational visibility\b", "clearer revenue visibility"),
    (r"\bflight platforms\b", "aircraft"),
    (r"\bnocturnal and diurnal\b", "day-and-night"),
    (r"\binclement weather\b", "bad weather"),
    (r"\bsupplant\b", "replace"),
    (r"\bnecessitating\b", "requiring"),
    (r"\bentails\b", "covers"),
    (r"\baugmenting\b", "improving"),
    (r"\bundue pressure\b", "strain"),
    (r"\bmoreover,\s*", "Also, "),
    (r"\bfurthermore,\s*", "On top of that, "),
    (r"\badditionally,\s*", "Also, "),
    (r"\bnotably,\s*", ""),
    (r"\bamidst\b", "amid"),
    (r"\bshowcasing\b", "showing"),
    (r"\bdemonstrating\b", "showing"),
    (r"\boperational efficiency\b", "better cost control"),
    (r"\bgrowth trajectory\b", "growth pace"),
    (r"\bcrucially,\s*", ""),
    (r"\binterestingly,\s*", ""),
    (r"\bimportantly,\s*", ""),
    (r"\bsignificantly,\s*", ""),
    (r"\bconsequently,\s*", "So, "),
    (r"\bgoing forward,\s*", ""),
    (r"\bmoving forward,\s*", ""),
    (r"\bserves as a\b", "acts as a"),
    (r"\bbolsters\b", "adds to"),
    (r"\breinforces\b", "supports"),
    (r"\bfacilitate\b", "help"),
    (r"\butilize\b", "use"),
    (r"\bcommence\b", "start"),
    # Auto-clean common robotic Gujarati connectors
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
    # Auto-clean common robotic Hindi connectors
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

LEGAL_WHITELIST_PHRASES = [
    "regulation 30", "sebi listing obligations", "disclosure requirements",
    "companies act 2013", "securities and exchange board of india",
    "national stock exchange of india", "bse limited", "paid up equity share capital",
    "equity shares of face value", "round the clock", "depository participant",
    "unlisted public", "listing obligations and disclosure",
    "promoter promoter group group companies have any interest",
    "whether the order contract would fall within related party transactions",
    "joint venture of govt", "government of india", "effective date of the",
    "from the date of", "within months from the", "pumped storage",
]

ARABIC_URDU_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
UNSUPPORTED_SCRIPT_RE = re.compile(r"[\u0980-\u0A7F\u0B00-\u0B7F\u0C80-\u0D7F\u0400-\u04FF\u4E00-\u9FFF]")
BORDERLINE_CAP_BANNED_RE = re.compile(
    r"(\bsmall[\s-]*cap\b|\bmicro[\s-]*cap\b|સ્મોલ[\s-]*કેપ|મા[ઇઈ]ક્રો[\s-]*કેપ|स्मॉल[\s-]*कैप|माइक्रो[\s-]*कैप|ஸ்மால்[\s-]*கேப்|மைக்ரோ[\s-]*கேப்|స్మాల్[\s-]*క్యాప్|మైక్రో[\s-]*క్యాప్)",
    flags=re.I,
)

INDIC_DIGIT_TRANS = str.maketrans({
    chr(base + d): str(d)
    for base in [0x0966, 0x0AE6, 0x0BE6, 0x0C66]
    for d in range(10)
})

HISTORY_FILE = "posted_history.json"
THUMBNAIL_DIR = "thumbnails"
os.makedirs(THUMBNAIL_DIR, exist_ok=True)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "application/pdf,application/xml,text/xml,application/rss+xml,application/json,text/html,*/*;q=0.8",
    "Accept-Language": "en-IN,en;q=0.9",
}

MARKET_CAP_CACHE = {}
_NSE_SESSION = None


# ================= GEMINI RATE LIMITER (14/MIN, 499/DAY) =================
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
                print(f"   ⏳ Gemini rate limit ({self.max_per_minute}/min) reached. Sleeping {sleep_for:.1f}s...")
                time.sleep(sleep_for)

        self.minute_timestamps.append(time.monotonic())
        self.state["count"] = int(self.state.get("count", 0)) + 1
        self._save_state()
        return True


GEMINI_LIMITER = GeminiRateLimiter(
    max_per_minute=GEMINI_MAX_PER_MINUTE,
    max_per_day=GEMINI_MAX_PER_DAY,
    state_file=GEMINI_STATE_FILE,
)


class DailyGeminiQuotaExhausted(RuntimeError):
    pass


# ================= PUBLISHED-ONLY PROGRESSIVE STATE (1 SINGLE POST PER ORDER) =================
def load_order_published_state():
    """
    માત્ર આજના ખરેખર વેબસાઈટ પર પબ્લિશ થઈ ગયેલા ભાષાના પેજનો સ્ટેટ લોડ કરે છે.
    જૂના અન-પબ્લિશ્ડ ડ્રાફ્ટ ક્યારેય સાચવવામાં કે રીયુઝ કરવામાં આવતા નથી — બાકી રહેલી ભાષા હંમેશા ફ્રેશ લાઈવ ડેટાથી જ બને છે.
    """
    today = get_ist_now().strftime("%Y-%m-%d")
    fresh = {"date": today, "items": {}}
    if not os.path.exists(DRAFT_CACHE_FILE):
        return fresh
    try:
        with open(DRAFT_CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("date") == today and isinstance(data.get("items"), dict):
            cleaned_items = {}
            for k, v in data["items"].items():
                if isinstance(v, dict) and isinstance(v.get("published_langs"), list) and v.get("published_langs"):
                    cleaned_items[k] = v
            return {"date": today, "items": cleaned_items}
    except Exception:
        pass
    return fresh


def save_order_published_state(state_obj):
    try:
        items = state_obj.get("items") or {}
        if len(items) > 25:
            keys = list(items.keys())[-25:]
            state_obj["items"] = {k: items[k] for k in keys}
        with open(DRAFT_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(state_obj, f, ensure_ascii=False, indent=2)
    except Exception as exc:
        print(f"   ⚠️ Published state save warning: {exc}")


def remove_uid_from_published_state(uid):
    state_obj = load_order_published_state()
    if uid in (state_obj.get("items") or {}):
        state_obj["items"].pop(uid, None)
        save_order_published_state(state_obj)


# ================= CORE UTILITIES =================
def get_ist_now():
    return datetime.now(IST_TZ)


def format_ordinal(n, lang_code):
    n = int(n)
    if lang_code == "gu":
        return {1: "પહેલો", 2: "બીજો", 3: "ત્રીજો", 4: "ચોથો", 5: "પાંચમો", 6: "છઠ્ઠો"}.get(n, f"{n}મો")
    if lang_code == "hi":
        return {1: "पहला", 2: "दूसरा", 3: "तीसरा", 4: "चौथा", 5: "पांचवां", 6: "छठा"}.get(n, f"{n}वां")
    if lang_code == "ta":
        return "முதல்" if n == 1 else f"{n}-வது"
    if lang_code == "te":
        return "మొదటి" if n == 1 else f"{n}వ"
    return f"#{n}"


def parse_prelim_order_value_cr(order_value_short):
    s = str(order_value_short or "").strip()
    if not s or s.lower() in ("undisclosed", "n/a", "-"):
        return 0.0
    m_cr = re.search(r"([0-9,]+(?:\.[0-9]+)?)\s*(?:cr|crores?)\b", s, flags=re.I)
    if m_cr:
        try:
            return round(float(m_cr.group(1).replace(",", "")), 2)
        except Exception:
            return 0.0
    m_lk = re.search(r"([0-9,]+(?:\.[0-9]+)?)\s*(?:lakh|lakhs)\b", s, flags=re.I)
    if m_lk:
        try:
            return round(float(m_lk.group(1).replace(",", "")) / 100.0, 2)
        except Exception:
            return 0.0
    return 0.0


EDITORIAL_VOICE_CONFIG = {
    "id": "EDITORIAL_NUMBERS_FIRST",
    "name": "Numbers-First Human Financial Journalism (Single Clean Editorial Format)",
    "en_voice": (
        "HUMAN NEWSROOM DESK (WRITING & NUMBERS FIRST): Write like a veteran Mumbai financial journalist "
        "covering corporate filings for Mint or Economic Times. Lead immediately in the first two sentences "
        "with the exact ₹ order value, client name, work scope, and execution period. Then unpack what the "
        "numbers actually mean for the company's scale (Order-to-Market-Cap ratio, 6-month order tally, "
        "working-capital bandwidth, and ground-level delivery checkpoints). Plain everyday English, crisp "
        "2-3 sentence paragraphs, zero corporate fluff."
    ),
    "en_h2_examples": (
        "Craft 2 or 3 crisp, story-specific human <h2> headings tailored to this exact deal — e.g. "
        "'What the Contract Covers and Its Delivery Schedule', "
        "'How Big Is This Order for {short_comp} in Numbers?', "
        "'Execution and Working-Capital Checkpoints Ahead'. Never reuse stiff template headings."
    ),
    "gu_voice": (
        "દિવ્ય ભાસ્કર / ગુજરાત સમાચાર બિઝનેસ ડેસ્ક જેવી એકદમ કુદરતી, સીધી અને આંકડાકીય ગુજરાતી — "
        "પહેલા જ વાક્યમાં ઓર્ડરની ચોક્કસ રકમ, ક્લાયન્ટ, કામ અને સમયમર્યાદા; ત્યારબાદ માર્કેટ કેપ સામે "
        "ઓર્ડરનું વજન, 6 મહિનાનો ટ્રેક રેકોર્ડ અને કામગીરીના વાસ્તવિક મુદ્દા સરળ ભાષામાં સમજાવો."
    ),
    "gu_h2_examples": (
        "દા.ત. `ઓર્ડરમાં શું કામ કરવાનું છે અને સમયમર્યાદા શું છે?`, "
        "`આંકડાની દ્રષ્ટિએ {short_comp} માટે આ ઓર્ડર કેટલો મોટો છે?`, "
        "`આગળના ક્વાર્ટરમાં કઈ બાબતો પર નજર રાખવી?`"
    ),
    "hi_voice": (
        "दैनिक भास्कर / मिंट हिन्दी बिजनेस डेस्क जैसी सहज, सीधी और आंकड़ों पर टिकी हिन्दी — "
        "पहले ही वाक्य में ऑर्डर की सटीक रकम, क्लाइंट, काम और समयसीमा; इसके बाद मार्केट कैप के मुकाबले "
        "ऑर्डर का आकार, 6 महीने का ऑर्डर ट्रैक रिकॉर्ड और जमीनी अमल की बातें सरल भाषा में समझाएं।"
    ),
    "hi_h2_examples": (
        "जैसे: `कॉन्ट्रैक्ट में क्या काम होना है और समयसीमा क्या है?`, "
        "`आंकड़ों के हिसाब से {short_comp} के लिए यह ऑर्डर कितना बड़ा है?`, "
        "`आने वाली तिमाहियों में किन बातों पर नजर रहेगी?`"
    ),
    "ta_voice": "தினமலர் / தினமணி வணிகப் பகுதி போன்ற இயல்பான, நேரடியான தமிழ் நடை — முதல் வரியிலேயே துல்லியமான ஆர்டர் மதிப்பு, வாடிக்கையாளர் மற்றும் தரவுப் பகுப்பாய்வை எளிய தமிழில் எழுதுங்கள்.",
    "te_voice": "ఈనాడు / సాక్షి బిజినెస్ డెస్క్ వంటి సహజమైన, సూటిగా ఉండే తెలుగు శైలి — మొదటి వాక్యంలోనే ఖచ్చితమైన ఆర్డర్ విలువ, క్లయింట్ మరియు ఆర్థిక గణాంకాలను సరళమైన తెలుగులో వివరించండి.",
}

HUMAN_WRITING_STYLES = [
    EDITORIAL_VOICE_CONFIG,
    {
        "id": "WIRE_DISPATCH",
        "name": "Direct Mumbai Wire Dispatch",
        "en_voice": (
            "Write like a fast, sharp Mumbai wire-desk reporter filing a live corporate flash. "
            "Put the exact ₹ deal value, awarding client, and work scope in the first 25 words. "
            "Keep sentences crisp (10–18 words), matter-of-fact, and free of adjectives."
        ),
        "en_h2_examples": (
            "Use 2–3 direct newspaper headings tailored to this filing — e.g. "
            "'Inside the Deal Terms and Delivery Window', 'What the Numbers Mean for {short_comp}', "
            "'Execution Points to Watch Next'."
        ),
        "gu_voice": (
            "સીધો મુંબઈ માર્કેટ ડેસ્ક રિપોર્ટર અંદાજ — કોઈ લાંબી પ્રસ્તાવના વગર પહેલા જ વાક્યમાં ઓર્ડરની ચોક્કસ રકમ, "
            "ક્લાયન્ટ અને સમયમર્યાદા; ટૂંકા, સીધા અને સાદા ગુજરાતી વાક્યો."
        ),
        "gu_h2_examples": (
            "દા.ત. `કોન્ટ્રેક્ટની મુખ્ય શરતો અને ડિલિવરી સમય`, `{short_comp} માટે આંકડા શું કહે છે?`, "
            "`આગળના મહિનામાં કામગીરીના મુખ્ય મુદ્દા`"
        ),
        "hi_voice": (
            "सीधा मुंबई मार्केट डेस्क रिपोर्टर अंदाज — बिना लंबी भूमिका के पहले वाक्य में सटीक रकम, क्लाइंट और "
            "अवधि; छोटे, साफ और सहज बोलचाल वाले हिन्दी वाक्य।"
        ),
        "hi_h2_examples": (
            "जैसे: `डील की मुख्य शर्तें और पूरा होने का समय`, `{short_comp} के लिए आंकड़े क्या कहते हैं?`, "
            "`आने वाले महीनों में किन बातों पर नजर रहेगी?`"
        ),
        "ta_voice": "நேரடி மும்பை சந்தை செய்தி அறை நடை — முதல் வரியிலேயே ஆர்டர் மதிப்பு, வாடிக்கையாளர் மற்றும் காலக்கெடுவைத் தெளிவாகக் கூறுங்கள்.",
        "te_voice": "నేరుగా ముంబై మార్కెట్ న్యూస్‌రూమ్ శైలి — మొదటి వాక్యంలోనే ఆర్డర్ విలువ, క్లయింట్ మరియు గడువును సూటిగా రాయండి.",
    },
    {
        "id": "INVESTOR_NOTEBOOK",
        "name": "Grounded Retail Investor Notebook",
        "en_voice": (
            "Write like a calm Indian equity analyst walking a fellow retail investor through a fresh filing over tea. "
            "Explain the contract plainly, link the rupee size to market cap and balance-sheet comfort, "
            "and flag real working-capital or execution checkpoints without preaching."
        ),
        "en_h2_examples": (
            "Use 2–3 conversational, concrete headings — e.g. "
            "'What {short_comp} Actually Has to Deliver', 'Reading the Order Against Its Balance Sheet', "
            "'Where Execution Risks Usually Show Up'."
        ),
        "gu_voice": (
            "અનુભવી રોકાણકાર બીજા રોકાણકારને સરળ ગુજરાતીમાં સમજાવતા હોય તેવો શાંત અને વાસ્તવિક અંદાજ — "
            "ઓર્ડર પાછળનું ગણિત, બેલેન્સ શીટની સ્થિતિ અને ગ્રાઉન્ડ પરના જોખમો સ્પષ્ટ ભાષામાં મૂકો."
        ),
        "gu_h2_examples": (
            "દા.ત. `{short_comp} ને ખરેખર શું કામ પૂરું કરવાનું છે?`, `બેલેન્સ શીટ સામે આ ઓર્ડરનું વજન`, "
            "`કામગીરીમાં ક્યાં પડકાર આવી શકે?`"
        ),
        "hi_voice": (
            "एक अनुभवी निवेशक दूसरे निवेशक को सरल हिन्दी में समझा रहा हो, वैसा शांत और जमीनी अंदाज — "
            "ऑर्डर का असली गणित, बैलेंस शीट की स्थिति और कामकाज की चुनौतियां साफ शब्दों में रखें।"
        ),
        "hi_h2_examples": (
            "जैसे: `{short_comp} को असल में क्या काम पूरा करना है?`, `बैलेंस शीट के सामने इस ऑर्डर का वजन`, "
            "`अमल में कहां दिक्कत आ सकती है?`"
        ),
        "ta_voice": "அனுபவமுள்ள முதலீட்டாளர் மற்றவர்களுக்கு எளிய தமிழில் விளக்குவது போல் நிதானமான, உண்மையான நடை.",
        "te_voice": "అనుభవజ్ఞుడైన ఇన్వెస్టర్ సాధారణ పాఠకులకు సరళమైన తెలుగులో వివరించే ప్రశాంతమైన, వాస్తవిక శైలి.",
    },
    {
        "id": "QA_EXPLAINER",
        "name": "Natural Investor Q&A Explainer",
        "en_voice": (
            "Write as if answering the exact three practical questions an Indian retail investor asks after seeing "
            "this filing. Phrase the 2–3 H2 headings as natural human questions and answer each directly in sentence 1."
        ),
        "en_h2_examples": (
            "Phrase headings as natural investor questions — e.g. "
            "'What Exactly Is Included in {short_comp}'s New Order?', "
            "'Does This Deal Move the Needle on Current Scale?', "
            "'What Could Slow Down Execution?'"
        ),
        "gu_voice": (
            "સામાન્ય રોકાણકારના મનમાં ઊઠતા સીધા સવાલોના જવાબ આપતો કુદરતી સંવાદ અંદાજ — "
            "બધા H2 હેડિંગ્સ સાદા પ્રશ્નો રૂપે રાખો અને દરેકના પહેલા જ વાક્યમાં સીધો જવાબ આપો."
        ),
        "gu_h2_examples": (
            "દા.ત. `{short_comp} ના આ નવા ઓર્ડરમાં શું સામેલ છે?`, `કંપનીના હાલના કદ સામે આ ઓર્ડર કેટલો મહત્વનો?`, "
            "`કામ પૂરું કરવામાં કયા મુદ્દા ધ્યાનમાં રાખવા?`"
        ),
        "hi_voice": (
            "आम निवेशक के मन में उठने वाले सीधे सवालों के जवाब देने वाली स्वाभाविक शैली — "
            "सभी H2 हेडिंग सहज सवालों के रूप में हों और हर सेक्शन की पहली लाइन में सीधा जवाब मिले।"
        ),
        "hi_h2_examples": (
            "जैसे: `{short_comp} के इस नए ऑर्डर में असल में क्या शामिल है?`, "
            "`कंपनी के मौजूदा आकार के मुकाबले यह डील कितनी बड़ी है?`, `काम पूरा करने में किन बातों पर नजर रहेगी?`"
        ),
        "ta_voice": "முதலீட்டாளர் மனதில் எழும் இயல்பான கேள்விகளுக்கு முதல் வரியிலேயே நேரடியாகப் பதிலளிக்கும் நடை.",
        "te_voice": "ఇన్వెస్టర్ల మనసులో వచ్చే సహజమైన ప్రశ్నలకు మొదటి వాక్యంలోనే సూటిగా సమాధానమిచ్చే శైలి.",
    },
]


def select_human_writing_style(uid="", recent_posts=None):
    """ક્રમિક પોસ્ટ્સ એકસરખી બોટ-ટેમ્પલેટ જેવી ન લાગે તે માટે 4 કુદરતી માનવીય ન્યૂઝરૂમ અંદાજ રોટેટ કરે છે (પેજ લેઆઉટ એ જ સાફ રહે છે)."""
    seed_val = int(hashlib.md5(str(uid or get_ist_now().isoformat()).encode("utf-8")).hexdigest()[:6], 16)
    chosen = HUMAN_WRITING_STYLES[seed_val % len(HUMAN_WRITING_STYLES)]
    last_style = ""
    for rp in (recent_posts or [])[:5]:
        if isinstance(rp, dict) and rp.get("writing_style"):
            last_style = str(rp["writing_style"]).strip()
            break
    if last_style and chosen["id"] == last_style:
        chosen = HUMAN_WRITING_STYLES[(seed_val + 1) % len(HUMAN_WRITING_STYLES)]
    return chosen


def build_dynamic_editorial_angle(prelim_analytics, screener_info, uid="", style_cfg=None, short_comp=""):
    """ફોર્મેટ બદલવાને બદલે આજના વાસ્તવિક આંકડા (Order/MCap %, 6M ઓર્ડર, ડેટ, ROCE) ના આધારે ઊંડાણપૂર્વકનો એંગલ બનાવે છે."""
    ratio = prelim_analytics.get("ratio_pct")
    prev_6m = int(prelim_analytics.get("prev_count_6m") or 0)
    total_6m = int(prelim_analytics.get("total_orders_6m") or 1)
    total_val_6m = float(prelim_analytics.get("total_val_6m") or 0.0)
    roce = (screener_info or {}).get("roce")
    d_to_e = (screener_info or {}).get("debt_to_equity")

    style_obj = style_cfg or EDITORIAL_VOICE_CONFIG
    sc = short_comp or "the company"
    h2_guide = style_obj["en_h2_examples"].replace("{short_comp}", sc)

    data_points = []
    if ratio is not None and ratio >= 5.0:
        data_points.append(
            f"HIGH-IMPACT DEAL RATIO: This single contract equals roughly {ratio:.2f}% of the company's market cap — "
            "large enough to move its revenue needle meaningfully across the execution window."
        )
    elif ratio is not None and ratio >= 1.0:
        data_points.append(
            f"MEANINGFUL ORDER SIZE: The deal works out to about {ratio:.2f}% of current market cap, "
            "adding steady near-term billing visibility."
        )
    if prev_6m >= 1:
        data_points.append(
            f"6-MONTH ORDER TRACK RECORD: This is order #{total_6m} tracked for the company in the past 6 months "
            f"(cumulative tracked value ~₹{total_val_6m:,.2f} crore)."
        )
    if roce is not None and roce < 0:
        data_points.append(
            f"PROFITABILITY CHECK: Public data shows ROCE at {roce:.1f}%, so billing discipline and cost control on this job matter closely."
        )
    if d_to_e is not None and d_to_e <= 0.20:
        data_points.append(
            f"BALANCE-SHEET COMFORT: Low Debt-to-Equity ({d_to_e:.2f}) leaves working-capital room to execute the contract smoothly."
        )
    if not data_points:
        data_points.append(
            "NUMBERS & FILING FOCUS: Anchor the report strictly around exact contract value, awarding client, delivery period, and balance-sheet numbers."
        )

    joined_pts = "\n- ".join(data_points)
    return (
        f"EDITORIAL APPROACH [{style_obj['id']}]: {style_obj['en_voice']}\n"
        f"KEY VERIFIED DATA ANGLES:\n- {joined_pts}\n"
        f"HEADING CRAFT INSTRUCTION: {h2_guide}"
    )


def enforce_english_digits(obj):
    if isinstance(obj, str):
        return obj.translate(INDIC_DIGIT_TRANS)
    if isinstance(obj, list):
        return [enforce_english_digits(x) for x in obj]
    if isinstance(obj, dict):
        return {k: enforce_english_digits(v) for k, v in obj.items()}
    return obj


def clean_meta_description(text, max_len=155, lang_code="en"):
    s = " ".join(str(text or "").split()).strip()
    end_punct = "।" if lang_code == "hi" else "."
    if len(s) <= max_len:
        if s and s[-1] not in ".!?।":
            s += end_punct
        return s
    # પ્રથમ સંપૂર્ણ વાક્ય max_len અંદર સમાઈ જતું હોય તો તેને જ રાખો
    sentence_cut = re.split(r"(?<=[.!?।])\s+", s)
    if sentence_cut and 90 <= len(sentence_cut[0]) <= max_len:
        return sentence_cut[0].strip()
    cut = s[:max_len].rsplit(" ", 1)[0].rstrip(" ,;:-–—")
    if lang_code == "en":
        parts = cut.split()
        while parts and re.sub(r"[^a-z]", "", parts[-1].lower()) in DANGLING_META_ENDINGS:
            parts.pop()
        cut = " ".join(parts).rstrip(" ,;:-–—")
    if not cut:
        cut = s[:max_len].strip().rstrip(" ,;:-–—")
    if cut and cut[-1] not in ".!?।":
        cut += end_punct
    return cut


def clean_grammar_typos(obj, lang_hint=""):
    if isinstance(obj, str):
        s = obj
        if s.count("—") > 1:
            em_parts = s.split("—")
            s = em_parts[0] + "—" + " - ".join(em_parts[1:])
        s = re.sub(r"(₹|Rs\.?\s*)(\d)(\d{2}),(\d{2}),(\d{2}),(\d{3})\b", r"\1\2,\3,\4,\5,\6", s)

        s = re.sub(r"\bNo\s*\(\s*False\s*\)", "No (Arm's length; no promoter interest)", s, flags=re.I)
        s = s.replace("ના (ખોટું)", "ના (કોઈ પ્રમોટર હિત નથી)")
        s = s.replace("नहीं (False)", "नहीं (कोई प्रमोटर हित नहीं)")
        s = s.replace("नहीं (गलत)", "नहीं (कोई प्रमोटर हित नहीं)")
        s = s.replace("இல்லை (தவறு)", "இல்லை (புரொமோட்டர் தொடர்பு இல்லை)")
        s = s.replace("కాదు (తప్పు)", "కాదు (ప్రమోటర్ ఆసక్తి లేదు)")
        s = re.sub(r"\s*\(\s*(?:False|True|ખોટું|સાચું|गलत|सही|தவறு|తప్పు)\s*\)", "", s, flags=re.I)

        s = re.sub(r"\ban\s+(Rs\.?|₹)", r"a \1", s)
        s = re.sub(r"\bAn\s+(Rs\.?|₹)", r"A \1", s)
        for pat, rep in AUTO_REPLACE_CLICHES:
            s = re.sub(pat, rep, s, flags=re.IGNORECASE)

        if lang_hint == "hi" or re.search(r"[\u0900-\u097F]", s):
            s = re.sub(r"का\s+कुल\s+वित्तीय\s+मूल्य\s+इसमें\s+लागू", "के कुल मूल्य में लागू", s)
            s = s.replace("ई-नीलामी वास्तुकला", "ई-नीलामी सिस्टम")
            s = s.replace("वास्तुकला को तैनात", "सिस्टम को तैनात")
            s = s.replace("अनुसूचित इवेंट्स", "निर्धारित इवेंट्स")
            s = s.replace("अनुसूचित ई-नीलामी", "निर्धारित ई-नीलामी")
            s = s.replace("परिचालन दृश्यता", "कामकाज में स्थिरता")
            s = s.replace("परिचालन अनुपात", "ऑपरेटिंग मार्जिन")
            s = s.replace("पॉड ऐश", "पॉन्ड ऐश")
            s = s.replace("पॉड एश", "पॉन्ड ऐश")
            s = s.replace("तार्किक चुनौती", "लॉजिस्टिक्स से जुड़ी चुनौती")
            s = s.replace("तार्किक चुनौतियां", "लॉजिस्टिक्स से जुड़ी चुनौतियां")
            s = s.replace("तार्किक चुनौतियाँ", "लॉजिस्टिक्स से जुड़ी चुनौतियाँ")
            s = s.replace("मजबूत बैलेंस शीट लचीलेपन", "मजबूत बैलेंस शीट")
            s = s.replace("विद्युत ग्रिड एकीकरण", "इलेक्ट्रिकल सिस्टम")
            s = s.replace("अग्नि सुरक्षा प्रणालियों", "फायर सेफ्टी सिस्टम")
            s = s.replace("एचवीएसी डक्टिंग", "HVAC सिस्टम")
            s = s.replace("की वास्तविकताओं</h2>", "की जमीनी चुनौतियां</h2>")
            s = s.replace("रणनीतिक बाजार आदेश", "रणनीतिक कॉन्ट्रैक्ट")
            s = s.replace("बाजार आदेश", "नया ऑर्डर")
            s = s.replace("यह ध्यान देने योग्य है कि", "खास बात यह है कि")
            s = s.replace("यह उल्लेखनीय है कि", "गौरतलब है कि")
            s = s.replace("निष्कर्ष के तौर पर", "संक्षेप में")
            s = s.replace("परिचालन पदचिह्न", "कारोबारी विस्तार")
            s = s.replace("निष्पादन रोडमैप", "कामकाज की योजना")
            s = s.replace("त्रैमासिक", "तिमाही")
            s = re.sub(r"(\d[\d,\.]*)\s+crores?\b", r"\1 करोड़", s, flags=re.IGNORECASE)
            s = re.sub(r"(\d[\d,\.]*)\s+lakhs?\b", r"\1 लाख", s, flags=re.IGNORECASE)

        if lang_hint == "gu" or re.search(r"[\u0A80-\u0AFF]", s):
            s = s.replace("સ્થિર ઓપરેશનલ દ્રશ્યતા", "કામગીરીમાં સ્થિરતા")
            s = s.replace("ઓપરેશનલ દ્રશ્યતા", "કામગીરીમાં સ્થિરતા")
            s = s.replace("ઓપરેશનલ ગુણોત્તર", "ઓપરેટિંગ માર્જિન")
            s = s.replace("મૂડી-સઘન", "વધુ મૂડીની જરૂરિયાતવાળા")
            s = s.replace("આદેશનો અમલ", "કરારનો અમલ")
            s = s.replace("ઈ-ઓક્શનની આવર્તન", "ઈ-ઓક્શનની નિયમિતતા")
            s = s.replace("આવર્તન પર આધાર", "નિયમિતતા પર આધાર")
            s = s.replace("બૌર્સીસ પર", "શેરબજારમાં")
            s = s.replace("બૌર્સીસ", "શેરબજાર")
            s = s.replace("મહિનાની વિંડોઝમાં", "મહિનાના સમયગાળામાં")
            s = s.replace("વિંડોઝમાં", "સમયગાળામાં")
            s = s.replace("રોકડ પ્રવાહનું ઉત્પાદન", "રોકડ પ્રવાહ (કેશ ફ્લો)")
            s = s.replace("નૂર ફુગાવા અને ટ્રાન્સફર વિલંબ", "માલવહન ખર્ચમાં વધારા અને પરિવહન વિલંબ")
            s = s.replace("નૂર ફુગાવા", "માલવહન ખર્ચમાં વધારા")
            s = s.replace("રિયલૅઝેશન", "વસૂલાત")
            s = s.replace("જીવવામાં આવેલા", "મેળવેલા")
            s = s.replace("કરવાનો સમયમર્યાદા", "કરવાની સમયમર્યાદા")
            s = s.replace("કરવાનો સમયપત્રક છે", "કરવાનું આયોજન છે")
            s = s.replace("સમયપત્રક છે", "આયોજન છે")
            s = s.replace("શૂન્ય દેવા-ઇક્વિટીની સ્થિતિ", "લગભગ દેવામુક્ત સ્થિતિ")
            s = s.replace("શૂન્ય દેવા-ઇક્વિટી", "લગભગ દેવામુક્ત")
            s = s.replace("ઓર્ડર બુક રિપ્લેનિશમેન્ટથી", "ઓર્ડર બુકમાં વધારાથી")
            s = s.replace("ઓર્ડર બુક રિપ્લેનિશમેન્ટ", "ઓર્ડર બુકમાં વધારો")
            s = s.replace("લેબર ડિપ્લોયમેન્ટ", "કામદારોની ઉપલબ્ધતા")
            s = s.replace("મજબૂત બેલેન્સ શીટ ફ્લેક્સિબિલિટી", "મજબૂત બેલેન્સ શીટ")
            s = s.replace("બેલેન્સ શીટ ફ્લેક્સિબિલિટી", "મજબૂત બેલેન્સ શીટ")
            s = s.replace("અર્બન બિલ્ડિંગ પોર્ટફોલિયો", "શહેરી બાંધકામ પોર્ટફોલિયો")
            s = s.replace("formal ઘોષણા", "સત્તાવાર જાહેરાત")
            s = s.replace("પ્રમોટર ગ્રુપની entities", "પ્રમોટર ગ્રુપની કંપનીઓ")
            s = s.replace("થયેલું વ્યવહાર", "થયેલો વ્યવહાર")
            s = s.replace("સંચિત મહત્તમ", "કુલ મહત્તમ")
            s = s.replace("ઓપરેશનલ ફૂટપ્રિન્ટ", "બિઝનેસ વિસ્તાર")
            s = s.replace("એક્ઝિક્યુશન રોડમેપ", "કામગીરીની રૂપરેખા")
            s = s.replace("કામનું અવકાશ", "કામનો વ્યાપ")
            s = s.replace("રક્ષણ મંત્રાલય", "સંરક્ષણ મંત્રાલય")
            s = s.replace("અંગેનો ખુલાસા", "અંગેનો ખુલાસો")
            s = s.replace("અંતમાં કહીએ તો", "ટૂંકમાં")
            s = s.replace("સારાંશમાં કહીએ તો", "ટૂંકમાં")
            s = s.replace("એ નોંધવું મહત્વપૂર્ણ છે કે", "ખાસ વાત એ છે કે")
            s = s.replace("નોંધનીય છે કે", "મહત્વનું છે કે")
            s = re.sub(r"(\d[\d,\.]*)\s+crores?\b", r"\1 કરોડ", s, flags=re.IGNORECASE)
            s = re.sub(r"(\d[\d,\.]*)\s+lakhs?\b", r"\1 લાખ", s, flags=re.IGNORECASE)

        if lang_hint == "ta" or re.search(r"[\u0B80-\u0BFF]", s):
            s = re.sub(r"(\d[\d,\.]*)\s+crores?\b", r"\1 கோடி", s, flags=re.IGNORECASE)
            s = re.sub(r"(\d[\d,\.]*)\s+lakhs?\b", r"\1 லட்சம்", s, flags=re.IGNORECASE)

        if lang_hint == "te" or re.search(r"[\u0C00-\u0C7F]", s):
            s = re.sub(r"(\d[\d,\.]*)\s+crores?\b", r"\1 కోట్లు", s, flags=re.IGNORECASE)
            s = re.sub(r"(\d[\d,\.]*)\s+lakhs?\b", r"\1 లక్షలు", s, flags=re.IGNORECASE)

        return s
    if isinstance(obj, list):
        return [clean_grammar_typos(x, lang_hint=lang_hint) for x in obj]
    if isinstance(obj, dict):
        cleaned_d = {k: clean_grammar_typos(v, lang_hint=lang_hint) for k, v in obj.items()}
        for hk in ("english_html", "body_html"):
            if isinstance(cleaned_d.get(hk), str):
                cleaned_d[hk] = re.sub(r"(<h2[^>]*>)\s*\d{1,2}[.)]\s+", r"\1", cleaned_d[hk], flags=re.I)
        return cleaned_d
    return obj


def strip_html(html_str):
    txt = re.sub(r"<[^>]+>", " ", str(html_str or ""))
    return " ".join(txt.split())


def load_history():
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return {"keys": data, "titles": []}
                data.setdefault("keys", [])
                data.setdefault("titles", [])
                return data
        except Exception:
            pass
    return {"keys": [], "titles": []}


def save_history(history_dict):
    history_dict["keys"] = history_dict["keys"][-1500:]
    history_dict["titles"] = history_dict["titles"][-500:]
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history_dict, f, ensure_ascii=False, indent=2)


def extract_company_prefix_from_title(title):
    part = re.split(r"\s[-–—:|]\s", title, maxsplit=1)[0].strip()
    part = re.sub(r"\(.*?\)", "", part).strip()
    return part[:60]


def extract_scrip_code_from_text(text, link=""):
    m_url = re.search(r"Scripcode=(\d{6})\b", str(link or ""), flags=re.I)
    if m_url:
        return m_url.group(1)
    m_txt = re.search(
        r"(?:bse\s*)?(?:scrip|security|stock)\s*(?:code|id|no\.?)?\s*[:\-–]?\s*(\d{6})\b",
        str(text or "")[:3500],
        flags=re.I,
    )
    if m_txt:
        return m_txt.group(1)
    return ""


def normalize_company_day_key(company_text, event_type="ORDER"):
    clean = re.sub(r"[^a-z0-9\s]", " ", company_text.lower())
    stop = {"limited", "ltd", "india", "ind", "private", "pvt", "the", "of", "and", "co", "corp", "corporation", "industries", "enterprises"}
    words = [w for w in clean.split() if w not in stop and len(w) > 1]
    today_str = get_ist_now().strftime("%Y-%m-%d")
    return f"{today_str}|{'_'.join(words[:3])}|{event_type}"


def _parse_exchange_dt(pub_str):
    """ISO (YYYY-MM-DD...) તેમજ ભારતીય DD-MM-YYYY / DD/MM/YYYY બંને ફોર્મેટ ચોકસાઈથી પાર્સ કરે છે."""
    clean_pub = re.sub(r"\bIST\b", "+0530", str(pub_str or "").strip())
    if not clean_pub:
        return None
    if re.match(r"^\d{4}-\d{2}-\d{2}", clean_pub):
        dt = date_parser.parse(clean_pub, dayfirst=False)
    else:
        dt = date_parser.parse(clean_pub, dayfirst=True)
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


def is_order_win_filing(title, summary, subcat=""):
    text = f"{title} {summary} {subcat}"
    if NON_ORDER_EXCLUDE_PATTERN.search(text):
        return False
    sub_low = str(subcat or "").lower()
    if "award of order" in sub_low or "receipt of order" in sub_low:
        return True
    return bool(ORDER_WIN_PATTERN.search(text))


def _extract_core_company_words(cname):
    stop = {
        "limited", "ltd", "india", "ind", "private", "pvt", "the", "of", "and",
        "corporation", "corp", "company", "co", "engineers", "industries",
        "enterprises", "infrastructure", "infrastructures"
    }
    generic_only = {
        "power", "energy", "solar", "infra", "projects", "transmission",
        "steel", "pharma", "chemicals", "motors", "finance", "capital",
        "solutions", "systems", "technologies", "tech", "logistics", "rail",
        "telecom", "metals", "textiles", "foods", "agro", "auto", "bank",
        "housing", "constructions", "construction", "engineering",
    }
    comp_clean = re.sub(r"[^a-z0-9\s]", " ", str(cname or "").lower()).strip()
    words = [w for w in comp_clean.split() if w not in stop and len(w) >= 2]
    if not words:
        words = [w for w in comp_clean.split() if len(w) >= 1]
    selected = words[:2]
    # માત્ર 1 સામાન્ય સેક્ટર શબ્દ ("power", "solar" વગેરે) હોય તો બીજી કંપની સાથે ખોટું મેચ ન થાય
    if len(selected) == 1 and selected[0] in generic_only:
        return []
    return selected


def _matches_company_words(text, comp_words):
    """Whole-word મેચિંગ: 'om' ક્યારેય 'company'/'from'/'telecom' અંદર ખોટી રીતે મેચ ન થાય."""
    if not comp_words or not text:
        return False
    norm_text = re.sub(r"[^a-z0-9\s]", " ", str(text).lower())
    return all(re.search(rf"\b{re.escape(w)}\b", norm_text) for w in comp_words)


def is_company_posted_today(company_names, recent_posts):
    today_tag = get_ist_now().strftime("%Y-%m-%d")
    today_disp = get_ist_now().strftime("%d %b %Y").lower()

    for cname in company_names:
        comp_words = _extract_core_company_words(cname)
        if not comp_words:
            continue
        for p in recent_posts:
            p_iso = str(p.get("iso_date") or p.get("published") or "")[:10]
            p_date = str(p.get("date") or "").lower()
            is_same_day = (p_iso == today_tag) or (today_disp in p_date)
            p_title_low = str(p.get("title", "")).lower()
            if is_same_day and _matches_company_words(p_title_low, comp_words):
                return True
    return False


def is_filing_url_already_tracked(link, existing_orders):
    norm_link = str(link or "").strip().rstrip("/").lower()
    if not norm_link:
        return False
    for o in (existing_orders or []):
        if isinstance(o, dict) and str(o.get("filing_url") or "").strip().rstrip("/").lower() == norm_link:
            return True
    return False


def is_same_order_posted_recently(company_names, order_value_short, recent_posts, existing_orders=None, days_back=30):
    """છેલ્લા 30 દિવસમાં એ જ કંપની + એ જ ઓર્ડર રકમ વેબસાઈટ (200 પોસ્ટ) અથવા orders/data.json (1000 ઓર્ડર) માં હોય તો બ્લોક કરે છે."""
    num_match = re.search(r"(\d[\d,\.]*)", str(order_value_short or ""))
    if not num_match:
        return False
    val_num = num_match.group(1).replace(",", "")
    if len(val_num) < 2:
        return False
    val_int = val_num.split(".")[0]
    try:
        val_float = float(val_num)
    except Exception:
        val_float = 0.0

    cutoff = get_ist_now() - timedelta(days=days_back)
    comp_word_sets = [_extract_core_company_words(c) for c in company_names if c]
    comp_word_sets = [ws for ws in comp_word_sets if ws]
    if not comp_word_sets:
        return False

    # 1. Website posts index (છેલ્લી 200 પોસ્ટ્સ) માં ચેક
    for p in (recent_posts or []):
        iso_raw = str(p.get("iso_date") or "").strip()
        if iso_raw:
            try:
                pdt = datetime.fromisoformat(iso_raw)
                if pdt.tzinfo is None:
                    pdt = pdt.replace(tzinfo=IST_TZ)
                if pdt < cutoff:
                    continue
            except Exception:
                pass
        p_title_low = str(p.get("title", "")).lower().replace(",", "")
        if any(_matches_company_words(p_title_low, ws) for ws in comp_word_sets):
            if val_num in p_title_low or val_int in p_title_low:
                return True

    # 2. orders/data.json (છેલ્લા 1000 ઓર્ડર) માં ચેક
    for o in (existing_orders or []):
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
            if val_float > 0 and o_val > 0 and abs(o_val - val_float) <= max(1.0, val_float * 0.02):
                return True
            o_disp = str(o.get("order_value_display") or "").replace(",", "")
            if val_num in o_disp or val_int in o_disp:
                return True

    return False


def is_duplicate_post(company_name, seo_title, recent_posts, history_titles):
    all_titles = [p.get("title", "") for p in recent_posts] + history_titles
    new_norm = re.sub(r"[^a-z0-9\s]", "", str(seo_title or "").lower()).strip()
    comp_words = _extract_core_company_words(company_name)

    for old_t in all_titles:
        old_norm = re.sub(r"[^a-z0-9\s]", "", str(old_t).lower()).strip()
        if not old_norm or not new_norm:
            continue
        ratio = difflib.SequenceMatcher(None, new_norm, old_norm).ratio()
        same_company = _matches_company_words(old_norm, comp_words)

        if (same_company and ratio >= 0.75) or ratio >= 0.88:
            print(f"   ℹ️ Duplicate matched ({ratio:.2f}) with existing title: {old_t}")
            return True

    if is_company_posted_today([company_name], recent_posts):
        return True
    return False


# ================= SEBI-SAFE DATA ANALYTICS =================
def fetch_existing_orders_data():
    try:
        url = f"{SITE_BASE_URL}/orders/data.json?v={int(time.time())}"
        r = requests.get(url, headers=HEADERS, timeout=12)
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, list):
                return data
    except Exception as e:
        print(f"   ℹ️ Could not load orders/data.json for momentum check: {e}")
    return []


def compute_sebi_safe_analytics(company_names, order_val_cr, screener_info, existing_orders):
    mcap_cr = float((screener_info or {}).get("mcap_cr") or 0)
    cmp_val = (screener_info or {}).get("cmp")
    high_52w = (screener_info or {}).get("high_52w")
    low_52w = (screener_info or {}).get("low_52w")

    ratio_pct = None
    impact_levels = {
        "en": "Not Quantified",
        "gu": "રકમ મુજબ મૂલ્યાંકન",
        "hi": "आंकड़ों पर आधारित",
        "ta": "தரவு அடிப்படையிலானது",
        "te": "డేటా ఆధారితం",
    }
    impact_color = "#475569"

    if order_val_cr > 0 and mcap_cr > 0:
        ratio_pct = round((order_val_cr / mcap_cr) * 100.0, 2)
        if ratio_pct >= 5.0:
            impact_levels = {
                "en": "High Revenue Impact",
                "gu": "ઊંચી રેવન્યુ અસર (High Impact)",
                "hi": "उच्च रेवेन्यू प्रभाव (High Impact)",
                "ta": "அதிக வருவாய் தாக்கம் (High Impact)",
                "te": "అధిక ఆదాయ ప్రభావం (High Impact)",
            }
            impact_color = "#b91c1c"
        elif ratio_pct >= 1.0:
            impact_levels = {
                "en": "Moderate Business Impact",
                "gu": "મધ્યમ બિઝનેસ અસર (Moderate)",
                "hi": "मध्यम बिजनेस प्रभाव (Moderate)",
                "ta": "மிதமான வணிகத் தாக்கம் (Moderate)",
                "te": "మధ్యస్థ వ్యాపార ప్రభావం (Moderate)",
            }
            impact_color = "#111827"
        else:
            impact_levels = {
                "en": "Routine Order Addition",
                "gu": "નિયમિત ઓર્ડર ઉમેરો (Routine)",
                "hi": "नियमित ऑर्डर वृद्धि (Routine)",
                "ta": "வழக்கமான ஆர்டர் சேர்க்கை (Routine)",
                "te": "సాధారణ ఆర్డర్ జోడింపు (Routine)",
            }
            impact_color = "#475569"

    from_high_pct = None
    from_low_pct = None
    if cmp_val and high_52w and low_52w and high_52w > 0 and low_52w > 0:
        from_high_pct = round(((high_52w - cmp_val) / high_52w) * 100.0, 1)
        from_low_pct = round(((cmp_val - low_52w) / low_52w) * 100.0, 1)

    prev_count_6m = 0
    prev_val_6m = 0.0
    cutoff_6m = get_ist_now() - timedelta(days=180)
    today_tag = get_ist_now().strftime("%Y-%m-%d")

    core_word_sets = [_extract_core_company_words(cn) for cn in company_names if cn]
    core_word_sets = [ws for ws in core_word_sets if ws]

    for o in (existing_orders or []):
        if not isinstance(o, dict):
            continue
        o_comp = str(o.get("company_name") or "").lower()
        if not any(_matches_company_words(o_comp, ws) for ws in core_word_sets):
            continue
        iso_raw = str(o.get("iso_date") or "").strip()
        if iso_raw[:10] == today_tag:
            continue
        if iso_raw:
            try:
                odt = datetime.fromisoformat(iso_raw)
                if odt.tzinfo is None:
                    odt = odt.replace(tzinfo=IST_TZ)
                if odt < cutoff_6m:
                    continue
            except Exception:
                continue
        prev_count_6m += 1
        try:
            ov = float(o.get("order_value_cr") or 0)
            if ov > 0:
                prev_val_6m += ov
        except Exception:
            pass

    total_orders_6m = prev_count_6m + 1
    total_val_6m = round(prev_val_6m + (order_val_cr if order_val_cr > 0 else 0.0), 2)

    return {
        "order_val_cr": order_val_cr,
        "mcap_cr": mcap_cr,
        "ratio_pct": ratio_pct,
        "impact_levels": impact_levels,
        "impact_level_en": impact_levels["en"],
        "impact_color": impact_color,
        "cmp": cmp_val,
        "high_52w": high_52w,
        "low_52w": low_52w,
        "from_high_pct": from_high_pct,
        "from_low_pct": from_low_pct,
        "prev_count_6m": prev_count_6m,
        "total_orders_6m": total_orders_6m,
        "total_val_6m": total_val_6m,
    }


# ================= DOUBLE-VERIFICATION FOR ORDER TRACKER NUMBERS =================
def double_verify_order_value_cr(raw_val_cr, doc_text, english_html, seo_title):
    v = 0.0
    try:
        if raw_val_cr is not None and str(raw_val_cr).strip() != "":
            cleaned = re.sub(r"[^0-9.]", "", str(raw_val_cr))
            v = round(float(cleaned), 2) if cleaned else 0.0
    except Exception:
        v = 0.0

    doc_clean = str(doc_text or "").replace(",", "")
    article_blob = f"{seo_title} {strip_html(english_html)}"
    art_clean = article_blob.replace(",", "")

    def _in_doc_check(val_num):
        cands = {
            f"{val_num:.2f}".rstrip("0").rstrip("."),
            f"{val_num:.1f}".rstrip("0").rstrip("."),
            str(int(round(val_num))),
            str(int(val_num)),
        }
        lv = val_num * 100.0
        if lv >= 10:
            cands.add(str(int(round(lv))))
            cands.add(f"{lv:.2f}".rstrip("0").rstrip("."))
        inr_v = val_num * 10000000.0
        if inr_v >= 100000:
            cands.add(str(int(round(inr_v))))
        return any(c in doc_clean for c in cands if len(c) >= 2)

    # જો raw_val_cr == 0 (Undisclosed) હોય, તો આર્ટિકલમાંથી Market Cap કે 6-મહિનાના જૂના ઓર્ડરની રકમ (દા.ત. ₹73.18 Cr)
    # ખોટી રીતે ન પકડાઈ જાય તે માટે માત્ર આજના સત્તાવાર PDF/XBRL (doc_text) માં હાજર હોય તેવો જ આંકડો માન્ય ગણો!
    if v <= 0:
        for m_cr in re.finditer(r"(?:rs\.?|₹|inr)\s*([0-9,]+(?:\.[0-9]+)?)\s*(?:cr|crores?)\b", article_blob, flags=re.I):
            cand_v = round(float(m_cr.group(1).replace(",", "")), 2)
            if cand_v > 0 and _in_doc_check(cand_v):
                v = cand_v
                break
        if v <= 0:
            for m_lk in re.finditer(r"(?:rs\.?|₹|inr)\s*([0-9,]+(?:\.[0-9]+)?)\s*(?:lakh|lakhs)\b", article_blob, flags=re.I):
                cand_v = round(float(m_lk.group(1).replace(",", "")) / 100.0, 2)
                if cand_v > 0 and _in_doc_check(cand_v):
                    v = cand_v
                    break

    if v <= 0:
        return 0.0, False

    candidates = {
        f"{v:.2f}".rstrip("0").rstrip("."),
        f"{v:.1f}".rstrip("0").rstrip("."),
        str(int(round(v))),
        str(int(v)),
    }
    in_doc = _in_doc_check(v)
    in_art = any(c in art_clean for c in candidates if len(c) >= 1)
    return v, bool(in_doc and in_art)


# ================= GOOGLE TRENDS & LIVE INVESTOR QUERY SOLVER =================
def fetch_live_order_trending_keywords(company_name: str, short_company_name: str = "") -> dict:
    """
    Google Trends India માં છેલ્લા 1 કલાક (Last-1-Hour Realtime) માં સૌથી વધુ સર્ચ થતા કીવૉર્ડને
    પ્રથમ પ્રાથમિકતા અને છેલ્લા 24 કલાક (Last-24-Hours) માં સૌથી વધુ સર્ચ થતા પોસ્ટ-અનુરૂપ
    કીવૉર્ડ્સને બીજી પ્રાથમિકતા આપીને Focus Keyword + Laser-Focused Keyword Bundle લાવે છે.
    બિનજરૂરી, જંક અને SEBI-અસુરક્ષિત કીવૉર્ડ્સ 100% બ્લોક!
    """
    base = re.sub(
        r"\b(limited|ltd|india|private|pvt|industries|enterprises|technologies|solutions|infra|infrastructure|projects|engineering|engineers)\b",
        "",
        str(short_company_name or company_name or ""),
        flags=re.I,
    )
    base = " ".join(base.split()).strip()
    if len(base) < 2:
        base = re.sub(r"\b(limited|ltd|private|pvt)\b", "", str(short_company_name or company_name or ""), flags=re.I).strip()
    if len(base) < 2:
        return {"focus_keyword": "new order news", "last_1h": [], "last_24h": [], "all_keywords": []}

    base_low = base.lower()
    base_tokens = [w for w in re.findall(r"[a-z0-9]+", base_low) if len(w) >= 2]
    now_utc = datetime.now(timezone.utc)

    # SEBI-અસુરક્ષિત અને બિનજરૂરી/જંક કીવૉર્ડ્સ સંપૂર્ણ બ્લોક
    unsafe_and_junk_terms = (
        "target", "buy", "sell", "prediction", "multibagger", "forecast", "tips",
        "telegram", "whatsapp", "tomorrow", "2027", "2028", "2029", "2030",
        "future price", "upper circuit", "lower circuit", "jackpot", "sure shot",
        "login", "career", "careers", "jobs", "recruitment", "salary", "interview",
        "customer care", "helpline", "contact number", "address", "head office",
        "wikipedia", "screener", "moneycontrol", "groww", "zerodha", "angel one",
        "chittorgarh", "investorgain", "ipowatch", "dividend", "bonus", "split",
        "q1", "q2", "q3", "q4", "quarterly result", "balance sheet", "annual report",
        "pdf download", "logo", "owner", "ceo", "founder", "meaning", "ipo",
    )
    relevant_intent_terms = (
        "order", "orders", "contract", "project", "loa", "win", "wins", "won",
        "news", "share", "stock", "today", "latest", "update", "deal", "tender",
    )

    last_1h_scored = []   # (score, query)
    last_24h_scored = []  # (score, query)
    seen_low = set()

    def _add_candidate(q_text, base_score=60, bucket="24h"):
        q_clean = " ".join(str(q_text or "").split()).strip()
        if not q_clean or len(q_clean) < 5 or len(q_clean) > 62:
            return
        low = q_clean.lower()
        if any(u in low for u in unsafe_and_junk_terms):
            return
        if not (base_low in low or (base_tokens and all(re.search(rf"\b{re.escape(t)}\b", low) for t in base_tokens[:2]))):
            return
        if not any(rt in low for rt in relevant_intent_terms):
            return
        if low in seen_low:
            return
        seen_low.add(low)

        sc = int(base_score)
        if "order" in low or "contract" in low or "loa" in low:
            sc += 40
        if "news" in low or "today" in low or "latest" in low:
            sc += 20
        if "share" in low or "stock" in low:
            sc += 10
        # ટૂંકા અને સીધા Focus Keyword ને વધારાનો સ્કોર (3-5 શબ્દો શ્રેષ્ઠ)
        wc = len(q_clean.split())
        if 2 <= wc <= 4:
            sc += 18
        elif wc > 6:
            sc -= 15

        if bucket == "1h":
            last_1h_scored.append((sc, q_clean))
        else:
            last_24h_scored.append((sc, q_clean))

    # 1. LAST 1 HOUR (HIGHEST PRIORITY): Google Trends India Realtime Business/Finance
    try:
        rt_url = "https://trends.google.com/trends/api/realtimetrends?hl=en-IN&tz=-330&cat=b&fi=0&fs=0&geo=IN&ri=300&rs=20&sort=0"
        r_rt = requests.get(rt_url, headers=HEADERS, timeout=6)
        if r_rt.status_code == 200 and r_rt.text:
            body_rt = re.sub(r"^\)\]\}'\s*,?\s*", "", r_rt.text.strip())
            rt_data = json.loads(body_rt)
            for st in ((rt_data.get("storySummaries") or {}).get("trendingStories") or [])[:25]:
                for ent in (st.get("entityNames") or []):
                    _add_candidate(ent, base_score=150, bucket="1h")
                st_title = str(st.get("title") or "").strip()
                if st_title:
                    _add_candidate(st_title, base_score=140, bucket="1h")
    except Exception:
        pass

    # 2. LAST 1 HOUR & LAST 24 HOURS: Google Trends India RSS (Strictly <= 24h; <= 1.5h -> 1h bucket!)
    try:
        r = requests.get("https://trends.google.com/trending/rss?geo=IN", headers=HEADERS, timeout=6)
        if r.status_code == 200 and r.content:
            root = ET.fromstring(r.content)
            for item in root.findall(".//item"):
                t_el = item.find("title")
                if t_el is None or not t_el.text:
                    continue
                t_txt = t_el.text.strip()
                bucket_use = "24h"
                rec_score = 105
                pub_el = item.find("pubDate")
                if pub_el is not None and pub_el.text:
                    try:
                        from email.utils import parsedate_to_datetime
                        p_dt = parsedate_to_datetime(pub_el.text.strip())
                        if p_dt.tzinfo is None:
                            p_dt = p_dt.replace(tzinfo=timezone.utc)
                        age_hrs = max(0.0, (now_utc - p_dt.astimezone(timezone.utc)).total_seconds() / 3600.0)
                        if age_hrs > 24.5:
                            continue  # 24 કલાકથી જૂના ટ્રેન્ડ સ્કિપ
                        if age_hrs <= 1.5:
                            bucket_use = "1h"
                            rec_score = 155
                        elif age_hrs <= 6.0:
                            rec_score = 125
                    except Exception:
                        pass
                traffic_bonus = 0
                for ch in list(item):
                    if ch.tag.lower().endswith("approx_traffic") and ch.text:
                        dig = re.sub(r"[^0-9]", "", ch.text)
                        if dig:
                            tv = int(dig)
                            traffic_bonus = 25 if tv >= 20000 else (12 if tv >= 5000 else 0)
                _add_candidate(t_txt, base_score=rec_score + traffic_bonus, bucket=bucket_use)
    except Exception:
        pass

    # 3. LIVE GOOGLE INDIA SEARCH SUGGEST (gl=in) — Strictly Post-Relevant Order/News Queries
    seeds = (
        f"{base} new order",
        f"{base} order news",
        f"{base} order book",
        f"{base} share news today",
        f"{base} contract",
    )
    for s_idx, seed in enumerate(seeds):
        try:
            ac_url = (
                "https://suggestqueries.google.com/complete/search"
                f"?client=firefox&gl=in&hl=en&q={urllib.parse.quote(seed)}"
            )
            resp = requests.get(ac_url, headers=HEADERS, timeout=5)
            if resp.status_code == 200:
                payload = resp.json()
                suggestions = payload[1] if isinstance(payload, list) and len(payload) > 1 else []
                for rank_i, s in enumerate(suggestions[:3]):
                    _add_candidate(s, base_score=max(60, 96 - (s_idx * 4) - (rank_i * 3)), bucket="24h")
        except Exception:
            continue

    last_1h_scored.sort(key=lambda x: x[0], reverse=True)
    last_24h_scored.sort(key=lambda x: x[0], reverse=True)

    top_1h = [q for _sc, q in last_1h_scored[:3]]
    top_24h = [q for _sc, q in last_24h_scored[:4]]
    combined = list(dict.fromkeys(top_1h + top_24h))[:5]

    # Focus Keyword પસંદગી: છેલ્લા 1 કલાકનો ટોપ કીવૉર્ડ -> છેલ્લા 24 કલાકનો ટોપ ઓર્ડર કીવૉર્ડ -> ક્લીન ફોલબેક
    focus_kw = ""
    for cand in (top_1h + [q for q in top_24h if any(w in q.lower() for w in ("order", "contract", "loa"))] + top_24h):
        if 2 <= len(cand.split()) <= 5:
            focus_kw = cand
            break
    if not focus_kw:
        focus_kw = f"{base} new order"

    return {
        "focus_keyword": focus_kw,
        "last_1h": top_1h,
        "last_24h": top_24h,
        "all_keywords": combined or [focus_kw, f"{base} order news", f"{base} share news"],
    }


def fetch_live_order_trending_queries(company_name: str, short_company_name: str = "") -> list[str]:
    return fetch_live_order_trending_keywords(company_name, short_company_name).get("all_keywords", [])


# ================= 0% NUMERIC ERROR VERIFICATION ENGINE =================
def _num_token_variants(val_cr: float) -> set[str]:
    """કોઈપણ ₹ કરોડ આંકડાના સંભવિત સ્વરૂપો (Cr, Lakh, Million, પૂરા રૂપિયા) બનાવે છે."""
    tokens = set()
    if val_cr <= 0:
        return tokens
    for s in (
        f"{val_cr:.2f}".rstrip("0").rstrip("."),
        f"{val_cr:.1f}".rstrip("0").rstrip("."),
        str(int(round(val_cr))),
        str(int(val_cr)),
    ):
        if s and s != "0":
            tokens.add(s)
    lakh_v = val_cr * 100.0
    if lakh_v >= 1:
        tokens.add(f"{lakh_v:.2f}".rstrip("0").rstrip("."))
        tokens.add(str(int(round(lakh_v))))
    mn_v = val_cr * 10.0
    if mn_v >= 1:
        tokens.add(f"{mn_v:.2f}".rstrip("0").rstrip("."))
        tokens.add(str(int(round(mn_v))))
    inr_v = val_cr * 10000000.0
    if inr_v >= 100000:
        tokens.add(str(int(round(inr_v))))
        tokens.add(f"{inr_v:.2f}".rstrip("0").rstrip("."))
    return tokens


def verify_numeric_accuracy_en(en_data: dict, source_text: str, screener_info: dict | None = None, extra_allowed_vals=None) -> list[str]:
    """
    અંગ્રેજી ડ્રાફ્ટમાં આંકડાકીય 0% ભૂલની ખાતરી કરે છે:
    1) ઓર્ડર રકમ ઓફિશિયલ ફાઈલિંગમાં હાજર છે કે નહીં (Cr / Lakh / Million / exact INR)
    2) Lakh vs Crore (100x) યુનિટ ભૂલ પકડે છે
    3) Title, Prose અને HTML Table માં ઓર્ડર રકમ એકસરખી છે કે નહીં
    4) ખોટો 'zero debt' દાવો કે કાલ્પનિક સમયમર્યાદા (જ્યારે '-' હોય) રોકે છે
    """
    errs = []
    doc_raw = str(source_text or "")
    doc_clean = doc_raw.replace(",", "")
    en_html = str(en_data.get("english_html") or "")
    plain_html = strip_html(en_html)
    plain_nc = plain_html.replace(",", "")
    title_nc = str(en_data.get("seo_title_en") or "").replace(",", "")

    try:
        val_cr = round(float(re.sub(r"[^0-9.]", "", str(en_data.get("order_value_cr") or "0")) or 0.0), 2)
    except Exception:
        val_cr = 0.0

    if val_cr > 0:
        # A. 100x Lakh-vs-Crore Unit Guard
        val_core = f"{val_cr:.2f}".rstrip("0").rstrip(".")
        val_int = str(int(round(val_cr)))
        lakh_pat = re.compile(
            rf"(?:rs\.?|₹|inr)?\s*(?:{re.escape(val_core)}|{re.escape(val_int)})(?:\.\d+)?\s*(?:lakh|lakhs|lac|lacs)\b",
            flags=re.I,
        )
        cr_pat = re.compile(
            rf"(?:rs\.?|₹|inr)?\s*(?:{re.escape(val_core)}|{re.escape(val_int)})(?:\.\d+)?\s*(?:cr|crore|crores)\b",
            flags=re.I,
        )
        if lakh_pat.search(doc_clean) and not cr_pat.search(doc_clean):
            errs.append(
                f"CRITICAL 100x UNIT ERROR: Official filing states '{val_core} Lakhs' (= ₹{val_cr/100:.2f} Cr), "
                f"NOT ₹{val_core} Crore! Convert Lakhs ÷ 100 into Crores everywhere."
            )

        # B. Source presence verification
        variants = _num_token_variants(val_cr)
        in_doc = any(tok in doc_clean for tok in variants if len(tok) >= 2)
        if not in_doc and val_cr >= 1:
            # USD/EUR foreign-currency converted order હોય તો ફાઈલિંગમાં વિદેશી ચલણ ચકાસો
            has_fx = bool(re.search(r"\b(usd|us\$|eur|euro|sar|aed|gbp|million|mn|billion|bn)\b", doc_raw, flags=re.I))
            if not has_fx:
                errs.append(
                    f"NUMERIC MISMATCH: order_value_cr ({val_cr} Cr) could not be verified in the official filing text. "
                    "Recheck exact rupee/lakh/crore value from the filing."
                )

        # C. Consistency across title, body, and table
        cr_tokens = {val_core, f"{val_cr:.1f}".rstrip("0").rstrip("."), val_int}
        if not any(tok in plain_nc for tok in cr_tokens if tok):
            errs.append(f"Order value (₹{val_core} Cr) missing or mismatched inside english_html.")
        tbl_m = re.search(r"<table\b.*?</table>", en_html, flags=re.I | re.S)
        if tbl_m:
            tbl_nc = strip_html(tbl_m.group(0)).replace(",", "")
            if not any(tok in tbl_nc for tok in cr_tokens if tok):
                errs.append(f"Order value (₹{val_core} Cr) missing or mismatched inside the HTML <table>.")

        # D. Check every other "₹X crore" mention in prose isn't hallucinated
        mcap_cr = float((screener_info or {}).get("mcap_cr") or 0)
        for m in re.finditer(r"(?:₹|rs\.?|inr)\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(?:cr|crore|crores)\b", plain_html, flags=re.I):
            cited_str = m.group(1).replace(",", "")
            try:
                cited_f = float(cited_str)
            except Exception:
                continue
            if abs(cited_f - val_cr) <= max(0.5, val_cr * 0.02):
                continue
            if mcap_cr > 0 and abs(cited_f - mcap_cr) <= max(5.0, mcap_cr * 0.02):
                continue
            if extra_allowed_vals and any(ev > 0 and abs(cited_f - ev) <= max(0.5, ev * 0.02) for ev in extra_allowed_vals):
                continue
            cited_variants = _num_token_variants(cited_f)
            if not any(tok in doc_clean for tok in cited_variants if len(tok) >= 2):
                errs.append(
                    f"UNVERIFIED FIGURE: Prose mentions '₹{m.group(1)} crore' which does not appear in the official filing or Screener data. Remove or fix it."
                )
                break

    # E. False 'zero debt' guard against Screener D/E
    if screener_info and screener_info.get("debt_to_equity") is not None:
        de_val = float(screener_info.get("debt_to_equity") or 0.0)
        if de_val > 0.01 and re.search(r"\b(zero[- ]debt|debt[- ]free\s+financial\s+structure|completely\s+debt[- ]free)\b", plain_html, flags=re.I):
            errs.append(
                f"NUMERIC ACCURACY: Debt-to-Equity is {de_val:.2f} (not 0.00). Write 'low debt' or 'nearly debt-free', NOT 'zero debt' or 'debt-free'."
            )

    # F. If execution_timeline is '-', don't invent a duration inside the table
    exec_tl = str(en_data.get("execution_timeline") or "-").strip()
    if exec_tl in ("-", "", "Undisclosed", "N/A"):
        tbl_m = re.search(r"<table\b.*?</table>", en_html, flags=re.I | re.S)
        if tbl_m:
            rows = re.findall(r"<tr\b[^>]*>(.*?)</tr>", tbl_m.group(0), flags=re.I | re.S)
            for row in rows:
                r_txt = strip_html(row).lower()
                if "timeline" in r_txt or "period" in r_txt:
                    tds = re.findall(r"<td\b[^>]*>(.*?)</td>", row, flags=re.I | re.S)
                    if len(tds) >= 2:
                        td_val = strip_html(tds[-1]).strip()
                        if td_val not in ("-", "Not disclosed", "Not specified"):
                            if re.search(r"\b\d+\s*(?:months?|years?|weeks?|days?)\b", td_val, flags=re.I):
                                errs.append(
                                    f"NUMERIC MISMATCH: execution_timeline is '-', but table invents '{td_val}'. Keep '-' if undisclosed."
                                )

    return errs


def verify_numeric_accuracy_native(lang_data: dict, lang_code: str, en_data: dict, source_text: str = "", screener_info: dict | None = None, extra_allowed_vals=None) -> list[str]:
    """ગુજરાતી/હિન્દી/તમિલ/તેલુગુ ડ્રાફ્ટમાં આંકડાકીય 0% ભૂલ ચેક કરે છે (ઓર્ડર મૂલ્ય + કોઈ કાલ્પનિક ₹ આંકડો નહીં)."""
    errs = []
    lang_name = LANG_DISPLAY[lang_code]["name"]
    html_l = str(lang_data.get("body_html") or "")
    title_l = str(lang_data.get("seo_title") or "")
    plain_l = strip_html(html_l)
    plain_nc = plain_l.replace(",", "")
    title_nc = title_l.replace(",", "")

    try:
        ov_num = round(float(re.sub(r"[^0-9.]", "", str(en_data.get("order_value_cr") or "0")) or 0.0), 2)
    except Exception:
        ov_num = 0.0

    if ov_num > 0:
        num_tokens = {
            f"{ov_num:.2f}".rstrip("0").rstrip("."),
            f"{ov_num:.1f}".rstrip("0").rstrip("."),
            str(int(round(ov_num))),
        }
        if not any(tok in plain_nc for tok in num_tokens if tok):
            errs.append(f"Order value (₹{ov_num} Cr) missing or mismatched inside {lang_name} body_html.")
        if not any(tok in title_nc for tok in num_tokens if tok):
            errs.append(f"Order value (₹{ov_num} Cr) missing inside {lang_name} seo_title.")
        tbl_m = re.search(r"<table\b.*?</table>", html_l, flags=re.I | re.S)
        if tbl_m:
            tbl_nc = strip_html(tbl_m.group(0)).replace(",", "")
            if not any(tok in tbl_nc for tok in num_tokens if tok):
                errs.append(f"Order value (₹{ov_num} Cr) missing or mismatched inside {lang_name} <table>.")

    # દરેક ₹/Rs. કરોડ આંકડો વેરિફાઇડ ફાઈલિંગ/અંગ્રેજી માસ્ટર/Screener સાથે મેચ થવો જ જોઈએ
    ref_blob = (str(source_text or "") + " " + strip_html(en_data.get("english_html", "")) + " " + json.dumps(screener_info or {})).replace(",", "")
    mcap_cr = float((screener_info or {}).get("mcap_cr") or 0)
    for m in re.finditer(r"(?:₹|Rs\.?)\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(?:cr|crore|crores|કરોડ|करोड़|கோடி|కోట్లు|కోట్ల)", plain_l, flags=re.I):
        cited_str = m.group(1).replace(",", "")
        try:
            cited_f = float(cited_str)
        except Exception:
            continue
        if ov_num > 0 and abs(cited_f - ov_num) <= max(0.5, ov_num * 0.02):
            continue
        if mcap_cr > 0 and abs(cited_f - mcap_cr) <= max(5.0, mcap_cr * 0.02):
            continue
        if extra_allowed_vals and any(ev > 0 and abs(cited_f - ev) <= max(0.5, ev * 0.02) for ev in extra_allowed_vals):
            continue
        cited_variants = _num_token_variants(cited_f)
        if not any(tok in ref_blob for tok in cited_variants if len(tok) >= 2):
            errs.append(f"UNVERIFIED FIGURE ({lang_name}): Mentions '₹{m.group(1)} Cr' which does not match verified filing/Screener data. Remove or fix it.")
            break

    return errs


# ================= OFFICIAL DIRECT FETCHER =================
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
    doh_endpoints = [
        f"https://dns.google/resolve?name={hostname}&type=A",
        f"https://cloudflare-dns.com/dns-query?name={hostname}&type=A",
    ]
    for ep in doh_endpoints:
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
        if "nseindia.com" in url.lower():
            resp = get_nse_session().get(url, headers=req_headers, timeout=18)
        else:
            resp = requests.get(url, headers=req_headers, timeout=18)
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
        cmd = [
            "curl", "-sL", "--max-time", "20",
            "--resolve", f"{host}:{port}:{ip}",
            "-A", HEADERS["User-Agent"],
        ]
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
    entries = []
    seen_links = set()
    today_ymd = get_ist_now().strftime("%Y%m%d")
    bse_headers = dict(HEADERS)
    bse_headers.update({
        "Referer": "https://www.bseindia.com/",
        "Origin": "https://www.bseindia.com",
        "Accept": "application/json, text/plain, */*",
    })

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

                # Prevent duplicated company prefix when NEWSSUB already starts with SLONGNAME
                if subj.lower().startswith(comp.lower()):
                    clean_title = subj
                else:
                    clean_title = f"{comp} - {subj}"

                # CRITICAL FIX: Merge HEADLINE + MORE + SUBCATNAME into summary so Press Release orders
                # (like "Black Box Ltd ... Press release on receipt of large customer order") are NEVER dropped!
                sum_parts = []
                for part in (headline, more_txt, subcat):
                    p_clean = " ".join(part.split()).strip()
                    if p_clean and p_clean.lower() not in [x.lower() for x in sum_parts]:
                        sum_parts.append(p_clean)
                full_summary = " | ".join(sum_parts) if sum_parts else subj

                entries.append({
                    "title": clean_title,
                    "link": doc_url,
                    "summary": full_summary,
                    "subcat": subcat,
                    "published": dt_str or get_ist_now().isoformat(),
                    "scrip_code": scrip_cd,
                })
        except Exception as e:
            print(f"   ℹ️ BSE API warning (page {page_no}): {e}")
            break

    if entries:
        print(f"   ✅ BSE API loaded {len(entries)} today's corporate filings (PDF + XBRL).")
    return entries


def fetch_nse_api_fallback_entries():
    """Fetches today's live NSE equity corporate announcements directly from NSE's JSON API."""
    entries = []
    seen_links = set()
    today_dmy = get_ist_now().strftime("%d-%m-%Y")
    api_url = (
        f"https://www.nseindia.com/api/corporate-announcements"
        f"?index=equities&from_date={today_dmy}&to_date={today_dmy}"
    )
    try:
        sess = get_nse_session()
        hdrs = dict(HEADERS)
        hdrs.update({
            "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-announcements",
            "Accept": "application/json, text/plain, */*",
        })
        r = sess.get(api_url, headers=hdrs, timeout=15)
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
                    if not comp or not doc_url or not doc_url.startswith("http"):
                        continue
                    if doc_url in seen_links:
                        continue
                    seen_links.add(doc_url)
                    title_s = f"{comp} - {desc}" if desc else comp
                    summary_s = f"{desc} | {attch_txt}".strip(" |") if attch_txt else desc
                    entries.append({
                        "title": title_s,
                        "link": doc_url,
                        "summary": summary_s,
                        "subcat": desc,
                        "published": dt_str or get_ist_now().isoformat(),
                        "scrip_code": "",
                    })
    except Exception as e:
        print(f"   ℹ️ NSE API warning: {e}")

    if entries:
        print(f"   ✅ NSE API loaded {len(entries)} today's corporate filings (PDF/XBRL).")
    return entries


def fetch_official_feed(feed_info):
    name = feed_info["name"]
    collected = []
    seen_links = set()

    if "BSE" in name:
        for e in fetch_bse_api_fallback_entries():
            lnk = str(e.get("link", "")).strip()
            if lnk and lnk not in seen_links:
                seen_links.add(lnk)
                collected.append(e)
    elif "NSE" in name:
        for e in fetch_nse_api_fallback_entries():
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

    if not collected:
        print(f"ℹ️ {name} સત્તાવાર ફીડ હાલ ખાલી/અનુપલબ્ધ છે — સ્કિપ કર્યું.")
    return collected

# ================= SCREENER FUNDAMENTAL & DEBT-FREE SNAPSHOT =================
def is_borderline_mcap(mcap_cr=None, cap_category=""):
    if str(cap_category or "").strip().lower() in ("listed", "listed equity"):
        return True
    if mcap_cr is not None:
        try:
            v = float(mcap_cr)
            return MIN_MARKET_CAP_CR <= v < SMALL_CAP_CONFIRMED_CR
        except Exception:
            pass
    return False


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
        name_m = re.search(
            r'<span[^>]*class=["\'][^"\']*\bname\b[^"\']*["\'][^>]*>(.*?)</span>',
            li,
            flags=re.I | re.S,
        )
        if not name_m:
            continue
        label = " ".join(strip_html(name_m.group(1)).lower().split())
        nums = re.findall(
            r'<span[^>]*class=["\'][^"\']*\bnumber\b[^"\']*["\'][^>]*>\s*([-0-9,\.]+)\s*</span>',
            li,
            flags=re.I | re.S,
        )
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
    legal_stop = {
        "limited", "ltd", "private", "pvt", "the", "of", "and",
        "co", "company", "corp", "corporation", "india", "ind",
    }

    def merge_initials(s):
        raw = re.sub(r"[^a-z0-9\s]", " ", str(s or "").lower())
        toks = [w for w in raw.split() if w not in legal_stop]
        merged, buf = [], ""
        for t in toks:
            if len(t) == 1:
                buf += t
            else:
                if buf:
                    merged.append(buf)
                    buf = ""
                merged.append(t)
        if buf:
            merged.append(buf)
        return merged

    qm = merge_initials(query_name)
    cm = merge_initials(candidate_name)
    if not qm or not cm:
        return False

    q_strong = [w for w in qm if len(w) >= 3]
    c_strong = [w for w in cm if len(w) >= 3]

    if q_strong and c_strong:
        matched = 0
        for qw in q_strong:
            if any(
                qw == cw or (min(len(qw), len(cw)) >= 4 and (cw.startswith(qw) or qw.startswith(cw)))
                for cw in c_strong
            ):
                matched += 1
        if matched == 0:
            return False
        if len(q_strong) == 1:
            return matched == 1
        if (matched / len(q_strong)) >= 0.6:
            return True

    q_compact = "".join(qm)
    c_compact = "".join(cm)
    if len(q_compact) >= 4 and len(c_compact) >= 4:
        if q_compact == c_compact:
            return True
        if difflib.SequenceMatcher(None, q_compact, c_compact).ratio() >= 0.80:
            return True
    return False


def _extract_balance_sheet_latest_val(html_text, row_label_regex):
    bs_match = re.search(r'id=["\']balance-sheet["\'].*?</section>', html_text, flags=re.I | re.S)
    section_html = bs_match.group(0) if bs_match else html_text
    row_match = re.search(r"<tr[^>]*>\s*<td[^>]*>.*?" + row_label_regex + r".*?</tr>", section_html, flags=re.I | re.S)
    if not row_match:
        return None
    tds = re.findall(r"<td[^>]*>(.*?)</td>", row_match.group(0), flags=re.I | re.S)
    nums = []
    for cell in tds[1:]:
        clean_c = strip_html(cell).replace(",", "").strip()
        if re.fullmatch(r"-?\d+(?:\.\d+)?", clean_c):
            nums.append(float(clean_c))
    return nums[-1] if nums else None


def get_market_cap_info(company_query, scrip_code=""):
    clean_q = re.sub(r"\b(limited|ltd|india|private|pvt)\b", "", str(company_query or ""), flags=re.I)
    clean_q = " ".join(re.sub(r"[^A-Za-z0-9\s&]", " ", clean_q).split()).strip()
    scrip_code = re.sub(r"\D", "", str(scrip_code or "")).strip()

    empty_result = {
        "found": False, "mcap_cr": None, "cmp": None, "pe": None,
        "roe": None, "roce": None, "debt_to_equity": None, "is_debt_free": False,
        "high_52w": None, "low_52w": None, "category": "UNKNOWN", "screener_name": "",
    }
    if len(clean_q) < 2 and len(scrip_code) != 6:
        return dict(empty_result)

    cache_key = f"{scrip_code}|{clean_q.lower()}"
    if cache_key in MARKET_CAP_CACHE:
        return MARKET_CAP_CACHE[cache_key]

    result = dict(empty_result)
    try:
        comp_url_path = ""
        comp_display_name = clean_q

        if len(scrip_code) == 6:
            s_url = f"https://www.screener.in/api/company/search/?q={scrip_code}"
            r = requests.get(s_url, headers=HEADERS, timeout=10)
            if r.status_code == 200:
                arr = r.json()
                if isinstance(arr, list) and arr and arr[0].get("url"):
                    comp_url_path = arr[0]["url"]
                    comp_display_name = arr[0].get("name", clean_q)
            if not comp_url_path:
                comp_url_path = f"/company/{scrip_code}/"

        if not comp_url_path and len(clean_q) >= 3:
            search_queries = []
            joined_initials = re.sub(r"\b([A-Za-z])\s+([A-Za-z])\b", r"\1\2", clean_q)
            for cand_q in [clean_q, joined_initials]:
                cand_q = " ".join(cand_q.split()).strip()
                if cand_q and cand_q not in search_queries:
                    search_queries.append(cand_q)

            meaningful_words = [w for w in clean_q.split() if len(w) >= 3]
            if len(meaningful_words) >= 2:
                short_q = " ".join(meaningful_words[:2])
                if len(short_q) >= 6 and short_q not in search_queries:
                    search_queries.append(short_q)

            for sq in search_queries:
                s_url = f"https://www.screener.in/api/company/search/?q={urllib.parse.quote(sq)}"
                r = requests.get(s_url, headers=HEADERS, timeout=10)
                if r.status_code == 200:
                    arr = r.json()
                    if isinstance(arr, list):
                        for item in arr[:6]:
                            if item.get("url") and _company_names_match(company_query, item.get("name", "")):
                                comp_url_path = item["url"]
                                comp_display_name = item.get("name", clean_q)
                                break
                if comp_url_path:
                    break

        if comp_url_path:
            page_url = comp_url_path if comp_url_path.startswith("http") else f"https://www.screener.in{comp_url_path}"
            pr = requests.get(page_url, headers=HEADERS, timeout=12)
            if pr.status_code == 200:
                txt = pr.text

                h1_m = re.search(r"<h1[^>]*>(.*?)</h1>", txt, flags=re.I | re.S)
                if h1_m:
                    h1_name = strip_html(h1_m.group(1)).strip()
                    if h1_name:
                        comp_display_name = h1_name

                if len(scrip_code) != 6 and not _company_names_match(company_query, comp_display_name):
                    print(f"   ⚠️ Rejected mismatched Screener page '{comp_display_name}' for '{company_query}'")
                    MARKET_CAP_CACHE[cache_key] = result
                    return result

                ratios = _parse_screener_top_ratios(txt)
                mcap_list = ratios.get("market cap")
                mcap_val = mcap_list[0] if mcap_list else None

                if mcap_val is not None and mcap_val > 0:
                    cmp_val = (ratios.get("current price") or [None])[0]
                    hl_list = ratios.get("high / low") or []
                    high_52w = hl_list[0] if len(hl_list) >= 2 else None
                    low_52w = hl_list[1] if len(hl_list) >= 2 else None
                    pe_val = (ratios.get("stock p/e") or [None])[0]
                    roe_val = (ratios.get("roe") or [None])[0]
                    roce_val = (ratios.get("roce") or [None])[0]
                    debt_eq = (ratios.get("debt to equity") or [None])[0]

                    if roe_val is not None and (roe_val == mcap_val or abs(roe_val) > 500):
                        roe_val = None
                    if roce_val is not None and (roce_val == mcap_val or abs(roce_val) > 500):
                        roce_val = None

                    borrowings = _extract_balance_sheet_latest_val(txt, r"Borrowings")
                    eq_cap = _extract_balance_sheet_latest_val(txt, r"Equity\s+Capital|Share\s+Capital")
                    reserves = _extract_balance_sheet_latest_val(txt, r"Reserves")

                    if debt_eq is None and borrowings is not None:
                        net_worth = (eq_cap or 0.0) + (reserves or 0.0)
                        if net_worth > 0:
                            debt_eq = round(max(0.0, borrowings) / net_worth, 2)

                    is_df = False
                    if debt_eq is not None:
                        is_df = debt_eq <= 0.15
                    elif borrowings is not None and mcap_val:
                        is_df = (borrowings <= 5.0) or ((borrowings / mcap_val) <= 0.02)

                    result = {
                        "found": True,
                        "mcap_cr": mcap_val,
                        "cmp": cmp_val,
                        "pe": pe_val,
                        "roe": roe_val,
                        "roce": roce_val,
                        "debt_to_equity": debt_eq,
                        "is_debt_free": is_df,
                        "high_52w": high_52w,
                        "low_52w": low_52w,
                        "category": classify_market_cap(mcap_val),
                        "screener_name": comp_display_name,
                    }
    except Exception as e:
        print(f"⚠️ Screener lookup skipped for '{clean_q}': {e}")

    MARKET_CAP_CACHE[cache_key] = result
    return result


# ================= GEMINI CALLER, SAFE JSON & PDF/ZIP/XBRL READER =================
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
    """strict=False અને trailing-comma ક્લીનઅપ સાથે સુરક્ષિત JSON પાર્સર."""
    if not raw_text:
        return None
    txt = re.sub(r"^```json\s*|\s*```$", "", str(raw_text).strip(), flags=re.I).strip()
    m = re.search(r"\{.*\}", txt, flags=re.DOTALL)
    candidate = m.group(0) if m else txt
    for strict_mode in (True, False):
        try:
            return json.loads(candidate, strict=strict_mode)
        except Exception:
            pass
    try:
        cleaned = re.sub(r",\s*([}\]])", r"\1", candidate)
        return json.loads(cleaned, strict=False)
    except Exception:
        return None


def call_gemini_json(prompt, temperature=0.25, models=None):
    if not GEMINI_LIMITER.wait_and_record():
        raise DailyGeminiQuotaExhausted(
            f"Daily Gemini limit ({GEMINI_MAX_PER_DAY}/day) reached for {GEMINI_LIMITER._today_str()}."
        )

    keys = get_gemini_keys()
    model_list = models or WRITE_MODELS
    last_err = None
    for model_name in model_list:
        for key in keys:
            try:
                client = genai.Client(api_key=key)
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=temperature,
                    ),
                )
                return (response.text or "").strip()
            except Exception as e:
                print(f"⚠️ Gemini error ({model_name}), trying next key: {e}")
                last_err = e
                time.sleep(1.5)
    raise RuntimeError(f"All Gemini keys failed: {last_err}")


def call_gemini_parsed_json(prompt, temperature=0.25, models=None, max_attempts=3, label="JSON"):
    """ડ્રાફ્ટ કે ઓડિટ વખતે એક ઝટકે JSON તૂટે તો 3 વખત ઓટો-રીટ્રાય કરે છે."""
    for attempt in range(1, max_attempts + 1):
        raw = call_gemini_json(prompt, temperature=temperature, models=models)
        parsed = parse_json_safely(raw)
        if isinstance(parsed, dict):
            return parsed
        print(f"   ⚠️ [{label}] JSON parse failed (attempt {attempt}/{max_attempts}); retrying...")
        time.sleep(1.8)
    raise ValueError(f"[{label}] Could not parse valid JSON after {max_attempts} attempts.")


def ocr_scanned_pdf_with_gemini(pdf_bytes):
    if not pdf_bytes or len(pdf_bytes) > 6 * 1024 * 1024:
        return ""
    if not GEMINI_LIMITER.wait_and_record():
        return ""
    keys = get_gemini_keys()
    for key in keys:
        try:
            client = genai.Client(api_key=key)
            resp = client.models.generate_content(
                model=ACTIVE_MODEL,
                contents=[
                    types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
                    "Extract all exact text, BSE scrip code, NSE symbol, order/contract values (INR/USD/EUR/SAR), client/awarding entity names, domestic/international nature, scope of work, execution timelines, related-party disclosure, and dates from this official exchange filing PDF cleanly in plain text."
                ],
                config=types.GenerateContentConfig(temperature=0.1),
            )
            txt = (resp.text or "").strip()
            if len(txt) > 100:
                print(f"   🤖 Scanned PDF read via Gemini OCR ({len(txt)} chars)!")
                return txt[:14000]
        except Exception as e:
            print(f"   ⚠️ Gemini PDF OCR warning: {e}")
    return ""


def pick_related_internal_links(recent_posts, current_tags, max_links=3):
    if not recent_posts:
        return []
    tag_set = {str(t).lower() for t in current_tags}
    scored = []
    for p in recent_posts[:30]:
        p_labels = {str(l).lower() for l in p.get("labels", [])}
        score = len(tag_set & p_labels)
        scored.append((score, p))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [p for _, p in scored[:max_links]]


def _read_pdf_bytes(pdf_bytes):
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        extracted = [p.extract_text().strip() for p in reader.pages[:8] if p.extract_text()]
        full_txt = "\n".join(extracted).strip()
        if len(full_txt) >= 150:
            return full_txt[:14000]
        ocr_txt = ocr_scanned_pdf_with_gemini(pdf_bytes)
        return ocr_txt or full_txt[:14000]
    except Exception:
        return ocr_scanned_pdf_with_gemini(pdf_bytes)


def _read_xbrl_xml_bytes(xml_bytes):
    ignore_tags = {
        "identifier", "scheme", "instant", "startdate", "enddate", "measure",
        "explicitmember", "typedmember", "context", "unit", "schemaref",
    }
    lines = []
    try:
        root = ET.fromstring(xml_bytes)
        for elem in root.iter():
            val = (elem.text or "").strip()
            if not val:
                continue
            tag_local = elem.tag.split("}")[-1].strip()
            if tag_local.lower() in ignore_tags:
                continue
            val_clean = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", val)).split())
            if not val_clean:
                continue
            label = re.sub(r"(?<!^)(?=[A-Z])", " ", tag_local)
            disp_val = val_clean
            if re.fullmatch(r"\d+(?:\.\d+)?", val_clean) and not re.search(r"(code|scrip|cin|isin|pin|phone|mobile|fax|year|date|number|no)", tag_local, flags=re.I):
                try:
                    num_f = float(val_clean)
                    if num_f >= 10000000:
                        disp_val = f"{val_clean} (= ₹{num_f / 10000000.0:,.2f} Cr)"
                except Exception:
                    pass
            line = f"{label}: {disp_val}"
            if line not in lines:
                lines.append(line)
        full_txt = "\n".join(lines).strip()
        if full_txt:
            print(f"   🧾 Parsed NSE XBRL XML filing ({len(full_txt)} chars)!")
            return full_txt[:14000]
    except Exception as e:
        print(f"   ⚠️ XBRL XML parse warning: {e}")
    return ""


def _read_bse_xbrl_html_bytes(html_bytes):
    try:
        raw_html = html_bytes.decode("utf-8", errors="ignore")
        cleaned = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", raw_html, flags=re.I | re.S)
        cleaned = re.sub(r"</(tr|p|div|li|br|h[1-6])>", "\n", cleaned, flags=re.I)
        cleaned = re.sub(r"</td>\s*<td[^>]*>", ": ", cleaned, flags=re.I)
        cleaned = html.unescape(re.sub(r"<[^>]+>", " ", cleaned))
        lines = [" ".join(ln.split()) for ln in cleaned.splitlines() if len(" ".join(ln.split())) > 2]
        full_txt = "\n".join(lines).strip()
        if len(full_txt) >= 120:
            print(f"   🧾 Parsed BSE HTML XBRL (CorpXbrlGen.aspx) filing ({len(full_txt)} chars)!")
            return full_txt[:14000]
    except Exception as e:
        print(f"   ⚠️ BSE HTML XBRL parse warning: {e}")
    return ""


def extract_filing_document_text(link):
    if not link:
        return ""
    referer = get_official_referer(link)
    content, content_type = fetch_official_url_bytes(link, referer=referer)
    # BSE sometimes serves revised/older-hour PDFs from AttachHis instead of AttachLive!
    if (not content or (link.lower().endswith(".pdf") and content[:4] != b"%PDF")) and "/AttachLive/" in link:
        alt_link = link.replace("/AttachLive/", "/AttachHis/")
        alt_content, alt_ct = fetch_official_url_bytes(alt_link, referer=referer)
        if alt_content and (alt_content[:4] == b"%PDF" or not content):
            content, content_type = alt_content, alt_ct
    if not content:
        return ""

    ct = (content_type or "").lower()
    low_link = link.lower()
    try:
        if content[:2] == b"PK" or low_link.endswith(".zip") or "zip" in ct:
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                names = zf.namelist()
                pdf_names = [n for n in names if n.lower().endswith(".pdf")]
                xml_names = [n for n in names if n.lower().endswith(".xml")]
                all_parts = []
                for pname in pdf_names[:2]:
                    txt = _read_pdf_bytes(zf.read(pname))
                    if txt:
                        all_parts.append(txt)
                if not all_parts:
                    for xname in xml_names[:2]:
                        txt = _read_xbrl_xml_bytes(zf.read(xname))
                        if txt:
                            all_parts.append(txt)
                if all_parts:
                    return "\n".join(all_parts)[:14000]

        if content[:4] == b"%PDF" or ("pdf" in ct and not content.lstrip()[:15].lower().startswith((b"<!doctype", b"<html", b"<?xml"))):
            return _read_pdf_bytes(content)

        stripped = content.lstrip()
        if low_link.endswith(".xml") or "xml" in ct or stripped.startswith(b"<?xml") or stripped.startswith(b"<xbrli:"):
            return _read_xbrl_xml_bytes(content)

        if "corpxbrlgen.aspx" in low_link or ".aspx" in low_link or "html" in ct or stripped[:15].lower().startswith((b"<!doctype", b"<html")):
            return _read_bse_xbrl_html_bytes(content)
    except Exception as e:
        print(f"   ⚠️ Document parse warning: {e}")
    return ""


# ================= ZERO-TOLERANCE PER-LANGUAGE PYTHON VALIDATORS =================
def flatten_faqs_text(faq_list):
    return " ".join(f"{f.get('q', '')} {f.get('a', '')}" for f in (faq_list or []) if isinstance(f, dict))


def count_english_words(html_str, faqs_en=None):
    combined = strip_html(html_str) + " " + flatten_faqs_text(faqs_en)
    return len(re.findall(r"[A-Za-z0-9]+", combined))


def script_stats(text, unicode_range, allowed_entity_words=None, ignore_market_terms=True):
    """ભારતીય ભાષાના અક્ષરો ગણે છે; કંપની/ક્લાયન્ટ નામ અને NSE/BSE/EPC જેવા શબ્દોને ખોટી ભૂલ નથી ગણતું."""
    plain = strip_html(text)
    target_chars = len(re.findall(f"[{unicode_range}]", plain))
    latin_src = ALLOWED_MARKET_LATIN_RE.sub(" ", plain) if ignore_market_terms else plain
    if allowed_entity_words:
        latin_tokens = [
            w for w in re.findall(r"[A-Za-z]+", latin_src)
            if w.lower() not in allowed_entity_words
        ]
        latin_chars = sum(len(w) for w in latin_tokens)
    else:
        latin_chars = len(re.findall(r"[A-Za-z]", latin_src))
    total_alpha = target_chars + latin_chars
    ratio = (target_chars / total_alpha) if total_alpha > 0 else 0.0
    return target_chars, ratio


def check_cross_script_contamination(text, lang_code):
    plain = strip_html(text)
    lang_name = LANG_DISPLAY[lang_code]["name"]
    errs = []

    if ARABIC_URDU_RE.search(plain):
        bad_ar = re.findall(r"\S*[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]+\S*", plain)[:5]
        errs.append(f"{lang_name} text contains Arabic/Urdu script characters in: {bad_ar}. Rewrite strictly in pure {lang_name} script.")

    if UNSUPPORTED_SCRIPT_RE.search(plain):
        bad_unsup = re.findall(r"\S*[\u0980-\u0A7F\u0B00-\u0B7F\u0C80-\u0D7F\u0400-\u04FF\u4E00-\u9FFF]+\S*", plain)[:5]
        errs.append(f"{lang_name} text contains unsupported foreign script characters in: {bad_unsup}. Replace strictly with pure {lang_name} script.")

    if lang_code == "en":
        for other_code, rng in SCRIPT_RANGES.items():
            hits = re.findall(f"[{rng}]+", plain)
            if hits:
                errs.append(f"English text contains non-English ({other_code}) script characters: {hits[:4]}.")
    else:
        for other_code, rng in SCRIPT_RANGES.items():
            if other_code == lang_code:
                continue
            hits = re.findall(f"[{rng}]+", plain)
            if hits:
                other_name = LANG_DISPLAY[other_code]["name"]
                errs.append(f"{lang_name} text leaked {other_name} script words: {hits[:5]}. Use pure {lang_name} script only.")

    return errs


def check_indic_table_localization(html_str, lang_code, allowed_entity_words=None):
    unicode_range = SCRIPT_RANGES[lang_code]
    lang_label = LANG_DISPLAY[lang_code]["name"]
    errs = []
    tables = re.findall(r"<table\b.*?</table>", str(html_str or ""), flags=re.I | re.S)
    if not tables:
        return [f"{lang_label} article is missing the structured HTML <table> of verified order details."]

    for t_idx, tbl in enumerate(tables, 1):
        ths = re.findall(r"<th\b[^>]*>(.*?)</th>", tbl, flags=re.I | re.S)
        tds = re.findall(r"<td\b[^>]*>(.*?)</td>", tbl, flags=re.I | re.S)
        th_text = " ".join(strip_html(x) for x in ths)
        td_text = " ".join(strip_html(x) for x in tds)

        th_c, th_r = script_stats(th_text, unicode_range, allowed_entity_words=allowed_entity_words)
        if th_c < 4 or th_r < 0.45:
            errs.append(f"{lang_label} table #{t_idx} headers (<th>) are NOT translated into {lang_label}: '{th_text}'.")

        td_c, td_r = script_stats(td_text, unicode_range, allowed_entity_words=allowed_entity_words)
        if td_c < 20 or td_r < 0.35:
            errs.append(f"{lang_label} table #{t_idx} cells (<td>) leaked into English (native_ratio={td_r:.2f}). Translate ALL labels and descriptions into {lang_label}.")
    return errs


def detect_leaked_english_words(text, allowed_entity_words):
    plain = strip_html(text)
    found = []
    for w in re.findall(r"\b[A-Za-z]{4,}\b", plain):
        wl = w.lower()
        if wl in allowed_entity_words:
            continue
        if wl in LEAKED_ENGLISH_IN_INDIC_WORDS and wl not in found:
            found.append(w)
    return found


def check_unverified_headquarters_single(html_str, lang_code, source_text):
    src_low = str(source_text or "").lower()
    if re.search(r"\b(registered\s+office|head\s+office|corporate\s+office|headquarter)", src_low):
        return []
    plain = strip_html(html_str)
    if lang_code == "en":
        m = re.search(r"\b([A-Za-z]+)-headquartered\b|\bheadquartered\s+in\s+([A-Za-z\s]{3,25})|\b([A-Za-z]+)-based\s+(?:company|firm|player|builder|contractor|developer)", plain, flags=re.I)
        if m:
            return [f"Unverified headquarters claim '{m.group(0)}' in English article (not printed in filing). Remove it completely."]
    elif lang_code == "gu":
        m = re.search(r"(મુંબઈ|દિલ્હી|અમદાવાદ|પુણે|બેંગલુરુ|ચેન્નાઈ|હૈદરાબાદ|કોલકાતા)\s+સ્થિત\s+(?:આ\s+)?(?:સ્મોલ-કેપ|મિડ-કેપ|લાર્જ-કેપ|કંપની|બાંધકામ|કન્સ્ટ્રક્શન)", plain)
        if m:
            return [f"Unverified headquarters claim '{m.group(0)}' in Gujarati article. Remove it."]
    elif lang_code == "hi":
        m = re.search(r"(मुंबई|दिल्ली|अहमदाबाद|पुणे|बेंगलुरु|चेन्नई|हैदराबाद|कोलकाता)\s+स्थित\s+(?:इस\s+|यह\s+)?(?:स्मॉल-कैप|मिड-कैप|लार्ज-कैप|कंपनी|निर्माण|कंस्ट्रक्शन)", plain)
        if m:
            return [f"Unverified headquarters claim '{m.group(0)}' in Hindi article. Remove it."]
    elif lang_code == "ta":
        m = re.search(r"(மும்பை|டெல்லி|சென்னை|பெங்களூரு|ஹைதராபாத்|புனே|கொல்கத்தா|அகமதாபாத்)\s*(?:யை|ஐ)?\s*தலைமையிடமாக", plain)
        if m:
            return [f"Unverified headquarters claim '{m.group(0)}' in Tamil article. Remove it."]
    elif lang_code == "te":
        m = re.search(r"(ముంబై|ఢిల్లీ|చెన్నై|బెంగళూరు|హైదరాబాద్|పుణె|కోల్‌కతా|అహ్మదాబాద్)\s*ప్రధాన\s*కార్యాలయంగా", plain)
        if m:
            return [f"Unverified headquarters claim '{m.group(0)}' in Telugu article. Remove it."]
    return []


def find_copyright_overlaps(source_text, article_html, ngram_size=18):
    if not source_text or len(source_text) < 250:
        return []
    src_words = re.findall(r"[a-z0-9]+", source_text.lower())
    art_words = re.findall(r"[a-z0-9]+", strip_html(article_html).lower())
    if len(src_words) < ngram_size or len(art_words) < ngram_size:
        return []
    src_grams = {" ".join(src_words[i:i + ngram_size]) for i in range(len(src_words) - ngram_size + 1)}
    matches = []
    for i in range(len(art_words) - ngram_size + 1):
        gram = " ".join(art_words[i:i + ngram_size])
        if gram in src_grams and gram not in matches:
            if any(legal in gram for legal in LEGAL_WHITELIST_PHRASES):
                continue
            matches.append(gram)
            if len(matches) >= 5:
                break
    return matches


def detect_ai_bot_patterns(html_str, lang_code, source_text=""):
    """
    STRICT ANTI-AI / ANTI-BOT PATTERN DETECTOR (ZERO ROBOTIC RHYTHM ALLOWED):
    Catches structural AI tells that slip past phrase lists:
      1) Numbered or wrap-up H2 headings (e.g. '1. Order Details', 'Conclusion')
      2) Excess em-dashes ('—' > 2)
      3) 2 consecutive paragraphs starting with the exact same 2 words
      4) 3 consecutive sentences starting with the exact same word
      5) Robotic wrap-up closing paragraph ('Overall,', 'In summary,', 'એકંદરે', 'અંતમાં', 'कुल मिलाकर', 'अंत में')
      6) Monotone flat English sentence-length rhythm (low burstiness)
    """
    errs = []
    lang_label = LANG_DISPLAY[lang_code]["name"]
    raw_html = str(html_str or "")
    plain = strip_html(raw_html)

    em_cnt = plain.count("—")
    if em_cnt > 2:
        errs.append(f"[{lang_label}] Overused em-dashes ({em_cnt} found — classic AI tell). Keep at most 1 em-dash and use normal commas/full stops.")

    for h2 in re.findall(r"<h2[^>]*>(.*?)</h2>", raw_html, flags=re.I | re.S):
        h_clean = strip_html(h2).strip()
        if re.match(r"^\d{1,2}[.)\-:]\s+", h_clean):
            errs.append(f"[{lang_label}] Numbered AI-style <h2> heading ('{h_clean[:45]}'). Remove numbering and write a natural newspaper heading.")
        if re.match(r"^(?:conclusion|summary|key\s+takeaways|overview|અંતમાં|નિષ્કર્ષ|સારાંશ|निष्कर्ष|सारांश)\b", h_clean, flags=re.I):
            errs.append(f"[{lang_label}] Robotic wrap-up <h2> heading ('{h_clean[:45]}'). Use a specific, concrete heading instead.")

    paras = [strip_html(p).strip() for p in re.findall(r"<p[^>]*>(.*?)</p>", raw_html, flags=re.I | re.S) if len(strip_html(p).split()) >= 5]
    for i in range(len(paras) - 1):
        w1 = " ".join(paras[i].split()[:2]).lower()
        w2 = " ".join(paras[i + 1].split()[:2]).lower()
        if w1 and w1 == w2 and len(w1) >= 4:
            errs.append(f"[{lang_label}] Robotic repetition: two consecutive paragraphs start identically with '{w1}'. Vary your openings like a human writer.")
            break

    if paras:
        last_p = paras[-1].strip()
        if re.match(
            r"^(?:overall,|in\s+summary,|in\s+conclusion,|to\s+conclude,|to\s+sum\s+up,|looking\s+ahead,|going\s+forward,|moving\s+forward,|all\s+in\s+all,|"
            r"એકંદરે|અંતમાં|ટૂંકમાં\s+કહીએ\s+તો|સરવાળે|નિષ્કર્ષ|"
            r"कुल\s+मिलाकर|संक्षेप\s+में|अंत\s+में|निष्कर्ष)",
            last_p,
            flags=re.I,
        ):
            errs.append(f"[{lang_label}] Robotic AI closing paragraph starting with '{last_p[:38]}...'. End naturally on a concrete business/execution checkpoint.")

    sents = [s.strip() for s in re.split(r"(?<=[.!?।])\s+", plain) if len(s.strip().split()) >= 4]
    starters = [s.split()[0].strip('"\x27\u201c\u201d\u2018\u2019(),').lower() for s in sents if s.split()]
    for si in range(len(starters) - 2):
        if starters[si] and len(starters[si]) >= 2 and starters[si] == starters[si + 1] == starters[si + 2]:
            errs.append(f"[{lang_label}] Robotic AI rhythm: 3 consecutive sentences start with '{starters[si]}'. Vary sentence openings naturally.")
            break

    if lang_code == "en" and len(sents) >= 10:
        lens = [len(s.split()) for s in sents]
        mean_l = sum(lens) / len(lens)
        var_l = sum((x - mean_l) ** 2 for x in lens) / len(lens)
        std_l = var_l ** 0.5
        if std_l < 2.4:
            errs.append(f"[English] Monotone AI sentence rhythm detected (sentence-length std={std_l:.2f}). Mix short 8-12 word sentences with 18-24 word factual sentences.")

    return errs


def run_hard_python_gate_en(en_data, source_text, screener_info=None, extra_allowed_vals=None):
    failures = []
    faqs_en = en_data.get("faqs_en") or []
    en_html = str(en_data.get("english_html", "")).strip()

    if en_data.get("meta_description") and len(str(en_data["meta_description"]).strip()) > 155:
        en_data["meta_description"] = clean_meta_description(en_data["meta_description"], max_len=152, lang_code="en")
    raw_meta = " ".join(str(en_data.get("meta_description") or "").split()).strip()
    if len(raw_meta) < 105 or len(raw_meta) > 155:
        failures.append(f"meta_description length ({len(raw_meta)}) must be a COMPLETE sentence between 110 and 148 characters.")
    elif raw_meta[-1] not in ".!?":
        failures.append("meta_description must end with a complete period ('.').")
    else:
        last_word = re.sub(r"[^a-z]", "", raw_meta.split()[-1].lower())
        if last_word in DANGLING_META_ENDINGS:
            failures.append(f"meta_description ends abruptly on an incomplete word ('...{raw_meta[-30:]}'). Write a natural complete sentence under 148 chars.")

    seo_title = str(en_data.get("seo_title_en", "")).strip()
    if len(seo_title) < 38 or len(seo_title) > 80:
        failures.append(f"seo_title_en length ({len(seo_title)}) must be between 40 and 78 characters for Google Discover/News CTR.")
    if not TITLE_ORDER_CHECK_PATTERN.search(seo_title):
        failures.append("seo_title_en must clearly include an order word (Order, Contract, LoA, L1, Project, or Deal).")

    all_en_text = " ".join([
        seo_title, raw_meta, en_html, str(en_data.get("impact_en", "")),
        " ".join(str(x) for x in (en_data.get("quick_story_en") or [])),
        flatten_faqs_text(faqs_en),
        " ".join(str(x) for x in (en_data.get("outlook_triggers_en") or []) + (en_data.get("outlook_risks_en") or [])),
    ])
    failures.extend(check_cross_script_contamination(all_en_text, "en"))
    failures.extend(check_unverified_headquarters_single(en_html, "en", source_text))

    en_words = count_english_words(en_html, faqs_en)
    if en_words < MIN_ENGLISH_WORDS:
        failures.append(f"English article + FAQs is {en_words} words; add concrete, non-filler context to reach 445-560 words (minimum {MIN_ENGLISH_WORDS}).")

    if len(en_data.get("quick_story_en") or []) < 4:
        failures.append("quick_story_en must have 4 crisp factual bullet points.")
    if len(faqs_en) < 3:
        failures.append("faqs_en must contain 3 factual English FAQ items.")
    if len(en_data.get("outlook_triggers_en") or []) < 2 or len(en_data.get("outlook_risks_en") or []) < 2:
        failures.append("outlook_triggers_en and outlook_risks_en must each contain 2 crisp factual points.")

    if re.match(r"^<h[1-3]\b", en_html, flags=re.I):
        failures.append("english_html starts directly with a heading tag instead of the opening news lead <p>. Remove the leading heading.")
    if "**" in en_html or "##" in en_html or "|---" in en_html:
        failures.append("english_html contains raw markdown (** or ##). Use clean HTML tags only.")
    if "<table" not in en_html.lower():
        failures.append("english_html is missing the structured HTML <table> of verified order details.")

    en_h2s = re.findall(r"<h2[^>]*>(.*?)</h2>", en_html, flags=re.I | re.S)
    if len(en_h2s) < 2:
        failures.append("english_html must have at least 2 unique, story-specific <h2> headings.")
    for h2_txt in en_h2s:
        if any(tpl in strip_html(h2_txt).lower() for tpl in BANNED_TEMPLATE_HEADINGS):
            failures.append(f"Generic/AI template H2 heading detected ('{strip_html(h2_txt)}'). Write a fresh story-specific H2.")

    en_paras_raw = [strip_html(p) for p in re.findall(r"<p[^>]*>(.*?)</p>", en_html, flags=re.I | re.S)]
    long_paras = [idx for idx, p in enumerate(en_paras_raw, 1) if len(p.split()) > 95]
    if long_paras:
        failures.append(f"english_html paragraph(s) {long_paras} exceed 95 words. Split into crisp 2-3 sentence paragraphs for mobile Discover readers.")

    en_paras_low = [p.lower() for p in en_paras_raw]
    if any(re.search(r"\b52[\s-]*week\b|\b52w\b", p) for p in en_paras_low):
        failures.append("english_html repeats 52-week high/low stock price in prose (already displayed in widgets). Remove 52-week range from prose.")
    fin_metric_paras = sum(
        1 for p in en_paras_low
        if re.search(r"\b(return on equity|roe)\b", p) and re.search(r"\b(return on capital employed|roce|p/e|price-to-earnings)\b", p)
    )
    if fin_metric_paras >= 2:
        failures.append("english_html repeats financial snapshot metrics (ROE/ROCE/P/E) in multiple paragraphs.")

    found_cliches = [p for p in BANNED_AI_PHRASES if p in all_en_text.lower()]
    if found_cliches:
        failures.append(f"Banned AI/SEBI-unsafe phrases in English: {found_cliches}. Rewrite like a human Mumbai business reporter.")
    src_low_chk = str(source_text or "").lower()
    if re.search(r"\b(chatgpt|openai|gemini|llm|bot|automated\s+report)\b", all_en_text, flags=re.I) and not re.search(r"\bbot\b", src_low_chk):
        failures.append("Bot/AI self-reference detected in English — article must read 100% human-written.")
    if re.search(r"\bAI\b", all_en_text) and not re.search(r"\bai\b", src_low_chk):
        failures.append("Stray 'AI' word detected outside verified filing context — remove completely.")
    failures.extend(detect_ai_bot_patterns(en_html, "en", source_text=source_text))

    overlaps = find_copyright_overlaps(source_text, en_html, ngram_size=18)
    if overlaps:
        failures.append(f"Copyright overlap (18+ words matched source): {overlaps[:3]}. Paraphrase technical tender descriptions in plain English.")

    if screener_info and is_borderline_mcap(screener_info.get("mcap_cr"), screener_info.get("category", "")):
        cap_hits = BORDERLINE_CAP_BANNED_RE.findall(all_en_text)
        if cap_hits:
            failures.append(
                f"BORDERLINE MARKET-CAP RULE (₹{screener_info.get('mcap_cr'):,.0f} Cr): Remove {cap_hits[:3]} from title, meta, body & FAQs. "
                "Do NOT label ₹480–₹519 Cr companies as 'small-cap' or 'micro-cap' — refer simply to the company or its exact ₹ market cap."
            )

    failures.extend(verify_numeric_accuracy_en(en_data, source_text, screener_info=screener_info, extra_allowed_vals=extra_allowed_vals))

    py_score = 100 if not failures else max(0, 100 - (len(failures) * 15))
    return py_score, failures


def run_hard_python_gate_native(lang_data, lang_code, en_data, source_text, screener_info=None, extra_allowed_vals=None):
    failures = []
    rng = SCRIPT_RANGES[lang_code]
    lang_name = LANG_DISPLAY[lang_code]["name"]

    if lang_data.get("meta_description") and len(str(lang_data["meta_description"]).strip()) > 155:
        lang_data["meta_description"] = clean_meta_description(lang_data["meta_description"], max_len=152, lang_code=lang_code)

    title_l = str(lang_data.get("seo_title") or "").strip()
    meta_l = str(lang_data.get("meta_description") or "").strip()
    impact_l = str(lang_data.get("impact") or "").strip()
    qs_l = lang_data.get("quick_story") or []
    trig_l = lang_data.get("outlook_triggers") or []
    risk_l = lang_data.get("outlook_risks") or []
    html_l = str(lang_data.get("body_html") or "").strip()
    faqs_l = lang_data.get("faqs") or []

    entity_blob = " ".join([
        str(en_data.get("company_name", "")),
        str(en_data.get("short_company_name", "")),
        str(en_data.get("client_name", "")),
    ])
    allowed_entity_words = {w.lower() for w in re.findall(r"[A-Za-z]{2,}", entity_blob)}

    t_c, t_r = script_stats(title_l, rng, allowed_entity_words=allowed_entity_words)
    if len(title_l) < 25 or len(title_l) > 110 or t_c < 8 or t_r < 0.30:
        failures.append(f"{lang_name} seo_title ('{title_l[:45]}') must be 30-100 chars and written naturally in {lang_name} script (chars={t_c}, ratio={t_r:.2f}).")

    m_c, m_r = script_stats(meta_l, rng, allowed_entity_words=allowed_entity_words)
    if len(meta_l) < 70 or len(meta_l) > 160 or m_c < 20 or m_r < 0.40:
        failures.append(f"{lang_name} meta_description ({len(meta_l)} chars) must be a complete 80-155 char sentence in {lang_name} script (chars={m_c}, ratio={m_r:.2f}).")

    imp_c, imp_r = script_stats(impact_l, rng, allowed_entity_words=allowed_entity_words)
    if imp_c < 16 or imp_r < 0.40:
        failures.append(f"{lang_name} impact summary must be written naturally in {lang_name} script (chars={imp_c}, ratio={imp_r:.2f}).")

    if len(qs_l) < 4:
        failures.append(f"{lang_name} quick_story must have 4 crisp bullet points.")
    for idx, pt in enumerate(qs_l, 1):
        c, r = script_stats(pt, rng, allowed_entity_words=allowed_entity_words)
        if c < 10 or r < 0.30:
            failures.append(f"{lang_name} quick_story bullet #{idx} leaked into English (chars={c}, ratio={r:.2f}).")

    if len(trig_l) < 2 or len(risk_l) < 2:
        failures.append(f"{lang_name} outlook_triggers and outlook_risks must each have 2 factual points.")

    if len(faqs_l) < 3:
        failures.append(f"{lang_name} faqs must contain 3 FAQ items.")
    else:
        for idx, fq in enumerate(faqs_l, 1):
            c, r = script_stats(f"{fq.get('q', '')} {fq.get('a', '')}", rng, allowed_entity_words=allowed_entity_words)
            if c < 16 or r < 0.35:
                failures.append(f"{lang_name} FAQ #{idx} must be fully in {lang_name} script (chars={c}, ratio={r:.2f}).")

    all_text = " ".join([
        title_l, meta_l, impact_l, " ".join(str(x) for x in qs_l),
        html_l, flatten_faqs_text(faqs_l),
        " ".join(str(x) for x in (trig_l + risk_l)),
    ])
    failures.extend(check_cross_script_contamination(all_text, lang_code))
    failures.extend(check_unverified_headquarters_single(html_l, lang_code, source_text))
    failures.extend(check_indic_table_localization(html_l, lang_code, allowed_entity_words=allowed_entity_words))

    body_c, body_r = script_stats(html_l + " " + flatten_faqs_text(faqs_l), rng, allowed_entity_words=allowed_entity_words)
    if body_c < 820 or body_r < 0.48:
        failures.append(f"{lang_name} body_html too short or contains too much English (chars={body_c}, ratio={body_r:.2f}).")

    if re.match(r"^<h[1-3]\b", html_l, flags=re.I):
        failures.append(f"{lang_name} body_html starts with a heading instead of opening news lead <p>. Remove leading heading.")
    if "**" in html_l or "##" in html_l or "|---" in html_l:
        failures.append(f"{lang_name} body_html contains raw markdown (** or ##). Use clean HTML only.")

    h2s = re.findall(r"<h2[^>]*>(.*?)</h2>", html_l, flags=re.I | re.S)
    if len(h2s) < 2:
        failures.append(f"{lang_name} body_html must include at least 2 natural story-specific <h2> headings.")
    for idx, h2_txt in enumerate(h2s, 1):
        c, r = script_stats(h2_txt, rng, allowed_entity_words=allowed_entity_words)
        if c < 5 or r < 0.30:
            failures.append(f"{lang_name} <h2> #{idx} ('{strip_html(h2_txt)[:40]}') must be in {lang_name} script (chars={c}, ratio={r:.2f}).")
        if any(tpl in strip_html(h2_txt).lower() for tpl in BANNED_TEMPLATE_HEADINGS):
            failures.append(f"{lang_name} <h2> #{idx} uses a robotic/template heading.")

    leaked_en = detect_leaked_english_words(all_text, allowed_entity_words)
    if leaked_en:
        failures.append(f"{lang_name} text has untranslated English words/city names: {leaked_en[:6]}. Write them naturally in {lang_name} script.")

    if lang_code == "hi" and re.search(r"नजर\s+रखेंगे[^।.]{0,120}नजर\s+रखेंगे", strip_html(html_l)):
        failures.append("Hindi body_html repeats 'नजर रखेंगे' twice in the same sentence. Rewrite cleanly.")

    failures.extend(verify_numeric_accuracy_native(lang_data, lang_code, en_data, source_text=source_text, screener_info=screener_info, extra_allowed_vals=extra_allowed_vals))

    found_cliches = [p for p in BANNED_AI_PHRASES if p in all_text.lower()]
    if found_cliches:
        failures.append(f"Banned AI/SEBI-unsafe/literal-translation phrases in {lang_name}: {found_cliches}. Rewrite naturally.")
    src_low_chk = str(source_text or "").lower()
    if re.search(r"\b(chatgpt|openai|gemini|llm|bot)\b", all_text, flags=re.I) and not re.search(r"\bbot\b", src_low_chk):
        failures.append(f"Bot/AI self-reference detected in {lang_name} — article must read 100% human-written.")
    if re.search(r"\bAI\b", all_text) and not re.search(r"\bai\b", src_low_chk):
        failures.append(f"Stray 'AI' word detected in {lang_name} outside verified filing context — remove completely.")
    failures.extend(detect_ai_bot_patterns(html_l, lang_code, source_text=source_text))

    if screener_info and is_borderline_mcap(screener_info.get("mcap_cr"), screener_info.get("category", "")):
        cap_hits = BORDERLINE_CAP_BANNED_RE.findall(all_text)
        if cap_hits:
            failures.append(
                f"BORDERLINE MARKET-CAP RULE ({lang_name}): Remove {cap_hits[:3]} completely. "
                "Do NOT call ₹480–₹519 Cr companies 'small-cap' or 'micro-cap' in any language."
            )

    py_score = 100 if not failures else max(0, 100 - (len(failures) * 15))
    return py_score, failures


def run_final_pre_publish_html_gate(lang_payloads):
    errors = []
    for lc, item in lang_payloads.items():
        post_html = str(item.get("body_html") or "")
        title = str(item.get("title") or "")
        meta_desc = str(item.get("description") or "")

        if re.search(r"<table\b[^>]*(?:border|cellpadding|cellspacing)=", post_html, flags=re.I):
            errors.append(f"[{lc}] Legacy HTML attributes found on <table> tag.")
        if "data-writing-style" in post_html.lower():
            errors.append(f"[{lc}] Template metadata attribute found in HTML — remove.")
        if ARABIC_URDU_RE.search(post_html):
            errors.append(f"[{lc}] Arabic/Urdu characters leaked into final HTML.")

        if lc == "gu" and re.search(r"\b[1234]મો\b", post_html):
            errors.append("[gu] Broken Gujarati ordinal found in final HTML.")
        if lc == "hi" and re.search(r"\b[12346]वां\b", post_html):
            errors.append("[hi] Broken Hindi ordinal found in final HTML.")

        if lc != "en":
            if re.search(r"<th[^>]*>\s*(Parameter|Details)\s*</th>", post_html, flags=re.I):
                errors.append(f"[{lc}] Untranslated English table header found.")
            body_no_bar = re.sub(r'<nav\s+class="mm-langbar".*?</nav>', " ", post_html, flags=re.I | re.S)
            body_no_ld = re.sub(r'<script[^>]*>.*?</script>', " ", body_no_bar, flags=re.I | re.S)
            for other_c, rng in SCRIPT_RANGES.items():
                if other_c != lc and re.search(f"[{rng}]", strip_html(body_no_ld)):
                    errors.append(f"[{lc}] Cross-script leak from '{other_c}' detected in final HTML.")

        ld_blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', post_html, flags=re.S)
        if len(ld_blocks) < 2:
            errors.append(f"[{lc}] Missing NewsArticle or FAQPage JSON-LD schema.")
        for idx, blk in enumerate(ld_blocks, 1):
            try:
                json.loads(blk)
            except Exception as je:
                errors.append(f"[{lc}] Invalid JSON-LD block #{idx}: {je}")

        if len(meta_desc) < 65 or len(meta_desc) > 160:
            errors.append(f"[{lc}] Invalid meta description length ({len(meta_desc)} chars).")
        if len(title) < 25 or len(title) > 115:
            errors.append(f"[{lc}] Invalid title length ({len(title)} chars).")

    if errors:
        raise ValueError("FINAL PRE-PUBLISH HTML GATE BLOCKED POST -> " + " | ".join(errors))


# ================= STRICT ORDER-ONLY PRE-SCREENING GATE =================
def pre_screen_order_filing(source, title, summary, doc_text, screener_info):
    today_ist_str = get_ist_now().strftime("%d %b %Y")
    prompt = f"""
You are the Strict Order-Desk Managing Editor of a Google News approved Indian financial newspaper.
This bot publishes ONLY genuine, substantive NEW BUSINESS ORDER / WORK ORDER / PURCHASE ORDER / EPC CONTRACT / LoA / Notification of Award (NOA) / L1 BIDDER WINS received by Indian listed companies with Market Cap >= ₹480 Crore ONLY.

TODAY'S DATE (IST): {today_ist_str}
SOURCE: {source}
TITLE: {title}
SUMMARY: {summary}
SCREENER MARKET CAP DATA: {json.dumps(screener_info)}
OFFICIAL FILING DOCUMENT EXCERPT:
{doc_text[:7000] if doc_text else "No document text extracted"}

STRICT ELIGIBILITY RULES (REJECT EVERYTHING ELSE):
1. ACCEPT ONLY IF: The filing discloses a NEW business order, work order, purchase order, supply contract, EPC/O&M contract, Letter of Award (LoA), Notification of Award (NOA), Letter of Intent (LoI), or L1 bidder selection WON/RECEIVED by the company (or its subsidiary/JV) from a client/customer/government body.
2. CONCRETE DETAILS REQUIRED (ANTI-THIN-CONTENT RULE): REJECT if BOTH the Order Value AND the Awarding Client / Project Scope are missing or "Not Disclosed". At least a concrete Order Value (e.g., ₹25 Cr / USD 5 Mn) OR a clearly named Client + specific Project Scope MUST be present in the document!
3. MARKET CAP FLOOR (>= ₹480 CRORE ONLY): Strictly REJECT Micro Cap (< ₹480 Cr Market Cap) and SME/Emerge companies. Accept Large Cap (>= ₹20,000 Cr), Mid Cap (₹5,000-19,999 Cr), Small Cap (>= ₹520 Cr), and Listed borderline companies (₹480-519 Cr) ONLY.
4. REJECT NON-BUSINESS "ORDERS": Strictly reject GST/Income Tax/Customs demand or assessment orders, Court/High Court/Supreme Court/NCLT/NCLAT/SAT/CCI/SEBI orders, penalties, fines, show cause notices, arbitration orders, or merger/demerger sanction orders.
5. REJECT ALL OTHER CORPORATE NEWS: Strictly reject quarterly results, dividends, bonus, splits, buybacks, insider trades, promoter stake sales/pledges, board meetings, fund-raising, acquisitions, non-binding MoUs without contract award, order cancellations/terminations, or derivative contract circulars.
6. REJECT OLD / REPEAT DISCLOSURES: Strictly set "is_order_win": false if the filing is merely a corrigendum, clarification, XBRL re-filing, or repeat update of an order/LoA that was originally awarded or disclosed more than 2 days prior to today ({today_ist_str}).

Return ONLY valid JSON:
{{
  "document_type": "BUSINESS_ORDER or GST_TAX_NOTICE or LEGAL_REGULATORY_ORDER or OTHER",
  "is_order_win": true or false,
  "has_concrete_details": true or false,
  "reject_reason": "Clear short reason if false, else empty",
  "company_name": "Official English Company Name",
  "short_company_name": "Clean short display name for thumbnail, max 20 chars",
  "cap_category": "Large Cap or Mid Cap or Small Cap or Listed or Micro Cap",
  "order_value_short": "Exact numeric value e.g. Rs 472 Cr or USD 25 Mn, or Undisclosed",
  "client_name_short": "Client name if disclosed, else Undisclosed",
  "execution_timeline_short": "Exact duration e.g. 18 Months or By FY28, else -"
}}
"""
    return call_gemini_parsed_json(prompt, temperature=0.1, models=SCREEN_MODELS, max_attempts=3, label="SCREEN")


# ================= EDITORIAL REAL-PHOTO NEWS THUMBNAIL ENGINE =================
def create_local_thumbnail(short_company_name, headline_short, cap_category, source_name, file_hash, ratio_pct=None, order_val_cr=0.0, full_headline=""):
    val_num = float(order_val_cr or 0.0)
    if val_num > 0:
        val_disp = f"₹{val_num:,.0f} Cr" if val_num >= 100 or val_num == int(val_num) else f"₹{val_num:,.2f} Cr"
    else:
        val_disp = ""
    if ratio_pct is not None and ratio_pct >= 5.0:
        badge_prefix = "BIG ORDER"
    elif ratio_pct is not None and ratio_pct >= 1.0:
        badge_prefix = "ORDER WIN"
    else:
        badge_prefix = "NEW ORDER"
    ex_short = (source_name or "NSE/BSE").split()[0].upper()
    badge_text = f"{badge_prefix} | {ex_short}"
    hl_clean = str(headline_short or "").strip()
    has_val_in_hl = bool(re.search(r"(?:₹|rs\.?|inr|\bcr\b|\bcrore\b)", hl_clean, flags=re.I))
    sub_parts = []
    if val_disp and not has_val_in_hl:
        sub_parts.append(f"Order {val_disp}")
    if hl_clean:
        sub_parts.append(hl_clean)
    elif val_disp:
        sub_parts.append(f"New Order Worth {val_disp}")
    sub_info = " | ".join(sub_parts)
    return create_editorial_news_thumbnail(
        company_name=short_company_name or "Corporate Order",
        headline=f"{short_company_name} {full_headline} {hl_clean} {cap_category}".strip(),
        badge_text=badge_text,
        sub_info=sub_info,
        slug_id=f"ord_{file_hash}",
        exchange=ex_short,
    )
# ================= HUMAN-FIRST, ORGANIC 5-LANGUAGE PIPELINE (RESUMABLE) =================
def wrap_tables_for_mobile(html_str):
    cleaned = re.sub(r"<table\b[^>]*>", "<table>", str(html_str or ""), flags=re.IGNORECASE)
    cleaned = re.sub(
        r'<div\s+class=["\']mm-table-wrap["\']>\s*(<table\b.*?</table>)\s*</div>',
        r"\1",
        cleaned,
        flags=re.IGNORECASE | re.DOTALL,
    )
    return re.sub(
        r"(<table\b.*?</table>)",
        r'<div class="mm-table-wrap">\1</div>',
        cleaned,
        flags=re.IGNORECASE | re.DOTALL,
    )


def step1_write_organic_english(filing_context, company_name, short_company_name, cap_category, editorial_angle):
    tag_cap_val = "Listed Equity" if is_borderline_mcap(cap_category=cap_category) else cap_category
    prompt = f"""
You are Sachin Patel, an Indian equity analyst and market writer explaining new corporate order wins directly to retail investors in plain, clear, 100% HUMAN language.
Your article MUST sound like a real human writer sitting at a desk talking straight to investors — NEVER like an AI bot, corporate PR note, or textbook report.

{filing_context}

ASSIGNED NEWSROOM ANGLE FOR THIS STORY:
{editorial_angle}

{STRICT_HUMAN_NEWSROOM_MANDATE}

HOW A REAL HUMAN WRITES (ZERO AI / ZERO ROBOTIC TONE):
- WRITE LIKE A HUMAN, NOT A BOT: Use plain, everyday words. Mix short 8–12 word sentences with medium 18–22 word sentences. Starting an occasional sentence with "And", "But", or "Still" sounds natural and human.
- ANSWER FIRST, NO FLUFF: Put the exact ₹ value, client name, scope of work, and timeline (or `-` if undisclosed) in the FIRST TWO SENTENCES. Every paragraph must add a fresh detail — ZERO repeating the same facts again and again.
- START `english_html` DIRECTLY WITH `<p>...</p>` (NO leading `<h2>` heading!).
- NATURAL HUMAN H2 HEADINGS: Write headings the way an investor actually asks — e.g. "What the Contract Covers and When It Finishes", "How Big Is This Order for the Company?", "What to Track Over the Next Few Quarters" — NEVER stiff corporate headings like "Project Execution and Operational Scope" or "Technical Specifications and Integration Details".
- PLAIN EVERYDAY ENGLISH ONLY: Say "aircraft" (NOT "flight platforms"), "day and night" (NOT "nocturnal and diurnal"), "bad weather" (NOT "inclement weather"), "replace" (NOT "supplant"), "covers" (NOT "entails"), "won/bagged/signed/will supply" (NOT "bolsters", "reinforces", "underscores", "showcasing", "demonstrating", "necessitating", "augmenting", "further cementing", "serving as a catalyst").
- KILL ALL AI CONNECTORS & FILLERS: NEVER write "Moreover,", "Furthermore,", "Additionally,", "Notably,", "Crucially,", "In essence,", "Ultimately,", "Operational efficiency", "Growth trajectory", "In a significant development", "Marks a major milestone", "Market participants tracking the counter", "Stakeholders will monitor", "Robust balance-sheet footing", "Steady operational visibility", "Baseline financial parameters", "Liquidity pools", "Looking ahead", "Poised to benefit", "Remains to be seen", "Testament to", "Paving the way", "Game-changer", "Delve into", "In conclusion".
- ZERO FAKE QUOTES OR ATTRIBUTIONS: NEVER write "Market observers note", "Company officials confirmed", "Industry watchers say", "Analysts believe", or "Sources say". Attribute facts strictly to "the exchange filing" or "the BSE/NSE disclosure".
- SOLVE LIVE GOOGLE TRENDS & INVESTOR QUERIES: Look at the `Live Investor Search Queries (Google Trends / Suggest)` section in the filing context above. Directly answer the real factual questions investors are searching for (order value, order-book impact, client profile, execution period, balance-sheet strength) cleanly inside the H2 sections and the 3 FAQs — without keyword stuffing and without giving buy/sell advice.
- SHORT, EASY-TO-READ PARAGRAPHS: Keep every `<p>` crisp (2–3 sentences, strictly under 75 words). NEVER end with a textbook wrap-up — finish on a concrete delivery milestone, billing cycle, or raw-material checkpoint.
- 0% NUMERIC ERROR & ZERO-GUESSING INTEGRITY:
  - Double-check Lakh vs Crore conversion carefully (100 Lakhs = 1 Crore; e.g., ₹450 Lakhs = ₹4.50 Crore, NEVER ₹450 Crore!).
  - NEVER invent a rupee figure, timeline, city/headquarters, or share-price reaction not printed in the filing. Put `-` in the table for any genuinely undisclosed field.
  - If Debt-to-Equity > 0 (e.g., 0.03), write "low debt" or "nearly debt-free" — NEVER "zero debt". If Debt-to-Equity is 0.00, you may write "debt-free".
  - Write `meta_description` as ONE naturally complete 115–145 character sentence ending with a period (NEVER let it cut off mid-phrase on an adjective like "advanced.").

CRITICAL TABLE RULE:
- Include ONE plain 2-COLUMN HTML `<table>` (`Parameter` | `Details`) with NO inline attributes (`<table>` only — NO `border`, `cellpadding`, `style`). Cover exact verified details:
  1. Order / Contract Value
  2. Awarding Entity / Client
  3. Order Nature (Domestic / International)
  4. Scope of Work / Project Details
  5. Execution Timeline / Period
  6. Related-Party Transaction Disclosure (Write clean `No (Arm's length; no promoter interest)` or `Yes` — NEVER `No (False)`!)
- Put ONLY `-` if genuinely undisclosed. NEVER mention RSS, PDF, or automated feeds.

GOOGLE NEWS #1 SEO & SEBI RULES:
1. NO REPETITION WITH PAGE WIDGETS: A Financial Snapshot table and a 52-Week Price Zone box are shown below the article. NEVER write the 52-week high/low range or recite all ratios in prose — weave at most 1 brief balance-sheet or order-to-MCap observation naturally.
2. STRICT SEBI COMPLIANCE: ZERO price targets, ZERO stock-price predictions, ZERO Buy/Sell/Hold advice.
3. NUMBERS-FIRST EDITORIAL DEPTH (480 to 620 WORDS in `english_html`, EXCLUDING FAQs): Every sentence must add real facts or practical execution context — zero padding. Always include 2 or 3 fresh, story-specific `<h2>` headings, and paraphrase long technical tender titles in plain everyday English (never copy 16+ consecutive words verbatim from the filing).
4. HIGH-CTR GOOGLE DISCOVER TITLE: 48-74 chars, company name first, exact ₹ value (or project capacity if value is undisclosed), client/PSU name, and order-to-MCap % hook if >= 5% — strictly factual, zero clickbait.
5. COMPLETE META DESCRIPTION: 120-148 char complete English sentence ending with a period.
6. Put 3 crisp, high-search-intent FAQs strictly in `faqs_en` (NOT inside `english_html`).
7. Always write "a Rs 472 crore order" or "a ₹472 crore order" — NEVER "an Rs".
8. CLEAN HTML ONLY (`<h2>`, `<p>`, `<table>`, `<thead>`, `<tbody>`, `<tr>`, `<th>`, `<td>`, `<ul>`, `<li>`, `<strong>`). Zero markdown.
9. STRUCTURED TRACKER FIELDS: Exact verified `order_value_cr` (float in INR Crore, `0` if undisclosed), `client_name`, `execution_timeline`, and `order_nature` (`Domestic` or `International`).

Return ONLY valid JSON:
{{
  "seo_title_en": "Sharp factual Google Discover/News headline (48-74 chars) starting with company name + exact ₹ value + client/project",
  "meta_description": "Complete 120-148 char sentence with company name, order value, client & work scope, ending cleanly with a period.",
  "company_name": "{company_name}",
  "short_company_name": "{short_company_name}",
  "order_value_cr": 0.0,
  "client_name": "Exact client name or -",
  "execution_timeline": "Exact duration e.g. 18 Months or -",
  "order_nature": "Domestic or International",
  "thumb_headline": "Short crisp 4-6 word factual English headline with order value for thumbnail",
  "tags": ["Market News", "Order Win", "{tag_cap_val}", "{short_company_name}", "NSE", "BSE"],
  "impact_en": "1 crisp, plain-English newsroom sentence summarizing value, client, and work scope.",
  "quick_story_en": ["Fact-rich crisp bullet 1", "Bullet 2", "Bullet 3", "Bullet 4"],
  "outlook_triggers_en": ["SEBI-safe business/revenue visibility trigger 1", "Operational/sector trigger 2"],
  "outlook_risks_en": ["Key execution/margin/working-capital risk 1", "Client/timeline checkpoint 2"],
  "english_html": "<p>Crisp 2-3 sentence opening lead...</p><p>...</p><h2>Story-Specific Human Heading</h2>...(480-620 words, NO leading H2, NO FAQs).",
  "faqs_en": [
    {{"q": "What is the exact value of the new order won by {short_company_name}?", "a": "Direct 2-sentence factual answer."}},
    {{"q": "Who awarded the contract to {short_company_name} and what is the scope of work?", "a": "Direct 2-sentence factual answer."}},
    {{"q": "What is the execution period and related-party status of this order?", "a": "Direct 2-sentence factual answer."}}
  ]
}}
"""
    parsed = call_gemini_parsed_json(prompt, temperature=0.46, models=WRITE_MODELS, max_attempts=3, label="EN-DRAFT")
    return clean_grammar_typos(enforce_english_digits(parsed), lang_hint="en")


def audit_and_fix_english(en_data, filing_context, python_failures, editorial_angle=''):
    failure_block = (
        "CRITICAL ERRORS FOUND BY PYTHON GATE (MUST FIX 100%):\n- " + "\n- ".join(python_failures)
        if python_failures else
        "Automated Python Gate passed 100/100! Now do a ruthless Chief Editor & Human-Voice audit. Rewrite any sentence that sounds even slightly AI-generated, stiff, or repetitive into crisp Indian business journalism."
    )
    prompt = f"""
You are the Ruthless Chief Editor of 'Market Munafa'. Audit and polish this English order-win JSON against the Official Exchange Filing so it reads 100% HUMAN-WRITTEN, SEBI-safe, and Google News #1 ready.

{filing_context}

ASSIGNED HUMAN WRITING STYLE (KEEP THIS VOICE & HEADING TONE INTACT):
{editorial_angle}

{failure_block}

{STRICT_HUMAN_NEWSROOM_MANDATE}

CHECKLIST:
1. 0% NUMERIC ERROR AUDIT: Cross-verify `order_value_cr` (check Lakhs vs Crores — 100 Lakhs = 1 Crore!), `client_name`, `execution_timeline` (`-` if undisclosed), `order_nature`, and EVERY number in prose, title, table, and FAQs verbatim against the Official Filing and Screener data.
2. ZERO FAKE ATTRIBUTIONS: Delete any invented claims like "Market observers note", "Company officials confirmed", "Analysts say", guessed headquarters, or fabricated share-price reactions.
3. ZERO BOT/AI/THESAURUS LANGUAGE: Rewrite ANY stiff AI words or transitions ("moreover,", "furthermore,", "additionally,", "notably,", "operational efficiency", "growth trajectory", "showcasing", "demonstrating", "flight platforms", "nocturnal and diurnal", "inclement weather", "supplant", "entails", "bolsters", "reinforces", "baseline financial parameters", "liquidity pools", "in a significant development", "looking ahead") and replace robotic H2s ("Project Execution and Operational Scope", "Technical Specifications and Integration Details") with plain, natural human headings and crisp everyday English.
4. ANSWER-FIRST & TRENDING QUERY COVERAGE: Confirm the top investor search queries from Google Trends/Suggest are clearly answered in the text/FAQs without fluff, and paragraphs stay crisp (2-3 sentences, under 75 words each).
5. TECHNICAL & SEO CHECK: Start `english_html` with `<p>` (NO leading `<h2>`), KEEP at least 2 story-specific `<h2>` headings inside `english_html`, include plain `<table>` without inline attributes, NO 52-week high/low in prose, NO raw `(False)` booleans, NO 18+ word verbatim copying from filing, `english_html` + `faqs_en` >= {MIN_ENGLISH_WORDS} words, `seo_title_en` 45-76 chars (high-CTR Google Discover style: Company + ₹ Value + Client), and `meta_description` a NATURALLY COMPLETE 115-146 char sentence (never ending on a dangling word like "with advanced.").
6. Give `"editor_score": 100` and `"issues_found": []` ONLY when ZERO numeric errors and ZERO AI/bot-sounding sentences remain.

Return ONLY valid JSON with all keys of the input object PLUS `"editor_score"` (int 0-100) and `"issues_found"` (list).

CURRENT ENGLISH JSON:
{json.dumps(en_data, ensure_ascii=False)}
"""
    parsed = call_gemini_parsed_json(prompt, temperature=0.14, models=WRITE_MODELS, max_attempts=3, label="EN-AUDIT")
    return clean_grammar_typos(enforce_english_digits(parsed), lang_hint="en")


def _get_native_style_instructions(lang_code, style_id="WIRE_DISPATCH", short_comp=""):
    st_obj = next((s for s in HUMAN_WRITING_STYLES if s["id"] == style_id), HUMAN_WRITING_STYLES[0])
    sc = short_comp or "કંપની"

    if lang_code == "gu":
        gu_h2 = st_obj["gu_h2_examples"].replace("{short_comp}", sc)
        return (
            "Divya Bhaskar Business / Gujarat Samachar Business (natural everyday Gujarati)",
            f"- ASSIGNED HUMAN WRITING TONE [{st_obj['id']}]: {st_obj['gu_voice']}\n"
            "- PURE GUJARATI SCRIPT ONLY: ZERO Hindi/Devanagari (`कि`) or Urdu/Arabic (`مال`) or Tamil/Telugu characters.\n"
            "- Write the way a knowledgeable Gujarati investor explains a new order to another reader in plain, natural Gujarati — NEVER translate English word-for-word.\n"
            f"- Craft 2 or 3 fresh, story-specific human `<h2>` headings matching this tone ({gu_h2}) — vary the wording for every story so no two posts repeat identical headings.\n"
            "- Avoid robotic connectors like `વધુમાં જણાવીએ તો`, `ખાસ નોંધનીય છે કે`, `એકંદરે જોઈએ તો`, `અંતમાં કહીએ તો`.\n"
            "- Plain 2-column `<table>` headers & cells 100% in Gujarati (`વિગત` | `માહિતી`, `ઓર્ડરનું મૂલ્ય`, `ક્લાયન્ટ / કંપની`, `ઓર્ડરનો પ્રકાર`, `ડોમેસ્ટિક/ઇન્ટરનેશનલ`, `કામની વિગત`, `સમયમર્યાદા`, `સંબંધિત પક્ષકાર ખુલાસો`).\n"
            "- Write ALL Indian city/state names in Gujarati (`થાણે`, `મુંબઈ`, `મહારાષ્ટ્ર`, `ગુજરાત`).\n"
            "- Use natural Gujarati terms: `કામગીરીમાં સ્થિરતા` (NOT `ઓપરેશનલ દ્રશ્યતા`), `કરારનો અમલ` (NOT `આદેશનો અમલ`), `શેરબજારમાં` (NOT `બૌર્સીસ પર`), `સમયગાળામાં` (NOT `વિંડોઝમાં`), `મેળવેલા` (NOT `જીવવામાં આવેલા`), `ના (કોઈ પ્રમોટર હિત નથી)` (NOT `ના (ખોટું)`)."
        )
    if lang_code == "hi":
        hi_h2 = st_obj["hi_h2_examples"].replace("{short_comp}", sc)
        return (
            "Economic Times Hindi / Mint Hindi (natural everyday Hindi)",
            f"- ASSIGNED HUMAN WRITING TONE [{st_obj['id']}]: {st_obj['hi_voice']}\n"
            "- PURE HINDI DEVANAGARI SCRIPT ONLY: ZERO Gujarati, Urdu/Arabic, Tamil, or Telugu characters.\n"
            "- Write fluent, conversational business Hindi like a real market writer explaining an order to retail investors — NEVER translate word-for-word from English.\n"
            f"- Craft 2 or 3 fresh, story-specific human `<h2>` headings matching this tone ({hi_h2}) — vary the wording for every story so no two posts repeat identical headings.\n"
            "- Avoid robotic fillers like `इसके अलावा,`, `अधिक महत्वपूर्ण बात यह है`, `यह ध्यान देने योग्य है कि`, `निष्कर्ष के तौर पर`.\n"
            "- Plain 2-column `<table>` headers & cells 100% in Hindi (`विवरण` | `जानकारी`, `ऑर्डर की रकम`, `क्लाइंट / ऑर्डर देने वाली संस्था`, `ऑर्डर का प्रकार`, `घरेलू/अंतरराष्ट्रीय`, `काम का दायरा`, `पूरा करने की अवधि`, `रिलेटेड-पार्टी खुलासा`).\n"
            "- Write ALL Indian city/state names in Devanagari (`ठाणे`, `मुंबई`, `महाराष्ट्र`).\n"
            "- Use natural Hindi: `ई-नीलामी सिस्टम` (NOT `वास्तुकला`), `निर्धारित इवेंट्स` (NOT `अनुसूचित इवेंट्स`), `कामकाज में स्थिरता` (NOT `परिचालन दृश्यता`), `लॉजिस्टिक्स से जुड़ी चुनौती` (NOT `तार्किक चुनौती`), `पॉन्ड ऐश` (NOT `पॉड ऐश`), `तिमाही` (NOT `त्रैमासिक`), `नहीं (कोई प्रमोटर हित नहीं)` (NOT `नहीं (False)`)."
        )
    if lang_code == "ta":
        return (
            "Dinamalar Business / Dinamani / Vikatan Business (contemporary spoken-journalism Tamil)",
            f"- ASSIGNED HUMAN WRITING TONE [{st_obj['id']}]: {st_obj['ta_voice']}\n"
            "- PURE TAMIL SCRIPT ONLY: ZERO Hindi, Gujarati, Telugu, or Arabic/Urdu characters.\n"
            "- Write like a fluent Chennai stock-market journalist for everyday Tamil investors — natural, crisp contemporary Tamil, NEVER robotic word-for-word translation or archaic literary Tamil.\n"
            "- Craft 2 or 3 fresh, story-specific human `<h2>` headings tailored to this contract.\n"
            "- Use natural contemporary Tamil market terms (`ஆர்டர்`, `ஒப்பந்தம்`, `கோடி`, `லட்சம்`, `பங்குச்சந்தை`, `உள்நாட்டு`, `சர்வதேச`).\n"
            "- Plain 2-column `<table>` headers & cells 100% in Tamil (`விவரம்` | `தகவல்`, `ஆர்டர் மதிப்பு`, `வாடிக்கையாளர் / நிறுவனம்`, `ஆர்டர் வகை`, `உள்நாட்டு/சர்வதேச`, `பணி விவரம்`, `நிறைவேற்றும் காலம்`, `தொடர்புடைய தரப்பு அறிவிப்பு`).\n"
            "- Write `இல்லை (புரொமோட்டர் தொடர்பு இல்லை)` — NEVER `(False)` or `(தவறு)`.\n"
            "- Write ALL Indian city/state names in Tamil script (`மும்பை`, `சென்னை`, `டெல்லி`, `மகாராஷ்டிரா`, `தமிழ்நாடு`)."
        )
    return (
        "Eenadu Business / Sakshi Business (contemporary Telugu financial journalism)",
        f"- ASSIGNED HUMAN WRITING TONE [{st_obj['id']}]: {st_obj['te_voice']}\n"
        "- PURE TELUGU SCRIPT ONLY: ZERO Hindi, Gujarati, Tamil, or Arabic/Urdu characters.\n"
        "- Write like a fluent Hyderabad stock-market journalist for everyday Telugu investors — crisp, natural modern Telugu, NEVER robotic literal translation or archaic bookish Telugu.\n"
        "- Craft 2 or 3 fresh, story-specific human `<h2>` headings tailored to this contract.\n"
        "- Use natural contemporary Telugu market terms (`ఆర్డర్`, `కాంట్రాక్ట్`, `కోట్లు`, `లక్షలు`, `స్టాక్ మార్కెట్`, `దేశీయ`, `అంతర్జాతీయ`).\n"
        "- Plain 2-column `<table>` headers & cells 100% in Telugu (`వివరం` | `సమాచారం`, `ఆర్డర్ విలువ`, `క్లయింట్ / సంస్థ`, `ఆర్డర్ రకం`, `దేశీయ/అంతర్జాతీయ`, `పని వివరాలు`, `పూర్తి చేసే గడువు`, `సంబంధిత పార్టీ ప్రకటన`).\n"
        "- Write `కాదు (ప్రమోటర్ ఆసక్తి లేదు)` — NEVER `(False)` or `(తప్పు)`.\n"
        "- Write ALL Indian city/state names in Telugu script (`హైదరాబాద్`, `ముంబై`, `చెన్నై`, `మహారాష్ట్ర`, `తెలంగాణ`, `ఆంధ్రప్రదేశ్`)."
    )


def write_native_language_article(en_data, lang_code, company_name, short_company_name, style_id="WIRE_DISPATCH"):
    lang_name = LANG_DISPLAY[lang_code]["name"]
    style_ref, lang_rules = _get_native_style_instructions(lang_code, style_id=style_id, short_comp=short_company_name)

    prompt = f"""
You are a veteran native {lang_name} stock-market journalist writing in the authentic, human newspaper style of {style_ref}.
Rewrite the verified English order-win report, headline, meta description, outlook checkpoints, and FAQs below into 100% natural, fluent, human-written {lang_name}.

{STRICT_HUMAN_NEWSROOM_MANDATE}

ZERO-ERROR HUMAN-JOURNALISM RULES:
1. 100% PURE {lang_name.upper()} SCRIPT EVERYWHERE: Headline (`seo_title`), `meta_description`, `impact`, `quick_story`, every paragraph, every `<h2>`, EVERY `<th>` and `<td>` inside the 2-column HTML `<table>`, outlook bullets, and FAQs MUST be in natural {lang_name} script.
2. SOUND 100% HUMAN: Do NOT translate word-for-word. Start `body_html` directly with `<p>` (NO leading `<h2>`). Keep paragraphs short (2-3 sentences).
{lang_rules}
3. 0% NUMERIC ERROR & DIRECT ANSWER-FIRST STYLE (IF ENGLISH DOES NOT SAY SMALL-CAP/MICRO-CAP, NEVER ADD "સ્મોલ-કેપ"/"માઇક્રો-કેપ"/"स्मॉल-कैप"/"माइक्रो-कैप" ON YOUR OWN): Keep every rupee number (in ₹ Cr), client name, timeline, and fact from English 100% identical — double-check every digit in headline, body, and table. Put `-` only where English has `-`. Never guess company headquarters, NEVER write fake attributions ("બજારના નિરીક્ષકો", "बाजार पर्यवेक्षकों", "कंपनी के अधिकारियों ने पुष्टि की"), never invent quotes, and never add buy/sell advice or price targets. Give direct, useful answers upfront so readers get complete clarity without fluff.
4. PRESERVE ENGLISH DIGITS & OFFICIAL COMPANY/ACRONYM NAMES ONLY:
   - Keep numbers in English digits (`0-9`, e.g., `₹48.96`).
   - Keep official company names and standard acronyms in English (`{company_name}`, `{short_company_name}`, `NSE`, `BSE`, `SEBI`, `PSU`, `GST`, `EPC`, `HVAC`, `CPU`, `LoA`, `P/E`, `ROE`, `ROCE`).
5. DO NOT put FAQs inside `body_html` — put all 3 FAQs strictly in `faqs`.
6. CLEAN HTML ONLY (plain `<table>` with NO `border`/`cellpadding`/`style`). Zero markdown (`**` or `##`). Escape quotes properly inside JSON strings.

VERIFIED ENGLISH MASTER REPORT:
{json.dumps({
    "seo_title_en": en_data["seo_title_en"],
    "meta_description": en_data["meta_description"],
    "impact_en": en_data["impact_en"],
    "quick_story_en": en_data["quick_story_en"],
    "outlook_triggers_en": en_data.get("outlook_triggers_en", []),
    "outlook_risks_en": en_data.get("outlook_risks_en", []),
    "english_html": en_data["english_html"],
    "faqs_en": en_data["faqs_en"],
}, ensure_ascii=False)}

Return ONLY valid JSON with these exact 8 keys:
{{
  "seo_title": "Crisp high-CTR {lang_name} Google News headline (35-88 chars) with {short_company_name}, exact ₹ value & client/project",
  "meta_description": "Complete 95-148 char {lang_name} summary sentence for Google Search snippet",
  "impact": "1 crisp neutral {lang_name} summary sentence",
  "quick_story": ["Natural {lang_name} bullet 1", "Bullet 2", "Bullet 3", "Bullet 4"],
  "outlook_triggers": ["Natural {lang_name} business trigger 1", "Trigger 2"],
  "outlook_risks": ["Natural {lang_name} execution/sector risk 1", "Risk 2"],
  "body_html": "<p>Opening lead...</p>...(Complete human-written {lang_name} HTML article with FULLY LOCALIZED plain 2-column table, NO leading H2, WITHOUT FAQs).",
  "faqs": [
    {{"q": "Natural {lang_name} Q1?", "a": "Natural {lang_name} A1"}},
    {{"q": "Natural {lang_name} Q2?", "a": "Natural {lang_name} A2"}},
    {{"q": "Natural {lang_name} Q3?", "a": "Natural {lang_name} A3"}}
  ]
}}
"""
    parsed = call_gemini_parsed_json(prompt, temperature=0.46, models=WRITE_MODELS, max_attempts=3, label=f"{lang_code.upper()}-DRAFT")
    return clean_grammar_typos(enforce_english_digits(parsed), lang_hint=lang_code)


def audit_and_fix_native(lang_data, lang_code, en_data, python_failures, style_id="WIRE_DISPATCH", short_company_name=""):
    lang_name = LANG_DISPLAY[lang_code]["name"]
    style_ref, lang_rules = _get_native_style_instructions(lang_code, style_id=style_id, short_comp=short_company_name)
    failure_block = (
        "CRITICAL ERRORS FOUND BY PYTHON GATE (MUST FIX 100%):\n- " + "\n- ".join(python_failures)
        if python_failures else
        f"Automated Python Gate passed 100/100! Now do a ruthless native {lang_name} Chief Editor check ({style_ref}). Fix any literal translation, stiff phrasing, awkward grammar, wrong gender/case ending, or untranslated words so it sounds 100% written by a native human journalist."
    )

    prompt = f"""
You are the Ruthless Native {lang_name} Chief Editor of 'Market Munafa'.
ZERO ERRORS AND ZERO MACHINE-TRANSLATION FEEL ARE ALLOWED.
Audit this {lang_name} article JSON against the Verified English Master Report below and FIX EVERY SINGLE ISSUE.

{failure_block}

{STRICT_HUMAN_NEWSROOM_MANDATE}

STRICT {lang_name.upper()} QUALITY RULES:
{lang_rules}
- Ensure `body_html` starts with `<p>` (NO leading `<h2>`), has plain `<table>` (no `border`/`cellpadding`), and EVERY `<th>`/`<td>` is fully in {lang_name}.
- Ensure ZERO foreign script characters (no mixed Hindi/Gujarati/Tamil/Telugu/Urdu).
- Ensure `seo_title` (35-88 chars) and `meta_description` (90-148 chars) are natural, complete, high-CTR {lang_name}.
- Ensure EVERY number, client name, and timeline matches the English Master 100%. Never add "small-cap"/"micro-cap" labels if the English Master omitted them. Zero guessed HQ, zero buy/sell tips.
- Give `"editor_score": 100` AND `"issues_found": []` ONLY when ZERO errors and ZERO unnatural lines remain.

VERIFIED ENGLISH MASTER FACTS:
{json.dumps({
    "company_name": en_data.get("company_name"),
    "order_value_cr": en_data.get("order_value_cr"),
    "client_name": en_data.get("client_name"),
    "execution_timeline": en_data.get("execution_timeline"),
    "order_nature": en_data.get("order_nature"),
    "impact_en": en_data.get("impact_en"),
}, ensure_ascii=False)}

CURRENT {lang_name.upper()} JSON:
{json.dumps(lang_data, ensure_ascii=False)}

Return ONLY valid JSON containing all 8 keys (`seo_title`, `meta_description`, `impact`, `quick_story`, `outlook_triggers`, `outlook_risks`, `body_html`, `faqs`) PLUS `"editor_score"` (int 0-100) and `"issues_found"` (list).
"""
    parsed = call_gemini_parsed_json(prompt, temperature=0.12, models=WRITE_MODELS, max_attempts=3, label=f"{lang_code.upper()}-AUDIT")
    return clean_grammar_typos(enforce_english_digits(parsed), lang_hint=lang_code)


def generate_and_verify_english_200(filing_context, source_blob, company_name, short_company_name, cap_category, editorial_angle, screener_info=None, extra_allowed_vals=None):
    print("   ✍️ [EN] Writing organic human English report (Dynamic Angle + Google Discover SEO)...")
    en_data = step1_write_organic_english(filing_context, company_name, short_company_name, cap_category, editorial_angle)
    if "faqs_en" not in en_data and "faqs_schema" in en_data:
        en_data["faqs_en"] = en_data.pop("faqs_schema")
    time.sleep(1.2)

    tracker_backup = {
        "order_value_cr": en_data.get("order_value_cr", 0.0),
        "client_name": en_data.get("client_name", "-"),
        "execution_timeline": en_data.get("execution_timeline", "-"),
        "order_nature": en_data.get("order_nature", "Domestic"),
        "outlook_triggers_en": en_data.get("outlook_triggers_en", []),
        "outlook_risks_en": en_data.get("outlook_risks_en", []),
    }

    last_fails, last_notes = [], []
    best_clean_en, best_ed_score = None, -1
    for rnd in range(1, MAX_FIX_ROUNDS + 1):
        _, pre_fails = run_hard_python_gate_en(en_data, source_blob, screener_info=screener_info, extra_allowed_vals=extra_allowed_vals)
        audited = audit_and_fix_english(en_data, filing_context, pre_fails, editorial_angle=editorial_angle)
        for tk, tv in tracker_backup.items():
            cur_v = audited.get(tk)
            if cur_v is None or (isinstance(cur_v, (str, list)) and len(cur_v) == 0):
                audited[tk] = tv

        ed_score = int(audited.get("editor_score", 0))
        ed_issues = [str(x).strip() for x in (audited.get("issues_found") or []) if str(x).strip()]
        post_py, post_fails = run_hard_python_gate_en(audited, source_blob, screener_info=screener_info, extra_allowed_vals=extra_allowed_vals)
        total = post_py + ed_score
        wc = count_english_words(audited.get("english_html", ""), audited.get("faqs_en"))
        print(f"   📊 [EN] Round {rnd}/{MAX_FIX_ROUNDS} -> Py: {post_py}/100 + Ed: {ed_score}/100 = {total}/200 (words: {wc})")
        if post_fails:
            print(f"      ❌ [EN] Py Errors: {post_fails[:3]}")
        if ed_issues:
            print(f"      📝 [EN] Ed Notes: {ed_issues[:3]}")

        last_fails, last_notes = post_fails, ed_issues
        clean_en = {k: v for k, v in audited.items() if k not in ("editor_score", "issues_found")}
        if post_py == 100 and not post_fails and ed_score > best_ed_score:
            best_ed_score = ed_score
            best_clean_en = dict(clean_en)

        if total >= REQUIRED_TOTAL_SCORE and post_py == 100 and ed_score == 100 and not post_fails and not ed_issues:
            clean_en["english_html"] = wrap_tables_for_mobile(clean_en["english_html"])
            return clean_en

        en_data = clean_en
        time.sleep(1.5)

    # Safe quality fallback: if Python Gate passed 100/100 (0 numeric/AI/script/copyright errors) & Editor >= 92/100
    if best_clean_en is not None and best_ed_score >= 92:
        print(f"   ✅ [EN] Accepting 100/100 Python-verified clean draft (Total: {100 + best_ed_score}/200).")
        best_clean_en["english_html"] = wrap_tables_for_mobile(best_clean_en["english_html"])
        return best_clean_en

    raise ValueError(f"[EN] REJECTED after {MAX_FIX_ROUNDS} rounds. Py: {last_fails} | Ed: {last_notes}")


def generate_and_verify_native_200(en_data, lang_code, source_blob, company_name, short_company_name, screener_info=None, style_id="WIRE_DISPATCH", extra_allowed_vals=None):
    lang_name = LANG_DISPLAY[lang_code]["name"]
    print(f"   ✍️ [{lang_code.upper()}] Writing native {lang_name} report [{style_id}] (100% human newsroom tone)...")
    l_data = write_native_language_article(en_data, lang_code, company_name, short_company_name, style_id=style_id)
    time.sleep(1.2)

    last_fails, last_notes = [], []
    best_clean_nat, best_ed_score = None, -1
    for rnd in range(1, MAX_FIX_ROUNDS + 1):
        _, pre_fails = run_hard_python_gate_native(l_data, lang_code, en_data, source_blob, screener_info=screener_info, extra_allowed_vals=extra_allowed_vals)
        audited = audit_and_fix_native(l_data, lang_code, en_data, pre_fails, style_id=style_id, short_company_name=short_company_name)

        ed_score = int(audited.get("editor_score", 0))
        ed_issues = [str(x).strip() for x in (audited.get("issues_found") or []) if str(x).strip()]
        post_py, post_fails = run_hard_python_gate_native(audited, lang_code, en_data, source_blob, screener_info=screener_info, extra_allowed_vals=extra_allowed_vals)
        total = post_py + ed_score
        print(f"   📊 [{lang_code.upper()}] Round {rnd}/{MAX_FIX_ROUNDS} -> Py: {post_py}/100 + Ed: {ed_score}/100 = {total}/200")
        if post_fails:
            print(f"      ❌ [{lang_code.upper()}] Py Errors: {post_fails[:3]}")
        if ed_issues:
            print(f"      📝 [{lang_code.upper()}] Ed Notes: {ed_issues[:3]}")

        last_fails, last_notes = post_fails, ed_issues
        clean_nat = {k: v for k, v in audited.items() if k not in ("editor_score", "issues_found")}
        if post_py == 100 and not post_fails and ed_score > best_ed_score:
            best_ed_score = ed_score
            best_clean_nat = dict(clean_nat)

        if total >= REQUIRED_TOTAL_SCORE and post_py == 100 and ed_score == 100 and not post_fails and not ed_issues:
            clean_nat["body_html"] = wrap_tables_for_mobile(clean_nat["body_html"])
            return clean_nat

        l_data = clean_nat
        time.sleep(1.5)

    if best_clean_nat is not None and best_ed_score >= 92:
        print(f"   ✅ [{lang_code.upper()}] Accepting 100/100 Python-verified clean draft (Total: {100 + best_ed_score}/200).")
        best_clean_nat["body_html"] = wrap_tables_for_mobile(best_clean_nat["body_html"])
        return best_clean_nat

    raise ValueError(f"[{lang_code.upper()}] REJECTED after {MAX_FIX_ROUNDS} rounds. Py: {last_fails} | Ed: {last_notes}")

def build_order_filing_context(uid, source, title, summary, doc_text, company_name, short_company_name, cap_category, screener_info, prelim_analytics, style_cfg=None):
    mcap_cr = screener_info.get("mcap_cr") if screener_info else None
    if is_borderline_mcap(mcap_cr, cap_category):
        mcap_note = (
            f"₹{mcap_cr:,.0f} Crore (BORDERLINE RULE: NEVER call this company 'small-cap' or 'micro-cap' "
            "anywhere in title, meta description, body, or FAQs — refer simply to the company or its exact ₹ market cap)"
            if mcap_cr else "Listed Company (DO NOT label as small-cap or micro-cap)"
        )
    else:
        mcap_note = f"₹{mcap_cr:,.0f} Crore ({cap_category})" if mcap_cr else cap_category
    today_str = get_ist_now().strftime("%B %d, %Y")
    snap_bits = []
    if screener_info and screener_info.get("found"):
        if screener_info.get("cmp") is not None:
            snap_bits.append(f"CMP: ₹{screener_info['cmp']:,.2f}")
        if screener_info.get("pe") is not None:
            snap_bits.append(f"P/E: {screener_info['pe']:.1f}")
        if screener_info.get("roe") is not None:
            snap_bits.append(f"ROE: {screener_info['roe']:.1f}%")
        if screener_info.get("roce") is not None:
            snap_bits.append(f"ROCE: {screener_info['roce']:.1f}%")
        if screener_info.get("debt_to_equity") is not None:
            snap_bits.append(f"Debt/Equity: {screener_info['debt_to_equity']:.2f}")

    analytics_note_bits = []
    if prelim_analytics.get("ratio_pct") is not None:
        analytics_note_bits.append(f"Order-to-MCap Ratio: {prelim_analytics['ratio_pct']:.2f}% ({prelim_analytics['impact_level_en']})")
    if int(prelim_analytics.get("prev_count_6m") or 0) >= 1:
        analytics_note_bits.append(
            f"6-Month Order Streak: Order #{prelim_analytics['total_orders_6m']} (Cumulative ~₹{prelim_analytics['total_val_6m']:,.2f} Cr)"
        )

    editorial_angle = build_dynamic_editorial_angle(prelim_analytics, screener_info, uid=uid, style_cfg=style_cfg, short_comp=short_company_name)
    trends_bundle = fetch_live_order_trending_keywords(company_name, short_company_name)
    focus_kw = trends_bundle.get("focus_keyword") or f"{short_company_name} new order"
    last_1h_list = trends_bundle.get("last_1h") or []
    last_24h_list = trends_bundle.get("last_24h") or []
    print(
        f"   📈 Focus Keyword: '{focus_kw}' | Last 1h: {last_1h_list or ['None']} | Last 24h: {last_24h_list[:3] or ['None']}"
    )
    last_1h_line = ", ".join(last_1h_list) if last_1h_list else focus_kw
    last_24h_line = ", ".join(last_24h_list) if last_24h_list else f"{short_company_name} order news, {short_company_name} order book"

    filing_context = f"""
Date: {today_str}
Source: {source}
Company: {company_name} (Short Name: {short_company_name})
Market Cap: {mcap_note}
Verified Public Financial Context: {', '.join(snap_bits) if snap_bits else 'Not available'}
Verified Order Analytics Context: {', '.join(analytics_note_bits) if analytics_note_bits else 'Fresh order in current cycle'}
Primary Focus Keyword (Use naturally in title, opening paragraph & 1 heading — NO stuffing): {focus_kw}
Last 1-Hour Top Trending Searches (Google Trends India — Highest Priority): {last_1h_line}
Last 24-Hour Relevant Investor Searches (Solve clearly inside body & FAQs): {last_24h_line}
Event Type: ORDER WIN / NEW CONTRACT DISCLOSURE
Title: {title}
Summary: {summary}
Official Document Full Text:
{doc_text if doc_text else summary}
"""
    source_blob = f"{summary}\n{doc_text}"
    return filing_context, source_blob, editorial_angle, trends_bundle


# ================= CLEAN STANDALONE MULTILINGUAL HTML BUILDER =================
def render_quick_story_box(points, heading, accent_color):
    items_html = "".join(f"<li style='margin-bottom:9px; padding-left:4px;'>{html.escape(str(pt))}</li>" for pt in points if pt)
    return f"""
    <div style="background:#f8fafc; border:1px solid #e2e8f0; border-left:4px solid {accent_color}; border-radius:8px; padding:16px 20px; margin-bottom:22px;">
      <div style="font-size:16.5px; font-weight:800; color:#0f172a; margin-bottom:10px; letter-spacing:0.2px;">{html.escape(heading)}</div>
      <ul style="margin:0; padding-left:20px; font-size:15px; color:#1e293b; line-height:1.75;">{items_html}</ul>
    </div>
    """


def render_impact_box(label, text, accent_color):
    return f"""
    <div style="background:#ffffff; border:1px solid #e2e8f0; border-left:4px solid {accent_color}; padding:13px 16px; border-radius:6px; margin-bottom:18px; font-size:15px; color:#1e293b;">
      <strong style="color:#0f172a;">{html.escape(label)}:</strong> {html.escape(str(text))}
    </div>
    """


def render_sebi_safe_outlook_box(analytics, triggers, risks, lang_code, short_comp):
    triggers = [str(x).strip() for x in (triggers or []) if str(x).strip()]
    risks = [str(x).strip() for x in (risks or []) if str(x).strip()]
    impact_badge = analytics["impact_levels"].get(lang_code, analytics["impact_level_en"])

    if lang_code == "gu":
        box_title = f"Market Munafa ડેટા આઉટલુક: {short_comp} માટે આગળ શું જોવું?"
        impact_lbl = "ઓર્ડર ઇમ્પેક્ટ મીટર (Order / Market Cap)"
        zone_lbl = "52-સપ્તાહ પ્રાઈસ ઝોન સ્થિતિ"
        mom_lbl = "6-મહિનાનું ઓર્ડર મોમેન્ટમ"
        trig_lbl = "પોઝિટિવ બિઝનેસ ટ્રિગર્સ (Growth Drivers)"
        risk_lbl = "ધ્યાનમાં રાખવાના મુખ્ય જોખમો (Key Risks)"
        note_txt = "નોંધ: આ સંપૂર્ણપણે સત્તાવાર ફાઈલિંગ અને પબ્લિક ડેટા પર આધારિત શૈક્ષણિક વિશ્લેષણ છે — કોઈ શેર પ્રાઈસ ટાર્ગેટ કે ખરીદ-વેચાણની સલાહ નથી."
        zone_val = (
            f"CMP ₹{analytics['cmp']:,.2f} — 52W હાઈ (₹{analytics['high_52w']:,.2f}) થી {analytics['from_high_pct']:.1f}% નીચે | 52W લો (₹{analytics['low_52w']:,.2f}) થી {analytics['from_low_pct']:.1f}% ઉપર"
            if analytics["from_high_pct"] is not None else "-"
        )
        mom_val = (
            f"છેલ્લા 6 મહિનામાં આ કંપનીનો {format_ordinal(analytics['total_orders_6m'], 'gu')} મોટો ઓર્ડર (કુલ અંદાજિત મૂલ્ય: ₹{analytics['total_val_6m']:,.2f} કરોડ)"
            if analytics["prev_count_6m"] >= 1 else "તાજેતરમાં જાહેર થયેલો નવો કોર્પોરેટ ઓર્ડર"
        )
    elif lang_code == "hi":
        box_title = f"Market Munafa डेटा आउटलुक: {short_comp} में आगे क्या देखें?"
        impact_lbl = "ऑर्डर इम्पैक्ट मीटर (Order / Market Cap)"
        zone_lbl = "52-सप्ताह प्राइस ज़ोन स्थिति"
        mom_lbl = "6-महीने का ऑर्डर मोमेंटम"
        trig_lbl = "पॉजिटिव बिजनेस ट्रिगर्स (Growth Drivers)"
        risk_lbl = "ध्यान रखने योग्य मुख्य जोखिम (Key Risks)"
        note_txt = "नोट: यह पूरी तरह से आधिकारिक फाइलिंग और पब्लिक डेटा पर आधारित शैक्षणिक विश्लेषण है — यह कोई प्राइस टारगेट या खरीद-बिक्री की सलाह नहीं है।"
        zone_val = (
            f"CMP ₹{analytics['cmp']:,.2f} — 52W हाई (₹{analytics['high_52w']:,.2f}) से {analytics['from_high_pct']:.1f}% नीचे | 52W लो (₹{analytics['low_52w']:,.2f}) से {analytics['from_low_pct']:.1f}% ऊपर"
            if analytics["from_high_pct"] is not None else "-"
        )
        mom_val = (
            f"पिछले 6 महीनों में इस कंपनी का {format_ordinal(analytics['total_orders_6m'], 'hi')} बड़ा ऑर्डर (कुल अनुमानित मूल्य: ₹{analytics['total_val_6m']:,.2f} करोड़)"
            if analytics["prev_count_6m"] >= 1 else "हाल ही में घोषित नया कॉर्पोरेट ऑर्डर"
        )
    elif lang_code == "ta":
        box_title = f"Market Munafa தரவு பார்வை: {short_comp} குறித்த முக்கிய அம்சங்கள்"
        impact_lbl = "ஆர்டர் தாக்க மீட்டர் (Order / Market Cap)"
        zone_lbl = "52-வார விலை நிலை"
        mom_lbl = "6-மாத ஆர்டர் வேகம்"
        trig_lbl = "நேர்மறை வணிக அம்சங்கள் (Growth Drivers)"
        risk_lbl = "கவனிக்க வேண்டிய அபாயங்கள் (Key Risks)"
        note_txt = "குறிப்பு: இது அதிகாரப்பூர்வ அறிவிப்புகள் மற்றும் பொதுத் தரவுகளின் அடிப்படையிலான கல்விப் பகுப்பாய்வு மட்டுமே — பங்கு வாங்க/விற்க ஆலோசனை அல்ல."
        zone_val = (
            f"CMP ₹{analytics['cmp']:,.2f} — 52W உச்சம் (₹{analytics['high_52w']:,.2f}) விட {analytics['from_high_pct']:.1f}% குறைவு | 52W தாழ்வு (₹{analytics['low_52w']:,.2f}) விட {analytics['from_low_pct']:.1f}% அதிகம்"
            if analytics["from_high_pct"] is not None else "-"
        )
        mom_val = (
            f"கடந்த 6 மாதங்களில் இந்த நிறுவனத்தின் {format_ordinal(analytics['total_orders_6m'], 'ta')} பெரிய ஆர்டர் (மொத்த மதிப்பு: ₹{analytics['total_val_6m']:,.2f} கோடி)"
            if analytics["prev_count_6m"] >= 1 else "தற்போதைய சுழற்சியில் பதிவான புதிய கார்ப்பரேட் ஆர்டர்"
        )
    elif lang_code == "te":
        box_title = f"Market Munafa డేటా అవుట్‌లుక్: {short_comp} లో గమనించాల్సిన అంశాలు"
        impact_lbl = "ఆర్డర్ ఇంపాక్ట్ మీటర్ (Order / Market Cap)"
        zone_lbl = "52-వారాల ధర స్థితి"
        mom_lbl = "6-నెలల ఆర్డర్ వేగం"
        trig_lbl = "సానుకూల వ్యాపార అంశాలు (Growth Drivers)"
        risk_lbl = "గమనించాల్సిన ముఖ్య రిస్కులు (Key Risks)"
        note_txt = "గమనిక: ఇది అధికారిక ఫైలింగ్స్ మరియు పబ్లిక్ డేటా ఆధారంగా చేసిన విద్యాపరమైన విశ్లేషణ మాత్రమే — షేర్ కొనుగోలు/అమ్మకం సలహా కాదు."
        zone_val = (
            f"CMP ₹{analytics['cmp']:,.2f} — 52W గరిష్టం (₹{analytics['high_52w']:,.2f}) కంటే {analytics['from_high_pct']:.1f}% తక్కువ | 52W కనిష్టం (₹{analytics['low_52w']:,.2f}) కంటే {analytics['from_low_pct']:.1f}% ఎక్కువ"
            if analytics["from_high_pct"] is not None else "-"
        )
        mom_val = (
            f"గత 6 నెలల్లో ఈ కంపెనీకి వచ్చిన {format_ordinal(analytics['total_orders_6m'], 'te')} పెద్ద ఆర్డర్ (మొత్తం విలువ: ₹{analytics['total_val_6m']:,.2f} కోట్లు)"
            if analytics["prev_count_6m"] >= 1 else "ప్రస్తుత సైకిల్‌లో ట్రాక్ చేయబడిన తాజా కార్పొరేట్ ఆర్డర్"
        )
    else:
        box_title = f"Market Munafa Data Outlook: Key Checkpoints for {short_comp}"
        impact_lbl = "Order Impact Meter (Order-to-MCap Ratio)"
        zone_lbl = "52-Week Price Zone Position"
        mom_lbl = "6-Month Order Momentum"
        trig_lbl = "Positive Business Triggers (What to Track)"
        risk_lbl = "Key Execution Risks (What to Watch)"
        note_txt = "Note: Purely data-backed educational analysis based on official filings and public market data. Not a price target or buy/sell recommendation."
        zone_val = (
            f"CMP ₹{analytics['cmp']:,.2f} — Trading {analytics['from_high_pct']:.1f}% below 52W High (₹{analytics['high_52w']:,.2f}) and {analytics['from_low_pct']:.1f}% above 52W Low (₹{analytics['low_52w']:,.2f})"
            if analytics["from_high_pct"] is not None else "-"
        )
        mom_val = (
            f"Order #{analytics['total_orders_6m']} tracked for this company in the last 6 months (Cumulative tracked value: ₹{analytics['total_val_6m']:,.2f} Cr)"
            if analytics["prev_count_6m"] >= 1 else "Fresh corporate contract addition tracked in the current cycle"
        )

    ratio_html = (
        f"<strong style='color:#0f172a;'>{analytics['ratio_pct']:.2f}% of Market Cap</strong> "
        f"<span style='display:inline-block; background:{analytics['impact_color']}; color:#ffffff; font-size:11.5px; font-weight:700; padding:2px 8px; border-radius:4px; margin-left:6px;'>{html.escape(impact_badge)}</span>"
        if analytics["ratio_pct"] is not None
        else f"<span style='display:inline-block; background:#475569; color:#ffffff; font-size:11.5px; font-weight:700; padding:2px 8px; border-radius:4px;'>{html.escape(impact_badge)}</span>"
    )

    trig_li = "".join(f"<li style='margin-bottom:6px;'>{html.escape(t)}</li>" for t in triggers[:2])
    risk_li = "".join(f"<li style='margin-bottom:6px;'>{html.escape(r)}</li>" for r in risks[:2])

    tr_block = ""
    if trig_li or risk_li:
        tr_block = f"""
        <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(240px, 1fr)); gap:12px; margin-top:14px;">
          <div style="background:#f8fafc; border:1px solid #cbd5e1; border-left:4px solid #b91c1c; border-radius:8px; padding:12px 14px;">
            <div style="font-size:13.5px; font-weight:800; color:#111827; margin-bottom:7px;"><span style="color:#b91c1c;">&#9650;</span> {html.escape(trig_lbl)}</div>
            <ul style="margin:0; padding-left:20px; font-size:13.5px; color:#1e293b; line-height:1.65;">{trig_li}</ul>
          </div>
          <div style="background:#fffafa; border:1px solid #fecaca; border-left:4px solid #b91c1c; border-radius:8px; padding:12px 14px;">
            <div style="font-size:13.5px; font-weight:800; color:#b91c1c; margin-bottom:7px;">&#9888; {html.escape(risk_lbl)}</div>
            <ul style="margin:0; padding-left:20px; font-size:13.5px; color:#1e293b; line-height:1.65;">{risk_li}</ul>
          </div>
        </div>
        """

    return f"""
    <div style="margin:24px 0 20px 0; background:#ffffff; border:1.5px solid #cbd5e1; border-top:4px solid #b91c1c; border-radius:10px; padding:16px 18px; box-shadow:0 2px 8px rgba(15,23,42,0.04);">
      <div style="font-size:17px; font-weight:800; color:#0f172a; margin-bottom:12px;">{html.escape(box_title)}</div>
      <div style="display:grid; gap:8px; font-size:14px; color:#334155;">
        <div style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:6px; padding:9px 12px;">
          <span style="color:#64748b; font-weight:700;">{html.escape(impact_lbl)}:</span> {ratio_html}
        </div>
        {f'<div style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:6px; padding:9px 12px;"><span style="color:#64748b; font-weight:700;">{html.escape(zone_lbl)}:</span> <strong style="color:#0f172a;">{html.escape(zone_val)}</strong></div>' if zone_val != '-' else ''}
        <div style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:6px; padding:9px 12px;">
          <span style="color:#64748b; font-weight:700;">{html.escape(mom_lbl)}:</span> <strong style="color:#b91c1c;">{html.escape(mom_val)}</strong>
        </div>
      </div>
      {tr_block}
      <p style="margin:12px 0 0 0; font-size:12px; color:#64748b; line-height:1.5;">{html.escape(note_txt)}</p>
    </div>
    """


def render_faq_section_html(faqs_list, short_comp, lang_code, accent_color, style_id="WIRE_DISPATCH"):
    if not faqs_list:
        return ""
    if style_id == "QA_EXPLAINER":
        headings = {
            "en": f"Quick Investor Q&A on {short_comp}'s Order",
            "gu": f"{short_comp} ઓર્ડર અંગે રોકાણકારોના ટૂંકા સવાલ-જવાબ",
            "hi": f"{short_comp} ऑर्डर पर निवेशकों के छोटे सवाल-जवाब",
            "ta": f"{short_comp} ஆர்டர் குறித்த சுருக்கமான கேள்வி-பதில்",
            "te": f"{short_comp} ఆర్డర్‌పై ఇన్వెస్టర్ల ప్రశ్నలు-సమాధానాలు",
        }
    elif style_id == "INVESTOR_NOTEBOOK":
        headings = {
            "en": f"Common Questions Around {short_comp}'s New Contract",
            "gu": f"{short_comp} ના નવા કોન્ટ્રેક્ટ વિશે સામાન્ય પ્રશ્નો",
            "hi": f"{short_comp} के नए कॉन्ट्रैक्ट से जुड़े आम सवाल",
            "ta": f"{short_comp} புதிய ஒப்பந்தம் குறித்த பொதுவான கேள்விகள்",
            "te": f"{short_comp} కొత్త కాంట్రాక్ట్‌పై సాధారణ ప్రశ్నలు",
        }
    elif style_id == "COMPACT_BULLETIN":
        headings = {
            "en": f"{short_comp} Deal: Quick Answers",
            "gu": f"{short_comp} ડીલ: ઝડપી જવાબો",
            "hi": f"{short_comp} डील: फटाफट जवाब",
            "ta": f"{short_comp} ஒப்பந்தம்: விரைவான பதில்கள்",
            "te": f"{short_comp} డీల్: త్వరిత సమాధానాలు",
        }
    else:
        headings = {
            "en": f"Frequently Asked Questions ({short_comp} Order)",
            "gu": f"{short_comp} ઓર્ડર વિશે વારંવાર પૂછાતા પ્રશ્નો (FAQs)",
            "hi": f"{short_comp} ऑर्डर से जुड़े मुख्य सवाल (FAQs)",
            "ta": f"{short_comp} ஆர்டர் குறித்த கேள்விகள் (FAQs)",
            "te": f"{short_comp} ఆర్డర్‌పై తరచుగా అడిగే ప్రశ్నలు (FAQs)",
        }
    prefixes = {"en": "Q:", "gu": "પ્ર:", "hi": "प्र:", "ta": "கே:", "te": "ప్ర:"}
    q_prefix = prefixes.get(lang_code, "Q:")
    heading = headings.get(lang_code, headings["en"])

    cards = ""
    for item in faqs_list:
        q_raw = str(item.get("q", "")).strip()
        a_raw = str(item.get("a", "")).strip()
        if not q_raw or not a_raw:
            continue
        q_clean = re.sub(r"^(?:Q|પ્ર|प्र|கே|ప్ర)\s*[:：]\s*", "", q_raw, flags=re.I)
        cards += (
            f"<div style='background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:13px 15px; margin-bottom:11px;'>"
            f"<h3 style='margin:0 0 6px 0; font-size:15.5px; font-weight:700; color:#0f172a;'>{q_prefix} {html.escape(q_clean)}</h3>"
            f"<p style='margin:0; color:#334155; font-size:14.5px; line-height:1.7;'>{html.escape(a_raw)}</p>"
            f"</div>"
        )
    if not cards:
        return ""
    return f"""
    <div style="margin:24px 0 18px 0;">
      <h2 style="color:#0f172a; font-size:20px; margin:0 0 12px 0; border-left:4px solid {accent_color}; padding-left:10px; line-height:1.4;">{html.escape(heading)}</h2>
      {cards}
    </div>
    """


def render_screener_snapshot(screener_info, lang_code="en"):
    if not screener_info or not screener_info.get("found"):
        return ""

    cfg = {
        "gu": ("કંપનીનો મુખ્ય નાણાકીય સ્નેપશોટ (પબ્લિક ડેટા સંદર્ભ)", "નાણાકીય પેરામીટર", "તાજેતરનો આંકડો",
               ("માર્કેટ કેપ", "વર્તમાન ભાવ (CMP)", "52-સપ્તાહ હાઈ / લો", "સ્ટોક P/E", "ROE", "ROCE", "ડેબ્ટ-ટુ-ઇક્વિટી", " (લગભગ દેવામુક્ત)", "કરોડ", " (દેવામુક્ત)")),
        "hi": ("कंपनी का मुख्य फाइनेंशियल स्नैपशॉट (पब्लिक डेटा संदर्भ)", "फाइनेंशियल पैरामीटर", "ताज़ा आंकड़ा",
               ("मार्केट कैप", "वर्तमान भाव (CMP)", "52-सप्ताह हाई / लो", "स्टॉक P/E", "ROE", "ROCE", "डेट-टू-इक्विटी", " (लगभग कर्ज-मुक्त)", "करोड़", " (कर्ज-मुक्त)")),
        "ta": ("நிறுவனத்தின் முக்கிய நிதித் தரவுகள் (பொதுத் தரவு)", "நிதி அளவுகோல்", "சமீபத்திய மதிப்பு",
               ("சந்தை மதிப்பு (Market Cap)", "தற்போதைய விலை (CMP)", "52-வார உச்சம் / தாழ்வு", "பங்கு P/E", "ROE", "ROCE", "கடன்-பங்கு விகிதம்", " (குறைந்த கடன்)", "கோடி", " (கடன் இல்லாதது)")),
        "te": ("కంపెనీ ముఖ్య ఆర్థిక గణాంకాలు (పబ్లిక్ డేటా)", "ఆర్థిక అంశం", "తాజా విలువ",
               ("మార్కెట్ క్యాప్", "ప్రస్తుత ధర (CMP)", "52-వారాల గరిష్టం / కనిష్టం", "స్టాక్ P/E", "ROE", "ROCE", "డెట్-టు-ఈక్విటీ", " (తక్కువ రుణం)", "కోట్లు", " (రుణ రహితం)")),
        "en": ("Company Key Financial Snapshot (Public Data Reference)", "Metric", "Latest Available Figure",
               ("Market Cap", "Current Price (Ref)", "52-Week High / Low", "Stock P/E", "ROE", "ROCE", "Debt to Equity", " (Nearly Debt Free)", "Cr", " (Debt Free)")),
    }
    title_txt, th_metric, th_val, lbls = cfg.get(lang_code, cfg["en"])

    rows = []
    if screener_info.get("mcap_cr") is not None:
        cat_disp = screener_info.get("category", "")
        if is_borderline_mcap(screener_info.get("mcap_cr"), cat_disp) or not cat_disp or cat_disp == "UNKNOWN":
            rows.append((lbls[0], f"₹{screener_info['mcap_cr']:,.0f} {lbls[8]}"))
        else:
            rows.append((lbls[0], f"₹{screener_info['mcap_cr']:,.0f} {lbls[8]} ({cat_disp})"))
    if screener_info.get("cmp") is not None:
        rows.append((lbls[1], f"₹{screener_info['cmp']:,.2f}"))
    if screener_info.get("high_52w") is not None and screener_info.get("low_52w") is not None:
        rows.append((lbls[2], f"₹{screener_info['high_52w']:,.2f} / ₹{screener_info['low_52w']:,.2f}"))
    if screener_info.get("pe") is not None:
        rows.append((lbls[3], f"{screener_info['pe']:.1f}"))
    if screener_info.get("roe") is not None:
        rows.append((lbls[4], f"{screener_info['roe']:.1f}%"))
    if screener_info.get("roce") is not None:
        rows.append((lbls[5], f"{screener_info['roce']:.1f}%"))
    if screener_info.get("debt_to_equity") is not None:
        de_val = float(screener_info["debt_to_equity"])
        if de_val <= 0.0:
            df_tag = lbls[9]
        elif screener_info.get("is_debt_free"):
            df_tag = lbls[7]
        else:
            df_tag = ""
        rows.append((lbls[6], f"{de_val:.2f}{df_tag}"))

    if len(rows) < 2:
        return ""

    tr_html = "".join(f"<tr><td><strong>{html.escape(k)}</strong></td><td>{html.escape(v)}</td></tr>" for k, v in rows)
    return f"""
    <div style="margin:20px 0 22px 0;">
      <h2 style="font-size:18px; font-weight:800; color:#0f172a; margin:0 0 10px 0; border-left:4px solid #b91c1c; padding-left:10px; line-height:1.35;">{html.escape(title_txt)}</h2>
      <div class="mm-table-wrap">
        <table>
          <thead><tr><th>{html.escape(th_metric)}</th><th>{html.escape(th_val)}</th></tr></thead>
          <tbody>{tr_html}</tbody>
        </table>
      </div>
    </div>
    """


def build_single_lang_article_html(
    lang_code,
    title_text,
    meta_desc,
    impact_text,
    quick_story,
    body_html,
    triggers,
    risks,
    faqs_list,
    tags,
    short_comp,
    source_name,
    cap_category,
    screener_info,
    analytics,
    official_link,
    related_posts,
    uid_short,
    now_ist,
    available_langs=None,
    style_id="WIRE_DISPATCH",
):
    accent_color = "#b91c1c"
    ui = LANG_DISPLAY[lang_code]
    mcap_cr = screener_info.get("mcap_cr") if screener_info else None
    now_iso = now_ist.isoformat(timespec="seconds")
    ist_display = now_ist.strftime("%B %d, %Y, %I:%M %p IST")
    if is_borderline_mcap(mcap_cr, cap_category):
        mcap_text = f"₹{mcap_cr:,.0f} Cr" if mcap_cr else "NSE/BSE Listed"
    else:
        mcap_text = f"{cap_category} (₹{mcap_cr:,.0f} Cr)" if mcap_cr else cap_category
    hero_placeholder = "__MM_THUMB_URL__"

    clean_desc = clean_meta_description(meta_desc or impact_text or title_text, max_len=155, lang_code=lang_code)

    news_schema = json.dumps({
        "@context": "https://schema.org",
        "@type": "NewsArticle",
        "headline": title_text[:110],
        "description": clean_desc,
        "keywords": ", ".join(list(dict.fromkeys([str(k).strip() for k in (tags or []) if str(k).strip()]))[:5]),
        "articleSection": "Indian Stock Market",
        "inLanguage": ui["in_lang"],
        "isAccessibleForFree": True,
        "mainEntityOfPage": {
            "@type": "WebPage",
            "@id": f"__MM_URL_{lang_code.upper()}__",
        },
        "image": [
            {
                "@type": "ImageObject",
                "url": hero_placeholder,
                "width": 1280,
                "height": 720,
                "representativeOfPage": True,
            },
            hero_placeholder,
        ],
        "datePublished": now_iso,
        "dateModified": now_iso,
        "author": {
            "@type": "Person",
            "name": AUTHOR_NAME,
            "url": f"{SITE_BASE_URL}/about",
            "jobTitle": "Founder & Financial Editor, Market Munafa",
        },
        "publisher": {
            "@type": "Organization",
            "name": "Market Munafa",
            "url": SITE_BASE_URL,
            "logo": {"@type": "ImageObject", "url": SITE_LOGO_URL},
        },
    }, ensure_ascii=False)

    faq_schema_tag = ""
    if faqs_list:
        faq_schema = json.dumps({
            "@context": "https://schema.org",
            "@type": "FAQPage",
            "mainEntity": [
                {
                    "@type": "Question",
                    "name": re.sub(r"^(?:Q|પ્ર|प्र|கே|ప్ర)\s*[:：]\s*", "", str(f.get("q", "")).strip(), flags=re.I),
                    "acceptedAnswer": {"@type": "Answer", "text": str(f.get("a", "")).strip()},
                }
                for f in faqs_list if f.get("q") and f.get("a")
            ],
        }, ensure_ascii=False)
        faq_schema_tag = f'<script type="application/ld+json">{faq_schema}</script>'

    live_set = set(available_langs or ACTIVE_LANGS)
    pending_codes = [c for c in ACTIVE_LANGS if c not in live_set]
    lang_links_html = []
    for code in ACTIVE_LANGS:
        btn_lbl = LANG_DISPLAY[code]["btn"]
        url_ph = f"__MM_URL_{code.upper()}__"
        if code == lang_code:
            lang_links_html.append(
                f'<span aria-current="page" style="padding:9px 18px; border:1.5px solid #0f172a; border-radius:8px; background:#0f172a; color:#ffffff; font-weight:700; font-size:14.5px;">{html.escape(btn_lbl)}</span>'
            )
        elif code in live_set:
            lang_links_html.append(
                f'<a href="{url_ph}" hreflang="{LANG_DISPLAY[code]["in_lang"]}" style="padding:9px 18px; border:1.5px solid #cbd5e1; border-radius:8px; background:#ffffff; color:#0f172a; font-weight:700; font-size:14.5px; text-decoration:none;">{html.escape(btn_lbl)}</a>'
            )
        else:
            lang_links_html.append(
                f'<button type="button" onclick="mmShowPending_{uid_short}_{lang_code}(\'{code}\')" style="padding:9px 18px; border:1.5px solid #cbd5e1; border-radius:8px; background:#ffffff; color:#334155; font-weight:700; font-size:14.5px; font-family:inherit; cursor:pointer;">{html.escape(btn_lbl)}</button>'
            )
    lang_bar_html = "".join(lang_links_html)

    pending_notice_html = ""
    if pending_codes:
        pending_map_json = json.dumps(
            {c: PENDING_LANG_MESSAGES.get(c, PENDING_LANG_MESSAGES["en"]) for c in pending_codes},
            ensure_ascii=False,
        )
        pending_notice_html = f"""
  <div id="mm-pending-{uid_short}-{lang_code}" role="status" aria-live="polite" style="display:none; background:#fef2f2; border:1.5px solid #fecaca; border-left:4px solid #b91c1c; color:#991b1b; border-radius:8px; padding:12px 16px; margin:-10px 0 20px 0; font-size:14.5px; font-weight:700; text-align:center; line-height:1.6;"></div>
  <script>
    (function(){{
      var m = {pending_map_json};
      window["mmShowPending_{uid_short}_{lang_code}"] = function(lc){{
        var box = document.getElementById("mm-pending-{uid_short}-{lang_code}");
        if (!box) return;
        box.textContent = m[lc] || "";
        box.style.display = "block";
      }};
    }})();
  </script>"""

    links_li = ""
    for rp in (related_posts or [])[:3]:
        rp_langs = rp.get("langs") if isinstance(rp.get("langs"), dict) else {}
        rp_loc = rp_langs.get(lang_code) if isinstance(rp_langs.get(lang_code), dict) else {}
        rp_url = rp_loc.get("url") or rp.get("url", "")
        rp_title = rp_loc.get("title") or rp.get("title", "")
        if rp_url.startswith("/"):
            rp_url = f"{SITE_BASE_URL}{rp_url}"
        if rp_url and rp_title:
            links_li += f"<li style='margin-bottom:8px;'><a href='{html.escape(rp_url, quote=True)}' class='mm-theme-link' style='color:#b91c1c; font-weight:700; text-decoration:none;'>{html.escape(rp_title)}</a></li>"

    related_html = f"""
    <div class="mm-also-read" style="margin-top:26px; padding:16px 18px; background:#fffafa; border:1px solid #fecaca; border-left:4px solid #b91c1c; border-radius:8px;">
      <div style="font-size:16.5px; font-weight:800; color:#0f172a; margin-bottom:10px;">{html.escape(ui['also_read'])}</div>
      <ul style="margin:0; padding-left:22px; line-height:1.75;">
        {links_li}
        <li style="margin-bottom:6px;"><a href="{SITE_BASE_URL}/orders" class="mm-theme-link" style="color:#b91c1c; font-weight:700; text-decoration:none;">{html.escape(ui['tracker_link'])}</a></li>
        <li style="margin-bottom:6px;"><a href="{SITE_BASE_URL}/tools#research" class="mm-theme-link" style="color:#b91c1c; font-weight:700; text-decoration:none;">{html.escape(ui['research_link'])}</a></li>
        <li><a href="{SITE_BASE_URL}/tools" class="mm-theme-link" style="color:#b91c1c; font-weight:700; text-decoration:none;">{html.escape(ui['calc_link'])}</a></li>
      </ul>
    </div>
    """

    esc_title = html.escape(title_text, quote=True)
    snapshot_html = render_screener_snapshot(screener_info, lang_code)
    outlook_html = render_sebi_safe_outlook_box(analytics, triggers, risks, lang_code, short_comp)
    faq_html = render_faq_section_html(faqs_list, short_comp, lang_code, accent_color, style_id=style_id)

    # એક જ ક્લીન, ભરોસાપાત્ર ન્યૂઝપેપર લેઆઉટ (લખાણ અને વેરિફાઇડ આંકડા પર 100% ફોકસ — કોઈ વધારાના ટેમ્પલેટ/બોક્સ ફેરફાર નહીં)
    main_sections_html = f"""
  {body_html}
  {snapshot_html}
  {outlook_html}
  {faq_html}"""

    return f"""
<script type="application/ld+json">{news_schema}</script>
{faq_schema_tag}

<article id="mm-post-{uid_short}-{lang_code}" style="font-family: {ui['font_css']}; line-height: 1.85; color: #1e293b;">
  <style>
    #mm-post-{uid_short}-{lang_code} .mm-table-wrap {{ width:100% !important; overflow-x:auto !important; -webkit-overflow-scrolling:touch; margin:16px 0 22px 0 !important; border-radius:8px !important; border:1px solid #cbd5e1 !important; background:#ffffff; }}
    #mm-post-{uid_short}-{lang_code} table {{ width:100% !important; min-width:440px; border-collapse:collapse !important; margin:0 !important; font-size:14px !important; line-height:1.5 !important; table-layout:auto; }}
    #mm-post-{uid_short}-{lang_code} th {{ background:#111827 !important; color:#ffffff !important; padding:10px 12px !important; border:1px solid #334155 !important; border-bottom:2.5px solid #b91c1c !important; text-align:left !important; font-weight:700 !important; white-space:nowrap; }}
    #mm-post-{uid_short}-{lang_code} td {{ padding:10px 12px !important; border:1px solid #e2e8f0 !important; background:#ffffff; color:#111827; word-break:break-word; vertical-align:top; }}
    #mm-post-{uid_short}-{lang_code} tbody tr:nth-child(even) td {{ background:#f8fafc !important; }}
    #mm-post-{uid_short}-{lang_code} h2 {{ color:#0f172a; font-size:20px; margin:24px 0 10px 0; border-left:4px solid {accent_color} !important; padding-left:10px; line-height:1.4; }}
    #mm-post-{uid_short}-{lang_code} p {{ margin-bottom:14px; }}
    #mm-post-{uid_short}-{lang_code} ul, #mm-post-{uid_short}-{lang_code} ol {{ padding-left:26px !important; list-style-position:outside !important; }}
    #mm-post-{uid_short}-{lang_code} li {{ margin-bottom:7px; }}
    #mm-post-{uid_short}-{lang_code} a.mm-theme-link {{ color:#b91c1c !important; text-decoration:none; }}
    #mm-post-{uid_short}-{lang_code} a.mm-theme-link:hover {{ color:#991b1b !important; text-decoration:underline !important; }}
    body.dark-mode #mm-post-{uid_short}-{lang_code} .mm-table-wrap {{ border-color:#253041 !important; background:#0f141c !important; }}
    body.dark-mode #mm-post-{uid_short}-{lang_code} td {{ border-color:#253041 !important; background:#0f141c !important; color:#e5e7eb !important; }}
    body.dark-mode #mm-post-{uid_short}-{lang_code} tbody tr:nth-child(even) td {{ background:#161d28 !important; }}
    body.dark-mode #mm-post-{uid_short}-{lang_code} a.mm-theme-link {{ color:#f87171 !important; }}
  </style>

  <figure style="text-align:center; margin:0 0 16px 0;">
    <img src="{hero_placeholder}" alt="{esc_title}" title="{esc_title}" width="1280" height="720" loading="eager" fetchpriority="high" style="width:100%; max-width:820px; height:auto; border-radius:12px; box-shadow:0 4px 16px rgba(15,23,42,0.10);" />
    <figcaption style="font-size:12.5px; color:#64748b; margin-top:6px;">{esc_title} | Market Munafa</figcaption>
  </figure>

  <div style="display:flex; flex-wrap:wrap; gap:8px; justify-content:center; align-items:center; font-size:13.5px; color:#475569; background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:10px 14px; margin-bottom:14px;">
    <span><strong>{html.escape(ui['source_lbl'])}:</strong> {html.escape(source_name)}</span>
    <span>•</span>
    <span><strong>{html.escape(ui['cat_lbl'])}:</strong> {html.escape(mcap_text)}</span>
    <span>•</span>
    <span><strong>{html.escape(ui['type_lbl'])}:</strong> <span style="color:{accent_color}; font-weight:700;">{html.escape(ui['event_lbl'])}</span></span>
  </div>

  <p style="font-size:13px; color:#64748b; text-align:center; margin:0 0 16px 0;">
    {html.escape(ui['snapshot_lbl'])}: <time datetime="{now_iso}">{ist_display}</time> &nbsp;|&nbsp; {html.escape(ui['disclosure_lbl'])}
  </p>

  <nav class="mm-langbar" aria-label="Language Switcher" style="display:flex; gap:10px; justify-content:center; background:#f8fafc; padding:12px 14px; border-radius:10px; border:1px solid #e2e8f0; margin-bottom:22px; flex-wrap:wrap;">
    {lang_bar_html}
  </nav>{pending_notice_html}
  {main_sections_html}

  {related_html}

  <hr style="margin:24px 0; border:0; border-top:1px solid #e2e8f0;" />
  <div style="background:#f8fafc; padding:14px 16px; border-radius:8px; border:1px solid #e2e8f0; font-size:13px; color:#475569; line-height:1.65;">
    <strong>{html.escape(ui['ref_lbl'])}:</strong> <a href="{html.escape(official_link, quote=True)}" target="_blank" rel="nofollow noopener" class="mm-theme-link" style="color:#b91c1c; font-weight:700; text-decoration:none;">{html.escape(source_name)} {html.escape(ui['ref_suffix'])} &#8599;</a><br/>
    <strong>{html.escape(ui['disclaimer_lbl'])}:</strong> {html.escape(ui['disclaimer_txt'])}
  </div>
</article>
"""


# ================= PROGRESSIVE SINGLE-POST PUBLISHER =================
def _make_order_post_slug(
    en_title,
    uid,
    company_name="",
    short_company_name="",
    val_cr=0.0,
    trends_bundle=None,
    existing_posts=None,
    existing_orders=None,
):
    """
    વધારાની વિગતો અને રેન્ડમ હેક્સ કોડ (-a3f89c) વગર એકદમ ટૂંકો, સ્પષ્ટ Focus-Keyword URL Slug બનાવે છે
    (દા.ત. `rvnl-order-news` અથવા ડુપ્લિકેટ ટાળવા `rvnl-472-cr-order`).
    """
    use_focus_slug = os.environ.get("USE_FOCUS_KEYWORD_SLUG", "true").lower() == "true"
    filler_words = {
        "the", "a", "an", "to", "of", "for", "from", "with", "and", "in", "on", "by", "as", "at",
        "worth", "bags", "bagged", "wins", "won", "secures", "secured", "receives", "received",
        "limited", "ltd", "private", "pvt", "india", "share", "price", "today", "latest",
    }

    def _slugify(s, max_len=40):
        out = re.sub(r"[^a-z0-9]+", "-", str(s or "").lower()).strip("-")
        out = re.sub(r"-{2,}", "-", out)
        if len(out) > max_len:
            out = out[:max_len].rsplit("-", 1)[0].strip("-")
        return out

    comp_clean = re.sub(
        r"\b(limited|ltd|india|private|pvt|industries|enterprises|technologies|solutions|infra|infrastructure)\b",
        "",
        str(short_company_name or company_name or ""),
        flags=re.I,
    )
    comp_slug = _slugify(comp_clean, max_len=24) or _slugify(short_company_name or company_name, max_len=24) or "stock"

    val_slug = ""
    try:
        vf = float(val_cr or 0.0)
        if vf > 0:
            v_str = f"{int(round(vf))}" if vf >= 100 or vf == int(vf) else f"{vf:.2f}".rstrip("0").rstrip(".").replace(".", "-")
            val_slug = f"{v_str}-cr"
    except Exception:
        val_slug = ""

    # 1. Focus Keyword માંથી શુદ્ધ 2-4 શબ્દોનો ટૂંકો URL Slug બનાવો (વધારાની વિગતો નહીં!)
    focus_slug = ""
    tb = trends_bundle if isinstance(trends_bundle, dict) else {}
    if use_focus_slug:
        cand_pool = [tb.get("focus_keyword")] + list(tb.get("last_1h") or []) + list(tb.get("last_24h") or [])
        for raw_kw in cand_pool:
            if not raw_kw:
                continue
            kw_no_yr = re.sub(r"\b20\d{2}\b", "", str(raw_kw))
            toks = [t for t in re.findall(r"[a-z0-9]+", kw_no_yr.lower()) if t not in filler_words and len(t) >= 2]
            if not toks:
                continue
            # વધુમાં વધુ 4 ફોકસ શબ્દો રાખો (વધારાની વિગતો બિલકુલ નહીં)
            sl = _slugify("-".join(toks[:4]), max_len=38)
            if len(sl) >= 6:
                if "order" not in sl and "contract" not in sl and len(sl) <= 30:
                    sl = f"{sl}-order"
                focus_slug = sl
                break

    if not focus_slug:
        focus_slug = _slugify(f"{comp_slug}-order-news", max_len=38)

    # 2. જો એ જ કંપનીની અગાઉ પોસ્ટ હોય તો URL ટકરાવ 100% ટાળવા existing_posts + existing_orders બંને ચેક કરો!
    used_slugs = set()
    for rp in (existing_posts or []):
        if isinstance(rp, dict):
            s_ex = re.sub(r"\.html?$", "", str(rp.get("slug") or rp.get("url") or "").strip().lower().rstrip("/").rsplit("/", 1)[-1])
            if s_ex:
                used_slugs.add(s_ex)
    for eo in (existing_orders or []):
        if isinstance(eo, dict):
            s_eo = re.sub(r"\.html?$", "", str(eo.get("article_url") or "").strip().lower().rstrip("/").rsplit("/", 1)[-1])
            if s_eo:
                used_slugs.add(s_eo)

    chosen_slug = focus_slug
    if chosen_slug in used_slugs:
        day_mon = get_ist_now().strftime("%d-%b").lower()
        mon_yr = get_ist_now().strftime("%b-%Y").lower()
        candidates_alt = []
        if val_slug:
            candidates_alt.extend([
                _slugify(f"{comp_slug}-{val_slug}-order", max_len=44),
                _slugify(f"{comp_slug}-{val_slug}-order-{day_mon}", max_len=52),
                _slugify(f"{comp_slug}-{val_slug}-order-{mon_yr}", max_len=52),
            ])
        candidates_alt.extend([
            _slugify(f"{chosen_slug}-{day_mon}", max_len=48),
            _slugify(f"{chosen_slug}-{mon_yr}", max_len=48),
        ])
        picked = next((c for c in candidates_alt if c and c not in used_slugs), "")
        if picked:
            chosen_slug = picked
        else:
            n_seq = 2
            while f"{chosen_slug}-{n_seq}" in used_slugs:
                n_seq += 1
            chosen_slug = f"{chosen_slug}-{n_seq}"

    print(f"   🔗 Clean Focus-Keyword URL Slug: {chosen_slug}")
    return chosen_slug


def _publish_order_languages_progressively(
    uid,
    state_obj,
    uid_state,
    newly_passed_lc,
    en_data,
    new_lang_bundle,
    source,
    link,
    cap_category,
    screener_info,
    analytics,
    val_cr,
    is_num_verified,
    client_short,
    exec_timeline_fallback,
    clean_labels,
    related_posts,
    recent_posts,
    existing_orders,
    trends_bundle=None,
):
    """
    જેમ જેમ કોઈ ભાષા 200/200 પાસ થાય તેમ તેમ તરત જ એ જ એક પોસ્ટ (એક જ custom_slug) માં
    પબ્લિશ થાય છે. અગાઉ પબ્લિશ થયેલી ભાષાઓ અકબંધ રહે છે અને સ્વિચર ઓટોમેટિક અપડેટ થાય છે.
    """
    now_ist = get_ist_now()
    short_comp_final = en_data.get("short_company_name") or en_data.get("company_name", "")[:22]
    # માત્ર પોસ્ટ-અનુરૂપ લાસ્ટ-1h / 24h Focus Keywords (મહત્તમ 5 — બિનજરૂરી કીવૉર્ડ્સ નહીં)
    tb = trends_bundle if isinstance(trends_bundle, dict) else {}
    kw_pool = [tb.get("focus_keyword")] + list(tb.get("last_1h") or []) + list(tb.get("last_24h") or [])
    kw_clean = [str(k).strip() for k in kw_pool if k and str(k).strip()]
    if short_comp_final:
        kw_clean.append(f"{short_comp_final} order news")
    en_tags = list(dict.fromkeys(kw_clean or [short_comp_final, "Order Win", "NSE", "BSE"]))[:5]

    published_pages = dict(uid_state.get("published_pages") or {})
    if newly_passed_lc == "en":
        en_desc = clean_meta_description(
            en_data.get("meta_description") or en_data.get("impact_en") or en_data["seo_title_en"],
            max_len=155,
            lang_code="en",
        )
        published_pages["en"] = {
            "title": en_data["seo_title_en"],
            "meta_desc": en_desc,
            "impact": en_data.get("impact_en", ""),
            "quick_story": en_data.get("quick_story_en", []),
            "body_html": en_data["english_html"],
            "triggers": en_data.get("outlook_triggers_en", []),
            "risks": en_data.get("outlook_risks_en", []),
            "faqs": en_data.get("faqs_en", []),
            "ist_iso": now_ist.isoformat(timespec="seconds"),
        }
    else:
        nd = new_lang_bundle
        l_title = str(nd.get("seo_title") or en_data["seo_title_en"]).strip()
        l_desc = clean_meta_description(
            nd.get("meta_description") or nd.get("impact") or l_title,
            max_len=155,
            lang_code=newly_passed_lc,
        )
        published_pages[newly_passed_lc] = {
            "title": l_title,
            "meta_desc": l_desc,
            "impact": nd.get("impact", ""),
            "quick_story": nd.get("quick_story", []),
            "body_html": nd["body_html"],
            "triggers": nd.get("outlook_triggers", []),
            "risks": nd.get("outlook_risks", []),
            "faqs": nd.get("faqs", []),
            "ist_iso": now_ist.isoformat(timespec="seconds"),
        }

    if "en" not in published_pages:
        print("   ⚠️ EN primary page not published yet; skipping native publish.")
        return None

    ready_langs = [lc for lc in ACTIVE_LANGS if lc in published_pages]
    custom_slug = uid_state.get("slug") or _make_order_post_slug(
        en_data["seo_title_en"],
        uid,
        company_name=en_data.get("company_name", ""),
        short_company_name=short_comp_final,
        val_cr=val_cr,
        trends_bundle=trends_bundle,
        existing_posts=recent_posts,
        existing_orders=existing_orders,
    )

    existing_thumb_url = str(uid_state.get("thumb_url") or "").strip()
    local_thumb_path = None
    if not existing_thumb_url:
        local_thumb_path = create_local_thumbnail(
            short_comp_final,
            en_data.get("thumb_headline") or en_data["seo_title_en"][:48],
            cap_category,
            source,
            uid[:10],
            ratio_pct=analytics.get("ratio_pct"),
            order_val_cr=val_cr,
            full_headline=en_data.get("seo_title_en", ""),
        )

    lang_payloads = {}
    for lc in ready_langs:
        pg = published_pages[lc]
        pg_dt = now_ist
        if pg.get("ist_iso"):
            try:
                pg_dt = datetime.fromisoformat(pg["ist_iso"])
            except Exception:
                pg_dt = now_ist
        art_html = build_single_lang_article_html(
            lang_code=lc,
            title_text=pg["title"],
            meta_desc=pg["meta_desc"],
            impact_text=pg["impact"],
            quick_story=pg["quick_story"],
            body_html=pg["body_html"],
            triggers=pg["triggers"],
            risks=pg["risks"],
            faqs_list=pg["faqs"],
            tags=en_tags,
            short_comp=short_comp_final,
            source_name=source,
            cap_category=cap_category,
            screener_info=screener_info,
            analytics=analytics,
            official_link=link,
            related_posts=related_posts,
            uid_short=uid[:8],
            now_ist=pg_dt,
            available_langs=ready_langs,
            style_id=uid_state.get("writing_style") or "WIRE_DISPATCH",
        )
        lang_payloads[lc] = {
            "title": pg["title"],
            "body_html": art_html,
            "description": pg["meta_desc"],
        }

    run_final_pre_publish_html_gate(lang_payloads)

    pub_res = publish_multilingual_to_website(
        lang_payloads=lang_payloads,
        labels=clean_labels[:3],
        thumb_url=existing_thumb_url,
        local_thumb_path=local_thumb_path,
        custom_slug=custom_slug,
    )
    post_url = pub_res["url"]
    all_urls = pub_res.get("urls", {"en": post_url})
    final_thumb = pub_res.get("thumbnail") or existing_thumb_url

    uid_state["slug"] = custom_slug
    uid_state["thumb_url"] = final_thumb
    uid_state["en_data"] = en_data
    uid_state["published_langs"] = ready_langs
    uid_state["published_pages"] = published_pages
    uid_state["post_url"] = post_url
    state_obj["items"][uid] = uid_state
    save_order_published_state(state_obj)

    print(f"   ✅ Published [{newly_passed_lc.upper()}] immediately into single post! Live Languages [{'/'.join(x.upper() for x in ready_langs)}]:")
    for lc, u in all_urls.items():
        print(f"      🔗 [{lc.upper()}] {u}")

    # Order Tracker માં માત્ર ૧ જ વાર (EN લાઈવ થતાં તરત) સિંક કરો
    if not uid_state.get("tracker_synced"):
        try:
            client_final = str(en_data.get("client_name") or "").strip()
            if not client_final or client_final.lower() in ("undisclosed", "n/a", "none"):
                client_final = client_short if client_short.lower() not in ("undisclosed", "n/a", "") else "-"

            timeline_final = str(en_data.get("execution_timeline") or exec_timeline_fallback or "-").strip()
            if not timeline_final or timeline_final.lower() in ("undisclosed", "n/a", "none"):
                timeline_final = "-"

            nature_raw = str(en_data.get("order_nature") or "Domestic").strip()
            nature_final = "International" if "inter" in nature_raw.lower() or "export" in nature_raw.lower() else "Domestic"

            new_order_record = {
                "id": f"ord_{uid[:10]}",
                "company_name": en_data["company_name"],
                "order_value_cr": val_cr,
                "order_value_display": f"₹{val_cr:,.2f} Cr" if val_cr > 0 else "Undisclosed",
                "client_name": client_final,
                "execution_timeline": timeline_final,
                "order_nature": nature_final,
                "scope_summary": str(en_data.get("impact_en") or en_data["seo_title_en"]).strip()[:220],
                "cap_category": cap_category,
                "market_cap_cr": float(screener_info.get("mcap_cr") or 0),
                "cmp": float(screener_info.get("cmp") or 0),
                "debt_to_equity": screener_info.get("debt_to_equity"),
                "is_debt_free": bool(screener_info.get("is_debt_free", False)),
                "date": now_ist.strftime("%d %b %Y"),
                "iso_date": now_ist.isoformat(timespec="seconds"),
                "article_url": post_url,
                "filing_url": link,
                "verified": is_num_verified,
            }
            update_order_tracker(new_order_record)
            existing_orders.insert(0, new_order_record)
            uid_state["tracker_synced"] = True
            save_order_published_state(state_obj)
            print(
                f"   📌 Synced to Order Tracker (Double-Verified={is_num_verified} | "
                f"Impact={analytics['impact_level_en']} | Debt-Free={bool(screener_info.get('is_debt_free', False))}): "
                f"₹{val_cr} Cr | Timeline: {timeline_final}"
            )
        except Exception as ot_err:
            print(f"   ⚠️ Order Tracker sync warning (post already published): {ot_err}")

    # recent_posts મેમરી અપડેટ કરો
    langs_meta_local = {
        lc: {"title": lang_payloads[lc]["title"], "url": all_urls.get(lc, post_url)}
        for lc in lang_payloads
    }
    recent_posts[:] = [rp for rp in recent_posts if rp.get("url") != post_url]
    recent_posts.insert(0, {
        "title": en_data["seo_title_en"],
        "slug": custom_slug,
        "url": post_url,
        "labels": clean_labels[:3],
        "iso_date": now_ist.isoformat(),
        "writing_style": uid_state.get("writing_style") or "WIRE_DISPATCH",
        "langs": langs_meta_local,
    })
    return post_url


# ================= MAIN EXECUTION =================
def main():
    history = load_history()
    history_keys = set(history["keys"])
    history_titles = list(history["titles"])

    recent_posts = fetch_existing_posts(limit=200)
    existing_orders = fetch_existing_orders_data()
    published_count = 0
    processed_companies_this_run = set()

    pub_state_obj = load_order_published_state()
    partial_uids = set((pub_state_obj.get("items") or {}).keys())
    print(f"🌐 Active SEO Languages: {', '.join(lc.upper() for lc in ACTIVE_LANGS)} | Partial Published Orders to Complete Today: {len(partial_uids)}")
    print(f"⏱️ Gemini Quota Remaining Today: {GEMINI_LIMITER.remaining_today()}/{GEMINI_MAX_PER_DAY} (Cap: {GEMINI_MAX_PER_MINUTE}/min)")

    all_today_candidates = []
    for feed_info in FEEDS:
        print(f"📡 Scanning today's official ORDER filings from: {feed_info['name']}...")
        entries = fetch_official_feed(feed_info)
        if not entries:
            continue

        for entry in entries[:250]:
            if not is_today_ist(entry):
                continue
            title = strip_html(entry.get("title", "")).strip()
            link = str(entry.get("link", "")).strip()
            summary = strip_html(entry.get("summary", "") or entry.get("description", ""))
            subcat = str(entry.get("subcat") or "").strip()
            scrip_code = str(entry.get("scrip_code") or "").strip()

            if not title or not link or not is_order_win_filing(title, summary, subcat=subcat):
                continue

            uid = hashlib.md5(f"{title}|{link}".encode()).hexdigest()
            if uid in history_keys and uid not in partial_uids:
                continue

            all_today_candidates.append({
                "source": feed_info["name"],
                "title": title,
                "link": link,
                "summary": summary,
                "scrip_code": scrip_code,
                "uid": uid,
                "dt": get_entry_dt(entry),
            })

    # જે ઓર્ડર પોસ્ટમાં અમુક ભાષાઓ પહેલેથી લાઈવ થઈ ચૂકી હોય અને બાકી હોય તેને સૌથી પહેલી પ્રાથમિકતા આપો
    all_today_candidates.sort(key=lambda x: (x["uid"] in partial_uids, x["dt"]), reverse=True)
    print(f"🔎 Found {len(all_today_candidates)} today's ORDER-WIN candidate filings across NSE & BSE.")

    for item in all_today_candidates:
        if published_count >= MAX_POSTS_PER_RUN:
            print(f"ℹ️ Reached per-run limit ({MAX_POSTS_PER_RUN}).")
            break

        title, link, summary, source, uid = item["title"], item["link"], item["summary"], item["source"], item["uid"]
        pub_state_obj = load_order_published_state()
        uid_state = dict((pub_state_obj.get("items") or {}).get(uid) or {})
        already_pub_langs = [lc for lc in ACTIVE_LANGS if lc in (uid_state.get("published_langs") or [])]
        is_partial_resume = bool(already_pub_langs and uid_state.get("en_data"))

        pending_langs = [lc for lc in ACTIVE_LANGS if lc not in already_pub_langs]
        if not pending_langs:
            remove_uid_from_published_state(uid)
            continue

        if not GEMINI_LIMITER.can_call(2):
            print(f"🛑 Remaining daily Gemini quota ({GEMINI_LIMITER.remaining_today()}) insufficient to generate even 1 language. Stopping cleanly.")
            break

        scrip_code = item.get("scrip_code") or extract_scrip_code_from_text(summary, link)
        raw_company = extract_company_prefix_from_title(title)
        prelim_key = normalize_company_day_key(raw_company, "ORDER")
        comp_only_key = normalize_company_day_key(raw_company, "ANY")

        if comp_only_key in processed_companies_this_run:
            print(f"⏭️ Skipped already processed in this run: {raw_company}")
            continue

        if not is_partial_resume:
            if uid in history_keys or prelim_key in history_keys:
                print(f"⏭️ Skipped already completed today in history: {raw_company}")
                continue

            if is_filing_url_already_tracked(link, existing_orders):
                print(f"⏭️ Filing URL already published in Order Tracker (saved quota): {raw_company}")
                history_keys.add(uid)
                history["keys"].append(uid)
                save_history(history)
                continue

            if is_company_posted_today([raw_company], recent_posts):
                print(f"⏭️ Already posted on website today (saved quota): {raw_company}")
                history_keys.add(uid)
                history["keys"].append(uid)
                save_history(history)
                continue

        processed_companies_this_run.add(comp_only_key)
        resume_tag = f" [RESUME: SKIP {'/'.join(x.upper() for x in already_pub_langs)} | PENDING {'/'.join(x.upper() for x in pending_langs)}]" if is_partial_resume else ""
        print(f"\n🔥 Checking ORDER [{source} | {item['dt'].strftime('%I:%M %p IST')}]{resume_tag}: {title}")

        try:
            # STEP 1 (PDF-FIRST CHECK): સૌથી પહેલા સત્તાવાર PDF/XBRL ખોલીને વાંચો — ખરેખર બિઝનેસ ઓર્ડર છે કે GST/Tax/Court નોટિસ તે પાકું કરો!
            doc_text = extract_filing_document_text(link)
            print(f"   📄 Opened & extracted {len(doc_text)} chars from official PDF/ZIP/XML/XBRL.")

            if len(doc_text) < 120:
                print("   ⏭️ Skipped ORDER filing because official PDF/XBRL document text could not be extracted (avoiding thin content).")
                continue

            if not is_partial_resume:
                is_real_order_pdf, pdf_verdict = verify_pdf_is_genuine_business_order(doc_text, title=title, summary=summary)
                if not is_real_order_pdf:
                    print(f"   🚫 PDF Verification REJECTED (NOT a real business order — 0 Gemini calls): {pdf_verdict}")
                    history_keys.add(uid)
                    history["keys"].append(uid)
                    save_history(history)
                    continue
                print(f"   ✅ PDF-First Verification PASSED: {pdf_verdict}")

            # STEP 2: હવે Screener પરથી લાઈવ Market Cap અને ફંડામેન્ટલ્સ ચકાસો (PDF Scrip Code સપોર્ટ સાથે)
            doc_scrip = scrip_code or extract_scrip_code_from_text(doc_text, link)
            screener_info = get_market_cap_info(raw_company, scrip_code=doc_scrip)
            if screener_info["found"] and screener_info["mcap_cr"] is not None:
                df_txt = " | Debt Free" if screener_info.get("is_debt_free") else ""
                print(f"   💹 Market Cap ({screener_info.get('screener_name')}): ₹{screener_info['mcap_cr']:,.0f} Cr ({screener_info['category']}{df_txt})")
                if not is_partial_resume and screener_info["mcap_cr"] < MIN_MARKET_CAP_CR:
                    print(f"   ⏭️ Skipped Micro Cap (< ₹{MIN_MARKET_CAP_CR:.0f} Cr — Small Cap limit).")
                    history_keys.add(uid)
                    history["keys"].append(uid)
                    save_history(history)
                    continue
                if not is_partial_resume and is_company_posted_today([screener_info.get("screener_name", "")], recent_posts):
                    print(f"   ⏭️ Already posted on website today (saved quota): {screener_info.get('screener_name')}")
                    history_keys.add(uid)
                    history["keys"].append(uid)
                    save_history(history)
                    continue

            if is_partial_resume:
                en_data = uid_state["en_data"]
                company_name = en_data.get("company_name") or raw_company
                short_company_name = (en_data.get("short_company_name") or company_name).strip()[:22]
                cap_category = screener_info["category"] if screener_info["found"] else "Small Cap"
                order_val_short = f"Rs {en_data.get('order_value_cr', 0)} Cr" if en_data.get("order_value_cr") else "Undisclosed"
                client_short = str(en_data.get("client_name") or "-").strip()
                exec_tl_fallback = str(en_data.get("execution_timeline") or "-").strip()
            else:
                # STEP 3: 2nd-Layer AI PDF Document-Type Verification (BUSINESS_ORDER vs GST_TAX_NOTICE vs LEGAL_REGULATORY_ORDER)
                screen = pre_screen_order_filing(source, title, summary, doc_text, screener_info)
                doc_type_ai = str(screen.get("document_type") or "BUSINESS_ORDER").strip().upper()
                if doc_type_ai != "BUSINESS_ORDER" or not screen.get("is_order_win") or not screen.get("has_concrete_details", True):
                    print(f"   ⏭️ Skipped by Order-Only / GST-Guard / Anti-Thin Gate [{doc_type_ai}]: {screen.get('reject_reason', 'Not a verified business order')}")
                    history_keys.add(uid)
                    history["keys"].append(uid)
                    save_history(history)
                    continue

                order_val_short = str(screen.get("order_value_short") or "Undisclosed").strip()
                client_short = str(screen.get("client_name_short") or "Undisclosed").strip()
                exec_tl_fallback = str(screen.get("execution_timeline_short") or "-").strip()
                if order_val_short.lower() in ("undisclosed", "n/a", "-", "") and client_short.lower() in ("undisclosed", "n/a", "-", ""):
                    print("   ⏭️ Skipped thin filing: both Order Value and Client Name are undisclosed.")
                    history_keys.add(uid)
                    history["keys"].append(uid)
                    save_history(history)
                    continue

                company_name = screen.get("company_name") or screener_info.get("screener_name") or raw_company
                short_company_name = (screen.get("short_company_name") or company_name).strip()[:22]
                cap_category = screener_info["category"] if screener_info["found"] else (screen.get("cap_category") or "UNKNOWN")

                if cap_category.lower() not in ("large cap", "mid cap", "small cap", "listed"):
                    print(f"   ⏭️ Skipped ineligible category ({cap_category} — Market Cap < ₹{MIN_MARKET_CAP_CR:.0f} Cr).")
                    history_keys.add(uid)
                    history["keys"].append(uid)
                    save_history(history)
                    continue

                if is_same_order_posted_recently(
                    [company_name, short_company_name, raw_company, screener_info.get("screener_name", "")],
                    order_val_short,
                    recent_posts,
                    existing_orders=existing_orders,
                    days_back=30,
                ):
                    print(f"   ⏭️ Skipped duplicate/repeat order already published in last 30 days ({company_name} | {order_val_short}).")
                    history_keys.add(uid)
                    history["keys"].append(uid)
                    save_history(history)
                    continue

                final_comp_key = normalize_company_day_key(company_name, "ORDER")
                if final_comp_key in history_keys:
                    print(f"   ⏭️ Already posted today ({final_comp_key}).")
                    history_keys.add(uid)
                    history["keys"].append(uid)
                    save_history(history)
                    continue

                if is_company_posted_today([company_name, short_company_name, raw_company, screener_info.get("screener_name", "")], recent_posts):
                    print(f"   ⏭️ Skipped duplicate already on website (saved Gemini quota): {company_name}")
                    history_keys.update([uid, final_comp_key])
                    history["keys"].extend([uid, final_comp_key])
                    save_history(history)
                    continue

            final_comp_key = normalize_company_day_key(company_name, "ORDER")
            prelim_val_cr = parse_prelim_order_value_cr(order_val_short)
            prelim_analytics = compute_sebi_safe_analytics(
                [company_name, short_company_name, raw_company],
                prelim_val_cr,
                screener_info,
                existing_orders,
            )

            saved_style_id = str(uid_state.get("writing_style") or "").strip()
            style_cfg = (
                next((s for s in HUMAN_WRITING_STYLES if s["id"] == saved_style_id), None)
                or select_human_writing_style(uid=uid, recent_posts=recent_posts)
            )
            uid_state["writing_style"] = style_cfg["id"]
            print(f"   🎨 Selected Human Writing & Layout Style: {style_cfg['id']} ({style_cfg['name']})")

            filing_context, source_blob, editorial_angle, trends_bundle = build_order_filing_context(
                uid, source, title, summary, doc_text,
                company_name, short_company_name, cap_category,
                screener_info, prelim_analytics,
                style_cfg=style_cfg,
            )

            site_labels = ["ORDER WINS", "MARKET NEWS"]
            if cap_category and not is_borderline_mcap(screener_info.get("mcap_cr"), cap_category) and cap_category not in site_labels:
                site_labels.append(cap_category)
            clean_labels = []
            for lbl in site_labels:
                c = re.sub(r"[^A-Za-z0-9\s\-&]", "", str(lbl)).strip()[:28]
                if c and c not in clean_labels:
                    clean_labels.append(c)

            related_posts = pick_related_internal_links(recent_posts, clean_labels, max_links=3)

            # 1. અંગ્રેજી માસ્ટર (જો પહેલેથી પબ્લિશ થઈ ચૂક્યો હોય તો સ્કિપ, નહીંતર ફ્રેશ બનાવીને તરત પબ્લિશ કરો!)
            any_published_for_uid = False
            if "en" in already_pub_langs and uid_state.get("en_data"):
                en_data = uid_state["en_data"]
                print("   ⏭️ [EN] Already published today — skipping (0 API calls)!")
            else:
                en_data = None
                for en_try in range(1, 3):
                    try:
                        extra_vals_6m = [float(prelim_analytics.get("total_val_6m") or 0.0)]
                        en_data = generate_and_verify_english_200(
                            filing_context, source_blob, company_name, short_company_name, cap_category, editorial_angle,
                            screener_info=screener_info, extra_allowed_vals=extra_vals_6m
                        )
                        break
                    except DailyGeminiQuotaExhausted:
                        raise
                    except Exception as en_err:
                        print(f"   ⚠️ [EN] Attempt {en_try}/2 failed 200/200 gate: {en_err}")
                        en_data = None
                if not en_data:
                    print(f"   ❌ [EN] Did not pass 200/200 for '{company_name}' — will try fresh on next run.")
                    continue

                if is_duplicate_post(en_data["company_name"], en_data["seo_title_en"], recent_posts, history_titles):
                    print(f"   ⏭️ Skipped duplicate already on website: {en_data['company_name']}")
                    history_keys.update([uid, final_comp_key])
                    history["keys"].extend([uid, final_comp_key])
                    save_history(history)
                    continue

                val_cr, is_num_verified = double_verify_order_value_cr(
                    en_data.get("order_value_cr"),
                    doc_text,
                    en_data.get("english_html", ""),
                    en_data["seo_title_en"],
                )
                if val_cr > 0 and is_num_verified and is_same_order_posted_recently(
                    [en_data["company_name"], short_company_name, raw_company, screener_info.get("screener_name", "")],
                    f"Rs {val_cr} Cr",
                    recent_posts,
                    existing_orders=existing_orders,
                    days_back=30,
                ):
                    print(f"   ⏭️ Post-draft guard blocked repeat order already published in last 30 days ({en_data['company_name']} | ₹{val_cr} Cr).")
                    history_keys.update([uid, final_comp_key])
                    history["keys"].extend([uid, final_comp_key])
                    save_history(history)
                    continue

                analytics = compute_sebi_safe_analytics(
                    [en_data["company_name"], short_company_name, raw_company],
                    val_cr,
                    screener_info,
                    existing_orders,
                )
                en_url = _publish_order_languages_progressively(
                    uid=uid,
                    state_obj=pub_state_obj,
                    uid_state=uid_state,
                    newly_passed_lc="en",
                    en_data=en_data,
                    new_lang_bundle=None,
                    source=source,
                    link=link,
                    cap_category=cap_category,
                    screener_info=screener_info,
                    analytics=analytics,
                    val_cr=val_cr,
                    is_num_verified=is_num_verified,
                    client_short=client_short,
                    exec_timeline_fallback=exec_tl_fallback,
                    clean_labels=clean_labels,
                    related_posts=related_posts,
                    recent_posts=recent_posts,
                    existing_orders=existing_orders,
                    trends_bundle=trends_bundle,
                )
                if not en_url:
                    continue
                any_published_for_uid = True
                already_pub_langs = list(uid_state.get("published_langs") or [])

            # તાજા analytics તૈયાર રાખો (resume કેસમાં પણ)
            val_cr, is_num_verified = double_verify_order_value_cr(
                en_data.get("order_value_cr"),
                doc_text,
                en_data.get("english_html", ""),
                en_data["seo_title_en"],
            )
            analytics = compute_sebi_safe_analytics(
                [en_data["company_name"], short_company_name, raw_company],
                val_cr,
                screener_info,
                existing_orders,
            )

            # 2. દરેક ભારતીય ભાષા (GU, HI, TA, TE) — જે પાસ થાય તે તરત જ એ જ એક પોસ્ટમાં સ્વિચર સાથે પબ્લિશ થાય!
            for lc in ACTIVE_LANGS:
                if lc == "en":
                    continue
                if lc in already_pub_langs:
                    print(f"   ⏭️ [{lc.upper()}] Already published today — skipping (0 API calls)!")
                    continue
                if not GEMINI_LIMITER.can_call(2):
                    print(f"   🛑 Gemini quota low ({GEMINI_LIMITER.remaining_today()} left) for [{lc.upper()}]. Remaining languages will complete on next run.")
                    break
                try:
                    extra_vals_nat = [float(analytics.get("total_val_6m") or 0.0), float(prelim_analytics.get("total_val_6m") or 0.0)]
                    nd = generate_and_verify_native_200(
                        en_data, lc, source_blob, en_data["company_name"], short_company_name,
                        screener_info=screener_info, style_id=style_cfg["id"], extra_allowed_vals=extra_vals_nat
                    )
                except DailyGeminiQuotaExhausted:
                    raise
                except Exception as nat_err:
                    print(f"   ⚠️ [{lc.upper()}] Did not pass 200/200 in this run ({nat_err}) — switcher shows pending message; continuing to next language!")
                    continue

                pub_url = _publish_order_languages_progressively(
                    uid=uid,
                    state_obj=pub_state_obj,
                    uid_state=uid_state,
                    newly_passed_lc=lc,
                    en_data=en_data,
                    new_lang_bundle=nd,
                    source=source,
                    link=link,
                    cap_category=cap_category,
                    screener_info=screener_info,
                    analytics=analytics,
                    val_cr=val_cr,
                    is_num_verified=is_num_verified,
                    client_short=client_short,
                    exec_timeline_fallback=exec_tl_fallback,
                    clean_labels=clean_labels,
                    related_posts=related_posts,
                    recent_posts=recent_posts,
                    existing_orders=existing_orders,
                    trends_bundle=trends_bundle,
                )
                if pub_url:
                    any_published_for_uid = True
                    already_pub_langs = list(uid_state.get("published_langs") or [])

            # જ્યારે બધી 5 ભાષાઓ પૂર્ણ થઈ જાય ત્યારે જ history માં કાયમી સેવ કરીને સ્ટેટ સાફ કરો
            if all(lc in already_pub_langs for lc in ACTIVE_LANGS):
                remove_uid_from_published_state(uid)
                history_keys.update([uid, prelim_key, final_comp_key])
                history_titles.append(en_data["seo_title_en"])
                history["keys"].extend([uid, prelim_key, final_comp_key])
                history["titles"].append(en_data["seo_title_en"])
                save_history(history)
                print(f"   🎉 ALL {len(ACTIVE_LANGS)} LANGUAGES LIVE FOR '{en_data['company_name']}' — marked complete in history!")
            elif any_published_for_uid:
                rem = [lc.upper() for lc in ACTIVE_LANGS if lc not in already_pub_langs]
                print(f"   ⏳ Partial post live for '{en_data['company_name']}' — remaining {rem} will complete on next run.")

            if any_published_for_uid:
                published_count += 1
                time.sleep(4)

        except DailyGeminiQuotaExhausted as qe:
            print(f"🛑 {qe}")
            break
        except Exception as e:
            print(f"   ❌ ERROR on '{title}' (any already-published languages remain live): {e}")

    print(f"\n🎉 Done. Total order posts updated/published in this run: {published_count}")


if __name__ == "__main__":
    main()
