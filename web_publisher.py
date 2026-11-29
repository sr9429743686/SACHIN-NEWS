import os
import re
import html
import json
import base64
import hashlib
import urllib.parse
from datetime import datetime, timedelta, timezone
import requests

IST_TZ = timezone(timedelta(hours=5, minutes=30))

WEB_GH_TOKEN = (os.environ.get("WEB_GH_TOKEN") or "").strip('"\' ')
WEB_REPO = (os.environ.get("WEB_REPO") or "sr9429743686/marketmunafa-web").strip('"\' ')
WEB_BRANCH = (os.environ.get("WEB_BRANCH") or "main").strip('"\' ')
SITE_BASE_URL = (
    os.environ.get("SITE_BASE_URL")
    or "https://marketmunafa-web.sr9429743686.workers.dev"
).strip('"\' ').rstrip("/")

SITE_LOGO_URL = (
    "https://blogger.googleusercontent.com/img/b/R29vZ2xl/"
    "AVvXsEgXG-GojgyTIZWy4ftRRsgpLsDMxrAEKCRb_BnZsfVTKT0_T9IELdKQYKgACOQkhus69xfx_xg-iVyLvP2-"
    "RAki8voVBwja88Dfsg_tQRQR7JvgegMGFfEQfm73oO00WeTo1vPUHghTXmXd_by6k0C-m3Y_5JhoYEjUF8Y8V3KKTbGnUn53dUY-6AN32_A"
    "/s1254/1001173067.png"
)

STATIC_SITEMAP_URLS = [
    ("/", "1.0"),
    ("/tools.html", "0.9"),
    ("/about.html", "0.6"),
    ("/privacy.html", "0.5"),
    ("/disclaimer.html", "0.5"),
]


def _gh_headers():
    if not WEB_GH_TOKEN:
        raise RuntimeError("GitHub Secret 'WEB_GH_TOKEN' સેટ નથી!")
    return {
        "Authorization": f"Bearer {WEB_GH_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def fetch_existing_posts(limit=40):
    """marketmunafa-web રેપોમાંથી posts/index.json લાવે છે (કોઈ Blogger API વગર)."""
    url = f"https://api.github.com/repos/{WEB_REPO}/contents/posts/index.json?ref={WEB_BRANCH}"
    try:
        res = requests.get(url, headers=_gh_headers(), timeout=20)
        if res.status_code == 200:
            raw = base64.b64decode(res.json().get("content", "")).decode("utf-8")
            data = json.loads(raw)
            if isinstance(data, list):
                return data[:limit] if limit else data
    except Exception as exc:
        print(f"⚠️ posts/index.json વાંચવામાં ચેતવણી: {exc}")
    return []


def _slugify(title):
    s = re.sub(r"[^a-zA-Z0-9\s-]", "", str(title or "")).lower().strip()
    s = re.sub(r"[\s_-]+", "-", s).strip("-")
    if not s:
        s = hashlib.md5(str(title).encode("utf-8")).hexdigest()[:10]
    return s[:72].rstrip("-")


def _rewrite_legacy_links(article_html):
    """જૂની /search/label/ લિંક્સને નવી વેબસાઈટની /?cat= લિંકમાં ફેરવે છે."""
    out = re.sub(
        r"https?://marketmunafa\.blogspot\.com/search/label/([^\"'\s<>]+)",
        r"/?cat=\1",
        article_html,
    )
    out = re.sub(r"https?://marketmunafa\.blogspot\.com", SITE_BASE_URL, out)
    out = re.sub(r"/search/label/([^\"'\s<>]+)", r"/?cat=\1", out)
    return out


ARTICLE_PAGE_TEMPLATE = r"""<!DOCTYPE html>
<html lang="gu">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="robots" content="max-image-preview:large" />
  <title>__PAGE_TITLE__ | Market Munafa</title>
  <meta name="description" content="__META_DESC__" />
  <link rel="canonical" href="__CANONICAL_URL__" />

  <meta property="og:type" content="article" />
  <meta property="og:site_name" content="Market Munafa" />
  <meta property="og:title" content="__PAGE_TITLE__" />
  <meta property="og:description" content="__META_DESC__" />
  <meta property="og:url" content="__CANONICAL_URL__" />
  <meta property="og:image" content="__OG_IMAGE__" />
  <meta name="twitter:card" content="summary_large_image" />

  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin="anonymous" />
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=Noto+Sans+Devanagari:wght@400;600;700&family=Noto+Sans+Gujarati:wght@400;600;700&display=swap" rel="stylesheet" />

  <style>
    :root {
      --navy-dark: #060f1e; --navy-main: #0b1b34; --brand-blue: #1d4ed8;
      --brand-emerald: #059669; --brand-gold: #f59e0b; --wa-green: #16a34a;
      --bg-page: #f0f4f8; --bg-surface: #ffffff; --bg-subtle: #f8fafc;
      --text-heading: #0f172a; --text-body: #1e293b; --text-muted: #64748b;
      --border-color: #e2e8f0; --card-shadow: 0 4px 14px rgba(15, 23, 42, 0.06);
    }
    body.dark-mode {
      --bg-page: #0a101d; --bg-surface: #121b2e; --bg-subtle: #19243b;
      --text-heading: #f8fafc; --text-body: #cbd5e1; --text-muted: #94a3b8;
      --border-color: #25324b; --card-shadow: 0 4px 16px rgba(0, 0, 0, 0.35);
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: 'Inter', 'Noto Sans Gujarati', 'Noto Sans Devanagari', -apple-system, BlinkMacSystemFont, sans-serif;
      background-color: var(--bg-page); color: var(--text-body);
      line-height: 1.75; font-size: 16px; padding-bottom: 64px;
      transition: background-color 0.25s ease, color 0.25s ease;
    }
    a { color: var(--brand-blue); text-decoration: none; }
    body.dark-mode a { color: #60a5fa; }
    img { max-width: 100%; height: auto; }

    #read-progress {
      position: fixed; top: 0; left: 0; width: 0%; height: 3px;
      background: linear-gradient(90deg, #2563eb, #10b981, #f59e0b); z-index: 9999;
    }
    .site-header {
      background: linear-gradient(135deg, var(--navy-dark) 0%, var(--navy-main) 100%);
      border-bottom: 3px solid var(--brand-gold); padding: 12px 16px;
      position: sticky; top: 0; z-index: 100;
    }
    .header-inner {
      max-width: 960px; margin: 0 auto; display: flex; justify-content: space-between;
      align-items: center; gap: 10px; flex-wrap: wrap;
    }
    .brand-link { display: flex; align-items: center; gap: 10px; color: #ffffff !important; font-size: 20px; font-weight: 800; }
    .brand-link img { width: 40px; height: 40px; border-radius: 10px; border: 2px solid #facc15; object-fit: cover; }
    .hdr-btns { display: flex; align-items: center; gap: 8px; }
    .hdr-btn {
      background: rgba(255,255,255,0.12); border: 1px solid rgba(255,255,255,0.22);
      color: #ffffff !important; padding: 7px 13px; border-radius: 8px;
      font-size: 13px; font-weight: 700; cursor: pointer;
    }
    .hdr-btn.gold { background: #facc15; color: #0f172a !important; border-color: #facc15; }

    .wrap { max-width: 920px; margin: 20px auto 34px; padding: 0 12px; }
    .article-card {
      background: var(--bg-surface); border: 1px solid var(--border-color);
      border-radius: 14px; padding: 24px 20px; box-shadow: var(--card-shadow);
    }
    .breadcrumbs { font-size: 12.5px; color: var(--text-muted); margin-bottom: 12px; }
    .badges-row { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 10px; }
    .pill-badge {
      background: rgba(37, 99, 235, 0.12); color: var(--brand-blue);
      font-size: 11px; font-weight: 800; padding: 3px 9px; border-radius: 5px;
      text-transform: uppercase;
    }
    body.dark-mode .pill-badge { background: rgba(96, 165, 250, 0.16); color: #93c5fd; }
    .article-headline { font-size: 26px; font-weight: 800; color: var(--text-heading); line-height: 1.32; margin-bottom: 14px; }
    .meta-strip {
      display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
      padding: 10px 14px; background: var(--bg-subtle); border: 1px solid var(--border-color);
      border-radius: 8px; margin-bottom: 18px; font-size: 13.5px; color: var(--text-muted); gap: 8px;
    }
    .ctrl-group { display: flex; align-items: center; gap: 7px; }
    .ctrl-pill {
      background: var(--bg-surface); border: 1px solid var(--border-color);
      color: var(--text-heading); padding: 4px 10px; border-radius: 6px;
      font-size: 12.5px; font-weight: 700; cursor: pointer;
    }
    .toc-box {
      background: var(--bg-subtle); border: 1px solid var(--border-color);
      border-left: 4px solid var(--brand-emerald); border-radius: 8px;
      padding: 14px 16px; margin-bottom: 20px; display: none;
    }
    .toc-heading { font-weight: 800; font-size: 15px; margin-bottom: 8px; color: var(--text-heading); }
    .toc-box ul { margin-left: 18px; font-size: 14px; }
    .toc-box li { margin-bottom: 6px; }

    .reader-surface {
      background: #ffffff; color: #1e293b; border-radius: 10px;
      padding: 10px 6px; overflow-wrap: break-word;
    }
    body.dark-mode .reader-surface { padding: 16px 14px; border: 1px solid #334155; }
    .table-wrap { width: 100%; overflow-x: auto; -webkit-overflow-scrolling: touch; margin: 14px 0; }

    .wa-channel-card {
      background: linear-gradient(135deg, #064e3b 0%, #065f46 100%); color: #ffffff;
      border-radius: 12px; padding: 18px; margin: 24px 0 16px;
      display: flex; justify-content: space-between; align-items: center;
      gap: 14px; flex-wrap: wrap; border: 1px solid #10b981;
    }
    .wa-join-btn {
      background: #25d366; color: #052e16 !important; font-weight: 800;
      font-size: 14px; padding: 10px 18px; border-radius: 8px; white-space: nowrap;
    }
    .share-row { display: flex; gap: 10px; flex-wrap: wrap; margin-top: 14px; padding-top: 14px; border-top: 1px solid var(--border-color); }
    .btn-wa { background: var(--wa-green); color: #ffffff !important; padding: 9px 16px; border-radius: 7px; font-size: 13.5px; font-weight: 700; }
    .btn-copy { background: var(--bg-subtle); color: var(--text-heading); border: 1px solid var(--border-color); padding: 9px 16px; border-radius: 7px; font-size: 13.5px; font-weight: 700; cursor: pointer; }

    .related-wrap { margin-top: 26px; display: none; }
    .related-wrap h3 { font-size: 18px; font-weight: 800; color: var(--text-heading); margin-bottom: 12px; }
    .related-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; }
    .rel-card { background: var(--bg-subtle); border: 1px solid var(--border-color); border-radius: 8px; overflow: hidden; }
    .rel-card img { width: 100%; height: 115px; object-fit: cover; }
    .rel-card-title { padding: 10px; font-size: 13.5px; font-weight: 700; line-height: 1.38; }
    .rel-card-title a { color: var(--text-heading); }

    .site-footer {
      background: var(--navy-dark); color: #94a3b8; border-top: 4px solid var(--brand-gold);
      padding: 26px 16px; text-align: center; font-size: 13px; margin-top: 30px;
    }
    .site-footer a { color: #e2e8f0; margin: 0 10px; font-weight: 600; }

    .sticky-wa-bar {
      position: fixed; bottom: 0; left: 0; right: 0;
      background: linear-gradient(90deg, #06152d 0%, #064e3b 100%);
      color: #ffffff; border-top: 2px solid #25d366; padding: 9px 14px; z-index: 998;
    }
    .sticky-wa-inner { max-width: 960px; margin: 0 auto; display: flex; justify-content: space-between; align-items: center; gap: 10px; }
    .sticky-wa-cta { background: #25d366; color: #052e16 !important; font-weight: 800; font-size: 12.5px; padding: 7px 14px; border-radius: 6px; white-space: nowrap; }
    .sticky-wa-close { background: rgba(255,255,255,0.16); border: none; color: #fff; width: 26px; height: 26px; border-radius: 50%; cursor: pointer; }

    @media (max-width: 720px) {
      .wrap { padding: 0; margin-top: 10px; }
      .article-card { border-radius: 0; border-left: none; border-right: none; padding: 16px 10px; }
      .article-headline { font-size: 21px; }
      .related-grid { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
  <div id="read-progress"></div>

  <header class="site-header">
    <div class="header-inner">
      <a class="brand-link" href="/">
        <img alt="Market Munafa" src="__SITE_LOGO__" />
        <span>Market Munafa</span>
      </a>
      <div class="hdr-btns">
        <a class="hdr-btn" href="/">← Home</a>
        <a class="hdr-btn gold" href="/tools.html">Free Tools</a>
        <button class="hdr-btn" id="dark-mode-btn" type="button">Dark Mode</button>
      </div>
    </div>
  </header>

  <main class="wrap">
    <article class="article-card">
      <div class="breadcrumbs">
        <a href="/">Home</a> &#187; <a href="/?cat=__PRIMARY_LABEL_ENC__">__PRIMARY_LABEL__</a> &#187; <span>Article</span>
      </div>

      <div class="badges-row">__BADGES_HTML__</div>

      <h1 class="article-headline">__PAGE_TITLE__</h1>

      <div class="meta-strip">
        <div>By <strong>Market Munafa</strong> &nbsp;&#8226;&nbsp; <time datetime="__ISO_DATE__">__DISPLAY_DATE__</time></div>
        <div class="ctrl-group">
          <span class="ctrl-pill" id="read-time">3 min read</span>
          <button class="ctrl-pill" onclick="changeFontSize(-1)" type="button">A-</button>
          <button class="ctrl-pill" onclick="changeFontSize(1)" type="button">A+</button>
        </div>
      </div>

      <div class="toc-box" id="auto-toc">
        <div class="toc-heading">Quick Summary</div>
        <ul id="toc-list"></ul>
      </div>

      <div class="reader-surface" id="article-content">
        __ARTICLE_BODY__
      </div>

      <div class="wa-channel-card">
        <div>
          <div style="font-size:16.5px; font-weight:800; margin-bottom:4px;">Join Market Munafa Official WhatsApp Channel</div>
          <div style="font-size:13.5px; color:#d1fae5;">Get instant stock market updates, quarterly results, debt-free picks &amp; IPO alerts on WhatsApp.</div>
        </div>
        <a class="wa-join-btn" href="https://whatsapp.com/channel/0029VbDO2ieL2ATpYUYuPN2T" rel="noopener" target="_blank">Join WhatsApp Channel</a>
      </div>

      <div class="share-row">
        <a class="btn-wa" href="https://api.whatsapp.com/send?text=__SHARE_TEXT__" rel="noopener" target="_blank">Share on WhatsApp</a>
        <button class="btn-copy" id="copy-link-btn" type="button">Copy Article Link</button>
      </div>

      <div class="related-wrap" id="related-posts-box">
        <h3>Related Market News</h3>
        <div class="related-grid" id="related-posts-grid"></div>
      </div>
    </article>
  </main>

  <footer class="site-footer">
    <div>
      <a href="/">Home</a>
      <a href="/tools.html">Free Tools</a>
      <a href="/about.html">About Us</a>
      <a href="/privacy.html">Privacy Policy</a>
      <a href="/disclaimer.html">Disclaimer</a>
    </div>
    <p style="margin-top:10px; font-size:12px;">&copy; 2026 Market Munafa. Educational Purpose Only | Not SEBI Registered.</p>
  </footer>

  <div class="sticky-wa-bar" id="sticky-wa-bar">
    <div class="sticky-wa-inner">
      <span style="font-size:13px; font-weight:600;">Join Market Munafa WhatsApp Channel for Daily Stock &amp; IPO Alerts</span>
      <div style="display:flex; align-items:center; gap:8px;">
        <a class="sticky-wa-cta" href="https://whatsapp.com/channel/0029VbDO2ieL2ATpYUYuPN2T" rel="noopener" target="_blank">Join Now</a>
        <button aria-label="Close" class="sticky-wa-close" id="close-wa-bar" type="button">&#215;</button>
      </div>
    </div>
  </div>

  <script>
    var currentFontSize = 16;
    function changeFontSize(delta) {
      var el = document.getElementById("article-content");
      if (!el) return;
      currentFontSize = Math.min(21, Math.max(13, currentFontSize + delta));
      el.style.fontSize = currentFontSize + "px";
    }

    (function() {
      var darkBtn = document.getElementById("dark-mode-btn");
      if (localStorage.getItem("mm_dark") === "1") { document.body.classList.add("dark-mode"); darkBtn.textContent = "Light Mode"; }
      darkBtn.addEventListener("click", function() {
        document.body.classList.toggle("dark-mode");
        var d = document.body.classList.contains("dark-mode");
        localStorage.setItem("mm_dark", d ? "1" : "0");
        darkBtn.textContent = d ? "Light Mode" : "Dark Mode";
      });

      var closeWa = document.getElementById("close-wa-bar");
      var waBar = document.getElementById("sticky-wa-bar");
      if (closeWa && waBar) {
        closeWa.addEventListener("click", function() { waBar.style.display = "none"; document.body.style.paddingBottom = "0px"; });
      }

      var copyBtn = document.getElementById("copy-link-btn");
      if (copyBtn) {
        copyBtn.addEventListener("click", function() {
          navigator.clipboard.writeText(window.location.href);
          copyBtn.textContent = "Link Copied!";
          setTimeout(function() { copyBtn.textContent = "Copy Article Link"; }, 2000);
        });
      }

      window.addEventListener("scroll", function() {
        var s = document.body.scrollTop || document.documentElement.scrollTop;
        var h = document.documentElement.scrollHeight - document.documentElement.clientHeight;
        var bar = document.getElementById("read-progress");
        if (bar) bar.style.width = (h > 0 ? (s / h) * 100 : 0) + "%";
      });

      function isVisible(el) {
        if (!el) return false;
        var st = window.getComputedStyle(el);
        return st.display !== "none" && st.visibility !== "hidden" && el.getClientRects().length > 0;
      }

      function rebuildTocAndTime() {
        var panes = document.querySelectorAll(".mm-lang-pane, div[data-lang]");
        var scope = document.getElementById("article-content");
        for (var i = 0; i < panes.length; i++) {
          if (isVisible(panes[i])) { scope = panes[i]; break; }
        }
        if (scope) {
          var words = (scope.textContent || "").trim().split(/\s+/).filter(Boolean).length;
          var mins = Math.min(12, Math.max(1, Math.ceil(words / 200)));
          var rt = document.getElementById("read-time");
          if (rt) rt.textContent = mins + " min read";
        }
        var tocBox = document.getElementById("auto-toc");
        var listEl = document.getElementById("toc-list");
        if (!tocBox || !listEl || !scope) return;
        var heads = Array.prototype.slice.call(scope.querySelectorAll("h2")).filter(function(h) {
          return (h.textContent || "").trim() && isVisible(h);
        });
        if (!heads.length) { tocBox.style.display = "none"; return; }
        listEl.innerHTML = "";
        heads.forEach(function(h, idx) {
          var id = "mm-sec-" + idx;
          h.id = id;
          h.style.scrollMarginTop = "80px";
          var li = document.createElement("li");
          var a = document.createElement("a");
          a.href = "#" + id;
          a.textContent = h.textContent.trim();
          a.addEventListener("click", function(e) { e.preventDefault(); h.scrollIntoView({ behavior: "smooth" }); });
          li.appendChild(a);
          listEl.appendChild(li);
        });
        tocBox.style.display = "block";
      }

      document.addEventListener("click", function(e) {
        if (e.target && e.target.closest(".mm-lbtn, button")) setTimeout(rebuildTocAndTime, 80);
      });
      document.addEventListener("DOMContentLoaded", function() {
        setTimeout(rebuildTocAndTime, 150);
        fetch("/posts/index.json?v=" + Date.now())
          .then(function(r) { return r.ok ? r.json() : []; })
          .then(function(posts) {
            var cur = window.location.pathname;
            var rel = posts.filter(function(p) { return p.url !== cur; }).slice(0, 3);
            if (!rel.length) return;
            var grid = document.getElementById("related-posts-grid");
            grid.innerHTML = rel.map(function(p) {
              var img = p.thumb ? '<a href="' + p.url + '"><img loading="lazy" src="' + p.thumb + '" alt="' + p.title.replace(/"/g, "") + '" /></a>' : '';
              return '<div class="rel-card">' + img + '<div class="rel-card-title"><a href="' + p.url + '">' + p.title + '</a></div></div>';
            }).join("");
            document.getElementById("related-posts-box").style.display = "block";
          })
          .catch(function() {});
      });
    })();
  </script>
</body>
</html>
"""


def _build_sitemap_xml(posts_list, today_iso):
    urls = []
    for path, prio in STATIC_SITEMAP_URLS:
        urls.append(
            f"  <url>\n    <loc>{SITE_BASE_URL}{path}</loc>\n    <lastmod>{today_iso}</lastmod>\n    <priority>{prio}</priority>\n  </url>"
        )
    for p in posts_list[:450]:
        u = p.get("url", "")
        if not u:
            continue
        full_u = u if u.startswith("http") else f"{SITE_BASE_URL}{u}"
        lm = str(p.get("iso_date") or today_iso)[:10]
        urls.append(
            f"  <url>\n    <loc>{html.escape(full_u)}</loc>\n    <lastmod>{html.escape(lm)}</lastmod>\n    <priority>0.8</priority>\n  </url>"
        )
    return '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "\n".join(urls) + "\n</urlset>\n"


def _commit_multiple_files(files_map, commit_message):
    """બધી ફાઈલો (HTML + Thumbnail + index.json + sitemap.xml) એક જ Atomic Commit માં પુશ કરે છે."""
    headers = _gh_headers()
    base_api = f"https://api.github.com/repos/{WEB_REPO}"

    ref_res = requests.get(f"{base_api}/git/ref/heads/{WEB_BRANCH}", headers=headers, timeout=20)
    ref_res.raise_for_status()
    base_commit_sha = ref_res.json()["object"]["sha"]

    commit_res = requests.get(f"{base_api}/git/commits/{base_commit_sha}", headers=headers, timeout=20)
    commit_res.raise_for_status()
    base_tree_sha = commit_res.json()["tree"]["sha"]

    tree_entries = []
    for repo_path, (content, encoding) in files_map.items():
        blob_res = requests.post(
            f"{base_api}/git/blobs",
            headers=headers,
            json={"content": content, "encoding": encoding},
            timeout=30,
        )
        blob_res.raise_for_status()
        tree_entries.append({
            "path": repo_path,
            "mode": "100644",
            "type": "blob",
            "sha": blob_res.json()["sha"],
        })

    tree_res = requests.post(
        f"{base_api}/git/trees",
        headers=headers,
        json={"base_tree": base_tree_sha, "tree": tree_entries},
        timeout=30,
    )
    tree_res.raise_for_status()
    new_tree_sha = tree_res.json()["sha"]

    new_commit_res = requests.post(
        f"{base_api}/git/commits",
        headers=headers,
        json={
            "message": commit_message,
            "tree": new_tree_sha,
            "parents": [base_commit_sha],
        },
        timeout=30,
    )
    new_commit_res.raise_for_status()
    new_commit_sha = new_commit_res.json()["sha"]

    upd_res = requests.patch(
        f"{base_api}/git/refs/heads/{WEB_BRANCH}",
        headers=headers,
        json={"sha": new_commit_sha},
        timeout=20,
    )
    upd_res.raise_for_status()
    return new_commit_sha


def publish_to_website(title, article_html, labels, meta_desc, thumb_url="", local_thumb_path=""):
    """
    નવી વેબસાઈટ (marketmunafa-web) પર સીધો આર્ટિકલ, થમ્બનેલ, posts/index.json અને sitemap.xml પબ્લિશ કરે છે.
    """
    ist_now = datetime.now(IST_TZ)
    date_prefix = ist_now.strftime("%Y-%m-%d")
    iso_date = ist_now.strftime("%Y-%m-%dT%H:%M:%S+05:30")
    display_date = ist_now.strftime("%d %b %Y")

    slug = f"{date_prefix}-{_slugify(title)}"
    rel_post_url = f"/posts/{slug}.html"
    full_post_url = f"{SITE_BASE_URL}{rel_post_url}"

    files_to_commit = {}

    # 1) થમ્બનેલ સીધું marketmunafa-web માં અપલોડ કરો (ફાસ્ટ Cloudflare CDN માટે)
    final_thumb_rel = thumb_url or ""
    final_og_img = thumb_url or SITE_LOGO_URL
    if local_thumb_path and os.path.exists(local_thumb_path):
        fname = os.path.basename(local_thumb_path)
        with open(local_thumb_path, "rb") as f:
            b64_img = base64.b64encode(f.read()).decode("ascii")
        files_to_commit[f"thumbnails/{fname}"] = (b64_img, "base64")
        final_thumb_rel = f"/thumbnails/{fname}"
        final_og_img = f"{SITE_BASE_URL}{final_thumb_rel}"
        if thumb_url:
            article_html = article_html.replace(thumb_url, final_og_img)

    # 2) જૂની Blogger લિંક્સને નવી સાઈટ મુજબ અપડેટ કરો
    clean_body = _rewrite_legacy_links(article_html)
    clean_labels = [str(lb).strip() for lb in (labels or []) if str(lb).strip()][:3] or ["MARKET NEWS"]
    primary_label = clean_labels[0]
    badges_html = "".join(
        f'<a class="pill-badge" href="/?cat={urllib.parse.quote(lb)}">{html.escape(lb)}</a>'
        for lb in clean_labels
    )

    clean_meta = re.sub(r"\s+", " ", html.unescape(meta_desc or "")).strip()[:155]
    share_text = urllib.parse.quote(f"{title} - {full_post_url}")

    page_html = (
        ARTICLE_PAGE_TEMPLATE
        .replace("__PAGE_TITLE__", html.escape(title))
        .replace("__META_DESC__", html.escape(clean_meta, quote=True))
        .replace("__CANONICAL_URL__", html.escape(full_post_url, quote=True))
        .replace("__OG_IMAGE__", html.escape(final_og_img, quote=True))
        .replace("__SITE_LOGO__", html.escape(SITE_LOGO_URL, quote=True))
        .replace("__PRIMARY_LABEL__", html.escape(primary_label))
        .replace("__PRIMARY_LABEL_ENC__", urllib.parse.quote(primary_label))
        .replace("__BADGES_HTML__", badges_html)
        .replace("__ISO_DATE__", iso_date)
        .replace("__DISPLAY_DATE__", display_date)
        .replace("__ARTICLE_BODY__", clean_body)
        .replace("__SHARE_TEXT__", share_text)
    )
    files_to_commit[f"posts/{slug}.html"] = (page_html, "utf-8")

    # 3) posts/index.json અપડેટ કરો
    existing_posts = fetch_existing_posts(limit=0)
    new_entry = {
        "title": title,
        "url": rel_post_url,
        "thumb": final_thumb_rel,
        "labels": clean_labels,
        "excerpt": clean_meta,
        "date": display_date,
        "iso_date": iso_date,
    }
    updated_posts = [new_entry] + [p for p in existing_posts if p.get("url") != rel_post_url]
    updated_posts = updated_posts[:500]
    files_to_commit["posts/index.json"] = (json.dumps(updated_posts, ensure_ascii=False, indent=2), "utf-8")

    # 4) sitemap.xml ઓટો-અપડેટ કરો
    sitemap_xml = _build_sitemap_xml(updated_posts, date_prefix)
    files_to_commit["sitemap.xml"] = (sitemap_xml, "utf-8")

    _commit_multiple_files(files_to_commit, f"Publish post: {title[:65]}")
    return full_post_url
