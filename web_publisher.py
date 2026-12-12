import base64
import datetime
import hashlib
import html
import json
import os
import re
import time
from urllib.parse import quote, urljoin
from xml.sax.saxutils import escape as xml_escape
import requests

IST_TZ = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
PRIMARY_INDEX_PATH = "posts/index.json"
BACKUP_INDEX_PATH = "posts.json"
INDEX_META_PATH = "posts/meta.json"
ORDERS_DATA_PATH = "orders/data.json"
INDEX_PAGE_SIZE = int(os.getenv("INDEX_PAGE_SIZE", "150"))
MAX_ARCHIVE_PAGES = int(os.getenv("MAX_ARCHIVE_PAGES", "30"))
AUTHOR_NAME = os.getenv("AUTHOR_NAME", "Sachin Patel").strip('"\' ')
GA_MEASUREMENT_ID = os.getenv("GA_MEASUREMENT_ID", "G-N1L369CWM4").strip('"\' ')
WHATSAPP_CHANNEL_URL = os.getenv(
    "WHATSAPP_CHANNEL_URL",
    "https://whatsapp.com/channel/0029VbDO2ieL2ATpYUYuPN2T",
).strip('"\' ')
LANG_ORDER = ("en", "gu", "hi", "ta", "te")

DANGLING_META_ENDINGS = {
    "for", "of", "the", "a", "an", "to", "in", "on", "at", "by", "from", "with",
    "and", "or", "worth", "under", "as", "into", "over", "across", "via", "about",
    "advanced", "modern", "new", "major", "indian", "domestic", "international",
    "various", "key", "total", "fresh", "upgraded", "latest", "official", "specific",
    "enhanced", "extended", "critical", "important", "significant", "technical",
    "operational", "financial", "strategic", "comprehensive", "multiple", "several",
    "certain", "additional", "specialized", "indigenous", "robust", "strong",
}

LANG_META = {
    "en": {
        "html_lang": "en-IN",
        "og_locale": "en_IN",
        "swg_lang": "en-GB",
        "news_lang": "en",
        "hreflang": "en-IN",
        "font_href": "https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&amp;display=swap",
        "font_css": "'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "pub_label": "Published",
        "by_label": "By",
        "verified_badge": "NSE/BSE Filing Desk",
        "share_wa": "Share on WhatsApp",
        "wa_cta": "Join Market Munafa WhatsApp Channel for Live NSE/BSE Order Alerts",
        "wa_btn": "Join WhatsApp",
    },
    "gu": {
        "html_lang": "gu-IN",
        "og_locale": "gu_IN",
        "swg_lang": "gu",
        "news_lang": "gu",
        "hreflang": "gu-IN",
        "font_href": "https://fonts.googleapis.com/css2?family=Inter:wght@500;700;800&amp;family=Noto+Sans+Gujarati:wght@400;600;700;800&amp;display=swap",
        "font_css": "'Noto Sans Gujarati', 'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "pub_label": "પ્રકાશિત",
        "by_label": "લેખક",
        "verified_badge": "NSE/BSE ફાઈલિંગ ડેસ્ક",
        "share_wa": "WhatsApp પર શેર કરો",
        "wa_cta": "લાઈવ NSE/BSE ઓર્ડર અને રિઝલ્ટ અલર્ટ્સ માટે Market Munafa WhatsApp ચેનલ જોડાઓ",
        "wa_btn": "WhatsApp જોડાઓ",
    },
    "hi": {
        "html_lang": "hi-IN",
        "og_locale": "hi_IN",
        "swg_lang": "hi",
        "news_lang": "hi",
        "hreflang": "hi-IN",
        "font_href": "https://fonts.googleapis.com/css2?family=Inter:wght@500;700;800&amp;family=Noto+Sans+Devanagari:wght@400;600;700;800&amp;display=swap",
        "font_css": "'Noto Sans Devanagari', 'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "pub_label": "प्रकाशित",
        "by_label": "लेखक",
        "verified_badge": "NSE/BSE फाइलिंग डेस्क",
        "share_wa": "WhatsApp पर शेयर करें",
        "wa_cta": "लाइव NSE/BSE ऑर्डर और रिजल्ट अलर्ट के लिए Market Munafa WhatsApp चैनल से जुड़ें",
        "wa_btn": "WhatsApp जुड़ें",
    },
    "ta": {
        "html_lang": "ta-IN",
        "og_locale": "ta_IN",
        "swg_lang": "ta",
        "news_lang": "ta",
        "hreflang": "ta-IN",
        "font_href": "https://fonts.googleapis.com/css2?family=Inter:wght@500;700;800&amp;family=Noto+Sans+Tamil:wght@400;600;700;800&amp;display=swap",
        "font_css": "'Noto Sans Tamil', 'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "pub_label": "வெளியிடப்பட்டது",
        "by_label": "எழுதியவர்",
        "verified_badge": "NSE/BSE தரவுப் பிரிவு",
        "share_wa": "WhatsApp-இல் பகிர்க",
        "wa_cta": "நேரடி NSE/BSE ஆர்டர் மற்றும் காலாண்டு முடிவுகளுக்கு Market Munafa WhatsApp சேனலில் இணையுங்கள்",
        "wa_btn": "WhatsApp சேருங்கள்",
    },
    "te": {
        "html_lang": "te-IN",
        "og_locale": "te_IN",
        "swg_lang": "te",
        "news_lang": "te",
        "hreflang": "te-IN",
        "font_href": "https://fonts.googleapis.com/css2?family=Inter:wght@500;700;800&amp;family=Noto+Sans+Telugu:wght@400;600;700;800&amp;display=swap",
        "font_css": "'Noto Sans Telugu', 'Inter', 'Segoe UI', Roboto, Arial, sans-serif",
        "pub_label": "ప్రచురించబడింది",
        "by_label": "రచయిత",
        "verified_badge": "NSE/BSE ఫైలింగ్ డెస్క్",
        "share_wa": "WhatsApp లో షేర్ చేయండి",
        "wa_cta": "లైవ్ NSE/BSE ఆర్డర్ మరియు ఫలితాల అలర్ట్‌ల కోసం Market Munafa WhatsApp ఛానెల్‌లో చేరండి",
        "wa_btn": "WhatsApp చేరండి",
    },
}


class WebPublisher:
    def __init__(
        self,
        gh_token: str | None = None,
        repo: str | None = None,
        branch: str | None = None,
        site_base_url: str | None = None,
    ):
        env_web_tok = (os.getenv("WEB_GH_TOKEN") or "").strip()
        env_gh_tok = (os.getenv("GITHUB_TOKEN") or "").strip()
        if gh_token:
            self.gh_token = gh_token.strip()
            self.token_source = "custom_arg"
        elif env_web_tok:
            self.gh_token = env_web_tok
            self.token_source = "WEB_GH_TOKEN"
        elif env_gh_tok:
            self.gh_token = env_gh_tok
            self.token_source = "GITHUB_TOKEN"
        else:
            self.gh_token = ""
            self.token_source = "NONE"

        self.repo = (
            repo
            or os.getenv("WEB_REPO")
            or "sr9429743686/marketmunafa-web"
        ).strip()
        self.branch = (
            branch
            or os.getenv("WEB_BRANCH")
            or "main"
        ).strip()
        self.site_base_url = (
            site_base_url
            or os.getenv("SITE_BASE_URL")
            or os.getenv("BLOG_BASE_URL")
            or "https://marketmunafa.com"
        ).strip().rstrip("/")
        self.use_clean_urls = os.getenv("CLEAN_POST_URLS", "1").strip().lower() not in ("0", "false", "no")
        self.repo_api = f"https://api.github.com/repos/{self.repo}"
        self.api_base = f"{self.repo_api}/contents"
        self.headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.gh_token:
            self.headers["Authorization"] = f"Bearer {self.gh_token}"

    def is_configured(self) -> bool:
        return bool(self.gh_token and self.repo)

    def _static_page_url(self, page_slug: str) -> str:
        slug = page_slug.strip().lstrip("/")
        if slug.endswith(".html"):
            slug = slug[:-5]
        suffix = "" if self.use_clean_urls else ".html"
        return f"{self.site_base_url}/{slug}{suffix}"

    @staticmethod
    def _author_for_lang(lang_code: str) -> str:
        lc = (lang_code or "en").strip().upper()
        env_val = (os.getenv(f"AUTHOR_NAME_{lc}") or "").strip('"\' ')
        return env_val or AUTHOR_NAME

    @staticmethod
    def _normalize_url_key(url: str) -> str:
        u = str(url or "").strip().lower().rstrip("/")
        if u.endswith(".html"):
            u = u[:-5]
        return u

    @staticmethod
    def _extract_writing_style(body_html: str) -> str:
        m = re.search(r'data-writing-style=["\']([A-Za-z0-9_\-]+)["\']', str(body_html or ""), flags=re.IGNORECASE)
        return m.group(1).strip() if m else ""

    @staticmethod
    def slugify(text: str, max_len: int = 80) -> str:
        text = (text or "").lower().strip()
        text = re.sub(r"(\d),(\d)", r"\1\2", text)
        text = re.sub(r"(\d)\.(\d)", r"\1-\2", text)
        text = re.sub(r"(?<=[a-z])\.(?=[a-z])", "", text)
        text = re.sub(r"[^a-z0-9\s-]", " ", text)
        text = re.sub(r"[\s_-]+", "-", text).strip("-")
        if not text:
            return "market-update"
        if len(text) <= max_len:
            return text
        cut = text[:max_len]
        if "-" in cut and text[max_len:max_len + 1] != "-":
            cut = cut.rsplit("-", 1)[0]
        return cut.strip("-") or text[:max_len].strip("-")

    @staticmethod
    def _plain_text_from_html(raw_html: str) -> str:
        cleaned = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", str(raw_html or ""), flags=re.IGNORECASE | re.DOTALL)
        cleaned = re.sub(r"<[^>]+>", " ", cleaned)
        return re.sub(r"\s+", " ", html.unescape(cleaned)).strip()

    @staticmethod
    def truncate_text(text: str, max_len: int = 155, lang_code: str = "en") -> str:
        s = re.sub(r"\s+", " ", str(text or "")).strip()
        end_punct = "।" if lang_code == "hi" else "."
        if len(s) <= max_len:
            if s and s[-1] not in ".!?।":
                s += end_punct
            return s
        sentences = re.split(r"(?<=[.!?।])\s+", s)
        if sentences and 85 <= len(sentences[0]) <= max_len:
            return sentences[0].strip()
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

    def _clean_internal_static_links(self, body_html: str) -> str:
        if not body_html or not self.use_clean_urls:
            return body_html
        base_esc = re.escape(self.site_base_url)
        return re.sub(
            rf"({base_esc}/(?:results|orders|tools|about|contact|privacy|disclaimer))\.html(?=[\"'#?])",
            r"\1",
            body_html,
            flags=re.IGNORECASE,
        )

    def _inject_schema_url(
        self,
        body_html: str,
        post_url: str,
        in_language: str = "en-IN",
        lang_code: str = "en",
        thumb_url: str = "",
    ) -> str:
        if not body_html or not post_url or "application/ld+json" not in body_html:
            return body_html
        logo_url = f"{self.site_base_url}/logo.png"
        about_url = self._static_page_url("about")
        expected_author = self._author_for_lang(lang_code)

        def _patch_block(match: re.Match) -> str:
            open_tag, raw_json, close_tag = match.group(1), match.group(2), match.group(3)
            try:
                data = json.loads(raw_json.strip())
            except Exception:
                return match.group(0)
            items = data if isinstance(data, list) else [data]
            changed = False
            for obj in items:
                if isinstance(obj, dict) and obj.get("@type") in ("NewsArticle", "Article", "BlogPosting"):
                    mep = obj.get("mainEntityOfPage")
                    if not isinstance(mep, dict) or mep.get("@id") != post_url:
                        obj["mainEntityOfPage"] = {"@type": "WebPage", "@id": post_url}
                        changed = True
                    if obj.get("url") != post_url:
                        obj["url"] = post_url
                        changed = True
                    if in_language and obj.get("inLanguage") != in_language:
                        obj["inLanguage"] = in_language
                        changed = True
                    if "isAccessibleForFree" not in obj:
                        obj["isAccessibleForFree"] = True
                        changed = True
                    if thumb_url:
                        cur_img = obj.get("image")
                        has_img_obj = (
                            isinstance(cur_img, dict) and cur_img.get("@type") == "ImageObject"
                        ) or (
                            isinstance(cur_img, list)
                            and any(isinstance(x, dict) and x.get("@type") == "ImageObject" for x in cur_img)
                        )
                        if not has_img_obj:
                            obj["image"] = [
                                {
                                    "@type": "ImageObject",
                                    "url": thumb_url,
                                    "width": 1280,
                                    "height": 720,
                                    "representativeOfPage": True,
                                },
                                thumb_url,
                            ]
                            changed = True
                    auth = obj.get("author")
                    if isinstance(auth, dict):
                        if auth.get("url") != about_url:
                            auth["url"] = about_url
                            changed = True
                        if expected_author and auth.get("name") != expected_author:
                            auth["name"] = expected_author
                            changed = True
                    pub = obj.get("publisher")
                    if isinstance(pub, dict) and isinstance(pub.get("logo"), dict):
                        cur_logo = str(pub["logo"].get("url", ""))
                        if cur_logo.endswith("/assets/logo.png") or not cur_logo:
                            pub["logo"]["url"] = logo_url
                            changed = True
            if not changed:
                return match.group(0)
            patched = json.dumps(data, ensure_ascii=False)
            return f"{open_tag}{patched}{close_tag}"

        return re.sub(
            r'(<script\s+type=["\']application/ld\+json["\'][^>]*>)(.*?)(</script>)',
            _patch_block,
            body_html,
            flags=re.IGNORECASE | re.DOTALL,
        )

    @staticmethod
    def _validate_final_page_html(page_html: str, canonical_url: str, require_hreflang: bool = False) -> None:
        errors = []
        if '<meta charset="UTF-8"' not in page_html:
            errors.append("Missing <meta charset='UTF-8'> tag.")
        if "max-image-preview:large" not in page_html:
            errors.append("Missing max-image-preview:large robots directive for Google Discover.")
        leftover_ph = re.findall(r"__MM_[A-Z0-9_]+__", page_html)
        if leftover_ph:
            errors.append(f"Unreplaced placeholder(s) found: {sorted(set(leftover_ph))}.")
        if f'href="{html.escape(canonical_url, quote=True)}"' not in page_html:
            errors.append("Canonical URL missing from final HTML.")
        if require_hreflang and 'hreflang="x-default"' not in page_html:
            errors.append("Missing hreflang alternate tags on multilingual page.")
        ld_blocks = re.findall(
            r'<script\s+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
            page_html,
            flags=re.IGNORECASE | re.DOTALL,
        )
        for idx, raw_ld in enumerate(ld_blocks, 1):
            try:
                json.loads(raw_ld.strip())
            except Exception as exc:
                errors.append(f"Invalid JSON-LD block #{idx}: {exc}")
        if errors:
            raise ValueError("WebPublisher pre-upload check failed -> " + " | ".join(errors))

    def _get_file_info(self, path: str) -> dict | None:
        url = f"{self.api_base}/{path.lstrip('/')}"
        resp = requests.get(
            url,
            headers=self.headers,
            params={"ref": self.branch},
            timeout=25,
        )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.json()

    def _put_file(self, path: str, content_bytes: bytes, message: str, max_retries: int = 3) -> dict:
        if not self.is_configured():
            raise RuntimeError("WEB_GH_TOKEN or WEB_REPO is missing for WebPublisher.")
        clean_path = path.lstrip("/")
        url = f"{self.api_base}/{clean_path}"
        for attempt in range(1, max_retries + 1):
            existing = self._get_file_info(clean_path)
            payload = {
                "message": message,
                "content": base64.b64encode(content_bytes).decode("ascii"),
                "branch": self.branch,
            }
            if existing and "sha" in existing:
                payload["sha"] = existing["sha"]
            resp = requests.put(url, headers=self.headers, json=payload, timeout=30)
            if resp.status_code in (500, 502, 503, 504) and attempt < max_retries:
                time.sleep(2 * attempt)
                continue
            resp.raise_for_status()
            return resp.json()
        raise RuntimeError(f"Failed to upload {clean_path} after {max_retries} attempts.")

    def _resolve_branch_head_and_tree(self) -> tuple[str, str]:
        br_url = f"{self.repo_api}/branches/{self.branch}"
        r = requests.get(br_url, headers=self.headers, timeout=25)
        if r.status_code == 404:
            repo_r = requests.get(self.repo_api, headers=self.headers, timeout=25)
            if repo_r.status_code == 404:
                raise RuntimeError(
                    f"GitHub API 404 on repo '{self.repo}' (using {self.token_source}). "
                    "Add WEB_GH_TOKEN secret with Contents Read/Write permission on marketmunafa-web in Actions secrets."
                )
            repo_r.raise_for_status()
            default_br = str(repo_r.json().get("default_branch") or "").strip()
            if default_br and default_br != self.branch:
                print(f"   ℹ️ Auto-switched branch from '{self.branch}' to repo default '{default_br}'.")
                self.branch = default_br
                r = requests.get(f"{self.repo_api}/branches/{self.branch}", headers=self.headers, timeout=25)
        r.raise_for_status()
        commit_obj = r.json()["commit"]
        return commit_obj["sha"], commit_obj["commit"]["tree"]["sha"]

    def _commit_files_atomic(self, files_map: dict[str, bytes], message: str) -> str:
        if not self.is_configured():
            raise RuntimeError("WEB_GH_TOKEN or WEB_REPO is missing for WebPublisher.")
        if not files_map:
            return ""
        try:
            head_sha, base_tree_sha = self._resolve_branch_head_and_tree()
            tree_items = []
            blobs_url = f"{self.repo_api}/git/blobs"
            sha_by_digest: dict[str, str] = {}
            for rel_path, raw_bytes in files_map.items():
                digest = hashlib.sha256(raw_bytes).hexdigest()
                blob_sha = sha_by_digest.get(digest)
                if not blob_sha:
                    blob_resp = requests.post(
                        blobs_url,
                        headers=self.headers,
                        json={
                            "content": base64.b64encode(raw_bytes).decode("ascii"),
                            "encoding": "base64",
                        },
                        timeout=30,
                    )
                    blob_resp.raise_for_status()
                    blob_sha = blob_resp.json()["sha"]
                    sha_by_digest[digest] = blob_sha
                tree_items.append({
                    "path": rel_path.lstrip("/"),
                    "mode": "100644",
                    "type": "blob",
                    "sha": blob_sha,
                })
            tree_resp = requests.post(
                f"{self.repo_api}/git/trees",
                headers=self.headers,
                json={"base_tree": base_tree_sha, "tree": tree_items},
                timeout=30,
            )
            tree_resp.raise_for_status()
            new_tree_sha = tree_resp.json()["sha"]
            new_commit_resp = requests.post(
                f"{self.repo_api}/git/commits",
                headers=self.headers,
                json={
                    "message": message,
                    "tree": new_tree_sha,
                    "parents": [head_sha],
                },
                timeout=30,
            )
            new_commit_resp.raise_for_status()
            new_commit_sha = new_commit_resp.json()["sha"]
            patch_url = f"{self.repo_api}/git/refs/heads/{self.branch}"
            patch_resp = requests.patch(
                patch_url,
                headers=self.headers,
                json={"sha": new_commit_sha, "force": False},
                timeout=25,
            )
            patch_resp.raise_for_status()
            return new_commit_sha
        except requests.HTTPError as http_err:
            status = http_err.response.status_code if http_err.response is not None else 0
            if status in (409, 422):
                raise
            print(f"   ⚠️ Atomic Git API failed (HTTP {status}, token={self.token_source}); trying Contents API fallback...")
            for rel_path, raw_bytes in files_map.items():
                self._put_file(rel_path, raw_bytes, f"{message} [{rel_path}]")
            return "contents-api-fallback"

    def _run_with_conflict_retry(self, fn, max_retries: int = 4):
        for attempt in range(1, max_retries + 1):
            try:
                return fn()
            except requests.HTTPError as exc:
                status = exc.response.status_code if exc.response is not None else 0
                if status in (409, 422, 500, 502, 503, 504) and attempt < max_retries:
                    time.sleep(1.8 * attempt)
                    continue
                raise

    def _read_text_file(self, path: str, default: str = "") -> str:
        info = self._get_file_info(path)
        if not info:
            return default
        if info.get("content"):
            raw = base64.b64decode(info["content"])
            return raw.decode("utf-8", errors="replace")
        dl_url = info.get("download_url")
        if dl_url:
            r = requests.get(dl_url, headers=self.headers, timeout=25)
            if r.status_code == 200:
                return r.text
        return default

    def _read_json_list(self, path: str) -> list[dict]:
        raw = self._read_text_file(path, default="[]")
        try:
            data = json.loads(raw)
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _read_json_dict(self, path: str) -> dict:
        raw = self._read_text_file(path, default="{}")
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def fetch_existing_posts(self, limit: int = 50) -> list[dict]:
        """posts/index.json અને જરૂર પડે તો ઓટોમેટિક આર્કાઇવ પેજ (posts/page-2.json...) વાંચે છે."""
        try:
            items = self._read_json_list(PRIMARY_INDEX_PATH)
            if not items:
                items = self._read_json_list(BACKUP_INDEX_PATH)
            if len(items) < limit:
                meta = self._read_json_dict(INDEX_META_PATH)
                total_pages = int(meta.get("total_pages") or 1)
                seen_keys = {self._normalize_url_key(x.get("url", "")) for x in items if isinstance(x, dict)}
                for page_no in range(2, min(total_pages, MAX_ARCHIVE_PAGES) + 1):
                    if len(items) >= limit:
                        break
                    extra = self._read_json_list(f"posts/page-{page_no}.json")
                    if not extra:
                        break
                    for x in extra:
                        if not isinstance(x, dict):
                            continue
                        k = self._normalize_url_key(x.get("url", ""))
                        if k and k not in seen_keys:
                            seen_keys.add(k)
                            items.append(x)
            return items[:limit]
        except Exception as e:
            print(f"⚠️ Could not load posts index: {e}")
        return []

    def upload_thumbnail(self, image_bytes: bytes, slug: str, ext: str = "jpg") -> str:
        ext = ext.lstrip(".").lower() or "jpg"
        now = datetime.datetime.now(IST_TZ)
        rel_path = f"assets/thumbs/{now.year}/{now.month:02d}/{slug}.{ext}"
        self._put_file(rel_path, image_bytes, f"Add thumbnail for {slug}")
        return urljoin(self.site_base_url + "/", rel_path)

    def build_post_html(
        self,
        title: str,
        body_html: str,
        labels: list[str] | None = None,
        description: str = "",
        thumb_url: str = "",
        canonical_url: str = "",
        published_iso: str = "",
        lang_code: str = "en",
        hreflang_urls: dict[str, str] | None = None,
    ) -> str:
        lc = lang_code if lang_code in LANG_META else "en"
        lm = LANG_META[lc]
        safe_title = html.escape(title, quote=True)
        raw_desc = (description or self._plain_text_from_html(body_html)).strip()
        safe_desc = html.escape(self.truncate_text(raw_desc, max_len=155, lang_code=lc), quote=True)
        pub_date = published_iso or datetime.datetime.now(IST_TZ).isoformat(timespec="seconds")
        pub_display = pub_date[:10]
        pub_year = pub_date[:4]
        primary_cat = html.escape(labels[0] if labels else "MARKET NEWS", quote=True)
        safe_author = html.escape(self._author_for_lang(lc), quote=True)
        safe_canonical = html.escape(canonical_url, quote=True)
        safe_thumb = html.escape(thumb_url, quote=True)
        safe_logo = html.escape(f"{self.site_base_url}/logo.png?v=2", quote=True)
        wa_share_href = html.escape(
            f"https://api.whatsapp.com/send?text={quote(f'{title} — {canonical_url}')}",
            quote=True,
        )

        url_results = html.escape(self._static_page_url("results"), quote=True)
        url_orders = html.escape(self._static_page_url("orders"), quote=True)
        url_tools = html.escape(self._static_page_url("tools"), quote=True)
        url_about = html.escape(self._static_page_url("about"), quote=True)
        url_contact = html.escape(self._static_page_url("contact"), quote=True)
        url_privacy = html.escape(self._static_page_url("privacy"), quote=True)
        url_disclaimer = html.escape(self._static_page_url("disclaimer"), quote=True)

        hreflang_tags = ""
        og_alt_locales = ""
        if hreflang_urls:
            hl_lines = []
            alt_loc_lines = []
            for code in LANG_ORDER:
                u = hreflang_urls.get(code)
                if not u:
                    continue
                esc_u = html.escape(u, quote=True)
                hl_lines.append(f'  <link rel="alternate" hreflang="{LANG_META[code]["hreflang"]}" href="{esc_u}" />')
                if code != lc:
                    alt_loc_lines.append(f'  <meta property="og:locale:alternate" content="{LANG_META[code]["og_locale"]}" />')
            default_u = hreflang_urls.get("en") or canonical_url
            if default_u:
                hl_lines.append(f'  <link rel="alternate" hreflang="x-default" href="{html.escape(default_u, quote=True)}" />')
            if hl_lines:
                hreflang_tags = "\n" + "\n".join(hl_lines)
            if alt_loc_lines:
                og_alt_locales = "\n" + "\n".join(alt_loc_lines)

        preload_thumb_tag = ""
        if safe_thumb:
            preload_thumb_tag = f'\n  <link rel="preload" as="image" href="{safe_thumb}" fetchpriority="high" />'
            og_image_tags = (
                f'\n  <meta property="og:image" content="{safe_thumb}" />'
                f'\n  <meta property="og:image:width" content="1280" />'
                f'\n  <meta property="og:image:height" content="720" />'
                f'\n  <meta property="og:image:alt" content="{safe_title}" />'
                f'\n  <meta name="twitter:card" content="summary_large_image" />'
                f'\n  <meta name="twitter:image" content="{safe_thumb}" />'
                f'\n  <meta name="twitter:image:alt" content="{safe_title}" />'
            )
        else:
            og_image_tags = '\n  <meta name="twitter:card" content="summary" />'

        ga_block = ""
        if GA_MEASUREMENT_ID:
            safe_ga = html.escape(GA_MEASUREMENT_ID, quote=True)
            ga_block = f"""  <!-- Google tag (gtag.js) -->
  <script async src="https://www.googletagmanager.com/gtag/js?id={safe_ga}"></script>
  <script>
    window.dataLayer = window.dataLayer || [];
    function gtag(){{dataLayer.push(arguments);}}
    gtag('js', new Date());
    gtag('config', '{safe_ga}');
  </script>
"""

        thumb_block = ""
        if safe_thumb and "<img" not in body_html.lower():
            thumb_block = (
                f'\n      <img src="{safe_thumb}" alt="{safe_title}" width="1280" height="720" '
                f'loading="eager" fetchpriority="high" '
                f'style="width:100%;height:auto;border-radius:10px;margin:14px 0;" />'
            )

        wa_box = ""
        if WHATSAPP_CHANNEL_URL:
            safe_wa = html.escape(WHATSAPP_CHANNEL_URL, quote=True)
            wa_box = f"""
      <div class="wa-cta-box">
        <span>{html.escape(lm["wa_cta"])}</span>
        <a href="{safe_wa}" target="_blank" rel="noopener noreferrer">{html.escape(lm["wa_btn"])}</a>
      </div>"""

        return f"""<!DOCTYPE html>
<html lang="{lm['html_lang']}">
<head>
  <meta charset="UTF-8" />
{ga_block}  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{safe_title} | Market Munafa</title>
  <meta name="description" content="{safe_desc}" />
  <meta name="author" content="{safe_author}" />
  <meta name="robots" content="index, follow, max-image-preview:large, max-snippet:-1, max-video-preview:-1" />
  <link rel="canonical" href="{safe_canonical}" />{hreflang_tags}{preload_thumb_tag}
  <link rel="icon" type="image/png" sizes="48x48" href="{safe_logo}" />
  <link rel="icon" type="image/png" sizes="192x192" href="{safe_logo}" />
  <link rel="shortcut icon" type="image/png" href="{safe_logo}" />
  <link rel="apple-touch-icon" sizes="180x180" href="{safe_logo}" />
  <meta property="og:site_name" content="Market Munafa" />
  <meta property="og:locale" content="{lm['og_locale']}" />{og_alt_locales}
  <meta property="og:type" content="article" />
  <meta property="og:title" content="{safe_title}" />
  <meta property="og:description" content="{safe_desc}" />
  <meta property="og:url" content="{safe_canonical}" />
  <meta property="article:section" content="{primary_cat}" />
  <meta property="article:published_time" content="{pub_date}" />
  <meta property="article:modified_time" content="{pub_date}" />{og_image_tags}
  <meta name="twitter:title" content="{safe_title}" />
  <meta name="twitter:description" content="{safe_desc}" />
  <script async type="application/javascript" src="https://news.google.com/swg/js/v1/swg-basic.js"></script>
  <script>
    (self.SWG_BASIC = self.SWG_BASIC || []).push( basicSubscriptions => {{
      basicSubscriptions.init({{
        type: "NewsArticle",
        isPartOfType: ["Product"],
        isPartOfProductId: "CAowvrvIDA:openaccess",
        clientOptions: {{ theme: "light", lang: "{lm['swg_lang']}" }},
      }});
    }});
  </script>
  <script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=ca-pub-2926661046211880" crossorigin="anonymous"></script>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin="anonymous" />
  <link href="{lm['font_href']}" rel="stylesheet" />
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{ font-family: {lm['font_css']}; background: #f3f5f8; color: #0f172a; line-height: 1.75; padding-bottom: 64px; }}
    .mm-topstrip {{ background: #071122; color: #cbd5e1; font-size: 12px; padding: 6px 16px; border-bottom: 1px solid #1e293b; }}
    .mm-topstrip-in {{ max-width: 1120px; margin: 0 auto; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }}
    .mm-topstrip a {{ color: #fbbf24; text-decoration: none; font-weight: 700; }}
    header {{ background: #0b162c; color: #fff; border-bottom: 3px solid #f59e0b; position: sticky; top: 0; z-index: 40; box-shadow: 0 2px 12px rgba(2,6,23,0.22); }}
    .hdr-in {{ max-width: 1120px; margin: 0 auto; padding: 12px 16px; display: flex; align-items: center; justify-content: space-between; gap: 14px; flex-wrap: wrap; }}
    a.brand {{ display: inline-flex; align-items: center; gap: 8px; color: #facc15; text-decoration: none; font-weight: 800; font-size: 21px; letter-spacing: 0.3px; }}
    a.brand span.sub {{ font-size: 11px; background: #0f766e; color: #fff; padding: 2px 7px; border-radius: 4px; font-weight: 700; }}
    nav.main-nav {{ display: flex; gap: 16px; flex-wrap: wrap; font-size: 13.5px; }}
    nav.main-nav a {{ color: #e2e8f0; text-decoration: none; font-weight: 600; }}
    nav.main-nav a:hover {{ color: #facc15; }}
    .wrap {{ max-width: 920px; margin: 20px auto; padding: 0 14px; }}
    .breadcrumb {{ font-size: 12.5px; color: #64748b; margin-bottom: 12px; display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }}
    .breadcrumb a {{ color: #1d4ed8; text-decoration: none; font-weight: 600; }}
    .post-shell {{ background: #fff; border: 1px solid #dbe3ee; border-radius: 12px; padding: 26px; box-shadow: 0 2px 12px rgba(15,23,42,0.05); }}
    .tag-row {{ display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin-bottom: 10px; }}
    .badge {{ display: inline-block; background: #0b162c; color: #facc15; font-size: 11.5px; font-weight: 800; padding: 4px 10px; border-radius: 4px; letter-spacing: 0.4px; text-transform: uppercase; }}
    .verified-pill {{ font-size: 11.5px; font-weight: 700; color: #047857; background: #ecfdf5; border: 1px solid #a7f3d0; padding: 3px 9px; border-radius: 20px; }}
    h1 {{ font-size: 27px; line-height: 1.32; margin-bottom: 12px; color: #0b162c; font-weight: 800; }}
    .meta-bar {{ display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; padding: 10px 0 14px 0; border-top: 1px solid #e2e8f0; border-bottom: 1px solid #e2e8f0; margin-bottom: 18px; font-size: 13px; color: #475569; }}
    .meta-bar a.author {{ color: #1d4ed8; text-decoration: none; font-weight: 700; }}
    .share-wa {{ display: inline-flex; align-items: center; gap: 6px; background: #16a34a; color: #fff; text-decoration: none; font-weight: 700; font-size: 12.5px; padding: 6px 12px; border-radius: 6px; }}
    .wa-cta-box {{ margin-top: 22px; padding: 15px 18px; background: linear-gradient(90deg, #064e3b 0%, #0f766e 100%); color: #fff; border-radius: 10px; display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; font-size: 14px; font-weight: 600; }}
    .wa-cta-box a {{ background: #25d366; color: #052e16; text-decoration: none; font-weight: 800; padding: 9px 16px; border-radius: 6px; white-space: nowrap; }}
    footer {{ text-align: center; padding: 24px 14px; color: #64748b; font-size: 13px; border-top: 1px solid #dbe3ee; margin-top: 26px; background: #fff; }}
    footer a {{ color: #1d4ed8; text-decoration: none; margin: 0 8px; font-weight: 600; }}
    .mob-bar {{ display: none; position: fixed; bottom: 0; left: 0; right: 0; background: #0b162c; border-top: 2px solid #f59e0b; z-index: 50; padding: 7px 6px; }}
    .mob-bar-in {{ display: grid; grid-template-columns: repeat(4, 1fr); text-align: center; gap: 4px; }}
    .mob-bar a {{ color: #e2e8f0; text-decoration: none; font-size: 11.5px; font-weight: 700; padding: 4px 2px; border-radius: 6px; }}
    @media (max-width: 680px) {{
      .post-shell {{ padding: 16px; }}
      h1 {{ font-size: 21px; }}
      nav.main-nav {{ display: none; }}
      .mob-bar {{ display: block; }}
    }}
  </style>
</head>
<body>
  <div class="mm-topstrip">
    <div class="mm-topstrip-in">
      <span>NSE / BSE Verified Filings &amp; Equity Desk</span>
      <span><a href="{url_orders}">Order Tracker</a> &nbsp;|&nbsp; <a href="{url_results}">Quarterly Results</a> &nbsp;|&nbsp; <a href="{url_tools}">Free Tools</a></span>
    </div>
  </div>
  <header>
    <div class="hdr-in">
      <a class="brand" href="{self.site_base_url}/">MARKET MUNAFA <span class="sub">LIVE DESK</span></a>
      <nav class="main-nav">
        <a href="{self.site_base_url}/">Home</a>
        <a href="{url_orders}">Order Tracker</a>
        <a href="{url_results}">Quarterly Results</a>
        <a href="{url_tools}">Free Tools</a>
        <a href="{url_about}">About</a>
        <a href="{url_disclaimer}">Disclaimer</a>
      </nav>
    </div>
  </header>
  <main class="wrap">
    <div class="breadcrumb">
      <a href="{self.site_base_url}/">Home</a> &rsaquo; <span>{primary_cat}</span>
    </div>
    <div class="post-shell">
      <div class="tag-row">
        <span class="badge">{primary_cat}</span>
        <span class="verified-pill">&#10003; {html.escape(lm['verified_badge'])}</span>
      </div>
      <h1>{safe_title}</h1>
      <div class="meta-bar">
        <div>{lm['pub_label']}: <time datetime="{pub_date}">{pub_display}</time> &nbsp;|&nbsp; {lm['by_label']} <a class="author" href="{url_about}">{safe_author}</a></div>
        <a class="share-wa" href="{wa_share_href}" target="_blank" rel="noopener noreferrer">{html.escape(lm['share_wa'])}</a>
      </div>{thumb_block}
      <div class="content">
        {body_html}
      </div>{wa_box}
    </div>
  </main>
  <footer>
    <p>&copy; {pub_year} Market Munafa | Independent Indian Equity News &amp; Financial Data</p>
    <p style="margin-top:6px;">
      <a href="{url_about}">About Us</a> |
      <a href="{url_contact}">Contact</a> |
      <a href="{url_privacy}">Privacy Policy</a> |
      <a href="{url_disclaimer}">Disclaimer</a>
    </p>
  </footer>
  <nav class="mob-bar" aria-label="Mobile Navigation">
    <div class="mob-bar-in">
      <a href="{self.site_base_url}/">Home</a>
      <a href="{url_orders}">Orders</a>
      <a href="{url_results}">Results</a>
      <a href="{url_tools}">Tools</a>
    </div>
  </nav>
</body>
</html>
"""

    def _normalize_post_entry(self, raw_item: dict) -> dict:
        thumb_val = raw_item.get("thumb") or raw_item.get("thumbnail") or ""
        desc_val = raw_item.get("excerpt") or raw_item.get("description") or ""
        normalized = dict(raw_item)
        normalized["thumb"] = thumb_val
        normalized["thumbnail"] = thumb_val
        normalized["excerpt"] = desc_val
        normalized["description"] = desc_val
        return normalized

    def _dedup_post_list(self, raw_items: list[dict]) -> list[dict]:
        merged = []
        seen_urls = set()
        for raw_item in raw_items:
            if not isinstance(raw_item, dict):
                continue
            u_key = self._normalize_url_key(raw_item.get("url", ""))
            if not u_key or u_key in seen_urls:
                continue
            seen_urls.add(u_key)
            merged.append(self._normalize_post_entry(raw_item))
        return merged

    def _build_paginated_index_files(
        self,
        post_entry: dict,
        page_size: int = INDEX_PAGE_SIZE,
        max_archive_pages: int = MAX_ARCHIVE_PAGES,
    ) -> dict[str, bytes]:
        """
        ઓટોમેટિક આર્કાઇવ પેજિનેશન:
        - તાજી `page_size` (ડિફોલ્ટ 150) પોસ્ટ્સ `posts/index.json` અને `posts.json` માં રહે છે.
        - જ્યારે લિમિટ ફુલ થાય ત્યારે જૂની પોસ્ટ્સ ગાયબ થવાને બદલે આપમેળે `posts/page-2.json`, `posts/page-3.json` માં શિફ્ટ થાય છે.
        - `posts/meta.json` માં `total_pages` અને `page_size` સેવ થાય છે જેથી હોમપેજ પર Load More બટન સ્મૂધ ચાલે.
        """
        primary_items = self._read_json_list(PRIMARY_INDEX_PATH)
        backup_items = self._read_json_list(BACKUP_INDEX_PATH)
        meta_old = self._read_json_dict(INDEX_META_PATH)
        existing_total_pages = max(1, int(meta_old.get("total_pages") or 1))

        page1_merged = self._dedup_post_list([post_entry] + primary_items + backup_items)
        page1_slice = page1_merged[:page_size]
        overflow = page1_merged[page_size:]

        files_out: dict[str, bytes] = {}
        p1_bytes = json.dumps(page1_slice, ensure_ascii=False, indent=2).encode("utf-8")
        files_out[PRIMARY_INDEX_PATH] = p1_bytes
        files_out[BACKUP_INDEX_PATH] = p1_bytes

        new_total_pages = existing_total_pages
        page_no = 2
        while overflow and page_no <= max_archive_pages:
            arch_path = f"posts/page-{page_no}.json"
            existing_arch = self._read_json_list(arch_path)
            combined_arch = self._dedup_post_list(overflow + existing_arch)
            page_slice = combined_arch[:page_size]
            overflow = combined_arch[page_size:]
            files_out[arch_path] = json.dumps(page_slice, ensure_ascii=False, indent=2).encode("utf-8")
            new_total_pages = max(new_total_pages, page_no)
            page_no += 1

        meta_obj = {
            "page_size": page_size,
            "total_pages": new_total_pages,
            "page1_count": len(page1_slice),
            "updated_at": datetime.datetime.now(IST_TZ).isoformat(timespec="seconds"),
        }
        files_out[INDEX_META_PATH] = json.dumps(meta_obj, ensure_ascii=False, indent=2).encode("utf-8")
        return files_out

    def _build_merged_index_bytes(self, post_entry: dict, max_items: int = INDEX_PAGE_SIZE) -> bytes:
        primary_items = self._read_json_list(PRIMARY_INDEX_PATH)
        backup_items = self._read_json_list(BACKUP_INDEX_PATH)
        merged = self._dedup_post_list([post_entry] + primary_items + backup_items)
        return json.dumps(merged[:max_items], ensure_ascii=False, indent=2).encode("utf-8")

    def _build_updated_sitemap_bytes(self, urls: list[str], lastmod: str | None = None) -> bytes:
        today = lastmod or datetime.datetime.now(IST_TZ).strftime("%Y-%m-%d")
        norm_urls = []
        for u in urls:
            if not u:
                continue
            full_u = u if u.startswith(self.site_base_url) else urljoin(self.site_base_url + "/", u.lstrip("/"))
            if full_u not in norm_urls:
                norm_urls.append(full_u)
        xml_text = self._read_text_file("sitemap.xml", default="")
        xml_text = re.sub(r"https?://[a-zA-Z0-9.-]*workers\.dev", self.site_base_url, xml_text)
        if not xml_text.strip() or "</urlset>" not in xml_text:
            base_urls = [
                f"{self.site_base_url}/",
                self._static_page_url("results"),
                self._static_page_url("orders"),
                self._static_page_url("tools"),
                self._static_page_url("about"),
                self._static_page_url("contact"),
                self._static_page_url("privacy"),
                self._static_page_url("disclaimer"),
            ]
            blocks = []
            for bu in base_urls:
                prio = "1.0" if bu.endswith("/") else "0.7"
                blocks.append(
                    f"  <url>\n    <loc>{xml_escape(bu)}</loc>\n    <lastmod>{today}</lastmod>\n    <priority>{prio}</priority>\n  </url>"
                )
            xml_text = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                + "\n".join(blocks)
                + "\n</urlset>\n"
            )
        for new_url in norm_urls:
            esc_new_url = xml_escape(new_url)
            alt_url = esc_new_url[:-5] if esc_new_url.endswith(".html") else f"{esc_new_url}.html"
            loc_pattern = re.compile(
                r"<url>\s*<loc>(?:" + re.escape(esc_new_url) + r"|" + re.escape(alt_url) + r")</loc>.*?</url>",
                re.DOTALL,
            )
            entry_xml = (
                f"  <url>\n"
                f"    <loc>{esc_new_url}</loc>\n"
                f"    <lastmod>{today}</lastmod>\n"
                f"    <priority>0.8</priority>\n"
                f"  </url>"
            )
            if loc_pattern.search(xml_text):
                xml_text = loc_pattern.sub(entry_xml, xml_text)
            else:
                xml_text = xml_text.replace("</urlset>", entry_xml + "\n</urlset>")
        return xml_text.encode("utf-8")

    def _build_updated_news_sitemap_bytes(
        self,
        new_items: list[dict],
        pub_dt: datetime.datetime | None = None,
    ) -> bytes:
        now_ist = pub_dt or datetime.datetime.now(IST_TZ)
        cutoff = now_ist - datetime.timedelta(hours=48)
        pub_iso = now_ist.isoformat(timespec="seconds")
        new_keys = {self._normalize_url_key(it.get("url", "")) for it in new_items if it.get("url")}
        existing_xml = self._read_text_file("news-sitemap.xml", default="")
        existing_xml = re.sub(r"https?://[a-zA-Z0-9.-]*workers\.dev", self.site_base_url, existing_xml)
        entries = []
        url_blocks = re.findall(r"<url>(.*?)</url>", existing_xml, flags=re.DOTALL)
        for blk in url_blocks:
            loc_m = re.search(r"<loc>(.*?)</loc>", blk, flags=re.DOTALL)
            dt_m = re.search(r"<news:publication_date>(.*?)</news:publication_date>", blk, flags=re.DOTALL)
            ttl_m = re.search(r"<news:title>(.*?)</news:title>", blk, flags=re.DOTALL)
            lang_m = re.search(r"<news:language>(.*?)</news:language>", blk, flags=re.DOTALL)
            if not (loc_m and dt_m and ttl_m):
                continue
            loc_val = loc_m.group(1).strip()
            dt_val = dt_m.group(1).strip()
            if self._normalize_url_key(html.unescape(loc_val)) in new_keys:
                continue
            try:
                parsed_dt = datetime.datetime.fromisoformat(dt_val)
                if parsed_dt.tzinfo is None:
                    parsed_dt = parsed_dt.replace(tzinfo=IST_TZ)
                if parsed_dt >= cutoff:
                    entries.append({
                        "loc": loc_val,
                        "date": dt_val,
                        "title": ttl_m.group(1).strip(),
                        "lang": (lang_m.group(1).strip() if lang_m else "en"),
                    })
            except Exception:
                continue
        fresh_entries = []
        for it in new_items:
            u = str(it.get("url") or "").strip()
            t = str(it.get("title") or "").strip()
            lg = str(it.get("language") or "en").strip()
            if not u or not t:
                continue
            fresh_entries.append({
                "loc": xml_escape(u),
                "date": pub_iso,
                "title": xml_escape(t),
                "lang": lg,
            })
        entries = (fresh_entries + entries)[:500]
        blocks = []
        for e in entries:
            blocks.append(
                f"  <url>\n"
                f"    <loc>{e['loc']}</loc>\n"
                f"    <news:news>\n"
                f"      <news:publication>\n"
                f"        <news:name>Market Munafa</news:name>\n"
                f"        <news:language>{e['lang']}</news:language>\n"
                f"      </news:publication>\n"
                f"      <news:publication_date>{e['date']}</news:publication_date>\n"
                f"      <news:title>{e['title']}</news:title>\n"
                f"    </news:news>\n"
                f"  </url>"
            )
        news_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"\n'
            '        xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">\n'
            + "\n".join(blocks)
            + "\n</urlset>\n"
        )
        return news_xml.encode("utf-8")

    def update_posts_index(self, post_entry: dict, max_items: int = INDEX_PAGE_SIZE) -> None:
        def _do_update():
            idx_files = self._build_paginated_index_files(post_entry, page_size=max_items)
            self._commit_files_atomic(
                idx_files,
                f"Update paginated posts index: {post_entry.get('slug', 'post')}",
            )
        self._run_with_conflict_retry(_do_update)

    def upsert_order_tracker_entry(self, order_entry: dict, max_items: int = 1000) -> None:
        def _norm_comp(s: str) -> str:
            s = re.sub(r"\b(limited|ltd|india|ind|private|pvt|corporation|corp)\b", "", str(s or "").lower())
            return re.sub(r"[^a-z0-9]+", " ", s).strip()

        def _safe_round_val(val) -> int:
            try:
                return round(float(val or 0))
            except Exception:
                return 0

        def _do_update():
            existing = self._read_json_list(ORDERS_DATA_PATH)
            merged = []
            seen_urls = set()
            seen_fps = set()
            for raw in [order_entry] + existing:
                if not isinstance(raw, dict) or not raw.get("company_name"):
                    continue
                u_key = self._normalize_url_key(raw.get("article_url", ""))
                c_key = _norm_comp(raw.get("company_name", ""))
                val_round = _safe_round_val(raw.get("order_value_cr"))
                day_key = str(raw.get("iso_date") or "")[:10]
                fp = f"{c_key}|{val_round}|{day_key}"
                if u_key and u_key in seen_urls:
                    continue
                if val_round > 0 and fp in seen_fps:
                    continue
                if u_key:
                    seen_urls.add(u_key)
                if val_round > 0:
                    seen_fps.add(fp)
                merged.append(raw)
            merged.sort(key=lambda x: str(x.get("iso_date") or ""), reverse=True)
            encoded = json.dumps(merged[:max_items], ensure_ascii=False, indent=2).encode("utf-8")
            self._put_file(
                ORDERS_DATA_PATH,
                encoded,
                f"Update {ORDERS_DATA_PATH}: {str(order_entry.get('company_name', 'order'))[:40]}",
            )
        self._run_with_conflict_retry(_do_update)

    def update_sitemap(self, new_url: str, lastmod: str | None = None) -> None:
        def _do_update():
            xml_bytes = self._build_updated_sitemap_bytes([new_url], lastmod=lastmod)
            self._put_file("sitemap.xml", xml_bytes, f"Update sitemap.xml with {new_url}")
        self._run_with_conflict_retry(_do_update)

    def update_news_sitemap(
        self,
        new_url: str,
        title: str,
        pub_dt: datetime.datetime | None = None,
        language: str = "en",
    ) -> None:
        def _do_update():
            xml_bytes = self._build_updated_news_sitemap_bytes(
                [{"url": new_url, "title": title, "language": language}],
                pub_dt=pub_dt,
            )
            self._put_file("news-sitemap.xml", xml_bytes, f"Update Google News sitemap: {title[:55]}")
        self._run_with_conflict_retry(_do_update)

    def _prepare_thumb_asset(
        self,
        now: datetime.datetime,
        slug: str,
        thumb_url: str = "",
        local_thumb_path: str | None = None,
        thumb_bytes: bytes | None = None,
        thumb_ext: str = "jpg",
    ) -> tuple[str, str | None, bytes | None]:
        img_data = thumb_bytes
        ext = thumb_ext
        if not img_data and local_thumb_path and os.path.exists(local_thumb_path):
            with open(local_thumb_path, "rb") as f:
                img_data = f.read()
            ext = os.path.splitext(local_thumb_path)[1].lstrip(".") or "jpg"
        if img_data:
            ext = ext.lstrip(".").lower() or "jpg"
            rel_path = f"assets/thumbs/{now.year}/{now.month:02d}/{slug}.{ext}"
            return urljoin(self.site_base_url + "/", rel_path), rel_path, img_data
        return (thumb_url or f"{self.site_base_url}/logo.png"), None, None

    def publish_post(
        self,
        title: str,
        body_html: str,
        labels: list[str] | None = None,
        description: str = "",
        thumb_url: str = "",
        local_thumb_path: str | None = None,
        thumb_bytes: bytes | None = None,
        thumb_ext: str = "jpg",
        custom_slug: str | None = None,
    ) -> dict:
        now = datetime.datetime.now(IST_TZ)
        iso_str = now.isoformat(timespec="seconds")
        slug = custom_slug or f"{self.slugify(title)}-{now.strftime('%H%M%S')}"
        post_path = f"posts/{now.year}/{now.month:02d}/{slug}.html"
        public_rel_path = f"posts/{now.year}/{now.month:02d}/{slug}" if self.use_clean_urls else post_path
        post_url = urljoin(self.site_base_url + "/", public_rel_path)

        final_thumb_url, thumb_rel_path, thumb_raw_bytes = self._prepare_thumb_asset(
            now=now,
            slug=slug,
            thumb_url=thumb_url,
            local_thumb_path=local_thumb_path,
            thumb_bytes=thumb_bytes,
            thumb_ext=thumb_ext,
        )
        if thumb_url and thumb_url in body_html and final_thumb_url != thumb_url:
            body_html = body_html.replace(thumb_url, final_thumb_url)
        body_html = body_html.replace("__MM_THUMB_URL__", final_thumb_url)
        body_html = body_html.replace("__MM_POST_URL__", post_url)
        body_html = body_html.replace("__MM_URL_EN__", post_url)
        body_html = self._clean_internal_static_links(body_html)
        body_html = self._inject_schema_url(
            body_html,
            post_url,
            in_language="en-IN",
            lang_code="en",
            thumb_url=final_thumb_url,
        )

        clean_desc = self.truncate_text(
            description or self._plain_text_from_html(body_html),
            max_len=155,
            lang_code="en",
        )
        writing_style = self._extract_writing_style(body_html)

        page_html = self.build_post_html(
            title=title,
            body_html=body_html,
            labels=labels,
            description=clean_desc,
            thumb_url=final_thumb_url,
            canonical_url=post_url,
            published_iso=iso_str,
            lang_code="en",
        )
        self._validate_final_page_html(page_html, post_url, require_hreflang=False)

        post_index_entry = {
            "title": title,
            "slug": slug,
            "url": post_url,
            "labels": labels or ["MARKET NEWS"],
            "category": (labels[0] if labels else "MARKET NEWS"),
            "excerpt": clean_desc,
            "description": clean_desc,
            "thumb": final_thumb_url,
            "thumbnail": final_thumb_url,
            "date": now.strftime("%d %b %Y"),
            "iso_date": iso_str,
        }
        if writing_style:
            post_index_entry["writing_style"] = writing_style

        def _do_atomic_publish():
            files_map = {post_path: page_html.encode("utf-8")}
            if thumb_rel_path and thumb_raw_bytes:
                files_map[thumb_rel_path] = thumb_raw_bytes
            files_map.update(self._build_paginated_index_files(post_index_entry))
            files_map["sitemap.xml"] = self._build_updated_sitemap_bytes([post_url], lastmod=now.strftime("%Y-%m-%d"))
            files_map["news-sitemap.xml"] = self._build_updated_news_sitemap_bytes(
                [{"url": post_url, "title": title, "language": "en"}],
                pub_dt=now,
            )
            self._commit_files_atomic(files_map, f"Publish post: {title[:60]}")

        self._run_with_conflict_retry(_do_atomic_publish)
        return {
            "ok": True,
            "url": post_url,
            "path": post_path,
            "thumbnail": final_thumb_url,
        }

    def publish_multilingual_post(
        self,
        lang_payloads: dict[str, dict],
        labels: list[str] | None = None,
        thumb_url: str = "",
        local_thumb_path: str | None = None,
        thumb_bytes: bytes | None = None,
        thumb_ext: str = "jpg",
        custom_slug: str | None = None,
    ) -> dict:
        if "en" not in lang_payloads or not lang_payloads["en"].get("title"):
            raise ValueError("publish_multilingual_post requires at least an 'en' payload with 'title'.")

        now = datetime.datetime.now(IST_TZ)
        iso_str = now.isoformat(timespec="seconds")
        en_title = str(lang_payloads["en"]["title"]).strip()
        slug = custom_slug or f"{self.slugify(en_title)}-{now.strftime('%H%M%S')}"
        active_langs = [lc for lc in LANG_ORDER if lc in lang_payloads and lang_payloads[lc].get("body_html")]

        file_paths = {}
        public_urls = {}
        for lc in active_langs:
            prefix = "" if lc == "en" else f"{lc}/"
            fpath = f"{prefix}posts/{now.year}/{now.month:02d}/{slug}.html"
            pub_rel = f"{prefix}posts/{now.year}/{now.month:02d}/{slug}" if self.use_clean_urls else fpath
            file_paths[lc] = fpath
            public_urls[lc] = urljoin(self.site_base_url + "/", pub_rel)

        final_thumb_url, thumb_rel_path, thumb_raw_bytes = self._prepare_thumb_asset(
            now=now,
            slug=slug,
            thumb_url=thumb_url,
            local_thumb_path=local_thumb_path,
            thumb_bytes=thumb_bytes,
            thumb_ext=thumb_ext,
        )

        built_pages = {}
        clean_descs = {}
        detected_style = ""
        for lc in active_langs:
            item = lang_payloads[lc]
            l_title = str(item.get("title") or en_title).strip()
            l_body = str(item.get("body_html") or "")
            l_url = public_urls[lc]
            if not detected_style:
                detected_style = self._extract_writing_style(l_body)

            if thumb_url and thumb_url in l_body and final_thumb_url != thumb_url:
                l_body = l_body.replace(thumb_url, final_thumb_url)
            l_body = l_body.replace("__MM_THUMB_URL__", final_thumb_url)
            l_body = l_body.replace("__MM_POST_URL__", l_url)
            for code in LANG_ORDER:
                ph = f"__MM_URL_{code.upper()}__"
                l_body = l_body.replace(ph, public_urls.get(code, public_urls["en"]))

            l_body = self._clean_internal_static_links(l_body)
            l_body = self._inject_schema_url(
                l_body,
                l_url,
                in_language=LANG_META[lc]["html_lang"],
                lang_code=lc,
                thumb_url=final_thumb_url,
            )
            l_desc = self.truncate_text(
                item.get("description") or self._plain_text_from_html(l_body),
                max_len=155,
                lang_code=lc,
            )
            clean_descs[lc] = l_desc

            page_html = self.build_post_html(
                title=l_title,
                body_html=l_body,
                labels=labels,
                description=l_desc,
                thumb_url=final_thumb_url,
                canonical_url=l_url,
                published_iso=iso_str,
                lang_code=lc,
                hreflang_urls=public_urls if len(active_langs) > 1 else None,
            )
            self._validate_final_page_html(
                page_html,
                l_url,
                require_hreflang=(len(active_langs) > 1),
            )
            built_pages[lc] = (l_title, page_html)

        langs_index_meta = {}
        for lc in active_langs:
            l_title, _ = built_pages[lc]
            langs_index_meta[lc] = {
                "title": l_title,
                "url": public_urls[lc],
                "excerpt": clean_descs[lc],
            }

        post_index_entry = {
            "title": en_title,
            "slug": slug,
            "url": public_urls["en"],
            "labels": labels or ["MARKET NEWS"],
            "category": (labels[0] if labels else "MARKET NEWS"),
            "excerpt": clean_descs["en"],
            "description": clean_descs["en"],
            "thumb": final_thumb_url,
            "thumbnail": final_thumb_url,
            "date": now.strftime("%d %b %Y"),
            "iso_date": iso_str,
            "langs": langs_index_meta,
        }
        if detected_style:
            post_index_entry["writing_style"] = detected_style

        def _do_atomic_multilingual_publish():
            files_map = {}
            if thumb_rel_path and thumb_raw_bytes:
                files_map[thumb_rel_path] = thumb_raw_bytes
            for lc in active_langs:
                _, page_html = built_pages[lc]
                files_map[file_paths[lc]] = page_html.encode("utf-8")
            files_map.update(self._build_paginated_index_files(post_index_entry))
            files_map["sitemap.xml"] = self._build_updated_sitemap_bytes(
                [public_urls[lc] for lc in active_langs],
                lastmod=now.strftime("%Y-%m-%d"),
            )
            files_map["news-sitemap.xml"] = self._build_updated_news_sitemap_bytes(
                [
                    {
                        "url": public_urls[lc],
                        "title": built_pages[lc][0],
                        "language": LANG_META[lc]["news_lang"],
                    }
                    for lc in active_langs
                ],
                pub_dt=now,
            )
            langs_tag = "/".join(lc.upper() for lc in active_langs)
            self._commit_files_atomic(
                files_map,
                f"Publish [{langs_tag}] post: {en_title[:50]}",
            )

        self._run_with_conflict_retry(_do_atomic_multilingual_publish)
        return {
            "ok": True,
            "url": public_urls["en"],
            "urls": public_urls,
            "paths": file_paths,
            "thumbnail": final_thumb_url,
        }


_DEFAULT_PUBLISHER = None


def _get_publisher() -> WebPublisher:
    global _DEFAULT_PUBLISHER
    if _DEFAULT_PUBLISHER is None:
        _DEFAULT_PUBLISHER = WebPublisher()
    return _DEFAULT_PUBLISHER


def fetch_existing_posts(limit: int = 50) -> list[dict]:
    return _get_publisher().fetch_existing_posts(limit=limit)


def publish_to_website(
    title: str,
    article_html: str,
    labels: list[str] | None = None,
    meta_desc: str = "",
    thumb_url: str = "",
    local_thumb_path: str | None = None,
) -> str:
    res = _get_publisher().publish_post(
        title=title,
        body_html=article_html,
        labels=labels,
        description=meta_desc,
        thumb_url=thumb_url,
        local_thumb_path=local_thumb_path,
    )
    return res["url"]


def publish_multilingual_to_website(
    lang_payloads: dict[str, dict],
    labels: list[str] | None = None,
    thumb_url: str = "",
    local_thumb_path: str | None = None,
    custom_slug: str | None = None,
) -> dict:
    return _get_publisher().publish_multilingual_post(
        lang_payloads=lang_payloads,
        labels=labels,
        thumb_url=thumb_url,
        local_thumb_path=local_thumb_path,
        custom_slug=custom_slug,
    )


def update_order_tracker(order_entry: dict) -> None:
    _get_publisher().upsert_order_tracker_entry(order_entry)
