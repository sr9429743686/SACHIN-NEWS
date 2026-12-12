"""
news_photo_thumb.py — Real-Photo Editorial News Thumbnail Engine (1280x720)
=========================================================================
- ZERO author photo, ZERO YouTube-style giant text clutter.
- Fetches real, copyright-safe photographs of Indian companies, BSE Dalal Street,
  NSE Exchange Plaza, and matching industry sectors automatically:
    1) Local curated photos in `stock_photos/` (optional, instant & 100% reliable)
    2) Free Wikimedia Commons API (NO API key needed — real company/BSE/NSE photos)
    3) Free Pexels API (optional `PEXELS_API_KEY` env var for studio-grade sector photos)
    4) Clean Financial-Desk Editorial Fallback (if offline)
- Drop into any bot (`SACHIN_NEWS.py`, `bse_pdf_bot.py`, `intraday_bot.py`) and call:
    from news_photo_thumb import create_editorial_news_thumbnail
"""

import hashlib
import io
import logging
import os
import random
import re
from datetime import datetime, timedelta, timezone

import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

log = logging.getLogger("news_photo_thumb")

IST_TZ = timezone(timedelta(hours=5, minutes=30))
THUMB_W, THUMB_H = 1280, 720
THUMBNAIL_DIR = os.getenv("THUMBNAIL_DIR", "thumbnails")
STOCK_PHOTO_DIR = os.getenv("STOCK_PHOTO_DIR", "stock_photos")
PEXELS_API_KEY = os.getenv("PEXELS_API_KEY", "").strip('"\' ')
CLEAN_PHOTO_ONLY = os.getenv("THUMB_CLEAN_PHOTO_ONLY", "false").lower() == "true"

os.makedirs(THUMBNAIL_DIR, exist_ok=True)

HTTP_HEADERS = {
    "User-Agent": "MarketMunafaNewsDesk/2.0 (https://marketmunafa.com; editorial@marketmunafa.com)",
    "Accept": "application/json, image/*;q=0.9",
}

# Known iconic Indian companies / exchanges -> verified real Wikimedia Commons search phrases
DIRECT_ENTITY_QUERIES = {
    "nifty": ["Bombay Stock Exchange building Dalal Street Mumbai", "National Stock Exchange Mumbai building"],
    "sensex": ["Bombay Stock Exchange Phiroze Jeejeebhoy Towers Mumbai", "Dalal Street Mumbai"],
    "bank nifty": ["Reserve Bank of India Mumbai building", "Mumbai financial district BKC skyline"],
    "bse": ["Bombay Stock Exchange building Mumbai"],
    "nse": ["National Stock Exchange of India Mumbai"],
    "hal": ["Hindustan Aeronautics Tejas fighter aircraft", "HAL helicopter India"],
    "hindustan aeronautics": ["Hindustan Aeronautics Tejas fighter aircraft"],
    "bel": ["Bharat Electronics radar defence India", "Indian defence radar system"],
    "bhel": ["thermal power plant turbine India", "BHEL power plant India"],
    "rvnl": ["Indian Railways bridge track train", "Vande Bharat Express train India"],
    "irctc": ["Vande Bharat Express Indian Railways", "Indian Railways station train"],
    "ircon": ["railway viaduct bridge construction India"],
    "mazagon": ["Indian Navy warship shipyard Mumbai"],
    "cochin shipyard": ["shipyard dry dock ship India"],
    "reliance": ["Jamnagar oil refinery India", "Mumbai corporate headquarters glass tower"],
    "tcs": ["IT park glass office building India"],
    "infosys": ["Infosys campus building India"],
    "hdfc": ["Mumbai BKC financial district buildings"],
    "icici": ["Mumbai BKC corporate glass towers"],
    "sbi": ["State Bank of India headquarters Mumbai"],
    "larsen": ["highway bridge metro construction India"],
    "l&t": ["metro rail bridge construction India"],
    "tata motors": ["electric SUV car factory assembly India"],
    "suzlon": ["wind turbines renewable energy farm India"],
    "kpi green": ["solar power plant panels India"],
    "ntpc": ["power plant transmission grid India"],
    "ongc": ["offshore oil rig gas refinery India"],
    "sun pharma": ["pharmaceutical laboratory manufacturing cleanroom"],
    "cipla": ["pharmaceutical laboratory medicine production"],
    "paras": ["modern hospital building architecture India"],
    "apollo hospital": ["modern hospital building healthcare"],
    "vedanta": ["steel plant aluminum smelter industrial"],
    "tata steel": ["steel plant industrial furnace"],
    "adani": ["container port shipping crane India", "solar power farm India"],
    "nbcc": ["commercial real estate skyline construction India"],
}

# Automatic Indian Sector Classifier (Matches filing title/company -> Real editorial photo query)
SECTOR_RULES = [
    ("market", r"\b(nifty|bank nifty|sensex|intraday|pivot|pre-open|stock exchange)\b",
     ["Bombay Stock Exchange building Dalal Street Mumbai", "National Stock Exchange Mumbai building", "Mumbai financial district skyline"],
     ["stock market financial district", "stock exchange trading chart"]),
    ("healthcare", r"\b(hospital|healthcare|medical|clinic|diagnostic|pathology|health|medanta|apollo|fortis|max health|paras|aster)\b",
     ["modern hospital building exterior architecture", "medical hospital building glass facade"],
     ["modern hospital building exterior", "healthcare clinic building"]),
    ("pharma", r"\b(pharma|drug|api|biotech|formulation|life ?sciences|labs?|laborator|cipla|lupin|dr reddy|aurobindo|biocon|concord)\b",
     ["pharmaceutical laboratory manufacturing", "modern biotech research laboratory"],
     ["pharmaceutical laboratory cleanroom", "medicine manufacturing facility"]),
    ("defence", r"\b(defence|defense|aerospace|aeronautics|aircraft|tejas|helicopter|missile|naval|warship|shipyard|radar|drone|ordnance|hal|bel|bdl|mazagon|grse|cochin|paras defence|zen tech)\b",
     ["fighter jet military aviation", "naval ship shipyard dock", "aerospace radar defence"],
     ["military aircraft aviation", "shipyard naval vessel"]),
    ("railways", r"\b(rail|railway|metro|locomotive|wagon|coach|track|signalling|rvnl|ircon|rites|titagarh|jupiter wagon|texmaco|irctc|rail Vikas)\b",
     ["Indian Railways train bridge", "modern metro rail elevated track", "freight train railway tracks"],
     ["modern passenger train railway", "railway bridge infrastructure"]),
    ("solar_power", r"\b(solar|wind|renewable|green energy|power|grid|transformer|substation|transmission|hydro|thermal|ntpc|nhpc|ireda|suzlon|inox wind|kpi|waaree|premier energies|tata power|torrent power|voltamp)\b",
     ["solar power plant panels farm", "wind turbine renewable energy", "high voltage power substation grid"],
     ["solar panel farm renewable energy", "wind turbines power plant"]),
    ("infra", r"\b(infra|infrastructure|epc|highway|expressway|road|bridge|tunnel|construction|water|sewage|irrigation|smart city|building|ncc|hg infra|pnc|knr|dilip|ahluwalia|nbcc|j kumar|kalpataru|kec|ashoka|irb|wabag|praj)\b",
     ["highway bridge construction crane", "modern highway expressway overpass", "civil engineering construction site"],
     ["highway bridge construction", "modern infrastructure construction"]),
    ("banking", r"\b(bank|nbfc|finance|financial|housing finance|microfinance|insurance|amc|broking|capital|hdfc|icici|sbi|axis|kotak|bajaj finance|rec|pfc|hudco|cdsl|angel one|bse ltd|motilal)\b",
     ["Bombay Stock Exchange building Mumbai", "Mumbai BKC financial district skyline", "modern glass bank headquarters building"],
     ["financial district glass skyscrapers", "modern corporate bank building"]),
    ("it_tech", r"\b(tech|software|infotech|digital|cloud|cyber|data center|semiconductor|telecom|5g|optical|fiber|tcs|infosys|wipro|hcl|coforge|persistent|kpit|tejas|hfcl|dixon|kaynes|syrma)\b",
     ["modern technology office campus glass", "server data center technology", "semiconductor electronics manufacturing"],
     ["modern tech office building", "data center technology"]),
    ("auto", r"\b(auto|motor|vehicle|ev|electric vehicle|tyre|tire|bearing|forge|axle|battery|maruti|mahindra|bajaj auto|eicher|ashok leyland|motherson|uno minda|exide|amara raja)\b",
     ["automobile manufacturing assembly plant", "modern car factory robotics"],
     ["automotive factory assembly line", "electric vehicle charging station"]),
    ("metals_oil", r"\b(steel|metal|alumin|copper|zinc|mining|coal|oil|gas|refinery|petro|pipe|chemical|fertilizer|agro|cement|vedanta|hindalco|jsw|jindal|sail|ongc|bpcl|hpcl|gail|ultratech|ambuja|dhanuka)\b",
     ["steel manufacturing industrial plant", "oil refinery petrochemical plant", "cargo shipping container port"],
     ["industrial steel factory", "oil refinery industrial plant"]),
    ("gold_silver", r"\b(gold|silver|bullion|jewel|mcx|kalyan|titan|senco)\b",
     ["gold bullion bars finance", "gold coins market"],
     ["gold bars bullion finance"]),
]

BAD_IMAGE_KEYWORDS = (
    "logo", "icon", "flag", "map", "diagram", "chart", "coat_of_arms", "seal",
    "signature", "autograph", "portrait", "headshot", "stamp", "emblem", "symbol",
    "svg", "gif", "vector", "poster", "flyer", "cover", "brochure", "text",
)


def detect_sector(company_name: str, headline: str = "") -> tuple[str, list[str], list[str]]:
    blob = f"{company_name} {headline}".lower()
    for sec_id, pattern, wiki_qs, pexels_qs in SECTOR_RULES:
        if re.search(pattern, blob, flags=re.I):
            return sec_id, wiki_qs, pexels_qs
    return (
        "market",
        ["Bombay Stock Exchange building Dalal Street Mumbai", "Mumbai BKC financial district skyline"],
        ["financial district skyscrapers", "corporate glass office building"],
    )


def _find_local_stock_photo(company_name: str, sector_id: str, seed: str) -> Image.Image | None:
    """
    Checks optional `stock_photos/` folder in the repo.
    Users can save real photos like:
      stock_photos/bse.jpg, stock_photos/nse.jpg, stock_photos/healthcare.jpg,
      stock_photos/defence.jpg, stock_photos/infra.jpg, stock_photos/hal.jpg
    """
    if not os.path.isdir(STOCK_PHOTO_DIR):
        return None
    files = [
        f for f in sorted(os.listdir(STOCK_PHOTO_DIR))
        if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
    ]
    if not files:
        return None

    comp_tokens = [w for w in re.findall(r"[a-z0-9]+", (company_name or "").lower()) if len(w) >= 3]
    # 1. Exact company token match
    for tok in comp_tokens[:2]:
        matches = [f for f in files if tok in f.lower()]
        if matches:
            chosen = random.Random(seed).choice(matches)
            return Image.open(os.path.join(STOCK_PHOTO_DIR, chosen)).convert("RGB")
    # 2. Sector match
    sec_matches = [f for f in files if sector_id in f.lower()]
    if sec_matches:
        chosen = random.Random(seed).choice(sec_matches)
        return Image.open(os.path.join(STOCK_PHOTO_DIR, chosen)).convert("RGB")
    # 3. General market / BSE / NSE fallback in stock_photos/
    gen_matches = [f for f in files if any(k in f.lower() for k in ("bse", "nse", "market", "dalal", "mumbai"))]
    if gen_matches:
        chosen = random.Random(seed).choice(gen_matches)
        return Image.open(os.path.join(STOCK_PHOTO_DIR, chosen)).convert("RGB")
    return None


def _download_image_bytes(url: str, timeout: int = 12) -> Image.Image | None:
    try:
        r = requests.get(url, headers=HTTP_HEADERS, timeout=timeout)
        if r.status_code != 200 or not r.content or len(r.content) < 12000:
            return None
        img = Image.open(io.BytesIO(r.content)).convert("RGB")
        # Require landscape high-res photo (>= 800px wide, landscape aspect)
        if img.width < 750 or img.height < 420:
            return None
        if img.width < img.height * 1.1:
            return None
        return img
    except Exception:
        return None


def _fetch_pexels_photo(queries: list[str], seed: str) -> Image.Image | None:
    if not PEXELS_API_KEY:
        return None
    headers = {"Authorization": PEXELS_API_KEY, "User-Agent": HTTP_HEADERS["User-Agent"]}
    rng = random.Random(seed)
    for q in queries:
        try:
            r = requests.get(
                "https://api.pexels.com/v1/search",
                headers=headers,
                params={"query": q, "orientation": "landscape", "per_page": 8, "size": "large"},
                timeout=10,
            )
            if r.status_code != 200:
                continue
            photos = (r.json() or {}).get("photos") or []
            if not photos:
                continue
            rng.shuffle(photos)
            for p in photos[:4]:
                src = (p.get("src") or {}).get("large2x") or (p.get("src") or {}).get("landscape")
                if not src:
                    continue
                img = _download_image_bytes(src)
                if img is not None:
                    log.info("📸 Loaded real editorial photo from Pexels (%s)", q)
                    return img
        except Exception as exc:
            log.warning("Pexels lookup warning (%s): %s", q, exc)
    return None


def _fetch_wikimedia_photo(queries: list[str], seed: str) -> Image.Image | None:
    """
    Free Wikimedia Commons API (NO API key required).
    Finds real Creative Commons / Public Domain landscape photographs of
    BSE/NSE buildings, Indian corporate campuses, and industry sectors.
    """
    rng = random.Random(seed)
    api_url = "https://commons.wikimedia.org/w/api.php"
    for q in queries:
        try:
            params = {
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrnamespace": "6",  # File namespace
                "gsrsearch": f"{q} filetype:bitmap",
                "gsrlimit": "12",
                "prop": "imageinfo",
                "iiprop": "url|size|mime",
                "iiurlwidth": "1280",
            }
            r = requests.get(api_url, headers=HTTP_HEADERS, params=params, timeout=10)
            if r.status_code != 200:
                continue
            pages = list(((r.json() or {}).get("query") or {}).get("pages", {}).values())
            if not pages:
                continue
            rng.shuffle(pages)
            for pg in pages:
                title_low = str(pg.get("title") or "").lower()
                if any(bad in title_low for bad in BAD_IMAGE_KEYWORDS):
                    continue
                ii = (pg.get("imageinfo") or [{}])[0]
                mime = str(ii.get("mime") or "").lower()
                if mime not in ("image/jpeg", "image/png", "image/webp"):
                    continue
                w = int(ii.get("width") or 0)
                h = int(ii.get("height") or 0)
                if w < 900 or h < 500 or (w / max(h, 1)) < 1.25 or (w / max(h, 1)) > 2.4:
                    continue
                img_url = ii.get("thumburl") or ii.get("url")
                if not img_url:
                    continue
                img = _download_image_bytes(img_url)
                if img is not None:
                    log.info("📸 Loaded real copyright-safe photo from Wikimedia Commons (%s)", q)
                    return img
        except Exception as exc:
            log.warning("Wikimedia Commons lookup warning (%s): %s", q, exc)
    return None


def _build_editorial_fallback_canvas(sector_id: str, seed: str) -> Image.Image:
    """Clean, minimal Bloomberg/Mint-style architectural gradient background (NO author photo)."""
    palettes = [
        ((12, 24, 44), (28, 56, 94), (245, 158, 11)),
        ((15, 34, 34), (24, 74, 70), (16, 185, 129)),
        ((24, 24, 38), (52, 56, 84), (56, 189, 248)),
        ((30, 18, 26), (76, 30, 44), (251, 191, 36)),
    ]
    c1, c2, acc = palettes[int(hashlib.md5(seed.encode()).hexdigest()[:2], 16) % len(palettes)]
    img = Image.new("RGBA", (THUMB_W, THUMB_H), (*c1, 255))
    draw = ImageDraw.Draw(img)
    for y in range(THUMB_H):
        t = y / THUMB_H
        r = int(c1[0] + (c2[0] - c1[0]) * t)
        g = int(c1[1] + (c2[1] - c1[1]) * t)
        b = int(c1[2] + (c2[2] - c1[2]) * t)
        draw.line([(0, y), (THUMB_W, y)], fill=(r, g, b, 255))

    # Subtle architectural grid + clean market trend curve
    overlay = Image.new("RGBA", (THUMB_W, THUMB_H), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    for x in range(0, THUMB_W, 80):
        od.line([(x, 0), (x, THUMB_H)], fill=(255, 255, 255, 14), width=1)
    for y in range(0, THUMB_H, 80):
        od.line([(0, y), (THUMB_W, y)], fill=(255, 255, 255, 14), width=1)
    rng = random.Random(seed)
    pts, cur_y = [], 470
    for i in range(22):
        cx = 40 + i * 58
        cur_y = max(170, min(540, cur_y + rng.randint(-42, 34)))
        pts.append((cx, cur_y))
    od.polygon([(pts[0][0], THUMB_H)] + pts + [(pts[-1][0], THUMB_H)], fill=(*acc, 34))
    od.line(pts, fill=(*acc, 185), width=4)
    img = Image.alpha_composite(img, overlay)
    return img.convert("RGB")


def _load_font(size: int, bold: bool = True):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
        "arialbd.ttf",
        "arial.ttf",
    ]
    for p in candidates:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def create_editorial_news_thumbnail(
    company_name: str,
    headline: str = "",
    badge_text: str = "NSE / BSE FILING",
    sub_info: str = "",
    slug_id: str = "",
    exchange: str = "NSE/BSE",
    clean_photo_only: bool | None = None,
) -> str:
    """
    Creates a clean 1280x720 news-desk thumbnail (Mint / Economic Times / Moneycontrol style)
    using a real photograph of the company, BSE/NSE building, or matching industry sector.
    NO author photo and NO YouTube-style text clutter.
    """
    seed = slug_id or hashlib.md5(f"{company_name}|{headline}".encode("utf-8")).hexdigest()[:10]
    sector_id, wiki_sector_qs, pexels_sector_qs = detect_sector(company_name, headline)

    # Build entity-specific Wikimedia search queries
    entity_qs = []
    comp_low = (company_name or "").lower()
    for key, qs in DIRECT_ENTITY_QUERIES.items():
        if key in comp_low:
            entity_qs.extend(qs)
    clean_comp = re.sub(r"\b(limited|ltd|india|private|pvt|industries|corp)\b", "", company_name or "", flags=re.I).strip()
    if len(clean_comp) >= 4:
        entity_qs.append(f"{clean_comp} India building")

    # 1 -> Local stock_photos/  2 -> Pexels (if key set)  3 -> Wikimedia Commons  4 -> Clean Fallback
    photo = _find_local_stock_photo(company_name, sector_id, seed)
    if photo is None and PEXELS_API_KEY:
        photo = _fetch_pexels_photo(pexels_sector_qs, seed)
    if photo is None:
        photo = _fetch_wikimedia_photo(entity_qs + wiki_sector_qs, seed)
    if photo is None:
        photo = _build_editorial_fallback_canvas(sector_id, seed)

    # Crisp 16:9 center crop to 1280x720 + gentle editorial polish
    base = ImageOps.fit(photo, (THUMB_W, THUMB_H), method=Image.Resampling.LANCZOS, centering=(0.5, 0.45))
    base = ImageEnhance.Contrast(base).enhance(1.06)
    base = ImageEnhance.Color(base).enhance(1.05)
    base = ImageEnhance.Sharpness(base).enhance(1.10)

    is_pure_photo = CLEAN_PHOTO_ONLY if clean_photo_only is None else bool(clean_photo_only)
    out_path = os.path.join(THUMBNAIL_DIR, f"thumb_news_{seed}.jpg")

    if is_pure_photo:
        # 100% clean editorial photo (Economic Times / Mint Discover style — zero text overlay)
        base.save(out_path, "JPEG", quality=92, optimize=True, subsampling=0)
        return out_path

    # Subtle bottom-strip editorial branding (leaves ~82% of the real photo completely clear!)
    canvas = base.convert("RGBA")
    grad = Image.new("RGBA", (THUMB_W, THUMB_H), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(grad)
    # Soft bottom vignette only in lower 220px
    for y in range(THUMB_H - 220, THUMB_H):
        ratio = (y - (THUMB_H - 220)) / 220.0
        alpha = int(205 * (ratio ** 1.45))
        gdraw.line([(0, y), (THUMB_W, y)], fill=(8, 15, 28, alpha))
    canvas = Image.alpha_composite(canvas, grad)

    draw = ImageDraw.Draw(canvas)

    # Top-left minimal newsroom badge (clean crimson/navy editorial pill)
    clean_badge = re.sub(r"[^A-Za-z0-9\s/&|\-]", "", str(badge_text or "MARKET DESK")).strip().upper()[:24]
    f_badge = _load_font(20, bold=True)
    bb = draw.textbbox((0, 0), clean_badge, font=f_badge)
    draw.rectangle([42, 34, 42 + (bb[2] - bb[0]) + 32, 34 + (bb[3] - bb[1]) + 18], fill=(185, 28, 28, 240))
    draw.text((58, 42), clean_badge, font=f_badge, fill=(255, 255, 255, 255))

    # Bottom clean editorial nameplate (Company Name + crisp 1-line figure, NO clutter)
    comp_disp = " ".join(re.sub(r"[^\x20-\x7E&]", "", str(company_name or "INDIAN MARKETS")).split()).upper()[:34]
    f_comp = _load_font(40, bold=True)
    f_sub = _load_font(22, bold=False)

    # Subtle crimson vertical accent bar on bottom-left (Mint / CNBC editorial look)
    draw.rectangle([42, THUMB_H - 122, 49, THUMB_H - 42], fill=(239, 68, 68, 255))
    draw.text((64, THUMB_H - 126), comp_disp, font=f_comp, fill=(255, 255, 255, 255))

    sub_clean = " ".join(re.sub(r"[^\x20-\x7E₹%+.,|\-]", "", str(sub_info or headline)).split())[:68]
    if sub_clean:
        draw.text((64, THUMB_H - 72), sub_clean, font=f_sub, fill=(226, 232, 240, 255))

    # Discreet bottom-right brand signature
    brand_txt = "MARKET MUNAFA"
    f_br = _load_font(19, bold=True)
    br_b = draw.textbbox((0, 0), brand_txt, font=f_br)
    br_w = br_b[2] - br_b[0]
    draw.rectangle([THUMB_W - br_w - 66, THUMB_H - 76, THUMB_W - 38, THUMB_H - 40], fill=(11, 22, 44, 225))
    draw.text((THUMB_W - br_w - 52, THUMB_H - 68), brand_txt, font=f_br, fill=(250, 204, 21, 255))

    canvas.convert("RGB").save(out_path, "JPEG", quality=92, optimize=True, subsampling=0)
    return out_path
