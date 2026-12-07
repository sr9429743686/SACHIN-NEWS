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
import numpy as np
from pypdf import PdfReader
from datetime import datetime, timezone, timedelta
from dateutil import parser as date_parser
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from google import genai
from google.genai import types

from web_publisher import fetch_existing_posts, publish_to_website, update_order_tracker

# ================= CONFIGURATION =================
IST_TZ = timezone(timedelta(hours=5, minutes=30))

ACTIVE_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip('"\' ')
SCREEN_MODELS = [ACTIVE_MODEL]
WRITE_MODELS = [ACTIVE_MODEL]

GEMINI_MAX_PER_MINUTE = int(os.environ.get("GEMINI_MAX_PER_MINUTE", "14"))
GEMINI_MAX_PER_DAY = int(os.environ.get("GEMINI_MAX_PER_DAY", "499"))
GEMINI_STATE_FILE = ".gemini_quota_state.json"

REQUIRED_TOTAL_SCORE = 200   # 100 (Hard Python Gate) + 100 (Editorial Audit) — 200/200 વગર પોસ્ટ નહીં થાય
MAX_FIX_ROUNDS = 5           # ઝીરો-એરર માટે 5 ઓટો-ફિક્સ રાઉન્ડ્સ
MIN_MARKET_CAP_CR = 500.0    # માત્ર Large, Mid અને Small Cap (>= ₹500 Cr); Micro Cap (< ₹500 Cr) બ્લોક
MIN_ENGLISH_WORDS = 460      # ફાલતુ AI ફિલર વગર 460-600 શબ્દોની ધારદાર ન્યૂઝરૂમ સ્ટોરી
MAX_POSTS_PER_RUN = int(os.environ.get("MAX_POSTS_PER_RUN", "4"))

BLOG_BASE_URL = (
    os.environ.get("SITE_BASE_URL")
    or os.environ.get("BLOG_BASE_URL")
    or "https://marketmunafa.com"
).strip('"\' ').rstrip("/")

SITE_LOGO_URL = os.environ.get(
    "SITE_LOGO_URL",
    f"{BLOG_BASE_URL}/logo.png",
).strip('"\' ')

AUTHOR_NAME = os.environ.get("AUTHOR_NAME", "Sachin Patel").strip('"\' ')

# માત્ર NSE અને BSE Corporate Announcements
FEEDS = [
    {"name": "NSE Announcement", "urls": ["https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml"]},
    {"name": "BSE Announcement", "urls": ["https://www.bseindia.com/data/xml/announcements.aspx"]},
]

# RSS/API ફાઈલિંગમાંથી સાચા બિઝનેસ ઓર્ડર/કોન્ટ્રેક્ટ ઓળખવા માટે
ORDER_WIN_PATTERN = re.compile(
    r"\b("
    r"work\s+orders?|purchase\s+orders?|supply\s+orders?|service\s+orders?|"
    r"epc\s+orders?|epc\s+contracts?|turnkey\s+contracts?|o&m\s+contracts?|"
    r"bagging|bagged|bags\s+(?:a\s+|an\s+|new\s+|major\s+)?(?:orders?|contracts?|projects?)|"
    r"award(?:ing|ed)?\s+of\s+(?:orders?|contracts?|work|projects?)|"
    r"receipt\s+of\s+(?:orders?|contracts?|work\s+orders?|purchase\s+orders?|loa|loi)|"
    r"receiv(?:ed|es|ing)\s+(?:a\s+|an\s+|new\s+|major\s+)?(?:orders?|contracts?|work\s+orders?|purchase\s+orders?|loa|loi)|"
    r"secur(?:ed|es|ing)\s+(?:a\s+|an\s+|new\s+|major\s+)?(?:orders?|contracts?|projects?)|"
    r"win(?:s|ning)?\s+(?:a\s+|an\s+|new\s+|major\s+)?(?:orders?|contracts?|projects?|tenders?)|"
    r"won\s+(?:a\s+|an\s+|new\s+|major\s+)?(?:orders?|contracts?|projects?|tenders?)|"
    r"letter\s+of\s+(?:award|intent|acceptance)|"
    r"loa|loi|l1\s+bidder|lowest\s+bidder|emerged\s+as\s+l1|declared\s+l1|"
    r"orders?\s+worth|contracts?\s+worth|projects?\s+worth|"
    r"new\s+orders?|major\s+orders?|export\s+orders?|domestic\s+orders?|international\s+orders?|"
    r"sub-?contracts?\s+(?:worth|for)|order\s+wins?"
    r")\b",
    flags=re.IGNORECASE,
)

# SEO ટાઈટલ માટે અલગ Regex
TITLE_ORDER_CHECK_PATTERN = re.compile(
    r"\b(orders?|contracts?|loa|loi|l1|projects?|tenders?|deals?|epc|supply\s+agreement)\b",
    flags=re.IGNORECASE,
)

# કોર્ટ, GST, ઇન્કમ ટેક્સ, NCLT, SEBI, પેનલ્ટી, SME કે અન્ય બિન-ઓર્ડર ફાઈલિંગ સીધા બ્લોક કરવા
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

# PDF/XML/HTML ના શરૂઆતી લખાણમાં ટેક્સ/કોર્ટ/પેનલ્ટી ઓર્ડર પકડવા માટે
PDF_NON_BUSINESS_ORDER_PATTERN = re.compile(
    r"\b("
    r"shortfall\s+of\s+independent|composition\s+of\s+(?:the\s+)?board|regulation\s+17\(1\)|"
    r"central\s+goods\s+and\s+services\s+tax|cgst\s+act|igst\s+act|sgst\s+act|"
    r"deputy\s+commissioner\s+of\s+(?:state\s+|central\s+)?tax|assistant\s+commissioner\s+of\s+(?:state\s+|central\s+)?tax|"
    r"income\s+tax\s+act|assessment\s+order\s+under\s+section|penalty\s+under\s+section|"
    r"national\s+company\s+law\s+tribunal|hon'?ble\s+(?:high\s+|supreme\s+)?court|"
    r"adjudicating\s+officer|show\s+cause\s+notice|levy\s+of\s+(?:fine|penalty)|"
    r"order-in-original|order-in-appeal"
    r")\b",
    flags=re.IGNORECASE,
)

# એકસરખા/રોબોટિક ટેમ્પલેટ H2 હેડિંગ્સ બ્લોક કરવા માટે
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
    "ઓપરેશનલ ફૂટપ્રિન્ટ",
    "એક્ઝિક્યુશન રોડમેપ",
    "બિઝનેસ મોડેલ અને બજારમાં સ્થિતિ",
    "परिचालन पदचिह्न",
    "निष्पादन रोडमैप",
    "बिजनेस मॉडल और बाजार में स्थिति",
    "की वास्तविकताओं",
]

# AI જેવી ભાષા, SEBI-અસુરક્ષિત શબ્દો, ટાઈપો, શાબ્દિક અનુવાદ અને કાલ્પનિક ક્વોટ બ્લોક કરવા માટે
BANNED_AI_PHRASES = [
    "delve into", "tapestry", "in conclusion", "in summary", "game-changer",
    "testament to", "ever-evolving", "rollercoaster", "pivotal moment",
    "underscores the importance", "underscores the firm's expanding footprint",
    "prominent small-cap corporate entity", "robust balance-sheet footing",
    "robust balance sheet flexibility", "bolsters the company's execution pipeline",
    "reinforcing its footprint", "reinforces the company's position", "continues to navigate",
    "stakeholders and market participants will monitor",
    "market participants tracking the counter", "market participants tracking",
    "capital-intensive sector where", "steady operational visibility",
    "predictable service fee inflows", "transparent regulatory disclosures",
    "remains to be seen", "double-edged sword", "landscape of", "in today's fast-paced",
    "it is worth noting", "it is crucial to note", "paving the way",
    "poised for", "all eyes are on", "only time will tell",
    "analysts say", "experts say", "market experts believe",
    "guaranteed profit", "guaranteed return", "buy now", "strong buy", "sell now",
    "target price", "price target", "multibagger", "will surge", "will rally",
    "buy recommendation", "should buy", "must buy",
    "(false)", "(true)", "(ખોટું)", "(સાચું)", "(गलत)", "(सही)",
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
    "rss", "rss સારાંશ", "શરૂઆતી rss", "પ્રાથમિક નોટિફિકેશન",
    "प्राथमिक नोटिफिकेशन", "आरएसएस", "initial rss", "rss summary",
    "વધુ વિગતવાર ખુલાસાઓની રાહ", "awaiting further details", "not mentioned in rss",
    "investors reacted positively", "investors have responded positively",
    "સકારાત્મક પ્રતિક્રિયા આપી", "मजबूत प्रतिक्रिया दी", "सकारात्मक प्रतिक्रिया दी",
]

# ગુજરાતી/હિન્દી લખાણમાં ભૂલથી રહી જતા અંગ્રેજી શબ્દો અને શહેરોના નામો પકડવા માટે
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

# AI ક્લિશે ઓટો-સુધારવા માટે
AUTO_REPLACE_CLICHES = [
    (r"\btestament to\b", "reflection of"),
    (r"\bpaving the way for\b", "opening opportunities for"),
    (r"\bpaving the way\b", "creating room"),
    (r"\bgame-changer\b", "major boost"),
    (r"\bdelve into\b", "look at"),
    (r"\bit is worth noting that\b", "Notably,"),
    (r"\bit is worth noting\b", "Notably"),
    (r"\bit is crucial to note that\b", "Importantly,"),
    (r"\bit is crucial to note\b", "Importantly"),
    (r"\bin conclusion,?\s*", ""),
    (r"\bin summary,?\s*", ""),
    (r"\bpoised for\b", "positioned for"),
    (r"\ball eyes are on\b", "investors are watching"),
    (r"\bonly time will tell\b", "execution over the coming quarters will matter"),
    (r"\bever-evolving\b", "changing"),
    (r"\bpivotal moment\b", "important milestone"),
    (r"\bunderscores the importance of\b", "highlights"),
    (r"\blandscape of\b", "sector of"),
    (r"\brobust balance sheet flexibility\b", "a strong balance sheet"),
    (r"\brobust balance-sheet footing\b", "a healthy balance sheet"),
    (r"\bbolsters the company's execution pipeline\b", "adds to the company's order book"),
    (r"\breinforcing its footprint in\b", "expanding its work in"),
    (r"\bsteady operational visibility\b", "clearer revenue visibility"),
]

# કાયદાકીય, સરકારી JV અને કોન્ટ્રેક્ટ સમયમર્યાદાના સ્ટાન્ડર્ડ શબ્દો જેને કોપીરાઈટ ન ગણવા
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

# અન્ય ભાષાની લિપિ (Arabic/Urdu, Bengali, Gurmukhi, South Indian, CJK, Cyrillic વગેરે)
ARABIC_URDU_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
OTHER_FOREIGN_SCRIPT_RE = re.compile(r"[\u0980-\u0A7F\u0B00-\u0D7F\u0400-\u04FF\u4E00-\u9FFF]")

INDIC_DIGIT_TRANS = str.maketrans({
    chr(base + d): str(d)
    for base in [0x0966, 0x0AE6]
    for d in range(10)
})

HISTORY_FILE = "posted_history.json"
THUMBNAIL_DIR = "thumbnails"
AUTHOR_IMG_CANDIDATES = ["author.png", "1001185905_2.png", "1001185905.png", "author.jpg", "author.jpeg"]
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

    def can_call(self):
        return self.remaining_today() > 0

    def wait_and_record(self):
        if not self.can_call():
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


# ================= CORE UTILITIES =================
def get_ist_now():
    return datetime.now(IST_TZ)


def format_gujarati_ordinal(n):
    """ગુજરાતીમાં સાચા ક્રમાંક (પહેલો, બીજો, ત્રીજો, ચોથો, પાંચમો, છઠ્ઠો, 7મો...) આપે છે."""
    n = int(n)
    special = {1: "પહેલો", 2: "બીજો", 3: "ત્રીજો", 4: "ચોથો", 5: "પાંચમો", 6: "છઠ્ઠો"}
    return special.get(n, f"{n}મો")


def format_hindi_ordinal(n):
    """હિન્દીમાં સાચા ક્રમાંક (पहला, दूसरा, तीसरा, चौथा, पांचवां, छठा, 7वां...) આપે છે."""
    n = int(n)
    special = {1: "पहला", 2: "दूसरा", 3: "तीसरा", 4: "चौथा", 5: "पांचवां", 6: "छठा"}
    return special.get(n, f"{n}वां")


def parse_prelim_order_value_cr(order_value_short):
    """પ્રી-સ્ક્રીનમાંથી આવેલી રકમ (દા.ત. Rs 251.84 Cr અથવા Rs 450 Lakh) ને અંદાજિત કરોડમાં ફેરવે છે."""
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


def build_dynamic_editorial_angle(prelim_analytics, screener_info):
    """દરેક પોસ્ટ એકસરખી રોબોટિક ન લાગે તે માટે ડેટા મુજબ અસલ ન્યૂઝરૂમ એંગલ નક્કી કરે છે."""
    ratio = prelim_analytics.get("ratio_pct")
    prev_6m = int(prelim_analytics.get("prev_count_6m") or 0)
    total_6m = int(prelim_analytics.get("total_orders_6m") or 1)
    total_val_6m = float(prelim_analytics.get("total_val_6m") or 0.0)
    roce = (screener_info or {}).get("roce")
    d_to_e = (screener_info or {}).get("debt_to_equity")

    if ratio is not None and ratio >= 5.0:
        return (
            f"HIGH-IMPACT DEAL ANGLE: This single contract equals roughly {ratio:.2f}% of the company's market cap — "
            "meaningful enough to move the revenue needle over its execution cycle. Lead with the scale of the deal "
            "relative to the company's size, then break down delivery milestones and margin execution."
        )
    if prev_6m >= 1:
        return (
            f"ORDER-MOMENTUM STREAK ANGLE: This marks order #{total_6m} tracked for the company in the past 6 months "
            f"(taking cumulative tracked wins to ~₹{total_val_6m:,.2f} crore). Frame the story around consistent client "
            "wins and what steady order intake means for execution capacity."
        )
    if roce is not None and roce < 0:
        return (
            f"TURNAROUND & EXECUTION DISCIPLINE ANGLE: While the new contract brings fresh work, public data shows "
            f"financial pressure (ROCE at {roce:.1f}%). Write like a sharp, balanced business journalist — highlight "
            "the order win neutrally while noting why timely billing and cost control matter more than headline size."
        )
    if d_to_e is not None and d_to_e <= 0.20:
        return (
            "CLEAN BALANCE-SHEET & STEADY BUSINESS ANGLE: The company operates with low leverage. Keep the story crisp, "
            "factual, and focused on client pedigree, exact deliverables, and how this contract fits its core vertical."
        )
    return (
        "CRISP BREAKING-DESK ANGLE: Keep the story tight and reportorial — lead directly with who awarded the work, "
        "exact rupee value, deliverables, and realistic execution checkpoints without corporate fluff."
    )


def enforce_english_digits(obj):
    if isinstance(obj, str):
        return obj.translate(INDIC_DIGIT_TRANS)
    if isinstance(obj, list):
        return [enforce_english_digits(x) for x in obj]
    if isinstance(obj, dict):
        return {k: enforce_english_digits(v) for k, v in obj.items()}
    return obj


def clean_meta_description(text, max_len=155):
    """Meta description ને સ્વચ્છ કરે છે (શબ્દ કે વાક્ય અધૂરું ન કપાય તેની ખાતરી સાથે)."""
    s = " ".join(str(text or "").split()).strip()
    if len(s) <= max_len:
        if s and s[-1] not in ".!?":
            s += "."
        return s
    cut = s[:max_len].rsplit(" ", 1)[0].rstrip(" ,;:-–—")
    dangling = {"for", "of", "the", "a", "an", "to", "in", "on", "at", "by", "from", "with", "and", "or", "worth", "under", "as"}
    parts = cut.split()
    while parts and parts[-1].lower().strip(".,;:") in dangling:
        parts.pop()
    cut = " ".join(parts).rstrip(" ,;:-–—")
    if cut and cut[-1] not in ".!?":
        cut += "."
    return cut


def clean_grammar_typos(obj, lang_hint=""):
    """અંગ્રેજી, ગુજરાતી અને હિન્દીમાં AI ગ્રામર, ટાઈપો, XBRL (False)/(ખોટું), કોમા અને શાબ્દિક અનુવાદની ભૂલો ઓટો-સુધારે છે."""
    if isinstance(obj, str):
        s = obj
        # ભારતીય કોમા સિસ્ટમ સુધારો (દા.ત. ₹251,84,36,541 -> ₹2,51,84,36,541)
        s = re.sub(r"(₹|Rs\.?\s*)(\d)(\d{2}),(\d{2}),(\d{2}),(\d{3})\b", r"\1\2,\3,\4,\5,\6", s)

        # XBRL raw boolean (False)/(True)/(ખોટું) ક્લીનઅપ
        s = re.sub(r"\bNo\s*\(\s*False\s*\)", "No (Arm's length; no promoter interest)", s, flags=re.I)
        s = s.replace("ના (ખોટું)", "ના (કોઈ પ્રમોટર હિત નથી)")
        s = s.replace("नहीं (False)", "नहीं (कोई प्रमोटर हित नहीं)")
        s = s.replace("नहीं (गलत)", "नहीं (कोई प्रमोटर हित नहीं)")
        s = re.sub(r"\s*\(\s*(?:False|True|ખોટું|સાચું|गलत|सही)\s*\)", "", s, flags=re.I)

        # અંગ્રેજી શુદ્ધિ
        s = re.sub(r"\ban\s+(Rs\.?|₹)", r"a \1", s)
        s = re.sub(r"\bAn\s+(Rs\.?|₹)", r"A \1", s)
        for pat, rep in AUTO_REPLACE_CLICHES:
            s = re.sub(pat, rep, s, flags=re.IGNORECASE)

        # હિન્દી શુદ્ધિ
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
        s = s.replace("दोपहर 4:00 PM IST", "शाम 4:00 बजे IST")
        s = s.replace("दोपहर 4:00 PM", "शाम 4:00 बजे")
        s = s.replace("दोपहर 4 बजे", "शाम 4 बजे")
        s = s.replace("टिके हुए है", "टिका हुआ है")
        s = s.replace("सेल्फ-प्रोपेलिड", "सेल्फ-प्रोपेल्ड")
        s = s.replace("माइन बूरियर", "माइन बुरियर")
        s = s.replace("रणनीतिक बाजार आदेश", "रणनीतिक कॉन्ट्रैक्ट")
        s = s.replace("बाजार आदेश", "नया ऑर्डर")
        s = s.replace("यह ध्यान देने योग्य है कि", "खास बात यह है कि")
        s = s.replace("यह उल्लेखनीय है कि", "गौरतलब है कि")
        s = s.replace("निष्कर्ष के तौर पर", "संक्षेप में")
        s = s.replace("परिचालन पदचिह्न", "कारोबारी विस्तार")
        s = s.replace("निष्पादन रोडमैप", "कामकाज की योजना")
        s = s.replace("त्रैमासिक", "तिमाही")
        if lang_hint == "hi" or re.search(r"[\u0900-\u097F]", s):
            s = re.sub(r"(\d[\d,\.]*)\s+crores?\b", r"\1 करोड़", s, flags=re.IGNORECASE)
            s = re.sub(r"(\d[\d,\.]*)\s+lakhs?\b", r"\1 लाख", s, flags=re.IGNORECASE)

        # ગુજરાતી શુદ્ધિ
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
        s = s.replace("પ્રજ ઇન્ડસ્ટ્રીઝ", "પ્રાજ ઇન્ડસ્ટ્રીઝ")
        s = s.replace("મેક્રોએકૉમિક", "મેક્રોઇકોનોમિક")
        s = s.replace("લાંબા ગમતા", "લાંબા ગાળાના")
        s = s.replace("મૂડી ખર્ચ (Capex) ના આઉટલેટ્સ", "મૂડી ખર્ચની ફાળવણી")
        s = s.replace("કામનું અવકાશ", "કામનો વ્યાપ")
        s = s.replace("રક્ષણ મંત્રાલય", "સંરક્ષણ મંત્રાલય")
        s = s.replace("અંગેનો ખુલાસા", "અંગેનો ખુલાસો")
        s = s.replace("અંતમાં કહીએ તો", "ટૂંકમાં")
        s = s.replace("સારાંશમાં કહીએ તો", "ટૂંકમાં")
        s = s.replace("એ નોંધવું મહત્વપૂર્ણ છે કે", "ખાસ વાત એ છે કે")
        s = s.replace("નોંધનીય છે કે", "મહત્વનું છે કે")
        s = re.sub(r"\bપ\s+(પોઝિટિવ)", r"\1", s)
        if lang_hint == "gu" or re.search(r"[\u0A80-\u0AFF]", s):
            s = re.sub(r"(\d[\d,\.]*)\s+crores?\b", r"\1 કરોડ", s, flags=re.IGNORECASE)
            s = re.sub(r"(\d[\d,\.]*)\s+lakhs?\b", r"\1 લાખ", s, flags=re.IGNORECASE)
        return s
    if isinstance(obj, list):
        return [clean_grammar_typos(x, lang_hint=lang_hint) for x in obj]
    if isinstance(obj, dict):
        cleaned = {}
        for k, v in obj.items():
            kh = "hi" if "hi" in k.lower() else ("gu" if "gu" in k.lower() else lang_hint)
            cleaned[k] = clean_grammar_typos(v, lang_hint=kh)
        return cleaned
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
    """ફાઈલિંગ ટેક્સ્ટ અથવા લિંકમાંથી 6-અંકનો BSE Scrip Code (દા.ત. 544335) શોધે છે."""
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


def is_today_ist(entry):
    pub_str = entry.get("published") or entry.get("updated") or ""
    if not pub_str:
        return False
    try:
        clean_pub = re.sub(r"\bIST\b", "+0530", pub_str.strip())
        dt = date_parser.parse(clean_pub)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=IST_TZ)
        return dt.astimezone(IST_TZ).date() == get_ist_now().date()
    except Exception:
        return False


def get_entry_dt(entry):
    pub_str = entry.get("published") or entry.get("updated") or ""
    try:
        clean_pub = re.sub(r"\bIST\b", "+0530", pub_str.strip())
        dt = date_parser.parse(clean_pub)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=IST_TZ)
        return dt.astimezone(IST_TZ)
    except Exception:
        return get_ist_now()


def is_order_win_filing(title, summary):
    """માત્ર કંપનીને મળતા બિઝનેસ ઓર્ડર/કોન્ટ્રેક્ટ/LoA/L1 ફાઈલિંગને જ આગળ વધવા દે છે."""
    text = f"{title} {summary}"
    if NON_ORDER_EXCLUDE_PATTERN.search(text):
        return False
    return bool(ORDER_WIN_PATTERN.search(text))


def _extract_core_company_words(cname):
    stop = {
        "limited", "ltd", "india", "ind", "private", "pvt", "the", "of", "and",
        "corporation", "corp", "company", "co", "engineers", "industries",
        "enterprises", "infrastructure", "infrastructures"
    }
    comp_clean = re.sub(r"[^a-z0-9\s]", " ", str(cname or "").lower()).strip()
    words = [w for w in comp_clean.split() if w not in stop and len(w) > 2]
    if not words:
        words = [w for w in comp_clean.split() if len(w) > 1]
    return words[:2]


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
            if is_same_day and all(w in p_title_low for w in comp_words):
                return True
    return False


def is_same_order_posted_recently(company_names, order_value_short, recent_posts, hours_back=48):
    num_match = re.search(r"(\d[\d,\.]*)", str(order_value_short or ""))
    if not num_match:
        return False
    val_num = num_match.group(1).replace(",", "")
    if len(val_num) < 2:
        return False
    val_int = val_num.split(".")[0]

    cutoff = get_ist_now() - timedelta(hours=hours_back)
    for cname in company_names:
        comp_words = _extract_core_company_words(cname)
        if not comp_words:
            continue
        for p in recent_posts:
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
            if all(w in p_title_low for w in comp_words) and (val_num in p_title_low or val_int in p_title_low):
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
        same_company = bool(comp_words) and all(w in old_norm for w in comp_words)

        if (same_company and ratio >= 0.75) or ratio >= 0.88:
            print(f"   ℹ️ Duplicate matched ({ratio:.2f}) with existing title: {old_t}")
            return True

    if is_company_posted_today([company_name], recent_posts):
        return True
    return False


# ================= SEBI-SAFE DATA ANALYTICS =================
def fetch_existing_orders_data():
    try:
        url = f"{BLOG_BASE_URL}/orders/data.json?v={int(time.time())}"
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
    impact_level_en = "Not Quantified"
    impact_level_gu = "રકમ મુજબ મૂલ્યાંકન"
    impact_level_hi = "आंकड़ों पर आधारित"
    impact_color = "#475569"

    if order_val_cr > 0 and mcap_cr > 0:
        ratio_pct = round((order_val_cr / mcap_cr) * 100.0, 2)
        if ratio_pct >= 5.0:
            impact_level_en = "High Revenue Impact"
            impact_level_gu = "ઊંચી રેવન્યુ અસર (High Impact)"
            impact_level_hi = "उच्च रेवेन्यू प्रभाव (High Impact)"
            impact_color = "#059669"
        elif ratio_pct >= 1.0:
            impact_level_en = "Moderate Business Impact"
            impact_level_gu = "મધ્યમ બિઝનેસ અસર (Moderate)"
            impact_level_hi = "मध्यम बिजनेस प्रभाव (Moderate)"
            impact_color = "#0284c7"
        else:
            impact_level_en = "Routine Order Addition"
            impact_level_gu = "નિયમિત ઓર્ડર ઉમેરો (Routine)"
            impact_level_hi = "नियमित ऑर्डर वृद्धि (Routine)"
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
        if not any(all(w in o_comp for w in ws) for ws in core_word_sets):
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
        "impact_level_en": impact_level_en,
        "impact_level_gu": impact_level_gu,
        "impact_level_hi": impact_level_hi,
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

    article_blob = f"{seo_title} {strip_html(english_html)}"
    if v <= 0:
        m_cr = re.search(r"(?:rs\.?|₹|inr)\s*([0-9,]+(?:\.[0-9]+)?)\s*(?:cr|crores?)\b", article_blob, flags=re.I)
        if m_cr:
            v = round(float(m_cr.group(1).replace(",", "")), 2)
        else:
            m_lk = re.search(r"(?:rs\.?|₹|inr)\s*([0-9,]+(?:\.[0-9]+)?)\s*(?:lakh|lakhs)\b", article_blob, flags=re.I)
            if m_lk:
                v = round(float(m_lk.group(1).replace(",", "")) / 100.0, 2)

    if v <= 0:
        return 0.0, False

    doc_clean = str(doc_text or "").replace(",", "")
    art_clean = article_blob.replace(",", "")

    candidates = {
        f"{v:.2f}".rstrip("0").rstrip("."),
        f"{v:.1f}".rstrip("0").rstrip("."),
        str(int(round(v))),
        str(int(v)),
    }
    lakh_val = v * 100.0
    if lakh_val >= 10:
        candidates.add(str(int(round(lakh_val))))
        candidates.add(f"{lakh_val:.2f}".rstrip("0").rstrip("."))

    in_doc = any(c in doc_clean for c in candidates if len(c) >= 1)
    in_art = any(c in art_clean for c in candidates if len(c) >= 1)
    return v, bool(in_doc and in_art)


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

    for page_no in range(1, 4):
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
                subj = str(item.get("NEWSSUB") or item.get("HEADLINE") or "").strip()
                attach = str(item.get("ATTACHMENTNAME") or "").strip()
                news_id = str(item.get("NEWSID") or "").strip()
                scrip_cd = str(item.get("SCRIP_CD") or "").strip()
                dt_str = str(item.get("NEWS_DT") or item.get("DT_TM") or "").strip()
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
                entries.append({
                    "title": f"{comp} - {subj}",
                    "link": doc_url,
                    "summary": str(item.get("MORE") or subj).strip(),
                    "published": dt_str or get_ist_now().isoformat(),
                    "scrip_code": scrip_cd,
                })
        except Exception as e:
            print(f"   ℹ️ BSE API warning (page {page_no}): {e}")
            break

    if entries:
        print(f"   ✅ BSE API loaded {len(entries)} today's corporate filings (PDF + XBRL).")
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
def classify_market_cap(mcap_cr):
    if mcap_cr is None:
        return "UNKNOWN"
    if mcap_cr >= 20000:
        return "Large Cap"
    if mcap_cr >= 5000:
        return "Mid Cap"
    if mcap_cr >= MIN_MARKET_CAP_CR:
        return "Small Cap"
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


# ================= GEMINI CALLER & PDF/ZIP/XBRL-XML/BSE-ASPX READER =================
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


def clean_json_response(raw_text):
    txt = (raw_text or "").strip()
    txt = re.sub(r"^```json\s*|\s*```$", "", txt, flags=re.I).strip()
    return txt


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
                return clean_json_response(response.text)
            except Exception as e:
                print(f"⚠️ Gemini error ({model_name}), trying next key: {e}")
                last_err = e
                time.sleep(1.5)
    raise RuntimeError(f"All Gemini keys failed: {last_err}")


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
        return ocr_scanned_pdf_with_gemini(pdf_bytes)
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
            line = f"{label}: {val_clean}"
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

        if "pdf" in ct or low_link.endswith(".pdf") or content[:4] == b"%PDF":
            return _read_pdf_bytes(content)

        stripped = content.lstrip()
        if low_link.endswith(".xml") or "xml" in ct or stripped.startswith(b"<?xml") or stripped.startswith(b"<xbrli:"):
            return _read_xbrl_xml_bytes(content)

        if "corpxbrlgen.aspx" in low_link or ".aspx" in low_link or "html" in ct or stripped[:15].lower().startswith((b"<!doctype", b"<html")):
            return _read_bse_xbrl_html_bytes(content)
    except Exception as e:
        print(f"   ⚠️ Document parse warning: {e}")
    return ""


# ================= ZERO-TOLERANCE PYTHON VALIDATORS =================
def flatten_faqs_text(faq_list):
    return " ".join(f"{f.get('q', '')} {f.get('a', '')}" for f in (faq_list or []) if isinstance(f, dict))


def flatten_outlook_text(bundle, lang_code):
    trig = bundle.get(f"outlook_triggers_{lang_code}") or []
    risk = bundle.get(f"outlook_risks_{lang_code}") or []
    return " ".join(str(x) for x in (trig + risk))


def count_english_words(html_str, faqs_en=None):
    combined = strip_html(html_str) + " " + flatten_faqs_text(faqs_en)
    return len(re.findall(r"[A-Za-z0-9]+", combined))


def script_stats(text, unicode_range):
    plain = strip_html(text)
    target_chars = len(re.findall(f"[{unicode_range}]", plain))
    latin_chars = len(re.findall(r"[A-Za-z]", plain))
    total_alpha = target_chars + latin_chars
    ratio = (target_chars / total_alpha) if total_alpha > 0 else 0.0
    return target_chars, ratio


def check_cross_script_contamination(text, expected_lang):
    """ગુજરાતીમાં હિન્દી/ઉર્દૂ, હિન્દીમાં ગુજરાતી/ઉર્દૂ કે અંગ્રેજીમાં કોઈ પણ અન્ય લિપિના અક્ષરો પકડે છે."""
    plain = strip_html(text)
    errs = []

    if ARABIC_URDU_RE.search(plain):
        sample = ARABIC_URDU_RE.findall(plain)[:6]
        errs.append(f"{expected_lang} text contains Arabic/Urdu script characters ({''.join(sample)}). Rewrite strictly in {expected_lang} script.")

    if OTHER_FOREIGN_SCRIPT_RE.search(plain):
        sample = OTHER_FOREIGN_SCRIPT_RE.findall(plain)[:6]
        errs.append(f"{expected_lang} text contains foreign script characters ({''.join(sample)}).")

    if expected_lang == "Gujarati":
        dev_hits = re.findall(r"[\u0900-\u097F]+", plain)
        if dev_hits:
            errs.append(f"Gujarati text leaked Hindi/Devanagari words: {dev_hits[:5]}. Replace with pure Gujarati script.")
    elif expected_lang == "Hindi":
        gu_hits = re.findall(r"[\u0A80-\u0AFF]+", plain)
        if gu_hits:
            errs.append(f"Hindi text leaked Gujarati words: {gu_hits[:5]}. Replace with pure Hindi Devanagari script.")
    elif expected_lang == "English":
        indic_hits = re.findall(r"[\u0900-\u0D7F]+", plain)
        if indic_hits:
            errs.append(f"English text contains non-English Indic characters: {indic_hits[:5]}.")

    return errs


def check_indic_table_localization(html_str, unicode_range, lang_label):
    """ગુજરાતી અને હિન્દીના HTML <table> ના <th> અને <td> ખરેખર તે જ ભાષામાં છે કે નહીં તેની કડક તપાસ."""
    errs = []
    tables = re.findall(r"<table\b.*?</table>", str(html_str or ""), flags=re.I | re.S)
    if not tables:
        return [f"{lang_label} is missing the structured HTML <table> of verified order details."]

    for t_idx, tbl in enumerate(tables, 1):
        ths = re.findall(r"<th\b[^>]*>(.*?)</th>", tbl, flags=re.I | re.S)
        tds = re.findall(r"<td\b[^>]*>(.*?)</td>", tbl, flags=re.I | re.S)
        th_text = " ".join(strip_html(x) for x in ths)
        td_text = " ".join(strip_html(x) for x in tds)

        th_c, th_r = script_stats(th_text, unicode_range)
        if th_c < 4 or th_r < 0.50:
            errs.append(f"{lang_label} table #{t_idx} headers (<th>) are NOT translated into {lang_label}: '{th_text}'.")

        td_c, td_r = script_stats(td_text, unicode_range)
        if td_c < 25 or td_r < 0.40:
            errs.append(f"{lang_label} table #{t_idx} cells (<td>) leaked into English (native_ratio={td_r:.2f}). Translate ALL labels and descriptions into {lang_label}.")
    return errs


def detect_leaked_english_words(text, allowed_entity_words):
    """ગુજરાતી/હિન્દી લખાણમાં ભૂલથી રહી ગયેલા રોજિંદા અંગ્રેજી શબ્દો કે શહેરોના નામો પકડે છે."""
    plain = strip_html(text)
    found = []
    for w in re.findall(r"\b[A-Za-z]{4,}\b", plain):
        wl = w.lower()
        if wl in allowed_entity_words:
            continue
        if wl in LEAKED_ENGLISH_IN_INDIC_WORDS and wl not in found:
            found.append(w)
    return found


def check_unverified_headquarters(en_html, gu_html, hi_html, source_text):
    """ફાઈલિંગમાં રજિસ્ટર્ડ/હેડ ઓફિસનો ઉલ્લેખ ન હોય તો અંદાજથી લખાયેલું હેડક્વાર્ટર પકડે છે."""
    errs = []
    src_low = str(source_text or "").lower()
    has_office_in_src = bool(re.search(r"\b(registered\s+office|head\s+office|corporate\s+office|headquarter)", src_low))

    en_plain = strip_html(en_html)
    hq_en = re.search(r"\b([A-Za-z]+)-headquartered\b|\bheadquartered\s+in\s+([A-Za-z\s]{3,25})|\b([A-Za-z]+)-based\s+(?:company|firm|player|builder|contractor|developer)", en_plain, flags=re.I)
    if hq_en and not has_office_in_src:
        errs.append(f"Unverified headquarters claim '{hq_en.group(0)}' in english_html (official filing does not state company headquarters). Remove it completely — NEVER guess company HQ from project location.")

    gu_plain = strip_html(gu_html)
    hq_gu = re.search(r"(મુંબઈ|દિલ્હી|અમદાવાદ|પુણે|બેંગલુરુ|ચેન્નાઈ|હૈદરાબાદ|કોલકાતા)\s+સ્થિત\s+(?:આ\s+)?(?:સ્મોલ-કેપ|મિડ-કેપ|લાર્જ-કેપ|કંપની|બાંધકામ|કન્સ્ટ્રક્શન)", gu_plain)
    if hq_gu and not has_office_in_src:
        errs.append(f"Unverified headquarters claim '{hq_gu.group(0)}' in gujarati_html. Remove it unless explicitly printed in the filing.")

    hi_plain = strip_html(hi_html)
    hq_hi = re.search(r"(मुंबई|दिल्ली|अहमदाबाद|पुणे|बेंगलुरु|चेन्नई|हैदराबाद|कोलकाता)\s+स्थित\s+(?:इस\s+|यह\s+)?(?:स्मॉल-कैप|मिड-कैप|लार्ज-कैप|कंपनी|निर्माण|कंस्ट्रक्शन)", hi_plain)
    if hq_hi and not has_office_in_src:
        errs.append(f"Unverified headquarters claim '{hq_hi.group(0)}' in hindi_html. Remove it unless explicitly printed in the filing.")

    return errs


def find_copyright_overlaps(source_text, article_html, ngram_size=15):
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


def run_hard_python_gate(bundle, source_text):
    failures = []

    faqs_en = bundle.get("faqs_en") or bundle.get("faqs_schema") or []
    faqs_gu = bundle.get("faqs_gu") or []
    faqs_hi = bundle.get("faqs_hi") or []

    entity_blob = " ".join([
        str(bundle.get("company_name", "")),
        str(bundle.get("short_company_name", "")),
        str(bundle.get("client_name", "")),
    ])
    allowed_entity_words = {w.lower() for w in re.findall(r"[A-Za-z]{3,}", entity_blob)}

    # 1. Meta Description સખત તપાસ
    raw_meta = " ".join(str(bundle.get("meta_description") or "").split()).strip()
    if len(raw_meta) < 110 or len(raw_meta) > 155:
        failures.append(
            f"meta_description length ({len(raw_meta)}) must be a COMPLETE sentence between 115 and 152 characters (never cut off mid-thought)."
        )
    elif raw_meta[-1] not in ".!?":
        failures.append("meta_description must end with a complete period ('.').")
    else:
        last_word = re.sub(r"[^a-z]", "", raw_meta.split()[-1].lower())
        if last_word in {"for", "of", "the", "to", "in", "on", "at", "by", "from", "with", "and", "or", "worth"}:
            failures.append(f"meta_description ends abruptly ('...{raw_meta[-25:]}'). Rewrite as a complete sentence under 150 chars.")

    # 2. ગુજરાતી સખત તપાસ
    gu_imp_c, gu_imp_r = script_stats(bundle.get("impact_gu", ""), r"\u0A80-\u0AFF")
    if gu_imp_c < 20 or gu_imp_r < 0.45:
        failures.append(f"impact_gu must be in natural Gujarati script (gu_chars={gu_imp_c}, ratio={gu_imp_r:.2f}).")

    qs_gu = bundle.get("quick_story_gu", [])
    if len(qs_gu) < 4:
        failures.append("quick_story_gu must have 4-5 Gujarati bullet points.")
    for idx, pt in enumerate(qs_gu, 1):
        c, r = script_stats(pt, r"\u0A80-\u0AFF")
        if c < 14 or r < 0.35:
            failures.append(f"quick_story_gu bullet #{idx} leaked into English.")

    gu_html = bundle.get("gujarati_html", "")
    gu_all_text = " ".join([
        gu_html, str(bundle.get("impact_gu", "")), " ".join(qs_gu),
        flatten_faqs_text(faqs_gu), flatten_outlook_text(bundle, "gu"),
    ])
    failures.extend(check_cross_script_contamination(gu_all_text, "Gujarati"))

    gu_body_c, gu_body_r = script_stats(gu_html + " " + flatten_faqs_text(faqs_gu), r"\u0A80-\u0AFF")
    if gu_body_c < 900 or gu_body_r < 0.55:
        failures.append(f"gujarati_html too short or contains too much English (gu_chars={gu_body_c}, ratio={gu_body_r:.2f}).")
    failures.extend(check_indic_table_localization(gu_html, r"\u0A80-\u0AFF", "Gujarati"))

    for idx, h2_txt in enumerate(re.findall(r"<h2[^>]*>(.*?)</h2>", gu_html, flags=re.I | re.S), 1):
        c, r = script_stats(h2_txt, r"\u0A80-\u0AFF")
        if c < 6 or r < 0.40:
            failures.append(f"gujarati_html <h2> #{idx} must be in Gujarati script.")
        if any(tpl in strip_html(h2_txt).lower() for tpl in BANNED_TEMPLATE_HEADINGS):
            failures.append(f"gujarati_html <h2> #{idx} uses a robotic/template heading.")

    leaked_gu = detect_leaked_english_words(gu_all_text, allowed_entity_words)
    if leaked_gu:
        failures.append(f"Gujarati section has untranslated English words/city names: {leaked_gu[:6]}. Write them in natural Gujarati script.")

    if len(faqs_gu) < 3:
        failures.append("faqs_gu must contain 3 Gujarati FAQ items.")
    else:
        for idx, fq in enumerate(faqs_gu, 1):
            c, r = script_stats(fq.get("q", "") + " " + fq.get("a", ""), r"\u0A80-\u0AFF")
            if c < 18 or r < 0.45:
                failures.append(f"faqs_gu item #{idx} must be fully in Gujarati script.")

    # 3. હિન્દી સખત તપાસ
    hi_imp_c, hi_imp_r = script_stats(bundle.get("impact_hi", ""), r"\u0900-\u097F")
    if hi_imp_c < 20 or hi_imp_r < 0.45:
        failures.append(f"impact_hi must be in natural Hindi Devanagari script (hi_chars={hi_imp_c}, ratio={hi_imp_r:.2f}).")

    qs_hi = bundle.get("quick_story_hi", [])
    if len(qs_hi) < 4:
        failures.append("quick_story_hi must have 4-5 Hindi bullet points.")
    for idx, pt in enumerate(qs_hi, 1):
        c, r = script_stats(pt, r"\u0900-\u097F")
        if c < 14 or r < 0.35:
            failures.append(f"quick_story_hi bullet #{idx} leaked into English.")

    hi_html = bundle.get("hindi_html", "")
    hi_all_text = " ".join([
        hi_html, str(bundle.get("impact_hi", "")), " ".join(qs_hi),
        flatten_faqs_text(faqs_hi), flatten_outlook_text(bundle, "hi"),
    ])
    failures.extend(check_cross_script_contamination(hi_all_text, "Hindi"))

    if re.search(r"नजर\s+रखेंगे[^।.]{0,120}नजर\s+रखेंगे", strip_html(hi_html)):
        failures.append("hindi_html has a broken sentence repeating 'नजर रखेंगे' twice in the same sentence. Rewrite cleanly.")

    hi_body_c, hi_body_r = script_stats(hi_html + " " + flatten_faqs_text(faqs_hi), r"\u0900-\u097F")
    if hi_body_c < 900 or hi_body_r < 0.55:
        failures.append(f"hindi_html too short or contains too much English (hi_chars={hi_body_c}, ratio={hi_body_r:.2f}).")
    failures.extend(check_indic_table_localization(hi_html, r"\u0900-\u097F", "Hindi"))

    for idx, h2_txt in enumerate(re.findall(r"<h2[^>]*>(.*?)</h2>", hi_html, flags=re.I | re.S), 1):
        c, r = script_stats(h2_txt, r"\u0900-\u097F")
        if c < 6 or r < 0.40:
            failures.append(f"hindi_html <h2> #{idx} must be in Hindi Devanagari script.")
        if any(tpl in strip_html(h2_txt).lower() for tpl in BANNED_TEMPLATE_HEADINGS):
            failures.append(f"hindi_html <h2> #{idx} uses a robotic/grammatically broken heading.")

    leaked_hi = detect_leaked_english_words(hi_all_text, allowed_entity_words)
    if leaked_hi:
        failures.append(f"Hindi section has untranslated English words/city names: {leaked_hi[:6]}. Write them in natural Hindi Devanagari script.")

    if len(faqs_hi) < 3:
        failures.append("faqs_hi must contain 3 Hindi FAQ items.")
    else:
        for idx, fq in enumerate(faqs_hi, 1):
            c, r = script_stats(fq.get("q", "") + " " + fq.get("a", ""), r"\u0900-\u097F")
            if c < 18 or r < 0.45:
                failures.append(f"faqs_hi item #{idx} must be fully in Hindi Devanagari script.")

    # 4. અંગ્રેજી, યુનિક હેડિંગ અને હ્યુમન રીડેબિલિટી તપાસ
    en_html = bundle.get("english_html", "")
    en_all_text = " ".join([
        en_html, str(bundle.get("impact_en", "")), flatten_faqs_text(faqs_en), flatten_outlook_text(bundle, "en"),
    ])
    failures.extend(check_cross_script_contamination(en_all_text, "English"))

    en_words = count_english_words(en_html, faqs_en)
    if en_words < MIN_ENGLISH_WORDS:
        failures.append(
            f"English article + FAQs is {en_words} words; add concrete, non-repetitive contract/financial context to reach 480-590 words (minimum {MIN_ENGLISH_WORDS})."
        )
    if len(faqs_en) < 3:
        failures.append("faqs_en must contain 3 factual English FAQ items.")

    en_h2s = re.findall(r"<h2[^>]*>(.*?)</h2>", en_html, flags=re.I | re.S)
    if len(en_h2s) < 2:
        failures.append("english_html must have at least 2 unique, story-specific <h2> headings for SEO readability.")
    for h2_txt in en_h2s:
        h2_low = strip_html(h2_txt).lower()
        if any(tpl in h2_low for tpl in BANNED_TEMPLATE_HEADINGS):
            failures.append(f"Generic/AI template H2 heading detected ('{strip_html(h2_txt)}'). Write a fresh, human news H2 naming the company/project.")

    # મોબાઈલ ડિસ્કવર રીડેબિલિટી: કોઈ એક અંગ્રેજી પેરેગ્રાફ 95 શબ્દોથી લાંબો ન હોવો જોઈએ
    en_paras_raw = [strip_html(p) for p in re.findall(r"<p[^>]*>(.*?)</p>", en_html, flags=re.I | re.S)]
    long_paras = [idx for idx, p in enumerate(en_paras_raw, 1) if len(p.split()) > 95]
    if long_paras:
        failures.append(f"english_html paragraph(s) {long_paras} exceed 95 words. Split long blocks into crisp 2-3 sentence newsroom paragraphs for mobile Google Discover readers.")

    # લેખની શરૂઆત સીધી <p> થી જ થવી જોઈએ (H1 પછી તરત ડુપ્લિકેટ H2 બ્લોક)
    for field in ["gujarati_html", "hindi_html", "english_html"]:
        val = str(bundle.get(field, "")).strip()
        if re.match(r"^<h[1-3]\b", val, flags=re.I):
            failures.append(f"{field} starts directly with a heading tag instead of the opening news lead <p>. Remove the leading heading (page already has <h1>).")
        if "**" in val or "##" in val or "|---" in val:
            failures.append(f"{field} contains raw markdown (** or ##). Use clean HTML tags only.")
        if "<table" not in val.lower():
            failures.append(f"{field} is missing the structured HTML <table> of verified order details.")

    # 5. અંદાજથી લખાયેલું હેડક્વાર્ટર બ્લોક કરો
    failures.extend(check_unverified_headquarters(en_html, gu_html, hi_html, source_text))

    # 6. ત્રણેય ભાષામાં ઓર્ડર વેલ્યુની એકરૂપતા
    try:
        ov_num = float(bundle.get("order_value_cr") or 0)
    except Exception:
        ov_num = 0.0
    if ov_num > 0:
        num_tokens = {f"{ov_num:.2f}".rstrip("0").rstrip("."), f"{ov_num:.1f}".rstrip("0").rstrip("."), str(int(round(ov_num)))}
        for lang_k, body_txt in [("english_html", en_html), ("gujarati_html", gu_html), ("hindi_html", hi_html)]:
            plain_no_comma = strip_html(body_txt).replace(",", "")
            if not any(tok in plain_no_comma for tok in num_tokens):
                failures.append(f"Order value ({ov_num} Cr) missing or mismatched inside {lang_k}.")

    # 7. ફાઇનાન્શિયલ સ્નેપશોટ / 52-Week રિપીટેશન ચેક
    en_plain_low = strip_html(en_html).lower()
    en_paras = [p.lower() for p in en_paras_raw]
    if any(re.search(r"\b52[\s-]*week\b|\b52w\b", p) for p in en_paras):
        failures.append("english_html repeats 52-week high/low stock price inside prose paragraphs (already shown in Financial Snapshot & Price Zone box). Remove 52-week range from prose.")
    fin_metric_paras = sum(
        1 for p in en_paras
        if re.search(r"\b(return on equity|roe)\b", p) and re.search(r"\b(return on capital employed|roce|p/e|price-to-earnings)\b", p)
    )
    if fin_metric_paras >= 2:
        failures.append("english_html repeats financial snapshot metrics (ROE/ROCE/P/E) in multiple paragraphs. Mention balance-sheet context concisely at most once.")

    # 8. SEBI, ટાઈપો, XBRL (False), શાબ્દિક અનુવાદ & AI-Cliché તપાસ
    combined_low = " ".join([
        en_plain_low, strip_html(gu_html).lower(), strip_html(hi_html).lower(),
        flatten_faqs_text(faqs_en).lower(), flatten_faqs_text(faqs_gu).lower(), flatten_faqs_text(faqs_hi).lower(),
        flatten_outlook_text(bundle, "en").lower(), flatten_outlook_text(bundle, "gu").lower(), flatten_outlook_text(bundle, "hi").lower(),
    ])
    found_cliches = [p for p in BANNED_AI_PHRASES if p in combined_low]
    if found_cliches:
        failures.append(f"Banned AI/SEBI-unsafe/literal-translation phrases detected: {found_cliches}. Rewrite naturally like a human financial reporter.")

    overlaps = find_copyright_overlaps(source_text, en_html, ngram_size=15)
    if overlaps:
        failures.append(f"Copyright overlap (15+ words matched source): {overlaps[:3]}.")

    # 9. SEO ટાઈટલ તપાસ (ગૂગલ ન્યૂઝ & ડિસ્કવર CTR)
    short_comp = str(bundle.get("short_company_name", "")).strip()
    if len(short_comp) > 26:
        bundle["short_company_name"] = short_comp[:24].strip()

    seo_title = str(bundle.get("seo_title_en", "")).strip()
    if len(seo_title) < 38 or len(seo_title) > 78:
        failures.append(f"seo_title_en length ({len(seo_title)}) must be between 40 and 76 characters for Google Discover/News #1 CTR.")
    if not TITLE_ORDER_CHECK_PATTERN.search(seo_title):
        failures.append("seo_title_en must clearly include an order word (Order, Contract, LoA, L1, Project, or Deal).")

    # 10. Outlook Triggers & Risks ચેક
    for lc in ("en", "gu", "hi"):
        if len(bundle.get(f"outlook_triggers_{lc}") or []) < 2 or len(bundle.get(f"outlook_risks_{lc}") or []) < 2:
            failures.append(f"outlook_triggers_{lc} and outlook_risks_{lc} must each contain 2 crisp factual points.")

    python_score = 100 if not failures else max(0, 100 - (len(failures) * 15))
    return python_score, failures


def run_final_pre_publish_html_gate(post_html, seo_title, meta_desc):
    """પબ્લિશ થતા પહેલાં ફાઈનલ બનેલા HTML ની અંતિમ તપાસ — એક પણ ભૂલ હોય તો પોસ્ટ રોકી દેશે."""
    errors = []

    if "'Inter'" not in post_html:
        errors.append("Missing 'Inter' font-family inside <article> tag.")

    if re.search(r"<table\b[^>]*(?:border|cellpadding|cellspacing)=", post_html, flags=re.I):
        errors.append("Legacy HTML attributes (border/cellpadding/cellspacing) found on <table> tag.")

    if re.search(r"\b[1234]મો\b", post_html):
        errors.append("Broken Gujarati ordinal (1મો/2મો/3મો/4મો) found in final HTML.")
    if re.search(r"\b[12346]वां\b", post_html):
        errors.append("Broken Hindi ordinal (1वां/2वां/3वां/4वां/6वां) found in final HTML.")

    if ARABIC_URDU_RE.search(post_html):
        errors.append("Arabic/Urdu characters leaked into final HTML.")

    for bad_tok in [
        "पॉड ऐश", "पॉड एश", "formal ઘોષણા", "થયેલું વ્યવહાર", "बाजार आदेश",
        "(False)", "(True)", "(ખોટું)", "(સાચું)", "જીવવામાં આવેલા",
        "કરવાનો સમયમર્યાદા", "કરવાનો સમયપત્રક", "तार्किक चुनौती",
        "बाजार के जानकारों का कहना है", "બૌર્સીસ", "વિંડોઝમાં", "રિયલૅઝેશન",
        "ई-नीलामी वास्तुकला", "अनुसूचित इवेंट्स", "परिचालन दृश्यता",
        "ઓપરેશનલ દ્રશ્યતા", "આદેશનો અમલ",
    ]:
        if bad_tok.lower() in post_html.lower():
            errors.append(f"Forbidden typo/artifact '{bad_tok}' leaked into final HTML.")

    gu_pane = re.search(r'data-lang="gu".*?data-lang="hi"', post_html, flags=re.S)
    hi_pane = re.search(r'data-lang="hi".*?<hr ', post_html, flags=re.S)
    if gu_pane:
        gu_block = gu_pane.group(0)
        if re.search(r"<th[^>]*>\s*(Parameter|Details)\s*</th>", gu_block, flags=re.I):
            errors.append("Untranslated English table header found inside Gujarati pane.")
        if re.search(r"[\u0900-\u097F]", strip_html(gu_block)):
            errors.append("Hindi/Devanagari characters leaked inside Gujarati pane.")
    if hi_pane:
        hi_block = hi_pane.group(0)
        if re.search(r"<th[^>]*>\s*(Parameter|Details)\s*</th>", hi_block, flags=re.I):
            errors.append("Untranslated English table header found inside Hindi pane.")
        if re.search(r"[\u0A80-\u0AFF]", strip_html(hi_block)):
            errors.append("Gujarati characters leaked inside Hindi pane.")

    ld_blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', post_html, flags=re.S)
    if len(ld_blocks) < 2:
        errors.append("Missing NewsArticle or FAQPage JSON-LD schema.")
    for idx, blk in enumerate(ld_blocks, 1):
        try:
            json.loads(blk)
        except Exception as je:
            errors.append(f"Invalid JSON-LD block #{idx}: {je}")

    if len(meta_desc) < 100 or len(meta_desc) > 158:
        errors.append(f"Final meta_desc length invalid ({len(meta_desc)} chars).")
    if len(seo_title) < 35 or len(seo_title) > 85:
        errors.append(f"Final seo_title length invalid ({len(seo_title)} chars).")

    if errors:
        raise ValueError("FINAL PRE-PUBLISH HTML GATE BLOCKED POST -> " + " | ".join(errors))


# ================= STRICT ORDER-ONLY PRE-SCREENING GATE =================
def pre_screen_order_filing(source, title, summary, doc_text, screener_info):
    prompt = f"""
You are the Strict Order-Desk Managing Editor of a Google News approved Indian financial newspaper.
This bot publishes ONLY genuine, substantive NEW BUSINESS ORDER / WORK ORDER / PURCHASE ORDER / EPC CONTRACT / LoA / L1 BIDDER WINS received by Large Cap, Mid Cap, or Small Cap Indian listed companies (Market Cap >= ₹500 Crore ONLY).

SOURCE: {source}
TITLE: {title}
SUMMARY: {summary}
SCREENER MARKET CAP DATA: {json.dumps(screener_info)}
OFFICIAL FILING DOCUMENT EXCERPT:
{doc_text[:4000] if doc_text else "No document text extracted"}

STRICT ELIGIBILITY RULES (REJECT EVERYTHING ELSE):
1. ACCEPT ONLY IF: The filing discloses a NEW business order, work order, purchase order, supply contract, EPC/O&M contract, Letter of Award (LoA), Letter of Intent (LoI), or L1 bidder selection WON/RECEIVED by the company (or its subsidiary/JV) from a client/customer/government body.
2. CONCRETE DETAILS REQUIRED (ANTI-THIN-CONTENT RULE): REJECT if BOTH the Order Value AND the Awarding Client / Project Scope are missing or "Not Disclosed". At least a concrete Order Value (e.g., ₹25 Cr / USD 5 Mn) OR a clearly named Client + specific Project Scope MUST be present in the document!
3. SMALL CAP FLOOR (>= ₹500 CRORE ONLY): Strictly REJECT Micro Cap (< ₹500 Cr Market Cap) and SME/Emerge companies. Accept Large Cap (>= ₹20,000 Cr), Mid Cap (₹5,000-19,999 Cr), and Small Cap (₹500-4,999 Cr) ONLY.
4. REJECT NON-BUSINESS "ORDERS": Strictly reject GST/Income Tax/Customs demand or assessment orders, Court/High Court/Supreme Court/NCLT/NCLAT/SAT/CCI/SEBI orders, penalties, fines, show cause notices, arbitration orders, or merger/demerger sanction orders.
5. REJECT ALL OTHER CORPORATE NEWS: Strictly reject quarterly results, dividends, bonus, splits, buybacks, insider trades, promoter stake sales/pledges, board meetings, fund-raising, acquisitions, non-binding MoUs without contract award, order cancellations/terminations, or derivative contract circulars.

Return ONLY valid JSON:
{{
  "is_order_win": true or false,
  "has_concrete_details": true or false,
  "reject_reason": "Clear short reason if false, else empty",
  "company_name": "Official English Company Name",
  "short_company_name": "Clean short display name for thumbnail, max 20 chars",
  "cap_category": "Large Cap or Mid Cap or Small Cap or Micro Cap",
  "order_value_short": "Exact numeric value e.g. Rs 472 Cr or USD 25 Mn, or Undisclosed",
  "client_name_short": "Client name if disclosed, else Undisclosed",
  "execution_timeline_short": "Exact duration e.g. 18 Months or By FY28, else -"
}}
"""
    raw = call_gemini_json(prompt, temperature=0.1, models=SCREEN_MODELS)
    return json.loads(raw)


# ================= CLEAN EDITORIAL THUMBNAIL ENGINE =================
def load_author_image():
    for fname in AUTHOR_IMG_CANDIDATES:
        if os.path.exists(fname):
            return Image.open(fname)
    return None


def remove_white_bg(img):
    img = img.convert("RGBA")
    data = np.array(img)
    r, g, b = data[:, :, 0], data[:, :, 1], data[:, :, 2]
    data[(r > 235) & (g > 235) & (b > 235), 3] = 0
    return Image.fromarray(data)


def add_sticker_outline(img, border_size=6, border_color=(255, 255, 255, 255)):
    alpha = img.split()[3]
    dilated = alpha.filter(ImageFilter.MaxFilter(border_size * 2 + 1))
    outline = Image.new("RGBA", img.size, border_color)
    outline.putalpha(dilated)
    return Image.alpha_composite(outline, img)


def load_font(size):
    for p in [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "arialbd.ttf",
    ]:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def wrap_lines_to_pixel_width(draw, text, font, max_width):
    words = text.split()
    lines, cur = [], ""
    for w in words:
        test = f"{cur} {w}".strip()
        bbox = draw.textbbox((0, 0), test, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def fit_single_or_two_line_title(draw, text, max_width, start_size=50, min_size=30, max_lines=2):
    for sz in range(start_size, min_size - 1, -2):
        fnt = load_font(sz)
        lines = wrap_lines_to_pixel_width(draw, text, fnt, max_width)
        if len(lines) <= max_lines and all((draw.textbbox((0, 0), l, font=fnt)[2] - draw.textbbox((0, 0), l, font=fnt)[0]) <= max_width for l in lines):
            return fnt, lines
    fnt = load_font(min_size)
    return fnt, wrap_lines_to_pixel_width(draw, text, fnt, max_width)[:max_lines]


def create_local_thumbnail(short_company_name, headline_short, cap_category, source_name, file_hash):
    W, H = 1280, 720
    base = Image.new("RGBA", (W, H), (245, 247, 250, 255))
    draw = ImageDraw.Draw(base)

    badge_text = "ORDER WIN"
    accent, glow = (15, 118, 110, 255), (20, 184, 166, 55)

    draw.ellipse([700, 60, 1250, 610], fill=glow)

    CARD_L, CARD_T, CARD_R, CARD_B = 42, 42, 682, 678
    TEXT_X = 78
    MAX_TEXT_W = (CARD_R - 36) - TEXT_X

    draw.rounded_rectangle([CARD_L, CARD_T, CARD_R, CARD_B], radius=28, fill=(255, 255, 255, 252), outline=accent, width=5)

    font_pill = load_font(24)
    top_tag = f"{cap_category.upper()}  •  {source_name.split()[0].upper()}"
    tb1 = draw.textbbox((0, 0), top_tag, font=font_pill)
    pill_w = min(MAX_TEXT_W, (tb1[2] - tb1[0]) + 44)
    draw.rounded_rectangle([TEXT_X, 78, TEXT_X + pill_w, 126], radius=12, fill=(15, 23, 42, 255))
    draw.text((TEXT_X + 22, 89), top_tag, fill=(255, 255, 255, 255), font=font_pill)

    font_badge = load_font(26)
    tb2 = draw.textbbox((0, 0), badge_text, font=font_badge)
    badge_w = min(MAX_TEXT_W, (tb2[2] - tb2[0]) + 48)
    draw.rounded_rectangle([TEXT_X, 146, TEXT_X + badge_w, 200], radius=12, fill=accent)
    draw.text((TEXT_X + 24, 159), badge_text, fill=(255, 255, 255, 255), font=font_badge)

    clean_comp = " ".join(re.sub(r"[^\x20-\x7E&]", "", short_company_name).split()).upper()
    font_comp, comp_lines = fit_single_or_two_line_title(draw, clean_comp, MAX_TEXT_W, start_size=52, min_size=32, max_lines=2)
    y_cur = 232
    for cl in comp_lines:
        draw.text((TEXT_X, y_cur), cl, fill=(15, 23, 42, 255), font=font_comp)
        cb = draw.textbbox((0, 0), cl, font=font_comp)
        y_cur += (cb[3] - cb[1]) + 14

    y_cur += 10
    draw.rectangle([TEXT_X, y_cur, TEXT_X + 120, y_cur + 6], fill=accent)
    y_cur += 26

    clean_hl = " ".join(re.sub(r"[^\x20-\x7E₹%+.-]", "", headline_short).split())
    font_hl, hl_lines = fit_single_or_two_line_title(draw, clean_hl, MAX_TEXT_W, start_size=38, min_size=26, max_lines=3)
    for hl in hl_lines:
        draw.text((TEXT_X, y_cur), hl, fill=(51, 65, 85, 255), font=font_hl)
        hb = draw.textbbox((0, 0), hl, font=font_hl)
        y_cur += (hb[3] - hb[1]) + 16

    font_meta = load_font(22)
    date_str = get_ist_now().strftime("%d %b %Y").upper()
    draw.text((TEXT_X, CARD_B - 62), f"ORDER TRACKER DESK   •   {date_str}", fill=(100, 116, 139, 255), font=font_meta)

    draw.rounded_rectangle([715, 610, 1238, 678], radius=20, fill=(15, 23, 42, 255))
    font_brand = load_font(30)
    bb = draw.textbbox((0, 0), "MARKET MUNAFA", font=font_brand)
    draw.text((715 + (523 - (bb[2] - bb[0])) // 2, 628), "MARKET MUNAFA", fill=(255, 255, 255, 255), font=font_brand)

    author = load_author_image()
    if author is not None:
        author = remove_white_bg(author)
        bbox = author.getbbox()
        if bbox:
            author = author.crop(bbox)
        author.thumbnail((510, 520), Image.Resampling.LANCZOS)
        author = add_sticker_outline(author, border_size=6)
        shadow = Image.new("RGBA", author.size, (0, 0, 0, 80))
        shadow.putalpha(author.split()[3])
        shadow = shadow.filter(ImageFilter.GaussianBlur(10))
        pos_x = 715 + (523 - author.width) // 2
        pos_y = 612 - author.height
        base.paste(shadow, (pos_x + 8, pos_y + 8), shadow)
        base.paste(author, (pos_x, pos_y), author)

    out_path = os.path.join(THUMBNAIL_DIR, f"thumb_{file_hash}.jpg")
    base.convert("RGB").save(out_path, "JPEG", quality=90, optimize=True)
    return out_path


# ================= HUMAN-FIRST & GOOGLE #1 SEO MULTILINGUAL PIPELINE =================
def wrap_tables_for_mobile(html_str):
    """જૂના border/cellpadding/style એટ્રિબ્યુટ્સ સાફ કરીને મોબાઈલ-ફ્રેન્ડલી ટેબલ રેપર લગાવે છે."""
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
    prompt = f"""
You are a veteran Mumbai business journalist writing fast, sharp, 100% HUMAN corporate news for Mint / Economic Times / Moneycontrol.
Your goal: Zero AI feel, strict AdSense/E-E-A-T quality, and #1 ranking on Google Search, Google News, and Google Discover.

{filing_context}

ASSIGNED NEWSROOM ANGLE FOR THIS SPECIFIC STORY (FOLLOW THIS SO EVERY ARTICLE FEELS FRESH):
{editorial_angle}

HOW REAL HUMAN BUSINESS JOURNALISTS WRITE (ZERO AI SIGNATURE):
- START `english_html` DIRECTLY WITH `<p>...</p>` (the opening news lead). NEVER start with an `<h2>` heading!
- Write short, punchy paragraphs (2 to 3 sentences, ALWAYS under 80 words per `<p>`). Mobile Google Discover readers scan fast.
- Lead with concrete facts in plain active voice: Company name, exact ₹ value, client name, and exact work scope in the first 50 words.
- Use simple everyday business verbs ("won", "secured", "signed", "will handle", "covers") instead of stiff AI verbs ("bolsters", "reinforces", "underscores", "entails", "navigates").
- STRICTLY BANNED AI-TELL PHRASES: NEVER write "market participants tracking the counter", "stakeholders and market participants will monitor", "prominent small-cap corporate entity", "robust balance-sheet footing", "steady operational visibility", "predictable service fee inflows", "transparent regulatory disclosures", "capital-intensive sector", "remains to be seen", "testament to", "paving the way", "game-changer", "delve into", "in conclusion".
- NEVER wrap up with a generic filler closing paragraph ("With clear timelines, the company continues to secure consistent business..."). End on a concrete, story-specific operational detail or milestone.
- ZERO-GUESSING INTEGRITY:
  - NEVER guess company headquarters/city (do NOT write "Mumbai-headquartered" or "Delhi-based") unless explicitly printed in the filing.
  - NEVER invent analyst quotes, timestamps, or stock-price reactions.
  - If Debt-to-Equity > 0 (e.g., 0.03), say "low debt" or "nearly debt-free" — NEVER "zero debt".
  - Follow Indian comma style if quoting exact rupees (`₹2,51,84,36,541`), otherwise prefer clean crore/lakh format (`₹251.84 crore`).

CRITICAL TABLE RULE:
- Include ONE plain 2-COLUMN HTML `<table>` (`Parameter` | `Details`) with NO inline attributes (`<table>` only — NO `border`, `cellpadding`, `style`). Cover exact verified details:
  1. Order / Contract Value
  2. Awarding Entity / Client
  3. Order Nature (Domestic / International)
  4. Scope of Work / Project Details
  5. Execution Timeline / Period
  6. Related-Party Transaction Disclosure (Write clean `No (Arm's length; no promoter interest)` or `Yes` — NEVER `No (False)`!)
- Put ONLY `-` if a detail is genuinely undisclosed. NEVER mention RSS, PDF, or automated feeds.

GOOGLE NEWS #1 SEO & SEBI RULES:
1. NO REPETITION WITH PAGE WIDGETS: A Financial Snapshot table and a 52-Week Price Zone box are shown below the article. NEVER write the 52-week high/low range or recite all ratios in prose — weave at most 1 brief, relevant balance-sheet or order-to-MCap observation naturally.
2. STRICT SEBI COMPLIANCE: ZERO price targets, ZERO stock-price predictions, ZERO Buy/Sell/Hold advice.
3. CRISP DEPTH (470 to 590 WORDS in `english_html`, EXCLUDING FAQs): Every sentence must carry real information — zero MBA-textbook padding. Use 2 or 3 fresh, story-specific `<h2>` headings (NEVER generic headings like "Business Model and Market Standing" or "Contract Specifications and Statutory Disclosures").
4. HIGH-CTR GOOGLE DISCOVER TITLE: 48-72 chars, company name first, exact ₹ value, client/project hook, strictly factual (zero clickbait).
5. COMPLETE META DESCRIPTION: 120-148 char complete English sentence ending with a period.
6. Put 3 crisp, high-search-intent FAQs strictly in `faqs_en` (NOT inside `english_html`).
7. Always write "a Rs 472 crore order" or "a ₹472 crore order" — NEVER "an Rs".
8. CLEAN HTML ONLY (`<h2>`, `<p>`, `<table>`, `<thead>`, `<tbody>`, `<tr>`, `<th>`, `<td>`, `<ul>`, `<li>`, `<strong>`). Zero markdown.
9. STRUCTURED TRACKER FIELDS: Exact verified `order_value_cr` (float in INR Crore, `0` if undisclosed), `client_name`, `execution_timeline`, and `order_nature` (`Domestic` or `International`).

Return ONLY valid JSON:
{{
  "seo_title_en": "Sharp factual Google Discover/News headline (48-72 chars) starting with company name + exact ₹ value + client/project",
  "meta_description": "Complete 120-148 char sentence with company name, order value, client & work scope, ending cleanly with a period.",
  "company_name": "{company_name}",
  "short_company_name": "{short_company_name}",
  "order_value_cr": 0.0,
  "client_name": "Exact client name or -",
  "execution_timeline": "Exact duration e.g. 18 Months or -",
  "order_nature": "Domestic or International",
  "thumb_headline": "Short crisp 4-6 word factual English headline with order value for thumbnail",
  "tags": ["Market News", "Order Win", "{cap_category}", "{short_company_name}", "NSE", "BSE"],
  "impact_en": "1 crisp, plain-English newsroom sentence summarizing value, client, and work scope.",
  "quick_story_en": ["Fact-rich crisp bullet 1", "Bullet 2", "Bullet 3", "Bullet 4"],
  "outlook_triggers_en": ["SEBI-safe business/revenue visibility trigger 1", "Operational/sector trigger 2"],
  "outlook_risks_en": ["Key execution/margin/working-capital risk 1", "Client/timeline checkpoint 2"],
  "english_html": "<p>Crisp 2-3 sentence opening lead...</p><p>...</p><h2>Story-Specific Human Heading</h2>...(470-590 words, NO leading H2, NO FAQs).",
  "faqs_en": [
    {{"q": "What is the exact value of the new order won by {short_company_name}?", "a": "Direct 2-sentence factual answer."}},
    {{"q": "Who awarded the contract to {short_company_name} and what is the scope of work?", "a": "Direct 2-sentence factual answer."}},
    {{"q": "What is the execution period and related-party status of this order?", "a": "Direct 2-sentence factual answer."}}
  ]
}}
"""
    raw = call_gemini_json(prompt, temperature=0.4, models=WRITE_MODELS)
    return clean_grammar_typos(json.loads(raw), lang_hint="en")


def step2_write_native_language(en_data, target_lang_name, lang_code, company_name, short_company_name):
    if lang_code == "gu":
        style_ref = "Divya Bhaskar Business / Gujarat Samachar Business"
        lang_rules = (
            "- PURE GUJARATI SCRIPT ONLY: NEVER mix even ONE Hindi/Devanagari character (`कि`) or ONE Arabic/Urdu character (`مال`) inside Gujarati text!\n"
            "- START `gujarati_html` DIRECTLY WITH `<p>...</p>` (no leading `<h2>`). Keep paragraphs short (2-3 sentences).\n"
            "- Write the way a fluent Gujarati business reporter writes today — warm, crisp, direct, ZERO word-for-word English translation.\n"
            "- Use plain `<table>` with NO inline attributes. EVERY header and cell inside the 2-column HTML `<table>` MUST be in natural Gujarati (`વિગત` | `માહિતી`, `ઓર્ડરનું મૂલ્ય`, `ક્લાયન્ટ / કંપની`, `ઓર્ડરનો પ્રકાર`, `ડોમેસ્ટિક/ઇન્ટરનેશનલ`, `કામની વિગત`, `સમયમર્યાદા`, `સંબંધિત પક્ષકાર ખુલાસો`).\n"
            "- NEVER write raw booleans like `ના (ખોટું)` or `(False)`. Write `ના (કોઈ પ્રમોટર હિત નથી)`.\n"
            "- Write ALL Indian city and state names in Gujarati script (`થાણે`, `મુંબઈ`, `મહારાષ્ટ્ર`, `ગુજરાત`).\n"
            "- AVOID MACHINE-TRANSLATED GUJARATI: Write `કામગીરીમાં સ્થિરતા` (NEVER `ઓપરેશનલ દ્રશ્યતા`), `કરારનો અમલ` (NEVER `આદેશનો અમલ`), `નિયમિતતા`/`સંખ્યા` (NEVER `આવર્તન`), `શેરબજારમાં` (NEVER `બૌર્સીસ પર`), `સમયગાળામાં` (NEVER `વિંડોઝમાં`), `રોકડ પ્રવાહ` (NEVER `રોકડ પ્રવાહનું ઉત્પાદન`), `વધુ મૂડીની જરૂરિયાતવાળા` (NEVER `મૂડી-સઘન`), `ઓપરેટિંગ માર્જિન` (NEVER `ઓપરેશનલ ગુણોત્તર`), `માલવહન ખર્ચમાં વધારા` (NEVER `નૂર ફુગાવા`), `વસૂલાત` (NEVER `રિયલૅઝેશન`), `મેળવેલા` (NEVER `જીવવામાં આવેલા`), `કામ પૂર્ણ કરવાની સમયમર્યાદા`, `થયેલો વ્યવહાર`."
        )
    else:
        style_ref = "Economic Times Hindi / Mint Hindi"
        lang_rules = (
            "- PURE HINDI DEVANAGARI SCRIPT ONLY: NEVER mix even ONE Gujarati character or ONE Arabic/Urdu character inside Hindi text!\n"
            "- START `hindi_html` DIRECTLY WITH `<p>...</p>` (no leading `<h2>`). Keep paragraphs short (2-3 sentences).\n"
            "- Write like a fluent Hindi business desk journalist — sharp, natural everyday Hindi, ZERO literal translation.\n"
            "- Use plain `<table>` with NO inline attributes. EVERY header (`<th>`) and cell (`<td>`) inside the 2-column HTML `<table>` MUST be fully in natural Hindi (`विवरण` | `जानकारी`, `ऑर्डर की रकम`, `क्लाइंट / ऑर्डर देने वाली संस्था`, `ऑर्डर का प्रकार`, `घरेलू/अंतरराष्ट्रीय`, `काम का दायरा`, `पूरा करने की अवधि`, `रिलेटेड-पार्टी खुलासा`).\n"
            "- NEVER write raw booleans like `नहीं (False)` or `नहीं (गलत)`. Write `नहीं (कोई प्रमोटर हित नहीं)`.\n"
            "- Write ALL Indian city and state names in Hindi Devanagari script (`ठाणे में`, `मुंबई`, `महाराष्ट्र`), NEVER leave English city names like `Thane में`.\n"
            "- AVOID LITERAL/STIFF HINDI: Write `ई-नीलामी सिस्टम/प्लेटफॉर्म` (NEVER `ई-नीलामी वास्तुकला`), `निर्धारित इवेंट्स` (NEVER `अनुसूचित इवेंट्स`), `कामकाज में स्थिरता` (NEVER `परिचालन दृश्यता`), `ऑपरेटिंग मार्जिन` (NEVER `परिचालन अनुपात`), `कुल मूल्य में लागू GST शामिल है` (NEVER broken `का कुल वित्तीय मूल्य इसमें लागू`), `लॉजिस्टिक्स से जुड़ी चुनौती` (NEVER `तार्किक चुनौती`), `पॉन्ड ऐश` (NEVER `पॉड ऐश`), `तिमाही` (not `त्रैमासिक`), `इलेक्ट्रिकल सिस्टम`, `फायर सेफ्टी सिस्टम`, `मजबूत बैलेंस शीट`, `करोड़` and `लाख`.\n"
            "- Never end an `<h2>` with broken case endings (`की वास्तविकताओं`). Never repeat `नजर रखेंगे` twice in one sentence. Never invent quotes like `बाजार के जानकारों का कहना है कि`."
        )

    prompt = f"""
You are a veteran native {target_lang_name} financial journalist writing in the authentic, human newspaper style of {style_ref}.
Rewrite the verified English order-win report, outlook checkpoints, and FAQs below into 100% natural, error-free, human-written {target_lang_name}.

ZERO-ERROR NATIVE LANGUAGE RULES:
1. 100% PURE {target_lang_name.upper()} SCRIPT EVERYWHERE: Every paragraph, every `<h2>` heading, EVERY `<th>` and `<td>` cell in the 2-column HTML table, every outlook bullet, and every FAQ Q&A MUST be in natural {target_lang_name} script with ZERO foreign/mixed-script characters.
2. SOUND 100% HUMAN: Do NOT translate word-for-word. Express every fact cleanly the way a fluent native {target_lang_name} business journalist writes today.
{lang_rules}
3. EXACT FACT & TABLE PARITY: Keep every number, date, and row from the English report 100% accurate. Use `-` only where English has `-`. Never add price targets, buy/sell advice, or unverified investor reactions.
4. PRESERVE ENGLISH DIGITS & OFFICIAL COMPANY/ACRONYM NAMES ONLY:
   - Keep numbers in English digits (`0-9`, e.g., `₹35.62`).
   - Keep official company names and standard acronyms in English (`{company_name}`, `{short_company_name}`, `NSE`, `BSE`, `SEBI`, `PSU`, `GST`, `EPC`, `HVAC`, `CPU`, `LoA`, `P/E`, `ROE`, `ROCE`).
5. DO NOT put FAQs inside `{target_lang_name.lower()}_html` — put all 3 FAQs strictly in `faqs_{lang_code}`.
6. CLEAN HTML ONLY. Zero markdown (`**` or `##`).

VERIFIED ENGLISH REPORT, OUTLOOK & FAQS:
{json.dumps({
    "impact_en": en_data["impact_en"],
    "quick_story_en": en_data["quick_story_en"],
    "outlook_triggers_en": en_data.get("outlook_triggers_en", []),
    "outlook_risks_en": en_data.get("outlook_risks_en", []),
    "english_html": en_data["english_html"],
    "faqs_en": en_data["faqs_en"],
}, ensure_ascii=False)}

Return ONLY valid JSON with these exact 6 keys:
{{
  "impact_{lang_code}": "1 crisp neutral {target_lang_name} sentence (cities/states in {target_lang_name} script)",
  "quick_story_{lang_code}": ["Natural {target_lang_name} bullet 1", "Bullet 2", "Bullet 3", "Bullet 4"],
  "outlook_triggers_{lang_code}": ["Natural {target_lang_name} business trigger 1", "Trigger 2"],
  "outlook_risks_{lang_code}": ["Natural {target_lang_name} execution/sector risk 1", "Risk 2"],
  "{target_lang_name.lower()}_html": "<p>Opening lead...</p>...(Human-written {target_lang_name} HTML article with FULLY TRANSLATED plain 2-column {target_lang_name} table, NO leading H2, and WITHOUT FAQs).",
  "faqs_{lang_code}": [
    {{"q": "Natural {target_lang_name} Q1?", "a": "Natural {target_lang_name} A1"}},
    {{"q": "Natural {target_lang_name} Q2?", "a": "Natural {target_lang_name} A2"}},
    {{"q": "Natural {target_lang_name} Q3?", "a": "Natural {target_lang_name} A3"}}
  ]
}}
"""
    raw = call_gemini_json(prompt, temperature=0.35, models=WRITE_MODELS)
    return clean_grammar_typos(enforce_english_digits(json.loads(raw)), lang_hint=lang_code)


def step_expand_short_bundle(bundle, filing_context, company_name, short_company_name):
    cur_en_words = count_english_words(bundle.get("english_html", ""), bundle.get("faqs_en"))
    need_words = max(90, (MIN_ENGLISH_WORDS + 35) - cur_en_words)
    existing_en_plain = strip_html(bundle.get("english_html", ""))[:3000]
    print(f"   ✍️ Adding concrete, non-filler operational context (+{need_words} words)...")

    prompt = f"""
You are a senior financial desk editor at Mint / Moneycontrol.
The current English article + FAQs is {cur_en_words} words, just below our {MIN_ENGLISH_WORDS}-word Google News depth standard.
Write ONE sharp, 100% HUMAN, company-specific section (~{need_words} to {need_words + 45} words in English, plus equally natural Gujarati and Hindi versions) to append cleanly to the article body.

STRICT ANTI-FILLER RULES:
- READ THE EXISTING ARTICLE BELOW FIRST. DO NOT REPEAT ANY POINT OR RATIO ALREADY COVERED!
- DO NOT write generic textbook fluff ("execution requires discipline and working capital"). Instead, give specific, practical investor context for THIS exact type of contract and client (e.g., how PSU vs private billing cycles work, what exact inputs/milestones matter for this specific deliverable, and how this fits {short_company_name}'s core vertical — without inventing any unverified numbers, dates, or headquarters).
- DO NOT mention Market Cap, CMP, 52-Week High/Low, P/E, ROE, or ROCE again.
- Keep paragraphs short (2-3 sentences each).
- STRICT SCRIPT PURITY & NATURAL IDIOM: Pure Gujarati script ONLY in `append_gu_html` (zero Hindi/Urdu characters, no literal translations); Pure Hindi Devanagari ONLY in `append_hi_html` (zero Gujarati/Urdu characters, no `वास्तुकला`/`अनुसूचित`/`परिचालन दृश्यता`).
- ZERO buy/sell advice, ZERO AI clichés, ZERO markdown.

ALREADY WRITTEN ARTICLE (DO NOT REPEAT):
{existing_en_plain}

FILING CONTEXT:
{filing_context[:2200]}

Return ONLY valid JSON:
{{
  "append_en_html": "<h2>Specific Human News Heading</h2><p>...</p><p>...</p>",
  "append_gu_html": "<h2>કુદરતી ગુજરાતી હેડિંગ</h2><p>...</p><p>...</p>",
  "append_hi_html": "<h2>स्वाभाविक हिंदी हेडिंग</h2><p>...</p><p>...</p>"
}}
"""
    try:
        extra = clean_grammar_typos(enforce_english_digits(json.loads(call_gemini_json(prompt, temperature=0.35, models=WRITE_MODELS))))
        if extra.get("append_en_html"):
            bundle["english_html"] = str(bundle.get("english_html", "")) + "\n" + str(extra["append_en_html"])
        if extra.get("append_gu_html"):
            bundle["gujarati_html"] = str(bundle.get("gujarati_html", "")) + "\n" + str(extra["append_gu_html"])
        if extra.get("append_hi_html"):
            bundle["hindi_html"] = str(bundle.get("hindi_html", "")) + "\n" + str(extra["append_hi_html"])
    except Exception as e:
        print(f"   ⚠️ Organic expansion warning: {e}")
    return bundle


def step3_editorial_audit_and_fix(bundle, filing_context, python_failures):
    failure_block = (
        "CRITICAL HARD ERRORS DETECTED BY AUTOMATED CODE GATE (MUST FIX ALL 100% — ZERO TOLERANCE):\n- " + "\n- ".join(python_failures)
        if python_failures else
        "Automated Python Gate passed 100/100! Now perform a RUTHLESS, ZERO-TOLERANCE Chief Editor & Human-Voice audit. Rewrite any sentence that sounds even slightly like AI or literal translation. Check for mixed scripts, guessed headquarters, broken grammar, bloated paragraphs, or generic headings."
    )

    prompt = f"""
You are the Ruthless Chief Editor, Fact-Checker & Google Discover Head of 'Market Munafa'.
ZERO ERRORS AND ZERO AI FEEL ARE ALLOWED. Even if publishing takes longer, do NOT let a single mistake or robotic sentence pass.
Audit this trilingual order-win article JSON against the Official Exchange Filing, FIX EVERY ISSUE COMPLETELY, and polish all 3 languages so a human reader feels a senior Indian business journalist wrote it.

{filing_context}

{failure_block}

RUTHLESS ZERO-TOLERANCE AUDIT CHECKLIST:
1. 100% HUMAN VOICE (KILL AI FLUFF): Eliminate robotic phrases ("market participants tracking the counter", "operational visibility", "reinforces", "bolsters", "capital-intensive sector", generic closing paragraphs). Keep English paragraphs tight (2-3 sentences, under 80 words each).
2. ZERO MIXED SCRIPTS: Scan Gujarati word-by-word and remove ANY Hindi/Devanagari (`कि`) or Urdu/Arabic (`مال`) characters. Scan Hindi and remove ANY Gujarati/Urdu characters.
3. NO LEADING H2 & NO 52-WEEK PROSE REPETITION: Ensure `english_html`, `gujarati_html`, and `hindi_html` ALL start with `<p>` (never `<h2>`). Remove any 52-week high/low range mentions from prose paragraphs.
4. ZERO HALLUCINATED FACTS OR HEADQUARTERS: Verify `order_value_cr`, `client_name`, `execution_timeline`, `order_nature`, and every number match the official filing verbatim. DELETE any guessed company headquarters if not stated in the filing. DELETE any fabricated analyst quotes.
5. NO RAW XBRL BOOLEANS & CLEAN TABLE TAGS: Replace `No (False)`, `ના (ખોટું)`, `नहीं (False)` with clean human text. Keep plain `<table>` without `border`/`cellpadding`/`cellspacing`.
6. NATURAL NATIVE GUJARATI & HINDI:
   - Gujarati: Fix literal translations (`ઓપરેશનલ દ્રશ્યતા` -> `કામગીરીમાં સ્થિરતા`, `આદેશનો અમલ` -> `કરારનો અમલ`, `આવર્તન` -> `નિયમિતતા`, `બૌર્સીસ` -> `શેરબજાર`, `વિંડોઝમાં` -> `સમયગાળામાં`, `મૂડી-સઘન` -> `વધુ મૂડીની જરૂરિયાતવાળા`, `જીવવામાં આવેલા` -> `મેળવેલા`), keep cities in Gujarati script.
   - Hindi: Fix literal translations (`ई-नीलामी वास्तुकला` -> `ई-नीलामी सिस्टम`, `अनुसूचित इवेंट्स` -> `निर्धारित इवेंट्स`, `परिचालन दृश्यता` -> `कामकाज में स्थिरता`, `तार्किक चुनौती` -> `लॉजिस्टिक्स से जुड़ी चुनौती`, `पॉड ऐश` -> `पॉन्ड ऐश`), fix broken grammar (`का कुल वित्तीय मूल्य इसमें लागू` -> `के कुल मूल्य में लागू`), never repeat `नजर रखेंगे` twice in one sentence, keep ALL cities/states in Devanagari.
7. FULL TABLE LOCALIZATION IN GUJARATI & HINDI: Verify EVERY `<th>` and `<td>` in Gujarati and Hindi tables is fully localized.
8. HIGH-CTR TITLE & COMPLETE META DESCRIPTION: `seo_title_en` MUST be 45-76 characters, crisp and factual. `meta_description` MUST be a complete sentence of 120-148 characters ending with a period.
9. STRICT SEBI COMPLIANCE, DEPTH ({MIN_ENGLISH_WORDS}+ WORDS) & ZERO COPYRIGHT OVERLAP: Zero price targets, zero buy/sell advice, zero 15+ word verbatim copying from the filing.
10. STRICT HONEST SCORING: Give `"editor_score": 100` AND `"issues_found": []` ONLY when ZERO errors and ZERO AI-sounding lines remain after your fixes.

Return ONLY valid JSON containing ALL keys of the input bundle (`seo_title_en`, `meta_description`, `company_name`, `short_company_name`, `order_value_cr`, `client_name`, `execution_timeline`, `order_nature`, `thumb_headline`, `tags`, `impact_en`, `quick_story_en`, `outlook_triggers_en`, `outlook_risks_en`, `english_html`, `faqs_en`, `impact_gu`, `quick_story_gu`, `outlook_triggers_gu`, `outlook_risks_gu`, `gujarati_html`, `faqs_gu`, `impact_hi`, `quick_story_hi`, `outlook_triggers_hi`, `outlook_risks_hi`, `hindi_html`, `faqs_hi`) PLUS `"editor_score"` (int 0-100) and `"issues_found"` (list of remaining unfixed issues, empty list `[]` if 100% clean).

CURRENT ARTICLE BUNDLE:
{json.dumps(bundle, ensure_ascii=False)}
"""
    raw = call_gemini_json(prompt, temperature=0.12, models=WRITE_MODELS)
    return clean_grammar_typos(enforce_english_digits(json.loads(raw)))


def generate_and_verify_200_percent(source, title, summary, doc_text, company_name, short_company_name, cap_category, screener_info, prelim_analytics):
    mcap_cr = screener_info.get("mcap_cr") if screener_info else None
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

    editorial_angle = build_dynamic_editorial_angle(prelim_analytics, screener_info)

    filing_context = f"""
Date: {today_str}
Source: {source}
Company: {company_name} (Short Name: {short_company_name})
Market Cap: {mcap_note}
Verified Public Financial Context: {', '.join(snap_bits) if snap_bits else 'Not available'}
Verified Order Analytics Context: {', '.join(analytics_note_bits) if analytics_note_bits else 'Fresh order in current cycle'}
Event Type: ORDER WIN / NEW CONTRACT DISCLOSURE
Title: {title}
Summary: {summary}
Official Document Full Text:
{doc_text if doc_text else summary}
"""

    print("   ✍️ Step 1/3: Writing human-first English order-win report (Dynamic Angle + Google Discover SEO)...")
    en_data = step1_write_organic_english(filing_context, company_name, short_company_name, cap_category, editorial_angle)
    if "faqs_en" not in en_data and "faqs_schema" in en_data:
        en_data["faqs_en"] = en_data.pop("faqs_schema")
    time.sleep(1.5)

    print("   ✍️ Step 2/3: Writing native Gujarati order-win report (human newspaper tone & pure Gujarati script)...")
    gu_data = step2_write_native_language(en_data, "Gujarati", "gu", company_name, short_company_name)
    time.sleep(1.5)

    print("   ✍️ Step 3/3: Writing native Hindi order-win report (human newspaper tone & pure Hindi script)...")
    hi_data = step2_write_native_language(en_data, "Hindi", "hi", company_name, short_company_name)
    time.sleep(1.5)

    bundle = {**en_data, **gu_data, **hi_data}
    bundle = clean_grammar_typos(enforce_english_digits(bundle))
    source_blob = f"{summary}\n{doc_text}"

    tracker_backup = {
        "order_value_cr": en_data.get("order_value_cr", 0.0),
        "client_name": en_data.get("client_name", "-"),
        "execution_timeline": en_data.get("execution_timeline", "-"),
        "order_nature": en_data.get("order_nature", "Domestic"),
        "outlook_triggers_en": en_data.get("outlook_triggers_en", []),
        "outlook_risks_en": en_data.get("outlook_risks_en", []),
        "outlook_triggers_gu": gu_data.get("outlook_triggers_gu", []),
        "outlook_risks_gu": gu_data.get("outlook_risks_gu", []),
        "outlook_triggers_hi": hi_data.get("outlook_triggers_hi", []),
        "outlook_risks_hi": hi_data.get("outlook_risks_hi", []),
    }

    if count_english_words(bundle.get("english_html", ""), bundle.get("faqs_en")) < MIN_ENGLISH_WORDS:
        bundle = step_expand_short_bundle(bundle, filing_context, company_name, short_company_name)
        time.sleep(1.5)

    last_fails = []
    last_editor_notes = []
    for rnd in range(1, MAX_FIX_ROUNDS + 1):
        py_score, py_failures = run_hard_python_gate(bundle, source_blob)
        print(f"   🔎 Zero-Error Audit Round {rnd}/{MAX_FIX_ROUNDS} | Pre-Fix Python Gate: {py_score}/100 | Failures: {len(py_failures)}")

        audited = step3_editorial_audit_and_fix(bundle, filing_context, py_failures)
        audited = clean_grammar_typos(enforce_english_digits(audited))
        for tk, tv in tracker_backup.items():
            if not audited.get(tk):
                audited[tk] = tv

        if count_english_words(audited.get("english_html", ""), audited.get("faqs_en")) < MIN_ENGLISH_WORDS:
            audited = step_expand_short_bundle(audited, filing_context, company_name, short_company_name)

        editor_score = int(audited.get("editor_score", 0))
        issues_found = [str(x).strip() for x in (audited.get("issues_found") or []) if str(x).strip()]

        post_py_score, post_py_failures = run_hard_python_gate(audited, source_blob)
        total_score = post_py_score + editor_score
        en_wc = count_english_words(audited.get("english_html", ""), audited.get("faqs_en"))
        print(f"   📊 Round {rnd} Result -> Python: {post_py_score}/100 + Editor: {editor_score}/100 = {total_score}/200 (EN words: {en_wc})")
        if post_py_failures:
            print(f"      ❌ Remaining Python Errors: {post_py_failures[:4]}")
        if issues_found:
            print(f"      📝 Remaining Editor Issues: {issues_found[:4]}")

        last_fails = post_py_failures
        last_editor_notes = issues_found

        # STRICT ZERO-ERROR GATE: 200/200 + એક પણ Python કે Editor ભૂલ નહીં
        if (
            total_score >= REQUIRED_TOTAL_SCORE
            and post_py_score == 100
            and editor_score == 100
            and not post_py_failures
            and not issues_found
        ):
            print("   ✅ PASSED STRICT 200/200 ZERO-ERROR GOOGLE NEWS QUALITY GATE!")
            audited["english_html"] = wrap_tables_for_mobile(audited["english_html"])
            audited["gujarati_html"] = wrap_tables_for_mobile(audited["gujarati_html"])
            audited["hindi_html"] = wrap_tables_for_mobile(audited["hindi_html"])
            return audited

        bundle = {k: v for k, v in audited.items() if k not in ("editor_score", "issues_found")}
        time.sleep(2)

    raise ValueError(
        f"STRICT ZERO-ERROR GATE REJECTED ARTICLE after {MAX_FIX_ROUNDS} rounds (NOT PUBLISHED). "
        f"Python errors: {last_fails} | Editor notes: {last_editor_notes}"
    )


# ================= CLEAN GOOGLE-NEWS READY HTML BUILDER =================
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


def render_sebi_safe_outlook_box(analytics, data, lang_code, short_comp):
    triggers = [str(x).strip() for x in (data.get(f"outlook_triggers_{lang_code}") or []) if str(x).strip()]
    risks = [str(x).strip() for x in (data.get(f"outlook_risks_{lang_code}") or []) if str(x).strip()]

    if lang_code == "gu":
        box_title = f"Market Munafa ડેટા આઉટલુક: {short_comp} માટે આગળ શું જોવું?"
        impact_lbl = "ઓર્ડર ઇમ્પેક્ટ મીટર (Order / Market Cap)"
        zone_lbl = "52-સપ્તાહ પ્રાઈસ ઝોન સ્થિતિ"
        mom_lbl = "6-મહિનાનું ઓર્ડર મોમેન્ટમ"
        trig_lbl = "પોઝિટિવ બિઝનેસ ટ્રિગર્સ (Growth Drivers)"
        risk_lbl = "ધ્યાનમાં રાખવાના મુખ્ય જોખમો (Key Risks)"
        impact_badge = analytics["impact_level_gu"]
        note_txt = "નોંધ: આ સંપૂર્ણપણે સત્તાવાર ફાઈલિંગ અને પબ્લિક ડેટા પર આધારિત શૈક્ષણિક વિશ્લેષણ છે — કોઈ શેર પ્રાઈસ ટાર્ગેટ કે ખરીદ-વેચાણની સલાહ નથી."
        if analytics["from_high_pct"] is not None:
            zone_val = f"CMP ₹{analytics['cmp']:,.2f} — 52W હાઈ (₹{analytics['high_52w']:,.2f}) થી {analytics['from_high_pct']:.1f}% નીચે | 52W લો (₹{analytics['low_52w']:,.2f}) થી {analytics['from_low_pct']:.1f}% ઉપર"
        else:
            zone_val = "-"
        if analytics["prev_count_6m"] >= 1:
            gu_ord = format_gujarati_ordinal(analytics["total_orders_6m"])
            mom_val = f"છેલ્લા 6 મહિનામાં આ કંપનીનો {gu_ord} મોટો ઓર્ડર (કુલ અંદાજિત મૂલ્ય: ₹{analytics['total_val_6m']:,.2f} કરોડ)"
        else:
            mom_val = "વર્તમાન સાયકલમાં ટ્રેક થયેલો તાજો કોર્પોરેટ ઓર્ડર"
    elif lang_code == "hi":
        box_title = f"Market Munafa डेटा आउटलुक: {short_comp} में आगे क्या देखें?"
        impact_lbl = "ऑर्डर इम्पैक्ट मीटर (Order / Market Cap)"
        zone_lbl = "52-सप्ताह प्राइस ज़ोन स्थिति"
        mom_lbl = "6-महीने का ऑर्डर मोमेंटम"
        trig_lbl = "पॉजिटिव बिजनेस ट्रिगर्स (Growth Drivers)"
        risk_lbl = "ध्यान रखने योग्य मुख्य जोखिम (Key Risks)"
        impact_badge = analytics["impact_level_hi"]
        note_txt = "नोट: यह पूरी तरह से आधिकारिक फाइलिंग और पब्लिक डेटा पर आधारित शैक्षणिक विश्लेषण है — यह कोई प्राइस टारगेट या खरीद-बिक्री की सलाह नहीं है।"
        if analytics["from_high_pct"] is not None:
            zone_val = f"CMP ₹{analytics['cmp']:,.2f} — 52W हाई (₹{analytics['high_52w']:,.2f}) से {analytics['from_high_pct']:.1f}% नीचे | 52W लो (₹{analytics['low_52w']:,.2f}) से {analytics['from_low_pct']:.1f}% ऊपर"
        else:
            zone_val = "-"
        if analytics["prev_count_6m"] >= 1:
            hi_ord = format_hindi_ordinal(analytics["total_orders_6m"])
            mom_val = f"पिछले 6 महीनों में इस कंपनी का {hi_ord} बड़ा ऑर्डर (कुल अनुमानित मूल्य: ₹{analytics['total_val_6m']:,.2f} करोड़)"
        else:
            mom_val = "वर्तमान चक्र में ट्रैक किया गया ताज़ा कॉर्पोरेट ऑर्डर"
    else:
        box_title = f"Market Munafa Data Outlook: Key Checkpoints for {short_comp}"
        impact_lbl = "Order Impact Meter (Order-to-MCap Ratio)"
        zone_lbl = "52-Week Price Zone Position"
        mom_lbl = "6-Month Order Momentum"
        trig_lbl = "Positive Business Triggers (What to Track)"
        risk_lbl = "Key Execution Risks (What to Watch)"
        impact_badge = analytics["impact_level_en"]
        note_txt = "Note: Purely data-backed educational analysis based on official filings and public market data. Not a price target or buy/sell recommendation."
        if analytics["from_high_pct"] is not None:
            zone_val = f"CMP ₹{analytics['cmp']:,.2f} — Trading {analytics['from_high_pct']:.1f}% below 52W High (₹{analytics['high_52w']:,.2f}) and {analytics['from_low_pct']:.1f}% above 52W Low (₹{analytics['low_52w']:,.2f})"
        else:
            zone_val = "-"
        if analytics["prev_count_6m"] >= 1:
            mom_val = f"Order #{analytics['total_orders_6m']} tracked for this company in the last 6 months (Cumulative tracked value: ₹{analytics['total_val_6m']:,.2f} Cr)"
        else:
            mom_val = "Fresh corporate contract addition tracked in the current cycle"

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
          <div style="background:#f0fdf4; border:1px solid #bbf7d0; border-radius:8px; padding:12px 14px;">
            <div style="font-size:13.5px; font-weight:800; color:#166534; margin-bottom:7px;">&#9650; {html.escape(trig_lbl)}</div>
            <ul style="margin:0; padding-left:18px; font-size:13.5px; color:#1e293b; line-height:1.65;">{trig_li}</ul>
          </div>
          <div style="background:#fffbeb; border:1px solid #fde68a; border-radius:8px; padding:12px 14px;">
            <div style="font-size:13.5px; font-weight:800; color:#92400e; margin-bottom:7px;">&#9888; {html.escape(risk_lbl)}</div>
            <ul style="margin:0; padding-left:18px; font-size:13.5px; color:#1e293b; line-height:1.65;">{risk_li}</ul>
          </div>
        </div>
        """

    return f"""
    <div style="margin:24px 0 20px 0; background:#ffffff; border:1.5px solid #cbd5e1; border-top:4px solid #0f172a; border-radius:10px; padding:16px 18px; box-shadow:0 2px 8px rgba(15,23,42,0.04);">
      <div style="font-size:17px; font-weight:800; color:#0f172a; margin-bottom:12px;">{html.escape(box_title)}</div>
      <div style="display:grid; gap:8px; font-size:14px; color:#334155;">
        <div style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:6px; padding:9px 12px;">
          <span style="color:#64748b; font-weight:700;">{html.escape(impact_lbl)}:</span> {ratio_html}
        </div>
        {f'<div style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:6px; padding:9px 12px;"><span style="color:#64748b; font-weight:700;">{html.escape(zone_lbl)}:</span> <strong style="color:#0f172a;">{html.escape(zone_val)}</strong></div>' if zone_val != '-' else ''}
        <div style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:6px; padding:9px 12px;">
          <span style="color:#64748b; font-weight:700;">{html.escape(mom_lbl)}:</span> <strong style="color:#0f766e;">{html.escape(mom_val)}</strong>
        </div>
      </div>
      {tr_block}
      <p style="margin:12px 0 0 0; font-size:12px; color:#64748b; line-height:1.5;">{html.escape(note_txt)}</p>
    </div>
    """


def render_faq_section_html(faqs_list, heading, lang_code, accent_color):
    if not faqs_list:
        return ""
    q_prefix = "Q:" if lang_code == "en" else ("પ્ર:" if lang_code == "gu" else "प्र:")
    cards = ""
    for item in faqs_list:
        q_raw = str(item.get("q", "")).strip()
        a_raw = str(item.get("a", "")).strip()
        if not q_raw or not a_raw:
            continue
        q_clean = re.sub(r"^(?:Q|પ્ર|प्र)\s*[:：]\s*", "", q_raw, flags=re.I)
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

    if lang_code == "gu":
        title_txt = "કંપનીનો મુખ્ય નાણાકીય સ્નેપશોટ (પબ્લિક ડેટા સંદર્ભ)"
        th_metric, th_val = "નાણાકીય પેરામીટર", "તાજેતરનો આંકડો"
        lbls = ("માર્કેટ કેપ", "વર્તમાન ભાવ (CMP)", "52-સપ્તાહ હાઈ / લો", "સ્ટોક P/E", "ROE", "ROCE", "ડેબ્ટ-ટુ-ઇક્વિટી", " (લગભગ દેવામુક્ત)", "કરોડ")
    elif lang_code == "hi":
        title_txt = "कंपनी का मुख्य फाइनेंशियल स्नैपशॉट (पब्लिक डेटा संदर्भ)"
        th_metric, th_val = "फाइनेंशियल पैरामीटर", "ताज़ा आंकड़ा"
        lbls = ("मार्केट कैप", "वर्तमान भाव (CMP)", "52-सप्ताह हाई / लो", "स्टॉक P/E", "ROE", "ROCE", "डेट-टू-इक्विटी", " (लगभग कर्ज-मुक्त)", "करोड़")
    else:
        title_txt = "Company Key Financial Snapshot (Public Data Reference)"
        th_metric, th_val = "Metric", "Latest Available Figure"
        lbls = ("Market Cap", "Current Price (Ref)", "52-Week High / Low", "Stock P/E", "ROE", "ROCE", "Debt to Equity", " (Nearly Debt Free)", "Cr")

    rows = []
    if screener_info.get("mcap_cr") is not None:
        rows.append((lbls[0], f"₹{screener_info['mcap_cr']:,.0f} {lbls[8]} ({screener_info.get('category', '')})"))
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
        df_tag = lbls[7] if screener_info.get("is_debt_free") else ""
        rows.append((lbls[6], f"{screener_info['debt_to_equity']:.2f}{df_tag}"))

    if len(rows) < 2:
        return ""

    tr_html = "".join(f"<tr><td><strong>{html.escape(k)}</strong></td><td>{html.escape(v)}</td></tr>" for k, v in rows)
    return f"""
    <div style="margin:20px 0 22px 0;">
      <div style="font-size:15.5px; font-weight:800; color:#0f172a; margin-bottom:8px;">{html.escape(title_txt)}</div>
      <div class="mm-table-wrap">
        <table>
          <thead><tr><th>{html.escape(th_metric)}</th><th>{html.escape(th_val)}</th></tr></thead>
          <tbody>{tr_html}</tbody>
        </table>
      </div>
    </div>
    """


def build_article_html(data, source_name, cap_category, screener_info, analytics, official_link, related_posts, uid_short):
    accent_color = "#0f766e"
    event_label = "Order / Contract Filing"
    mcap_cr = screener_info.get("mcap_cr") if screener_info else None
    short_comp = data.get("short_company_name") or data.get("company_name") or "Company"

    now_ist = get_ist_now()
    now_iso = now_ist.isoformat(timespec="seconds")
    ist_display = now_ist.strftime("%B %d, %Y, %I:%M %p IST")
    mcap_text = f"{cap_category} (₹{mcap_cr:,.0f} Cr)" if mcap_cr else cap_category
    hero_placeholder = "__MM_THUMB_URL__"

    clean_desc = clean_meta_description(data.get("meta_description") or data.get("impact_en") or data["seo_title_en"], max_len=155)

    news_schema = json.dumps({
        "@context": "https://schema.org",
        "@type": "NewsArticle",
        "headline": data["seo_title_en"][:110],
        "description": clean_desc,
        "keywords": ", ".join(data.get("tags", [])),
        "articleSection": "Indian Stock Market",
        "inLanguage": "en-IN",
        "isAccessibleForFree": True,
        "image": [hero_placeholder],
        "datePublished": now_iso,
        "dateModified": now_iso,
        "author": {
            "@type": "Person",
            "name": AUTHOR_NAME,
            "url": f"{BLOG_BASE_URL}/about.html",
            "jobTitle": "Founder & Financial Editor, Market Munafa"
        },
        "publisher": {
            "@type": "Organization",
            "name": "Market Munafa",
            "url": BLOG_BASE_URL,
            "logo": {"@type": "ImageObject", "url": SITE_LOGO_URL}
        }
    }, ensure_ascii=False)

    faqs_en = data.get("faqs_en") or data.get("faqs_schema") or []
    faqs_gu = data.get("faqs_gu") or []
    faqs_hi = data.get("faqs_hi") or []

    faq_schema_tag = ""
    if faqs_en:
        faq_schema = json.dumps({
            "@context": "https://schema.org",
            "@type": "FAQPage",
            "mainEntity": [
                {
                    "@type": "Question",
                    "name": re.sub(r"^Q\s*[:：]\s*", "", str(f.get("q", "")).strip(), flags=re.I),
                    "acceptedAnswer": {"@type": "Answer", "text": str(f.get("a", "")).strip()}
                }
                for f in faqs_en if f.get("q") and f.get("a")
            ]
        }, ensure_ascii=False)
        faq_schema_tag = f'<script type="application/ld+json">{faq_schema}</script>'

    links_li = ""
    for rp in (related_posts or [])[:3]:
        rp_url = rp.get("url", "")
        if rp_url.startswith("/"):
            rp_url = f"{BLOG_BASE_URL}{rp_url}"
        links_li += f"<li style='margin-bottom:8px;'><a href='{html.escape(rp_url, quote=True)}' style='color:#1d4ed8; font-weight:600; text-decoration:none;'>{html.escape(rp.get('title', ''))}</a></li>"

    related_html = f"""
    <div style="margin-top:26px; padding:16px 18px; background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px;">
      <div style="font-size:16.5px; font-weight:800; color:#0f172a; margin-bottom:10px;">Also Read on Market Munafa</div>
      <ul style="margin:0; padding-left:20px; line-height:1.7;">
        {links_li}
        <li style="margin-bottom:6px;"><a href="{BLOG_BASE_URL}/orders.html" style="color:#0f766e; font-weight:700; text-decoration:none;">Live Corporate Order Wins Tracker (1M, 3M, 6M, 1Y &amp; Debt-Free)</a></li>
        <li style="margin-bottom:6px;"><a href="{BLOG_BASE_URL}/tools.html#research" style="color:#0f766e; font-weight:700; text-decoration:none;">Free Stock Research Tool &amp; Fundamental Data Check</a></li>
        <li><a href="{BLOG_BASE_URL}/tools.html" style="color:#1d4ed8; font-weight:600; text-decoration:none;">Stock Average, Pivot Point, SIP &amp; Profit/Loss Calculators</a></li>
      </ul>
    </div>
    """

    snapshot_en_html = render_screener_snapshot(screener_info, "en")
    snapshot_gu_html = render_screener_snapshot(screener_info, "gu")
    snapshot_hi_html = render_screener_snapshot(screener_info, "hi")
    esc_title = html.escape(data["seo_title_en"], quote=True)

    outlook_en_html = render_sebi_safe_outlook_box(analytics, data, "en", short_comp)
    outlook_gu_html = render_sebi_safe_outlook_box(analytics, data, "gu", short_comp)
    outlook_hi_html = render_sebi_safe_outlook_box(analytics, data, "hi", short_comp)

    faq_en_html = render_faq_section_html(faqs_en, f"Frequently Asked Questions ({short_comp} Order)", "en", accent_color)
    faq_gu_html = render_faq_section_html(faqs_gu, f"{short_comp} ઓર્ડર વિશે વારંવાર પૂછાતા પ્રશ્નો (FAQs)", "gu", accent_color)
    faq_hi_html = render_faq_section_html(faqs_hi, f"{short_comp} ऑर्डर से जुड़े मुख्य सवाल (FAQs)", "hi", accent_color)

    return f"""
<script type="application/ld+json">{news_schema}</script>
{faq_schema_tag}

<article id="mm-post-{uid_short}" style="font-family: 'Inter', 'Noto Sans Gujarati', 'Noto Sans Devanagari', 'Segoe UI', Roboto, Arial, sans-serif; line-height: 1.85; color: #1e293b;">
  <style>
    #mm-post-{uid_short} .mm-table-wrap {{ width:100%; overflow-x:auto; -webkit-overflow-scrolling:touch; margin:16px 0 22px 0; border-radius:8px; border:1px solid #cbd5e1; }}
    #mm-post-{uid_short} table {{ width:100%; border-collapse:collapse; margin:0; font-size:14.5px; table-layout:auto; }}
    #mm-post-{uid_short} th {{ background:#0f172a; color:#ffffff; padding:10px 12px; border:1px solid #cbd5e1; text-align:left; font-weight:600; }}
    #mm-post-{uid_short} td {{ padding:10px 12px; border:1px solid #cbd5e1; background:#ffffff; word-break:break-word; }}
    #mm-post-{uid_short} tr:nth-child(even) td {{ background:#f8fafc; }}
    #mm-post-{uid_short} h2 {{ color:#0f172a; font-size:20px; margin:24px 0 10px 0; border-left:4px solid {accent_color}; padding-left:10px; line-height:1.4; }}
  </style>

  <figure style="text-align:center; margin:0 0 16px 0;">
    <img src="{hero_placeholder}" alt="{esc_title}" title="{esc_title}" width="1280" height="720" loading="eager" fetchpriority="high" style="width:100%; max-width:820px; height:auto; border-radius:12px; box-shadow:0 4px 16px rgba(15,23,42,0.10);" />
    <figcaption style="font-size:12.5px; color:#64748b; margin-top:6px;">{esc_title} | Market Munafa</figcaption>
  </figure>

  <div style="display:flex; flex-wrap:wrap; gap:8px; justify-content:center; align-items:center; font-size:13.5px; color:#475569; background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:10px 14px; margin-bottom:14px;">
    <span><strong>Source:</strong> {html.escape(source_name)}</span>
    <span>•</span>
    <span><strong>Category:</strong> {html.escape(mcap_text)}</span>
    <span>•</span>
    <span><strong>Filing Type:</strong> <span style="color:{accent_color}; font-weight:700;">{html.escape(event_label)}</span></span>
  </div>

  <p style="font-size:13px; color:#64748b; text-align:center; margin:0 0 16px 0;">
    Filing Snapshot: <time datetime="{now_iso}">{ist_display}</time> &nbsp;|&nbsp; Official NSE/BSE Corporate Disclosure
  </p>

  <div class="mm-langbar" style="display:flex; gap:10px; justify-content:center; margin-bottom:22px; flex-wrap:wrap;">
    <button type="button" class="mm-lbtn" onclick="switchLang_{uid_short}('en')" id="btn-{uid_short}-en" style="padding:9px 22px; border:1px solid #0f172a; border-radius:6px; background:#0f172a; color:#fff; font-weight:700; cursor:pointer;">English</button>
    <button type="button" class="mm-lbtn" onclick="switchLang_{uid_short}('gu')" id="btn-{uid_short}-gu" style="padding:9px 22px; border:1px solid #cbd5e1; border-radius:6px; background:#ffffff; color:#0f172a; font-weight:700; cursor:pointer;">ગુજરાતી</button>
    <button type="button" class="mm-lbtn" onclick="switchLang_{uid_short}('hi')" id="btn-{uid_short}-hi" style="padding:9px 22px; border:1px solid #cbd5e1; border-radius:6px; background:#ffffff; color:#0f172a; font-weight:700; cursor:pointer;">हिन्दी</button>
  </div>

  <div id="lang-{uid_short}-en" class="mm-lang-pane" data-lang="en" lang="en" style="display:block;">
    {render_impact_box("Order Win Summary", data.get("impact_en", ""), accent_color)}
    {render_quick_story_box(data.get("quick_story_en", []), "Order Highlights at a Glance", accent_color)}
    {data['english_html']}
    {snapshot_en_html}
    {outlook_en_html}
    {faq_en_html}
  </div>

  <div id="lang-{uid_short}-gu" class="mm-lang-pane" data-lang="gu" lang="gu" style="display:none;" hidden="hidden">
    {render_impact_box("ઓર્ડરનો મુખ્ય સારાંશ", data.get("impact_gu", ""), accent_color)}
    {render_quick_story_box(data.get("quick_story_gu", []), "એક નજરમાં ઓર્ડરની મુખ્ય બાબતો", accent_color)}
    {data['gujarati_html']}
    {snapshot_gu_html}
    {outlook_gu_html}
    {faq_gu_html}
  </div>

  <div id="lang-{uid_short}-hi" class="mm-lang-pane" data-lang="hi" lang="hi" style="display:none;" hidden="hidden">
    {render_impact_box("ऑर्डर का मुख्य सारांश", data.get("impact_hi", ""), accent_color)}
    {render_quick_story_box(data.get("quick_story_hi", []), "एक नज़र में ऑर्डर की मुख्य बातें", accent_color)}
    {data['hindi_html']}
    {snapshot_hi_html}
    {outlook_hi_html}
    {faq_hi_html}
  </div>

  {related_html}

  <hr style="margin:24px 0; border:0; border-top:1px solid #e2e8f0;" />
  <div style="background:#f8fafc; padding:14px 16px; border-radius:8px; border:1px solid #e2e8f0; font-size:13px; color:#475569; line-height:1.65;">
    <strong>Official Reference:</strong> <a href="{html.escape(official_link, quote=True)}" target="_blank" rel="nofollow noopener">{html.escape(source_name)} Filing Document</a><br/>
    <strong>Disclaimer:</strong> This report is based on official exchange disclosures (NSE/BSE) and public financial data for informational and educational purposes only. It is not SEBI-registered investment advice; consult a SEBI-registered advisor before making any investment decision.
  </div>
</article>

<script>
function switchLang_{uid_short}(lang) {{
  ['en', 'gu', 'hi'].forEach(function(l) {{
    var pane = document.getElementById('lang-{uid_short}-' + l);
    var btn = document.getElementById('btn-{uid_short}-' + l);
    if (pane) {{
      pane.style.display = (l === lang) ? 'block' : 'none';
      pane.hidden = (l !== lang);
    }}
    if (btn) {{
      btn.style.background = (l === lang) ? '#0f172a' : '#ffffff';
      btn.style.color = (l === lang) ? '#ffffff' : '#0f172a';
      btn.style.borderColor = (l === lang) ? '#0f172a' : '#cbd5e1';
    }}
  }});
}}
</script>
"""


# ================= MAIN EXECUTION =================
def main():
    history = load_history()
    history_keys = set(history["keys"])
    history_titles = list(history["titles"])

    recent_posts = fetch_existing_posts(limit=50)
    existing_orders = fetch_existing_orders_data()
    published_count = 0
    processed_companies_this_run = set()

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
            scrip_code = str(entry.get("scrip_code") or "").strip()

            if not title or not link or not is_order_win_filing(title, summary):
                continue

            uid = hashlib.md5(f"{title}|{link}".encode()).hexdigest()
            if uid in history_keys:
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

    all_today_candidates.sort(key=lambda x: x["dt"], reverse=True)
    print(f"🔎 Found {len(all_today_candidates)} today's ORDER-WIN candidate filings across NSE & BSE.")

    for item in all_today_candidates:
        if published_count >= MAX_POSTS_PER_RUN:
            print(f"ℹ️ Reached per-run limit ({MAX_POSTS_PER_RUN}).")
            break

        if not GEMINI_LIMITER.can_call():
            print(f"🛑 Daily Gemini limit ({GEMINI_MAX_PER_DAY}/day) reached. Stopping run cleanly.")
            break

        title, link, summary, source, uid = item["title"], item["link"], item["summary"], item["source"], item["uid"]
        scrip_code = item.get("scrip_code") or extract_scrip_code_from_text(summary, link)
        raw_company = extract_company_prefix_from_title(title)
        prelim_key = normalize_company_day_key(raw_company, "ORDER")
        comp_only_key = normalize_company_day_key(raw_company, "ANY")

        if uid in history_keys or prelim_key in history_keys or comp_only_key in processed_companies_this_run:
            print(f"⏭️ Skipped already processed today in history/run: {raw_company}")
            continue

        if is_company_posted_today([raw_company], recent_posts):
            print(f"⏭️ Already posted on website today (saved quota): {raw_company}")
            history_keys.add(uid)
            history["keys"].append(uid)
            save_history(history)
            continue

        processed_companies_this_run.add(comp_only_key)
        print(f"\n🔥 Checking ORDER [{source} | {item['dt'].strftime('%I:%M %p IST')}]: {title}")
        try:
            screener_info = get_market_cap_info(raw_company, scrip_code=scrip_code)
            if screener_info["found"] and screener_info["mcap_cr"] is not None:
                df_txt = " | Debt Free" if screener_info.get("is_debt_free") else ""
                print(f"   💹 Market Cap ({screener_info.get('screener_name')}): ₹{screener_info['mcap_cr']:,.0f} Cr ({screener_info['category']}{df_txt})")
                if screener_info["mcap_cr"] < MIN_MARKET_CAP_CR:
                    print(f"   ⏭️ Skipped Micro Cap (< ₹{MIN_MARKET_CAP_CR:.0f} Cr — Small Cap limit).")
                    history_keys.add(uid)
                    history["keys"].append(uid)
                    save_history(history)
                    continue
                if is_company_posted_today([screener_info.get("screener_name", "")], recent_posts):
                    print(f"   ⏭️ Already posted on website today (saved quota): {screener_info.get('screener_name')}")
                    history_keys.add(uid)
                    history["keys"].append(uid)
                    save_history(history)
                    continue

            doc_text = extract_filing_document_text(link)
            print(f"   📄 Extracted {len(doc_text)} chars from official PDF/ZIP/XML/XBRL.")

            if len(doc_text) < 120:
                print("   ⏭️ Skipped ORDER filing because official document text could not be extracted (avoiding thin content).")
                continue

            if not screener_info["found"]:
                doc_scrip = extract_scrip_code_from_text(doc_text, link)
                if doc_scrip:
                    screener_info = get_market_cap_info(raw_company, scrip_code=doc_scrip)
                    if screener_info["found"] and screener_info["mcap_cr"] is not None:
                        print(f"   💹 Matched via PDF Scrip Code {doc_scrip} ({screener_info.get('screener_name')}): ₹{screener_info['mcap_cr']:,.0f} Cr ({screener_info['category']})")
                        if screener_info["mcap_cr"] < MIN_MARKET_CAP_CR:
                            print(f"   ⏭️ Skipped Micro Cap (< ₹{MIN_MARKET_CAP_CR:.0f} Cr — Small Cap limit).")
                            history_keys.add(uid)
                            history["keys"].append(uid)
                            save_history(history)
                            continue

            if PDF_NON_BUSINESS_ORDER_PATTERN.search(doc_text[:3000]):
                print("   ⏭️ Skipped non-business legal/GST/Tax/NCLT/penalty order detected in filing.")
                history_keys.add(uid)
                history["keys"].append(uid)
                save_history(history)
                continue

            screen = pre_screen_order_filing(source, title, summary, doc_text, screener_info)
            if not screen.get("is_order_win") or not screen.get("has_concrete_details", True):
                print(f"   ⏭️ Skipped by Order-Only / Anti-Thin Gate: {screen.get('reject_reason', 'Missing concrete order value & client details')}")
                history_keys.add(uid)
                history["keys"].append(uid)
                save_history(history)
                continue

            order_val_short = str(screen.get("order_value_short") or "Undisclosed").strip()
            client_short = str(screen.get("client_name_short") or "Undisclosed").strip()
            if order_val_short.lower() in ("undisclosed", "n/a", "-", "") and client_short.lower() in ("undisclosed", "n/a", "-", ""):
                print("   ⏭️ Skipped thin filing: both Order Value and Client Name are undisclosed.")
                history_keys.add(uid)
                history["keys"].append(uid)
                save_history(history)
                continue

            company_name = screen.get("company_name") or screener_info.get("screener_name") or raw_company
            short_company_name = (screen.get("short_company_name") or company_name).strip()[:22]
            cap_category = screener_info["category"] if screener_info["found"] else (screen.get("cap_category") or "UNKNOWN")

            if cap_category.lower() not in ("large cap", "mid cap", "small cap"):
                print(f"   ⏭️ Skipped ineligible category ({cap_category} — only Large/Mid/Small Cap allowed).")
                history_keys.add(uid)
                history["keys"].append(uid)
                save_history(history)
                continue

            if is_same_order_posted_recently([company_name, short_company_name, raw_company], order_val_short, recent_posts, hours_back=48):
                print(f"   ⏭️ Skipped duplicate XBRL/follow-up filing for already published order ({company_name} | {order_val_short}).")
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

            # લેખ લખતા પહેલાં જ અંદાજિત એનાલિટિક્સ ગણો જેથી ડાયનેમિક ન્યૂઝરૂમ એંગલ મળે
            prelim_val_cr = parse_prelim_order_value_cr(order_val_short)
            prelim_analytics = compute_sebi_safe_analytics(
                [company_name, short_company_name, raw_company],
                prelim_val_cr,
                screener_info,
                existing_orders,
            )

            article_data = generate_and_verify_200_percent(
                source, title, summary, doc_text,
                company_name, short_company_name, cap_category,
                screener_info, prelim_analytics
            )

            if is_duplicate_post(article_data["company_name"], article_data["seo_title_en"], recent_posts, history_titles):
                print(f"   ⏭️ Skipped duplicate already on website: {article_data['company_name']}")
                history_keys.update([uid, final_comp_key])
                history["keys"].extend([uid, final_comp_key])
                save_history(history)
                continue

            val_cr, is_num_verified = double_verify_order_value_cr(
                article_data.get("order_value_cr"),
                doc_text,
                article_data.get("english_html", ""),
                article_data["seo_title_en"],
            )
            analytics = compute_sebi_safe_analytics(
                [article_data["company_name"], short_company_name, raw_company],
                val_cr,
                screener_info,
                existing_orders,
            )

            local_thumb_path = create_local_thumbnail(
                article_data.get("short_company_name", short_company_name),
                article_data["thumb_headline"],
                cap_category,
                source,
                uid[:10],
            )

            site_labels = ["MARKET NEWS"]
            if cap_category and cap_category not in site_labels:
                site_labels.append(cap_category)

            clean_labels = []
            for lbl in site_labels:
                c = re.sub(r"[^A-Za-z0-9\s\-&]", "", str(lbl)).strip()[:28]
                if c and c not in clean_labels:
                    clean_labels.append(c)

            related_posts = pick_related_internal_links(recent_posts, clean_labels, max_links=3)
            post_html = build_article_html(
                article_data, source, cap_category,
                screener_info, analytics, link, related_posts, uid[:8]
            )

            meta_desc = clean_meta_description(
                article_data.get("meta_description") or article_data.get("impact_en") or article_data["seo_title_en"],
                max_len=155,
            )

            # પબ્લિશ પહેલાં ફાઈનલ HTML ગેટ (એક પણ ભૂલ હશે તો અહીં જ અટકી જશે)
            run_final_pre_publish_html_gate(post_html, article_data["seo_title_en"], meta_desc)

            post_url = publish_to_website(
                title=article_data["seo_title_en"],
                article_html=post_html,
                labels=clean_labels[:3],
                meta_desc=meta_desc,
                thumb_url="",
                local_thumb_path=local_thumb_path,
            )
            print(f"   ✅ Published ZERO-ERROR HUMAN ORDER WIN on marketmunafa.com: {post_url}")

            # ================= AUTO-SYNC TO ORDER TRACKER =================
            try:
                client_final = str(article_data.get("client_name") or "").strip()
                if not client_final or client_final.lower() in ("undisclosed", "n/a", "none"):
                    client_final = client_short if client_short.lower() not in ("undisclosed", "n/a", "") else "-"

                timeline_final = str(article_data.get("execution_timeline") or screen.get("execution_timeline_short") or "-").strip()
                if not timeline_final or timeline_final.lower() in ("undisclosed", "n/a", "none"):
                    timeline_final = "-"

                nature_raw = str(article_data.get("order_nature") or "Domestic").strip()
                nature_final = "International" if "inter" in nature_raw.lower() or "export" in nature_raw.lower() else "Domestic"

                now_ist = get_ist_now()
                new_order_record = {
                    "id": f"ord_{uid[:10]}",
                    "company_name": article_data["company_name"],
                    "order_value_cr": val_cr,
                    "order_value_display": f"₹{val_cr:,.2f} Cr" if val_cr > 0 else "Undisclosed",
                    "client_name": client_final,
                    "execution_timeline": timeline_final,
                    "order_nature": nature_final,
                    "scope_summary": str(article_data.get("impact_en") or article_data["seo_title_en"]).strip()[:220],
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
                print(
                    f"   📌 Synced to Order Tracker (Double-Verified={is_num_verified} | "
                    f"Impact={analytics['impact_level_en']} | Debt-Free={bool(screener_info.get('is_debt_free', False))}): "
                    f"₹{val_cr} Cr | Timeline: {timeline_final}"
                )
            except Exception as ot_err:
                print(f"   ⚠️ Order Tracker sync warning (post already published): {ot_err}")

            recent_posts.insert(0, {
                "title": article_data["seo_title_en"],
                "url": post_url,
                "labels": clean_labels[:3],
                "iso_date": get_ist_now().isoformat(),
            })
            history_keys.update([uid, prelim_key, final_comp_key])
            history_titles.append(article_data["seo_title_en"])
            history["keys"].extend([uid, prelim_key, final_comp_key])
            history["titles"].append(article_data["seo_title_en"])
            save_history(history)
            published_count += 1
            time.sleep(5)

        except DailyGeminiQuotaExhausted as qe:
            print(f"🛑 {qe}")
            break
        except Exception as e:
            print(f"   ❌ NOT PUBLISHED '{title}': {e}")

    print(f"\n🎉 Done. Total ZERO-ERROR HUMAN ORDER-WIN posts published on website: {published_count}")


if __name__ == "__main__":
    main()
