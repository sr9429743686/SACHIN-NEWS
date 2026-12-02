import os
import re
import io
import json
import html
import time
import difflib
import hashlib
import subprocess
import urllib.parse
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

from web_publisher import fetch_existing_posts, publish_to_website

# ================= CONFIGURATION =================
IST_TZ = timezone(timedelta(hours=5, minutes=30))

ACTIVE_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip('"\' ')
SCREEN_MODELS = [ACTIVE_MODEL]
WRITE_MODELS = [ACTIVE_MODEL]

GEMINI_MAX_PER_MINUTE = int(os.environ.get("GEMINI_MAX_PER_MINUTE", "14"))
GEMINI_MAX_PER_DAY = int(os.environ.get("GEMINI_MAX_PER_DAY", "499"))
GEMINI_STATE_FILE = ".gemini_quota_state.json"

REQUIRED_TOTAL_SCORE = 200   # 100 (Hard Python Gate) + 100 (Editorial Audit) = 200/200 ફરજિયાત
MAX_FIX_ROUNDS = 4           # 200/200 લાવવા માટે 4 રાઉન્ડ સુધી ઓટો-ફિક્સ
MIN_MARKET_CAP_CR = 500.0
MIN_ENGLISH_WORDS = 400      # અગત્યના ન્યૂઝ માટે 400+ શબ્દો માન્ય (વગર કારણે લંબાણ નહીં)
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

FEEDS = [
    {"name": "NSE Announcement", "urls": ["https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml"]},
    {"name": "NSE Corporate Action", "urls": ["https://nsearchives.nseindia.com/content/RSS/Corporate_action.xml"]},
    {"name": "NSE Daily Buyback", "urls": ["https://nsearchives.nseindia.com/content/RSS/Daily_Buyback.xml"]},
    {"name": "NSE Board Meetings", "urls": ["https://nsearchives.nseindia.com/content/RSS/Board_Meetings.xml"]},
    {"name": "NSE Shareholding Pattern", "urls": ["https://nsearchives.nseindia.com/content/RSS/Shareholding_Pattern.xml"]},
    {"name": "NSE Annual Reports", "urls": ["https://nsearchives.nseindia.com/content/RSS/Annual_Reports.xml"]},
    {"name": "NSE BRSR", "urls": ["https://nsearchives.nseindia.com/content/RSS/brsr.xml"]},
    {"name": "NSE Circular", "urls": ["https://nsearchives.nseindia.com/content/RSS/Circulars.xml"]},
    {"name": "BSE Announcement", "urls": ["https://www.bseindia.com/data/xml/announcements.aspx"]},
    {"name": "BSE Corporate Action", "urls": ["https://www.bseindia.com/data/XML/CorpActionFeed.aspx"]},
    {"name": "BSE Insider Trading", "urls": ["https://www.bseindia.com/Data/XML/InsiderTradingFeed.aspx"]},
    {"name": "BSE Board Meetings", "urls": ["https://beta.bseindia.com/Data/XML/BoardMeetingsFeed.xml"]},
    {"name": "BSE Annual Reports", "urls": ["https://www.bseindia.com/Data/XML/AnnualReportFeed.aspx"]},
    {"name": "BSE Notice", "urls": ["https://www.bseindia.com/data/xml/notices.xml"]},
    {"name": "BSE Sensex Update", "urls": ["https://www.bseindia.com/data/xml/sensexrss.xml"]},
    {"name": "SEBI Update", "urls": ["https://www.sebi.gov.in/sebirss.xml"]},
]

MARKET_WIDE_SOURCES = {"SEBI Update", "NSE Circular", "BSE Sensex Update"}

DEDICATED_PASS_SOURCES = {
    "NSE Daily Buyback",
    "BSE Insider Trading",
    "NSE Corporate Action",
    "BSE Corporate Action",
    "NSE Circular",
    "BSE Sensex Update",
    "SEBI Update",
    "NSE Shareholding Pattern",
    "NSE Annual Reports",
    "BSE Annual Reports",
    "NSE BRSR",
}

EVENT_DISPLAY_MAP = {
    "RESULT": ("Quarterly Result", "QUARTERLY RESULT"),
    "ORDER": ("Order / Contract Filing", "ORDER FILING"),
    "BUYBACK": ("Buyback Disclosure", "BUYBACK UPDATE"),
    "INSIDER_TRADING": ("Insider Disclosure", "INSIDER FILING"),
    "CORPORATE_ACTION": ("Corporate Action", "CORPORATE ACTION"),
    "BOARD_MEETING": ("Board Meeting Update", "BOARD MEETING"),
    "SHAREHOLDING": ("Shareholding Pattern", "SHAREHOLDING"),
    "ANNUAL_REPORT": ("Annual Report Filing", "ANNUAL REPORT"),
    "BRSR_ESG": ("ESG / BRSR Filing", "BRSR FILING"),
    "M_AND_A": ("M&A / Restructuring", "M&A FILING"),
    "REGULATORY": ("Regulatory Circular", "REGULATORY UPDATE"),
    "MARKET_INDEX": ("Market Index Update", "MARKET UPDATE"),
    "IPO": ("IPO Filing", "IPO UPDATE"),
    "IMPORTANT_UPDATE": ("Exchange Filing", "EXCHANGE FILING"),
}

IMPORTANT_KEYWORDS = [
    "financial result", "quarterly result", "audited result", "unaudited result",
    "q1", "q2", "q3", "q4", "net profit", "revenue", "ebitda",
    "bagged", "work order", "purchase order", "contract", "letter of award", "loa", "l1 bidder", "tender", "order",
    "dividend", "bonus", "stock split", "sub-division", "buyback",
    "merger", "amalgamation", "acquisition", "acquire", "demerger", "takeover",
    "rights issue", "qip", "fund raising", "preferential issue", "capex", "expansion", "commissioning",
    "joint venture", "strategic partnership", "usfda", "fda approval", "patent",
    "delisting", "open offer", "sebi", "circular", "regulation", "guidelines",
    "credit rating upgrade", "downgrade", "insider", "promoter", "stake", "disposal",
    "sensex", "annual report", "shareholding", "brsr", "sustainability", "esg", "ipo"
]

IGNORE_KEYWORDS = [
    "loss of share", "duplicate share", "trading window", "newspaper publication",
    "certificate under regulation 74", "regulation 74(5)", "regulation 74 (5)",
    "reconciliation of share capital", "intimation of schedule", "analyst/institutional",
    "investor meet", "investors meet", "conference call", "earnings call", "transcript",
    "audio recording", "video recording", "scrutinizer", "voting results", "postal ballot",
    "notice of agm", "notice of egm", "annual general meeting", "extraordinary general meeting",
    "esop", "esos", "employee stock option", "rta", "registrar and transfer",
    "registered office", "clarification on price", "spurt in volume", "movement in price",
    "compliance certificate", "statement of investor complaints", "grievance redressal",
    "corporate governance report", "book closure",
    "record date for interest", "interest payment", "redemption of ncd", "debenture",
    "non-convertible", "commercial paper", "sme", "emerge", "strike off", "closure of subsidiary",
    "resignation of company secretary", "appointment of company secretary",
    "change in directorate", "cessation of independent director", "re-appointment of independent",
    "independent director", "composition of board", "composition of the board",
    "regulation 17", "regulation 18", "regulation 19", "regulation 20", "regulation 21",
    "non-compliance with the composition", "shortfall of independent", "woman director",
    "corrigendum to notice"
]

BANNED_AI_PHRASES = [
    "delve into", "tapestry", "in conclusion", "in summary", "game-changer",
    "testament to", "ever-evolving", "rollercoaster", "pivotal moment",
    "underscores the importance", "double-edged sword", "landscape of",
    "in today's fast-paced", "it is worth noting", "it is crucial to note",
    "paving the way", "poised for", "all eyes are on", "only time will tell",
    "विकास ऑर्डर", "यह ध्यान देने योग्य है", "यह उल्लेखनीय है कि",
    "निष्कर्ष के तौर पर", "અંતમાં કહીએ તો", "સારાંશમાં કહીએ તો",
    "એ નોંધવું મહત્વપૂર્ણ છે", "નોંધનીય છે કે",
    # RSS / Bot / AI-leakage શબ્દો પર કાયમી પ્રતિબંધ
    "rss", "rss સારાંશ", "શરૂઆતી rss", "પ્રાથમિક નોટિફિકેશન",
    "प्राथमिक नोटिफिकेशन", "आरएसएस", "initial rss", "rss summary",
    "વધુ વિગતવાર ખુલાસાઓની રાહ", "awaiting further details", "not mentioned in rss"
]

# કાયદાકીય અને સ્ટાન્ડર્ડ શબ્દો જેને કોપીરાઈટ ન ગણવા
LEGAL_WHITELIST_PHRASES = [
    "regulation 30", "sebi listing obligations", "disclosure requirements",
    "companies act 2013", "securities and exchange board of india",
    "national stock exchange of india", "bse limited", "paid up equity share capital",
    "equity shares of face value", "round the clock", "depository participant",
    "unlisted public", "listing obligations and disclosure"
]

INDIC_DIGIT_TRANS = str.maketrans({
    chr(base + d): str(d)
    for base in [0x0966, 0x0AE6]
    for d in range(10)
})

HISTORY_FILE = "posted_history.json"
THUMBNAIL_DIR = "thumbnails"
AUTHOR_IMG_PATH = "author.png"
os.makedirs(THUMBNAIL_DIR, exist_ok=True)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "application/pdf,application/xml,text/xml,application/rss+xml,application/json,text/html,*/*;q=0.8",
    "Accept-Language": "en-IN,en;q=0.9",
}

MARKET_CAP_CACHE = {}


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


def enforce_english_digits(obj):
    if isinstance(obj, str):
        return obj.translate(INDIC_DIGIT_TRANS)
    if isinstance(obj, list):
        return [enforce_english_digits(x) for x in obj]
    if isinstance(obj, dict):
        return {k: enforce_english_digits(v) for k, v in obj.items()}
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


def normalize_company_day_key(company_text, event_type="GEN"):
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


def detect_event_type(title, summary, pdf_text="", source=""):
    src_low = source.lower()
    text = f"{title} {summary} {pdf_text[:1500]}".lower()
    if "insider" in src_low or "insider trading" in text or "sast" in text:
        return "INSIDER_TRADING"
    if "buyback" in src_low or "buyback" in text:
        return "BUYBACK"
    if "board meeting" in src_low:
        return "BOARD_MEETING"
    if "shareholding" in src_low:
        return "SHAREHOLDING"
    if "annual report" in src_low:
        return "ANNUAL_REPORT"
    if "brsr" in src_low:
        return "BRSR_ESG"
    if "sensex" in src_low:
        return "MARKET_INDEX"
    if re.search(r"\b(ipo|drhp|rhp|initial public offer)\b", text):
        return "IPO"
    if any(k in text for k in ["financial result", "quarterly result", "audited financial", "unaudited financial", "statement of financial results", "q1", "q2", "q3", "q4"]):
        return "RESULT"
    if any(k in text for k in ["work order", "purchase order", "letter of award", "loa", "bagged order", "received order", "contract worth", "order worth", "l1 bidder", "award of contract", "order"]):
        return "ORDER"
    if any(k in text for k in ["dividend", "bonus", "stock split", "sub-division"]):
        return "CORPORATE_ACTION"
    if any(k in text for k in ["merger", "acquisition", "amalgamation", "demerger", "takeover", "joint venture"]):
        return "M_AND_A"
    if "circular" in src_low or "sebi" in src_low or any(k in text for k in ["sebi", "circular", "usfda", "fda", "regulation", "guidelines"]):
        return "REGULATORY"
    return "IMPORTANT_UPDATE"


def is_important_news(title, summary, source=""):
    text = f"{title} {summary}".lower()
    if any(bad in text for bad in IGNORE_KEYWORDS):
        return False

    if source in ("NSE Board Meetings", "BSE Board Meetings"):
        high_agenda = [
            "result", "dividend", "bonus", "split", "sub-division", "buyback",
            "fund raising", "rights issue", "qip", "preferential", "merger", "demerger", "acquisition"
        ]
        return any(k in text for k in high_agenda)

    if source in DEDICATED_PASS_SOURCES:
        return True

    return any(good in text for good in IMPORTANT_KEYWORDS)


def is_company_posted_today(company_names, recent_posts):
    """Gemini થી લેખ લખાવતા પહેલાં જ ચેક કરે છે કે આ કંપનીની પોસ્ટ આજે વેબસાઈટ પર આવી ગઈ છે કે નહીં."""
    stop = {"limited", "ltd", "india", "ind", "private", "pvt", "the", "of", "and", "corporation", "corp"}
    today_tag = get_ist_now().strftime("%Y-%m-%d")

    for cname in company_names:
        if not cname:
            continue
        comp_clean = re.sub(r"[^a-z0-9\s]", " ", cname.lower()).strip()
        comp_words = [w for w in comp_clean.split() if w not in stop and len(w) > 2][:2]
        if not comp_words:
            continue
        for p in recent_posts:
            p_date = str(p.get("iso_date") or p.get("published") or p.get("date") or "")[:10]
            p_title_low = p.get("title", "").lower()
            if p_date == today_tag and all(w in p_title_low for w in comp_words):
                return True
    return False


def is_duplicate_post(company_name, seo_title, recent_posts, history_titles, is_market_wide=False):
    all_titles = [p.get("title", "") for p in recent_posts] + history_titles
    new_norm = re.sub(r"[^a-z0-9\s]", "", seo_title.lower()).strip()

    for old_t in all_titles:
        old_norm = re.sub(r"[^a-z0-9\s]", "", str(old_t).lower()).strip()
        if old_norm and difflib.SequenceMatcher(None, new_norm, old_norm).ratio() >= 0.52:
            return True

    if not is_market_wide and is_company_posted_today([company_name], recent_posts):
        return True
    return False


# ================= OFFICIAL DIRECT FETCHER (DoH DNS FIX) =================
def get_official_referer(url):
    low = url.lower()
    if "nseindia.com" in low:
        return "https://www.nseindia.com/"
    if "bseindia.com" in low:
        return "https://www.bseindia.com/"
    if "sebi.gov.in" in low:
        return "https://www.sebi.gov.in/"
    return None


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
    try:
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


def fetch_official_feed(feed_info):
    name = feed_info["name"]
    for url in feed_info["urls"]:
        content, _ = fetch_official_url_bytes(url)
        if content:
            parsed = feedparser.parse(content)
            if parsed.entries:
                return parsed
    print(f"ℹ️ {name} સત્તાવાર ફીડ હાલ ખાલી/અનુપલબ્ધ છે — સ્કિપ કર્યું.")
    return None


# ================= SCREENER FUNDAMENTAL SNAPSHOT =================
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


def _extract_screener_num(html_text, label_regex):
    m = re.search(
        label_regex + r".*?<span\s+class=[\"']number[\"'][^>]*>\s*([-0-9,\.]+)\s*</span>",
        html_text,
        flags=re.I | re.S,
    )
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except Exception:
        return None


def get_market_cap_info(company_query):
    clean_q = re.sub(r"\b(limited|ltd|india|private|pvt)\b", "", company_query, flags=re.I)
    clean_q = " ".join(re.sub(r"[^A-Za-z0-9\s&]", " ", clean_q).split()).strip()
    if len(clean_q) < 2:
        return {"found": False, "mcap_cr": None, "category": "UNKNOWN", "screener_name": ""}

    cache_key = clean_q.lower()
    if cache_key in MARKET_CAP_CACHE:
        return MARKET_CAP_CACHE[cache_key]

    result = {
        "found": False, "mcap_cr": None, "cmp": None, "pe": None,
        "roe": None, "roce": None, "high_52w": None, "low_52w": None,
        "category": "UNKNOWN", "screener_name": "",
    }
    try:
        search_queries = [clean_q]
        words = clean_q.split()
        if len(words) > 2:
            search_queries.append(" ".join(words[:2]))

        comp_item = None
        for sq in search_queries:
            s_url = f"https://www.screener.in/api/company/search/?q={urllib.parse.quote(sq)}"
            r = requests.get(s_url, headers=HEADERS, timeout=10)
            if r.status_code == 200:
                arr = r.json()
                if isinstance(arr, list) and arr:
                    comp_item = arr[0]
                    break

        if comp_item and comp_item.get("url"):
            page_url = f"https://www.screener.in{comp_item['url']}"
            pr = requests.get(page_url, headers=HEADERS, timeout=12)
            if pr.status_code == 200:
                txt = pr.text
                mcap_val = _extract_screener_num(txt, r"Market\s*Cap")
                if mcap_val is not None:
                    hl_match = re.search(
                        r"High\s*/\s*Low.*?<span\s+class=[\"']number[\"'][^>]*>\s*([0-9,\.]+)\s*</span>\s*/\s*<span\s+class=[\"']number[\"'][^>]*>\s*([0-9,\.]+)\s*</span>",
                        txt,
                        flags=re.I | re.S,
                    )
                    result = {
                        "found": True,
                        "mcap_cr": mcap_val,
                        "cmp": _extract_screener_num(txt, r"Current\s*Price"),
                        "pe": _extract_screener_num(txt, r"Stock\s*P/E"),
                        "roe": _extract_screener_num(txt, r"\bROE\b"),
                        "roce": _extract_screener_num(txt, r"\bROCE\b"),
                        "high_52w": float(hl_match.group(1).replace(",", "")) if hl_match else None,
                        "low_52w": float(hl_match.group(2).replace(",", "")) if hl_match else None,
                        "category": classify_market_cap(mcap_val),
                        "screener_name": comp_item.get("name", clean_q),
                    }
    except Exception as e:
        print(f"⚠️ Screener lookup skipped for '{clean_q}': {e}")

    MARKET_CAP_CACHE[cache_key] = result
    return result


# ================= GEMINI CALLER & NATIVE SCANNED-PDF READER =================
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
    """સ્કેન કરેલી PDF માંથી Gemini દ્વારા સીધા આંકડા અને વિગતો વાંચે છે."""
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
                    "Extract all exact text, order values (INR/USD/SAR), client names, execution timelines, financial tables, dates, and signatories from this official exchange filing PDF cleanly in plain text."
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


def extract_pdf_text(link, depth=0):
    if not link:
        return ""
    referer = get_official_referer(link)
    content, content_type = fetch_official_url_bytes(link, referer=referer)
    if not content:
        return ""

    ct = (content_type or "").lower()
    try:
        if "pdf" in ct or link.lower().endswith(".pdf") or content[:4] == b"%PDF":
            reader = PdfReader(io.BytesIO(content))
            extracted = [p.extract_text().strip() for p in reader.pages[:8] if p.extract_text()]
            full_txt = "\n".join(extracted).strip()
            if len(full_txt) >= 150:
                return full_txt[:14000]
            return ocr_scanned_pdf_with_gemini(content)

        if "sebi.gov.in" in link.lower() and depth < 1:
            html_text = content.decode("utf-8", errors="ignore")
            pdf_match = re.search(r'href=["\'](https?://[^"\']+\.pdf|/sebi_data/[^"\']+\.pdf)["\']', html_text, flags=re.I)
            if pdf_match:
                inner_pdf = pdf_match.group(1)
                if inner_pdf.startswith("/"):
                    inner_pdf = "https://www.sebi.gov.in" + inner_pdf
                return extract_pdf_text(inner_pdf, depth=depth + 1)
            clean_txt = strip_html(html_text)
            if len(clean_txt) > 500:
                return clean_txt[:9000]
    except Exception:
        pass
    return ""


# ================= HARD PYTHON VALIDATORS (ZERO AI TRUST) =================
def count_english_words(html_str):
    return len(re.findall(r"[A-Za-z0-9]+", strip_html(html_str)))


def script_stats(text, unicode_range):
    plain = strip_html(text)
    target_chars = len(re.findall(f"[{unicode_range}]", plain))
    latin_chars = len(re.findall(r"[A-Za-z]", plain))
    total_alpha = target_chars + latin_chars
    ratio = (target_chars / total_alpha) if total_alpha > 0 else 0.0
    return target_chars, ratio


def find_copyright_overlaps(source_text, article_html, ngram_size=12):
    if not source_text or len(source_text) < 200:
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

    gu_imp_c, gu_imp_r = script_stats(bundle.get("impact_gu", ""), r"\u0A80-\u0AFF")
    if gu_imp_c < 18 or gu_imp_r < 0.30:
        failures.append(f"impact_gu is NOT in Gujarati script (gu_chars={gu_imp_c}, ratio={gu_imp_r:.2f}).")

    qs_gu = bundle.get("quick_story_gu", [])
    if len(qs_gu) < 4:
        failures.append("quick_story_gu must have 4-5 Gujarati bullet points.")
    for idx, pt in enumerate(qs_gu, 1):
        c, r = script_stats(pt, r"\u0A80-\u0AFF")
        if c < 14 or r < 0.25:
            failures.append(f"quick_story_gu bullet #{idx} leaked into English.")

    gu_html = bundle.get("gujarati_html", "")
    gu_body_c, gu_body_r = script_stats(gu_html, r"\u0A80-\u0AFF")
    if gu_body_c < 850 or gu_body_r < 0.48:
        failures.append(f"gujarati_html too short or too much English (gu_chars={gu_body_c}, ratio={gu_body_r:.2f}).")
    for idx, h2_txt in enumerate(re.findall(r"<h2[^>]*>(.*?)</h2>", gu_html, flags=re.I | re.S), 1):
        c, r = script_stats(h2_txt, r"\u0A80-\u0AFF")
        if c < 6 or r < 0.25:
            failures.append(f"gujarati_html <h2> #{idx} must be in Gujarati script, not English.")

    hi_imp_c, hi_imp_r = script_stats(bundle.get("impact_hi", ""), r"\u0900-\u097F")
    if hi_imp_c < 18 or hi_imp_r < 0.30:
        failures.append(f"impact_hi is NOT in Hindi Devanagari script (hi_chars={hi_imp_c}, ratio={hi_imp_r:.2f}).")

    qs_hi = bundle.get("quick_story_hi", [])
    if len(qs_hi) < 4:
        failures.append("quick_story_hi must have 4-5 Hindi bullet points.")
    for idx, pt in enumerate(qs_hi, 1):
        c, r = script_stats(pt, r"\u0900-\u097F")
        if c < 14 or r < 0.25:
            failures.append(f"quick_story_hi bullet #{idx} leaked into English.")

    hi_html = bundle.get("hindi_html", "")
    hi_body_c, hi_body_r = script_stats(hi_html, r"\u0900-\u097F")
    if hi_body_c < 850 or hi_body_r < 0.48:
        failures.append(f"hindi_html too short or too much English (hi_chars={hi_body_c}, ratio={hi_body_r:.2f}).")
    for idx, h2_txt in enumerate(re.findall(r"<h2[^>]*>(.*?)</h2>", hi_html, flags=re.I | re.S), 1):
        c, r = script_stats(h2_txt, r"\u0900-\u097F")
        if c < 6 or r < 0.25:
            failures.append(f"hindi_html <h2> #{idx} must be in Hindi Devanagari script, not English.")

    en_html = bundle.get("english_html", "")
    en_words = count_english_words(en_html)
    if en_words < MIN_ENGLISH_WORDS:
        failures.append(f"english_html too short ({en_words} words; minimum {MIN_ENGLISH_WORDS} required).")
    if re.search(r"[\u0900-\u0D7F]", strip_html(en_html)):
        failures.append("english_html contains non-English Indic characters.")

    for field in ["gujarati_html", "hindi_html", "english_html"]:
        val = str(bundle.get(field, ""))
        if "**" in val or "##" in val or "|---" in val:
            failures.append(f"{field} contains raw markdown (** or ##). Use clean HTML tags only.")
        if "<table" not in val.lower():
            failures.append(f"{field} is missing the structured HTML <table> of verified details.")

    combined_low = " ".join([
        strip_html(en_html), strip_html(gu_html), strip_html(hi_html)
    ]).lower()
    found_cliches = [p for p in BANNED_AI_PHRASES if p in combined_low]
    if found_cliches:
        failures.append(f"Robotic/AI/RSS phrases detected: {found_cliches}. Rewrite naturally like a human reporter and use '-' for undisclosed table cells.")

    overlaps = find_copyright_overlaps(source_text, en_html, ngram_size=12)
    if overlaps:
        failures.append(f"Copyright overlap (12+ words matched source): {overlaps[:3]}.")

    short_comp = str(bundle.get("short_company_name", "")).strip()
    if len(short_comp) > 26:
        bundle["short_company_name"] = short_comp[:24].strip()

    seo_title = str(bundle.get("seo_title_en", "")).strip()
    if len(seo_title) < 35 or len(seo_title) > 85:
        failures.append(f"seo_title_en length ({len(seo_title)}) must be between 45 and 78 characters.")

    python_score = 100 if not failures else max(0, 100 - (len(failures) * 15))
    return python_score, failures


# ================= STRICT PRE-SCREENING GATE =================
def pre_screen_filing(source, title, summary, pdf_text, screener_info):
    prompt = f"""
You are the Managing Editor of a respected Indian financial newspaper.
Decide STRICTLY whether this official NSE/BSE/SEBI filing is genuine, material, high-impact stock market news worthy of a full research report.

SOURCE: {source}
TITLE: {title}
SUMMARY: {summary}
SCREENER MARKET CAP DATA: {json.dumps(screener_info)}
PDF EXCERPT:
{pdf_text[:3200] if pdf_text else "No PDF extracted"}

STRICT REJECTION RULES (REJECT WITHOUT HESITATION):
1. REJECT ROUTINE / MINOR FINES: Reject NSE/BSE fines for independent director vacancy, board composition (LODR Reg 17/18/19/20/21), or any minor compliance penalty below ₹5 Crore.
2. REJECT TRIVIAL / PERCHURAN FILINGS: Reject routine/tiny insider trades (below ₹1 Crore value), generic boilerplate annual report/BRSR/ESG rating links with no concrete financial highlights, routine board meetings without dividend/result/bonus/split/buyback/fund-raise agenda, or filings where PDF details are completely missing for an Order/Result.
3. LARGE CAP, MID CAP, OR SMALL CAP ONLY (>=₹500 Cr). Market-wide SEBI/NSE circulars or Sensex updates are eligible as "Market Wide".

Return ONLY valid JSON:
{{
  "is_eligible": true or false,
  "reject_reason": "Clear short reason if false, else empty",
  "company_name": "Official English Company Name",
  "short_company_name": "Clean short display name for thumbnail, max 20 chars",
  "cap_category": "Large Cap or Mid Cap or Small Cap or Market Wide or Micro Cap",
  "event_type": "RESULT or ORDER or BUYBACK or INSIDER_TRADING or CORPORATE_ACTION or BOARD_MEETING or SHAREHOLDING or ANNUAL_REPORT or BRSR_ESG or M_AND_A or REGULATORY or MARKET_INDEX or IPO or IMPORTANT_UPDATE"
}}
"""
    raw = call_gemini_json(prompt, temperature=0.1, models=SCREEN_MODELS)
    return json.loads(raw)


# ================= CLEAN EDITORIAL THUMBNAIL ENGINE =================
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


def create_local_thumbnail(short_company_name, headline_short, event_type, cap_category, source_name, file_hash):
    W, H = 1280, 720
    base = Image.new("RGBA", (W, H), (245, 247, 250, 255))
    draw = ImageDraw.Draw(base)

    _, badge_text = EVENT_DISPLAY_MAP.get(event_type, ("Exchange Filing", "EXCHANGE FILING"))
    accent, glow = (15, 118, 110, 255), (20, 184, 166, 55)
    if event_type in ("REGULATORY", "INSIDER_TRADING"):
        accent, glow = (29, 78, 216, 255), (59, 130, 246, 55)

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

    clean_hl = " ".join(re.sub(r"[^\x20-\x7E₹]", "", headline_short).split())
    font_hl, hl_lines = fit_single_or_two_line_title(draw, clean_hl, MAX_TEXT_W, start_size=38, min_size=26, max_lines=3)
    for hl in hl_lines:
        draw.text((TEXT_X, y_cur), hl, fill=(51, 65, 85, 255), font=font_hl)
        hb = draw.textbbox((0, 0), hl, font=font_hl)
        y_cur += (hb[3] - hb[1]) + 16

    font_meta = load_font(22)
    date_str = get_ist_now().strftime("%d %b %Y").upper()
    draw.text((TEXT_X, CARD_B - 62), f"EQUITY RESEARCH DESK   •   {date_str}", fill=(100, 116, 139, 255), font=font_meta)

    draw.rounded_rectangle([715, 610, 1238, 678], radius=20, fill=(15, 23, 42, 255))
    font_brand = load_font(30)
    bb = draw.textbbox((0, 0), "MARKET MUNAFA", font=font_brand)
    draw.text((715 + (523 - (bb[2] - bb[0])) // 2, 628), "MARKET MUNAFA", fill=(255, 255, 255, 255), font=font_brand)

    if os.path.exists(AUTHOR_IMG_PATH):
        author = Image.open(AUTHOR_IMG_PATH)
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


# ================= SEPARATE ORGANIC MULTILINGUAL PIPELINE =================
def wrap_tables_for_mobile(html_str):
    """મોબાઈલમાં કોઈ પણ ટેબલ કપાય નહીં તે માટે ઓટોમેટિક સ્ક્રોલ રેપર ઉમેરે છે."""
    return re.sub(
        r"(<table\b.*?</table>)",
        r'<div class="mm-table-wrap">\1</div>',
        str(html_str or ""),
        flags=re.IGNORECASE | re.DOTALL,
    )


def get_event_specific_instructions(event_type):
    base_table_rule = (
        "CRITICAL TABLE RULE: ALWAYS use a clean 2-COLUMN vertical HTML <table> (`Parameter` | `Details`). "
        "NEVER write 'Not disclosed in RSS', 'Not mentioned in initial notification', or 'Awaiting details'. "
        "If any detail is genuinely not disclosed by the company in the filing, simply put `-` (a single dash) in that cell!"
    )
    if event_type == "RESULT":
        return f"""
{base_table_rule}
MANDATORY RESULT DETAILS:
- Include exact verified numbers: Revenue (₹ Cr/Lakh) + YoY% & QoQ%, Net Profit/PAT + YoY% & QoQ%, EBITDA & Margin%, EPS (₹), Dividend, and Consolidated/Standalone basis. Use `-` if any metric is not disclosed.
"""
    if event_type == "ORDER":
        return f"""
{base_table_rule}
MANDATORY ORDER / CONTRACT DETAILS:
- Include exact points: Order Value (₹ Cr/Lakh/USD/SAR), Client / Awarding Authority, Domestic or International, Scope of Work, Execution Timeline, and Related-Party Disclosure. Use `-` if any field is not disclosed.
"""
    if event_type == "INSIDER_TRADING":
        return f"""
{base_table_rule}
MANDATORY INSIDER TRADING DETAILS:
- Include: Name & Category of Person, Transaction Type, Number of Shares, Transaction Value (₹ Cr/Lakh), Mode, and Pre vs Post Shareholding %. Use `-` if not disclosed.
"""
    if event_type == "BUYBACK":
        return f"""
{base_table_rule}
MANDATORY BUYBACK DETAILS:
- Include: Buyback Route, Shares Bought Back, Buyback Price (₹), Total Outlay (₹ Cr), and Completion %. Use `-` if not disclosed.
"""
    return f"""
{base_table_rule}
MANDATORY FILING DETAILS:
- Include key parameters (Company/Entity, Category, Key Metric/Order/Action, Effective/Record Date, Key Terms). Use `-` if any field is not disclosed.
"""


def step1_write_organic_english(filing_context, company_name, short_company_name, cap_category, event_type):
    event_rules = get_event_specific_instructions(event_type)
    prompt = f"""
You are a veteran Mumbai stock market reporter writing breaking news for Moneycontrol / Mint.
Write a 100% HUMAN, natural, copyright-free Indian English news report based ONLY on the official exchange filing below.

{filing_context}
{event_rules}

HUMAN JOURNALISM & GOOGLE NEWS #1 RANKING RULES:
1. THINK & WRITE LIKE A REAL HUMAN REPORTER: Start directly with the biggest news hook in sentence 1 (Company name + exact ₹ value / key action + why it matters). Vary sentence lengths naturally. Zero robotic intros, zero AI filler, zero hype, zero buy/sell/hold advice.
2. NEVER MENTION 'RSS', 'RSS summary', 'PDF', 'initial notification', or 'automated feed'. Write as if you read the exchange filing directly on NSE/BSE.
3. MISSING DATA = `-`: In the 2-column HTML table, if any detail is not disclosed in the filing, put ONLY `-` (a single dash). Never write excuses like 'Not disclosed in initial summary'.
4. UNIQUE, STORY-SPECIFIC `<h2>` HEADINGS: NEVER use generic template headings like 'Breakdown of the Exchange Filing' or 'Business and Sector Context'! Write 3 fresh, keyword-rich, story-specific `<h2>` headings tailored to {short_company_name} and this exact news.
5. WORD COUNT: Write 450 to 680 words (strict minimum 400 words) of genuine substance in `english_html`. Never add artificial fluff just to stretch word count.
6. ZERO COPYRIGHT OVERLAP: Paraphrase every sentence in your own crisp journalistic words.
7. CLEAN HTML ONLY (`<h2>`, `<h3>`, `<p>`, `<table>`, `<thead>`, `<tbody>`, `<tr>`, `<th>`, `<td>`, `<ul>`, `<li>`, `<strong>`). Zero markdown (`**` or `##`).

Return ONLY valid JSON:
{{
  "seo_title_en": "High-CTR Google News headline with company name and key ₹ figure/action (56-74 chars)",
  "meta_description": "Crisp 145-155 char English meta summary",
  "company_name": "{company_name}",
  "short_company_name": "{short_company_name}",
  "thumb_headline": "Short crisp 4-6 word factual English headline for thumbnail",
  "tags": ["Stock Market", "{cap_category}", "{short_company_name}", "NSE", "BSE"],
  "impact_en": "1 calm, factual sentence summarizing the key disclosure.",
  "quick_story_en": ["Fact-rich crisp bullet 1", "Bullet 2", "Bullet 3", "Bullet 4"],
  "faqs_schema": [
    {{"q": "Natural Google search question 1?", "a": "Direct 2-sentence factual answer."}},
    {{"q": "Natural Google search question 2?", "a": "Direct 2-sentence factual answer."}},
    {{"q": "Natural Google search question 3?", "a": "Direct 2-sentence factual answer."}}
  ],
  "english_html": "Complete 450-680 word human-written Indian English HTML article."
}}
"""
    raw = call_gemini_json(prompt, temperature=0.35, models=WRITE_MODELS)
    return json.loads(raw)


def step2_write_native_language(en_data, target_lang_name, lang_code, company_name, short_company_name):
    style_ref = (
        "Divya Bhaskar Business / Gujarat Samachar Business (natural everyday Gujarati used by Gujarati investors today — never literal robotic translation)"
        if lang_code == "gu"
        else "Mint Hindi / Economic Times Hindi (natural fluent Hindi used by Indian market readers today — never literal robotic translation)"
    )
    prompt = f"""
You are a veteran native {target_lang_name} financial journalist writing in the crisp, human newspaper style of {style_ref}.
Rewrite the verified English stock report below into 100% authentic, fluent, human-sounding {target_lang_name}.

CRITICAL HUMAN & SCRIPT RULES:
1. WRITE EVERY SENTENCE, EVERY UNIQUE `<h2>` HEADING, AND EVERY TABLE HEADER (`<th>` & Parameter labels) IN NATURAL {target_lang_name} SCRIPT.
2. SOUND 100% HUMAN: Do NOT translate word-for-word from English. Write the way a senior {target_lang_name} business desk editor speaks and writes today.
3. MISSING DATA = `-`: If any cell in the 2-column table has `-` or is undisclosed, keep it strictly as `-` (a single dash). NEVER write 'RSS સારાંશમાં નથી' or 'પ્રાથમિક નોટિફિકેશનમાં નથી'.
4. PRESERVE ENGLISH DIGITS & COMPANY/SHARE NAMES ONLY:
   - Keep ALL numbers in English digits (`0-9`, e.g., `₹1,140 Crore`, `14.5%`).
   - Keep company names and standard acronyms in English (`{company_name}`, `{short_company_name}`, `NSE`, `BSE`, `SEBI`, `PAT`, `EBITDA`, `EPS`, `IPO`).
5. KEEP 100% OF FACTS, NUMBERS & 2-COLUMN HTML TABLE (450-680 words). Strictly neutral — NO buy/sell advice.
6. CLEAN HTML ONLY. Zero markdown (`**` or `##`).

VERIFIED ENGLISH REPORT:
{json.dumps({
    "impact_en": en_data["impact_en"],
    "quick_story_en": en_data["quick_story_en"],
    "english_html": en_data["english_html"]
}, ensure_ascii=False)}

Return ONLY valid JSON with these exact 3 keys:
{{
  "impact_{lang_code}": "1 crisp neutral {target_lang_name} sentence",
  "quick_story_{lang_code}": ["Natural {target_lang_name} bullet 1", "Bullet 2", "Bullet 3", "Bullet 4"],
  "{target_lang_name.lower()}_html": "Complete 450-680 word human-written {target_lang_name} HTML article with 2-column table, story-specific {target_lang_name} H2 headings, and 3 FAQs."
}}
"""
    raw = call_gemini_json(prompt, temperature=0.3, models=WRITE_MODELS)
    return enforce_english_digits(json.loads(raw))


def step3_editorial_audit_and_fix(bundle, filing_context, python_failures):
    failure_block = (
        "CRITICAL HARD ERRORS DETECTED BY AUTOMATED CODE GATE (MUST FIX ALL 100%):\n- " + "\n- ".join(python_failures)
        if python_failures else "Automated Python Gate passed 100/100! Now do a ruthless human-editor audit for factual perfection, authentic non-AI voice, SEBI-neutrality, and crisp readability."
    )

    prompt = f"""
You are the Ruthless Chief Editor & Fact-Checker of 'Market Munafa'.
Inspect this complete trilingual article JSON against the Official Exchange Filing and FIX EVERY SINGLE ERROR so the article reads 100% like it was written by a senior human financial journalist — ZERO AI feel.

{filing_context}

{failure_block}

STRICT 100-POINT EDITORIAL AUDIT CHECKLIST:
1. FACTUAL PERFECTION: Cross-check every ₹ figure, percentage, client name, and timeline against the official filing. Zero hallucination.
2. ZERO AI FEEL (100% HUMAN VOICE): Eliminate any robotic transitions, repetitive phrasing, textbook/translated Gujarati or Hindi, or generic filler. Every paragraph must read like Moneycontrol / Divya Bhaskar / Mint Hindi.
3. LANGUAGE PURITY: Gujarati and Hindi sections (including unique H2 headings and table headers) MUST be fluent native script. Replace any 'RSS' or 'initial notification' mentions with clean `-` in table cells.
4. ZERO COPYRIGHT OVERLAP: Rewrite any flagged phrase completely in fresh journalistic words so it does not match the filing verbatim. Keep `english_html` >= 400 words of crisp substance (no filler).
5. 2-COLUMN MOBILE TABLE & CLEAN HTML: Ensure all 3 languages have a clean 2-column HTML `<table>`, zero markdown (`**` or `##`).
6. STRICT HONEST SCORING: Give `"editor_score": 100` ONLY if every single check is 100% flawless and genuinely human-written after your fixes.

Return ONLY valid JSON containing ALL keys of the input bundle PLUS `"editor_score"` (int 0-100) and `"issues_found"` (list).

CURRENT ARTICLE BUNDLE:
{json.dumps(bundle, ensure_ascii=False)}
"""
    raw = call_gemini_json(prompt, temperature=0.1, models=WRITE_MODELS)
    return enforce_english_digits(json.loads(raw))


def generate_and_verify_200_percent(source, title, summary, pdf_text, company_name, short_company_name, cap_category, mcap_cr, event_type):
    mcap_note = f"₹{mcap_cr:,.0f} Crore ({cap_category})" if mcap_cr else cap_category
    today_str = get_ist_now().strftime("%B %d, %Y")
    filing_context = f"""
Date: {today_str}
Source: {source}
Company: {company_name} (Short Name: {short_company_name})
Market Cap: {mcap_note}
Event Type: {event_type}
Title: {title}
Summary: {summary}
Official Document Full Text:
{pdf_text if pdf_text else "Document text unavailable; strictly rely on verified filing facts and use '-' for undisclosed cells."}
"""

    print("   ✍️ Step 1/3: Writing organic English editorial report...")
    en_data = step1_write_organic_english(filing_context, company_name, short_company_name, cap_category, event_type)
    time.sleep(1.5)

    print("   ✍️ Step 2/3: Writing native Gujarati editorial report...")
    gu_data = step2_write_native_language(en_data, "Gujarati", "gu", company_name, short_company_name)
    time.sleep(1.5)

    print("   ✍️ Step 3/3: Writing native Hindi editorial report...")
    hi_data = step2_write_native_language(en_data, "Hindi", "hi", company_name, short_company_name)
    time.sleep(1.5)

    bundle = {**en_data, **gu_data, **hi_data}
    bundle = enforce_english_digits(bundle)
    source_blob = f"{summary}\n{pdf_text}"

    for rnd in range(1, MAX_FIX_ROUNDS + 1):
        py_score, py_failures = run_hard_python_gate(bundle, source_blob)
        print(f"   🔎 Audit Round {rnd}/{MAX_FIX_ROUNDS} | Pre-Fix Python Gate: {py_score}/100 | Failures: {len(py_failures)}")

        audited = step3_editorial_audit_and_fix(bundle, filing_context, py_failures)
        editor_score = int(audited.get("editor_score", 0))
        issues_found = audited.get("issues_found", [])

        post_py_score, post_py_failures = run_hard_python_gate(audited, source_blob)
        total_score = post_py_score + editor_score
        print(f"   📊 Round {rnd} Result -> Python: {post_py_score}/100 + Editor: {editor_score}/100 = {total_score}/200")
        if post_py_failures:
            print(f"      ❌ Remaining Python Errors: {post_py_failures[:3]}")
        if issues_found:
            print(f"      📝 Editor Notes: {issues_found[:3]}")

        if total_score >= REQUIRED_TOTAL_SCORE and post_py_score == 100 and editor_score == 100 and not post_py_failures:
            print("   ✅ PASSED 200/200 ZERO-ERROR HUMAN QUALITY GATE!")
            audited["english_html"] = wrap_tables_for_mobile(audited["english_html"])
            audited["gujarati_html"] = wrap_tables_for_mobile(audited["gujarati_html"])
            audited["hindi_html"] = wrap_tables_for_mobile(audited["hindi_html"])
            return audited

        bundle = {k: v for k, v in audited.items() if k not in ("editor_score", "issues_found")}
        time.sleep(2)

    raise ValueError(f"Article strictly REJECTED: Failed to achieve {REQUIRED_TOTAL_SCORE}/200 zero-defect score after {MAX_FIX_ROUNDS} rounds.")


# ================= CLEAN NEWSPAPER-STYLE HTML BUILDER =================
def render_quick_story_box(points, heading, accent_color):
    items_html = "".join(f"<li style='margin-bottom:9px; padding-left:4px;'>{pt}</li>" for pt in points)
    return f"""
    <div style="background:#f8fafc; border:1px solid #e2e8f0; border-left:4px solid {accent_color}; border-radius:8px; padding:16px 20px; margin-bottom:22px;">
      <div style="font-size:16.5px; font-weight:800; color:#0f172a; margin-bottom:10px; letter-spacing:0.2px;">{heading}</div>
      <ul style="margin:0; padding-left:20px; font-size:15px; color:#1e293b; line-height:1.75;">{items_html}</ul>
    </div>
    """


def render_impact_box(label, text, accent_color):
    return f"""
    <div style="background:#ffffff; border:1px solid #e2e8f0; border-left:4px solid {accent_color}; padding:13px 16px; border-radius:6px; margin-bottom:18px; font-size:15px; color:#1e293b;">
      <strong style="color:#0f172a;">{label}:</strong> {text}
    </div>
    """


def render_screener_snapshot(screener_info):
    if not screener_info or not screener_info.get("found"):
        return ""
    rows = []
    if screener_info.get("mcap_cr") is not None:
        rows.append(("Market Cap", f"₹{screener_info['mcap_cr']:,.0f} Cr ({screener_info.get('category', '')})"))
    if screener_info.get("cmp") is not None:
        rows.append(("Current Price (Ref)", f"₹{screener_info['cmp']:,.2f}"))
    if screener_info.get("high_52w") is not None and screener_info.get("low_52w") is not None:
        rows.append(("52-Week High / Low", f"₹{screener_info['high_52w']:,.2f} / ₹{screener_info['low_52w']:,.2f}"))
    if screener_info.get("pe") is not None:
        rows.append(("Stock P/E", f"{screener_info['pe']:.1f}"))
    if screener_info.get("roe") is not None:
        rows.append(("ROE", f"{screener_info['roe']:.1f}%"))
    if screener_info.get("roce") is not None:
        rows.append(("ROCE", f"{screener_info['roce']:.1f}%"))

    if len(rows) < 2:
        return ""

    tr_html = "".join(f"<tr><td><strong>{k}</strong></td><td>{v}</td></tr>" for k, v in rows)
    return f"""
    <div style="margin:20px 0 22px 0;">
      <div style="font-size:15.5px; font-weight:800; color:#0f172a; margin-bottom:8px;">Company Key Financial Snapshot (Public Data Reference)</div>
      <div class="mm-table-wrap">
        <table>
          <thead><tr><th>Metric</th><th>Latest Available Figure</th></tr></thead>
          <tbody>{tr_html}</tbody>
        </table>
      </div>
    </div>
    """


def build_article_html(data, source_name, cap_category, screener_info, event_type, official_link, related_posts, uid_short):
    accent_color = "#0f766e"
    event_label, _ = EVENT_DISPLAY_MAP.get(event_type, ("Exchange Filing", "EXCHANGE FILING"))
    mcap_cr = screener_info.get("mcap_cr") if screener_info else None

    now_ist = get_ist_now()
    now_iso = now_ist.isoformat(timespec="seconds")
    ist_display = now_ist.strftime("%B %d, %Y, %I:%M %p IST")
    mcap_text = f"{cap_category} (₹{mcap_cr:,.0f} Cr)" if mcap_cr else cap_category
    hero_placeholder = "__MM_THUMB_URL__"

    news_schema = json.dumps({
        "@context": "https://schema.org",
        "@type": "NewsArticle",
        "headline": data["seo_title_en"],
        "description": data.get("meta_description", data["seo_title_en"]),
        "keywords": ", ".join(data.get("tags", [])),
        "articleSection": "Indian Stock Market",
        "inLanguage": "en-IN",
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

    faq_items = data.get("faqs_schema", [])
    faq_schema_tag = ""
    if faq_items:
        faq_schema = json.dumps({
            "@context": "https://schema.org",
            "@type": "FAQPage",
            "mainEntity": [
                {
                    "@type": "Question",
                    "name": f.get("q", ""),
                    "acceptedAnswer": {"@type": "Answer", "text": f.get("a", "")}
                }
                for f in faq_items if f.get("q") and f.get("a")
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
        <li style="margin-bottom:6px;"><a href="{BLOG_BASE_URL}/tools.html#research" style="color:#0f766e; font-weight:700; text-decoration:none;">Free Stock Research Tool &amp; Fundamental Data Check</a></li>
        <li><a href="{BLOG_BASE_URL}/tools.html" style="color:#1d4ed8; font-weight:600; text-decoration:none;">Stock Average, Pivot Point, SIP &amp; Profit/Loss Calculators</a></li>
      </ul>
    </div>
    """

    snapshot_html = render_screener_snapshot(screener_info)
    esc_title = html.escape(data["seo_title_en"], quote=True)

    return f"""
<script type="application/ld+json">{news_schema}</script>
{faq_schema_tag}

<article id="mm-post-{uid_short}" style="font-family: 'Noto Sans Gujarati', 'Noto Sans Devanagari', 'Segoe UI', Roboto, Arial, sans-serif; line-height: 1.85; color: #1e293b;">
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
  </figure>

  <div style="display:flex; flex-wrap:wrap; gap:8px; justify-content:center; align-items:center; font-size:13.5px; color:#475569; background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:10px 14px; margin-bottom:14px;">
    <span><strong>Source:</strong> {html.escape(source_name)}</span>
    <span>•</span>
    <span><strong>Category:</strong> {html.escape(mcap_text)}</span>
    <span>•</span>
    <span><strong>Filing Type:</strong> <span style="color:{accent_color}; font-weight:700;">{html.escape(event_label)}</span></span>
  </div>

  <p style="font-size:13px; color:#64748b; text-align:center; margin:0 0 16px 0;">
    Updated: <time datetime="{now_iso}">{ist_display}</time> &nbsp;|&nbsp; By {html.escape(AUTHOR_NAME)} (Market Munafa Desk)
  </p>

  <div class="mm-langbar" style="display:flex; gap:10px; justify-content:center; margin-bottom:22px; flex-wrap:wrap;">
    <button type="button" class="mm-lbtn" onclick="switchLang_{uid_short}('en')" id="btn-{uid_short}-en" style="padding:9px 22px; border:1px solid #0f172a; border-radius:6px; background:#0f172a; color:#fff; font-weight:700; cursor:pointer;">English</button>
    <button type="button" class="mm-lbtn" onclick="switchLang_{uid_short}('gu')" id="btn-{uid_short}-gu" style="padding:9px 22px; border:1px solid #cbd5e1; border-radius:6px; background:#ffffff; color:#0f172a; font-weight:700; cursor:pointer;">ગુજરાતી</button>
    <button type="button" class="mm-lbtn" onclick="switchLang_{uid_short}('hi')" id="btn-{uid_short}-hi" style="padding:9px 22px; border:1px solid #cbd5e1; border-radius:6px; background:#ffffff; color:#0f172a; font-weight:700; cursor:pointer;">हिन्दी</button>
  </div>

  <div id="lang-{uid_short}-en" class="mm-lang-pane" data-lang="en" lang="en" style="display:block;">
    {render_impact_box("Key Filing Summary", data.get("impact_en", ""), accent_color)}
    {render_quick_story_box(data.get("quick_story_en", []), "Key Highlights at a Glance", accent_color)}
    {data['english_html']}
  </div>

  <div id="lang-{uid_short}-gu" class="mm-lang-pane" data-lang="gu" lang="gu" style="display:none;" hidden="hidden">
    {render_impact_box("ફાઈલિંગનો મુખ્ય સારાંશ", data.get("impact_gu", ""), accent_color)}
    {render_quick_story_box(data.get("quick_story_gu", []), "એક નજરમાં મુખ્ય બાબતો", accent_color)}
    {data['gujarati_html']}
  </div>

  <div id="lang-{uid_short}-hi" class="mm-lang-pane" data-lang="hi" lang="hi" style="display:none;" hidden="hidden">
    {render_impact_box("फाइलिंग का मुख्य सारांश", data.get("impact_hi", ""), accent_color)}
    {render_quick_story_box(data.get("quick_story_hi", []), "एक नज़र में मुख्य बातें", accent_color)}
    {data['hindi_html']}
  </div>

  {snapshot_html}
  {related_html}

  <hr style="margin:24px 0; border:0; border-top:1px solid #e2e8f0;" />
  <div style="background:#f8fafc; padding:14px 16px; border-radius:8px; border:1px solid #e2e8f0; font-size:13px; color:#475569; line-height:1.65;">
    <strong>Official Reference:</strong> <a href="{html.escape(official_link, quote=True)}" target="_blank" rel="nofollow noopener">{html.escape(source_name)} Filing Document</a><br/>
    <strong>Disclaimer:</strong> This report is based on official exchange disclosures (NSE/BSE/SEBI) and public financial data for informational and educational purposes only. It is not SEBI-registered investment advice; consult a SEBI-registered advisor before making any investment decision.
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
    published_count = 0
    processed_companies_this_run = set()

    print(f"⏱️ Gemini Quota Remaining Today: {GEMINI_LIMITER.remaining_today()}/{GEMINI_MAX_PER_DAY} (Cap: {GEMINI_MAX_PER_MINUTE}/min)")

    all_today_candidates = []
    for feed_info in FEEDS:
        print(f"📡 Scanning today's official filings from: {feed_info['name']}...")
        parsed = fetch_official_feed(feed_info)
        if not parsed:
            continue

        for entry in parsed.entries[:150]:
            if not is_today_ist(entry):
                continue
            title = strip_html(entry.get("title", "")).strip()
            link = entry.get("link", "").strip()
            summary = strip_html(entry.get("summary", "") or entry.get("description", ""))

            if not title or not link or not is_important_news(title, summary, feed_info["name"]):
                continue

            uid = hashlib.md5(f"{title}|{link}".encode()).hexdigest()
            if uid in history_keys:
                continue

            all_today_candidates.append({
                "source": feed_info["name"],
                "title": title,
                "link": link,
                "summary": summary,
                "uid": uid,
                "dt": get_entry_dt(entry),
            })

    all_today_candidates.sort(key=lambda x: x["dt"], reverse=True)
    print(f"🔎 Found {len(all_today_candidates)} today's official candidate filings across all {len(FEEDS)} feeds.")

    for item in all_today_candidates:
        if published_count >= MAX_POSTS_PER_RUN:
            print(f"ℹ️ Reached per-run limit ({MAX_POSTS_PER_RUN}).")
            break

        if not GEMINI_LIMITER.can_call():
            print(f"🛑 Daily Gemini limit ({GEMINI_MAX_PER_DAY}/day) reached. Stopping run cleanly.")
            break

        title, link, summary, source, uid = item["title"], item["link"], item["summary"], item["source"], item["uid"]
        is_market_wide = source in MARKET_WIDE_SOURCES
        raw_company = source if is_market_wide else extract_company_prefix_from_title(title)
        prelim_event = detect_event_type(title, summary, source=source)
        prelim_key = normalize_company_day_key(title[:45] if is_market_wide else raw_company, prelim_event)
        comp_only_key = normalize_company_day_key(title[:45] if is_market_wide else raw_company, "ANY")

        if uid in history_keys or prelim_key in history_keys or comp_only_key in processed_companies_this_run:
            continue

        # Early check before spending Screener / Gemini quota
        if not is_market_wide and is_company_posted_today([raw_company], recent_posts):
            print(f"⏭️ Already posted on website today (saved quota): {raw_company}")
            history_keys.add(uid)
            history["keys"].append(uid)
            save_history(history)
            continue

        processed_companies_this_run.add(comp_only_key)
        print(f"\n🔥 Checking [{source} | {item['dt'].strftime('%I:%M %p IST')}]: {title}")
        try:
            screener_info = {"found": False, "mcap_cr": None, "category": "Market Wide", "screener_name": source}
            if not is_market_wide:
                screener_info = get_market_cap_info(raw_company)
                if screener_info["found"] and screener_info["mcap_cr"] is not None:
                    print(f"   💹 Market Cap: ₹{screener_info['mcap_cr']:,.0f} Cr ({screener_info['category']})")
                    if screener_info["mcap_cr"] < MIN_MARKET_CAP_CR:
                        print(f"   ⏭️ Skipped Micro-Cap/SME (< ₹{MIN_MARKET_CAP_CR:.0f} Cr).")
                        history_keys.add(uid)
                        history["keys"].append(uid)
                        save_history(history)
                        continue

            pdf_text = extract_pdf_text(link)
            print(f"   📄 Extracted {len(pdf_text)} chars from official PDF/Document.")

            if any(bad in pdf_text[:2500].lower() for bad in ["shortfall of independent", "composition of the board", "composition of board", "regulation 17(1)"]):
                print("   ⏭️ Skipped routine board composition / independent director compliance fine.")
                history_keys.add(uid)
                history["keys"].append(uid)
                save_history(history)
                continue

            screen = pre_screen_filing(source, title, summary, pdf_text, screener_info)
            if not screen.get("is_eligible"):
                print(f"   ⏭️ Skipped by Materiality Gate: {screen.get('reject_reason', 'Not high impact')}")
                history_keys.add(uid)
                history["keys"].append(uid)
                save_history(history)
                continue

            company_name = screen.get("company_name") or screener_info.get("screener_name") or raw_company
            short_company_name = (screen.get("short_company_name") or company_name).strip()[:22]
            cap_category = "Market Wide" if is_market_wide else (
                screener_info["category"] if screener_info["found"] else screen.get("cap_category", "Small Cap")
            )
            if not is_market_wide and cap_category.lower() in ("micro cap", "sme", "unknown"):
                print(f"   ⏭️ Skipped ineligible cap category: {cap_category}")
                history_keys.add(uid)
                history["keys"].append(uid)
                save_history(history)
                continue

            event_type = screen.get("event_type") or detect_event_type(title, summary, pdf_text, source=source)

            if event_type in ("ORDER", "RESULT") and len(pdf_text) < 120:
                print(f"   ⏭️ Skipped {event_type} filing because official PDF details could not be extracted.")
                continue

            final_comp_key = normalize_company_day_key(title[:45] if is_market_wide else company_name, event_type)
            if final_comp_key in history_keys:
                print(f"   ⏭️ Already posted today ({final_comp_key}).")
                history_keys.add(uid)
                history["keys"].append(uid)
                save_history(history)
                continue

            # Pre-write duplicate check to avoid wasting 4+ Gemini calls
            if not is_market_wide and is_company_posted_today([company_name, short_company_name, raw_company], recent_posts):
                print(f"   ⏭️ Skipped duplicate already on website (saved Gemini quota): {company_name}")
                history_keys.update([uid, final_comp_key])
                history["keys"].extend([uid, final_comp_key])
                save_history(history)
                continue

            article_data = generate_and_verify_200_percent(
                source, title, summary, pdf_text,
                company_name, short_company_name, cap_category,
                screener_info.get("mcap_cr"), event_type
            )

            if is_duplicate_post(article_data["company_name"], article_data["seo_title_en"], recent_posts, history_titles, is_market_wide=is_market_wide):
                print(f"   ⏭️ Skipped duplicate already on website: {article_data['company_name']}")
                history_keys.update([uid, final_comp_key])
                history["keys"].extend([uid, final_comp_key])
                save_history(history)
                continue

            local_thumb_path = create_local_thumbnail(
                article_data.get("short_company_name", short_company_name),
                article_data["thumb_headline"],
                event_type,
                cap_category,
                source,
                uid[:10],
            )

            site_labels = []
            if event_type == "RESULT":
                site_labels.append("STOCKS RESULT")
            elif event_type == "IPO":
                site_labels.append("IPO")
            site_labels.append("MARKET NEWS")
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
                screener_info, event_type, link, related_posts, uid[:8]
            )

            meta_desc = article_data.get("meta_description") or article_data.get("impact_en") or article_data["seo_title_en"]
            post_url = publish_to_website(
                title=article_data["seo_title_en"],
                article_html=post_html,
                labels=clean_labels[:3],
                meta_desc=meta_desc,
                thumb_url="",
                local_thumb_path=local_thumb_path,
            )
            print(f"   ✅ Published on marketmunafa.com (200/200 Verified): {post_url}")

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

    print(f"\n🎉 Done. Total 200/200 verified official posts published on website: {published_count}")


if __name__ == "__main__":
    main()
