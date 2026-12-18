# 多國國際法規監測引擎：雙主級×八細分類判讀、Windows/Linux 無頭瀏覽器自動補抓、Sitemap 智慧基準、Gmail 自動通知
REQUEST_DELAY_MIN = 1.5
REQUEST_DELAY_MAX = 3.0
AI_DELAY = 2.0
GEMINI_MODEL = "gemini-2.5-flash"
SITEMAP_INITIAL_FETCH_LIMIT = 15

import csv
import difflib
import hashlib
import html
import json
import os
import random
import re
import smtplib
import sys
import time
import warnings
import xml.etree.ElementTree as ET
from collections import deque
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlparse, urlunparse

try:
    from zoneinfo import ZoneInfo

    TAIPEI_TZ = ZoneInfo("Asia/Taipei")
except Exception:
    TAIPEI_TZ = timezone(timedelta(hours=8))


def now_taipei() -> datetime:
    return datetime.now(TAIPEI_TZ)

import requests
import urllib3
from bs4 import BeautifulSoup, Comment, NavigableString, XMLParsedAsHTMLWarning
from dotenv import load_dotenv
from google import genai
from google.genai import types

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

try:
    from curl_cffi import requests as cffi_requests
except ImportError:
    cffi_requests = None

BASE_DIR = Path(__file__).resolve().parent
SOURCES_PATH = BASE_DIR / "sources.json"
STATE_PATH = BASE_DIR / "site_state.json"
HEALTH_PATH = BASE_DIR / "crawl_health.json"
ARCHIVE_PATH = BASE_DIR / "archive.csv"
TW_BASELINE_PATH = BASE_DIR / "tw_baseline.json"
TW_GAP_CACHE_PATH = BASE_DIR / "tw_gap_cache.json"
LOG_PATH = BASE_DIR / "last_run.log"
DASHBOARD_URL = "https://ISSEYJIANG.github.io/reg-monitor/"
REQUEST_TIMEOUT = 20
COOLDOWN_DAYS = 7
TRANSIENT_RETRY_WAIT = 30
TRANSIENT_MAX_RETRIES = 1
TRANSIENT_SOURCE_BUDGET = 2
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/134.0.0.0 Safari/537.36"
)
DEFAULT_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7,ja;q=0.6,de;q=0.5,ko;q=0.4",
    "Accept-Encoding": "gzip, deflate",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "sec-ch-ua": '"Chromium";v="134", "Not:A-Brand";v="24", "Google Chrome";v="134"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
}


def polite_sleep() -> None:
    """同一機構連續請求間加入 1.5 至 3.0 秒隨機禮貌延遲，降低觸發官網防火牆風險。"""
    time.sleep(random.uniform(REQUEST_DELAY_MIN, REQUEST_DELAY_MAX))

MAJOR_SUBS = [
    "管制加嚴",
    "新增列管物質",
    "REACH Annex XVII規定變動",
    "PFAS管制清單更新",
    "豁免到期",
]
IMPORTANT_SUBS = [
    "會議預告",
    "修法草案討論",
    "公眾諮詢",
]
ALL_VALID_SUBS = MAJOR_SUBS + IMPORTANT_SUBS

ATTACHMENT_RE = re.compile(r"\.(pdf|docx?|xlsx?|hwpx?)(?=$|[?&#/])", re.IGNORECASE)
KR_DOWNLOAD_RE = re.compile(r"(userCmmnFileDown\.do|fileDownload\.do)", re.IGNORECASE)
IMAGE_RE = re.compile(
    r"\.(png|jpe?g|gif|webp|svg|bmp|ico|tiff?)(?=$|[?&#/])",
    re.IGNORECASE,
)
ISO_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
SLASH_DATE_RE = re.compile(r"(20\d{2})/(\d{1,2})/(\d{1,2})")
DOT_DATE_RE = re.compile(r"(20\d{2})\.\s*(\d{1,2})\.\s*(\d{1,2})\.?")
JP_DATE_RE = re.compile(r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
XML_ILLEGAL_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
JS_BLOCK_RE = re.compile(
    r"(enable javascript|javascript is disabled|javascript must be enabled|"
    r"turn on javascript|requires javascript|browser does not support javascript|"
    r"please enable cookies|access denied|403 forbidden)",
    re.IGNORECASE,
)
NOISE_TAGS = ("script", "style", "nav", "header", "footer")
WHITESPACE_RE = re.compile(r"\s+")
CACHED_TEXT_MAX_CHARS = 12000
DIFF_MAX_CHARS = 3500
BLOCK_TAGS = {
    "address", "article", "aside", "blockquote", "br", "dd", "details",
    "div", "dl", "dt", "fieldset", "figcaption", "figure", "form",
    "h1", "h2", "h3", "h4", "h5", "h6", "hr", "li", "main",
    "ol", "p", "pre", "section", "table", "tbody", "tfoot", "thead", "tr", "ul",
}
CELL_TAGS = {"td", "th"}
SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？.!?])\s+")
TRIVIAL_DIFF_LINE_RE = re.compile(
    r"^(?:"
    r"last\s+(?:updated|modified|reviewed)|page\s+last\s+(?:updated|reviewed)|"
    r"date\s+(?:modified|updated)|updated\s*:?|modified\s*:?|reviewed\s*:?|"
    r"views?\s*:?|hits?\s*:?|page\s+views?\s*:?|"
    r"最終更新日?|更新日|조회수|작성일|수정일|"
    r"share\s+this\s+page|print\s+this\s+page|back\s+to\s+top|"
    r"skip\s+to\s+(?:main\s+)?content|was\s+this\s+page\s+(?:useful|helpful)|"
    r"breadcrumb|home\s*[>/»]"
    r")\b.*$",
    re.IGNORECASE,
)

CSV_HEADERS = [
    "頁面更新時間",
    "法規生效日期",
    "來源機構",
    "頁面標題",
    "網址",
    "變更類型",
    "分級",
    "細分類",
    "中文摘要",
    "建議處置",
    "巡查時間",
]


def today_taipei_str() -> str:
    return now_taipei().strftime("%Y-%m-%d")


def sanitize_published_date(raw_date: str, today_str: str | None = None) -> tuple[str, str]:
    """確保發布／頁面更新日期絕不超過今日；若偵測到未來日期，回傳 ('', future_iso) 以便移入法規生效日期。"""
    iso = extract_iso_date(str(raw_date or ""))
    if not iso:
        return "", ""
    ref_today = today_str or today_taipei_str()
    if iso > ref_today:
        return "", iso
    return iso, ""


def sanitize_site_state_dates(state: dict, today_str: str | None = None) -> int:
    """清理 site_state.json 中大於今日的未來 page_updated／lastmod，移存為 effective_date 並補齊 first_seen。"""
    if not isinstance(state, dict):
        return 0
    ref_today = today_str or today_taipei_str()
    fixed = 0
    for info in state.values():
        if not isinstance(info, dict):
            continue
        if not info.get("first_seen"):
            seen_iso = extract_iso_date(str(info.get("last_checked") or ""))
            if seen_iso and seen_iso <= ref_today:
                info["first_seen"] = seen_iso
        raw_upd = str(info.get("page_updated") or "").strip()
        upd_pub, upd_fut = sanitize_published_date(raw_upd, ref_today)
        if upd_fut:
            if not extract_iso_date(str(info.get("effective_date") or "")):
                info["effective_date"] = upd_fut
            info["page_updated"] = ""
            fixed += 1
        elif raw_upd and upd_pub:
            info["page_updated"] = upd_pub
        raw_lm = str(info.get("lastmod") or "").strip()
        _, lm_fut = sanitize_published_date(raw_lm, ref_today)
        if lm_fut:
            if not extract_iso_date(str(info.get("effective_date") or "")):
                info["effective_date"] = lm_fut
            info["lastmod"] = ""
            fixed += 1
    return fixed


def normalize_text(value: str) -> str:
    return WHITESPACE_RE.sub(" ", value).strip()


ENG_MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}
ENG_DMY_RE = re.compile(
    r"\b(\d{1,2})[\s-]+(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)[\s-]+(20\d{2})\b",
    re.IGNORECASE,
)
ENG_MDY_RE = re.compile(
    r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+(\d{1,2}),?\s+(20\d{2})\b",
    re.IGNORECASE,
)


def parse_taipei_dt(raw: str) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    normalized = text.replace("Z", "+00:00") if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        dt = None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(text[:19], fmt)
                break
            except ValueError:
                dt = None
        if dt is None:
            return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=TAIPEI_TZ)
    return dt.astimezone(TAIPEI_TZ)


def extract_iso_date(raw: str) -> str:
    if not raw:
        return ""
    text = str(raw).translate(str.maketrans("０１２３４５６７８９", "0123456789")).strip()
    m = ISO_DATE_RE.search(text)
    if m:
        return m.group(1)
    m_jp = JP_DATE_RE.search(text)
    if m_jp:
        return f"{int(m_jp.group(1)):04d}-{int(m_jp.group(2)):02d}-{int(m_jp.group(3)):02d}"
    m_slash = SLASH_DATE_RE.search(text)
    if m_slash:
        return f"{int(m_slash.group(1)):04d}-{int(m_slash.group(2)):02d}-{int(m_slash.group(3)):02d}"
    m_dot = DOT_DATE_RE.search(text)
    if m_dot:
        return f"{int(m_dot.group(1)):04d}-{int(m_dot.group(2)):02d}-{int(m_dot.group(3)):02d}"
    try:
        dt_rfc = parsedate_to_datetime(text)
        if dt_rfc is not None:
            return dt_rfc.strftime("%Y-%m-%d")
    except Exception:
        pass
    m_dmy = ENG_DMY_RE.search(text)
    if m_dmy:
        day, mon_s, yr = int(m_dmy.group(1)), m_dmy.group(2).lower(), int(m_dmy.group(3))
        mon = ENG_MONTH_MAP.get(mon_s)
        if mon:
            return f"{yr:04d}-{mon:02d}-{day:02d}"
    m_mdy = ENG_MDY_RE.search(text)
    if m_mdy:
        mon_s, day, yr = m_mdy.group(1).lower(), int(m_mdy.group(2)), int(m_mdy.group(3))
        mon = ENG_MONTH_MAP.get(mon_s)
        if mon:
            return f"{yr:04d}-{mon:02d}-{day:02d}"
    return ""


def infer_sub_category(level: str, title: str, summary: str) -> str:
    blob = f"{title} {summary}".lower()
    if level == "重大":
        if (
            "annex xvii" in blob
            or "anhang xvii" in blob
            or "附錄 17" in blob
            or "附錄17" in blob
            or ("reach" in blob and "k-reach" not in blob and "uk reach" not in blob)
        ):
            return "REACH Annex XVII規定變動"
        if any(
            k in blob
            for k in (
                "pfas",
                "pfos",
                "pfoa",
                "pfhxs",
                "pfca",
                "全氟",
                "ペルフルオロ",
                "과불화화합물",
                "과불화",
            )
        ):
            return "PFAS管制清單更新"
        if any(k in blob for k in ("豁免", "exemption", "ausnahme", "면제", "특례")):
            return "豁免到期"
        if any(
            k in blob
            for k in (
                "新增",
                "列管",
                "指定",
                "第一種特定",
                "svhc",
                "kandidatenliste",
                "zulassung",
                "중점관리물질",
                "지정고시",
                "유해화학물질",
                "제한물질",
                "금지물질",
                "허가물질",
                "인체급성유해성",
                "인체만성유해성",
                "생태유해성",
                "ichems",
                "inventory",
                "snur",
                "significant new use",
            )
        ):
            return "新增列管物質"
        return "管制加嚴"
    else:
        if any(
            k in blob
            for k in (
                "諮詢",
                "意見",
                "consultation",
                "konsultation",
                "views",
                "comment",
                "have your say",
                "パブリックコメント",
                "意見聴取",
                "의견수렴",
                "행정예고",
                "입법예고",
            )
        ):
            return "公眾諮詢"
        if any(
            k in blob
            for k in (
                "會議",
                "締約",
                "委員會",
                "大會",
                "meeting",
                "sitzung",
                "poprc",
                "cop-",
                "cop6",
                "cop7",
                "minamata",
                "水俣",
                "회의",
                "설명회",
                "공청회",
                "위원회",
                "審議会",
                "検討会",
            )
        ):
            return "會議預告"
        return "修法草案討論"


def is_unreadable_page(text: str) -> bool:
    cleaned = (text or "").strip()
    if len(cleaned) < 120:
        return True
    if JS_BLOCK_RE.search(cleaned[:1000]):
        return True
    return False


def fetch_with_edge_fallback(url: str) -> str | None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None

    try:
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch(channel="msedge", headless=True)
            except Exception:
                browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(
                    user_agent=USER_AGENT,
                    extra_http_headers={"Accept-Language": "ja,zh-TW;q=0.9,en;q=0.8"},
                )
                page.goto(url, wait_until="domcontentloaded", timeout=25000)
                page.wait_for_timeout(2000)
                return page.content()
            finally:
                browser.close()
    except Exception as exc:
        print(f"    [瀏覽器補抓失敗] {exc}", flush=True)
        return None


def same_host(hostname: str | None, allowed_host: str) -> bool:
    host = (hostname or "").lower()
    target = allowed_host.lower()
    return host == target or host.endswith("." + target)


def match_prefixes(url: str, prefixes: list[str]) -> bool:
    if not prefixes:
        return True
    path = (urlparse(url).path or "/").lower()
    return any(path.startswith(p.lower()) for p in prefixes)


def canonicalize(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    pairs = parse_qsl(parsed.query, keep_blank_values=True)
    query = urlencode(sorted(pairs))
    path = re.sub(r"/{2,}", "/", parsed.path or "/")
    return urlunparse(("https", host, path, "", query, ""))


DEFAULT_HOMEPAGE_PATHS = {
    "",
    "/",
    "/index.html",
    "/index.htm",
    "/index.php",
    "/index.aspx",
    "/default.aspx",
    "/default.html",
    "/default.htm",
    "/home",
    "/home.html",
    "/home/tabid/10001/default.aspx",
    "/en",
    "/en/home",
    "/de",
    "/de/home",
    "/index_en",
    "/index_en.html",
    "/index_de",
    "/index_ja.html",
    "/main.do",
}

STATIC_NAV_EXACT_TITLES = {
    "home",
    "home page",
    "homepage",
    "stockholm convention - home page",
    "overview",
    "recommendations",
    "news features",
    "featured news",
    "news",
    "news and notices",
    "press releases",
    "index",
    "sitemap",
    "site map",
    "welcome",
    "menu",
    "about",
    "about us",
    "contact",
    "contact us",
}


_URL_TRACKING_PARAM_EXACT: set[str] = {
    "fbclid",
    "gclid",
    "yclid",
    "msclkid",
    "mc_cid",
    "mc_eid",
    "_ga",
    "_gl",
    "spm",
    "ref",
    "ref_src",
    "igshid",
}


def normalize_url_for_dedup(url: str) -> str:
    """網址正規化：統一 https、小寫主機、移除結尾斜線、忽略無關追蹤參數與常見預設首頁路徑，以利精準去重。"""
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    if not host:
        return raw.rstrip("/").lower()
    pairs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in _URL_TRACKING_PARAM_EXACT
    ]
    query = urlencode(sorted(pairs))
    path = re.sub(r"/{2,}", "/", parsed.path or "")
    path_trimmed = path.rstrip("/")
    path_lower = path_trimmed.lower()
    if path_lower in DEFAULT_HOMEPAGE_PATHS or re.fullmatch(
        r"/home/tabid/\d+/default\.aspx", path_lower
    ):
        norm_path = ""
    else:
        norm_path = path_trimmed
    return urlunparse(("https", host, norm_path, "", query, ""))


def is_static_nav_page(url: str, title: str = "") -> bool:
    """過濾純網站首頁或無實質公告內容的常設導覽／目錄頁，避免佔據近期動態版面。"""
    norm_u = normalize_url_for_dedup(url)
    if norm_u:
        parsed = urlparse(norm_u)
        if not parsed.path and not parsed.query:
            return True

    t_norm = normalize_text(title or "").lower()
    if not t_norm:
        return False
    if t_norm in STATIC_NAV_EXACT_TITLES:
        return True
    if (
        t_norm.endswith(" - home page")
        or t_norm.endswith(" | home page")
        or t_norm.endswith(" - homepage")
        or t_norm.endswith(" | homepage")
    ):
        return True
    if "｜" in t_norm:
        orig_part = t_norm.split("｜", 1)[-1].strip()
        if orig_part in STATIC_NAV_EXACT_TITLES or orig_part.endswith(" - home page"):
            return True
    return False


def format_mandatory_zh_title(zh_title: str, orig_title: str, summary: str = "") -> str:
    """強制所有新入庫動態以繁體中文重點標題置於最前（繁體中文標題｜原文標題 或純繁體中文標題）。"""
    zh_clean = normalize_text(zh_title or "")
    orig_clean = normalize_text(orig_title or "")

    # 若模型未回傳繁體中文標題或純為外文，改從繁體中文摘要萃取前段精準短標題作為備援
    if not zh_clean or not re.search(r"[\u4e00-\u9fff]", zh_clean):
        sum_clean = normalize_text(summary or "")
        if sum_clean and re.search(r"[\u4e00-\u9fff]", sum_clean):
            first_clause = re.split(r"[。！？；;\n]", sum_clean, maxsplit=1)[0].strip(" ，、：:")
            if len(first_clause) > 30:
                first_clause = first_clause[:29].rstrip(" ，、：:") + "…"
            zh_clean = first_clause

    if zh_clean and orig_clean:
        if zh_clean.lower() == orig_clean.lower() or orig_clean.startswith(zh_clean):
            return zh_clean
        if len(orig_clean) <= 85:
            return f"{zh_clean}｜{orig_clean}"
        return zh_clean
    return zh_clean or orig_clean or "（未提供標題）"


def classify_link(
    href: str, base_url: str, allowed_host: str, allowed_prefixes: list[str]
) -> tuple[str, str | None]:
    raw = (href or "").strip()
    if not raw:
        return "skip", None
    lowered = raw.lower()
    if lowered.startswith(("mailto:", "javascript:", "tel:", "data:")) or raw.startswith("#"):
        return "skip", None
    # 略過誤寫為 CSS 類別選擇器的無效連結（如 .first-tab），避免無意義 403 觸發 WAF
    if raw.startswith(".") and not raw.startswith(("./", "../")):
        return "skip", None

    absolute = urljoin(base_url, raw)
    parsed = urlparse(absolute)
    if parsed.scheme not in ("http", "https"):
        return "skip", None
    if not same_host(parsed.hostname, allowed_host):
        return "skip", None

    canonical = canonicalize(absolute)
    decoded = unquote(urlparse(canonical).path + "?" + urlparse(canonical).query)
    if ATTACHMENT_RE.search(decoded) or KR_DOWNLOAD_RE.search(decoded):
        return "attachment", canonical
    if IMAGE_RE.search(decoded):
        return "skip", None

    probe = canonical.lower()
    if "/ctl/" in probe or "login" in probe or "register" in probe or "search?" in probe:
        return "skip", None
    if not match_prefixes(canonical, allowed_prefixes):
        return "skip", None
    return "page", canonical


def extract_html_date(soup: BeautifulSoup, url: str) -> str:
    meta_keys = (
        "article:modified_time",
        "article:published_time",
        "og:updated_time",
        "dcterms.modified",
        "dcterms.date",
        "last-modified",
        "date",
    )
    for meta in soup.find_all("meta"):
        key = (meta.get("property") or meta.get("name") or meta.get("http-equiv") or "").lower().strip()
        if key in meta_keys:
            dt = extract_iso_date(meta.get("content") or "")
            if dt:
                return dt

    for time_el in soup.find_all("time"):
        dt = extract_iso_date(time_el.get("datetime") or time_el.get_text(" ", strip=True))
        if dt:
            return dt

    return extract_iso_date(url)


def extract_structured_text(container: BeautifulSoup) -> str:
    """保留段落、清單項目與表格列邊界的純文字萃取，供前後版本 Diff 差異比對使用。"""
    parts: list[str] = []
    for node in container.descendants:
        if isinstance(node, NavigableString):
            if isinstance(node, Comment):
                continue
            s = str(node)
            if s:
                parts.append(s)
        else:
            tag_name = getattr(node, "name", None)
            if tag_name in BLOCK_TAGS:
                parts.append("\n")
            elif tag_name in CELL_TAGS:
                parts.append(" | ")
    raw = "".join(parts)
    lines: list[str] = []
    for ln in raw.splitlines():
        cleaned = normalize_text(ln).strip("| ").strip()
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines)


def _split_diff_units(text: str) -> list[str]:
    """將快取純文字拆解為段落／句子比對單元，確保長段落的局部修改也能精準產出差異。"""
    units: list[str] = []
    for line in (text or "").splitlines():
        ln = normalize_text(line)
        if not ln:
            continue
        if len(ln) > 320:
            for seg in SENTENCE_SPLIT_RE.split(ln):
                seg_c = normalize_text(seg)
                if seg_c:
                    units.append(seg_c)
        else:
            units.append(ln)
    return units


def compute_text_diff(
    old_text: str,
    new_text: str,
    max_chars: int = DIFF_MAX_CHARS,
) -> dict:
    """比對前次快取純文字與本次純文字，僅擷取實際新增或變動的差異段落（Diff）。"""
    old_units = _split_diff_units(old_text)
    new_units = _split_diff_units(new_text)

    matcher = difflib.SequenceMatcher(None, old_units, new_units, autojunk=False)
    added_lines: list[str] = []
    replaced_blocks: list[tuple[list[str], list[str]]] = []
    removed_lines: list[str] = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if tag == "insert":
            added_lines.extend(new_units[j1:j2])
        elif tag == "replace":
            replaced_blocks.append((old_units[i1:i2], new_units[j1:j2]))
        elif tag == "delete":
            removed_lines.extend(old_units[i1:i2])

    has_any_change = bool(added_lines or replaced_blocks or removed_lines)
    if not has_any_change:
        return {
            "has_change": False,
            "is_trivial_meta_only": True,
            "diff_text": "",
            "added_count": 0,
            "replaced_count": 0,
            "removed_count": 0,
        }

    all_changed_new = list(added_lines)
    all_changed_old = list(removed_lines)
    for old_b, new_b in replaced_blocks:
        all_changed_old.extend(old_b)
        all_changed_new.extend(new_b)

    def _is_trivial_line(line: str) -> bool:
        s = normalize_text(line)
        if not s:
            return True
        if TRIVIAL_DIFF_LINE_RE.match(s):
            return True
        # 純單獨日期字串（無伴隨法規描述）視為頁尾／修改時間戳微調
        if len(s) <= 45 and extract_iso_date(s) and len(re.sub(r"[\d\s/\-.,:年月日時分秒A-Za-z]{1,20}", "", s)) == 0:
            # 僅含日期詞彙與常見標點（如 "7 December 2026" / "Updated 2026-12-07"）
            words = [w for w in re.findall(r"[A-Za-z]+", s.lower()) if w not in ENG_MONTH_MAP and w not in ("last", "updated", "modified", "reviewed", "published", "date", "on", "at", "page")]
            if not words:
                return True
        return False

    is_trivial_meta_only = (
        all(_is_trivial_line(x) for x in all_changed_new)
        and all(_is_trivial_line(x) for x in all_changed_old)
    )

    sections: list[str] = []
    if added_lines:
        sections.append("【新增段落】\n" + "\n".join(f"+ {ln}" for ln in added_lines))
    if replaced_blocks:
        rep_parts: list[str] = []
        for old_b, new_b in replaced_blocks:
            old_joined = " / ".join(old_b)[:500]
            new_joined = " / ".join(new_b)[:700]
            rep_parts.append(f"- （舊）{old_joined}\n+ （新）{new_joined}")
        sections.append("【變更段落】\n" + "\n".join(rep_parts))
    if removed_lines and len("\n\n".join(sections)) < max_chars - 300:
        sections.append("【移除段落（摘要）】\n" + "\n".join(f"- {ln}" for ln in removed_lines[:10]))

    diff_text = "\n\n".join(sections).strip()
    if len(diff_text) > max_chars:
        diff_text = diff_text[:max_chars].rstrip() + "\n...（其餘差異段落省略）"

    return {
        "has_change": True,
        "is_trivial_meta_only": is_trivial_meta_only,
        "diff_text": diff_text,
        "added_count": len(added_lines),
        "replaced_count": len(replaced_blocks),
        "removed_count": len(removed_lines),
    }


def parse_document(
    page_html: str, base_url: str, allowed_host: str, allowed_prefixes: list[str]
) -> tuple[str, str, list[str], list[str], str, str]:
    soup = BeautifulSoup(page_html, "html.parser")
    html_date = extract_html_date(soup, base_url)

    attachments: list[str] = []
    page_links: list[str] = []
    seen_attachments: set[str] = set()
    seen_pages: set[str] = set()
    for anchor in soup.find_all("a", href=True):
        kind, url = classify_link(anchor["href"], base_url, allowed_host, allowed_prefixes)
        if url is None:
            continue
        if kind == "attachment" and url not in seen_attachments:
            seen_attachments.add(url)
            attachments.append(url)
        elif kind == "page" and url not in seen_pages:
            seen_pages.add(url)
            page_links.append(url)

    for tag in soup.find_all(NOISE_TAGS):
        tag.decompose()

    title = normalize_text(soup.title.get_text(" ", strip=True) if soup.title else "")
    text = normalize_text(soup.get_text(" ", strip=True))
    structured_text = extract_structured_text(soup)
    attachments.sort()
    return title, text, attachments, page_links, html_date, structured_text


def make_content_hash(text: str, attachments: list[str]) -> str:
    payload = text + "\n" + "\n".join(attachments)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def load_sources() -> list[dict]:
    if not SOURCES_PATH.exists():
        raise FileNotFoundError(f"找不到 {SOURCES_PATH}，請先建立 sources.json。")
    return json.loads(SOURCES_PATH.read_text(encoding="utf-8"))


def load_state(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(path: Path, state: dict) -> None:
    path.write_text(
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def load_health(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_health(path: Path, health: dict) -> None:
    path.write_text(
        json.dumps(health, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def classify_fetch_error(
    exc: Exception | None = None,
    status_code: int | None = None,
) -> tuple[int | None, str, str]:
    """將 HTTP 狀態碼或連線例外轉換為 (status_code, error_type, 白話中文原因)。"""
    code = status_code
    if code is None and exc is not None:
        resp = getattr(exc, "response", None)
        if resp is not None and getattr(resp, "status_code", None) is not None:
            try:
                code = int(resp.status_code)
            except (TypeError, ValueError):
                code = None
        if code is None:
            m = re.search(r"\b(400|401|403|404|407|408|410|429|500|502|503|504)\b", str(exc))
            if m:
                code = int(m.group(1))

    if code is not None:
        if code == 403:
            return code, "anti_bot_block", "防爬蟲封鎖（HTTP 403 Access Denied）"
        if code == 429:
            return code, "anti_bot_block", "防爬蟲封鎖（HTTP 429 請求限流）"
        if code == 404:
            return code, "url_not_found", "官網頁面異動（404）"
        if code == 410:
            return code, "url_not_found", "官網頁面異動（410）"
        if code in (401, 407):
            return code, f"http_{code}", f"HTTP {code} 存取權限受限"
        if code in (502, 503):
            return code, "transient_server_error", f"HTTP {code} 官網暫時無法連線"
        if code in (500, 504):
            return code, f"http_{code}", f"HTTP {code} 官網暫時無法連線"
        if code >= 400:
            return code, f"http_{code}", f"HTTP {code} 請求異常"

    if exc is not None:
        exc_name = type(exc).__name__.lower()
        msg = str(exc).lower()
        if "timeout" in exc_name or "timed out" in msg or "timeout" in msg:
            return None, "timeout", "連線逾時（Timeout）官網暫時無法連線"
        if "ssl" in exc_name or "certificate" in msg or "ssl" in msg:
            return None, "ssl_error", "SSL 憑證驗證異常"
        if any(k in msg for k in ("name or service", "getaddrinfo", "nodename", "dns", "resolve")):
            return None, "dns_error", "DNS 解析失敗或網域無法連線"
        if any(k in exc_name for k in ("connection", "connect")) or any(
            k in msg for k in ("connection", "refused", "reset", "unreachable")
        ):
            return None, "connection_error", "連線中斷（官網暫時無法連線）"
        return None, "unknown_error", f"抓取異常（{type(exc).__name__}）"

    return None, "unknown_error", "未知連線異常"


CRITICAL_ERROR_TYPES = {
    "anti_bot_block",
    "url_not_found",
    "transient_server_error",
    "http_403",
    "http_404",
    "http_410",
    "http_429",
    "waf_challenge",
    "timeout",
    "dns_error",
    "connection_error",
    "ssl_error",
    "http_500",
    "http_502",
    "http_503",
    "http_504",
}

ANTI_BOT_BODY_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("Cloudflare", re.compile(r"(<title>\s*just a moment|cf-turnstile|challenge-platform|cloudflare\s+ray\s+id|attention required!\s*\|\s*cloudflare)", re.IGNORECASE)),
    ("Azure WAF", re.compile(r"(<title>\s*azure waf|the requested url was rejected|support id is:|request rejected)", re.IGNORECASE)),
    ("AWS WAF", re.compile(r"(awswaf|gokuprops|aws-waf-captcha)", re.IGNORECASE)),
    ("Captcha 驗證", re.compile(r"(captcha|verify you are human|are you a robot|human verification|hcaptcha|recaptcha)", re.IGNORECASE)),
    ("Access Denied", re.compile(r"(<title>\s*access denied|access denied\s*[-–|]|you don't have permission to access|403 forbidden|error 1020|bot protection|incapsula incident id)", re.IGNORECASE)),
]


def is_waf_challenge_response(resp) -> bool:
    """偵測官網是否回傳 AWS WAF / Cloudflare / Azure WAF / Captcha / Access Denied 反爬蟲驗證閘門。"""
    diag = diagnose_response(resp)
    return diag["category"] == "anti_bot_block"


def diagnose_response(resp) -> dict:
    """自動病因診斷引擎（依 HTTP 狀態碼、回應標頭與頁面內容特徵分類，決定是否熔斷或容錯補抓）。"""
    status_code = int(getattr(resp, "status_code", 0) or 0)
    headers = getattr(resp, "headers", None) or {}
    waf_hdr = str(headers.get("x-amzn-waf-action") or "").lower()
    cf_hdr = str(headers.get("cf-mitigated") or "").lower()
    content_bytes = getattr(resp, "content", b"") or b""
    snippet = ""
    if status_code != 304:
        try:
            snippet = (getattr(resp, "text", "") or "")[:4000]
        except Exception:
            snippet = ""

    # 1. 條件式請求無異動（HTTP 304 Not Modified）
    if status_code == 304:
        return {
            "category": "not_modified",
            "http_status": 304,
            "error_type": "not_modified",
            "reason": "無異動（HTTP 304）",
            "should_circuit_break": False,
            "allow_transient_retry": False,
        }

    # 2. 防爬蟲封鎖（HTTP 403 / 429 / WAF 標頭 / 202 AWS WAF / 頁面含 Cloudflare / Access Denied / Captcha 特徵）→ 立即熔斷、零重試
    matched_vendor = ""
    if "challenge" in waf_hdr or "captcha" in waf_hdr:
        matched_vendor = "AWS WAF"
    elif "challenge" in cf_hdr:
        matched_vendor = "Cloudflare"
    else:
        # 對於 200 正常長正文頁面（> 25KB）避免因頁尾隱私權提及 captcha/cloudflare 誤判
        should_scan_body = (
            status_code in (202, 403, 429)
            or len(content_bytes) < 25000
        )
        if should_scan_body and snippet:
            for vendor, pat in ANTI_BOT_BODY_PATTERNS:
                if pat.search(snippet):
                    matched_vendor = vendor
                    break

    if status_code == 429:
        detail = f"防爬蟲封鎖（HTTP 429 {matched_vendor or '請求限流'}）"
        return {
            "category": "anti_bot_block",
            "http_status": 429,
            "error_type": "anti_bot_block",
            "reason": detail,
            "should_circuit_break": True,
            "allow_transient_retry": False,
        }
    if status_code == 403:
        detail = f"防爬蟲封鎖（HTTP 403 {matched_vendor or 'Access Denied'}）"
        return {
            "category": "anti_bot_block",
            "http_status": 403,
            "error_type": "anti_bot_block",
            "reason": detail,
            "should_circuit_break": True,
            "allow_transient_retry": False,
        }
    if status_code == 202 and (matched_vendor or len(content_bytes) < 5000):
        detail = f"防爬蟲封鎖（HTTP 202 {matched_vendor or 'AWS WAF 瀏覽器驗證'}）"
        return {
            "category": "anti_bot_block",
            "http_status": 202,
            "error_type": "anti_bot_block",
            "reason": detail,
            "should_circuit_break": True,
            "allow_transient_retry": False,
        }
    if matched_vendor:
        detail = f"防爬蟲封鎖（HTTP {status_code} {matched_vendor}）"
        return {
            "category": "anti_bot_block",
            "http_status": status_code,
            "error_type": "anti_bot_block",
            "reason": detail,
            "should_circuit_break": True,
            "allow_transient_retry": False,
        }

    # 3. 網址失效（HTTP 404 / 410）→ 立即停止重試，直接標註官網頁面異動
    if status_code in (404, 410):
        return {
            "category": "url_not_found",
            "http_status": status_code,
            "error_type": "url_not_found",
            "reason": f"官網頁面異動（{status_code}）",
            "should_circuit_break": False,
            "allow_transient_retry": False,
        }

    # 4. 伺服器暫時波動（HTTP 502 / 503）→ 允許間隔 30 秒最多補抓 1 次
    if status_code in (502, 503):
        return {
            "category": "transient_server_error",
            "http_status": status_code,
            "error_type": "transient_server_error",
            "reason": f"HTTP {status_code} 官網暫時無法連線",
            "should_circuit_break": False,
            "allow_transient_retry": True,
        }

    # 5. 其他 4xx / 5xx 錯誤 → 不盲目重試
    if status_code >= 400:
        code, err_type, reason = classify_fetch_error(status_code=status_code)
        return {
            "category": "other_error",
            "http_status": code,
            "error_type": err_type,
            "reason": reason,
            "should_circuit_break": False,
            "allow_transient_retry": False,
        }

    return {
        "category": "ok",
        "http_status": status_code,
        "error_type": "",
        "reason": f"正常（HTTP {status_code}）",
        "should_circuit_break": False,
        "allow_transient_retry": False,
    }


def diagnose_exception(exc: Exception) -> dict:
    """將網路連線例外轉為標準化病因（僅 Timeout 歸類為 transient_server_error 允許 30 秒後補抓 1 次）。"""
    code, err_type, reason = classify_fetch_error(exc=exc)
    if code in (403, 429):
        return {
            "category": "anti_bot_block",
            "http_status": code,
            "error_type": "anti_bot_block",
            "reason": reason,
            "should_circuit_break": True,
            "allow_transient_retry": False,
        }
    if code in (404, 410):
        return {
            "category": "url_not_found",
            "http_status": code,
            "error_type": "url_not_found",
            "reason": f"官網頁面異動（{code}）",
            "should_circuit_break": False,
            "allow_transient_retry": False,
        }
    if err_type == "timeout" or code in (502, 503):
        return {
            "category": "transient_server_error",
            "http_status": code,
            "error_type": "timeout" if err_type == "timeout" else "transient_server_error",
            "reason": reason,
            "should_circuit_break": False,
            "allow_transient_retry": True,
        }
    return {
        "category": "other_error",
        "http_status": code,
        "error_type": err_type,
        "reason": reason,
        "should_circuit_break": False,
        "allow_transient_retry": False,
    }


def _find_critical_error(errors: list[dict]) -> dict | None:
    """依優先級找出最關鍵的連線錯誤（防爬蟲封鎖 > 網址失效 404/410 > 暫時波動/Timeout > 其他連線異常）。"""
    for target_type in ("anti_bot_block", "url_not_found", "http_403", "http_404", "http_410", "waf_challenge", "transient_server_error", "timeout"):
        for err in errors:
            if err.get("error_type") == target_type or (
                target_type == "http_403" and err.get("http_status") == 403
            ) or (
                target_type == "http_404" and err.get("http_status") == 404
            ) or (
                target_type == "http_410" and err.get("http_status") == 410
            ):
                return err
    for err in errors:
        if err.get("error_type") in CRITICAL_ERROR_TYPES or (
            isinstance(err.get("http_status"), int) and err["http_status"] in (403, 404, 410, 429, 500, 502, 503, 504)
        ):
            return err
    return None


def evaluate_source_health(
    *,
    source_name: str,
    mode: str,
    observed_count: int,
    prev_success_count: int,
    entry_http_status: int | None,
    entry_errors: list[dict],
    page_errors: list[dict],
    checked_at: str,
    fetch_channel: str = "direct_html",
    not_modified_entry: bool = False,
    not_modified_pages: int = 0,
    entry_validators: dict | None = None,
    diagnosis: str = "",
    diagnosis_reason: str = "",
    cooldown_until: str = "",
    last_direct_probe_at: str = "",
) -> dict:
    """綜合連線狀態、304 條件式無異動、病因分類、HTTP 錯誤碼與 50% 數量暴跌規則，產出單一機構健康度稽核紀錄。"""
    all_errors = entry_errors + page_errors
    critical_err = _find_critical_error(all_errors)
    primary_err = critical_err or (entry_errors[0] if entry_errors else (page_errors[0] if page_errors else None))

    http_status = entry_http_status
    if critical_err is not None and critical_err.get("http_status") is not None:
        http_status = critical_err.get("http_status")
    elif http_status is None and primary_err is not None:
        http_status = primary_err.get("http_status")

    is_drop = prev_success_count > 0 and observed_count < prev_success_count * 0.5

    # 0. 條件式請求無異動（HTTP 304 Not Modified）→ 直接判定綠燈「正常」
    if not_modified_entry and not all_errors:
        status = "ok"
        label = "正常"
        http_status = 304
        if fetch_channel == "official_rss":
            note = "運作正常（官方 RSS｜無異動 HTTP 304）"
        elif fetch_channel == "official_api":
            note = "運作正常（官方 API｜無異動 HTTP 304）"
        else:
            note = "無異動（HTTP 304）"
    # 1. 最高優先級：紅燈（連線異常）— 抓到 0 頁、偵測到 404/410/502/503/Timeout 等重大連線錯誤、或入口失敗
    elif (
        observed_count == 0
        or critical_err is not None
        or (entry_errors and (http_status is None or http_status >= 400))
    ):
        status = "error"
        label = "連線異常"
        if primary_err:
            note = primary_err["reason"]
            if not diagnosis:
                diagnosis = str(primary_err.get("error_type") or "")
            if not diagnosis_reason:
                diagnosis_reason = str(primary_err.get("reason") or "")
        elif http_status and http_status >= 400:
            _, err_t, note = classify_fetch_error(status_code=http_status)
            if not diagnosis:
                diagnosis = err_t
            if not diagnosis_reason:
                diagnosis_reason = note
        else:
            note = "抓到頁面數為 0（疑似官網改版或連線異常）"
            if not diagnosis:
                diagnosis = "empty_result"
            if not diagnosis_reason:
                diagnosis_reason = note
        if is_drop and "404" not in note and "410" not in note:
            note += f"（本次僅抓到 {observed_count:,} 頁／上次 {prev_success_count:,} 頁，已保留既有基準）"
    # 2. 次高優先級：橘燈（數量驟減）— 無重大連線錯誤，但本次數量低於上次 50%
    elif is_drop:
        status = "warning"
        label = "數量驟減"
        drop_pct = round((1 - observed_count / prev_success_count) * 100)
        note = (
            f"抓取數量驟減 {drop_pct}%（本次 {observed_count:,} 頁／上次 {prev_success_count:,} 頁，疑似網站改版，已保留既有基準）"
        )
        if primary_err:
            note += f"；另偵測到 {primary_err['reason']}"
    # 3. 綠燈（正常）— 依實際抓取通道標示
    else:
        status = "ok"
        label = "正常"
        code_display = http_status if http_status else 200
        if fetch_channel == "official_rss":
            note = "運作正常（官方 RSS｜無異動 HTTP 304）" if code_display == 304 else "運作正常（官方 RSS）"
        elif fetch_channel == "official_api":
            note = "運作正常（官方 API｜無異動 HTTP 304）" if code_display == 304 else "運作正常（官方 API）"
        elif not_modified_pages > 0 and not_modified_pages >= observed_count and observed_count > 0:
            http_status = 304
            note = f"無異動（HTTP 304，共驗證 {not_modified_pages:,} 頁）"
        elif not_modified_pages > 0:
            note = f"正常（HTTP {code_display}，其中 {not_modified_pages:,} 頁無異動 304）"
        elif page_errors:
            note = f"正常（HTTP {code_display}，另有 {len(page_errors):,} 筆子頁略過）"
        else:
            note = f"正常（HTTP {code_display}）"

    next_baseline = observed_count if (status == "ok" and observed_count > 0) else prev_success_count

    rec: dict = {
        "source": source_name,
        "mode": mode,
        "fetch_channel": fetch_channel,
        "status": status,
        "label": label,
        "note": note,
        "http_status": http_status if http_status is not None else (200 if status == "ok" else None),
        "observed_count": observed_count,
        "prev_success_count": prev_success_count,
        "last_success_count": next_baseline,
        "failure_count": len(all_errors),
        "errors": all_errors[:10],
        "checked_at": checked_at,
    }
    if diagnosis:
        rec["diagnosis"] = diagnosis
    if diagnosis_reason:
        rec["diagnosis_reason"] = diagnosis_reason
    if cooldown_until:
        rec["cooldown_until"] = cooldown_until
    if last_direct_probe_at:
        rec["last_direct_probe_at"] = last_direct_probe_at
    if entry_validators:
        rec["entry_validators"] = entry_validators
    return rec


def make_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(DEFAULT_HEADERS)
    return session


def decode_response_text(resp) -> str:
    enc = getattr(resp, "encoding", None)
    if enc is None or str(enc).lower() == "iso-8859-1":
        apparent = getattr(resp, "apparent_encoding", None)
        try:
            resp.encoding = apparent or "utf-8"
        except Exception:
            pass
    return resp.text


def _cffi_get(url: str, timeout: int, verify_ssl: bool, extra_headers: dict | None = None):
    if cffi_requests is None:
        raise RuntimeError("未安裝 curl_cffi 套件，無法模擬瀏覽器指紋抓取。")
    req_headers = dict(DEFAULT_HEADERS)
    if extra_headers:
        req_headers.update(extra_headers)
    try:
        return cffi_requests.get(
            url,
            impersonate="chrome",
            headers=req_headers,
            timeout=timeout,
            allow_redirects=True,
            verify=verify_ssl,
        )
    except Exception as exc:
        err_str = str(exc).lower()
        # Windows 非 ASCII 路徑會觸發 libcurl (77) CAfile 載入失敗，或特定官站憑證異常時自動降級
        if verify_ssl and ("curl: (77)" in err_str or "cafile" in err_str or "certificate" in err_str or "ssl" in err_str):
            return cffi_requests.get(
                url,
                impersonate="chrome",
                headers=req_headers,
                timeout=timeout,
                allow_redirects=True,
                verify=False,
            )
        raise


def _extract_validators(resp) -> dict[str, str]:
    headers = getattr(resp, "headers", None) or {}
    out: dict[str, str] = {}
    etag = str(headers.get("ETag") or headers.get("etag") or "").strip()
    lm = str(headers.get("Last-Modified") or headers.get("last-modified") or "").strip()
    if etag:
        out["etag"] = etag
    if lm:
        out["last_modified"] = lm
    return out


def http_get_smart(
    session: requests.Session,
    url: str,
    *,
    use_cffi: bool = False,
    verify_ssl: bool = True,
    timeout: int = REQUEST_TIMEOUT,
    referer: str | None = None,
    etag: str = "",
    last_modified: str = "",
    extra_headers: dict[str, str] | None = None,
    allow_transient_retry: bool = True,
    transient_budget: list[int] | None = None,
) -> tuple[object | None, dict]:
    """智慧型 HTTP GET 引擎（支援條件式請求 ETag / If-Modified-Since、自動病因診斷與熔斷機制）：
    - HTTP 304 Not Modified：直接回傳無異動，不下載整頁內容。
    - 防爬蟲封鎖（HTTP 403 / 429 / 202 WAF / Cloudflare / Access Denied / Captcha）：零重試立即熔斷。
    - 網址失效（HTTP 404 / 410）：零重試立即回傳「官網頁面異動（404/410）」。
    - 伺服器暫時波動（HTTP 502 / 503 / 單次 Timeout）：僅針對此類錯誤，間隔 30 秒最多補抓 1 次。
    """
    req_headers: dict[str, str] = {}
    if extra_headers:
        req_headers.update(extra_headers)
    if referer:
        req_headers["Referer"] = quote(str(referer), safe=":/?&=%#@+!$'()*,;")
        req_headers["Sec-Fetch-Site"] = "same-origin"
    if etag:
        req_headers["If-None-Match"] = etag
    if last_modified:
        req_headers["If-Modified-Since"] = last_modified

    def _single_request():
        if use_cffi and cffi_requests is not None:
            return _cffi_get(url, timeout=timeout, verify_ssl=verify_ssl, extra_headers=req_headers)
        try:
            return session.get(
                url,
                headers=req_headers or None,
                timeout=timeout,
                allow_redirects=True,
                verify=verify_ssl,
            )
        except requests.exceptions.SSLError:
            if cffi_requests is not None:
                return _cffi_get(url, timeout=timeout, verify_ssl=False, extra_headers=req_headers)
            raise

    for attempt in range(TRANSIENT_MAX_RETRIES + 1):
        try:
            resp = _single_request()
            diag = diagnose_response(resp)
        except Exception as exc:
            resp = None
            diag = diagnose_exception(exc)

        cat = diag["category"]
        if cat in ("ok", "not_modified", "anti_bot_block", "url_not_found", "other_error"):
            return resp, diag

        # 僅針對伺服器暫時波動（HTTP 502 / 503 / 單次 Timeout）間隔 30 秒最多補抓 1 次
        if cat == "transient_server_error" and allow_transient_retry and attempt < TRANSIENT_MAX_RETRIES:
            if transient_budget is not None:
                if transient_budget[0] <= 0:
                    return resp, diag
                transient_budget[0] -= 1
            print(
                f"    [暫時波動補抓 1/1] {diag['reason']}，等待 {TRANSIENT_RETRY_WAIT} 秒後補抓一次...",
                flush=True,
            )
            time.sleep(TRANSIENT_RETRY_WAIT)
            continue
        return resp, diag

    return None, {
        "category": "other_error",
        "http_status": None,
        "error_type": "unknown_error",
        "reason": f"無法連線至 {url}",
        "should_circuit_break": False,
        "allow_transient_retry": False,
    }


def http_get_with_retry(
    session: requests.Session,
    url: str,
    *,
    use_cffi: bool = False,
    verify_ssl: bool = True,
    timeout: int = REQUEST_TIMEOUT,
    max_retries: int = 1,
    referer: str | None = None,
):
    """相容包裝層：全面改走 http_get_smart 病因診斷與熔斷邏輯，絕不對被擋網站盲目重試。"""
    resp, diag = http_get_smart(
        session,
        url,
        use_cffi=use_cffi,
        verify_ssl=verify_ssl,
        timeout=timeout,
        referer=referer,
        allow_transient_retry=max_retries > 0,
    )
    if resp is None:
        raise RuntimeError(diag["reason"])
    return resp


def _parse_sitemap_tolerant(raw_bytes: bytes) -> tuple[str, list[str], list[tuple[str, str]]]:
    """高容錯 Sitemap XML 解析器：先濾除非法控制字元與 BOM，若標準 XML 仍報 ParseError 則自動降級 BeautifulSoup 寬鬆解析。"""
    text = raw_bytes.decode("utf-8", errors="replace").lstrip("\ufeff")
    cleaned_text = XML_ILLEGAL_CTRL_RE.sub("", text).strip()

    # 1. 優先嘗試標準 ElementTree 解析（效能最佳）
    try:
        root = ET.fromstring(cleaned_text.encode("utf-8"))
        tag_name = root.tag.split("}")[-1].lower()
        if tag_name == "sitemapindex":
            sub_locs = [
                loc.strip()
                for child in root.findall("{*}sitemap")
                if (loc := child.findtext("{*}loc")) and loc.strip()
            ]
            return "sitemapindex", sub_locs, []
        if tag_name == "urlset":
            url_pairs: list[tuple[str, str]] = []
            for url_el in root.findall("{*}url"):
                loc = (url_el.findtext("{*}loc") or "").strip()
                lastmod = (url_el.findtext("{*}lastmod") or "").strip()
                if loc:
                    url_pairs.append((loc, lastmod))
            return "urlset", [], url_pairs
    except ET.ParseError:
        pass

    # 2. 容錯降級：改用 BeautifulSoup html.parser 寬鬆解析，避免非法字元／未閉合標籤導致整站失敗
    soup = BeautifulSoup(cleaned_text, "html.parser")
    if soup.find("sitemapindex"):
        sub_locs = []
        for sm in soup.find_all("sitemap"):
            loc_el = sm.find("loc")
            if loc_el and loc_el.get_text(strip=True):
                sub_locs.append(loc_el.get_text(strip=True))
        if sub_locs:
            return "sitemapindex", sub_locs, []

    url_pairs = []
    for url_el in soup.find_all("url"):
        loc_el = url_el.find("loc")
        if not loc_el:
            continue
        loc = loc_el.get_text(strip=True)
        if not loc:
            continue
        lastmod_el = url_el.find("lastmod")
        lastmod = lastmod_el.get_text(strip=True) if lastmod_el else ""
        url_pairs.append((loc, lastmod))
    if url_pairs:
        return "urlset", [], url_pairs

    # 最後備援：直接擷取所有 <loc> 標籤
    fallback_locs = [el.get_text(strip=True) for el in soup.find_all("loc") if el.get_text(strip=True)]
    if fallback_locs:
        return "urlset", [], [(loc, "") for loc in fallback_locs]
    raise ET.ParseError("Sitemap 內容無法解析為有效的 sitemapindex 或 urlset")


def _match_sitemap_filters(
    canonical: str,
    allowed_prefixes: list[str],
    *,
    url_suffix: str = "",
    url_keywords: list[str] | None = None,
    always_include_prefixes: list[str] | None = None,
) -> bool:
    if not match_prefixes(canonical, allowed_prefixes):
        return False
    parsed_path = (urlparse(canonical).path or "/").lower()
    if url_suffix and not parsed_path.endswith(url_suffix.lower()):
        return False
    if url_keywords:
        if always_include_prefixes and any(
            parsed_path.startswith(p.lower()) for p in always_include_prefixes
        ):
            return True
        lower_url = canonical.lower()
        if not any(kw.lower() in lower_url for kw in url_keywords):
            return False
    return True


def fetch_sitemap_entries(
    session: requests.Session,
    sitemap_url: str,
    allowed_prefixes: list[str],
    *,
    use_cffi: bool = False,
    verify_ssl: bool = True,
    url_suffix: str = "",
    url_keywords: list[str] | None = None,
    always_include_prefixes: list[str] | None = None,
    diag: dict | None = None,
    prev_validators: dict | None = None,
    transient_budget: list[int] | None = None,
    is_root: bool = True,
) -> list[tuple[str, str]]:
    results: list[tuple[str, str]] = []
    v_prev = (prev_validators or {}).get(sitemap_url) if is_root else None
    etag = str(v_prev.get("etag") or "") if isinstance(v_prev, dict) else ""
    lm = str(v_prev.get("last_modified") or "") if isinstance(v_prev, dict) else ""

    resp, r_diag = http_get_smart(
        session,
        sitemap_url,
        use_cffi=use_cffi,
        verify_ssl=verify_ssl,
        etag=etag,
        last_modified=lm,
        transient_budget=transient_budget,
    )
    if diag is not None and diag.get("entry_http_status") is None and r_diag["http_status"] is not None:
        diag["entry_http_status"] = r_diag["http_status"]

    if r_diag["category"] == "not_modified":
        if diag is not None and is_root:
            diag["not_modified_entry"] = True
            diag["entry_http_status"] = 304
            if v_prev:
                diag.setdefault("entry_validators", {})[sitemap_url] = dict(v_prev)
        print(f"    [HTTP 304] Sitemap 無異動（{sitemap_url}），直接結束連線。", flush=True)
        return results

    if r_diag["category"] != "ok" or resp is None:
        print(f"    [警告] 讀取 Sitemap 失敗 ({sitemap_url})：{r_diag['reason']}", flush=True)
        if diag is not None:
            if r_diag["should_circuit_break"]:
                diag["circuit_broken"] = True
                diag["diagnosis"] = r_diag["category"]
                diag["diagnosis_reason"] = r_diag["reason"]
            diag.setdefault("entry_errors", []).append(
                {
                    "url": sitemap_url,
                    "http_status": r_diag["http_status"],
                    "error_type": r_diag["error_type"],
                    "reason": r_diag["reason"],
                }
            )
        return results

    if diag is not None and is_root:
        vals = _extract_validators(resp)
        if vals:
            diag.setdefault("entry_validators", {})[sitemap_url] = vals

    try:
        kind, sub_locs, url_pairs = _parse_sitemap_tolerant(resp.content)
    except Exception as exc:
        print(f"    [警告] 解析 Sitemap 失敗 ({sitemap_url})：{exc}", flush=True)
        if diag is not None:
            diag.setdefault("entry_errors", []).append(
                {
                    "url": sitemap_url,
                    "http_status": r_diag["http_status"],
                    "error_type": "parse_error",
                    "reason": f"Sitemap XML 解析失敗（{type(exc).__name__}）",
                }
            )
        return results

    if kind == "sitemapindex":
        print(f"    發現分頁型 Sitemap Index，共 {len(sub_locs)} 個子清單，正在掃描...", flush=True)
        for sub_url in sub_locs:
            if diag is not None and diag.get("circuit_broken"):
                break
            results.extend(
                fetch_sitemap_entries(
                    session,
                    sub_url.strip(),
                    allowed_prefixes,
                    use_cffi=use_cffi,
                    verify_ssl=verify_ssl,
                    url_suffix=url_suffix,
                    url_keywords=url_keywords,
                    always_include_prefixes=always_include_prefixes,
                    diag=diag,
                    prev_validators=None,
                    transient_budget=transient_budget,
                    is_root=False,
                )
            )
    elif kind == "urlset":
        for loc, lastmod in url_pairs:
            canonical = canonicalize(loc)
            if _match_sitemap_filters(
                canonical,
                allowed_prefixes,
                url_suffix=url_suffix,
                url_keywords=url_keywords,
                always_include_prefixes=always_include_prefixes,
            ):
                results.append((canonical, lastmod))
    return results


def crawl_via_sitemap(
    source: dict,
    old_state: dict,
    prev_validators: dict | None = None,
    prev_success_cnt: int = 0,
) -> tuple[dict[str, dict], dict[str, str], list[str], dict]:
    name = source["name"]
    sitemap_url = source["sitemap_url"]
    allowed_host = source["allowed_host"]
    allowed_prefixes = source.get("allowed_prefixes") or []
    url_suffix = str(source.get("url_suffix") or "")
    url_keywords = list(source.get("url_keywords") or [])
    always_include_prefixes = list(source.get("always_include_prefixes") or [])
    max_pages = int(source.get("max_pages", 0))
    use_cffi = bool(source.get("use_cffi", False))
    verify_ssl = bool(source.get("verify_ssl", True))

    session = make_session()
    budget = [TRANSIENT_SOURCE_BUDGET]
    diag: dict = {
        "entry_http_status": None,
        "entry_errors": [],
        "page_errors": [],
        "fetch_channel": "direct_html",
        "not_modified_entry": False,
        "not_modified_pages": 0,
        "entry_validators": dict(prev_validators or {}),
        "circuit_broken": False,
        "diagnosis": "",
        "diagnosis_reason": "",
    }
    print(f"\n>>> [Sitemap 模式] 開始掃描【{name}】({sitemap_url})", flush=True)
    entries = fetch_sitemap_entries(
        session,
        sitemap_url,
        allowed_prefixes,
        use_cffi=use_cffi,
        verify_ssl=verify_ssl,
        url_suffix=url_suffix,
        url_keywords=url_keywords,
        always_include_prefixes=always_include_prefixes,
        diag=diag,
        prev_validators=prev_validators if prev_success_cnt > 0 else None,
        transient_budget=budget,
        is_root=True,
    )
    if diag["not_modified_entry"] and prev_success_cnt > 0:
        diag["observed_count"] = prev_success_cnt
        return {}, {}, [], diag
    if diag["circuit_broken"]:
        diag["observed_count"] = 0
        return {}, {}, [sitemap_url], diag

    print(f"    符合專區路徑之網址共 {len(entries)} 筆", flush=True)

    to_fetch: list[tuple[str, str]] = []
    for url, lastmod in entries:
        prev = old_state.get(url)
        if not isinstance(prev, dict):
            to_fetch.append((url, lastmod))
        elif lastmod and prev.get("lastmod") != lastmod:
            to_fetch.append((url, lastmod))

    to_fetch.sort(key=lambda x: x[1] or "", reverse=True)

    pages: dict[str, dict] = {}
    page_texts: dict[str, str] = {}
    failures: list[str] = []
    checked_at = now_taipei().isoformat(timespec="seconds")

    fetch_limit = max_pages if max_pages > 0 else SITEMAP_INITIAL_FETCH_LIMIT
    if len(to_fetch) > fetch_limit:
        baseline_entries = to_fetch[fetch_limit:]
        to_fetch = to_fetch[:fetch_limit]
        for b_url, b_lastmod in baseline_entries:
            pages[b_url] = {
                "source": name,
                "url": b_url,
                "title": "",
                "content_hash": "",
                "attachments": [],
                "lastmod": b_lastmod,
                "page_updated": extract_iso_date(b_lastmod),
                "last_checked": checked_at,
                "baseline_only": True,
            }
        print(
            f"    [智慧建檔] 已直接將 {len(baseline_entries)} 筆歷史網址寫入基準線（0 請求防 429），"
            f"本次僅下載最新 {len(to_fetch)} 頁進行檢查。",
            flush=True,
        )
    else:
        print(f"    其中需要下載檢查（新增或 lastmod 異動）：{len(to_fetch)} 頁", flush=True)

    for idx, (url, lastmod) in enumerate(to_fetch, start=1):
        if idx > 1:
            polite_sleep()
        print(f"  [{idx}/{len(to_fetch)}] {url}", flush=True)
        prev_pg = old_state.get(url) if isinstance(old_state.get(url), dict) else {}
        resp, r_diag = http_get_smart(
            session,
            url,
            use_cffi=use_cffi,
            verify_ssl=verify_ssl,
            referer=sitemap_url,
            etag=str(prev_pg.get("etag") or ""),
            last_modified=str(prev_pg.get("last_modified") or ""),
            transient_budget=budget,
        )
        if r_diag["category"] == "not_modified":
            diag["not_modified_pages"] += 1
            if prev_pg:
                updated_pg = dict(prev_pg)
                updated_pg["lastmod"] = lastmod or prev_pg.get("lastmod", "")
                updated_pg["last_checked"] = now_taipei().isoformat(timespec="seconds")
                pages[url] = updated_pg
            print("    [HTTP 304] 頁面無異動，略過下載。", flush=True)
            continue
        if r_diag["should_circuit_break"]:
            print(f"    [熔斷停止] {r_diag['reason']}，立即停止後續請求。", flush=True)
            diag["circuit_broken"] = True
            diag["diagnosis"] = r_diag["category"]
            diag["diagnosis_reason"] = r_diag["reason"]
            diag["page_errors"].append(
                {
                    "url": url,
                    "http_status": r_diag["http_status"],
                    "error_type": r_diag["error_type"],
                    "reason": r_diag["reason"],
                }
            )
            failures.append(url)
            break
        if r_diag["category"] != "ok" or resp is None:
            print(f"    [警告] 連線失敗：{r_diag['reason']}", flush=True)
            diag["page_errors"].append(
                {
                    "url": url,
                    "http_status": r_diag["http_status"],
                    "error_type": r_diag["error_type"],
                    "reason": r_diag["reason"],
                }
            )
            failures.append(url)
            continue

        if "html" not in resp.headers.get("Content-Type", "").lower():
            continue
        html_text = decode_response_text(resp)

        title, text, attachments, _, html_date, structured_text = parse_document(
            html_text, resp.url, allowed_host, allowed_prefixes
        )

        if is_unreadable_page(text):
            print("    [JS 偵測] 頁面需執行 JavaScript 或內容過短，改用無頭瀏覽器補抓...", flush=True)
            rendered = fetch_with_edge_fallback(resp.url)
            if rendered:
                title, text, attachments, _, html_date, structured_text = parse_document(
                    rendered, resp.url, allowed_host, allowed_prefixes
                )
            if is_unreadable_page(text):
                print("    [跳過] 無法取得有效頁面內容，不列入基準線與 AI 判讀。", flush=True)
                diag["page_errors"].append(
                    {
                        "url": url,
                        "http_status": int(resp.status_code),
                        "error_type": "unreadable_content",
                        "reason": "頁面內容過短或遭防爬蟲驗證阻擋",
                    }
                )
                failures.append(url)
                continue

        page_updated = html_date or extract_iso_date(lastmod)
        vals = _extract_validators(resp)
        pages[url] = {
            "source": name,
            "url": url,
            "title": title,
            "content_hash": make_content_hash(text, attachments),
            "cached_text": structured_text[:CACHED_TEXT_MAX_CHARS],
            "attachments": attachments,
            "lastmod": lastmod,
            "page_updated": page_updated,
            "last_checked": now_taipei().isoformat(timespec="seconds"),
            **vals,
        }
        page_texts[url] = text[:3000]

    diag["observed_count"] = len(entries)
    return pages, page_texts, failures, diag


def polite_single_get(
    session: requests.Session,
    url: str,
    *,
    verify_ssl: bool = True,
    timeout: int = REQUEST_TIMEOUT,
    extra_headers: dict | None = None,
):
    """嚴格僅發送單次標準 HTTP GET 請求，不進行任何重試、指紋切換或額外請求。"""
    return session.get(
        url,
        headers=extra_headers or None,
        timeout=timeout,
        allow_redirects=True,
        verify=verify_ssl,
    )


def crawl_via_polite_probe(
    source: dict,
    prev_success_cnt: int,
    old_state: dict | None = None,
    prev_validators: dict | None = None,
) -> tuple[dict[str, dict], dict[str, str], list[str], dict]:
    """單次禮貌探測自動恢復模式（嚴格不重試、支援條件式 304 與精確病因診斷）：
    - 若遭防爬蟲封鎖（HTTP 403 / 429 / 202 WAF / Cloudflare / Access Denied / Captcha）或 SPA 動態前端：
      立即熔斷停止（零重試），回傳確切病因以自動降級藍燈「手動檢視」並寫入 7 天冷卻期。
    - 若 HTTP 404 / 410：直接標註「官網頁面異動（404/410）」。
    - 若恢復 HTTP 200 / 304 且達基準 50% 以上：自動恢復綠燈正常。
    """
    name = source["name"]
    start_url = canonicalize(source["start_url"])
    allowed_host = source["allowed_host"]
    allowed_prefixes = source.get("allowed_prefixes") or []
    max_pages = int(source.get("max_pages", 0))
    verify_ssl = bool(source.get("verify_ssl", True))
    old_state = old_state or {}

    session = make_session()
    pages: dict[str, dict] = {}
    page_texts: dict[str, str] = {}
    failures: list[str] = []
    diag: dict = {
        "entry_http_status": None,
        "entry_errors": [],
        "page_errors": [],
        "observed_count": 0,
        "fetch_channel": "direct_html",
        "not_modified_entry": False,
        "not_modified_pages": 0,
        "entry_validators": dict(prev_validators or {}),
        "circuit_broken": False,
        "probe_manual_review": False,
        "diagnosis": "",
        "diagnosis_reason": "",
        "probe_reason": "",
    }

    print(
        f"\n>>> [單次禮貌探測模式] 開始探測【{name}】({start_url})｜嚴格單次標準 HTTP GET（零重試熔斷）",
        flush=True,
    )

    v_prev = (prev_validators or {}).get(start_url) if prev_success_cnt > 0 else None
    etag = str(v_prev.get("etag") or "") if isinstance(v_prev, dict) else ""
    lm = str(v_prev.get("last_modified") or "") if isinstance(v_prev, dict) else ""

    entry_resp, r_diag = http_get_smart(
        session,
        start_url,
        use_cffi=False,
        verify_ssl=verify_ssl,
        etag=etag,
        last_modified=lm,
        allow_transient_retry=False,
    )
    diag["entry_http_status"] = r_diag["http_status"]

    if r_diag["category"] == "not_modified" and prev_success_cnt > 0:
        diag["not_modified_entry"] = True
        diag["observed_count"] = prev_success_cnt
        print(f"  [HTTP 304] 【{name}】無異動（HTTP 304），直接結束連線。", flush=True)
        return {}, {}, [], diag

    if r_diag["category"] == "url_not_found":
        diag["diagnosis"] = "url_not_found"
        diag["diagnosis_reason"] = r_diag["reason"]
        diag["entry_errors"].append(
            {
                "url": start_url,
                "http_status": r_diag["http_status"],
                "error_type": "url_not_found",
                "reason": r_diag["reason"],
            }
        )
        print(f"  [網址失效] 【{name}】{r_diag['reason']}，停止重試。", flush=True)
        return {}, {}, [start_url], diag

    if r_diag["category"] != "ok" or entry_resp is None:
        diag["circuit_broken"] = True
        diag["probe_manual_review"] = True
        diag["diagnosis"] = r_diag["category"]
        diag["diagnosis_reason"] = r_diag["reason"]
        diag["probe_reason"] = r_diag["reason"]
        print(
            f"  [熔斷觸發｜零重試] 【{name}】單次探測診斷：{r_diag['reason']}，立即停止直連並轉交備援通道。",
            flush=True,
        )
        return {}, {}, [], diag

    if "html" not in entry_resp.headers.get("Content-Type", "").lower():
        diag["circuit_broken"] = True
        diag["probe_manual_review"] = True
        diag["diagnosis"] = "non_html"
        diag["diagnosis_reason"] = "官網回應非 HTML 格式（無法靜態解析）"
        diag["probe_reason"] = diag["diagnosis_reason"]
        return {}, {}, [], diag

    entry_html = decode_response_text(entry_resp)
    final_url = canonicalize(entry_resp.url)
    title, text, attachments, page_links, html_date, structured_text = parse_document(
        entry_html, entry_resp.url, allowed_host, allowed_prefixes
    )
    if is_unreadable_page(text):
        diag["circuit_broken"] = True
        diag["probe_manual_review"] = True
        diag["diagnosis"] = "spa_dynamic"
        diag["diagnosis_reason"] = "官網採動態前端渲染或瀏覽器驗證（無法直連靜態解析）"
        diag["probe_reason"] = diag["diagnosis_reason"]
        print(
            f"  [熔斷觸發｜動態前端] 【{name}】HTTP 200 但內容受瀏覽器/SPA 限制，停止直連並轉交備援通道。",
            flush=True,
        )
        return {}, {}, [], diag

    entry_vals = _extract_validators(entry_resp)
    if entry_vals:
        diag["entry_validators"][start_url] = entry_vals

    pages[final_url] = {
        "source": name,
        "url": final_url,
        "title": title,
        "content_hash": make_content_hash(text, attachments),
        "cached_text": structured_text[:CACHED_TEXT_MAX_CHARS],
        "attachments": attachments,
        "page_updated": html_date,
        "last_checked": now_taipei().isoformat(timespec="seconds"),
        **entry_vals,
    }
    page_texts[final_url] = text[:3000]

    seen: set[str] = {start_url, final_url}
    queue: deque[str] = deque()
    for link in page_links:
        if link not in seen:
            seen.add(link)
            queue.append(link)

    print(
        f"  [單次探測 HTTP 200] 【{name}】入口頁正常可讀（發現 {len(queue)} 個子頁連結），"
        "嘗試自動恢復巡查（全程零重試，遇封鎖立即熔斷）...",
        flush=True,
    )

    attempted = 1
    blocked_midway = False
    while queue and (max_pages <= 0 or attempted < max_pages):
        url = queue.popleft()
        polite_sleep()
        attempted += 1
        print(f"  [{attempted}] {url}", flush=True)
        prev_pg = old_state.get(url) if isinstance(old_state.get(url), dict) else {}
        resp, sub_diag = http_get_smart(
            session,
            url,
            use_cffi=False,
            verify_ssl=verify_ssl,
            referer=start_url,
            etag=str(prev_pg.get("etag") or ""),
            last_modified=str(prev_pg.get("last_modified") or ""),
            allow_transient_retry=False,
        )
        if sub_diag["category"] == "not_modified":
            diag["not_modified_pages"] += 1
            if prev_pg:
                updated_pg = dict(prev_pg)
                updated_pg["last_checked"] = now_taipei().isoformat(timespec="seconds")
                pages[url] = updated_pg
            continue
        if sub_diag["should_circuit_break"]:
            diag["entry_http_status"] = sub_diag["http_status"]
            diag["circuit_broken"] = True
            diag["probe_manual_review"] = True
            diag["diagnosis"] = sub_diag["category"]
            diag["diagnosis_reason"] = sub_diag["reason"]
            diag["probe_reason"] = sub_diag["reason"]
            blocked_midway = True
            print(f"    [熔斷停止] 子頁觸發 {sub_diag['reason']}，立即停止後續請求。", flush=True)
            break
        if sub_diag["category"] != "ok" or resp is None:
            print(f"    [略過] 子頁連線失敗（不重試）：{sub_diag['reason']}", flush=True)
            failures.append(url)
            continue

        if "html" not in resp.headers.get("Content-Type", "").lower():
            continue
        html_text = decode_response_text(resp)
        final_parsed = urlparse(resp.url)
        if not same_host(final_parsed.hostname, allowed_host):
            continue

        sub_final_url = canonicalize(resp.url)
        seen.add(sub_final_url)
        sub_title, sub_text, sub_atts, sub_links, sub_date, sub_structured = parse_document(
            html_text, resp.url, allowed_host, allowed_prefixes
        )
        if is_unreadable_page(sub_text):
            continue

        sub_vals = _extract_validators(resp)
        pages[sub_final_url] = {
            "source": name,
            "url": sub_final_url,
            "title": sub_title,
            "content_hash": make_content_hash(sub_text, sub_atts),
            "cached_text": sub_structured[:CACHED_TEXT_MAX_CHARS],
            "attachments": sub_atts,
            "page_updated": sub_date,
            "last_checked": now_taipei().isoformat(timespec="seconds"),
            **sub_vals,
        }
        page_texts[sub_final_url] = sub_text[:3000]

        for link in sub_links:
            if link not in seen:
                seen.add(link)
                queue.append(link)

    observed = len(pages)
    diag["observed_count"] = observed
    below_half = prev_success_cnt > 0 and observed < prev_success_cnt * 0.5

    if blocked_midway or observed == 0 or below_half:
        diag["circuit_broken"] = True
        diag["probe_manual_review"] = True
        if not diag["diagnosis_reason"]:
            diag["diagnosis"] = "anti_bot_block"
            diag["diagnosis_reason"] = f"防爬蟲或部分阻擋（本次僅抓到 {observed:,} 頁／基準 {prev_success_cnt:,} 頁）"
        diag["probe_reason"] = diag["diagnosis_reason"]
        return {}, {}, [], diag

    print(
        f"  [自動恢復正常] 【{name}】單次探測 HTTP 200 且成功抓取 {observed:,} 頁，切回綠燈正常。",
        flush=True,
    )
    return pages, page_texts, failures, diag


def crawl_via_bfs(
    source: dict,
    old_state: dict | None = None,
    prev_validators: dict | None = None,
    prev_success_cnt: int = 0,
) -> tuple[dict[str, dict], dict[str, str], list[str], dict]:
    name = source["name"]
    start_url = canonicalize(source["start_url"])
    extra_seeds = [canonicalize(u) for u in (source.get("extra_seed_urls") or []) if str(u or "").strip()]
    exclude_substrings = [str(s).lower() for s in (source.get("exclude_url_substrings") or []) if str(s).strip()]
    allowed_host = source["allowed_host"]
    allowed_prefixes = source.get("allowed_prefixes") or []
    max_pages = int(source.get("max_pages", 0))
    use_cffi = bool(source.get("use_cffi", False))
    verify_ssl = bool(source.get("verify_ssl", True))
    old_state = old_state or {}

    session = make_session()
    budget = [TRANSIENT_SOURCE_BUDGET]
    queue: deque[str] = deque([start_url])
    seen: set[str] = {start_url}
    for seed_u in extra_seeds:
        if seed_u not in seen:
            seen.add(seed_u)
            queue.append(seed_u)
    pages: dict[str, dict] = {}
    page_texts: dict[str, str] = {}
    failures: list[str] = []
    diag: dict = {
        "entry_http_status": None,
        "entry_errors": [],
        "page_errors": [],
        "fetch_channel": "direct_html",
        "not_modified_entry": False,
        "not_modified_pages": 0,
        "entry_validators": dict(prev_validators or {}),
        "circuit_broken": False,
        "diagnosis": "",
        "diagnosis_reason": "",
    }
    attempted = 0
    limit_label = "無上限" if max_pages <= 0 else f"{max_pages} 頁"

    print(
        f"\n>>> [爬蟲模式] 開始巡查【{name}】({start_url})｜上限：{limit_label}"
        + (f"（含 {len(extra_seeds)} 頁核心種子）" if extra_seeds else ""),
        flush=True,
    )

    while queue and (max_pages <= 0 or attempted < max_pages):
        url = queue.popleft()
        is_entry = attempted == 0
        if attempted:
            polite_sleep()
        attempted += 1
        print(f"  [{attempted}/{limit_label}] {url}", flush=True)

        prev_pg = old_state.get(url) if isinstance(old_state.get(url), dict) else {}
        v_prev = (prev_validators or {}).get(url) if (is_entry and prev_success_cnt > 0) else None
        req_etag = str((v_prev or prev_pg).get("etag") or "") if (is_entry and prev_success_cnt > 0 or not is_entry) else ""
        req_lm = str((v_prev or prev_pg).get("last_modified") or "") if (is_entry and prev_success_cnt > 0 or not is_entry) else ""

        response, r_diag = http_get_smart(
            session,
            url,
            use_cffi=use_cffi,
            verify_ssl=verify_ssl,
            referer=None if is_entry else start_url,
            etag=req_etag,
            last_modified=req_lm,
            transient_budget=budget,
        )
        if is_entry and r_diag["http_status"] is not None:
            diag["entry_http_status"] = r_diag["http_status"]

        if r_diag["category"] == "not_modified":
            if is_entry and prev_success_cnt > 0 and not extra_seeds:
                diag["not_modified_entry"] = True
                diag["entry_http_status"] = 304
                diag["observed_count"] = prev_success_cnt
                print(f"    [HTTP 304] 入口頁無異動（{url}），直接判定無異動並結束連線。", flush=True)
                return {}, {}, [], diag
            diag["not_modified_pages"] += 1
            if prev_pg:
                updated_pg = dict(prev_pg)
                updated_pg["last_checked"] = now_taipei().isoformat(timespec="seconds")
                pages[url] = updated_pg
            print("    [HTTP 304] 頁面無異動，略過下載。", flush=True)
            continue

        if r_diag["should_circuit_break"]:
            print(f"    [熔斷停止｜零重試] {r_diag['reason']}，立即停止此機構直連巡查。", flush=True)
            diag["circuit_broken"] = True
            diag["diagnosis"] = r_diag["category"]
            diag["diagnosis_reason"] = r_diag["reason"]
            err_item = {
                "url": url,
                "http_status": r_diag["http_status"],
                "error_type": r_diag["error_type"],
                "reason": r_diag["reason"],
            }
            if is_entry:
                diag["entry_errors"].append(err_item)
            else:
                diag["page_errors"].append(err_item)
            failures.append(url)
            break

        if r_diag["category"] != "ok" or response is None:
            print(f"    [警告] 連線失敗：{r_diag['reason']}", flush=True)
            err_item = {
                "url": url,
                "http_status": r_diag["http_status"],
                "error_type": r_diag["error_type"],
                "reason": r_diag["reason"],
            }
            if is_entry:
                diag["entry_errors"].append(err_item)
            else:
                diag["page_errors"].append(err_item)
            failures.append(url)
            if is_entry and r_diag["category"] == "url_not_found":
                break
            continue

        if "html" not in response.headers.get("Content-Type", "").lower():
            continue
        html_text = decode_response_text(response)

        final_parsed = urlparse(response.url)
        if not same_host(final_parsed.hostname, allowed_host):
            continue

        final_url = canonicalize(response.url)
        seen.add(final_url)
        title, text, attachments, page_links, html_date, structured_text = parse_document(
            html_text, response.url, allowed_host, allowed_prefixes
        )

        if is_unreadable_page(text):
            print("    [JS 偵測] 頁面需執行 JavaScript 或內容過短，改用無頭瀏覽器補抓...", flush=True)
            rendered = fetch_with_edge_fallback(response.url)
            if rendered:
                title, text, attachments, page_links, html_date, structured_text = parse_document(
                    rendered, response.url, allowed_host, allowed_prefixes
                )
            if is_unreadable_page(text):
                print("    [跳過] 無法取得有效頁面內容，不列入基準線與 AI 判讀。", flush=True)
                err_item = {
                    "url": final_url,
                    "http_status": int(response.status_code),
                    "error_type": "unreadable_content",
                    "reason": "頁面內容過短或遭防爬蟲驗證阻擋",
                }
                if is_entry:
                    diag["entry_errors"].append(err_item)
                else:
                    diag["page_errors"].append(err_item)
                failures.append(final_url)
                continue

        vals = _extract_validators(response)
        if is_entry and vals:
            diag["entry_validators"][start_url] = vals

        pages[final_url] = {
            "source": name,
            "url": final_url,
            "title": title,
            "content_hash": make_content_hash(text, attachments),
            "cached_text": structured_text[:CACHED_TEXT_MAX_CHARS],
            "attachments": attachments,
            "page_updated": html_date,
            "last_checked": now_taipei().isoformat(timespec="seconds"),
            **vals,
        }
        page_texts[final_url] = text[:3000]

        for link in page_links:
            if exclude_substrings and any(sub in link.lower() for sub in exclude_substrings):
                continue
            if link not in seen:
                seen.add(link)
                queue.append(link)

    diag["observed_count"] = len(pages)
    return pages, page_texts, failures, diag


def _extract_board_entries(
    board_type: str, list_url: str, page_html: str
) -> list[dict]:
    soup = BeautifulSoup(page_html, "html.parser")
    entries: list[dict] = []
    parsed_list = urlparse(list_url)
    base_origin = f"https://{parsed_list.hostname}"

    if board_type == "nics":
        query_params = dict(parse_qsl(parsed_list.query))
        menu_id = query_params.get("menuId", "36")
        for tr in soup.select("table tr"):
            anchor = tr.find("a")
            if not anchor:
                continue
            onclick = anchor.get("onclick") or ""
            m = re.search(r"fnView\(\s*'?(\d+)'?\s*,\s*'?(\d+)'?\s*\)", onclick)
            if not m:
                continue
            board_master_id, board_id = m.group(1), m.group(2)
            title = normalize_text(anchor.get_text(" ", strip=True))
            title = re.sub(r"\s*첨부파일\s*있음\s*$", "", title).strip()
            row_text = tr.get_text(" ", strip=True)
            date_str = extract_iso_date(row_text)
            detail_url = canonicalize(
                f"{base_origin}/boardView.do?menuId={menu_id}&boardMasterId={board_master_id}&boardId={board_id}"
            )
            entries.append(
                {"url": detail_url, "title": title, "date": date_str}
            )
    elif board_type == "kreach":
        for tr in soup.select("table tr"):
            anchor = tr.find("a")
            if not anchor:
                continue
            onclick = anchor.get("onclick") or ""
            m = re.search(r"fn_detail\(\s*'([^']+)'\s*\)", onclick)
            if not m:
                continue
            board_no = m.group(1).strip()
            title = normalize_text(anchor.get_text(" ", strip=True))
            title = re.sub(r"^공지\s+", "", title).strip()
            row_text = tr.get_text(" ", strip=True)
            date_str = extract_iso_date(row_text)
            detail_url = canonicalize(
                f"{base_origin}/repwrt/portal/notifyDetail.do?BOARD_DVSN=ALL&BOARD_NO={board_no}"
            )
            entries.append(
                {"url": detail_url, "title": title, "date": date_str}
            )
    elif board_type == "moe":
        # 日本環境省 MOE「保健・化学物質対策」新聞稿列表（/press/chemi/index.html）
        container = soup.select_one("main, #main, .p-news-list, .c-news-link") or soup
        for anchor in container.find_all("a", href=True):
            href = (anchor.get("href") or "").strip()
            if not href or href.endswith("index.html"):
                continue
            if not re.search(r"/press/(?:press_\d+|\d+_\d+)\.html$", href, re.IGNORECASE):
                continue
            detail_url = canonicalize(urljoin(list_url, href))
            title = normalize_text(anchor.get_text(" ", strip=True))
            parent_box = anchor.find_parent(["li", "div", "article", "tr"])
            row_text = parent_box.get_text(" ", strip=True) if parent_box else title
            date_str = extract_iso_date(row_text)
            entries.append({"url": detail_url, "title": title, "date": date_str})
    return entries


def _parse_board_detail(
    board_type: str,
    page_html: str,
    base_url: str,
    allowed_host: str,
    allowed_prefixes: list[str],
    fallback_title: str,
    fallback_date: str,
) -> tuple[str, str, list[str], str, str]:
    soup = BeautifulSoup(page_html, "html.parser")
    attachments: list[str] = []
    seen_att: set[str] = set()

    if board_type == "nics":
        container = soup.select_one(".sub_content") or soup
        title_el = soup.select_one(".board_view_title h4.title")
        title = normalize_text(title_el.get_text(" ", strip=True)) if title_el else fallback_title
    elif board_type == "kreach":
        container = soup.select_one("#content") or soup
        title_el = soup.select_one(".detail-title h2.title")
        raw_t = normalize_text(title_el.get_text(" ", strip=True)) if title_el else fallback_title
        title = re.sub(r"^공지\s+", "", raw_t).strip() or fallback_title
    elif board_type == "moe":
        container = soup.select_one("main, #main, .p-press-detail, article") or soup
        title_el = container.select_one("h1") or soup.select_one("h1")
        title = normalize_text(title_el.get_text(" ", strip=True)) if title_el else fallback_title
    else:
        container = soup
        title = fallback_title

    for anchor in container.find_all("a", href=True):
        kind, url = classify_link(anchor["href"], base_url, allowed_host, allowed_prefixes)
        if kind == "attachment" and url and url not in seen_att:
            seen_att.add(url)
            attachments.append(url)

    for tag in container.find_all(NOISE_TAGS):
        tag.decompose()

    text = normalize_text(container.get_text(" ", strip=True))
    structured_text = extract_structured_text(container)
    html_date = fallback_date or extract_html_date(soup, base_url) or extract_iso_date(text[:400])
    attachments.sort()
    return title or fallback_title, text, attachments, html_date, structured_text


def crawl_via_board(
    source: dict,
    old_state: dict | None = None,
    prev_validators: dict | None = None,
    prev_success_cnt: int = 0,
) -> tuple[dict[str, dict], dict[str, str], list[str], dict]:
    name = source["name"]
    board_type = str(source.get("board_type", "")).lower()
    list_urls = [source["start_url"]] + list(source.get("extra_list_urls") or [])
    allowed_host = source["allowed_host"]
    allowed_prefixes = source.get("allowed_prefixes") or []
    max_pages = int(source.get("max_pages", 15))
    use_cffi = bool(source.get("use_cffi", False))
    verify_ssl = bool(source.get("verify_ssl", True))
    old_state = old_state or {}

    session = make_session()
    budget = [TRANSIENT_SOURCE_BUDGET]
    print(f"\n>>> [公告列表模式] 開始巡查【{name}】({list_urls[0]})｜上限：{max_pages} 筆", flush=True)

    raw_entries: list[dict] = []
    failures: list[str] = []
    diag: dict = {
        "entry_http_status": None,
        "entry_errors": [],
        "page_errors": [],
        "fetch_channel": "direct_html",
        "not_modified_entry": False,
        "not_modified_pages": 0,
        "entry_validators": dict(prev_validators or {}),
        "circuit_broken": False,
        "diagnosis": "",
        "diagnosis_reason": "",
    }
    not_mod_lists = 0
    for l_idx, list_url in enumerate(list_urls, start=1):
        if l_idx > 1:
            polite_sleep()
        v_prev = (prev_validators or {}).get(list_url) if prev_success_cnt > 0 else None
        etag = str(v_prev.get("etag") or "") if isinstance(v_prev, dict) else ""
        lm = str(v_prev.get("last_modified") or "") if isinstance(v_prev, dict) else ""
        resp, r_diag = http_get_smart(
            session,
            list_url,
            use_cffi=use_cffi,
            verify_ssl=verify_ssl,
            etag=etag,
            last_modified=lm,
            transient_budget=budget,
        )
        if diag["entry_http_status"] is None and r_diag["http_status"] is not None:
            diag["entry_http_status"] = r_diag["http_status"]

        if r_diag["category"] == "not_modified":
            not_mod_lists += 1
            print(f"    [HTTP 304] 列表頁無異動 ({list_url})，略過下載。", flush=True)
            continue
        if r_diag["should_circuit_break"]:
            print(f"    [熔斷停止｜零重試] 列表頁觸發 {r_diag['reason']}，立即停止巡查。", flush=True)
            diag["circuit_broken"] = True
            diag["diagnosis"] = r_diag["category"]
            diag["diagnosis_reason"] = r_diag["reason"]
            diag["entry_errors"].append(
                {
                    "url": list_url,
                    "http_status": r_diag["http_status"],
                    "error_type": r_diag["error_type"],
                    "reason": r_diag["reason"],
                }
            )
            failures.append(list_url)
            break
        if r_diag["category"] != "ok" or resp is None:
            print(f"    [警告] 公告列表讀取失敗 ({list_url})：{r_diag['reason']}", flush=True)
            diag["entry_errors"].append(
                {
                    "url": list_url,
                    "http_status": r_diag["http_status"],
                    "error_type": r_diag["error_type"],
                    "reason": r_diag["reason"],
                }
            )
            failures.append(list_url)
            continue

        vals = _extract_validators(resp)
        if vals:
            diag["entry_validators"][list_url] = vals
        html_text = decode_response_text(resp)
        found = _extract_board_entries(board_type, resp.url, html_text)
        print(f"    列表頁 ({list_url}) 擷取到 {len(found)} 筆公告", flush=True)
        raw_entries.extend(found)

    if not_mod_lists == len(list_urls) and prev_success_cnt > 0 and not diag["entry_errors"]:
        diag["not_modified_entry"] = True
        diag["entry_http_status"] = 304
        diag["observed_count"] = prev_success_cnt
        return {}, {}, [], diag
    if diag["circuit_broken"]:
        diag["observed_count"] = 0
        return {}, {}, failures, diag

    # 依網址與標準化標題雙重去重，避免跨分類（如 NICS 法令情報與行政預告）重複收錄
    deduped: list[dict] = []
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    for ent in raw_entries:
        norm_t = normalize_text(ent["title"]).lower()
        if ent["url"] in seen_urls or (norm_t and norm_t in seen_titles):
            continue
        seen_urls.add(ent["url"])
        if norm_t:
            seen_titles.add(norm_t)
        deduped.append(ent)

    deduped.sort(key=lambda e: e.get("date") or "", reverse=True)
    if max_pages > 0:
        deduped = deduped[:max_pages]

    pages: dict[str, dict] = {}
    page_texts: dict[str, str] = {}
    for idx, ent in enumerate(deduped, start=1):
        if idx > 1:
            polite_sleep()
        url = ent["url"]
        print(f"  [{idx}/{len(deduped)}] ({ent['date'] or '未標註'}) {ent['title'][:70]}", flush=True)
        prev_pg = old_state.get(url) if isinstance(old_state.get(url), dict) else {}
        resp, r_diag = http_get_smart(
            session,
            url,
            use_cffi=use_cffi,
            verify_ssl=verify_ssl,
            referer=list_urls[0],
            etag=str(prev_pg.get("etag") or ""),
            last_modified=str(prev_pg.get("last_modified") or ""),
            transient_budget=budget,
        )
        if r_diag["category"] == "not_modified":
            diag["not_modified_pages"] += 1
            if prev_pg:
                updated_pg = dict(prev_pg)
                updated_pg["last_checked"] = now_taipei().isoformat(timespec="seconds")
                pages[url] = updated_pg
            print("    [HTTP 304] 公告內頁無異動，略過下載。", flush=True)
            continue
        if r_diag["should_circuit_break"]:
            print(f"    [熔斷停止｜零重試] 內頁觸發 {r_diag['reason']}，立即停止後續請求。", flush=True)
            diag["circuit_broken"] = True
            diag["diagnosis"] = r_diag["category"]
            diag["diagnosis_reason"] = r_diag["reason"]
            diag["page_errors"].append(
                {
                    "url": url,
                    "http_status": r_diag["http_status"],
                    "error_type": r_diag["error_type"],
                    "reason": r_diag["reason"],
                }
            )
            failures.append(url)
            break
        if r_diag["category"] != "ok" or resp is None:
            print(f"    [警告] 公告內頁連線失敗：{r_diag['reason']}", flush=True)
            diag["page_errors"].append(
                {
                    "url": url,
                    "http_status": r_diag["http_status"],
                    "error_type": r_diag["error_type"],
                    "reason": r_diag["reason"],
                }
            )
            failures.append(url)
            continue

        html_text = decode_response_text(resp)
        title, text, attachments, page_date, structured_text = _parse_board_detail(
            board_type,
            html_text,
            resp.url,
            allowed_host,
            allowed_prefixes,
            ent["title"],
            ent["date"],
        )
        if len(text) < 40:
            text = normalize_text(f"{title} {text}")
            structured_text = f"{title}\n{structured_text}".strip()

        vals = _extract_validators(resp)
        pages[url] = {
            "source": name,
            "url": url,
            "title": title,
            "content_hash": make_content_hash(text, attachments),
            "cached_text": structured_text[:CACHED_TEXT_MAX_CHARS],
            "attachments": attachments,
            "page_updated": page_date,
            "last_checked": now_taipei().isoformat(timespec="seconds"),
            **vals,
        }
        page_texts[url] = text[:3000]

    diag["observed_count"] = len(pages)
    return pages, page_texts, failures, diag


def _crawl_eurlex_cellar(source: dict) -> tuple[dict[str, dict], dict[str, str], list[str], dict]:
    """歐盟官方公報網 EUR-Lex 監測管線：
    - 優先透過歐盟出版局官方公開 Cellar SPARQL API（鎖定 15.10.20.50 Chemicals 分類目錄及 REACH 1907/2006、CLP 1272/2008、POPs 2019/1021、PFAS、mercury 之 Regulation／Delegated／Implementing Regulation）。
    - 若 API 暫時受限則單次禮貌嘗試官方公開 RSS 訂閱源（rssId=165）並以化學品關鍵字嚴格過濾。
    - 若遭 HTTP 202/403 驗證擋板則立即停止重試，標記 probe_manual_review 轉為藍燈手動檢視。
    """
    name = source["name"]
    api_url = str(source.get("api_url") or "https://publications.europa.eu/webapi/rdf/sparql")
    rss_fallback_url = str(source.get("rss_fallback_url") or "")
    max_pages = int(source.get("max_pages", 15))
    verify_ssl = bool(source.get("verify_ssl", True))

    session = make_session()
    diag: dict = {
        "entry_http_status": None,
        "entry_errors": [],
        "page_errors": [],
        "fetch_channel": "official_api",
        "circuit_broken": False,
        "probe_manual_review": False,
        "diagnosis": "",
        "diagnosis_reason": "",
        "probe_reason": "",
    }
    pages: dict[str, dict] = {}
    page_texts: dict[str, str] = {}
    failures: list[str] = []

    chem_kw_re = re.compile(
        r"(1907/2006|1272/2008|2019/1021|\bREACH\b|\bCLP\b|\bPOPs\b|\bPFAS\b|"
        r"perfluoro|polyfluoro|persistent organic pollutant|mercury|Annex\s*XVII|chemical substance)",
        re.IGNORECASE,
    )
    reg_type_re = re.compile(
        r"(Commission\s+(?:Delegated\s+|Implementing\s+)?Regulation|Regulation\s*\(EU\)|Directive\s*\(EU\))",
        re.IGNORECASE,
    )

    sparql_query = """
PREFIX cdm: <http://publications.europa.eu/ontology/cdm#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
SELECT DISTINCT ?celex ?date ?title WHERE {
  ?work cdm:resource_legal_is_about_concept_directory-code <http://publications.europa.eu/resource/authority/dir-eu-legal-act/15102050> .
  ?work cdm:resource_legal_id_celex ?celex .
  ?work cdm:work_date_document ?date .
  ?expr cdm:expression_belongs_to_work ?work .
  ?expr cdm:expression_uses_language <http://publications.europa.eu/resource/authority/language/ENG> .
  ?expr cdm:expression_title ?title .
  FILTER(?date >= "2024-01-01"^^xsd:date)
  FILTER(!CONTAINS(STR(?celex), "R("))
}
ORDER BY DESC(?date)
LIMIT 20
""".strip()

    print(
        f"\n>>> [API 模式｜EUR-Lex] 開始查詢【{name}】（歐盟出版局 Cellar 官方公開 API｜鎖定 15.10.20.50 Chemicals 與 REACH/CLP/POPs/PFAS/汞）",
        flush=True,
    )
    checked_at = now_taipei().isoformat(timespec="seconds")
    blocked_by_waf = False

    try:
        resp = session.post(
            api_url,
            data={"query": sparql_query},
            headers={"Accept": "application/sparql-results+json"},
            timeout=25,
            verify=verify_ssl,
        )
        diag["entry_http_status"] = int(resp.status_code)
        if resp.status_code in (202, 403) or is_waf_challenge_response(resp):
            blocked_by_waf = True
            diag["probe_reason"] = f"HTTP {int(resp.status_code)} 驗證擋板"
            print(
                f"    [驗證擋板] Cellar API 回傳 HTTP {int(resp.status_code)}，立即停止重試。",
                flush=True,
            )
        else:
            resp.raise_for_status()
            bindings = resp.json().get("results", {}).get("bindings", [])
            seen_celex: set[str] = set()
            for row in bindings:
                celex = str((row.get("celex") or {}).get("value") or "").strip()
                title = normalize_text(str((row.get("title") or {}).get("value") or ""))
                pub_date = extract_iso_date(str((row.get("date") or {}).get("value") or ""))
                if not celex or not title or celex in seen_celex:
                    continue
                seen_celex.add(celex)

                doc_url = canonicalize(f"https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:{celex}")
                pdf_url = canonicalize(f"https://eur-lex.europa.eu/legal-content/EN/TXT/PDF/?uri=CELEX:{celex}")
                attachments = [pdf_url]
                m_type = reg_type_re.search(title)
                act_type = m_type.group(1) if m_type else "EU Legal Act"

                text = normalize_text(
                    f"EUR-Lex Official Journal | CELEX: {celex} | Type: {act_type} | "
                    f"Date: {pub_date} | Directory: 15.10.20.50 Chemicals / EU Chemical Regulation | Title: {title}"
                )
                structured_text = "\n".join(
                    [
                        f"EUR-Lex Official Journal CELEX: {celex}",
                        f"Type: {act_type}",
                        f"Date: {pub_date}",
                        f"Title: {title}",
                    ]
                )
                pages[doc_url] = {
                    "source": name,
                    "url": doc_url,
                    "title": title,
                    "content_hash": make_content_hash(text, attachments),
                    "cached_text": structured_text[:CACHED_TEXT_MAX_CHARS],
                    "attachments": attachments,
                    "page_updated": pub_date,
                    "last_checked": checked_at,
                }
                page_texts[doc_url] = text[:3000]
                if max_pages > 0 and len(pages) >= max_pages:
                    break
            print(f"    Cellar API 成功擷取 EUR-Lex 化學品法規共 {len(pages)} 筆", flush=True)
    except Exception as exc:
        print(f"    [警告] EUR-Lex Cellar API 查詢異常：{exc}", flush=True)
        code, err_type, reason = classify_fetch_error(exc)
        if diag["entry_http_status"] is None and code is not None:
            diag["entry_http_status"] = code
        diag["entry_errors"].append(
            {"url": api_url, "http_status": code, "error_type": err_type, "reason": reason}
        )

    # 若主 API 未取得資料且有官方 RSS 備援，單次禮貌探測官方公報 L 系列 RSS 並以關鍵字過濾
    if not pages and rss_fallback_url:
        try:
            r_rss = polite_single_get(session, rss_fallback_url, verify_ssl=verify_ssl, timeout=15)
            diag["entry_http_status"] = int(r_rss.status_code)
            if r_rss.status_code in (202, 403) or is_waf_challenge_response(r_rss):
                blocked_by_waf = True
                diag["probe_reason"] = f"HTTP {int(r_rss.status_code)} 驗證擋板"
                print(
                    f"    [驗證擋板] EUR-Lex RSS 回傳 HTTP {int(r_rss.status_code)}，立即停止重試。",
                    flush=True,
                )
            elif r_rss.status_code == 200:
                root = ET.fromstring(r_rss.content)
                for it in root.findall(".//item"):
                    r_title = normalize_text(it.findtext("title") or "")
                    r_desc = normalize_text(it.findtext("description") or "")
                    r_link = (it.findtext("link") or "").strip()
                    if not r_link or not chem_kw_re.search(f"{r_title} {r_desc}"):
                        continue
                    doc_url = canonicalize(r_link.replace("/./", "/"))
                    pub_date = extract_iso_date(it.findtext("pubDate") or "")
                    text = normalize_text(f"EUR-Lex Official Journal RSS | {r_title} | {r_desc}")
                    pages[doc_url] = {
                        "source": name,
                        "url": doc_url,
                        "title": r_title or doc_url,
                        "content_hash": make_content_hash(text, []),
                        "cached_text": f"{r_title}\n{r_desc}".strip()[:CACHED_TEXT_MAX_CHARS],
                        "attachments": [],
                        "page_updated": pub_date,
                        "last_checked": checked_at,
                    }
                    page_texts[doc_url] = text[:3000]
                    if max_pages > 0 and len(pages) >= max_pages:
                        break
                if pages:
                    diag["entry_errors"].clear()
                    diag["fetch_channel"] = "official_rss"
                print(f"    EUR-Lex 官方 RSS 命中化學品法規共 {len(pages)} 筆", flush=True)
        except Exception as exc:
            print(f"    [警告] EUR-Lex RSS 備援讀取異常：{exc}", flush=True)

    if not pages and blocked_by_waf:
        diag["circuit_broken"] = True
        diag["probe_manual_review"] = True
        diag["diagnosis"] = "anti_bot_block"
        diag["diagnosis_reason"] = diag["probe_reason"] or "防爬蟲封鎖（HTTP 202/403）"
        diag["observed_count"] = 0
        return {}, {}, [], diag

    diag["observed_count"] = len(pages)
    return pages, page_texts, failures, diag


def _parse_feed_items(raw_bytes: bytes) -> list[dict]:
    """通用 RSS 2.0 / Atom / RSS 1.0 (RDF) 解析器，自動清除非法控制字元並萃取標題、連結、日期與摘要。"""
    text = raw_bytes.decode("utf-8", errors="replace").lstrip("\ufeff")
    cleaned = XML_ILLEGAL_CTRL_RE.sub("", text).strip()
    items_out: list[dict] = []

    def _strip_html(val: str) -> str:
        if not val:
            return ""
        if "<" in val and ">" in val:
            return normalize_text(BeautifulSoup(val, "html.parser").get_text(" ", strip=True))
        return normalize_text(val)

    try:
        root = ET.fromstring(cleaned.encode("utf-8"))
        nodes = (
            root.findall(".//item")
            or root.findall(".//{http://www.w3.org/2005/Atom}entry")
            or root.findall(".//{http://purl.org/rss/1.0/}item")
        )
        for node in nodes:
            title = (
                node.findtext("title")
                or node.findtext("{http://www.w3.org/2005/Atom}title")
                or node.findtext("{http://purl.org/rss/1.0/}title")
                or ""
            )
            link = (
                node.findtext("link")
                or node.findtext("{http://purl.org/rss/1.0/}link")
                or ""
            ).strip()
            if not link:
                for lk in node.findall("{http://www.w3.org/2005/Atom}link"):
                    href = (lk.get("href") or "").strip()
                    rel = (lk.get("rel") or "alternate").lower()
                    if href and rel in ("alternate", ""):
                        link = href
                        break
                    if href and not link:
                        link = href
            desc = (
                node.findtext("description")
                or node.findtext("{http://www.w3.org/2005/Atom}summary")
                or node.findtext("{http://www.w3.org/2005/Atom}content")
                or node.findtext("{http://purl.org/rss/1.0/}description")
                or node.findtext("{http://purl.org/rss/1.0/modules/content/}encoded")
                or ""
            )
            pub_raw = (
                node.findtext("pubDate")
                or node.findtext("{http://www.w3.org/2005/Atom}updated")
                or node.findtext("{http://www.w3.org/2005/Atom}published")
                or node.findtext("{http://purl.org/dc/elements/1.1/}date")
                or ""
            )
            source_el = node.find("source")
            source_name = normalize_text(source_el.text or "") if source_el is not None else ""
            attachments: list[str] = []
            for enc in node.findall("enclosure"):
                eu = (enc.get("url") or "").strip()
                if eu and ATTACHMENT_RE.search(eu):
                    attachments.append(canonicalize(eu))
            items_out.append(
                {
                    "title": _strip_html(title),
                    "link": link,
                    "description": _strip_html(desc),
                    "pub_date": extract_iso_date(pub_raw),
                    "feed_source": source_name,
                    "attachments": attachments,
                }
            )
        if items_out:
            return items_out
    except ET.ParseError:
        pass

    # BeautifulSoup 寬鬆降級解析
    soup = BeautifulSoup(cleaned, "html.parser")
    nodes = soup.find_all("item") or soup.find_all("entry")
    for node in nodes:
        t_el = node.find("title")
        l_el = node.find("link")
        d_el = node.find("description") or node.find("summary") or node.find("content")
        dt_el = node.find("pubdate") or node.find("updated") or node.find("published") or node.find("dc:date")
        link = ""
        if l_el:
            link = (l_el.get("href") or l_el.get_text(strip=True) or "").strip()
        items_out.append(
            {
                "title": _strip_html(t_el.get_text(" ", strip=True) if t_el else ""),
                "link": link,
                "description": _strip_html(d_el.get_text(" ", strip=True) if d_el else ""),
                "pub_date": extract_iso_date(dt_el.get_text(" ", strip=True) if dt_el else ""),
                "feed_source": "",
                "attachments": [],
            }
        )
    return items_out


def _discover_alternate_feed_url(raw_bytes: bytes, base_url: str) -> str:
    """從 HTML 搜尋結果頁（如 legislation.gov.uk/uksi?title=REACH）自動探測官方 Atom/RSS 訂閱連結。"""
    try:
        soup = BeautifulSoup(raw_bytes, "html.parser")
    except Exception:
        return ""
    for link_el in soup.find_all("link", rel=True, href=True):
        rels = [str(r).lower() for r in (link_el.get("rel") or [])]
        if "alternate" not in rels:
            continue
        ltype = str(link_el.get("type") or "").lower()
        href = str(link_el.get("href") or "").strip()
        if any(t in ltype for t in ("atom", "rss", "xml")) or "data.feed" in href.lower():
            return urljoin(base_url, href)
    return ""


def _parse_html_results_fallback(raw_bytes: bytes, base_url: str, allowed_prefixes: list[str] | None = None) -> list[dict]:
    """當查詢頁面為 HTML 列表且無可用 Atom Feed 時，解析結果表格（如 legislation.gov.uk 檢索表）。"""
    try:
        soup = BeautifulSoup(raw_bytes, "html.parser")
    except Exception:
        return []
    prefixes = [str(p).lower() for p in (allowed_prefixes or []) if str(p).strip()]
    items: list[dict] = []
    seen_links: set[str] = set()
    for tr in soup.select("table tbody tr, #content tr"):
        tds = tr.find_all("td")
        if not tds:
            continue
        a = tr.find("a", href=True)
        if not a:
            continue
        href = str(a.get("href") or "").strip()
        if not href:
            continue
        full_link = urljoin(base_url, href)
        path_lower = (urlparse(full_link).path or "").lower()
        if prefixes and not any(path_lower.startswith(p) for p in prefixes):
            continue
        norm = normalize_url_for_dedup(canonicalize(full_link))
        if norm in seen_links:
            continue
        seen_links.add(norm)
        title = normalize_text(a.get_text(" ", strip=True))
        if not title:
            continue
        meta_txt = normalize_text(" | ".join(td.get_text(" ", strip=True) for td in tds[1:] if td.get_text(strip=True)))
        pub_date = extract_iso_date(meta_txt) or extract_iso_date(full_link)
        items.append(
            {
                "title": title,
                "link": full_link,
                "pub_date": pub_date,
                "description": meta_txt,
                "attachments": [],
            }
        )
    return items


def _find_atom_next_link(raw_bytes: bytes, base_url: str) -> str:
    """檢查 Atom Feed 是否包含 rel='next' 分頁連結（支援多頁官方訂閱源）。"""
    try:
        root = ET.fromstring(raw_bytes)
    except ET.ParseError:
        return ""
    for child in root:
        tag = child.tag.split("}", 1)[-1].lower()
        if tag == "link" and (child.attrib.get("rel") or "").lower() == "next":
            href = (child.attrib.get("href") or "").strip()
            if href:
                return urljoin(base_url, href)
    return ""


def crawl_via_rss(
    source: dict,
    old_state: dict | None = None,
    prev_validators: dict | None = None,
    prev_success_cnt: int = 0,
) -> tuple[dict[str, dict], dict[str, str], list[str], dict]:
    """第一順位官方 RSS / Atom / RDF 訂閱源監測模式（支援多 Feed、ETag / If-Modified-Since HTTP 304 條件式請求與關鍵字過濾）。"""
    name = source["name"]
    primary_url = str(source.get("rss_url") or source.get("start_url") or "").strip()
    feed_urls = [primary_url] if primary_url else []
    for extra_u in (source.get("extra_rss_urls") or []):
        eu = str(extra_u or "").strip()
        if eu and eu not in feed_urls:
            feed_urls.append(eu)
    max_pages = int(source.get("max_pages", 15))
    use_cffi = bool(source.get("use_cffi", False))
    verify_ssl = bool(source.get("verify_ssl", True))
    rss_keywords = [str(k).lower() for k in (source.get("rss_keywords") or []) if str(k).strip()]
    rss_exclude_keywords = [str(k).lower() for k in (source.get("rss_exclude_keywords") or []) if str(k).strip()]

    session = make_session()
    session.headers["Accept"] = "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"
    budget = [TRANSIENT_SOURCE_BUDGET]
    diag: dict = {
        "entry_http_status": None,
        "entry_errors": [],
        "page_errors": [],
        "fetch_channel": "official_rss",
        "not_modified_entry": False,
        "not_modified_pages": 0,
        "entry_validators": dict(prev_validators or {}),
        "circuit_broken": False,
        "diagnosis": "",
        "diagnosis_reason": "",
    }
    pages: dict[str, dict] = {}
    page_texts: dict[str, str] = {}
    failures: list[str] = []

    print(
        f"\n>>> [官方 RSS 模式] 開始訂閱【{name}】({primary_url})"
        + (f"（共 {len(feed_urls)} 組官方 Feed）" if len(feed_urls) > 1 else ""),
        flush=True,
    )

    all_feed_items: list[dict] = []
    not_mod_feeds = 0
    not_mod_cached_items = 0
    per_feed_stats: dict[str, dict] = {}
    for f_idx, rss_url in enumerate(feed_urls, start=1):
        if f_idx > 1:
            polite_sleep()
        v_prev = (prev_validators or {}).get(rss_url) if prev_success_cnt > 0 else None
        has_prev_cnt = isinstance(v_prev, dict) and isinstance(v_prev.get("last_item_count"), int) and v_prev["last_item_count"] > 0
        # 多 Feed 來源僅在已記錄該 Feed 前次筆數（last_item_count）時送出條件式 304 標頭，確保部分 304 可精準累加
        can_send_cond = isinstance(v_prev, dict) and (len(feed_urls) == 1 or has_prev_cnt)
        etag = str(v_prev.get("etag") or "") if can_send_cond else ""
        lm = str(v_prev.get("last_modified") or "") if can_send_cond else ""

        resp, r_diag = http_get_smart(
            session,
            rss_url,
            use_cffi=use_cffi,
            verify_ssl=verify_ssl,
            etag=etag,
            last_modified=lm,
            transient_budget=budget,
        )
        if diag["entry_http_status"] is None or r_diag["http_status"] == 200:
            diag["entry_http_status"] = r_diag["http_status"]

        if r_diag["category"] == "not_modified" and prev_success_cnt > 0:
            not_mod_feeds += 1
            cached_cnt = int(v_prev.get("last_item_count") or 0) if isinstance(v_prev, dict) else 0
            not_mod_cached_items += cached_cnt
            if v_prev:
                diag["entry_validators"][rss_url] = dict(v_prev)
            per_feed_stats[rss_url] = {
                "url": rss_url,
                "http_status": 304,
                "raw_count": cached_cnt,
                "matched_count": 0,
                "excluded_count": 0,
                "not_modified": True,
            }
            print(
                f"    [HTTP 304] 官方 RSS 無異動 ({rss_url})"
                + (f"（沿用前次 {cached_cnt} 筆基準）" if cached_cnt > 0 else "")
                + "。",
                flush=True,
            )
            continue

        if r_diag["should_circuit_break"]:
            print(f"    [熔斷停止｜零重試] 官方 RSS 觸發 {r_diag['reason']}。", flush=True)
            diag["circuit_broken"] = True
            diag["diagnosis"] = r_diag["category"]
            diag["diagnosis_reason"] = r_diag["reason"]
            diag["entry_errors"].append(
                {
                    "url": rss_url,
                    "http_status": r_diag["http_status"],
                    "error_type": r_diag["error_type"],
                    "reason": r_diag["reason"],
                }
            )
            failures.append(rss_url)
            break

        if r_diag["category"] != "ok" or resp is None:
            print(f"    [警告] 官方 RSS 讀取失敗 ({rss_url})：{r_diag['reason']}", flush=True)
            diag["entry_errors"].append(
                {
                    "url": rss_url,
                    "http_status": r_diag["http_status"],
                    "error_type": r_diag["error_type"],
                    "reason": r_diag["reason"],
                }
            )
            failures.append(rss_url)
            continue

        vals = _extract_validators(resp)
        if vals:
            diag["entry_validators"][rss_url] = vals

        ct_lower = str(resp.headers.get("Content-Type") or "").lower()
        parsed_items = _parse_feed_items(resp.content)
        feed_bytes_for_next = resp.content
        active_feed_url = rss_url

        # 若目標為 HTML 檢索頁（例如 https://www.legislation.gov.uk/uksi?title=REACH），
        # 自動探測 <link rel="alternate"> 官方 Atom/RSS Feed；若無則降級解析 HTML 結果表
        if not parsed_items and ("html" in ct_lower or b"<html" in resp.content[:512].lower()):
            alt_feed_url = _discover_alternate_feed_url(resp.content, rss_url)
            if alt_feed_url:
                print(f"    [自動探測官方 Feed] {rss_url} -> {alt_feed_url}", flush=True)
                alt_resp, alt_diag = http_get_smart(
                    session,
                    alt_feed_url,
                    use_cffi=use_cffi,
                    verify_ssl=verify_ssl,
                    transient_budget=budget,
                )
                if alt_diag["category"] == "ok" and alt_resp is not None:
                    parsed_items = _parse_feed_items(alt_resp.content)
                    feed_bytes_for_next = alt_resp.content
                    active_feed_url = alt_feed_url
            if not parsed_items:
                parsed_items = _parse_html_results_fallback(
                    resp.content,
                    rss_url,
                    allowed_prefixes=source.get("allowed_prefixes") or [],
                )
                if parsed_items:
                    print(f"    [HTML 結果表備援解析] 自 {rss_url} 擷取 {len(parsed_items)} 筆條目", flush=True)

        # 若 Atom Feed 帶 rel="next" 分頁，最多向後續抓 2 頁（共 3 頁）避免漏頁
        next_page_url = _find_atom_next_link(feed_bytes_for_next, active_feed_url) if parsed_items else ""
        page_hops = 0
        while next_page_url and page_hops < 2 and (max_pages <= 0 or len(parsed_items) < max_pages):
            page_hops += 1
            polite_sleep()
            nxt_resp, nxt_diag = http_get_smart(
                session,
                next_page_url,
                use_cffi=use_cffi,
                verify_ssl=verify_ssl,
                transient_budget=budget,
            )
            if nxt_diag["category"] != "ok" or nxt_resp is None:
                break
            more_items = _parse_feed_items(nxt_resp.content)
            if not more_items:
                break
            parsed_items.extend(more_items)
            next_page_url = _find_atom_next_link(nxt_resp.content, next_page_url)

        val_entry = dict(vals) if vals else {}
        val_entry["last_item_count"] = len(parsed_items)
        diag["entry_validators"][rss_url] = val_entry
        per_feed_stats[rss_url] = {
            "url": rss_url,
            "http_status": r_diag["http_status"],
            "raw_count": len(parsed_items),
            "matched_count": 0,
            "excluded_count": 0,
            "not_modified": False,
        }
        for p_it in parsed_items:
            p_it["_feed_url"] = rss_url

        print(f"    官方 RSS 解析完成 ({f_idx}/{len(feed_urls)})，共 {len(parsed_items)} 筆項目", flush=True)
        all_feed_items.extend(parsed_items)

    if not_mod_feeds == len(feed_urls) and prev_success_cnt > 0 and not diag["entry_errors"]:
        diag["not_modified_entry"] = True
        diag["entry_http_status"] = 304
        diag["observed_count"] = prev_success_cnt
        print("    [HTTP 304] 官方 RSS 全部無異動，直接結束連線（綠燈）。", flush=True)
        return {}, {}, [], diag

    if diag["circuit_broken"] or (not all_feed_items and not not_mod_feeds and diag["entry_errors"]):
        diag["observed_count"] = 0
        return {}, {}, failures, diag

    # 依正規化網址去重（保留首次／較新項目）並依發布日期新到舊排序
    dedup_items: list[dict] = []
    seen_item_urls: set[str] = set()
    for it in all_feed_items:
        link = it.get("link") or ""
        title = it.get("title") or ""
        if not link or not title:
            continue
        if is_static_nav_page(link, title):
            continue
        norm_u = normalize_url_for_dedup(canonicalize(link))
        if norm_u in seen_item_urls:
            continue
        seen_item_urls.add(norm_u)
        dedup_items.append(it)

    dedup_items.sort(key=lambda x: x.get("pub_date") or "", reverse=True)

    checked_at = now_taipei().isoformat(timespec="seconds")
    matched_items: list[dict] = []
    excluded_noise_titles: list[str] = []
    for it in dedup_items:
        title = it["title"]
        link = it["link"]
        desc = it.get("description") or ""
        raw_blob = f"{title} {desc} {link}"
        blob = raw_blob.lower()

        # 排除明顯非化學法規主體之噪音條目（例如外交制裁、地名含 Reach 之漁業、道路、鐵路、港灣命令）
        f_url = it.get("_feed_url") or ""
        if rss_exclude_keywords and any(ex_kw in blob for ex_kw in rss_exclude_keywords):
            excluded_noise_titles.append(title)
            if f_url in per_feed_stats:
                per_feed_stats[f_url]["excluded_count"] += 1
            continue

        if rss_keywords:
            hit_kws = [kw for kw in rss_keywords if kw in blob]
            if not hit_kws:
                continue
            # 若僅憑小寫 "reach" 命中且標題／摘要未出現全大寫縮寫 "REACH"，判定為地名或一般動詞噪音並排除
            if hit_kws == ["reach"] and not re.search(r"\bREACH\b", f"{title} {desc}"):
                excluded_noise_titles.append(title)
                if f_url in per_feed_stats:
                    per_feed_stats[f_url]["excluded_count"] += 1
                continue

        matched_items.append(it)
        if f_url in per_feed_stats:
            per_feed_stats[f_url]["matched_count"] += 1

    if excluded_noise_titles:
        diag["excluded_noise_count"] = len(excluded_noise_titles)
        diag["excluded_noise_titles"] = excluded_noise_titles
        print(
            f"    [噪音過濾] 已排除 {len(excluded_noise_titles)} 筆明顯非化學法規條目："
            + "；".join(excluded_noise_titles[:5]),
            flush=True,
        )

    if rss_keywords:
        print(f"    經化學品法規關鍵字過濾後命中 {len(matched_items)} 筆", flush=True)

    if max_pages > 0:
        matched_items = matched_items[:max_pages]

    for it in matched_items:
        doc_url = canonicalize(it["link"])
        title = it["title"]
        desc = it["description"]
        pub_date = it["pub_date"] or extract_iso_date(doc_url)
        attachments = list(it.get("attachments") or [])
        body = normalize_text(f"Official RSS Feed | {name} | Date: {pub_date} | Title: {title} | Summary: {desc}")
        structured_text = "\n".join(
            p for p in [f"Title: {title}", f"Date: {pub_date}" if pub_date else "", desc] if p
        )
        pages[doc_url] = {
            "source": name,
            "url": doc_url,
            "title": title,
            "content_hash": make_content_hash(body, attachments),
            "cached_text": structured_text[:CACHED_TEXT_MAX_CHARS],
            "attachments": attachments,
            "page_updated": pub_date,
            "last_checked": checked_at,
        }
        page_texts[doc_url] = body[:3000]

    # 以 Feed 實際回傳總筆數 ＋ 未異動（HTTP 304）Feed 之既有基準筆數作為健康度觀測值
    # （避免多 Feed 部分回傳 HTTP 304 時漏計未異動 Feed，造成誤報數量驟減）
    if rss_keywords:
        observed = len(all_feed_items) + not_mod_cached_items
    else:
        observed = len(pages) + not_mod_cached_items
    if not_mod_feeds > 0 and not diag["entry_errors"] and not_mod_cached_items == 0 and prev_success_cnt > 0:
        observed = max(observed, prev_success_cnt)
    diag["not_modified_pages"] = not_mod_cached_items
    diag["per_feed_stats"] = list(per_feed_stats.values())
    diag["observed_count"] = observed
    return pages, page_texts, failures, diag


def _crawl_govinfo_billstatus(
    source: dict,
    prev_validators: dict | None = None,
    prev_success_cnt: int = 0,
) -> tuple[dict[str, dict], dict[str, str], list[str], dict]:
    """美國政府出版局 GovInfo 官方國會法案狀態 XML（BILLSTATUS）巡查管線（100% 官方一手資料、支援 HTTP 304）。"""
    name = source["name"]
    api_url = str(source.get("api_url") or "")
    display_url = canonicalize(str(source.get("display_url") or api_url))
    verify_ssl = bool(source.get("verify_ssl", True))

    session = make_session()
    session.headers["Accept"] = "application/xml, text/xml, */*"
    budget = [TRANSIENT_SOURCE_BUDGET]
    diag: dict = {
        "entry_http_status": None,
        "entry_errors": [],
        "page_errors": [],
        "fetch_channel": "official_api",
        "not_modified_entry": False,
        "not_modified_pages": 0,
        "entry_validators": dict(prev_validators or {}),
        "circuit_broken": False,
        "diagnosis": "",
        "diagnosis_reason": "",
    }
    pages: dict[str, dict] = {}
    page_texts: dict[str, str] = {}
    failures: list[str] = []

    print(f"\n>>> [官方 API 模式｜GovInfo] 開始查詢【{name}】({api_url})", flush=True)
    v_prev = (prev_validators or {}).get(api_url) if prev_success_cnt > 0 else None
    etag = str(v_prev.get("etag") or "") if isinstance(v_prev, dict) else ""
    lm = str(v_prev.get("last_modified") or "") if isinstance(v_prev, dict) else ""

    resp, r_diag = http_get_smart(
        session,
        api_url,
        use_cffi=False,
        verify_ssl=verify_ssl,
        etag=etag,
        last_modified=lm,
        transient_budget=budget,
    )
    diag["entry_http_status"] = r_diag["http_status"]

    if r_diag["category"] == "not_modified" and prev_success_cnt > 0:
        diag["not_modified_entry"] = True
        diag["entry_http_status"] = 304
        diag["observed_count"] = prev_success_cnt
        print("    [HTTP 304] GovInfo 官方 BILLSTATUS XML 無異動，直接結束連線（綠燈）。", flush=True)
        return {}, {}, [], diag

    if r_diag["should_circuit_break"]:
        diag["circuit_broken"] = True
        diag["diagnosis"] = r_diag["category"]
        diag["diagnosis_reason"] = r_diag["reason"]
        diag["entry_errors"].append(
            {
                "url": api_url,
                "http_status": r_diag["http_status"],
                "error_type": r_diag["error_type"],
                "reason": r_diag["reason"],
            }
        )
        diag["observed_count"] = 0
        return {}, {}, [api_url], diag

    if r_diag["category"] != "ok" or resp is None:
        print(f"    [警告] GovInfo BILLSTATUS XML 讀取失敗：{r_diag['reason']}", flush=True)
        diag["entry_errors"].append(
            {
                "url": api_url,
                "http_status": r_diag["http_status"],
                "error_type": r_diag["error_type"],
                "reason": r_diag["reason"],
            }
        )
        diag["observed_count"] = 0
        return {}, {}, [api_url], diag

    vals = _extract_validators(resp)
    if vals:
        diag["entry_validators"][api_url] = vals

    try:
        root = ET.fromstring(resp.content)
        bill = root.find("bill")
        if bill is None:
            raise ValueError("BILLSTATUS XML 缺少 <bill> 節點")
        bill_type = normalize_text(bill.findtext("type") or "HR")
        bill_num = normalize_text(bill.findtext("number") or "")
        congress = normalize_text(bill.findtext("congress") or "")
        bill_title = normalize_text(bill.findtext("title") or name)
        update_date = extract_iso_date(bill.findtext("updateDate") or "")
        latest_date = extract_iso_date(bill.findtext("latestAction/actionDate") or "")
        latest_text = normalize_text(bill.findtext("latestAction/text") or "")

        action_lines: list[str] = []
        for act in bill.findall("actions/item")[:15]:
            a_dt = extract_iso_date(act.findtext("actionDate") or "")
            a_txt = normalize_text(act.findtext("text") or "")
            if a_txt:
                action_lines.append(f"{a_dt}: {a_txt}" if a_dt else a_txt)

        committees = [
            normalize_text(c.findtext("name") or "")
            for c in bill.findall("committees/item")
            if normalize_text(c.findtext("name") or "")
        ]
        summary_el = bill.find("summaries/summary/text")
        summary_txt = (
            normalize_text(BeautifulSoup(summary_el.text, "html.parser").get_text(" ", strip=True))
            if summary_el is not None and summary_el.text
            else ""
        )
        full_title = f"H.R. {bill_num} - {bill_title}" if bill_type.upper() == "HR" and bill_num else bill_title
        body_parts = [
            f"U.S. Congress Official Bill Status ({congress}th Congress {bill_type}.{bill_num})",
            f"Title: {full_title}",
            f"Latest Action ({latest_date}): {latest_text}" if latest_text else "",
            f"Committees: {', '.join(committees)}" if committees else "",
            f"All Actions ({len(action_lines)}): " + " ; ".join(action_lines) if action_lines else "",
            f"Summary: {summary_txt[:800]}" if summary_txt else "",
        ]
        text = normalize_text(" | ".join(p for p in body_parts if p))
        pub_date = latest_date or update_date
        checked_at = now_taipei().isoformat(timespec="seconds")

        structured_text = "\n".join(p for p in body_parts if p)
        pages[display_url] = {
            "source": name,
            "url": display_url,
            "title": full_title,
            "content_hash": make_content_hash(f"{full_title}|{latest_date}|{latest_text}|{len(action_lines)}", []),
            "cached_text": structured_text[:CACHED_TEXT_MAX_CHARS],
            "attachments": [],
            "page_updated": pub_date,
            "last_checked": checked_at,
            **vals,
        }
        page_texts[display_url] = text[:3000]
        print(
            f"    GovInfo 官方 XML 解析成功：{full_title}（最新動作：{latest_date}｜共 {len(action_lines)} 筆紀錄）",
            flush=True,
        )
    except Exception as exc:
        print(f"    [警告] GovInfo BILLSTATUS XML 解析失敗：{exc}", flush=True)
        diag["entry_errors"].append(
            {
                "url": api_url,
                "http_status": r_diag["http_status"],
                "error_type": "parse_error",
                "reason": f"GovInfo XML 解析失敗（{type(exc).__name__}）",
            }
        )
        diag["observed_count"] = 0
        return {}, {}, [api_url], diag

    diag["observed_count"] = len(pages)
    return pages, page_texts, failures, diag


ECHA_CHEM_LISTS: list[dict] = [
    {
        "list_type": "candidateList",
        "title": "ECHA Chem - Candidate List of SVHCs (REACH)",
        "order_by": "dateOfInclusion",
        "order_type": "desc",
    },
    {
        "list_type": "authorisationList",
        "title": "ECHA Chem - Authorisation List (REACH Annex XIV)",
        "order_by": "entryNumber",
        "order_type": "desc",
    },
    {
        "list_type": "restrictionList",
        "title": "ECHA Chem - Restriction List (REACH Annex XVII)",
        "order_by": "entryNumber",
        "order_type": "desc",
    },
    {
        "list_type": "popsList",
        "title": "ECHA Chem - Substances subject to POPs Regulation",
        "order_by": "dateOfInclusion",
        "order_type": "desc",
    },
    {
        "list_type": "clhList",
        "title": "ECHA Chem - CLP Annex VI Harmonised Classifications (CLH)",
        "api_url": "https://chem.echa.europa.eu/api-harmonised-list/v1",
        "order_by": "effectiveDate",
        "order_type": "desc",
    },
]


def _crawl_echa_chem(
    source: dict,
    prev_validators: dict | None = None,
    prev_success_cnt: int = 0,
) -> tuple[dict[str, dict], dict[str, str], list[str], dict]:
    """歐盟 ECHA Chem 官方公開義務清單 JSON API（SVHC 候選清單、Annex XIV 授權清單、Annex XVII 限制清單、POPs 清單）。"""
    name = source["name"]
    base_api = str(source.get("api_url") or "https://chem.echa.europa.eu/api-obligation-list/v1/").rstrip("/") + "/"
    verify_ssl = bool(source.get("verify_ssl", True))

    session = make_session()
    session.headers["Accept"] = "application/json, text/plain, */*"
    budget = [TRANSIENT_SOURCE_BUDGET]
    diag: dict = {
        "entry_http_status": None,
        "entry_errors": [],
        "page_errors": [],
        "fetch_channel": "official_api",
        "not_modified_entry": False,
        "not_modified_pages": 0,
        "entry_validators": dict(prev_validators or {}),
        "circuit_broken": False,
        "diagnosis": "",
        "diagnosis_reason": "",
    }
    pages: dict[str, dict] = {}
    page_texts: dict[str, str] = {}
    failures: list[str] = []

    print(
        f"\n>>> [官方 API 模式｜ECHA Chem] 開始查詢【{name}】（SVHC / Annex XIV / Annex XVII / POPs / CLP Annex VI CLH 五大官方清單 API）",
        flush=True,
    )
    checked_at = now_taipei().isoformat(timespec="seconds")

    def _as_str_list(val) -> list[str]:
        if isinstance(val, list):
            return [normalize_text(str(x)) for x in val if str(x).strip() and str(x).strip() != "-"]
        if isinstance(val, str) and val.strip() and val.strip() != "-":
            return [normalize_text(val)]
        return []

    def _parse_echa_date(raw: str) -> str:
        raw_s = str(raw or "").strip()
        if not raw_s:
            return ""
        iso = extract_iso_date(raw_s)
        if iso:
            return iso
        for fmt in ("%d-%b-%Y", "%d %b %Y", "%Y/%m/%d"):
            try:
                return datetime.strptime(raw_s, fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue
        return ""

    for idx, spec in enumerate(ECHA_CHEM_LISTS, start=1):
        if idx > 1:
            polite_sleep()
        lt = spec["list_type"]
        endpoint_base = str(spec.get("api_url") or f"{base_api}{lt}").rstrip("/")
        api_url = (
            f"{endpoint_base}?pageIndex=1&pageSize=10"
            f"&orderBy={spec['order_by']}&orderType={spec['order_type']}"
        )
        web_url = canonicalize(f"https://chem.echa.europa.eu/obligation-lists/{lt}")
        resp, r_diag = http_get_smart(
            session,
            api_url,
            use_cffi=False,
            verify_ssl=verify_ssl,
            referer="https://chem.echa.europa.eu/",
            transient_budget=budget,
        )
        if diag["entry_http_status"] is None or r_diag["http_status"] == 200:
            diag["entry_http_status"] = r_diag["http_status"]

        if r_diag["should_circuit_break"]:
            print(f"    [熔斷停止｜零重試] ECHA Chem API ({lt}) 觸發 {r_diag['reason']}。", flush=True)
            diag["circuit_broken"] = True
            diag["diagnosis"] = r_diag["category"]
            diag["diagnosis_reason"] = r_diag["reason"]
            diag["entry_errors"].append(
                {
                    "url": api_url,
                    "http_status": r_diag["http_status"],
                    "error_type": r_diag["error_type"],
                    "reason": r_diag["reason"],
                }
            )
            failures.append(api_url)
            break

        if r_diag["category"] != "ok" or resp is None:
            print(f"    [警告] ECHA Chem API ({lt}) 讀取失敗：{r_diag['reason']}", flush=True)
            diag["page_errors"].append(
                {
                    "url": api_url,
                    "http_status": r_diag["http_status"],
                    "error_type": r_diag["error_type"],
                    "reason": r_diag["reason"],
                }
            )
            failures.append(api_url)
            continue

        try:
            payload = resp.json()
        except Exception as exc:
            print(f"    [警告] ECHA Chem API ({lt}) JSON 解析失敗：{exc}", flush=True)
            diag["page_errors"].append(
                {
                    "url": api_url,
                    "http_status": r_diag["http_status"],
                    "error_type": "parse_error",
                    "reason": f"ECHA Chem JSON 解析失敗（{type(exc).__name__}）",
                }
            )
            failures.append(api_url)
            continue

        st_obj = payload.get("state") if isinstance(payload, dict) else {}
        items = payload.get("items") if isinstance(payload, dict) else []
        if not isinstance(items, list):
            items = []
        total_items = int((st_obj or {}).get("totalItems") or len(items))

        attachments: list[str] = []
        seen_att: set[str] = set()
        entry_lines: list[str] = []
        hash_parts: list[str] = [f"totalItems={total_items}"]
        latest_date = ""

        for it in items[:10]:
            if not isinstance(it, dict):
                continue
            rml_id = str(it.get("rmlId") or "").strip()
            names = _as_str_list(it.get("substanceName"))
            s_name = names[0][:220] if names else "(unnamed)"
            cas_list = _as_str_list(it.get("casNumber"))
            ec_list = _as_str_list(it.get("ecNumber"))
            entry_no = str(it.get("entryNumber") or it.get("indexNumber") or "").strip()
            atp_code = str(it.get("atpCodeName") or "").strip()
            inc_raw = str(it.get("dateOfInclusion") or it.get("effectiveDate") or "").strip()
            inc_iso = _parse_echa_date(inc_raw)
            if inc_iso and inc_iso > latest_date:
                latest_date = inc_iso
            sunset_raw = str(it.get("sunsetDate") or "").strip()
            lad_raw = str(it.get("latestApplicationDate") or "").strip()
            reasons = _as_str_list(it.get("reasonForInclusion"))
            hazard_classes = _as_str_list(it.get("hazardClass"))
            cond_title = normalize_text(str(it.get("conditionsTitle") or ""))
            cond_path = str(it.get("conditionsPath") or "").strip()
            reg_annex = _as_str_list(it.get("regulationAnnex"))

            for dec in (it.get("decision") or []):
                if isinstance(dec, dict):
                    dp = str(dec.get("decisionPath") or "").strip()
                    if dp and dp not in seen_att:
                        seen_att.add(dp)
                        attachments.append(canonicalize(dp))
            if cond_path and ATTACHMENT_RE.search(cond_path) and cond_path not in seen_att:
                seen_att.add(cond_path)
                attachments.append(canonicalize(cond_path))

            meta_bits: list[str] = []
            if entry_no:
                meta_bits.append(f"Index {entry_no}" if lt == "clhList" else f"Entry {entry_no}")
            if atp_code:
                meta_bits.append(f"ATP: {atp_code}")
            if inc_iso:
                meta_bits.append(f"Effective: {inc_iso}" if lt == "clhList" else f"Inclusion: {inc_iso}")
            if cas_list:
                meta_bits.append(f"CAS: {', '.join(cas_list[:3])}")
            if ec_list:
                meta_bits.append(f"EC: {', '.join(ec_list[:3])}")
            if hazard_classes:
                meta_bits.append(f"Hazard: {'; '.join(hazard_classes[:3])}")
            if reasons:
                meta_bits.append(f"Reason: {'; '.join(reasons[:2])}")
            if cond_title:
                meta_bits.append(f"Conditions: {cond_title}")
            if reg_annex:
                meta_bits.append(f"Annex: {', '.join(reg_annex[:2])}")
            if lad_raw or sunset_raw:
                meta_bits.append(f"LAD/Sunset: {lad_raw or '-'} / {sunset_raw or '-'}")

            line = f"{s_name} | " + " | ".join(meta_bits) if meta_bits else s_name
            entry_lines.append(line)
            hash_parts.append(f"{rml_id}|{entry_no}|{atp_code}|{inc_iso}|{cond_title}|{s_name[:120]}")

        attachments.sort()
        header_lines = [
            f"ECHA Chem Official Regulatory Obligation List: {spec['title']}",
            f"List Type: {lt}",
            f"Total Substances/Entries: {total_items}",
            f"Latest Inclusion Date: {latest_date}" if latest_date else "Latest Inclusion Date: (tracked by latest Entry Number)",
            "Latest 10 Entries:",
        ]
        structured_text = "\n".join(header_lines + entry_lines)
        flat_text = normalize_text(" | ".join(header_lines + entry_lines))
        list_hash = make_content_hash("\n".join(hash_parts), attachments)

        echa_pub_date, echa_fut_date = sanitize_published_date(latest_date)
        echa_eff_date = (
            latest_date if (lt == "clhList" and latest_date) else echa_fut_date
        )
        if lt == "clhList":
            # CLH 清單之最新日期多為 ATP 法規生效／適用日，不直接當作頁面發布日
            echa_pub_date = ""

        pages[web_url] = {
            "source": name,
            "url": web_url,
            "title": f"{spec['title']} ({total_items} entries)",
            "content_hash": list_hash,
            "cached_text": structured_text[:CACHED_TEXT_MAX_CHARS],
            "attachments": attachments[:20],
            "page_updated": echa_pub_date,
            "effective_date": echa_eff_date,
            "total_items": total_items,
            "last_checked": checked_at,
        }
        page_texts[web_url] = flat_text[:3000]
        print(
            f"    [{lt}] HTTP 200｜總計 {total_items:,} 筆｜最新日期：{latest_date or '依條目編號排序'}｜最新條目：{entry_lines[0][:90] if entry_lines else '無'}",
            flush=True,
        )

    diag["observed_count"] = len(pages)
    return pages, page_texts, failures, diag


def _crawl_japan_egov_laws(
    source: dict,
    prev_validators: dict | None = None,
    prev_success_cnt: int = 0,
) -> tuple[dict[str, dict], dict[str, str], list[str], dict]:
    """日本數位廳 e-Gov 法令 API v2（官方公開 JSON）：追蹤化審法本法、化審法施行令與毒物及劇物指定令最新修訂版本與施行日期。"""
    name = source["name"]
    base_api = str(source.get("api_url") or "https://laws.e-gov.go.jp/api/2/law_revisions/").rstrip("/") + "/"
    law_ids = [str(x).strip() for x in (source.get("law_ids") or ["349CO0000000202", "348AC0000000117", "340CO0000000002"]) if str(x).strip()]
    verify_ssl = bool(source.get("verify_ssl", True))

    session = make_session()
    session.headers["Accept"] = "application/json, text/plain, */*"
    budget = [TRANSIENT_SOURCE_BUDGET]
    diag: dict = {
        "entry_http_status": None,
        "entry_errors": [],
        "page_errors": [],
        "fetch_channel": "official_api",
        "not_modified_entry": False,
        "not_modified_pages": 0,
        "entry_validators": dict(prev_validators or {}),
        "circuit_broken": False,
        "diagnosis": "",
        "diagnosis_reason": "",
    }
    pages: dict[str, dict] = {}
    page_texts: dict[str, str] = {}
    failures: list[str] = []

    print(
        f"\n>>> [官方 API 模式｜日本 e-Gov] 開始查詢【{name}】（共 {len(law_ids)} 部化學品法令修訂紀錄）",
        flush=True,
    )
    checked_at = now_taipei().isoformat(timespec="seconds")

    for idx, law_id in enumerate(law_ids, start=1):
        if idx > 1:
            polite_sleep()
        api_url = f"{base_api}{law_id}"
        web_url = canonicalize(f"https://laws.e-gov.go.jp/law/{law_id}")
        resp, r_diag = http_get_smart(
            session,
            api_url,
            use_cffi=False,
            verify_ssl=verify_ssl,
            referer="https://laws.e-gov.go.jp/",
            transient_budget=budget,
        )
        if diag["entry_http_status"] is None or r_diag["http_status"] == 200:
            diag["entry_http_status"] = r_diag["http_status"]

        if r_diag["should_circuit_break"]:
            print(f"    [熔斷停止｜零重試] e-Gov API ({law_id}) 觸發 {r_diag['reason']}。", flush=True)
            diag["circuit_broken"] = True
            diag["diagnosis"] = r_diag["category"]
            diag["diagnosis_reason"] = r_diag["reason"]
            diag["entry_errors"].append(
                {
                    "url": api_url,
                    "http_status": r_diag["http_status"],
                    "error_type": r_diag["error_type"],
                    "reason": r_diag["reason"],
                }
            )
            failures.append(api_url)
            break

        if r_diag["category"] != "ok" or resp is None:
            print(f"    [警告] e-Gov API ({law_id}) 讀取失敗：{r_diag['reason']}", flush=True)
            diag["page_errors"].append(
                {
                    "url": api_url,
                    "http_status": r_diag["http_status"],
                    "error_type": r_diag["error_type"],
                    "reason": r_diag["reason"],
                }
            )
            failures.append(api_url)
            continue

        try:
            payload = resp.json()
        except Exception as exc:
            print(f"    [警告] e-Gov API ({law_id}) JSON 解析失敗：{exc}", flush=True)
            diag["page_errors"].append(
                {
                    "url": api_url,
                    "http_status": r_diag["http_status"],
                    "error_type": "parse_error",
                    "reason": f"e-Gov JSON 解析失敗（{type(exc).__name__}）",
                }
            )
            failures.append(api_url)
            continue

        law_info = payload.get("law_info") if isinstance(payload, dict) else {}
        revs = payload.get("revisions") if isinstance(payload, dict) else []
        if not isinstance(revs, list) or not revs:
            failures.append(api_url)
            continue

        latest = revs[0] if isinstance(revs[0], dict) else {}
        law_num = normalize_text(str((law_info or {}).get("law_num") or ""))
        law_title = normalize_text(str(latest.get("law_title") or law_id))
        abbrev = normalize_text(str(latest.get("abbrev") or ""))
        rev_id = str(latest.get("law_revision_id") or "").strip()
        amend_num = normalize_text(str(latest.get("amendment_law_num") or ""))
        amend_title = normalize_text(str(latest.get("amendment_law_title") or ""))
        prom_date = extract_iso_date(str(latest.get("amendment_promulgate_date") or ""))
        enf_date = extract_iso_date(str(latest.get("amendment_enforcement_date") or latest.get("amendment_scheduled_enforcement_date") or ""))
        rev_status = str(latest.get("current_revision_status") or "").strip()

        rev_lines: list[str] = []
        for rv in revs[:5]:
            if not isinstance(rv, dict):
                continue
            r_id = str(rv.get("law_revision_id") or "").strip()
            r_prom = extract_iso_date(str(rv.get("amendment_promulgate_date") or ""))
            r_enf = extract_iso_date(str(rv.get("amendment_enforcement_date") or rv.get("amendment_scheduled_enforcement_date") or ""))
            r_num = normalize_text(str(rv.get("amendment_law_num") or ""))
            r_ttl = normalize_text(str(rv.get("amendment_law_title") or ""))
            r_st = str(rv.get("current_revision_status") or "").strip()
            rev_lines.append(
                f"{r_id} | 公布: {r_prom or '-'} | 施行: {r_enf or '-'} | 狀態: {r_st or '-'} | {r_num} {r_ttl}".strip()
            )

        display_title = f"{law_title}（{abbrev}）" if abbrev and abbrev not in law_title else law_title
        header_lines = [
            f"Japan e-Gov Official Law API v2: {display_title}",
            f"Law ID: {law_id} | Law Number: {law_num}",
            f"Latest Revision ID: {rev_id} | Status: {rev_status}",
            f"Latest Amendment: {amend_num} {amend_title}".strip(),
            f"Promulgation Date: {prom_date or 'N/A'} | Enforcement Date: {enf_date or 'N/A'}",
            f"Total Revisions Recorded: {len(revs)}",
            "Recent Revisions:",
        ]
        structured_text = "\n".join(header_lines + rev_lines)
        flat_text = normalize_text(" | ".join(header_lines + rev_lines))
        hash_payload = f"{law_id}|{rev_id}|{prom_date}|{enf_date}|{amend_num}|{amend_title}|{len(revs)}"
        pub_date = prom_date or enf_date

        pages[web_url] = {
            "source": name,
            "url": web_url,
            "title": display_title,
            "content_hash": make_content_hash(hash_payload, []),
            "cached_text": structured_text[:CACHED_TEXT_MAX_CHARS],
            "attachments": [],
            "page_updated": pub_date,
            "law_revision_id": rev_id,
            "last_checked": checked_at,
        }
        page_texts[web_url] = flat_text[:3000]
        print(
            f"    [{law_id}] HTTP 200｜{display_title}｜最新公布：{prom_date or '-'}｜施行：{enf_date or '-'}｜{amend_num}",
            flush=True,
        )

    diag["observed_count"] = len(pages)
    return pages, page_texts, failures, diag


def crawl_via_api(
    source: dict,
    prev_validators: dict | None = None,
    prev_success_cnt: int = 0,
) -> tuple[dict[str, dict], dict[str, str], list[str], dict]:
    """官方公開 API 監測模式（支援美國聯邦公報 Federal Register、美國 GovInfo、歐盟 EUR-Lex Cellar、ECHA Chem 與日本 e-Gov 法令 API v2）。"""
    api_type = str(source.get("api_type", "federal_register")).lower()
    if api_type == "eurlex_cellar":
        return _crawl_eurlex_cellar(source)
    if api_type == "govinfo_billstatus":
        return _crawl_govinfo_billstatus(
            source, prev_validators=prev_validators, prev_success_cnt=prev_success_cnt
        )
    if api_type == "echa_chem":
        return _crawl_echa_chem(
            source, prev_validators=prev_validators, prev_success_cnt=prev_success_cnt
        )
    if api_type == "japan_egov_laws":
        return _crawl_japan_egov_laws(
            source, prev_validators=prev_validators, prev_success_cnt=prev_success_cnt
        )

    name = source["name"]
    api_url = str(source.get("api_url") or source.get("start_url") or "")
    max_pages = int(source.get("max_pages", 15))
    use_cffi = bool(source.get("use_cffi", False))
    verify_ssl = bool(source.get("verify_ssl", True))

    session = make_session()
    session.headers["Accept"] = "application/json, text/plain, */*"
    budget = [TRANSIENT_SOURCE_BUDGET]
    diag: dict = {
        "entry_http_status": None,
        "entry_errors": [],
        "page_errors": [],
        "fetch_channel": "official_api",
        "circuit_broken": False,
        "diagnosis": "",
        "diagnosis_reason": "",
    }
    pages: dict[str, dict] = {}
    page_texts: dict[str, str] = {}
    failures: list[str] = []

    print(f"\n>>> [官方 API 模式] 開始查詢【{name}】({api_url[:110]}...)", flush=True)
    resp, r_diag = http_get_smart(
        session,
        api_url,
        use_cffi=use_cffi,
        verify_ssl=verify_ssl,
        transient_budget=budget,
    )
    diag["entry_http_status"] = r_diag["http_status"]
    if r_diag["should_circuit_break"]:
        diag["circuit_broken"] = True
        diag["diagnosis"] = r_diag["category"]
        diag["diagnosis_reason"] = r_diag["reason"]
        diag["entry_errors"].append(
            {
                "url": api_url,
                "http_status": r_diag["http_status"],
                "error_type": r_diag["error_type"],
                "reason": r_diag["reason"],
            }
        )
        failures.append(api_url)
        diag["observed_count"] = 0
        return pages, page_texts, failures, diag
    if r_diag["category"] != "ok" or resp is None:
        print(f"    [警告] API 讀取失敗：{r_diag['reason']}", flush=True)
        diag["entry_errors"].append(
            {
                "url": api_url,
                "http_status": r_diag["http_status"],
                "error_type": r_diag["error_type"],
                "reason": r_diag["reason"],
            }
        )
        failures.append(api_url)
        diag["observed_count"] = 0
        return pages, page_texts, failures, diag
    try:
        payload = resp.json()
    except Exception as exc:
        print(f"    [警告] API JSON 解析失敗：{exc}", flush=True)
        diag["entry_errors"].append(
            {
                "url": api_url,
                "http_status": r_diag["http_status"],
                "error_type": "parse_error",
                "reason": f"API JSON 解析失敗（{type(exc).__name__}）",
            }
        )
        failures.append(api_url)
        diag["observed_count"] = 0
        return pages, page_texts, failures, diag

    checked_at = now_taipei().isoformat(timespec="seconds")
    if api_type == "federal_register":
        results = payload.get("results") if isinstance(payload, dict) else []
        if not isinstance(results, list):
            results = []
        if max_pages > 0:
            results = results[:max_pages]
        print(f"    API 回傳 EPA 化學物質法規文件共 {len(results)} 筆", flush=True)
        for doc in results:
            if not isinstance(doc, dict):
                continue
            html_url = str(doc.get("html_url") or "").strip()
            if not html_url:
                continue
            url = canonicalize(html_url)
            title = normalize_text(str(doc.get("title") or "（無標題）"))
            doc_type = str(doc.get("type") or "").strip()
            pub_date = extract_iso_date(str(doc.get("publication_date") or ""))
            doc_num = str(doc.get("document_number") or "").strip()
            citation = str(doc.get("citation") or "").strip()
            action_txt = normalize_text(str(doc.get("action") or ""))
            dates_txt = normalize_text(str(doc.get("dates") or ""))
            abstract_txt = normalize_text(str(doc.get("abstract") or ""))
            dockets = ", ".join(str(d) for d in (doc.get("docket_ids") or []) if d)
            agencies = ", ".join(
                str(a.get("name") or "")
                for a in (doc.get("agencies") or [])
                if isinstance(a, dict) and a.get("name")
            )
            attachments: list[str] = []
            pdf_url = str(doc.get("pdf_url") or "").strip()
            if pdf_url:
                attachments.append(canonicalize(pdf_url))

            body_parts = [
                f"Document Type: {doc_type}" if doc_type else "",
                f"Document Number: {doc_num}" if doc_num else "",
                f"Publication Date: {pub_date}" if pub_date else "",
                f"Agencies: {agencies}" if agencies else "",
                f"Action: {action_txt}" if action_txt else "",
                f"Dates: {dates_txt}" if dates_txt else "",
                f"Docket IDs: {dockets}" if dockets else "",
                f"Citation: {citation}" if citation else "",
                f"Title: {title}",
                f"Abstract: {abstract_txt}" if abstract_txt else "",
            ]
            text = normalize_text(" | ".join(p for p in body_parts if p))
            structured_text = "\n".join(p for p in body_parts if p)
            pages[url] = {
                "source": name,
                "url": url,
                "title": title,
                "content_hash": make_content_hash(text, attachments),
                "cached_text": structured_text[:CACHED_TEXT_MAX_CHARS],
                "attachments": attachments,
                "page_updated": pub_date,
                "last_checked": checked_at,
            }
            page_texts[url] = text[:3000]

    diag["observed_count"] = len(pages)
    return pages, page_texts, failures, diag


def crawl_via_fixed_pages(
    source: dict,
    old_state: dict | None = None,
    prev_validators: dict | None = None,
    prev_success_cnt: int = 0,
) -> tuple[dict[str, dict], dict[str, str], list[str], dict]:
    """指定官方專區／條文頁巡查模式：支援 ETag / If-Modified-Since (HTTP 304) 條件式請求、防爬蟲熔斷與精確病因診斷。"""
    name = source["name"]
    raw_urls = list(source.get("page_urls") or [])
    if not raw_urls and source.get("start_url"):
        raw_urls = [source["start_url"]]
    discover_from = {canonicalize(u) for u in (source.get("discover_from_urls") or [])}
    discover_regex_raw = str(source.get("discover_href_regex") or "").strip()
    discover_re = re.compile(discover_regex_raw, re.IGNORECASE) if discover_regex_raw else None

    allowed_host = source["allowed_host"]
    allowed_prefixes = source.get("allowed_prefixes") or []
    max_pages = int(source.get("max_pages", len(raw_urls) or 10))
    use_cffi = bool(source.get("use_cffi", False))
    verify_ssl = bool(source.get("verify_ssl", True))
    old_state = old_state or {}

    session = make_session()
    budget = [TRANSIENT_SOURCE_BUDGET]
    queue: deque[str] = deque()
    seen: set[str] = set()
    for u in raw_urls:
        cu = canonicalize(u)
        if cu not in seen:
            seen.add(cu)
            queue.append(cu)

    pages: dict[str, dict] = {}
    page_texts: dict[str, str] = {}
    failures: list[str] = []
    diag: dict = {
        "entry_http_status": None,
        "entry_errors": [],
        "page_errors": [],
        "fetch_channel": "direct_html",
        "not_modified_entry": False,
        "not_modified_pages": 0,
        "entry_validators": dict(prev_validators or {}),
        "circuit_broken": False,
        "diagnosis": "",
        "diagnosis_reason": "",
    }
    attempted = 0

    print(
        f"\n>>> [專區定點模式] 開始巡查【{name}】（初始 {len(queue)} 頁｜上限 {max_pages} 頁）",
        flush=True,
    )

    while queue and (max_pages <= 0 or attempted < max_pages):
        url = queue.popleft()
        is_entry = attempted == 0
        if attempted:
            polite_sleep()
        attempted += 1
        print(f"  [{attempted}/{max_pages or len(queue) + attempted}] {unquote(url)}", flush=True)

        prev_pg = old_state.get(url) if isinstance(old_state.get(url), dict) else {}
        resp, r_diag = http_get_smart(
            session,
            url,
            use_cffi=use_cffi,
            verify_ssl=verify_ssl,
            referer=None if is_entry else raw_urls[0],
            etag=str(prev_pg.get("etag") or ""),
            last_modified=str(prev_pg.get("last_modified") or ""),
            transient_budget=budget,
        )
        if is_entry and r_diag["http_status"] is not None:
            diag["entry_http_status"] = r_diag["http_status"]

        if r_diag["category"] == "not_modified":
            diag["not_modified_pages"] += 1
            if prev_pg:
                updated_pg = dict(prev_pg)
                updated_pg["last_checked"] = now_taipei().isoformat(timespec="seconds")
                pages[url] = updated_pg
            print("    [HTTP 304] 頁面無異動，結束單頁下載（綠燈）。", flush=True)
            continue

        if r_diag["should_circuit_break"]:
            print(f"    [熔斷停止｜零重試] {r_diag['reason']}，立即停止此機構巡查。", flush=True)
            diag["circuit_broken"] = True
            diag["diagnosis"] = r_diag["category"]
            diag["diagnosis_reason"] = r_diag["reason"]
            err_item = {
                "url": url,
                "http_status": r_diag["http_status"],
                "error_type": r_diag["error_type"],
                "reason": r_diag["reason"],
            }
            if is_entry:
                diag["entry_errors"].append(err_item)
            else:
                diag["page_errors"].append(err_item)
            failures.append(url)
            break

        if r_diag["category"] != "ok" or resp is None:
            print(f"    [警告] 連線失敗：{r_diag['reason']}", flush=True)
            err_item = {
                "url": url,
                "http_status": r_diag["http_status"],
                "error_type": r_diag["error_type"],
                "reason": r_diag["reason"],
            }
            if is_entry:
                diag["entry_errors"].append(err_item)
            else:
                diag["page_errors"].append(err_item)
            failures.append(url)
            continue

        if "html" not in resp.headers.get("Content-Type", "").lower():
            continue
        html_text = decode_response_text(resp)

        # 若指定從此頁探索最新子公告連結（例如 MHLW 化審法／安衛法最新公告）
        if discover_re and url in discover_from:
            soup_disc = BeautifulSoup(html_text, "html.parser")
            disc_container = soup_disc.select_one("main, .l-contentMain, #contents, article") or soup_disc
            for a in disc_container.find_all("a", href=True):
                abs_u = urljoin(resp.url, (a.get("href") or "").strip())
                parsed_abs = urlparse(abs_u)
                if not same_host(parsed_abs.hostname, allowed_host):
                    continue
                if discover_re.search(parsed_abs.path or ""):
                    cand = canonicalize(abs_u)
                    if cand not in seen:
                        seen.add(cand)
                        queue.append(cand)

        title, text, attachments, _, html_date, structured_text = parse_document(
            html_text, resp.url, allowed_host, allowed_prefixes
        )

        # 針對韓國國家法令情報中心（law.go.kr）特別擷取修訂號與施行／公布日期
        parsed_host = (urlparse(resp.url).hostname or "").lower()
        if "law.go.kr" in parsed_host:
            m_rev = re.search(r"\[시행[^\]]+\]\s*\[[^\]]+\]", text)
            if m_rev:
                rev_header = m_rev.group(0)
                dates_in_rev = re.findall(r"(20\d{2})\.\s*(\d{1,2})\.\s*(\d{1,2})\.?", rev_header)
                if dates_in_rev:
                    y, mo, d = dates_in_rev[-1]
                    html_date = f"{int(y):04d}-{int(mo):02d}-{int(d):02d}"
                text = normalize_text(f"{title} {rev_header} {text}")
                structured_text = f"{title}\n{rev_header}\n{structured_text}".strip()
        elif "chem-info.nite.go.jp" in parsed_host and "cmpinflst" in (urlparse(resp.url).path or "").lower():
            qmap = dict(parse_qsl(urlparse(resp.url).query))
            sc_code = qmap.get("slScNm", "")
            cat_code = qmap.get("ltCatFl", "")
            nite_label_map = {
                ("RJ_01_001", ""): "NITE-CHRIP 化審法 第一種特定化學物質清單",
                ("RJ_01_002", ""): "NITE-CHRIP 化審法 第二種特定化學物質清單",
                ("RJ_01_010", ""): "NITE-CHRIP 化審法 監視化學物質清單",
                ("RJ_01_020", ""): "NITE-CHRIP 化審法 優先評估化學物質（PACSs）清單",
                ("RJ_03_001", "4"): "NITE-CHRIP 毒劇法 毒物清單",
                ("RJ_03_001", "5"): "NITE-CHRIP 毒劇法 特定毒物清單",
                ("RJ_03_001", "6"): "NITE-CHRIP 毒劇法 劇物清單",
            }
            nite_label = nite_label_map.get((sc_code, cat_code))
            if nite_label:
                m_tot = re.search(r"\b1\s*-\s*\d+\s*/\s*(\d[\d,]*)", text)
                cnt_hint = f"（共 {m_tot.group(1)} 項）" if m_tot else ""
                title = f"{nite_label}{cnt_hint}"
                structured_text = f"{title}\n{structured_text}".strip()
        elif not html_date:
            html_date = extract_iso_date(text[:600])

        if len(text) < 40:
            print("    [跳過] 頁面正文過短，略過記錄。", flush=True)
            failures.append(url)
            continue

        final_url = canonicalize(resp.url)
        vals = _extract_validators(resp)
        pages[final_url] = {
            "source": name,
            "url": final_url,
            "title": title or unquote(final_url),
            "content_hash": make_content_hash(text, attachments),
            "cached_text": structured_text[:CACHED_TEXT_MAX_CHARS],
            "attachments": attachments,
            "page_updated": html_date,
            "last_checked": now_taipei().isoformat(timespec="seconds"),
            **vals,
        }
        page_texts[final_url] = text[:3000]

    diag["observed_count"] = len(pages)
    return pages, page_texts, failures, diag


def detect_changes(
    old_state: dict,
    pages: dict[str, dict],
    page_texts: dict[str, str],
) -> list[dict]:
    old_state_by_norm: dict[str, dict] = {}
    for old_u, old_info in old_state.items():
        if isinstance(old_info, dict):
            norm_old = normalize_url_for_dedup(old_u)
            if norm_old and norm_old not in old_state_by_norm:
                old_state_by_norm[norm_old] = old_info

    changes: list[dict] = []
    seen_norm_urls: set[str] = set()
    for url, page in pages.items():
        if page.get("baseline_only"):
            continue
        source_name = page.get("source", "未知來源")
        title = page["title"] or "（無標題）"
        if is_static_nav_page(url, title):
            continue
        norm_u = normalize_url_for_dedup(url)
        if norm_u in seen_norm_urls:
            continue
        seen_norm_urls.add(norm_u)

        previous = old_state.get(url)
        if not isinstance(previous, dict):
            previous = old_state_by_norm.get(norm_u)
        change_types: list[str] = []
        is_existing_page = isinstance(previous, dict)

        if not is_existing_page:
            change_types.append("新增頁面")
            old_attachments: set[str] = set()
        else:
            old_attachments = set(previous.get("attachments") or [])
            if previous.get("content_hash") != page["content_hash"]:
                change_types.append("內容更新")

        new_atts = [att for att in page["attachments"] if att not in old_attachments]
        if new_atts:
            change_types.append(f"新增附件({len(new_atts)})")

        if not change_types:
            continue

        is_content_update = is_existing_page and ("內容更新" in change_types)
        prev_cached_text = str(previous.get("cached_text") or "") if is_existing_page else ""
        cur_cached_text = str(page.get("cached_text") or page_texts.get(url, "") or "")
        prev_page_updated = str(previous.get("page_updated") or "") if is_existing_page else ""

        has_diff = False
        diff_text = ""
        if is_content_update and prev_cached_text:
            diff_res = compute_text_diff(prev_cached_text, cur_cached_text)
            if not diff_res["has_change"] and not new_atts:
                print(
                    f"    [Diff 過濾] ({source_name}) {title[:60]}：前後快取純文字完全一致（僅版面/屬性微調），略過 AI 判讀。",
                    flush=True,
                )
                continue
            if diff_res["is_trivial_meta_only"] and not new_atts:
                print(
                    f"    [Diff 過濾] ({source_name}) {title[:60]}：僅偵測到網頁修改日期/瀏覽次數等非實質微調，略過 AI 判讀。",
                    flush=True,
                )
                continue
            has_diff = True
            diff_text = diff_res["diff_text"]

        changes.append(
            {
                "source": source_name,
                "url": url,
                "title": title,
                "change_types": "、".join(change_types),
                "new_attachments": new_atts,
                "known_date": page.get("page_updated", ""),
                "known_effective_date": page.get("effective_date", ""),
                "prev_page_updated": prev_page_updated,
                "is_content_update": is_content_update,
                "has_diff": has_diff,
                "diff_text": diff_text,
                "text": page_texts.get(url, ""),
            }
        )
    return changes


# ==============================================================================
# 第二階段：臺灣《毒管法》兩層式國內落差比對引擎（Layer 1 確定性比對 ＋ Layer 2 條文語意對照）
# ==============================================================================
CAS_EXTRACT_RE = re.compile(r"(?<!\d)(\d{2,7}-\d{2}-\d)(?!\d)")
_TW_BASELINE_MEM_CACHE: dict | None = None

TW_GAP_STATUS_LABELS: dict[str, str] = {
    "CONVENTION_ADOPTED": "核心公約決議・優先評估",
    "US_EU_LISTED_REVIEW": "美歐已管動態・用途限值覆核",
    "OTHER_REGULATIONS_WATCH": "各國與美歐新增管制・情報備查",
    "CONVENTION_DELIBERATION": "公約審議中／程序動態",
}

REGULATORY_MODE_GUIDE: dict[str, str] = {
    "FULL_BAN_RDE_ONLY": "原則全面禁止商業運作（僅允許研究、試驗、教育）",
    "POSITIVE_LIST_STRICT": "第一至三類毒化物正面表列（附表三未列之用途依法不得使用）",
    "CLASS4_DECLARED_ONLY": "第四類毒化物（未納入附表二／三用途禁用，僅申報／追蹤管理）",
    "CONCERN_USE_RESTRICTED": "關注化學物質且具明文用途禁令（依附註禁止特定用途）",
    "CONCERN_TRACKED_NO_USE_BAN": "關注化學物質（運作追蹤管理，無明文用途禁令）",
}


def validate_cas(cas: str) -> bool:
    """標準 CAS Registry Number 格式與 Checksum 校驗演算法，防範 AI 幻覺號碼。"""
    s = str(cas or "").strip()
    if not s or not re.fullmatch(r"\d{2,7}-\d{2}-\d", s):
        return False
    digits = s.replace("-", "")
    check_digit = int(digits[-1])
    body = digits[:-1]
    checksum = sum(int(d) * (idx + 1) for idx, d in enumerate(reversed(body)))
    return (checksum % 10) == check_digit


def sanitize_cas_list(raw_cas_list, fallback_text: str = "") -> list[str]:
    """清理並以標準 Checksum 校驗 CAS No. 清單，同時補抓明確寫在標題／摘要中的合法 CAS。"""
    candidates: list[str] = []
    if isinstance(raw_cas_list, str):
        candidates.extend(CAS_EXTRACT_RE.findall(raw_cas_list))
    elif isinstance(raw_cas_list, (list, tuple, set)):
        for entry in raw_cas_list:
            if not entry:
                continue
            s = str(entry).strip()
            if validate_cas(s):
                candidates.append(s)
            else:
                candidates.extend(CAS_EXTRACT_RE.findall(s))
    if fallback_text:
        candidates.extend(CAS_EXTRACT_RE.findall(str(fallback_text)))

    valid: list[str] = []
    seen: set[str] = set()
    for c in candidates:
        c_clean = c.strip()
        if validate_cas(c_clean) and c_clean not in seen:
            valid.append(c_clean)
            seen.add(c_clean)
    return valid


def load_tw_baseline(path: Path = TW_BASELINE_PATH, force_reload: bool = False) -> dict:
    """載入離線靜態基準庫 tw_baseline.json（附記憶體快取，缺檔時安全降級回傳空字典）。"""
    global _TW_BASELINE_MEM_CACHE
    if not force_reload and _TW_BASELINE_MEM_CACHE is not None and path == TW_BASELINE_PATH:
        return _TW_BASELINE_MEM_CACHE
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        if path == TW_BASELINE_PATH:
            _TW_BASELINE_MEM_CACHE = data
        return data
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[警告] 無法讀取 {path}：{exc}", flush=True)
        return {}


def make_record_gap_key(url: str, page_updated: str = "", title: str = "") -> str:
    """為歸檔紀錄產生穩定的 Phase 2 快取索引鍵（支援同一網址跨日多筆歸檔）。"""
    norm_u = normalize_url_for_dedup(str(url or "").strip())
    upd = str(page_updated or "").strip()
    if upd == "未標註":
        upd = ""
    title_sig = normalize_text(str(title or "")).lower()[:80]
    return f"{norm_u}|{upd}|{title_sig}"


def load_tw_gap_cache(path: Path = TW_GAP_CACHE_PATH) -> dict:
    if not path.exists():
        return {"schema_version": "2.0", "updated_at": "", "records": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("records"), dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"schema_version": "2.0", "updated_at": "", "records": {}}


def save_tw_gap_cache(path: Path, cache: dict) -> None:
    cache["updated_at"] = now_taipei().isoformat(timespec="seconds")
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def sanitize_chemical_groups(raw_groups, tw_baseline: dict) -> list[str]:
    valid_groups = set((tw_baseline.get("group_index") or {}).keys())
    if not raw_groups:
        return []
    items = [raw_groups] if isinstance(raw_groups, str) else list(raw_groups) if isinstance(raw_groups, (list, tuple, set)) else []
    cleaned: list[str] = []
    seen: set[str] = set()
    for g in items:
        s = normalize_text(str(g or ""))
        if not s:
            continue
        if valid_groups and s not in valid_groups:
            continue
        if s not in seen:
            cleaned.append(s)
            seen.add(s)
    return cleaned


def sanitize_use_tags(raw_tags, tw_baseline: dict) -> list[str]:
    valid_codes = {
        str(u.get("code", "")).strip()
        for u in (tw_baseline.get("use_taxonomy") or [])
        if isinstance(u, dict) and u.get("code")
    }
    if not raw_tags:
        return []
    items = [raw_tags] if isinstance(raw_tags, str) else list(raw_tags) if isinstance(raw_tags, (list, tuple, set)) else []
    cleaned: list[str] = []
    seen: set[str] = set()
    for t in items:
        s = str(t or "").strip().upper()
        if not s:
            continue
        if valid_codes and s not in valid_codes:
            continue
        if s not in seen:
            cleaned.append(s)
            seen.add(s)
    return cleaned


def sanitize_str_list(raw_val, max_items: int = 12) -> list[str]:
    if not raw_val:
        return []
    if isinstance(raw_val, str):
        parts = [normalize_text(p) for p in re.split(r"[\n;；]+", raw_val) if normalize_text(p)]
    elif isinstance(raw_val, (list, tuple, set)):
        parts = [normalize_text(str(p)) for p in raw_val if normalize_text(str(p or ""))]
    else:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for p in parts:
        if p not in seen:
            out.append(p)
            seen.add(p)
        if len(out) >= max_items:
            break
    return out


def sanitize_intl_limits(raw_val) -> str | None:
    if raw_val is None:
        return None
    s = normalize_text(str(raw_val))
    if not s or s.lower() in ("null", "none", "n/a", "無", "未提及", "未載明"):
        return None
    return s


def build_phase2_prompt_guide(tw_baseline: dict) -> str:
    """依 tw_baseline.json 動態組裝受控詞表說明，供 Layer 1 AI 結構化擷取使用。"""
    groups = list((tw_baseline.get("group_index") or {}).keys())
    group_line = "、".join(groups) if groups else (
        "PFAS、雙酚類、鄰苯二甲酸酯、氯化石蠟、溴化阻燃劑、重金屬及其化合物、防污漆與殺生物劑"
    )
    tax_lines = []
    for u in (tw_baseline.get("use_taxonomy") or []):
        if isinstance(u, dict) and u.get("code"):
            tax_lines.append(f"  - `{u['code']}`：{u.get('zh_label', '')}（{u.get('en_label', '')}）")
    tax_block = "\n".join(tax_lines) if tax_lines else "  - （無受控用途表）"
    return (
        f"- 可選化學家族標籤 `chemical_group`（僅限從下列受控清單擇一或複選，無對應則回傳 `[]`）：\n"
        f"  {group_line}\n"
        f"- 可選國際用途代碼 `intl_use_tags`（僅限從下列 14 大類代碼擇一或複選，無對應則回傳 `[]`）：\n"
        f"{tax_block}"
    )


def evaluate_tw_gap(item: dict, tw_baseline: dict, record_meta: dict | None = None) -> dict:
    """第一層 100% 確定性國內落差比對引擎（不呼叫 LLM）。

    查詢 tw_baseline.json 的 cas_index、group_index、use_taxonomy 與 inter_ministerial_catalog，
    並依四分類互斥優先序產出標準化 tw_gap_assessment 物件：
      - CONVENTION_ADOPTED（🔴 核心公約決議・優先評估）
      - US_EU_LISTED_REVIEW（🟡 美歐已管動態・用途限值覆核）
      - CONVENTION_DELIBERATION（🔵 公約審議中／程序動態）
      - OTHER_REGULATIONS_WATCH（⚪ 各國與美歐新增管制・情報備查）
    """
    from build_pages import classify_tw_gap_status

    meta = record_meta if isinstance(record_meta, dict) else {}
    baseline = tw_baseline if isinstance(tw_baseline, dict) else {}
    cas_index: dict[str, list[str]] = baseline.get("cas_index") or {}
    group_index: dict[str, list[str]] = baseline.get("group_index") or {}
    im_catalog: dict[str, dict] = baseline.get("inter_ministerial_catalog") or {}
    tax_map: dict[str, dict] = {
        str(u.get("code", "")).strip(): u
        for u in (baseline.get("use_taxonomy") or [])
        if isinstance(u, dict) and u.get("code")
    }
    subs_by_id: dict[str, dict] = {
        str(s.get("id", "")).strip(): s
        for s in (baseline.get("substances") or [])
        if isinstance(s, dict) and s.get("id")
    }

    mentioned_cas = sanitize_cas_list(item.get("mentioned_cas") or [])
    chemical_group = sanitize_chemical_groups(item.get("chemical_group") or [], baseline)
    intl_use_tags = sanitize_use_tags(item.get("intl_use_tags") or [], baseline)

    matched_cas: list[str] = []
    unmatched_cas: list[str] = []
    tw_matched_ids: list[str] = []
    seen_ids: set[str] = set()
    id_to_matched_cas: dict[str, list[str]] = {}

    for cas in mentioned_cas:
        hit_ids = cas_index.get(cas) or []
        if hit_ids:
            matched_cas.append(cas)
            for sid in hit_ids:
                id_to_matched_cas.setdefault(sid, [])
                if cas not in id_to_matched_cas[sid]:
                    id_to_matched_cas[sid].append(cas)
                if sid not in seen_ids:
                    tw_matched_ids.append(sid)
                    seen_ids.add(sid)
        else:
            unmatched_cas.append(cas)

    tw_matched_substances: list[dict] = []
    for sid in tw_matched_ids:
        sub = subs_by_id.get(sid)
        if not sub:
            continue
        tw_matched_substances.append(
            {
                "id": sid,
                "category": sub.get("category", ""),
                "listed_no": sub.get("listed_no", ""),
                "series_no": sub.get("series_no", ""),
                "chinese_name": sub.get("chinese_name", ""),
                "english_name": sub.get("english_name", ""),
                "regulatory_tier": sub.get("regulatory_tier", ""),
                "control_conc": sub.get("control_conc", ""),
                "regulatory_mode": sub.get("regulatory_mode", ""),
                "matched_cas": id_to_matched_cas.get(sid, []),
            }
        )

    # 群組覆蓋摘要：針對命中的化學家族帶出臺灣目前已列管之物質摘要（特別供 ⚪ 群組案與 🔴 評估參照）
    group_tw_coverage: list[dict] = []
    for grp in chemical_group:
        grp_ids = group_index.get(grp) or []
        grp_subs: list[dict] = []
        for sid in grp_ids:
            sub = subs_by_id.get(sid)
            if not sub:
                continue
            grp_subs.append(
                {
                    "id": sid,
                    "chinese_name": sub.get("chinese_name", ""),
                    "english_name": sub.get("english_name", ""),
                    "regulatory_tier": sub.get("regulatory_tier", ""),
                    "control_conc": sub.get("control_conc", ""),
                    "regulatory_mode": sub.get("regulatory_mode", ""),
                    "cas_count": len(sub.get("cas_list") or []),
                }
            )
        group_tw_coverage.append(
            {
                "group": grp,
                "total_count": len(grp_subs),
                "substances": grp_subs,
            }
        )

    # 跨部會覆核提示自動掛載：合併 intl_use_tags 對應機關 ＋ 命中物質之 inter_ministerial_alerts
    im_codes: list[str] = []
    seen_im: set[str] = set()

    def _add_im(code: str) -> None:
        c = str(code or "").strip()
        if c and c in im_catalog and c not in seen_im:
            im_codes.append(c)
            seen_im.add(c)

    for tag in intl_use_tags:
        tax = tax_map.get(tag)
        if tax:
            for code in (tax.get("inter_ministerial") or []):
                _add_im(code)

    for sid in tw_matched_ids:
        sub = subs_by_id.get(sid)
        if sub:
            for code in (sub.get("inter_ministerial_alerts") or []):
                _add_im(code)

    inter_ministerial_alerts: list[dict] = [
        {
            "code": code,
            "agency": str(im_catalog[code].get("agency", "")),
            "scope": str(im_catalog[code].get("scope", "")),
        }
        for code in im_codes
    ]

    status, match_basis = classify_tw_gap_status(
        source=str(meta.get("source") or item.get("source") or ""),
        title=str(meta.get("title") or item.get("title") or ""),
        summary=str(meta.get("summary") or item.get("summary") or ""),
        sub_category=str(meta.get("sub_category") or item.get("sub_category") or ""),
        region=str(meta.get("region") or item.get("region") or ""),
        mentioned_cas=mentioned_cas,
        tw_matched_ids=tw_matched_ids,
        group_tw_coverage=group_tw_coverage,
    )
    is_group_case = (len(mentioned_cas) == 0) or (bool(chemical_group) and len(matched_cas) == 0)

    return {
        "status": status,
        "status_label": TW_GAP_STATUS_LABELS[status],
        "is_group_case": is_group_case,
        "match_basis": match_basis,
        "matched_cas": matched_cas,
        "unmatched_cas": unmatched_cas,
        "tw_matched_ids": tw_matched_ids,
        "tw_matched_substances": tw_matched_substances,
        "group_tw_coverage": group_tw_coverage,
        "inter_ministerial_alerts": inter_ministerial_alerts,
    }


def extract_phase2_fields_with_gemini(
    client: genai.Client,
    record_info: dict,
    tw_baseline: dict,
) -> dict:
    """針對既有歸檔動態執行第二階段第一層結構化欄位擷取（供 backfill_phase2_gaps.py 呼叫）。"""
    guide = build_phase2_prompt_guide(tw_baseline)
    title = str(record_info.get("title") or "").strip()
    source = str(record_info.get("source") or "").strip()
    summary = str(record_info.get("summary") or "").strip()
    url = str(record_info.get("url") or "").strip()
    eff_date = str(record_info.get("effective_date") or "").strip()
    cached_text = str(record_info.get("cached_text") or "").strip()[:2500]
    text_block = f"\n【原文純文字節錄】：\n{cached_text}" if cached_text else ""

    prompt = f"""你是臺灣環境部化學物質管理署《毒性及關注化學物質管理法》國際法規比對分析師。
請針對下列國際化學品法規動態，精準擷取供臺灣國內落差快篩所需之 5 個結構化欄位（嚴禁使用私人企業產品清查或供應鏈合規模板語氣）：

【來源機構】：{source}
【動態標題】：{title}
【動態網址】：{url}
【法規預計生效日】：{eff_date or '未標註'}
【中文摘要】：{summary}{text_block}

{guide}

【嚴格擷取規則】：
1. `mentioned_cas`（字串陣列）：
   - 優先擷取標題、摘要或原文節錄中明確出現之 CAS No.（格式如 `"80-05-7"`）。
   - 若該動態明確針對特定單一化學物質（例如二氯甲烷、三氯乙烯、四氯乙烯、四氯化碳、PFOS、PFOA、PFHxS、PFNS、PFDS、雙酚A、汞等），且你能以 100% 把握確認其唯一標準 CAS No.，可填入（系統會執行標準 CAS Checksum 校驗並自動剔除無效號碼）。
   - 若該動態屬泛稱家族、總覽報告、多物質未具名清單或程序會議通知（例如泛稱 PFAS 限制案、POPs 修訂總覽、CLP 4,822 筆清單更新），**嚴禁猜測或編造 CAS**，請回傳空陣列 `[]` 並於 `chemical_group` 標註對應家族。
2. `chemical_group`（字串陣列）：僅能使用上方「可選化學家族標籤」中的精確中文名稱；若無明確對應則回傳 `[]`。
3. `intl_restricted_uses`（字串陣列）：以精簡條列摘要該國際動態所限制、禁用或評估之具體用途（採中英對照要點，例如 `"紋身與永久化妝墨水（Tattoo inks and permanent make-up）"`）；若屬一般程序／未提及具體用途則回傳 `[]`。
4. `intl_use_tags`（字串陣列）：僅能使用上方 14 大類 `USE_*` 精確代碼；若未涉及特定用途則回傳 `[]`。
5. `intl_limits`（字串或 `null`）：摘要國際規定之濃度限值、暴露限值（如 ECEL、ppm、ppb、wt%）或門檻；若無明確數值或限值條件則嚴格回傳 `null`。

請嚴格輸出 JSON 物件，僅包含 `mentioned_cas`、`chemical_group`、`intl_restricted_uses`、`intl_use_tags`、`intl_limits` 五個欄位。
"""
    for attempt in range(1, 4):
        try:
            response = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.1,
                ),
            )
            result = json.loads(response.text)
            if isinstance(result, list):
                result = result[0] if (result and isinstance(result[0], dict)) else {}
            if not isinstance(result, dict):
                result = {}
            fallback_blob = f"{title}\n{summary}"
            return {
                "mentioned_cas": sanitize_cas_list(result.get("mentioned_cas"), fallback_text=fallback_blob),
                "chemical_group": sanitize_chemical_groups(result.get("chemical_group"), tw_baseline),
                "intl_restricted_uses": sanitize_str_list(result.get("intl_restricted_uses"), max_items=10),
                "intl_use_tags": sanitize_use_tags(result.get("intl_use_tags"), tw_baseline),
                "intl_limits": sanitize_intl_limits(result.get("intl_limits")),
            }
        except Exception as exc:
            err_msg = str(exc)
            if attempt < 3 and ("503" in err_msg or "429" in err_msg or "UNAVAILABLE" in err_msg):
                wait_sec = 5 * attempt
                print(f"    [重試 {attempt}/3] Gemini 忙碌，{wait_sec} 秒後重試...", flush=True)
                time.sleep(wait_sec)
            else:
                raise


def analyze_use_gap_diff_with_gemini(
    client: genai.Client,
    record_info: dict,
    phase2_fields: dict,
    tw_gap_assessment: dict,
    tw_baseline: dict,
) -> dict | None:
    """第二層：針對命中臺灣列管物質之案件進行中英文雙語法條級語意比對（省額度設計）。"""
    matched_ids = list(tw_gap_assessment.get("tw_matched_ids") or [])
    if not matched_ids:
        return None

    subs_by_id = {
        str(s.get("id", "")).strip(): s
        for s in (tw_baseline.get("substances") or [])
        if isinstance(s, dict) and s.get("id")
    }
    selected_subs = [subs_by_id[sid] for sid in matched_ids if sid in subs_by_id][:6]
    if not selected_subs:
        return None

    tw_blocks: list[str] = []
    for s in selected_subs:
        mode = str(s.get("regulatory_mode") or "")
        mode_desc = REGULATORY_MODE_GUIDE.get(mode, mode)
        tw_blocks.append(
            f"### {s.get('id')}｜{s.get('chinese_name')}（{s.get('english_name')}）\n"
            f"- 列管位階：{s.get('regulatory_tier')}\n"
            f"- 管制模式：`{mode}`（{mode_desc}）\n"
            f"- 臺灣管制濃度門檻：{s.get('control_conc') or '未標註'}\n"
            f"- 附表二禁止運作事項原文：{s.get('prohibited_uses_raw') or '（無附表二禁止事項）'}\n"
            f"- 附表三得使用用途原文：{s.get('permitted_uses_raw') or '（無附表三正面表列）'}\n"
            f"- 豁免／附註原文：{s.get('exemptions_raw') or '（無）'}"
        )
    if len(matched_ids) > len(selected_subs):
        tw_blocks.append(f"（註：本案共命中 {len(matched_ids)} 筆臺灣列管物質，上列呈現前 {len(selected_subs)} 筆重點條文）")

    intl_uses = phase2_fields.get("intl_restricted_uses") or []
    intl_uses_text = "\n".join(f"- {u}" for u in intl_uses) if intl_uses else "（未條列具體用途，請參考摘要）"
    cached_excerpt = str(record_info.get("cached_text") or "").strip()[:1800]
    excerpt_sec = f"\n【國際原文節錄】：\n{cached_excerpt}" if cached_excerpt else ""

    from build_pages import build_chem_glossary_prompt_block, normalize_chem_terms

    chem_glossary_block = build_chem_glossary_prompt_block()

    prompt = f"""你是臺灣環境部化學物質管理署《毒性及關注化學物質管理法》法規落差研析專家。
請執行「國際法規動態 vs 臺灣《毒管法》現行附表條文」之雙語語意對照，協助政策承辦人檢視潛在列管或用途落差。

{chem_glossary_block}

【國際法規動態】：
- 來源機構：{record_info.get('source', '')}
- 標題：{record_info.get('title', '')}
- 發布／修訂日：{record_info.get('page_updated') or record_info.get('published_date') or '未標註'}
- 預計生效日：{record_info.get('effective_date') or '未標註'}
- 中文摘要：{record_info.get('summary', '')}
- 國際限制／評估用途：
{intl_uses_text}
- 國際濃度／暴露限值：{phase2_fields.get('intl_limits') or '未載明'}{excerpt_sec}

【臺灣《毒管法》對應列管物質現行規定（基準庫原文）】：
{chr(10).join(tw_blocks)}

【嚴格法理判讀約束（不可違反）】：
1. 必須嚴格區分臺灣五種管制模式：
   - `FULL_BAN_RDE_ONLY`：原則全面禁止商業運作（僅允許研究、試驗、教育），不可誤判為未管制；重點僅在檢視豁免或限值細節。
   - `POSITIVE_LIST_STRICT`：第一至三類毒化物採**正面表列**，附表三未列之用途依法不得使用（**嚴禁誤判為未管制**）；比對重點為「附表三目前仍得使用、但國際已新增禁用／加嚴之用途」或「管制濃度門檻差距」。
   - `CLASS4_DECLARED_ONLY` / `CONCERN_TRACKED_NO_USE_BAN`：國內未納入附表二／三用途禁用，須明確標註「國內僅申報／追蹤管理，無明文用途禁令」。
   - `CONCERN_USE_RESTRICTED`：逐條比對附註禁令（如環丁烴禁防污漆、食安類禁食品、笑氣限工業用）。
2. **審慎政策用語要求**：
   - 全文一律採用審慎研析措辭（如「疑似用途／限值落差（待覆核）」、「建議檢視附表三得使用用途涵蓋情形」、「建議併同相關目的事業主管機關確認」），**嚴禁武斷宣稱「國內未管制」**。
   - 嚴禁出現私人企業產品清單或供應鏈合規模板語氣；一律聚焦臺灣《毒管法》列管與政策覆核視角。

請嚴格輸出 JSON 物件，包含以下 3 個欄位：
- `"suspected_gaps"`：陣列（0 至 6 筆），每筆為物件包含：
  - `"tw_id"`：臺灣列管編號（如 `"TOX-054-01"`）
  - `"substance_name"`：物質中文名稱
  - `"gap_type"`：從 `"疑似用途落差（待覆核）"`、`"疑似濃度限值落差（待覆核）"`、`"國內僅申報／追蹤管理（無用途禁令）"`、`"原則已涵蓋（建議確認豁免與細節）"` 擇一
  - `"intl_measure"`：國際管制措施要點（40 字以內）
  - `"tw_current_rule"`：臺灣現行管制模式與關鍵規定（40 字以內）
  - `"analysis"`：具體比對說明（70 字以內，採審慎用語）
- `"conc_gap_note"`：字串（80 字以內），對照國際濃度／暴露限值與臺灣管制濃度門檻差異（若國際屬職場暴露限值如 ECEL 或無明確濃度百分比，請註明量綱差異並提示跨部會如勞動部職安署覆核）。
- `"policy_review_note"`：字串（120 字以內），給國內政策承辦人之具體審慎覆核建議（聚焦《毒管法》附表一～三／關注物質檢討及跨部會分際）。
"""
    for attempt in range(1, 4):
        try:
            response = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.1,
                ),
            )
            result = json.loads(response.text)
            if isinstance(result, list):
                result = result[0] if (result and isinstance(result[0], dict)) else {}
            if not isinstance(result, dict):
                result = {}

            raw_gaps = result.get("suspected_gaps")
            clean_gaps: list[dict] = []
            if isinstance(raw_gaps, list):
                for g in raw_gaps[:6]:
                    if isinstance(g, dict):
                        clean_gaps.append(
                            {
                                "tw_id": normalize_text(str(g.get("tw_id") or "")),
                                "substance_name": normalize_chem_terms(normalize_text(str(g.get("substance_name") or ""))),
                                "gap_type": normalize_chem_terms(normalize_text(str(g.get("gap_type") or "疑似用途／限值落差（待覆核）"))),
                                "intl_measure": normalize_chem_terms(normalize_text(str(g.get("intl_measure") or ""))),
                                "tw_current_rule": normalize_chem_terms(normalize_text(str(g.get("tw_current_rule") or ""))),
                                "analysis": normalize_chem_terms(normalize_text(str(g.get("analysis") or ""))),
                            }
                        )
                    elif isinstance(g, str) and normalize_text(g):
                        clean_gaps.append(
                            {
                                "tw_id": matched_ids[0],
                                "substance_name": "",
                                "gap_type": "疑似用途／限值落差（待覆核）",
                                "intl_measure": "",
                                "tw_current_rule": "",
                                "analysis": normalize_chem_terms(normalize_text(g)),
                            }
                        )

            return {
                "suspected_gaps": clean_gaps,
                "conc_gap_note": normalize_chem_terms(normalize_text(str(result.get("conc_gap_note") or ""))) or "尚待確認國際與國內濃度／暴露限值基準差異。",
                "policy_review_note": normalize_chem_terms(normalize_text(str(result.get("policy_review_note") or ""))) or "建議承辦人依《毒管法》現行附表與相關目的事業主管機關規範進一步覆核。",
            }
        except Exception as exc:
            err_msg = str(exc)
            if attempt < 3 and ("503" in err_msg or "429" in err_msg or "UNAVAILABLE" in err_msg):
                wait_sec = 5 * attempt
                print(f"    [重試 {attempt}/3] Layer 2 Gemini 忙碌，{wait_sec} 秒後重試...", flush=True)
                time.sleep(wait_sec)
            else:
                raise


_CONVENTION_ENHANCE_RE = re.compile(r"(?:斯德哥爾摩|stockholm|汞?水[俣俁]|水銀公約|minamata)", re.IGNORECASE)
_CONV_DOC_LINK_RE = re.compile(r"\.(?:pdf|docx?|xlsx?|pptx?)(?:$|[?#])", re.IGNORECASE)
_CONV_DOC_CODE_RE = re.compile(
    r"\b(?:POPRC[-.\s]?\d+|COP[-.\s]?\d+|SC-\d+/\d+|MC-\d+/\d+|MC/ES/\d{4}/\d+|UNEP/POPS/POPRC\.\d+/\d+|UNEP/MC/COP\.\d+/\d+)\b",
    re.IGNORECASE,
)


def _extract_attachment_keywords(attachments: list[str], raw_text: str = "") -> list[str]:
    """從附件連結檔名或內文抽取出最具代表性的文件編號與關鍵字，供公約摘要附註提示。"""
    kws: list[str] = []
    seen: set[str] = set()
    for m in _CONV_DOC_CODE_RE.finditer(f"{' '.join(attachments[:10])} {raw_text[:2000]}"):
        code = normalize_text(m.group(0))
        if code and code.lower() not in seen:
            seen.add(code.lower())
            kws.append(code)
            if len(kws) >= 3:
                return kws
    for att in attachments[:10]:
        seg = urlparse(str(att or "")).path.rstrip("/").rsplit("/", 1)[-1]
        seg = re.sub(r"\.(?:pdf|docx?|xlsx?|pptx?)$", "", seg, flags=re.IGNORECASE)
        seg = re.sub(r"[_%+\-]+", " ", seg).strip()
        if seg and len(seg) >= 3 and seg.lower() not in seen:
            seen.add(seg.lower())
            kws.append(seg[:36])
            if len(kws) >= 2:
                break
    return kws


def _ensure_convention_attachment_cue(
    summary: str,
    source: str,
    attachments: list[str],
    raw_text: str = "",
) -> str:
    """針對斯德哥爾摩／汞水俣公約：若頁面含明確公告附件或決議文件但摘要未標註，確定性補上提示避免誤判為一般活動預告。"""
    if not _CONVENTION_ENHANCE_RE.search(str(source or "")):
        return summary
    doc_atts = [str(a) for a in (attachments or []) if _CONV_DOC_LINK_RE.search(str(a or ""))]
    if not doc_atts:
        return summary
    if any(tok in summary for tok in ("待檢視附件", "決議文件", "籌備文件", "附件", "文件供下載")):
        return summary
    kws = _extract_attachment_keywords(doc_atts, raw_text)
    kw_suffix = f"：{'、'.join(kws)}" if kws else ""
    cue = f"（含待檢視附件／決議文件共 {len(doc_atts)} 份{kw_suffix}）"
    return f"{summary.rstrip('。')}。{cue}"


def analyze_with_gemini(client: genai.Client, item: dict, tw_baseline: dict | None = None) -> dict:
    from build_pages import build_chem_glossary_prompt_block, normalize_chem_terms

    attachments_preview = "\n".join(item["new_attachments"][:15]) or "（無新增附件）"
    if len(item["new_attachments"]) > 15:
        attachments_preview += f"\n...（其餘 {len(item['new_attachments']) - 15} 筆附件省略）"

    is_content_update = bool(item.get("is_content_update"))
    has_diff = bool(item.get("has_diff")) and bool(item.get("diff_text"))
    prev_date_hint = str(item.get("prev_page_updated") or "").strip()
    is_core_convention = bool(_CONVENTION_ENHANCE_RE.search(str(item.get("source") or "")))
    chem_glossary_block = build_chem_glossary_prompt_block()
    convention_prompt_block = (
        "\n【國際公約深度摘要強化指令（斯德哥爾摩／汞水俣公約專用，務必逐項落實）】：\n"
        "1. 優先從內文、連結錨點文字與【新增附件連結】抽取並完整寫入摘要：\n"
        "   - 具體化學物質／化學家族名稱（必須嚴格使用上方臺灣標準譯名，並可括註英文縮寫，如陶斯松 chlorpyrifos、多氯聯苯 PCBs、中鏈氯化石蠟 MCCPs、長鏈全氟羧酸 LC-PFCAs、十溴二苯乙烷 DBDPE、得克隆 Dechlorane Plus 等）；\n"
        "   - CAS No.（若頁面或附件連結有載明）；\n"
        "   - 決議編號、會議屆次或官方通知／文件編號（例如 POPRC-22、COP-12、COP-7、SC-12/xx、MC-6/xx、MC/ES/2026/65）；\n"
        "   - 意見徵詢、問卷提交、技術資訊徵集或豁免／施行截止日期（YYYY-MM-DD）。\n"
        "2. 若網頁主文僅為簡短引言，但帶有明確之公告文件、PDF／Word 附件、決議或工作小組文件連結，**必須於 `summary` 中明確標註「含待檢視附件／決議文件」並帶出檔名或連結中的核心關鍵字**，避免讓讀者誤判為一般活動預告。\n"
        "3. 公約動態之 `summary` 字數上限放寬（重大可至 120 字以內、重要可至 80 字以內），切勿為了壓縮字數而刪去化學物質名稱、文件編號或截止日期。\n"
        if is_core_convention
        else ""
    )

    if is_content_update and has_diff:
        content_section = (
            "【本次偵測之實際差異段落（Diff — 僅列出相較前一次快取實際新增或變動之文字，嚴禁對未變動的舊法規重新摘要）】：\n"
            f"{item['diff_text']}"
        )
    elif is_content_update:
        content_section = (
            "【網頁主文摘要（此為既有頁面之「內容更新」，本次為首次建置純文字快取尚無前版 Diff；"
            "請特別嚴格檢查是否僅為總覽／介紹頁重述過去已公告之既有法規，若無實質新管制或新時程請直接過濾）】：\n"
            f"{item['text']}"
        )
    else:
        content_section = f"【網頁主文摘要（前 3000 字）】：\n{item['text']}"

    today_str = today_taipei_str()
    known_pub_safe, known_fut_eff = sanitize_published_date(item.get("known_date") or "", today_str)
    known_eff_hint = extract_iso_date(item.get("known_effective_date") or "") or known_fut_eff

    date_context = f"【今日日期（台北時間）】：{today_str}\n【已偵測之頁面／HTML 發布或更新日期】：{known_pub_safe or '未知'}"
    if prev_date_hint:
        date_context += f"（前次基準紀錄日期：{prev_date_hint}）"
    if known_eff_hint:
        date_context += f"\n【已偵測之法規生效日期提示】：{known_eff_hint}"

    baseline = tw_baseline if isinstance(tw_baseline, dict) else load_tw_baseline()
    phase2_guide = build_phase2_prompt_guide(baseline)

    prompt = f"""你是臺灣環境部化學物質管理署《毒性及關注化學物質管理法》國際化學品法規監測專家。
請閱讀以下來自【{item["source"]}】的網頁變更內容（原文可能為英文、德文、日文或韓文），判斷它與以下核心主題與各國重點化學品管制動態的關聯性，並嚴格依照指定的「主分級」與「細分類子項」進行分類，同時統一翻譯並產出繁體中文標題、摘要、臺灣《毒管法》列管落差政策研析建議與第二階段結構化欄位（嚴禁出現私人企業產品清單或供應鏈合規模板語氣）：

核心監測主題與各國管制範圍：
1. PFAS（全氟及多氟烷基物質／日文：ペルフルオロ／韓文：과불화화합물、PFOS、PFOA、PFHxS、PFCA 等）
2. POPs（持久性有機污染物／斯德哥爾摩公約／鹿特丹公約 PIC Annex III 事前知情同意程序與 CRC 化學品審查委員會／澳洲 DCCEEW IChEMS 附表高關注持久性化學品環境管理標準）與 **汞管制（汞水俣公約 Minamata Convention on Mercury、COP 締約方會議與決議）**
3. 內分泌干擾物（Endocrine Disruptors / EDs）與各國高關注化學品危害審查、登錄、安全標示及列管動態：
   - 美國：US EPA（化學品安全／TSCA／TSCA Inventory／CDR／EPCRA TRI／PFAS／汞出口禁令）、聯邦公報 Federal Register（EPA 化學物質規則、提案與 SNUR）、國會法案 Congress.gov（如 H.R. 8016 審議進度與日期變動）
   - 韓國：國家法令情報中心（K-REACH 化學物質登錄及評估法、化學物質管理法 CCA 修訂）、NICS 危害性審查（유해성심사）與有害化學物質指定告示（지정고시）、K-REACH 重點管理物質（중점관리물질）
   - 澳洲：DCCEEW IChEMS 工業化學品環境管理標準、Online Register 附表清單（Schedule 6/7 等）與化學品法規、AICIS 評估報告與工業化學品名錄變動
   - 日本：NITE 化學物質綜合情報（CHRIP 更新／化審法第一種・第二種特定化學物質、監視化學物質、優先評估化學物質 PACSs 及毒劇法毒物・劇物清單）、日本數位廳 e-Gov 法令 API（化審法本法、化審法施行令與毒物劇物指定令修正）、厚生勞動省 MHLW（化學物質安全對策、化審法、安衛法 SDS／標籤義務、內分泌干擾物質）、環境省 MOE、經濟產業省 METI
   - 歐盟：ECHA（REACH / CLP 德英文法規動態與新聞，如 Beschränkung、Zulassung、Kandidatenliste / SVHC）、歐盟官方公報網 EUR-Lex（Regulation / Delegated Regulation / Implementing Regulation，涵蓋 REACH 1907/2006、CLP 1272/2008、POPs 2019/1021、PFAS、汞及 15.10.20.50 Chemicals 目錄）、ECHA Chem 資料庫四大受管義務清單（SVHC 候選清單、Annex XIV 授權清單、Annex XVII 限制清單、POPs 清單）、歐盟執委會（環境與化學品永續策略）、歐盟執委會環境總署、歐盟官方入口環境與化學品政策新聞
   - 英國：GOV.UK / HSE / Defra（UK REACH 授權清單建議與決定、SVHC 候選與優先審查、限制提案、替代過渡登錄模式 ATRm 公眾諮詢、GB CLP、PFAS 與英國化學品環境管制動態）與英國國家法規庫 Legislation.gov.uk（UK REACH、UK POPs 與化學品管制法定文書 Statutory Instruments 修訂）
4. REACH Annex XVII（歐盟 REACH 法規附錄 17／德文 Anhang XVII 限制物質清單之新增、修訂或豁免變動；注意：韓國 K-REACH 與英國 UK REACH 不屬於歐盟 REACH Annex XVII）

【來源機構】：{item["source"]}
【頁面標題】：{item["title"]}
【變更類型】：{item["change_types"]}
【頁面網址】：{item["url"]}
{date_context}
【新增附件連結】：
{attachments_preview}

{content_section}

【最高優先級嚴格判讀規則——雙日期嚴格分離與「無實質法規異動」過濾】：
1. **明確區分「發布／修訂日期（published_date）」與「法規生效日期（effective_date）」**：
   - `published_date`：**只能填寫網頁實際發布、公告或最後修訂的「過去或當日日期」（必須 ≤ 今日 {today_str}）**，**嚴禁填入未來的法規生效日、施行日、禁令開始日或諮詢截止日**！若網頁無明確發布／更新日期，請填 `""`（系統將自動顯示為「未標註」）。
   - `effective_date`：若內文有明確的**法規生效日期、施行日期或禁令開始日**（例如 `2027-01-01`、`2027-07-01`、`2027-02-01`），請獨立填入此欄位（`"YYYY-MM-DD"` 格式；無明確生效日則填 `""`）。
   - 網頁頂部或頁尾的 `Last updated` / `Page modified` 僅代表網頁維護日（`web_modified_date`），嚴禁僅因網頁修改日較新，就將頁面上早已公告的既有法規或背景總覽頁誤報為最新重大或重要警報！
2. **嚴格過濾「無實質法規異動」（特別針對「內容更新」與各國總覽／介紹頁）**：
   - 若本次頁面變動（特別是 Diff 差異段落）僅屬以下任一情形，**必須直接設定 `"substantive_change": false`、`"level": "無實質法規異動"`、`"sub_category": ""`、`action_suggestion: ""`，嚴禁標記為「重大」或「重要」**：
     a) 僅為文字措辭微調、拼字／排版／語氣修正、版面維護、頁首頁尾／聯絡資訊／麵包屑更新；
     b) 僅為連結網址變更、延伸閱讀／相關文件列表排序微調或單純掛回既有舊連結；
     c) 僅重述過去已公告的既有法規、既有政策框架或背景科普介紹，**沒有**新增實質新管制措施、新列管物質、新濃度限值、新豁免到期／調整、新公開諮詢或新管制時程。
   - 僅當本次新增或變動內容明確包含「新的實質管制加嚴、新增列管物質、新清單增修、新豁免變動、新修法草案、新公眾諮詢或新會議預告」時，才可將 `"substantive_change"` 設為 `true` 並給予 `"重大"` 或 `"重要"`。

請嚴格遵守事實與分類原則：
- 只能依據上述提供的「差異段落（Diff）」或「實際可讀的正文內容」進行判斷，不可腦補或憑空推測。
- 若網頁內容與化學品／環境法規監測無關（如一般政治、外交、經濟、文化、歐洲日慶典、純網站首頁、常設導覽／目錄頁如 Home page／Overview／Recommendations／News Features、網站介紹、例行聯絡資訊、系統維護／休假／郵件異常／防詐騙提醒、招標／徵才公告、技術錯誤／JavaScript 禁用提示頁），請將 `"substantive_change"` 設為 `false`、`"level"` 設為 `"無關"`、`"sub_category"` 設為 `""`。
- 若確實存在實質法規動態（`"substantive_change": true`），請嚴格從以下兩組分類擇一歸類：
  1. 主分級為 "重大" 時，"sub_category" 只能從以下 5 項選擇最精準的一項：
     - "管制加嚴"（既有物質濃度限值加嚴、擴大禁用範圍、分類標示／SDS／規定數量修訂、水銀／汞管制加嚴、UK REACH 授權拒絕或提高合規義務）
     - "新增列管物質"（正式新增列入公約附錄、化審法第一種特定化學物質、美國 TSCA/SNUR、歐盟 SVHC/CLP/Annex XIV/POPs、英國 UK REACH 授權建議清單、澳洲 IChEMS／AICIS 名錄、韓國重點管理物質 중점관리물질 或有害化學物質指定告示）
     - "REACH Annex XVII規定變動"（僅限歐盟 REACH 附錄 17／Anhang XVII 條文正式增修或限制條件變更）
     - "PFAS管制清單更新"（PFAS／PFOS／PFOA／PFCA／과불화화합물 專項管制清單、受管物質清冊、評估或盤查範圍正式更新）
     - "豁免到期"（特定用途豁免期限屆滿、延長審查、特例／Ausnahme／면제 規定異動或豁免正式終止）
  2. 主分級為 "重要" 時，"sub_category" 只能從以下 3 項選擇最精準的一項：
     - "會議預告"（締約方大會 COP、POPRC 審查委員會、汞水俣公約會議、說明會或法規審議會議預告與議程）
     - "修法草案討論"（法規修訂草案、國會法案審議進度、UK REACH 優先審查原則、유해성심사 危害性審查結果、評估報告、實務指引、工作計畫或早期政策研議）
     - "公眾諮詢"（官方公開徵求利害關係人意見、Konsultation、意見聴取、행정예고 行政預告、입법예고 立法預告、의견수렴 意見徵集或豁免評估諮詢）

【第二階段結構化欄位受控詞表（供臺灣《毒管法》落差快篩用）】：
{phase2_guide}

{chem_glossary_block}{convention_prompt_block}

請嚴格輸出 JSON 物件，包含以下 15 個欄位：
- "substantive_change": 布林值（true / false）。本次是否具有實質法規異動；若僅為文字微調、連結更新、版面維護、重述既有舊法規或與化學品法規無關，一律為 false。
- "published_date": 字串，網頁實際發布／公告／修訂的過去或當日日期（"YYYY-MM-DD" 格式，必須 ≤ 今日 {today_str}，嚴禁填入未來法規生效日；若網頁無明確發布日期請填 ""）。
- "effective_date": 字串，法規明確的生效／施行／禁令開始日期（"YYYY-MM-DD" 格式，例如 "2027-01-01"；若內文無明確生效日期則填 ""）。
- "web_modified_date": 字串，網頁最後修改／維護日期（"YYYY-MM-DD" 格式；找不到則填 ""）。
- "zh_title": 字串（必填），30 字以內的精準繁體中文重點標題，一律強制以繁體中文撰寫並置於最前面，化學物質名稱必須符合上方臺灣標準譯名（嚴禁留空或直接照抄純外文原文標題；可保留必要縮寫如 PFAS、TSCA、REACH、UK REACH、K-REACH、IChEMS、SVHC、COP-7、POPRC-22、H.R. 8016）。
- "level": 字串，只能是 "重大"、"重要"、"無實質法規異動"、"無關" 四選一。
- "sub_category": 字串，當 level 為 "重大" 或 "重要" 且 substantive_change 為 true 時，必須完全符合上述對應的 8 個子項名稱之一；否則一律填 ""。
- "summary": 字串，繁體中文重點摘要（若為 Diff 更新，僅摘要本次實際新增或變更之實質法規內容；化學物質必須使用上方臺灣標準譯名）。一般來源：level 為 "重大" 請提供 100 字以內完整摘要、level 為 "重要" 控制在 45 個中文字以內；**斯德哥爾摩／汞水俣公約來源不受 45 字壓縮，重大可至 120 字、重要可至 80 字，務必保留具體物質、CAS No.、決議／文件編號、截止日期，及（若有公告附件）「含待檢視附件／決議文件」標註**；若被過濾則簡述原因即可。
- "action_suggestion": 字串，若 level 為 "重大"（紅色警示／管制動態），請聚焦「臺灣《毒性及關注化學物質管理法》國內列管落差與政策評估研析」方向（嚴禁私人企業供應鏈合規語氣）；若 level 為 "重要"、"無實質法規異動" 或 "無關"，一律直接輸出空字串 ""。
- "filter_reason": 字串，當 level 為 "無實質法規異動" 或 "無關" 時，用 30 字以內簡述過濾原因（例如「僅網頁修改日微調，重述既有 PFAS NEMP 3.1 架構」）；若為 "重大" 或 "重要" 則填 ""。
- "mentioned_cas": 字串陣列，該動態明確提及之 CAS No.（若明確針對特定單一化學物質且能以 100% 把握確認標準 CAS 可一併填入；屬泛稱家族或總覽則嚴禁猜測，回傳 []）。
- "chemical_group": 字串陣列，嚴格對應上方受控「化學家族標籤」清單；無對應則回傳 []。
- "intl_restricted_uses": 字串陣列，國際法規限制／評估用途之中英對照精簡條列；無具體用途則回傳 []。
- "intl_use_tags": 字串陣列，嚴格對應上方 14 大類 `USE_*` 代碼；無對應則回傳 []。
- "intl_limits": 字串或 null，國際規定之濃度限值或暴露門檻摘要；無則嚴格填 null。
"""

    for attempt in range(1, 4):
        try:
            response = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.1,
                ),
            )
            result = json.loads(response.text)
            if isinstance(result, list):
                result = result[0] if (result and isinstance(result[0], dict)) else {}
            if not isinstance(result, dict):
                result = {}

            raw_level = str(result.get("level", "無關")).strip()
            raw_sub = str(result.get("sub_category", "")).strip()
            substantive_raw = result.get("substantive_change", True)
            if isinstance(substantive_raw, str):
                substantive_flag = substantive_raw.strip().lower() not in ("false", "0", "no", "否")
            else:
                substantive_flag = bool(substantive_raw)
            filter_reason = normalize_text(str(result.get("filter_reason") or ""))

            # 嚴格過濾：只要 AI 判定非實質異動或 level 為「無實質法規異動」／「無關」，絕不允許降落到重大或重要
            if (not substantive_flag) or raw_level in ("無實質法規異動", "無關") or ("無實質" in raw_level):
                final_level = "無實質法規異動" if (raw_level == "無實質法規異動" or "無實質" in raw_level or (not substantive_flag and raw_level != "無關")) else "無關"
                final_sub = ""
            elif raw_sub in MAJOR_SUBS:
                final_level = "重大"
                final_sub = raw_sub
            elif raw_sub in IMPORTANT_SUBS:
                final_level = "重要"
                final_sub = raw_sub
            elif raw_level == "重大":
                final_level = "重大"
                final_sub = infer_sub_category("重大", item["title"], str(result.get("summary", "")))
            elif raw_level == "重要":
                final_level = "重要"
                final_sub = infer_sub_category("重要", item["title"], str(result.get("summary", "")))
            else:
                final_level = "無關"
                final_sub = ""

            raw_zh_title = normalize_chem_terms(normalize_text(str(result.get("zh_title") or "")))
            raw_summary = normalize_chem_terms(normalize_text(str(result.get("summary") or ""))) or "（AI 未提供摘要）"
            if final_level in ("重大", "重要"):
                raw_summary = _ensure_convention_attachment_cue(
                    raw_summary,
                    str(item.get("source") or ""),
                    list(item.get("new_attachments") or []),
                    str(item.get("diff_text") or item.get("text") or ""),
                )
            raw_action = normalize_chem_terms(normalize_text(str(result.get("action_suggestion") or "")))
            if final_level == "重大":
                final_action = raw_action or "建議啟動後續研析"
            else:
                final_action = ""

            raw_pub = result.get("published_date") or result.get("page_date") or ""
            raw_eff = result.get("effective_date") or result.get("reg_effective_date") or ""
            pub_date, pub_overflow_eff = sanitize_published_date(raw_pub, today_str)
            eff_date = extract_iso_date(str(raw_eff)) or pub_overflow_eff
            web_mod_date, _ = sanitize_published_date(result.get("web_modified_date") or "", today_str)

            fallback_cas_blob = f"{item.get('title', '')}\n{raw_summary}"
            mentioned_cas = sanitize_cas_list(result.get("mentioned_cas"), fallback_text=fallback_cas_blob)
            chemical_group = sanitize_chemical_groups(result.get("chemical_group"), baseline)
            intl_restricted_uses = [
                normalize_chem_terms(u)
                for u in sanitize_str_list(result.get("intl_restricted_uses"), max_items=10)
            ]
            intl_use_tags = sanitize_use_tags(result.get("intl_use_tags"), baseline)
            raw_intl_limits = sanitize_intl_limits(result.get("intl_limits"))
            intl_limits = normalize_chem_terms(raw_intl_limits) if raw_intl_limits else None

            return {
                "zh_title": raw_zh_title,
                "published_date": pub_date,
                "effective_date": eff_date,
                "page_date": pub_date,
                "web_modified_date": web_mod_date,
                "substantive_change": final_level in ("重大", "重要"),
                "filter_reason": filter_reason,
                "level": final_level,
                "sub_category": final_sub,
                "summary": raw_summary,
                "action_suggestion": final_action,
                "mentioned_cas": mentioned_cas,
                "chemical_group": chemical_group,
                "intl_restricted_uses": intl_restricted_uses,
                "intl_use_tags": intl_use_tags,
                "intl_limits": intl_limits,
            }
        except Exception as exc:
            err_msg = str(exc)
            if attempt < 3 and ("503" in err_msg or "429" in err_msg or "UNAVAILABLE" in err_msg):
                wait_sec = 5 * attempt
                print(f"    [重試 {attempt}/3] Gemini 伺服器忙碌，{wait_sec} 秒後重試...", flush=True)
                time.sleep(wait_sec)
            else:
                raise
EMAIL_REGION_ORDER = ["國際公約", "美國", "韓國", "澳洲", "日本", "歐盟", "英國"]


def _collect_manual_review_sources(
    sources: list[dict] | None = None,
    health_map: dict | None = None,
) -> tuple[list[dict], int]:
    src_list = sources if sources is not None else load_sources()
    if health_map is None:
        health_raw = load_health(HEALTH_PATH)
        health_map = (
            health_raw.get("sources")
            if isinstance(health_raw, dict) and isinstance(health_raw.get("sources"), dict)
            else {}
        )

    manual_items: list[dict] = []
    for src in src_list:
        s_name = str(src.get("name") or "").strip()
        if not s_name:
            continue
        h = health_map.get(s_name) if isinstance(health_map, dict) else None
        h_status = str(h.get("status") or "") if isinstance(h, dict) else ""
        is_manual = (
            h_status == "manual_review"
            or (not h_status and src.get("mode") in ("manual", "probe_crawl"))
        )
        if not is_manual:
            continue
        display_url = str(
            src.get("display_url")
            or src.get("start_url")
            or (src.get("fixed_urls") or [""])[0]
            or ""
        ).strip()
        note = str(
            (h.get("note") if isinstance(h, dict) else "")
            or src.get("manual_note")
            or "官網設瀏覽器驗證，請手動開啟官方頁面檢視"
        ).strip()
        manual_items.append(
            {
                "name": s_name,
                "region": str(src.get("region") or "其他"),
                "url": display_url,
                "label": str(src.get("manual_link_label") or "前往官方公告頁 ↗"),
                "note": note,
            }
        )

    order_idx = {r: i for i, r in enumerate(EMAIL_REGION_ORDER)}
    manual_items.sort(key=lambda x: order_idx.get(x["region"], 99))
    return manual_items, len(src_list)


def _compact_yellow_summary(text: str, max_len: int = 35) -> str:
    clean = normalize_text(text or "")
    if len(clean) <= max_len + 3:
        return clean
    return clean[:max_len].rstrip("，、；： ") + "…"


def build_alert_email(
    rows: list[dict],
    is_test: bool = False,
    manual_sources: list[dict] | None = None,
    total_source_count: int | None = None,
) -> tuple[str, str, str]:
    if manual_sources is None or total_source_count is None:
        auto_manual, auto_total = _collect_manual_review_sources()
        if manual_sources is None:
            manual_sources = auto_manual
        if total_source_count is None:
            total_source_count = auto_total

    sorted_rows = sorted(rows, key=lambda r: 0 if r.get("分級") == "重大" else 1)
    red_rows = [r for r in sorted_rows if r.get("分級") == "重大"]
    yel_rows = [r for r in sorted_rows if r.get("分級") != "重大"]
    red_cnt = len(red_rows)
    yel_cnt = len(yel_rows)
    today_label = now_taipei().strftime("%Y-%m-%d")

    source_counts: dict[str, int] = {}
    for r in sorted_rows:
        s_name = str(r.get("來源機構", "未知來源"))
        source_counts[s_name] = source_counts.get(s_name, 0) + 1
    source_summary = "、".join(f"{k}（{v}）" for k, v in source_counts.items())

    prefix = "【測試信】" if is_test else ""
    subject = f"{prefix}【國際法規監測快報】🔴 {red_cnt:,} 筆紅色警示、🟡 {yel_cnt:,} 筆黃色關注（{today_label}）"

    region_cnt = len(EMAIL_REGION_ORDER)
    cards_html = []
    plain_lines = [
        subject,
        f"監測範圍：{region_cnt} 大板塊、共 {total_source_count:,} 個國際官方監測來源",
        f"開啟線上互動儀表板（檢視完整動態與下載 PDF）：{DASHBOARD_URL}",
        f"本次涵蓋來源：{source_summary}",
        "=" * 50,
    ]

    if red_rows:
        cards_html.append(
            f'<div style="font-size:15px;font-weight:bold;color:#BE123C;margin:16px 0 8px 0;">'
            f'🔴 紅色警示｜管制動態（共 {red_cnt:,} 筆）</div>'
        )
        plain_lines.append(f"\n【🔴 紅色警示｜管制動態（共 {red_cnt:,} 筆）】")
        for r in red_rows:
            src = html.escape(str(r.get("來源機構", "")))
            sub_cat = html.escape(str(r.get("細分類", "")))
            title = html.escape(str(r.get("頁面標題", "")))
            p_upd = html.escape(str(r.get("頁面更新時間", "未標註")))
            summary = html.escape(str(r.get("中文摘要", "")))
            action = html.escape(str(r.get("建議處置", "")) or "建議啟動後續研析")
            url = html.escape(str(r.get("網址", "")), quote=True)

            cards_html.append(
                '<div style="border-left:4px solid #FF4B7D;background:#FFF7F9;'
                'padding:12px 16px;margin-bottom:12px;border-radius:6px;border:1px solid #FFE4EC;'
                'border-left-width:4px;">'
                '<div style="margin-bottom:6px;">'
                '<span style="background:#FFE4EC;color:#BE123C;padding:2px 8px;'
                f'border-radius:4px;font-weight:bold;font-size:12px;">🔴 {sub_cat}</span> '
                f'<span style="color:#475569;font-size:13px;font-weight:bold;">[{src}]</span> '
                f'<span style="color:#64748B;font-size:12px;">頁面更新：{p_upd}</span>'
                '</div>'
                f'<div style="font-size:15px;font-weight:bold;color:#0F172A;margin-bottom:6px;">{title}</div>'
                f'<div style="font-size:14px;color:#334155;line-height:1.55;margin-bottom:6px;"><b>重點摘要：</b>{summary}</div>'
                f'<div style="font-size:13px;color:#0F172A;background:#FFFFFF;border:1px solid #FBCFE8;'
                f'padding:8px 10px;border-radius:6px;margin-bottom:8px;"><b>研析建議：</b>{action}</div>'
                f'<div><a href="{url}" target="_blank" rel="noopener noreferrer" '
                'style="color:#0284C7;font-size:13px;text-decoration:none;font-weight:bold;">🔗 前往官方原文頁面 ↗</a></div>'
                '</div>'
            )
            plain_lines.append(
                f"🔴 [{r.get('來源機構')}] 【{r.get('細分類')}】 {r.get('頁面標題')} ({r.get('頁面更新時間')})\n"
                f"   摘要：{r.get('中文摘要')}\n"
                f"   研析建議：{r.get('建議處置') or '建議啟動後續研析'}\n"
                f"   網址：{r.get('網址')}\n"
            )

    if yel_rows:
        cards_html.append(
            f'<div style="font-size:15px;font-weight:bold;color:#B45309;margin:18px 0 8px 0;">'
            f'🟡 黃色關注｜程序動態（共 {yel_cnt:,} 筆，精簡列表）</div>'
        )
        plain_lines.append(f"\n【🟡 黃色關注｜程序動態（共 {yel_cnt:,} 筆）】")
        for r in yel_rows:
            src = html.escape(str(r.get("來源機構", "")))
            sub_cat = html.escape(str(r.get("細分類", "")))
            title = html.escape(str(r.get("頁面標題", "")))
            p_upd = html.escape(str(r.get("頁面更新時間", "未標註")))
            compact_sum = _compact_yellow_summary(str(r.get("中文摘要", "")))
            summary = html.escape(compact_sum)
            url = html.escape(str(r.get("網址", "")), quote=True)

            cards_html.append(
                '<div style="border-left:3px solid #F59E0B;background:#F8FAFC;'
                'padding:9px 14px;margin-bottom:8px;border-radius:6px;">'
                '<div style="margin-bottom:4px;">'
                '<span style="background:#FEF3C7;color:#B45309;padding:2px 7px;'
                f'border-radius:4px;font-weight:bold;font-size:11px;">🟡 {sub_cat}</span> '
                f'<span style="color:#475569;font-size:12px;font-weight:bold;">[{src}]</span> '
                f'<span style="color:#64748B;font-size:12px;">{p_upd}</span>'
                '</div>'
                f'<div style="font-size:14px;font-weight:bold;color:#0F172A;margin-bottom:3px;">'
                f'<a href="{url}" target="_blank" rel="noopener noreferrer" '
                f'style="color:#0F172A;text-decoration:none;">{title} ↗</a></div>'
                f'<div style="font-size:13px;color:#475569;line-height:1.45;">{summary}</div>'
                '</div>'
            )
            plain_lines.append(
                f"🟡 [{r.get('來源機構')}] 【{r.get('細分類')}】 {r.get('頁面標題')} ({r.get('頁面更新時間')})\n"
                f"   摘要：{compact_sum}\n"
                f"   網址：{r.get('網址')}\n"
            )

    manual_block_html = ""
    if manual_sources:
        manual_items_html = []
        plain_lines.append("\n" + "=" * 50)
        plain_lines.append(f"🔵 本週藍燈手動檢視快速連結（共 {len(manual_sources):,} 個來源）")
        for m in manual_sources:
            m_region = html.escape(str(m.get("region", "")))
            m_name = html.escape(str(m.get("name", "")))
            m_url = html.escape(str(m.get("url", "")), quote=True)
            m_note = html.escape(str(m.get("note", "")))
            m_label = html.escape(str(m.get("label", "前往官方公告頁 ↗")))
            manual_items_html.append(
                '<li style="margin-bottom:8px;line-height:1.5;">'
                f'<span style="color:#0369A1;font-weight:bold;">【{m_region}】{m_name}</span>：'
                f'<a href="{m_url}" target="_blank" rel="noopener noreferrer" '
                f'style="color:#0284C7;font-weight:bold;text-decoration:underline;">{m_label}</a>'
                f'<div style="font-size:12px;color:#64748B;margin-top:2px;">{m_note}</div>'
                '</li>'
            )
            plain_lines.append(f"  - 【{m.get('region')}】{m.get('name')}：{m.get('url')}（{m.get('note')}）")

        manual_block_html = (
            '<div style="margin-top:20px;padding:14px 16px;background:#F0F9FF;'
            'border:1px solid #BAE6FD;border-left:4px solid #0284C7;border-radius:8px;">'
            f'<div style="font-size:14px;font-weight:bold;color:#0369A1;margin-bottom:6px;">'
            f'🔵 本週藍燈手動檢視快速連結（共 {len(manual_sources):,} 個來源）</div>'
            '<div style="font-size:12px;color:#475569;margin-bottom:10px;">'
            '以下官方網站目前設有瀏覽器驗證或防爬機制，系統每週僅做單次禮貌探測並保留歷史基準，建議點擊直達連結快速巡查：</div>'
            f'<ul style="margin:0;padding-left:18px;font-size:13px;color:#1E293B;">{"".join(manual_items_html)}</ul>'
            '</div>'
        )

    safe_dashboard_url = html.escape(DASHBOARD_URL, quote=True)
    cta_html = (
        '<div style="margin:16px 0 18px 0;padding:14px 16px;background:#F0F9FF;'
        'border:1px solid #BAE6FD;border-radius:8px;text-align:center;">'
        f'<a href="{safe_dashboard_url}" target="_blank" rel="noopener noreferrer" '
        'style="display:inline-block;background-color:#0369A1;color:#FFFFFF;'
        'font-size:14px;font-weight:bold;text-decoration:none;padding:11px 22px;'
        'border-radius:8px;letter-spacing:0.3px;">'
        '開啟線上互動儀表板（檢視完整動態與下載 PDF）</a>'
        '<div style="margin-top:8px;font-size:12px;color:#475569;word-break:break-all;">'
        f'線上儀表板網址：<a href="{safe_dashboard_url}" target="_blank" rel="noopener noreferrer" '
        f'style="color:#0369A1;text-decoration:underline;">{safe_dashboard_url}</a>'
        '</div>'
        '</div>'
    )

    html_body = (
        '<!DOCTYPE html><html><head><meta charset="utf-8"></head>'
        '<body style="font-family:Microsoft JhengHei,Segoe UI,sans-serif;'
        'max-width:720px;margin:0 auto;padding:16px;color:#1E293B;">'
        f'<h2 style="color:#0F172A;border-bottom:2px solid #0284C7;padding-bottom:8px;margin-bottom:0;">'
        f'國際化學品法規與趨勢監測快報（{today_label}）</h2>'
        f'{cta_html}'
        f'<p style="font-size:14px;color:#475569;margin-top:0;">本次巡查涵蓋 <b>{region_cnt} 大板塊、共 {total_source_count:,} 個國際官方監測來源</b>，'
        f'共偵測到 <b>{len(sorted_rows):,}</b> 筆有效法規動態'
        f'（🔴 紅色警示 <b>{red_cnt:,}</b> 筆、🟡 黃色關注 <b>{yel_cnt:,}</b> 筆），紅色警示已置頂排列。<br>'
        f'<span style="font-size:13px;color:#334155;"><b>本次命中來源：</b>{html.escape(source_summary)}</span></p>'
        f'{"".join(cards_html)}'
        f'{manual_block_html}'
        f'<p style="font-size:12px;color:#94A3B8;margin-top:20px;">本信件由國際化學品法規監測系統自動發送（每週一／週四例行巡查｜監測 {total_source_count:,} 個國際官方來源）。</p>'
        '</body></html>'
    )

    return subject, "\n".join(plain_lines), html_body


def send_gmail_alert(
    rows: list[dict],
    is_test: bool = False,
    manual_sources: list[dict] | None = None,
    total_source_count: int | None = None,
) -> None:
    if not rows:
        return

    load_dotenv(BASE_DIR / ".env", override=False)
    gmail_user = (os.getenv("GMAIL_USER") or "").strip()
    gmail_pass = (os.getenv("GMAIL_APP_PASSWORD") or "").replace(" ", "").strip()
    gmail_to = (os.getenv("GMAIL_TO") or gmail_user).strip()

    if not gmail_user or not gmail_pass or "請填" in gmail_pass or "請貼" in gmail_pass:
        print("\n[寄信提醒] 尚未設定 GMAIL_USER / GMAIL_APP_PASSWORD，本次略過寄信。", flush=True)
        return

    subject, plain_body, html_body = build_alert_email(
        rows,
        is_test=is_test,
        manual_sources=manual_sources,
        total_source_count=total_source_count,
    )

    recipients = [addr.strip() for addr in gmail_to.split(",") if addr.strip()]
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = gmail_user
    msg["To"] = ", ".join(recipients)
    msg.set_content(plain_body)
    msg.add_alternative(html_body, subtype="html")

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as smtp:
            smtp.login(gmail_user, gmail_pass)
            smtp.send_message(msg)
        print(f"\n✉️ 已成功發送 Gmail 快報通知至：{', '.join(recipients)}", flush=True)
    except Exception as exc:
        print(f"\n[寄信失敗] Gmail SMTP 連線或驗證異常：{exc}", flush=True)


def _dedup_url_key(src: str, url: str, upd: str = "") -> str:
    """以標準化 URL 作為主要去重鍵值（移除尾端斜線、追蹤參數與 http/https 差異，不依頁面更新日拆筆）。"""
    norm_u = normalize_url_for_dedup(url)
    if norm_u:
        return norm_u
    return f"__no_url__|{str(src or '').strip()}"


def _merge_duplicate_csv_rows(existing: dict, incoming: dict) -> dict:
    """同標準化 URL 重複時的原地合併策略：保留最高分級、最新巡查時間與資訊最完整的摘要／日期。"""
    ex_major = str(existing.get("分級", "")).strip() == "重大"
    in_major = str(incoming.get("分級", "")).strip() == "重大"
    ex_summary = str(existing.get("中文摘要", "") or "").strip()
    in_summary = str(incoming.get("中文摘要", "") or "").strip()
    ex_crawl = str(existing.get("巡查時間", "") or "").strip()
    in_crawl = str(incoming.get("巡查時間", "") or "").strip()

    # 決定主體欄位（標題、摘要、分級、細分類、建議處置）以哪一筆為主：
    # 1. 「重大」優先於「重要」；2. 同級下資訊較完整者（摘要更完整）優先；3. 同等完整時取最新巡查時間
    if in_major != ex_major:
        winner = dict(incoming if in_major else existing)
        other = existing if in_major else incoming
    elif len(in_summary) != len(ex_summary):
        winner = dict(incoming if len(in_summary) > len(ex_summary) else existing)
        other = existing if len(in_summary) > len(ex_summary) else incoming
    else:
        winner = dict(incoming if in_crawl >= ex_crawl else existing)
        other = existing if in_crawl >= ex_crawl else incoming

    # 巡查時間一律保留最新
    if in_crawl > str(winner.get("巡查時間", "") or ""):
        winner["巡查時間"] = in_crawl
    elif ex_crawl > str(winner.get("巡查時間", "") or ""):
        winner["巡查時間"] = ex_crawl

    # 頁面更新時間優先保留較新之合法日期（避免被較舊日期或「未標註」覆蓋）
    w_upd = str(winner.get("頁面更新時間", "") or "").strip()
    o_upd = str(other.get("頁面更新時間", "") or "").strip()
    if o_upd and o_upd != "未標註":
        if (not w_upd) or w_upd == "未標註" or o_upd > w_upd:
            winner["頁面更新時間"] = o_upd

    # 保留有效法規生效日期
    if not str(winner.get("法規生效日期", "") or "").strip() and str(other.get("法規生效日期", "") or "").strip():
        winner["法規生效日期"] = str(other.get("法規生效日期", "")).strip()

    # 重大案件確保保留較完整的研析建議；重要案件清空建議欄位
    if winner.get("分級") == "重大":
        if len(str(other.get("建議處置", "") or "").strip()) > len(str(winner.get("建議處置", "") or "").strip()):
            winner["建議處置"] = str(other.get("建議處置", "")).strip()
    else:
        winner["建議處置"] = ""

    return winner


def ensure_csv_schema(path: Path, state: dict) -> None:
    if not path.exists():
        return
    from build_pages import normalize_chem_terms

    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            return
        old_rows = list(reader)

    today_str = today_taipei_str()
    migrated_rows: list[dict] = []
    seen_url_idx: dict[str, int] = {}
    seen_title_idx: dict[tuple[str, str], int] = {}
    for r in old_rows:
        lv = str(r.get("分級", "")).strip()
        if lv not in ("重大", "重要"):
            continue
        url = str(r.get("網址", "") or "").strip()
        title = normalize_chem_terms(str(r.get("頁面標題", "") or "").strip())
        if is_static_nav_page(url, title):
            continue
        st_info = state.get(url) if isinstance(state.get(url), dict) else {}

        eff_date = (
            extract_iso_date(str(r.get("法規生效日期") or r.get("effective_date") or ""))
            or extract_iso_date(str(st_info.get("effective_date") or ""))
        )

        # 依序候選發布／更新日期，任何大於今日的未來日期一律搬移至「法規生效日期」，嚴禁混入「頁面更新時間」
        raw_candidates = [
            str(r.get("頁面更新時間") or "").strip(),
            str(st_info.get("page_updated") or "").strip(),
            str(st_info.get("lastmod") or "").strip(),
            extract_iso_date(url),
        ]
        page_upd = ""
        for cand in raw_candidates:
            if not cand or cand == "未標註":
                continue
            pub_iso, fut_iso = sanitize_published_date(cand, today_str)
            if fut_iso:
                if not eff_date:
                    eff_date = fut_iso
                continue
            if pub_iso:
                page_upd = pub_iso
                break
        if not page_upd:
            page_upd = "未標註"

        summary = normalize_chem_terms(str(r.get("中文摘要", "") or ""))
        sub_cat = str(r.get("細分類", "")).strip()
        if sub_cat not in ALL_VALID_SUBS:
            sub_cat = infer_sub_category(lv, title, summary)
        crawl_time = r.get("巡查時間") or r.get("日期") or ""
        src = normalize_chem_terms(str(r.get("來源機構") or "斯德哥爾摩公約").strip())
        action_val = normalize_chem_terms(str(r.get("建議處置", "") or "").strip()) if lv == "重大" else ""

        row_obj = {
            "頁面更新時間": page_upd,
            "法規生效日期": eff_date,
            "來源機構": src,
            "頁面標題": title,
            "網址": url,
            "變更類型": r.get("變更類型", ""),
            "分級": lv,
            "細分類": sub_cat,
            "中文摘要": summary,
            "建議處置": action_val,
            "巡查時間": crawl_time,
        }
        u_key = _dedup_url_key(src, url)
        t_norm = normalize_text(title).lower()
        t_key = (src, t_norm)
        dup_idx = seen_url_idx.get(u_key) if url else None
        if dup_idx is None and t_norm:
            dup_idx = seen_title_idx.get(t_key)

        if dup_idx is not None:
            merged = _merge_duplicate_csv_rows(migrated_rows[dup_idx], row_obj)
            migrated_rows[dup_idx] = merged
            if url:
                seen_url_idx[u_key] = dup_idx
            m_tnorm = normalize_text(str(merged.get("頁面標題", ""))).lower()
            if m_tnorm:
                seen_title_idx[(src, m_tnorm)] = dup_idx
            continue

        new_idx = len(migrated_rows)
        migrated_rows.append(row_obj)
        if url:
            seen_url_idx[u_key] = new_idx
        if t_norm:
            seen_title_idx[t_key] = new_idx

    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_HEADERS)
        writer.writeheader()
        writer.writerows(migrated_rows)


def append_to_csv(path: Path, rows: list[dict], state: dict) -> list[dict]:
    from build_pages import normalize_chem_terms

    ensure_csv_schema(path, state)
    today_str = today_taipei_str()
    all_rows: list[dict] = []
    seen_url_idx: dict[str, int] = {}
    seen_title_idx: dict[tuple[str, str], int] = {}
    if path.exists():
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                idx = len(all_rows)
                all_rows.append(dict(r))
                src = str(r.get("來源機構", "")).strip()
                url = str(r.get("網址", "")).strip()
                title_norm = normalize_text(str(r.get("頁面標題", ""))).lower()
                if url:
                    seen_url_idx[_dedup_url_key(src, url)] = idx
                if title_norm:
                    seen_title_idx[(src, title_norm)] = idx

    saved_rows: list[dict] = []
    modified = False
    for r in rows:
        row_copy = dict(r)
        src = normalize_chem_terms(str(row_copy.get("來源機構", "")).strip())
        row_copy["來源機構"] = src
        url = str(row_copy.get("網址", "")).strip()
        raw_upd = str(row_copy.get("頁面更新時間", "")).strip()
        eff_val = extract_iso_date(str(row_copy.get("法規生效日期") or ""))
        pub_iso, fut_iso = sanitize_published_date(raw_upd, today_str)
        if fut_iso:
            if not eff_val:
                eff_val = fut_iso
            upd = "未標註"
        else:
            upd = pub_iso or "未標註"
        row_copy["頁面更新時間"] = upd
        row_copy["法規生效日期"] = eff_val
        row_copy["頁面標題"] = normalize_chem_terms(str(row_copy.get("頁面標題", "")).strip())
        row_copy["中文摘要"] = normalize_chem_terms(str(row_copy.get("中文摘要", "")).strip())
        row_copy["建議處置"] = (
            normalize_chem_terms(str(row_copy.get("建議處置", "")).strip())
            if row_copy.get("分級") == "重大"
            else ""
        )

        raw_title = row_copy["頁面標題"]
        if is_static_nav_page(url, raw_title):
            continue
        title_norm = normalize_text(raw_title).lower()
        u_key = _dedup_url_key(src, url)
        t_key = (src, title_norm)

        dup_idx = seen_url_idx.get(u_key) if url else None
        if dup_idx is None and title_norm:
            dup_idx = seen_title_idx.get(t_key)

        if dup_idx is not None:
            merged = _merge_duplicate_csv_rows(all_rows[dup_idx], row_copy)
            if merged != all_rows[dup_idx]:
                all_rows[dup_idx] = merged
                modified = True
            continue

        new_idx = len(all_rows)
        all_rows.append(row_copy)
        if url:
            seen_url_idx[u_key] = new_idx
        if title_norm:
            seen_title_idx[t_key] = new_idx
        saved_rows.append(row_copy)
        modified = True

    if modified:
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=CSV_HEADERS)
            writer.writeheader()
            writer.writerows(all_rows)
    return saved_rows


def run_ai_analysis(changes: list[dict], state: dict) -> tuple[list[dict], dict]:
    ai_stats: dict = {
        "changed_pages_detected": len(changes),
        "ai_attempted": len(changes),
        "ai_succeeded": 0,
        "ai_irrelevant_filtered": 0,
        "ai_no_substantive_filtered": 0,
        "ai_relevant_matched": 0,
        "ai_archived": 0,
        "ai_failed": 0,
        "completion_rate": 100.0,
        "failures": [],
    }
    if not changes:
        print("\n本次無任何新變更需要 AI 分析。", flush=True)
        return [], ai_stats

    load_dotenv(BASE_DIR / ".env", override=False)
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key or "請貼上" in api_key or "貼這裡" in api_key:
        print("\n[提醒] 尚未填入有效的 GEMINI_API_KEY，本次略過 AI 判讀。", flush=True)
        ai_stats["ai_failed"] = len(changes)
        ai_stats["completion_rate"] = 0.0
        ai_stats["failures"] = [
            {
                "source": item.get("source", ""),
                "title": item.get("title", ""),
                "url": item.get("url", ""),
                "reason": "未設定有效的 GEMINI_API_KEY",
            }
            for item in changes[:10]
        ]
        return [], ai_stats

    client = genai.Client(api_key=api_key, http_options=dict(api_version="v1beta"))
    tw_baseline = load_tw_baseline()
    gap_cache = load_tw_gap_cache()
    gap_cache_dirty = False
    crawl_time_str = now_taipei().strftime("%Y-%m-%d %H:%M")
    csv_rows: list[dict] = []

    print(f"\n========== 啟動 Gemini AI 法規判讀（共 {len(changes)} 筆變更）==========", flush=True)
    for idx, item in enumerate(changes, start=1):
        if idx > 1:
            time.sleep(AI_DELAY)
        print(f"[AI {idx}/{len(changes)}] ({item['source']}) {item['title']}", flush=True)
        try:
            ai_res = analyze_with_gemini(client, item, tw_baseline=tw_baseline)
            ai_stats["ai_succeeded"] += 1
            if ai_res["level"] not in ("重大", "重要"):
                ai_stats["ai_irrelevant_filtered"] += 1
                if ai_res["level"] == "無實質法規異動":
                    ai_stats["ai_no_substantive_filtered"] += 1
                    reason_hint = ai_res.get("filter_reason") or ai_res.get("summary") or "僅為版面微調或重述既有法規"
                    print(f"    ▶ [過濾｜無實質法規異動] {reason_hint}，已略過不產出警報。", flush=True)
                else:
                    print("    ▶ [過濾] 與核心化學品法規主題無關或屬一般例行資訊，已略過歸檔。", flush=True)
                continue

            ai_stats["ai_relevant_matched"] += 1
            today_str = today_taipei_str()
            known_pub, known_fut = sanitize_published_date(item.get("known_date") or "", today_str)
            page_updated = ai_res.get("published_date") or known_pub or "未標註"
            effective_date = (
                ai_res.get("effective_date")
                or extract_iso_date(item.get("known_effective_date") or "")
                or known_fut
                or ""
            )
            orig_title = str(item.get("title") or "").strip()
            zh_title = str(ai_res.get("zh_title") or "").strip()
            display_title = format_mandatory_zh_title(zh_title, orig_title, ai_res["summary"])
            eff_log = f"｜生效日期：{effective_date}" if effective_date else ""

            # 第二階段 Layer 1：100% 確定性國內落差比對
            phase2_fields = {
                "mentioned_cas": ai_res.get("mentioned_cas") or [],
                "chemical_group": ai_res.get("chemical_group") or [],
                "intl_restricted_uses": ai_res.get("intl_restricted_uses") or [],
                "intl_use_tags": ai_res.get("intl_use_tags") or [],
                "intl_limits": ai_res.get("intl_limits"),
            }
            rec_meta = {
                "source": item.get("source", ""),
                "title": display_title,
                "summary": ai_res.get("summary", ""),
                "sub_category": ai_res.get("sub_category", ""),
            }
            tw_gap_assessment = evaluate_tw_gap(phase2_fields, tw_baseline, record_meta=rec_meta) if tw_baseline else {
                "status": "OTHER_REGULATIONS_WATCH",
                "status_label": TW_GAP_STATUS_LABELS["OTHER_REGULATIONS_WATCH"],
                "is_group_case": len(phase2_fields.get("mentioned_cas") or []) == 0,
                "match_basis": "none",
                "matched_cas": [],
                "unmatched_cas": [],
                "tw_matched_ids": [],
                "tw_matched_substances": [],
                "group_tw_coverage": [],
                "inter_ministerial_alerts": [],
            }

            # 第二階段 Layer 2：針對命中臺灣列管物質之案件執行雙語條文語意對照（省額度）
            use_gap_diff = None
            if tw_baseline and tw_gap_assessment.get("tw_matched_ids"):
                time.sleep(AI_DELAY)
                try:
                    use_gap_diff = analyze_use_gap_diff_with_gemini(
                        client,
                        {
                            "source": item["source"],
                            "title": display_title,
                            "page_updated": page_updated,
                            "effective_date": effective_date,
                            "summary": ai_res["summary"],
                            "cached_text": item.get("diff_text") or item.get("text") or "",
                        },
                        phase2_fields,
                        tw_gap_assessment,
                        tw_baseline,
                    )
                except Exception as l2_exc:
                    print(f"    [警告] Layer 2 雙語條文比對失敗（已保留 Layer 1 結果）：{l2_exc}", flush=True)

            phase2_payload = {
                **phase2_fields,
                "tw_gap_assessment": tw_gap_assessment,
                "use_gap_diff": use_gap_diff,
                "assessed_at": now_taipei().isoformat(timespec="seconds"),
            }
            rec_gap_key = make_record_gap_key(item["url"], page_updated, display_title)
            gap_cache["records"][rec_gap_key] = phase2_payload
            gap_cache_dirty = True

            st_entry = state.get(item["url"])
            if isinstance(st_entry, dict):
                st_entry["phase2_gap"] = phase2_payload
                by_key = st_entry.get("phase2_gap_by_key")
                if not isinstance(by_key, dict):
                    by_key = {}
                    st_entry["phase2_gap_by_key"] = by_key
                by_key[rec_gap_key] = phase2_payload

            gap_badge = {
                "CONVENTION_ADOPTED": "🔴",
                "US_EU_LISTED_REVIEW": "🟡",
                "OTHER_REGULATIONS_WATCH": "⚪",
                "CONVENTION_DELIBERATION": "🔵",
            }.get(
                tw_gap_assessment.get("status", ""), "⚪"
            )
            print(
                f"    ▶ 發布/更新：{page_updated}{eff_log}｜分級：【{ai_res['level']} > {ai_res['sub_category']}】\n"
                f"    ▶ 國內落差：{gap_badge} {tw_gap_assessment.get('status_label')}｜CAS={phase2_fields['mentioned_cas']}｜命中={tw_gap_assessment.get('tw_matched_ids')}\n"
                f"    ▶ 標題：{display_title}\n"
                f"    ▶ 摘要：{ai_res['summary']}\n"
                f"    ▶ 建議：{ai_res['action_suggestion']}",
                flush=True,
            )
            csv_rows.append(
                {
                    "頁面更新時間": page_updated,
                    "法規生效日期": effective_date,
                    "來源機構": item["source"],
                    "頁面標題": display_title,
                    "網址": item["url"],
                    "變更類型": item["change_types"],
                    "分級": ai_res["level"],
                    "細分類": ai_res["sub_category"],
                    "中文摘要": ai_res["summary"],
                    "建議處置": ai_res["action_suggestion"],
                    "巡查時間": crawl_time_str,
                }
            )
        except Exception as exc:
            ai_stats["ai_failed"] += 1
            ai_stats["failures"].append(
                {
                    "source": item.get("source", ""),
                    "title": item.get("title", ""),
                    "url": item.get("url", ""),
                    "reason": f"{type(exc).__name__}: {str(exc)[:180]}",
                }
            )
            print(f"    [警告] AI 分析失敗：{exc}", flush=True)

    ai_stats["completion_rate"] = round(
        (ai_stats["ai_succeeded"] / len(changes)) * 100.0, 1
    )

    if gap_cache_dirty:
        save_tw_gap_cache(TW_GAP_CACHE_PATH, gap_cache)

    if csv_rows:
        saved_rows = append_to_csv(ARCHIVE_PATH, csv_rows, state)
        ai_stats["ai_archived"] = len(saved_rows)
        skipped_dup = len(csv_rows) - len(saved_rows)
        if skipped_dup:
            print(f"    [重複過濾] 已略過 {skipped_dup} 筆既有重複紀錄。", flush=True)
        if saved_rows:
            print(f"\n已將 {len(saved_rows)} 筆有效法規動態歸檔至 {ARCHIVE_PATH}", flush=True)
        return saved_rows, ai_stats
    return [], ai_stats


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    no_mail = "--no-mail" in sys.argv

    if "--test-mail" in sys.argv:
        sample = [
            {
                "頁面更新時間": now_taipei().strftime("%Y-%m-%d"),
                "來源機構": "澳洲工業化學品署 AICIS",
                "頁面標題": "【系統測試】PFAS introduction and use in Australia draft evaluation",
                "網址": "https://www.industrialchemicals.gov.au/news-and-notices",
                "變更類型": "寄信功能測試",
                "分級": "重大",
                "細分類": "PFAS管制清單更新",
                "中文摘要": "此為國際法規監測系統之 Gmail 自動通知測試信件，確認澳洲與韓國來源標籤與紅色警示置頂正常。",
                "建議處置": "收到此信即代表雲端與本機寄信模組皆已設定成功。",
                "巡查時間": now_taipei().strftime("%Y-%m-%d %H:%M"),
            },
            {
                "頁面更新時間": now_taipei().strftime("%Y-%m-%d"),
                "來源機構": "韓國化學物質安全院 NICS",
                "頁面標題": "【系統測試】韓國 NICS 化學物質危害審查結果修訂行政預告｜화학물질의 유해성심사결과 일부개정안 행정예고",
                "網址": "https://nics.mcee.go.kr/sub.do?menuId=36",
                "變更類型": "寄信功能測試",
                "分級": "重要",
                "細分類": "公眾諮詢",
                "中文摘要": "韓國 NICS 發布化學物質危害審查結果修訂行政預告，公開徵求意見。",
                "建議處置": "",
                "巡查時間": now_taipei().strftime("%Y-%m-%d %H:%M"),
            },
        ]
        send_gmail_alert(sample, is_test=True)
        return

    sources = load_sources()
    old_state = load_state(STATE_PATH)
    prev_health = load_health(HEALTH_PATH)
    prev_health_sources: dict = (
        prev_health.get("sources") if isinstance(prev_health.get("sources"), dict) else {}
    )

    # 計算各來源於既有 site_state.json 的歷史基準頁數（供首次健康度比對備援）
    old_state_counts: dict[str, int] = {}
    for info in old_state.values():
        if isinstance(info, dict) and info.get("source"):
            s_key = str(info["source"])
            old_state_counts[s_key] = old_state_counts.get(s_key, 0) + 1

    all_pages: dict[str, dict] = {}
    all_texts: dict[str, str] = {}
    total_failures = 0
    changes_for_ai: list[dict] = []
    source_stats: list[tuple[str, int, int, int, str, str]] = []
    source_health_map: dict[str, dict] = {}
    run_checked_at = now_taipei().strftime("%Y-%m-%d %H:%M")

    def _is_in_cooldown(prev_entry: dict) -> tuple[bool, str]:
        raw_until = str(prev_entry.get("cooldown_until") or "").strip()
        if not raw_until:
            return False, ""
        dt_until = parse_taipei_dt(raw_until)
        if dt_until is None:
            return False, ""
        return now_taipei() < dt_until, raw_until

    def _build_blue_manual_entry(
        *,
        src_name: str,
        mode: str,
        prev_success_cnt: int,
        http_status: int | None,
        diagnosis: str,
        diagnosis_reason: str,
        cooldown_until: str,
        last_probe_at: str,
        fallback_manual_note: str,
    ) -> dict:
        reason_text = diagnosis_reason or fallback_manual_note or "防爬蟲或瀏覽器驗證限制"
        cd_date = cooldown_until[:10] if cooldown_until else ""
        note_parts = [reason_text]
        if cd_date:
            note_parts.append(f"冷卻至 {cd_date}")
        if last_probe_at:
            note_parts.append(f"最後探測：{last_probe_at}")
        final_note = "｜".join(note_parts)
        return {
            "source": src_name,
            "mode": mode,
            "fetch_channel": "manual_review",
            "status": "manual_review",
            "label": "手動檢視",
            "note": final_note,
            "http_status": http_status,
            "observed_count": 0,
            "prev_success_count": prev_success_cnt,
            "last_success_count": prev_success_cnt,
            "failure_count": 0,
            "errors": [],
            "diagnosis": diagnosis or "anti_bot_block",
            "diagnosis_reason": reason_text,
            "cooldown_until": cooldown_until,
            "last_direct_probe_at": last_probe_at,
            "checked_at": run_checked_at,
        }

    def _degrade_to_blue_manual(
        *,
        src: dict,
        mode: str,
        prev_success_cnt: int,
        direct_http_status: int | None,
        diagnosis: str,
        diagnosis_reason: str,
        cooldown_until: str,
        last_probe_at: str,
    ) -> dict:
        """純官方兩層架構：無官方 Feed/API 且直連受阻時，維持防戳熔斷（7 天冷卻期）並自動降級為藍燈手動檢視。"""
        src_name = src["name"]
        blue_entry = _build_blue_manual_entry(
            src_name=src_name,
            mode=mode,
            prev_success_cnt=prev_success_cnt,
            http_status=direct_http_status,
            diagnosis=diagnosis,
            diagnosis_reason=diagnosis_reason,
            cooldown_until=cooldown_until,
            last_probe_at=last_probe_at,
            fallback_manual_note=str(src.get("manual_note") or ""),
        )
        print(
            f"  [防戳熔斷｜降級藍燈] 【{src_name}】無可用官方自動化介面且直連受阻，轉為「手動檢視」"
            f"（{blue_entry['note']}），保留既有 {prev_success_cnt:,} 頁基準。",
            flush=True,
        )
        return blue_entry

    def _queue_changes_for_ai(src_name: str, pages: dict[str, dict], texts: dict[str, str]) -> None:
        src_changes = detect_changes(old_state, pages, texts)
        src_changes.sort(key=lambda c: c.get("known_date") or "", reverse=True)
        if len(src_changes) > 10:
            print(
                f"  [基準保護] 【{src_name}】本次偵測到 {len(src_changes)} 頁新基準，"
                "先抽樣最新前 3 頁送 AI 判讀，其餘直接寫入基準線。",
                flush=True,
            )
            changes_for_ai.extend(src_changes[:3])
        else:
            changes_for_ai.extend(src_changes)

    for src in sources:
        src_name = src["name"]
        mode = src.get("mode", "crawl")
        prev_rec = prev_health_sources.get(src_name) if isinstance(prev_health_sources.get(src_name), dict) else {}
        prev_mode = str(prev_rec.get("mode") or "")
        prev_channel = str(prev_rec.get("fetch_channel") or "")
        prev_validators = prev_rec.get("entry_validators") if isinstance(prev_rec.get("entry_validators"), dict) else {}
        cur_prefixes_sig = hashlib.sha256(
            json.dumps(sorted(src.get("allowed_prefixes") or []), ensure_ascii=False).encode("utf-8")
        ).hexdigest()[:12]
        prev_prefixes_sig = str(prev_rec.get("prefixes_sig") or "")
        if (mode == "sitemap" and prev_prefixes_sig != cur_prefixes_sig) or str(prev_rec.get("status") or "") in ("warning", "error"):
            prev_validators = {}
        raw_prev_success = int(prev_rec.get("last_success_count") or old_state_counts.get(src_name, 0) or 0)
        # 若切換了抓取模式（例如升級為官方 rss/api），當次不以舊頁數誤判 50% 數量驟減
        mode_switched = bool(prev_mode and prev_mode != mode)
        prev_success_cnt = 0 if mode_switched else raw_prev_success

        # 純手動檢視模式：不發送自動請求
        if mode == "manual":
            manual_note = str(src.get("manual_note") or "需人工檢視官方公告頁")
            print(
                f"\n>>> [手動檢視模式] 【{src_name}】已停止自動請求（保留既有 {raw_prev_success:,} 頁基準）",
                flush=True,
            )
            health_entry = _build_blue_manual_entry(
                src_name=src_name,
                mode="manual",
                prev_success_cnt=raw_prev_success,
                http_status=None,
                diagnosis="manual",
                diagnosis_reason=manual_note,
                cooldown_until="",
                last_probe_at=str(prev_rec.get("last_direct_probe_at") or run_checked_at),
                fallback_manual_note=manual_note,
            )
            health_entry["prefixes_sig"] = cur_prefixes_sig
            source_health_map[src_name] = health_entry
            source_stats.append((src_name, 0, 0, 0, "手動檢視", health_entry["note"]))
            continue

        # 7 天冷卻期防戳保護：冷卻期間跳過直連探測，直接維持藍燈手動檢視與病因紀錄（官方 RSS / API 不受直連冷卻限制）
        in_cooldown, existing_cooldown_until = _is_in_cooldown(prev_rec)
        if in_cooldown and mode not in ("rss", "api"):
            prev_diag = str(prev_rec.get("diagnosis") or "anti_bot_block")
            prev_reason = str(prev_rec.get("diagnosis_reason") or src.get("manual_note") or "防爬蟲封鎖")
            prev_probe_at = str(prev_rec.get("last_direct_probe_at") or prev_rec.get("checked_at") or run_checked_at)
            prev_http = prev_rec.get("direct_http_status") or prev_rec.get("http_status")
            print(
                f"\n>>> [7天冷卻期｜跳過直連] 【{src_name}】冷卻至 {existing_cooldown_until}（原因：{prev_reason}），"
                "維持藍燈手動檢視，不發送直連請求。",
                flush=True,
            )
            health_entry = _degrade_to_blue_manual(
                src=src,
                mode=mode,
                prev_success_cnt=raw_prev_success,
                direct_http_status=prev_http,
                diagnosis=prev_diag,
                diagnosis_reason=prev_reason,
                cooldown_until=existing_cooldown_until,
                last_probe_at=prev_probe_at,
            )
            health_entry["prefixes_sig"] = cur_prefixes_sig
            source_health_map[src_name] = health_entry
            source_stats.append((src_name, 0, 0, 0, health_entry["label"], health_entry["note"]))
            continue

        # 純官方兩層架構：第一順位官方 RSS/API → 第二順位官方直連（支援 ETag / 304 條件式請求）
        try:
            if mode == "rss":
                pages, texts, failures, diag = crawl_via_rss(
                    src, old_state, prev_validators=prev_validators, prev_success_cnt=prev_success_cnt
                )
            elif mode == "api":
                pages, texts, failures, diag = crawl_via_api(
                    src, prev_validators=prev_validators, prev_success_cnt=prev_success_cnt
                )
            elif mode == "sitemap":
                pages, texts, failures, diag = crawl_via_sitemap(
                    src, old_state, prev_validators=prev_validators, prev_success_cnt=prev_success_cnt
                )
            elif mode == "board":
                pages, texts, failures, diag = crawl_via_board(
                    src, old_state=old_state, prev_validators=prev_validators, prev_success_cnt=prev_success_cnt
                )
            elif mode == "fixed_pages":
                pages, texts, failures, diag = crawl_via_fixed_pages(
                    src, old_state=old_state, prev_validators=prev_validators, prev_success_cnt=prev_success_cnt
                )
            elif mode == "probe_crawl":
                pages, texts, failures, diag = crawl_via_polite_probe(
                    src, prev_success_cnt, old_state=old_state, prev_validators=prev_validators
                )
            else:
                pages, texts, failures, diag = crawl_via_bfs(
                    src, old_state=old_state, prev_validators=prev_validators, prev_success_cnt=prev_success_cnt
                )
        except Exception as exc:
            print(f"  [嚴重異常] 【{src_name}】巡查過程中斷（已隔離不影響其他機構）：{exc}", flush=True)
            exc_diag = diagnose_exception(exc)
            pages, texts, failures = {}, {}, [src.get("rss_url") or src.get("sitemap_url") or src.get("start_url") or src_name]
            diag = {
                "entry_http_status": exc_diag["http_status"],
                "entry_errors": [
                    {
                        "url": src.get("rss_url") or src.get("sitemap_url") or src.get("start_url") or "",
                        "http_status": exc_diag["http_status"],
                        "error_type": exc_diag["error_type"],
                        "reason": exc_diag["reason"],
                    }
                ],
                "page_errors": [],
                "observed_count": 0,
                "fetch_channel": "official_rss" if mode == "rss" else ("official_api" if mode == "api" else "direct_html"),
                "circuit_broken": exc_diag["should_circuit_break"],
                "diagnosis": exc_diag["category"],
                "diagnosis_reason": exc_diag["reason"],
            }

        # 熔斷觸發（防爬蟲封鎖 / SPA 動態前端 / probe_manual_review）→ 寫入 7 天冷卻期並自動降級藍燈手動檢視
        is_circuit_broken = bool(diag.get("circuit_broken") or diag.get("probe_manual_review"))
        if is_circuit_broken:
            new_cooldown_until = (now_taipei() + timedelta(days=COOLDOWN_DAYS)).strftime("%Y-%m-%d %H:%M")
            diag_code = str(diag.get("diagnosis") or "anti_bot_block")
            diag_reason = str(diag.get("diagnosis_reason") or diag.get("probe_reason") or src.get("manual_note") or "防爬蟲封鎖")
            health_entry = _degrade_to_blue_manual(
                src=src,
                mode=mode,
                prev_success_cnt=raw_prev_success,
                direct_http_status=diag.get("entry_http_status"),
                diagnosis=diag_code,
                diagnosis_reason=diag_reason,
                cooldown_until=new_cooldown_until,
                last_probe_at=run_checked_at,
            )
            health_entry["prefixes_sig"] = cur_prefixes_sig
            source_health_map[src_name] = health_entry
            source_stats.append((src_name, 0, 0, 0, health_entry["label"], health_entry["note"]))
            continue

        cur_channel = str(diag.get("fetch_channel") or ("official_rss" if mode == "rss" else ("official_api" if mode == "api" else "direct_html")))
        effective_prev_cnt = 0 if (prev_channel and prev_channel != cur_channel) else prev_success_cnt

        health_entry = evaluate_source_health(
            source_name=src_name,
            mode=mode,
            observed_count=int(diag.get("observed_count", len(pages))),
            prev_success_count=effective_prev_cnt,
            entry_http_status=diag.get("entry_http_status"),
            entry_errors=diag.get("entry_errors") or [],
            page_errors=diag.get("page_errors") or [],
            checked_at=run_checked_at,
            fetch_channel=cur_channel,
            not_modified_entry=bool(diag.get("not_modified_entry", False)),
            not_modified_pages=int(diag.get("not_modified_pages", 0)),
            entry_validators=diag.get("entry_validators") or None,
            diagnosis=str(diag.get("diagnosis") or ""),
            diagnosis_reason=str(diag.get("diagnosis_reason") or ""),
            last_direct_probe_at=run_checked_at,
        )
        health_entry["prefixes_sig"] = cur_prefixes_sig
        source_health_map[src_name] = health_entry
        total_failures += len(failures)

        fetched_cnt = sum(1 for p in pages.values() if not p.get("baseline_only"))
        source_stats.append(
            (src_name, fetched_cnt, len(pages), len(failures), health_entry["label"], health_entry["note"])
        )

        # 異常保護：若本次發生連線異常（如 404 / 503 / Timeout）或抓取數量驟減超過 50%，保留上一次正常巡查基準
        if health_entry["status"] in ("error", "warning") and raw_prev_success > 0:
            print(
                f"  [異常保護] 【{src_name}】本次巡查判定為「{health_entry['label']}」（{health_entry['note']}），"
                f"保留上一次正常巡查之 {raw_prev_success:,} 頁基準紀錄，不覆蓋既有資料。",
                flush=True,
            )
            continue

        if pages:
            all_pages.update(pages)
            all_texts.update(texts)
            _queue_changes_for_ai(src_name, pages, texts)

    print("\n========== 多國巡查健康度總結 ==========", flush=True)
    for s_name, fetched_cnt, total_cnt, fail_cnt, h_label, h_note in source_stats:
        print(
            f"  - [{h_label}] {s_name}：實抓 {fetched_cnt:,} 頁（寫入基準 {total_cnt:,}｜失敗 {fail_cnt:,}）｜{h_note}",
            flush=True,
        )
    print(
        f"本次寫入基準頁面：{len(all_pages):,}｜失敗：{total_failures:,}｜送交 AI 判讀：{len(changes_for_ai):,}",
        flush=True,
    )
    print("========================================", flush=True)

    merged = dict(old_state)
    # 保留各頁面首次巡查日期 first_seen 與既有第二階段國內落差評估資料，並寫入最新基準
    for u_key, p_info in all_pages.items():
        prev_info = old_state.get(u_key)
        if isinstance(prev_info, dict):
            if prev_info.get("first_seen"):
                p_info["first_seen"] = prev_info["first_seen"]
            if "phase2_gap" in prev_info and "phase2_gap" not in p_info:
                p_info["phase2_gap"] = prev_info["phase2_gap"]
            if "phase2_gap_by_key" in prev_info and "phase2_gap_by_key" not in p_info:
                p_info["phase2_gap_by_key"] = prev_info["phase2_gap_by_key"]
        if not p_info.get("first_seen"):
            p_info["first_seen"] = extract_iso_date(str(p_info.get("last_checked") or "")) or today_taipei_str()
    merged.update(all_pages)
    sanitize_site_state_dates(merged)

    ensure_csv_schema(ARCHIVE_PATH, merged)
    new_valid_rows, ai_audit = run_ai_analysis(changes_for_ai, merged)

    health_payload = {
        "checked_at": run_checked_at,
        "sources": source_health_map,
        "ai_audit": ai_audit,
    }
    save_health(HEALTH_PATH, health_payload)
    print(f"已更新健康度稽核紀錄：{HEALTH_PATH}", flush=True)

    save_state(STATE_PATH, merged)
    print(f"已更新 {STATE_PATH}", flush=True)

    if new_valid_rows and not no_mail:
        manual_for_mail, total_src_cnt = _collect_manual_review_sources(sources, source_health_map)
        send_gmail_alert(
            new_valid_rows,
            is_test=False,
            manual_sources=manual_for_mail,
            total_source_count=total_src_cnt,
        )
    elif new_valid_rows and no_mail:
        print(
            f"\n[略過寄信] 已指定 --no-mail，本次共有 {len(new_valid_rows):,} 筆有效動態未發送 Email。",
            flush=True,
        )

    err_cnt = sum(1 for h in source_health_map.values() if h["status"] == "error")
    warn_cnt = sum(1 for h in source_health_map.values() if h["status"] == "warning")
    LOG_PATH.write_text(
        f"最後排程/執行完成時間：{now_taipei().strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"寫入基準頁面：{len(all_pages):,}｜失敗：{total_failures:,}｜新增有效動態：{len(new_valid_rows):,}｜"
        f"健康度異常：{err_cnt:,}｜數量驟減警告：{warn_cnt:,}｜AI 完整率：{ai_audit['completion_rate']}%\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()