"""
news_photo_thumb.py — 100% Copyright-Safe, Non-Repeating Editorial 1280x720 Thumbnail Engine
=============================================================================================
Used across all Market Munafa bots:
  - market_pulse_bot.py
  - SACHIN_NEWS.PY (Order Wins)
  - bse_pdf_bot.py (Quarterly Results)
  - Intraday_bot.py (Nifty & Bank Nifty Pivots)

Copyright & AdSense / Google Discover Safety Rules:
  1. Pexels Official API (PEXELS_API_KEY) — Free Commercial Pexels License (no attribution required).
  2. Pixabay Official API (PIXABAY_API_KEY, optional) — Free Commercial Pixabay Content License.
  3. Wikimedia Commons API — STRICTLY filtered to CC0 / Public Domain ONLY (rejects CC-BY, CC-BY-SA,
     Fair Use, and all copyrighted/attribution-restricted images).
  4. Local Original Editorial Canvas Fallback (6 rotating themes) — 100% original generated graphic.
  5. Persistent Anti-Repeat History (.used_thumb_photos.json) — remembers last 250 used photo IDs
     and rotates search pages & queries so every post gets a fresh, unique real photo.
"""

import hashlib
import io
import json
import math
import os
import random
import re
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFont

IST_TZ = timezone(timedelta(hours=5, minutes=30))
THUMB_DIR = os.getenv("THUMBNAIL_DIR", "thumbnails").strip() or "thumbnails"
USED_PHOTOS_STATE_FILE = os.getenv("USED_THUMB_PHOTOS_FILE", ".used_thumb_photos.json").strip() or ".used_thumb_photos.json"
MAX_REMEMBERED_PHOTOS = 250
THUMB_W, THUMB_H = 1280, 720

HTTP_HEADERS = {
    "User-Agent": "MarketMunafaEditorialBot/2.0 (https://marketmunafa.com; editorial-thumbnails)",
    "Accept": "application/json, image/*;q=0.9, */*;q=0.8",
}

# Rich, multi-angle sector photo query pools (6-8 distinct visual angles per sector for daily freshness)
SECTOR_QUERY_POOLS = [
    ("credit_card", r"\b(credit\s*card|debit\s*card|lounge|cashback|rupay|visa|mastercard|card\s+rules?)\b", [
        "credit card contactless payment terminal",
        "online shopping credit card laptop desk",
        "leather wallet bank cards finance",
        "payment card smartphone digital banking",
        "modern retail checkout card payment",
        "personal finance budget bank cards",
    ]),
    ("home_loan", r"\b(home\s*loan|housing\s*loan|mortgage|mclr|fd\s*rate|fixed\s*deposit|interest\s*rate|emi)\b", [
        "house keys mortgage contract calculator desk",
        "modern residential apartments architecture exterior",
        "coins jar savings interest rate growth",
        "real estate keys home finance planning",
        "architectural modern home building daylight",
        "financial planning loan paperwork pen desk",
    ]),
    ("banking_rbi", r"\b(rbi|reserve\s+bank|repo\s+rate|mpc|sbi|hdfc|icici|pnb|bank\s+of\s+baroda|union\s+bank|idfc|axis\s+bank|kotak|gramin\s+bank|bank\s+merger|npa|banking)\b", [
        "classical bank building columns architecture",
        "indian rupee currency notes finance",
        "modern corporate bank glass tower skyline",
        "mobile banking smartphone finance desk",
        "executive boardroom financial meeting room",
        "economic policy documents pen calculator",
        "city financial district skyscrapers daylight",
    ]),
    ("gold_silver", r"\b(gold|silver|bullion|comex|mcx|jewel|precious\s+metal|sona|chandi)\b", [
        "gold bullion bars vault finance",
        "gold coins stack investment macro",
        "silver bullion bars precious metal",
        "gold jewelry luxury coins macro",
        "precious metals investment finance desk",
        "shiny gold ingots dark background",
    ]),
    ("crude_oil", r"\b(crude|brent|wti|oil|petroleum|ongc|bpcl|hpcl|ioc|refinery|gas)\b", [
        "oil refinery industrial sunset towers",
        "offshore oil rig ocean energy",
        "petroleum storage tanks energy sector",
        "natural gas pipeline industrial facility",
        "energy sector industrial plant twilight",
    ]),
    ("solar_power", r"\b(solar|wind|renewable|power|grid|transmission|substation|transformer|ntpc|tata\s+power|adani\s+green|energy)\b", [
        "solar panel farm sunlight renewable energy",
        "wind turbines clean energy landscape",
        "high voltage power transmission towers",
        "hydroelectric dam power generation plant",
        "modern electrical substation grid infrastructure",
        "solar photovoltaic array aerial view",
    ]),
    ("rail_metro", r"\b(rail|railway|metro|rvnl|irfc|irctc|train|locomotive|track|signalling|station)\b", [
        "modern express train railway bridge",
        "elevated metro rail train city",
        "railway tracks station infrastructure",
        "high speed passenger train motion",
        "rail transport freight corridor",
    ]),
    ("defence", r"\b(defence|defense|hal|bel|bdl|mazagon|shipyard|navy|aircraft|aerospace|missile|radar|drone|army|military)\b", [
        "fighter jet aviation runway aerospace",
        "naval warship ocean maritime defense",
        "aerospace engineering hangar aircraft",
        "radar communication tower technology",
        "shipbuilding dry dock maritime industry",
    ]),
    ("infra_epc", r"\b(highway|bridge|infra|construction|epc|road|expressway|tunnel|port|airport|water|irrigation|building|cement|steel)\b", [
        "highway overpass bridge construction crane",
        "modern expressway road aerial view",
        "civil engineering construction site tower crane",
        "container shipping port maritime logistics",
        "modern bridge steel architecture river",
        "steel manufacturing industrial plant",
    ]),
    ("pharma_health", r"\b(pharma|hospital|healthcare|medical|drug|clinical|biotech|diagnostic|lab|usfda|medicine)\b", [
        "pharmaceutical laboratory research microscope",
        "modern hospital building glass exterior",
        "medicine production sterile cleanroom",
        "biotech research scientist laboratory",
        "healthcare clinic medical technology",
    ]),
    ("it_tech", r"\b(software|it\s+services|tcs|infosys|wipro|hcl|tech\s+mahindra|semiconductor|cloud|data\s+center|cyber|telecom|5g)\b", [
        "modern server data center technology lights",
        "corporate tech office glass campus",
        "software engineering monitor workspace",
        "semiconductor microchip circuit macro",
        "fiber optic network digital technology",
    ]),
    ("auto_ev", r"\b(auto|automobile|ev|electric\s+vehicle|car|truck|tractor|tyre|battery|motors|maruti|tata\s+motors|mahindra|bajaj)\b", [
        "electric vehicle charging station modern car",
        "automotive manufacturing assembly robotics",
        "modern car highway motion automotive",
        "ev lithium battery technology industry",
        "commercial truck highway logistics",
    ]),
    ("ipo_listing", r"\b(ipo|allotment|subscription|listing|drhp|rhp|registrar|mainboard|sme\s+ipo)\b", [
        "stock exchange financial district skyline",
        "investor smartphone stock market app",
        "financial prospectus calculator pen desk",
        "modern business tower corporate listing",
        "stock market ticker board finance hall",
        "laptop stock chart analytics office",
    ]),
    ("results_earnings", r"\b(q[1-4]|quarterly\s+results?|earnings|net\s+profit|revenue|ebitda|pat|dividend|bonus|stock\s+split|buyback)\b", [
        "financial report quarterly earnings desk",
        "business analytics chart laptop coffee",
        "corporate financial statements calculator",
        "dividend coins finance growth chart",
        "executive office financial analysis screen",
        "accounting ledger pen glasses desk",
    ]),
    ("intraday_pivots", r"\b(intraday|pivot|nifty|bank\s+nifty|sensex|gift\s+nifty|fii|dii|bulk\s+deal|block\s+deal|closing\s+bell|pre-market|rally|selloff)\b", [
        "stock market candlestick chart trading monitor",
        "multi screen trading desk financial office",
        "mumbai business district skyline buildings",
        "stock market ticker graph digital screen",
        "morning coffee financial newspaper laptop",
        "wall street stock exchange architecture",
        "bullish stock chart tablet analytics",
        "financial skyline sunset skyscrapers",
    ]),
]

DEFAULT_MARKET_QUERIES = [
    "stock market financial chart monitor",
    "corporate skyscrapers financial district skyline",
    "business desk financial newspaper laptop",
    "stock trading analytics screen modern office",
    "modern glass office towers business hub",
    "investment finance calculator chart desk",
]

# Strict Wikimedia Commons License Whitelist (ONLY CC0 & Public Domain — ZERO attribution/ShareAlike risk!)
SAFE_WIKIMEDIA_LICENSE_RE = re.compile(
    r"^(cc0|cc-zero|public\s*domain|pd[\s\-_].*|no\s+known\s+copyright\s+restrictions)$",
    flags=re.IGNORECASE,
)

BAD_WIKIMEDIA_TITLE_WORDS = (
    "logo", "icon", "flag", "map", "diagram", "chart", "seal", "signature",
    "portrait", "headshot", "svg", "gif", "vector", "coat of arms", "emblem",
    "screenshot", "stamp", "poster", "book cover", "certificate", "passport",
)

# 6 Original Editorial Fallback Palettes (100% locally drawn — zero copyright risk)
FALLBACK_PALETTES = [
    ((11, 22, 44), (26, 52, 92), (239, 68, 68), (250, 204, 21)),    # Deep Navy + Crimson
    ((17, 24, 39), (42, 54, 74), (220, 38, 38), (245, 158, 11)),    # Charcoal Ink + Amber
    ((18, 28, 36), (30, 64, 72), (239, 68, 68), (52, 211, 153)),    # Slate Teal + Emerald
    ((28, 18, 32), (62, 34, 68), (239, 68, 68), (251, 191, 36)),    # Editorial Plum + Gold
    ((22, 24, 29), (55, 48, 42), (185, 28, 28), (250, 204, 21)),    # Warm Espresso + Gold
    ((12, 30, 48), (24, 66, 98), (220, 38, 38), (96, 165, 250)),    # Midnight Ocean + Sky
]


# ==========================================
# 1. PERSISTENT ANTI-REPEAT PHOTO HISTORY
# ==========================================
def _load_used_photos_state():
    if os.path.exists(USED_PHOTOS_STATE_FILE):
        try:
            with open(USED_PHOTOS_STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return {
                    "used_ids": list(data.get("used_ids") or [])[-MAX_REMEMBERED_PHOTOS:],
                    "used_queries": list(data.get("used_queries") or [])[-40:],
                }
        except Exception:
            pass
    return {"used_ids": [], "used_queries": []}


def _save_used_photos_state(state):
    try:
        out = {
            "used_ids": list(dict.fromkeys(state.get("used_ids") or []))[-MAX_REMEMBERED_PHOTOS:],
            "used_queries": list(state.get("used_queries") or [])[-40:],
            "updated_at": datetime.now(IST_TZ).isoformat(timespec="seconds"),
        }
        with open(USED_PHOTOS_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _record_used_photo(photo_id, query_used=""):
    st = _load_used_photos_state()
    if photo_id and photo_id not in st["used_ids"]:
        st["used_ids"].append(photo_id)
    if query_used:
        st["used_queries"].append(query_used)
    _save_used_photos_state(st)


# ==========================================
# 2. SMART QUERY SELECTION (DAILY VARIETY)
# ==========================================
def _select_fresh_photo_queries(company_name, headline, badge_text, sub_info, slug_id):
    blob = f"{company_name} {headline} {badge_text} {sub_info}".strip()
    state = _load_used_photos_state()
    recent_qs = set(state.get("used_queries") or [])

    matched_pool = []
    for _sec_name, pat, q_list in SECTOR_QUERY_POOLS:
        if re.search(pat, blob, flags=re.IGNORECASE):
            matched_pool.extend(q_list)
            break

    # If headline itself is already a clean descriptive English photo phrase (from build_dynamic_thumbnail_meta),
    # include a sanitized version of it in the rotation too!
    clean_hl = re.sub(r"[^A-Za-z0-9\s]", " ", str(headline or "")).strip()
    hl_words = [w for w in clean_hl.split() if len(w) >= 3 and w.lower() not in ("the", "and", "for", "with", "from", "update", "news", "india")]
    if 3 <= len(hl_words) <= 8 and not re.search(r"\b(ltd|limited|rs|cr|crore|q[1-4]|fy\d{2})\b", clean_hl, flags=re.I):
        custom_q = " ".join(hl_words[:5])
        if custom_q.lower() not in {x.lower() for x in matched_pool}:
            matched_pool.insert(0, custom_q)

    base_pool = matched_pool if matched_pool else list(DEFAULT_MARKET_QUERIES)
    # Prefer queries not used recently
    fresh = [q for q in base_pool if q not in recent_qs]
    stale = [q for q in base_pool if q in recent_qs]

    seed_int = int(hashlib.md5(f"{slug_id}|{datetime.now(IST_TZ).strftime('%Y-%m-%d-%H')}|{blob[:40]}".encode("utf-8")).hexdigest()[:8], 16)
    rng = random.Random(seed_int)
    rng.shuffle(fresh)
    rng.shuffle(stale)
    ordered = fresh + stale
    # Append 2 general market fallbacks at the tail
    fb = list(DEFAULT_MARKET_QUERIES)
    rng.shuffle(fb)
    for q in fb[:2]:
        if q not in ordered:
            ordered.append(q)
    return ordered[:6], seed_int


# ==========================================
# 3. 100% COPYRIGHT-SAFE PHOTO FETCHERS
# ==========================================
def _download_valid_landscape_image(img_url, timeout=14):
    try:
        r = requests.get(img_url, headers=HTTP_HEADERS, timeout=timeout)
        if r.status_code != 200 or not r.content or len(r.content) < 12000:
            return None
        img = Image.open(io.BytesIO(r.content)).convert("RGB")
        w, h = img.size
        if w < 640 or h < 360:
            return None
        if (w / max(h, 1)) < 1.15:
            return None
        return img
    except Exception:
        return None


def _fetch_pexels_copyright_free_photo(queries, used_ids_set, seed_int):
    """Pexels Official API — Free Commercial Pexels License (no attribution required)."""
    api_key = (os.getenv("PEXELS_API_KEY") or "").strip('"\' ')
    if not api_key:
        return None, "", ""

    hdrs = {"Authorization": api_key, "User-Agent": HTTP_HEADERS["User-Agent"]}
    rng = random.Random(seed_int + 11)

    for q in queries[:4]:
        # Rotate pages (1..4) so we never keep getting page 1 photo #1!
        pages = [1, 2, 3, 4]
        rng.shuffle(pages)
        for pg in pages[:2]:
            try:
                url = (
                    "https://api.pexels.com/v1/search"
                    f"?query={urllib.parse.quote(q)}&orientation=landscape&size=large&per_page=30&page={pg}"
                )
                r = requests.get(url, headers=hdrs, timeout=12)
                if r.status_code != 200:
                    continue
                photos = (r.json() or {}).get("photos") or []
                if not photos:
                    continue
                # Filter out already-used photo IDs
                candidates = []
                for p in photos:
                    pid = f"pexels:{p.get('id')}"
                    if pid in used_ids_set:
                        continue
                    w = int(p.get("width") or 0)
                    h = int(p.get("height") or 0)
                    if w >= 900 and h >= 500 and (w / max(h, 1)) >= 1.25:
                        src = (p.get("src") or {}).get("large2x") or (p.get("src") or {}).get("landscape") or (p.get("src") or {}).get("large")
                        if src:
                            candidates.append((pid, src))
                if not candidates:
                    continue
                rng.shuffle(candidates)
                for pid, src in candidates[:4]:
                    img = _download_valid_landscape_image(src)
                    if img is not None:
                        return img, pid, q
            except Exception:
                continue
    return None, "", ""


def _fetch_pixabay_copyright_free_photo(queries, used_ids_set, seed_int):
    """Pixabay Official API — Free Commercial Pixabay Content License (no attribution required)."""
    api_key = (os.getenv("PIXABAY_API_KEY") or "").strip('"\' ')
    if not api_key:
        return None, "", ""

    rng = random.Random(seed_int + 23)
    for q in queries[:4]:
        pg = rng.choice([1, 2, 3])
        try:
            url = (
                "https://pixabay.com/api/"
                f"?key={urllib.parse.quote(api_key)}&q={urllib.parse.quote(q)}"
                f"&image_type=photo&orientation=horizontal&safesearch=true&min_width=1000&per_page=30&page={pg}"
            )
            r = requests.get(url, headers=HTTP_HEADERS, timeout=12)
            if r.status_code != 200:
                continue
            hits = (r.json() or {}).get("hits") or []
            candidates = []
            for h_item in hits:
                pid = f"pixabay:{h_item.get('id')}"
                if pid in used_ids_set:
                    continue
                src = h_item.get("largeImageURL") or h_item.get("webformatURL")
                if src:
                    candidates.append((pid, src))
            if not candidates:
                continue
            rng.shuffle(candidates)
            for pid, src in candidates[:4]:
                img = _download_valid_landscape_image(src)
                if img is not None:
                    return img, pid, q
        except Exception:
            continue
    return None, "", ""


def _is_wikimedia_cc0_or_public_domain(extmeta):
    """
    STRICT COPYRIGHT CHECK for Wikimedia Commons:
    Allows ONLY CC0 or Public Domain images (zero attribution/ShareAlike obligations).
    Rejects CC-BY, CC-BY-SA, Fair Use, GFDL, or unknown licenses.
    """
    if not isinstance(extmeta, dict):
        return False
    lic_short = str((extmeta.get("LicenseShortName") or {}).get("value") or "").strip()
    copyrighted = str((extmeta.get("Copyrighted") or {}).get("value") or "").strip().lower()
    if copyrighted == "true" and not lic_short.lower().startswith(("cc0", "cc-zero", "public domain", "pd")):
        return False
    if not lic_short:
        return False
    return bool(SAFE_WIKIMEDIA_LICENSE_RE.match(lic_short))


def _fetch_wikimedia_cc0_photo(queries, used_ids_set, seed_int):
    """
    Wikimedia Commons API — STRICTLY CC0 / Public Domain ONLY!
    Guarantees 0% copyright / attribution violation risk.
    """
    rng = random.Random(seed_int + 37)
    for q in queries[:4]:
        try:
            api = (
                "https://commons.wikimedia.org/w/api.php?action=query&format=json"
                f"&generator=search&gsrnamespace=6&gsrsearch={urllib.parse.quote(q + ' filetype:bitmap')}"
                "&gsrlimit=25&prop=imageinfo&iiprop=url|size|mime|extmetadata&iiurlwidth=1280"
            )
            r = requests.get(api, headers=HTTP_HEADERS, timeout=14)
            if r.status_code != 200:
                continue
            pages = list(((r.json() or {}).get("query") or {}).get("pages", {}).values())
            candidates = []
            for pg in pages:
                title = str(pg.get("title") or "")
                t_low = title.lower()
                if any(bw in t_low for bw in BAD_WIKIMEDIA_TITLE_WORDS):
                    continue
                ii = (pg.get("imageinfo") or [{}])[0]
                mime = str(ii.get("mime") or "").lower()
                if mime not in ("image/jpeg", "image/png", "image/webp"):
                    continue
                w = int(ii.get("width") or 0)
                h = int(ii.get("height") or 0)
                if w < 900 or h < 500 or (w / max(h, 1)) < 1.25:
                    continue
                extmeta = ii.get("extmetadata") or {}
                if not _is_wikimedia_cc0_or_public_domain(extmeta):
                    continue
                pid = f"wiki_cc0:{hashlib.md5(title.encode('utf-8')).hexdigest()[:12]}"
                if pid in used_ids_set:
                    continue
                img_url = ii.get("thumburl") or ii.get("url")
                if img_url:
                    candidates.append((pid, img_url))
            if not candidates:
                continue
            rng.shuffle(candidates)
            for pid, img_url in candidates[:3]:
                img = _download_valid_landscape_image(img_url)
                if img is not None:
                    return img, pid, q
        except Exception:
            continue
    return None, "", ""


# ==========================================
# 4. EDITORIAL CANVAS COMPOSITOR (1280x720)
# ==========================================
def _load_font(size, serif=False, bold=True):
    if serif:
        candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
            "/usr/share/fonts/truetype/freefont/FreeSerifBold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
    elif bold:
        candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
        ]
    else:
        candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
        ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _cover_crop_16x9(img):
    iw, ih = img.size
    scale = max(THUMB_W / iw, THUMB_H / ih)
    nw, nh = max(THUMB_W, int(round(iw * scale))), max(THUMB_H, int(round(ih * scale)))
    resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
    left = (nw - THUMB_W) // 2
    top = int((nh - THUMB_H) * 0.45)
    cropped = resized.crop((left, top, left + THUMB_W, top + THUMB_H))
    # Subtle contrast & crispness polish for Google Discover
    cropped = ImageEnhance.Contrast(cropped).enhance(1.06)
    return cropped


def _build_original_editorial_fallback(seed_int):
    """100% original locally drawn 1280x720 financial canvas (6 rotating palettes — zero copyright risk)."""
    top_c, bot_c, accent_c, line_c = FALLBACK_PALETTES[seed_int % len(FALLBACK_PALETTES)]
    canvas = Image.new("RGB", (THUMB_W, THUMB_H), top_c)
    draw = ImageDraw.Draw(canvas)

    # Smooth vertical gradient
    for y in range(THUMB_H):
        t = y / float(THUMB_H - 1)
        r = int(top_c[0] + (bot_c[0] - top_c[0]) * t)
        g = int(top_c[1] + (bot_c[1] - top_c[1]) * t)
        b = int(top_c[2] + (bot_c[2] - top_c[2]) * t)
        draw.line([(0, y), (THUMB_W, y)], fill=(r, g, b))

    # Subtle architectural financial grid
    grid_col = (
        min(255, top_c[0] + 22),
        min(255, top_c[1] + 24),
        min(255, top_c[2] + 28),
    )
    for x in range(0, THUMB_W, 80):
        draw.line([(x, 0), (x, THUMB_H)], fill=grid_col, width=1)
    for y in range(0, THUMB_H, 80):
        draw.line([(0, y), (THUMB_W, y)], fill=grid_col, width=1)

    # Unique wave/chart motif derived from seed_int
    rng = random.Random(seed_int + 77)
    pts = []
    cur_y = rng.randint(360, 470)
    for step in range(22):
        x = int(step * (THUMB_W / 21.0))
        cur_y = max(145, min(500, cur_y + rng.randint(-46, 36)))
        pts.append((x, cur_y))
    if len(pts) >= 2:
        draw.line(pts, fill=line_c, width=4)
        for px, py in pts[::3]:
            draw.ellipse([(px - 5, py - 5), (px + 5, py + 5)], fill=accent_c)

    return canvas


def _sanitize_ascii_overlay(text, max_len=78):
    s = str(text or "").replace("₹", "Rs.").replace("•", "|").replace("—", "-").replace("–", "-")
    s = re.sub(r"[^\x20-\x7E]", " ", s)
    s = " ".join(s.split()).strip()
    return s[:max_len]


def _wrap_text_pixels(draw, text, font, max_width, max_lines=2):
    words = text.split()
    lines = []
    cur = ""
    for w in words:
        cand = f"{cur} {w}".strip()
        bbox = draw.textbbox((0, 0), cand, font=font)
        if (bbox[2] - bbox[0]) <= max_width or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = w
            if len(lines) >= max_lines - 1:
                break
    if cur:
        lines.append(cur)
    # Trim final line cleanly if overflowing
    if lines:
        last = lines[-1]
        while len(last) > 10 and (draw.textbbox((0, 0), last, font=font)[2] - draw.textbbox((0, 0), last, font=font)[0]) > max_width:
            last = last.rsplit(" ", 1)[0] if " " in last else last[:-3]
        lines[-1] = last
    return lines[:max_lines]


def create_editorial_news_thumbnail(
    company_name="Market Munafa",
    headline="",
    badge_text="MARKET NEWS",
    sub_info="",
    slug_id="post",
    exchange="NSE/BSE",
    output_dir=None,
):
    """
    Creates a 1280x720 high-CTR editorial thumbnail using a FRESH, NON-REPEATING,
    100% COPYRIGHT-SAFE real photograph (Pexels -> Pixabay -> Wikimedia CC0/PD -> Original Canvas).
    Returns the local filepath of the saved JPEG.
    """
    out_dir = output_dir or THUMB_DIR
    os.makedirs(out_dir, exist_ok=True)

    state = _load_used_photos_state()
    used_ids_set = set(state.get("used_ids") or [])
    queries, seed_int = _select_fresh_photo_queries(company_name, headline, badge_text, sub_info, slug_id)

    photo_img = None
    photo_id = ""
    used_q = ""

    # 1. Pexels Official API (Free Commercial License)
    photo_img, photo_id, used_q = _fetch_pexels_copyright_free_photo(queries, used_ids_set, seed_int)

    # 2. Pixabay Official API (Free Commercial License, if key configured)
    if photo_img is None:
        photo_img, photo_id, used_q = _fetch_pixabay_copyright_free_photo(queries, used_ids_set, seed_int)

    # 3. Wikimedia Commons (STRICTLY CC0 / Public Domain ONLY!)
    if photo_img is None:
        photo_img, photo_id, used_q = _fetch_wikimedia_cc0_photo(queries, used_ids_set, seed_int)

    # 4. If all photos in recent history were exhausted, relax history once for Pexels/Pixabay before falling back
    if photo_img is None and len(used_ids_set) > 20:
        photo_img, photo_id, used_q = _fetch_pexels_copyright_free_photo(queries, set(), seed_int + 99)

    if photo_img is not None:
        base = _cover_crop_16x9(photo_img)
        _record_used_photo(photo_id, used_q)
    else:
        base = _build_original_editorial_fallback(seed_int)
        _record_used_photo(f"fallback:{seed_int % len(FALLBACK_PALETTES)}", queries[0] if queries else "")

    # Subtle bottom-only dark vignette (keeps top 70% of real photo vivid & bright for Google Discover)
    overlay = Image.new("RGBA", (THUMB_W, THUMB_H), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    vig_h = 265
    for dy in range(vig_h):
        alpha = int(228 * ((dy / float(vig_h)) ** 1.35))
        y = THUMB_H - vig_h + dy
        od.line([(0, y), (THUMB_W, y)], fill=(8, 14, 24, alpha))

    # Top-left editorial crimson pill badge
    f_badge = _load_font(22, serif=False, bold=True)
    f_exch = _load_font(18, serif=False, bold=True)
    f_main = _load_font(44, serif=True, bold=True)
    f_sub = _load_font(23, serif=False, bold=False)
    f_brand = _load_font(18, serif=False, bold=True)

    badge_clean = (_sanitize_ascii_overlay(badge_text, max_len=30) or "MARKET DESK").upper()
    b_box = od.textbbox((0, 0), badge_clean, font=f_badge)
    bw = (b_box[2] - b_box[0]) + 34
    od.rounded_rectangle([(40, 32), (40 + bw, 76)], radius=6, fill=(185, 28, 28, 242))
    od.text((57, 42), badge_clean, font=f_badge, fill=(255, 255, 255, 255))

    # Top-right discreet exchange tag
    ex_clean = (_sanitize_ascii_overlay(exchange, max_len=16) or "NSE/BSE").upper()
    e_box = od.textbbox((0, 0), ex_clean, font=f_exch)
    ew = (e_box[2] - e_box[0]) + 28
    od.rounded_rectangle([(THUMB_W - ew - 40, 34), (THUMB_W - 40, 72)], radius=6, fill=(15, 23, 42, 215))
    od.text((THUMB_W - ew - 26, 43), ex_clean, font=f_exch, fill=(226, 232, 240, 255))

    # Bottom-left crimson accent bar + Main Company/Topic + Sub Info
    main_clean = _sanitize_ascii_overlay(company_name, max_len=38) or "Market Munafa"
    sub_clean = _sanitize_ascii_overlay(sub_info, max_len=120)
    sub_lines = _wrap_text_pixels(od, sub_clean, f_sub, max_width=940, max_lines=2) if sub_clean else []

    bar_h = 96 if len(sub_lines) <= 1 else 124
    bar_top = THUMB_H - 36 - bar_h
    od.rectangle([(40, bar_top), (48, bar_top + bar_h)], fill=(239, 68, 68, 255))

    # Auto-fit main font slightly if title is long
    m_font = f_main
    if (od.textbbox((0, 0), main_clean, font=m_font)[2] - od.textbbox((0, 0), main_clean, font=m_font)[0]) > 920:
        m_font = _load_font(36, serif=True, bold=True)
    od.text((64, bar_top - 2), main_clean, font=m_font, fill=(255, 255, 255, 255))

    sub_y = bar_top + 52
    for ln in sub_lines:
        od.text((64, sub_y), ln, font=f_sub, fill=(226, 232, 240, 255))
        sub_y += 30

    # Bottom-right discreet Market Munafa brand tag
    brand_txt = "MARKET MUNAFA"
    br_box = od.textbbox((0, 0), brand_txt, font=f_brand)
    br_w = (br_box[2] - br_box[0]) + 28
    od.rounded_rectangle([(THUMB_W - br_w - 40, THUMB_H - 76), (THUMB_W - 40, THUMB_H - 38)], radius=6, fill=(11, 22, 44, 235))
    od.text((THUMB_W - br_w - 26, THUMB_H - 67), brand_txt, font=f_brand, fill=(250, 204, 21, 255))

    final_img = Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB")
    safe_slug = re.sub(r"[^a-zA-Z0-9_\-]+", "_", str(slug_id or "thumb")).strip("_")[:60] or "thumb"
    out_path = os.path.join(out_dir, f"thumb_{safe_slug}.jpg")
    final_img.save(out_path, format="JPEG", quality=91, optimize=True, progressive=True)
    return out_path
