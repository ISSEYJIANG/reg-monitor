"""將最新法規監測資料（sources.json / site_state.json / archive.csv）建置為 GitHub Pages 靜態資料檔與 PDF 摘要報表。"""

import copy
import csv
import json
import logging
import re
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

try:
    from zoneinfo import ZoneInfo

    TAIPEI_TZ = ZoneInfo("Asia/Taipei")
except Exception:
    TAIPEI_TZ = timezone(timedelta(hours=8))


def now_taipei() -> datetime:
    return datetime.now(TAIPEI_TZ)


def parse_to_taipei(raw: str) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    normalized = text.replace("Z", "+00:00") if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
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


def latest_taipei_str(raw_times: list[str], default: str = "尚未巡查") -> str:
    parsed = [dt for t in raw_times if (dt := parse_to_taipei(t)) is not None]
    if not parsed:
        return default
    return max(parsed).strftime("%Y-%m-%d %H:%M")

logging.getLogger("fontTools.subset").setLevel(logging.ERROR)

BASE_DIR = Path(__file__).resolve().parent
SOURCES_PATH = BASE_DIR / "sources.json"
STATE_PATH = BASE_DIR / "site_state.json"
HEALTH_PATH = BASE_DIR / "crawl_health.json"
ARCHIVE_PATH = BASE_DIR / "archive.csv"
TW_BASELINE_PATH = BASE_DIR / "tw_baseline.json"
TW_GAP_CACHE_PATH = BASE_DIR / "tw_gap_cache.json"
LOG_PATH = BASE_DIR / "last_run.log"
DOCS_DIR = BASE_DIR / "docs"
DATA_OUT_PATH = DOCS_DIR / "dashboard_data.json"
BASELINE_OUT_PATH = DOCS_DIR / "tw_baseline.json"
CSV_OUT_PATH = DOCS_DIR / "archive.csv"
PDF_OUT_PATH = DOCS_DIR / "reg_report.pdf"
NOJEKYLL_PATH = DOCS_DIR / ".nojekyll"

CAS_TOKEN_RE = re.compile(r"(?<!\d)(\d{2,7}-\d{2}-\d)(?!\d)")
TW_GAP_STATUS_LABELS: dict[str, str] = {
    "CONVENTION_ADOPTED": "核心公約決議・優先評估",
    "US_EU_LISTED_REVIEW": "美歐已管動態・用途限值覆核",
    "OTHER_REGULATIONS_WATCH": "各國與美歐新增管制・情報備查",
    "CONVENTION_DELIBERATION": "公約審議中／程序動態",
}

# 臺灣《毒管法》與國際公約（斯德哥爾摩公約／汞水俣公約）標準化學物質與公約中英文對照字典（雙層防護：Prompt 規範 + 確定性後處理）
TW_STANDARD_CHEM_GLOSSARY: list[dict[str, object]] = [
    {
        "canonical_zh": "汞水俣公約",
        "en_terms": ["Minamata Convention", "Minamata Convention on Mercury"],
        "wrong_zh": ["水銀公約", "省略「汞」字之水俣簡稱"],
    },
    {
        "canonical_zh": "陶斯松",
        "en_terms": ["chlorpyrifos"],
        "wrong_zh": ["伏滅松", "氯吡硫磷", "毒死蜱"],
    },
    {
        "canonical_zh": "多氯聯苯",
        "en_terms": ["PCBs", "polychlorinated biphenyls"],
        "wrong_zh": ["多氯本菲爾", "多氯聯笨"],
    },
    {
        "canonical_zh": "中鏈氯化石蠟",
        "en_terms": ["MCCPs", "medium-chain chlorinated paraffins"],
        "wrong_zh": [],
    },
    {
        "canonical_zh": "短鏈氯化石蠟",
        "en_terms": ["SCCPs", "short-chain chlorinated paraffins"],
        "wrong_zh": [],
    },
    {
        "canonical_zh": "長鏈全氟羧酸",
        "en_terms": ["LC-PFCAs", "long-chain perfluorocarboxylic acids"],
        "wrong_zh": [],
    },
    {
        "canonical_zh": "十溴二苯乙烷",
        "en_terms": ["DBDPE", "decabromodiphenyl ethane"],
        "wrong_zh": ["十溴二苯基乙烷"],
    },
    {
        "canonical_zh": "四溴鄰苯二甲酸雙（2-乙基己基）酯",
        "en_terms": ["TBPH", "bis(2-ethylhexyl) tetrabromophthalate"],
        "wrong_zh": [],
    },
    {
        "canonical_zh": "得克隆",
        "en_terms": ["Dechlorane Plus"],
        "wrong_zh": ["德克隆", "德克龍"],
    },
    {
        "canonical_zh": "甲氧滴滴涕",
        "en_terms": ["Methoxychlor"],
        "wrong_zh": [],
    },
    {
        "canonical_zh": "UV-328",
        "en_terms": ["UV-328"],
        "wrong_zh": [],
    },
]

_CHEM_POST_REPLACEMENTS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"伏滅松|氯吡硫磷|毒死蜱"), "陶斯松"),
    (re.compile(r"多氯本菲爾|多氯聯笨"), "多氯聯苯"),
    (re.compile(r"十溴二苯基乙烷"), "十溴二苯乙烷"),
    (re.compile(r"德克隆|德克龍"), "得克隆"),
    (re.compile(r"甲氧氯(?=\s*[（(]\s*methoxychlor)", re.IGNORECASE), "甲氧滴滴涕"),
    (re.compile(r"關於汞的水[俣俁]公約"), "汞水俣公約"),
    (re.compile(r"水銀公約"), "汞水俣公約"),
    (re.compile(r"(?<!汞)水[俣俁]公約"), "汞水俣公約"),
    (re.compile(r"汞{2,}水[俣俁]公約"), "汞水俣公約"),
]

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


def build_chem_glossary_prompt_block() -> str:
    """產出注入 LLM Prompt 之臺灣標準化學物質譯名強制對照表。"""
    lines = [
        "【臺灣標準化學物質譯名防護清單（必須嚴格遵守，嚴禁自行音譯或使用非標準譯名）】：",
    ]
    for entry in TW_STANDARD_CHEM_GLOSSARY:
        en_str = " / ".join(str(x) for x in entry["en_terms"])
        zh = str(entry["canonical_zh"])
        wrong = list(entry.get("wrong_zh") or [])
        ban_note = f"（嚴禁誤譯為「{'」、「'.join(wrong)}」）" if wrong else ""
        lines.append(f"- {en_str} → 「{zh}」{ban_note}")
    return "\n".join(lines)


def normalize_chem_terms(text: str) -> str:
    """確定性化學物質與公約譯名後處理校正（如伏滅松→陶斯松、多氯本菲爾→多氯聯苯、水銀公約／未冠汞字簡稱→汞水俣公約，並防疊字）。"""
    s = str(text or "")
    if not s:
        return s
    for pat, repl in _CHEM_POST_REPLACEMENTS:
        s = pat.sub(repl, s)
    return s

_CONVENTION_SOURCE_RE = re.compile(
    r"(?:斯德哥爾摩|stockholm|汞?水[俣俁]|水銀公約|minamata)",
    re.IGNORECASE,
)
_US_EU_SOURCE_RE = re.compile(
    r"(?:歐盟|歐洲化學品管理局|\becha\b|eur-lex|european\s+(?:commission|union)|美國|\bus\s*epa\b|federal\s+register|congress\.gov)",
    re.IGNORECASE,
)
_CONV_ADOPTED_EN_RE = re.compile(
    r"(?:"
    r"\b(?:entry|entered|enters|comes?|coming)\s+into\s+force\b"
    r"|\blisted\s+in\s+annex(?:\s+[a-d])?\b"
    r"|\badd(?:ed|ing)\s+[^\.;]{0,60}\bto\s+annex(?:\s+[a-d])?\b"
    r"|\bamendment(?:s)?\s+to\s+annex(?:\s+[a-d])?\b"
    r"|\bannex(?:\s+[a-d])?\s+amendment(?:s)?\b"
    r"|\badopt(?:ed|s)\s+(?:decision|amendment|listing|ban|phase[- ]?out|elimination|annex)\b"
    r"|\bdecision(?:s)?\s+adopted\b"
    r")",
    re.IGNORECASE,
)
_CONV_ADOPTED_ZH_RE = re.compile(
    r"(?:"
    r"(?:正式)?(?:列入|納入|增列(?:至|入)?)(?:公約)?附[件錄]"
    r"|(?:正式)?(?:增修|修訂|修正)(?:公約)?附[件錄]"
    r"|(?:正式)?(?:通過決議|決議通過|決議列入|決議增列|決議禁止|決議淘汰)"
    r"|(?:正式生效|修正案生效|附件生效|公約生效)"
    r")"
)
_CONV_STRONG_FINAL_RE = re.compile(
    r"(?:"
    r"\b(?:entry|entered|enters)\s+into\s+force\b"
    r"|\blisted\s+in\s+annex(?:\s+[a-d])?\b"
    r"|\badopt(?:ed|s)\s+amendment(?:s)?\s+to\s+annex(?:\s+[a-d])?\b"
    r"|(?:正式列入|正式納入|正式增列)(?:公約)?附[件錄]"
    r"|(?:修正案|附件|增修)正式生效"
    r")",
    re.IGNORECASE,
)
_CONV_DRAFT_ONLY_RE = re.compile(
    r"(?:\b(?:proposed?|proposal|draft|candidate|recommend(?:ed|ation)?|poprc)\b|提案|草案|建議列入|擬議|徵求意見)",
    re.IGNORECASE,
)
_CONV_PROCEDURAL_NEGATIVE_RE = re.compile(
    r"(?:"
    r"\b(?:preparations?|agenda|webinar|workshop|seminar|roundtable|newsletter|save\s+the\s+date|training|follow[- ]?up|work\s+programme|governing\s+board|observers?|call\s+for\s+information)\b"
    r"|資訊徵集|籌備|議程|會議預告|網路研討會|線上研討會|線上會議|研討會|圓桌會議|通訊|培訓|工作計畫|後續行動|管理委員會"
    r")",
    re.IGNORECASE,
)


def _is_core_convention_source(source: str) -> bool:
    return bool(_CONVENTION_SOURCE_RE.search(str(source or "")))


def _is_us_eu_source(source: str, region: str = "") -> bool:
    reg = str(region or "").strip()
    if reg in {"歐盟", "美國"}:
        return True
    return bool(_US_EU_SOURCE_RE.search(str(source or "")))


def _is_convention_adopted(title: str, summary: str, sub_category: str = "") -> bool:
    """從嚴判定斯德哥爾摩／汞水俣公約是否已達「正式通過決議／列入或增修附件／生效」門檻。"""
    text = f"{title or ''} {summary or ''}".strip()
    if not text:
        return False
    if _CONV_DRAFT_ONLY_RE.search(text):
        return False
    if _CONV_STRONG_FINAL_RE.search(text):
        return True
    if str(sub_category or "").strip() in {"會議預告", "公眾諮詢", "修法草案討論"}:
        return False
    if _CONV_PROCEDURAL_NEGATIVE_RE.search(text):
        return False
    return bool(_CONV_ADOPTED_EN_RE.search(text) or _CONV_ADOPTED_ZH_RE.search(text))


def classify_tw_gap_status(
    *,
    source: str,
    title: str = "",
    summary: str = "",
    sub_category: str = "",
    region: str = "",
    mentioned_cas: list[str] | None = None,
    tw_matched_ids: list[str] | None = None,
    group_tw_coverage: list[dict] | None = None,
) -> tuple[str, str]:
    """依四分類互斥優先序判定國內落差狀態，回傳 (status, match_basis)。

    優先序：
      1. CONVENTION_ADOPTED：斯德哥爾摩／汞水俣公約且已正式定案（不論國內列管與否）
      2. US_EU_LISTED_REVIEW：歐盟／美國來源且命中臺灣《毒管法》列管清單（單一 CAS 或臺灣已列管家族群組）
      3. CONVENTION_DELIBERATION：斯德哥爾摩／汞水俣公約但屬審議中／程序性公告
      4. OTHER_REGULATIONS_WATCH：美歐未列管動態及其他各國管制情報
    """
    cas_list = mentioned_cas or []
    matched_ids = tw_matched_ids or []
    grp_cov = group_tw_coverage or []

    has_cas_hit = bool(matched_ids)
    has_group_hit = any(int(g.get("total_count") or 0) > 0 for g in grp_cov)
    # 若明確鎖定單一 CAS 且未命中臺灣清單（如 1-BP 106-94-5），不因寬泛家族名稱誤判為已列管
    is_tw_listed_hit = has_cas_hit or (has_group_hit and len(cas_list) != 1)
    match_basis = "cas" if has_cas_hit else ("group" if is_tw_listed_hit else "none")

    if _is_core_convention_source(source):
        if _is_convention_adopted(title, summary, sub_category):
            return "CONVENTION_ADOPTED", match_basis
        return "CONVENTION_DELIBERATION", match_basis

    if _is_us_eu_source(source, region) and is_tw_listed_hit:
        return "US_EU_LISTED_REVIEW", match_basis

    return "OTHER_REGULATIONS_WATCH", match_basis


def _validate_cas(cas: str) -> bool:
    s = str(cas or "").strip()
    if not s or not re.fullmatch(r"\d{2,7}-\d{2}-\d", s):
        return False
    digits = s.replace("-", "")
    check_digit = int(digits[-1])
    body = digits[:-1]
    checksum = sum(int(d) * (idx + 1) for idx, d in enumerate(reversed(body)))
    return (checksum % 10) == check_digit


def _normalize_text_compact(val: str) -> str:
    return re.sub(r"\s+", " ", str(val or "")).strip()


def _normalize_url_for_gap_key(url: str) -> str:
    """標準化 URL：統一 https、小寫主機、移除結尾斜線、過濾無關追蹤參數與常見預設首頁路徑。"""
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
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
        path = re.sub(r"/{2,}", "/", parsed.path or "").rstrip("/")
        if path.lower() in {"", "/index.html", "/index.htm", "/index.php", "/index.asp", "/index.aspx", "/default.aspx", "/home", "/home.html", "/main.do", "/index.do"} or re.fullmatch(r"/home/tabid/\d+/default\.aspx", path.lower()):
            norm_path = ""
        else:
            norm_path = path
        return urlunparse(("https", host, norm_path, "", query, ""))
    except Exception:
        return raw.lower()


def make_record_gap_key(url: str, page_updated: str = "", title: str = "") -> str:
    norm_u = _normalize_url_for_gap_key(url)
    upd = str(page_updated or "").strip()
    if upd == "未標註":
        upd = ""
    title_sig = _normalize_text_compact(title).lower()[:80]
    return f"{norm_u}|{upd}|{title_sig}"


def _format_compact_tw_id(tw_id: str) -> str:
    return re.sub(r"^(?:TOX|CON)-", "", str(tw_id or "").strip(), flags=re.IGNORECASE)


def _compact_regulatory_tier(tier: str) -> str:
    s = str(tier or "").strip()
    return re.sub(r"（(?:第一至三類正面表列|僅第四類)）", "", s).strip()


def _has_prohibited_clause(sub: dict) -> bool:
    return bool(str(sub.get("prohibited_uses_raw") or "").strip())


def _has_permitted_clause(sub: dict) -> bool:
    if str(sub.get("permitted_uses_raw") or "").strip():
        return True
    items = sub.get("permitted_uses_items")
    return isinstance(items, list) and len(items) > 0


TW_ID_INLINE_RE = re.compile(r"(?<![A-Za-z0-9])(?:TOX|CON)-([A-Z]?\d{3}-\d{2})(?![A-Za-z0-9])", re.IGNORECASE)


def _strip_tw_prefix(val: str) -> str:
    return TW_ID_INLINE_RE.sub(r"\1", str(val or ""))


_GAP_MODE_ENUM_PAT = r"(?:POSITIVE_LIST_STRICT|CLASS4_DECLARED_ONLY|FULL_BAN_RDE_ONLY|CONCERN_USE_RESTRICTED|CONCERN_TRACKED_NO_USE_BAN)"


def _sanitize_gap_prose(val: str) -> str:
    s = normalize_chem_terms(_strip_tw_prefix(val))
    s = re.sub(r"採\s*FULL_BAN_RDE_ONLY\s*（僅准研究試驗教育）", "原則禁止商業運作（僅准研究試驗教育）", s)
    s = re.sub(r"採\s*POSITIVE_LIST_STRICT\s*管制", "依附表規定管制", s)
    s = re.sub(r"採\s*POSITIVE_LIST_STRICT[，、]\s*正面表列附表三用途", "依附表三規定管制用途", s)
    s = re.sub(r"採\s*POSITIVE_LIST_STRICT[，、]\s*", "依附表規定，", s)
    s = re.sub(rf"（\s*{_GAP_MODE_ENUM_PAT}\s*）", "", s)
    s = re.sub(rf"\b{_GAP_MODE_ENUM_PAT}\b", "", s)
    s = s.replace("採正面表列嚴格管制", "依附表規定管制").replace("正面表列嚴格管制", "依附表規定管制")
    s = s.replace("（僅申報／追蹤管理，無附表二禁令與附表三正面表列）", "（無附表二／三用途規定）")
    s = s.replace("僅申報／追蹤管理", "運作申報與追蹤（無附表用途禁令）")
    s = s.replace("僅申報與追蹤管理", "運作申報與追蹤")
    return s.strip()


def _sanitize_gap_type(val: str) -> str:
    s = _strip_tw_prefix(val).strip()
    if "僅申報" in s:
        return "無附表用途禁令（待檢視）"
    return s


def _sanitize_use_gap_diff(diff: dict | None) -> dict | None:
    if not isinstance(diff, dict):
        return None
    cleaned = copy.deepcopy(diff)
    for key in ("conc_gap_note", "policy_review_note"):
        if cleaned.get(key):
            cleaned[key] = _sanitize_gap_prose(cleaned[key])
    gaps = cleaned.get("suspected_gaps")
    if isinstance(gaps, list):
        for g in gaps:
            if not isinstance(g, dict):
                continue
            raw_tw_id = str(g.get("tw_id") or "").strip()
            g["display_id"] = _format_compact_tw_id(raw_tw_id)
            if g.get("gap_type"):
                g["gap_type"] = _sanitize_gap_type(g["gap_type"])
            for key in ("intl_measure", "tw_current_rule", "analysis"):
                if g.get(key):
                    g[key] = _sanitize_gap_prose(g[key])
    return cleaned


def evaluate_tw_gap_deterministic(
    phase2_fields: dict,
    tw_baseline: dict,
    record_meta: dict | None = None,
) -> dict:
    """純標準函式庫版本之第一層 100% 確定性國內落差比對（不依賴第三方套件，確保 GitHub Pages 建置穩定）。"""
    meta = record_meta if isinstance(record_meta, dict) else {}
    baseline = tw_baseline if isinstance(tw_baseline, dict) else {}
    cas_index: dict = baseline.get("cas_index") or {}
    group_index: dict = baseline.get("group_index") or {}
    im_catalog: dict = baseline.get("inter_ministerial_catalog") or {}
    tax_map: dict = {
        str(u.get("code", "")).strip(): u
        for u in (baseline.get("use_taxonomy") or [])
        if isinstance(u, dict) and u.get("code")
    }
    subs_by_id: dict = {
        str(s.get("id", "")).strip(): s
        for s in (baseline.get("substances") or [])
        if isinstance(s, dict) and s.get("id")
    }

    raw_cas = phase2_fields.get("mentioned_cas") or []
    mentioned_cas: list[str] = []
    seen_cas: set[str] = set()
    for c in raw_cas:
        s = str(c or "").strip()
        if _validate_cas(s) and s not in seen_cas:
            mentioned_cas.append(s)
            seen_cas.add(s)

    valid_groups = set(group_index.keys())
    chemical_group: list[str] = []
    seen_grp: set[str] = set()
    for g in (phase2_fields.get("chemical_group") or []):
        s = _normalize_text_compact(str(g or ""))
        if s and (not valid_groups or s in valid_groups) and s not in seen_grp:
            chemical_group.append(s)
            seen_grp.add(s)

    intl_use_tags: list[str] = []
    seen_tag: set[str] = set()
    for t in (phase2_fields.get("intl_use_tags") or []):
        s = str(t or "").strip().upper()
        if s and (not tax_map or s in tax_map) and s not in seen_tag:
            intl_use_tags.append(s)
            seen_tag.add(s)

    matched_cas: list[str] = []
    unmatched_cas: list[str] = []
    tw_matched_ids: list[str] = []
    seen_ids: set[str] = set()
    id_to_cas: dict[str, list[str]] = {}
    for cas in mentioned_cas:
        hit_ids = cas_index.get(cas) or []
        if hit_ids:
            matched_cas.append(cas)
            for sid in hit_ids:
                id_to_cas.setdefault(sid, [])
                if cas not in id_to_cas[sid]:
                    id_to_cas[sid].append(cas)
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
                "display_id": _format_compact_tw_id(sid),
                "category": sub.get("category", ""),
                "listed_no": sub.get("listed_no", ""),
                "series_no": sub.get("series_no", ""),
                "chinese_name": sub.get("chinese_name", ""),
                "english_name": sub.get("english_name", ""),
                "regulatory_tier": _compact_regulatory_tier(sub.get("regulatory_tier", "")),
                "regulatory_tier_compact": _compact_regulatory_tier(sub.get("regulatory_tier", "")),
                "control_conc": sub.get("control_conc", ""),
                "regulatory_mode": sub.get("regulatory_mode", ""),
                "has_prohibited_uses": _has_prohibited_clause(sub),
                "has_permitted_uses": _has_permitted_clause(sub),
                "matched_cas": id_to_cas.get(sid, []),
                "cas_list": list(sub.get("cas_list") or [])[:6],
            }
        )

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
                    "display_id": _format_compact_tw_id(sid),
                    "chinese_name": sub.get("chinese_name", ""),
                    "english_name": sub.get("english_name", ""),
                    "regulatory_tier": _compact_regulatory_tier(sub.get("regulatory_tier", "")),
                    "regulatory_tier_compact": _compact_regulatory_tier(sub.get("regulatory_tier", "")),
                    "control_conc": sub.get("control_conc", ""),
                    "regulatory_mode": sub.get("regulatory_mode", ""),
                    "has_prohibited_uses": _has_prohibited_clause(sub),
                    "has_permitted_uses": _has_permitted_clause(sub),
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

    status, match_basis = classify_tw_gap_status(
        source=str(meta.get("source") or ""),
        title=str(meta.get("title") or ""),
        summary=str(meta.get("summary") or ""),
        sub_category=str(meta.get("sub_category") or ""),
        region=str(meta.get("region") or ""),
        mentioned_cas=mentioned_cas,
        tw_matched_ids=tw_matched_ids,
        group_tw_coverage=group_tw_coverage,
    )
    is_group_case = (len(mentioned_cas) == 0) or (bool(chemical_group) and len(matched_cas) == 0)

    im_codes: list[str] = []
    seen_im: set[str] = set()
    for tag in intl_use_tags:
        tax = tax_map.get(tag)
        if tax:
            for code in (tax.get("inter_ministerial") or []):
                if code in im_catalog and code not in seen_im:
                    im_codes.append(code)
                    seen_im.add(code)
    for sid in tw_matched_ids:
        sub = subs_by_id.get(sid)
        if sub:
            for code in (sub.get("inter_ministerial_alerts") or []):
                if code in im_catalog and code not in seen_im:
                    im_codes.append(code)
                    seen_im.add(code)

    inter_ministerial_alerts = [
        {
            "code": code,
            "agency": str(im_catalog[code].get("agency", "")),
            "scope": str(im_catalog[code].get("scope", "")),
        }
        for code in im_codes
    ]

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


def build_substance_groups(records: list[dict], tw_baseline: dict) -> list[dict]:
    """依臺灣列管編號 / CAS / 化學家族彙整跨國動態，供「依物質」視圖與靜態輸出使用。"""
    subs_by_id: dict = {
        str(s.get("id", "")).strip(): s
        for s in (tw_baseline.get("substances") or [])
        if isinstance(s, dict) and s.get("id")
    }
    status_rank = {
        "CONVENTION_ADOPTED": 0,
        "US_EU_LISTED_REVIEW": 1,
        "OTHER_REGULATIONS_WATCH": 2,
        "CONVENTION_DELIBERATION": 3,
    }
    groups: dict[str, dict] = {}

    def _upsert(g_key: str, init_meta: dict, rec_idx: int, rec: dict, rec_status: str) -> None:
        g = groups.get(g_key)
        if g is None:
            g = {
                **init_meta,
                "group_key": g_key,
                "highest_status": rec_status,
                "record_indices": [],
                "sources": [],
                "latest_pub_date": "",
            }
            groups[g_key] = g
        if status_rank.get(rec_status, 3) < status_rank.get(g["highest_status"], 3):
            g["highest_status"] = rec_status
        if rec_idx not in g["record_indices"]:
            g["record_indices"].append(rec_idx)
        src = str(rec.get("source") or "").strip()
        if src and src not in g["sources"]:
            g["sources"].append(src)
        pub = str(rec.get("eff_date") or "").strip()
        if pub and pub > g["latest_pub_date"]:
            g["latest_pub_date"] = pub

    for idx, rec in enumerate(records):
        gap = rec.get("tw_gap_assessment") if isinstance(rec.get("tw_gap_assessment"), dict) else {}
        status = str(gap.get("status") or "OTHER_REGULATIONS_WATCH")
        if status not in status_rank:
            status = "OTHER_REGULATIONS_WATCH"
        matched_subs = gap.get("tw_matched_substances") or []
        unmatched_cas = gap.get("unmatched_cas") or []
        chem_groups = rec.get("chemical_group") or []

        for s in matched_subs:
            sid = str(s.get("id") or "").strip()
            if not sid:
                continue
            full_s = subs_by_id.get(sid) or s
            cas_list = list(dict.fromkeys(list(s.get("matched_cas") or []) + list(full_s.get("cas_list") or [])[:4]))
            _upsert(
                f"tw:{sid}",
                {
                    "group_type": "listed",
                    "tw_id": sid,
                    "display_id": _format_compact_tw_id(sid),
                    "cas_list": cas_list,
                    "chinese_name": str(full_s.get("chinese_name") or s.get("chinese_name") or sid),
                    "english_name": str(full_s.get("english_name") or s.get("english_name") or ""),
                    "regulatory_tier": _compact_regulatory_tier(full_s.get("regulatory_tier") or s.get("regulatory_tier") or ""),
                    "regulatory_mode": str(full_s.get("regulatory_mode") or s.get("regulatory_mode") or ""),
                    "has_prohibited_uses": _has_prohibited_clause(full_s),
                    "has_permitted_uses": _has_permitted_clause(full_s),
                    "control_conc": str(full_s.get("control_conc") or s.get("control_conc") or ""),
                },
                idx,
                rec,
                status,
            )

        if not matched_subs and unmatched_cas:
            if len(unmatched_cas) <= 5:
                for cas in unmatched_cas:
                    _upsert(
                        f"cas:{cas}",
                        {
                            "group_type": "unlisted",
                            "tw_id": "",
                            "cas_list": [cas],
                            "chinese_name": str(rec.get("title") or f"未列管物質 ({cas})")[:48],
                            "english_name": "",
                            "regulatory_tier": "國內未列管（單一 CAS）",
                            "regulatory_mode": "",
                            "control_conc": "—",
                        },
                        idx,
                        rec,
                        status,
                    )
            else:
                batch_key = f"unlisted_batch:{unmatched_cas[0]}:{len(unmatched_cas)}"
                _upsert(
                    batch_key,
                    {
                        "group_type": "unlisted",
                        "tw_id": "",
                        "cas_list": list(unmatched_cas),
                        "chinese_name": str(rec.get("title") or "多 CAS 物質群組")[:56],
                        "english_name": "",
                        "regulatory_tier": f"多 CAS 群組（共 {len(unmatched_cas)} 組）",
                        "regulatory_mode": "",
                        "control_conc": "—",
                    },
                    idx,
                    rec,
                    status,
                )
        elif not matched_subs and chem_groups:
            for grp_name in chem_groups:
                _upsert(
                    f"family:{grp_name}",
                    {
                        "group_type": "family",
                        "tw_id": "",
                        "cas_list": [],
                        "chinese_name": grp_name,
                        "english_name": "化學家族群組（未附單一 CAS）",
                        "regulatory_tier": f"國內同家族現行列管 {len((tw_baseline.get('group_index') or {}).get(grp_name) or [])} 筆",
                        "regulatory_mode": "",
                        "control_conc": "依個別公告",
                    },
                    idx,
                    rec,
                    status,
                )
        elif not matched_subs:
            _upsert(
                "family:其他／未標註家族動態",
                {
                    "group_type": "family",
                    "tw_id": "",
                    "cas_list": [],
                    "chinese_name": "其他／未標註家族動態",
                    "english_name": "未附單一 CAS 之法規／程序動態",
                    "regulatory_tier": "一般法規動態／未具單一 CAS",
                    "regulatory_mode": "",
                    "control_conc": "依個別公告",
                },
                idx,
                rec,
                status,
            )

    out: list[dict] = []
    for g in groups.values():
        g["record_count"] = len(g["record_indices"])
        g["source_count"] = len(g["sources"])
        out.append(g)

    out.sort(
        key=lambda x: (
            status_rank.get(x["highest_status"], 3),
            -x["record_count"],
            -(int(x["latest_pub_date"].replace("-", "")) if len(x["latest_pub_date"]) == 10 else -1),
            x["chinese_name"],
        )
    )
    return out

ISO_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")

CATEGORIES_META: list[tuple[str, str, str]] = [
    ("管制加嚴", "red", "既有物質濃度限值加嚴、擴大禁用範圍或提高合規義務"),
    ("新增列管物質", "red", "正式新增列入公約附錄、化審法第一種特定化學物質或管制清單"),
    ("REACH Annex XVII規定變動", "red", "歐盟 REACH 附錄 17 條文正式增修或限制條件變更"),
    ("PFAS管制清單更新", "red", "PFAS 專項管制清單、受管物質清冊或盤查範圍正式更新"),
    ("豁免到期", "red", "特定用途豁免期限屆滿、延長審查或豁免正式終止"),
    ("會議預告", "yellow", "締約方大會 COP、POPRC 審查委員會或法規審議會議預告與議程"),
    ("修法草案討論", "yellow", "法規修訂草案、評估報告、工作計畫或早期政策研議"),
    ("公眾諮詢", "yellow", "官方公開徵求利害關係人意見、豁免評估諮詢或提案意見徵集"),
]

CAT_COLOR_MAP: dict[str, str] = {name: color for name, color, _ in CATEGORIES_META}
CAT_ORDER_MAP: dict[str, int] = {name: idx for idx, (name, _, _) in enumerate(CATEGORIES_META)}
ALL_VALID_CATS: list[str] = [name for name, _, _ in CATEGORIES_META]

REGION_ORDER: list[str] = ["國際公約", "美國", "韓國", "澳洲", "日本", "歐盟", "英國"]

SOURCE_REGIONS: dict[str, str] = {
    "美國 US EPA": "美國",
    "美國聯邦公報 Federal Register": "美國",
    "美國國會法案 Congress.gov (H.R. 8016)": "美國",
    "韓國國家法令情報中心": "韓國",
    "韓國化學物質安全院 NICS": "韓國",
    "韓國 K-REACH 資訊系統": "韓國",
    "澳洲環境部 IChEMS": "澳洲",
    "澳洲工業化學品署 AICIS": "澳洲",
    "日本製品評價技術基盤機構 NITE": "日本",
    "日本 e-Gov 法令 API（化審法・毒劇法）": "日本",
    "日本厚生勞動省 MHLW": "日本",
    "日本環境省 MOE": "日本",
    "日本經濟產業省 METI": "日本",
    "歐洲化學品管理局 ECHA": "歐盟",
    "歐盟官方公報網 EUR-Lex": "歐盟",
    "歐盟化學品資料庫 ECHA Chem": "歐盟",
    "歐盟執委會 European Commission": "歐盟",
    "歐盟執委會環境總署 EC": "歐盟",
    "歐盟官方入口 European Union": "歐盟",
    "汞水俣公約 Minamata Convention": "國際公約",
    "斯德哥爾摩公約": "國際公約",
    "鹿特丹公約 Rotterdam Convention": "國際公約",
    "英國 UK REACH (GOV.UK / HSE)": "英國",
    "英國國家法規庫 Legislation.gov.uk": "英國",
}

SOURCE_SHORT_NAMES: dict[str, str] = {
    "美國 US EPA": "美國 US EPA",
    "美國聯邦公報 Federal Register": "美國 Federal Register",
    "美國國會法案 Congress.gov (H.R. 8016)": "美國國會 H.R. 8016",
    "韓國國家法令情報中心": "韓國法令情報中心",
    "韓國化學物質安全院 NICS": "韓國 NICS",
    "韓國 K-REACH 資訊系統": "韓國 K-REACH",
    "澳洲環境部 IChEMS": "澳洲 DCCEEW (IChEMS)",
    "澳洲工業化學品署 AICIS": "澳洲 AICIS",
    "日本製品評價技術基盤機構 NITE": "日本 NITE 化學情報",
    "日本 e-Gov 法令 API（化審法・毒劇法）": "日本 e-Gov 法令 API",
    "日本厚生勞動省 MHLW": "日本厚勞省 MHLW",
    "日本環境省 MOE": "日本環境省 MOE",
    "日本經濟產業省 METI": "日本經產省 METI",
    "歐洲化學品管理局 ECHA": "歐盟 ECHA",
    "歐盟官方公報網 EUR-Lex": "歐盟 EUR-Lex",
    "歐盟化學品資料庫 ECHA Chem": "歐盟 ECHA Chem",
    "歐盟執委會 European Commission": "歐盟執委會 EC",
    "歐盟執委會環境總署 EC": "歐盟環境總署 DG ENV",
    "歐盟官方入口 European Union": "歐盟官方入口 EU",
    "汞水俣公約 Minamata Convention": "汞水俣公約 Minamata",
    "斯德哥爾摩公約": "斯德哥爾摩公約",
    "鹿特丹公約 Rotterdam Convention": "鹿特丹公約 PIC",
    "英國 UK REACH (GOV.UK / HSE)": "英國 UK REACH",
    "英國國家法規庫 Legislation.gov.uk": "英國 Legislation.gov.uk",
}

SOURCE_DEFINITIONS: dict[str, str] = {
    "美國 US EPA": "美國環境保護署（EPA）化學品安全專責管制專區，涵蓋 TSCA 評估與清冊（Inventory）、新化學物質審查與 SNUR、化學物質資料報告（CDR）、EPCRA 毒性物質釋放清冊（TRI）、PFAS、生物固體（Biosolids）與汞出口禁令。",
    "美國聯邦公報 Federal Register": "美國聯邦公報官方公開 API，專責監測 US EPA 發布之 TSCA、PFAS、汞及有毒化學物質最終規則（Rule）、提案（Proposed Rule）與官方公告。",
    "美國國會法案 Congress.gov (H.R. 8016)": "美國國會官方法案系統，專門追蹤第 119 屆國會 H.R. 8016 法案 All Actions 最新審議進度、委員會動作與日期變動。",
    "韓國國家法令情報中心": "韓國法制處國家法令情報中心（law.go.kr），鎖定《化學物質登錄及評估法（K-REACH）》與《化學物質管理法（CCA）》本法、施行令及施行規則修訂動態。",
    "韓國化學物質安全院 NICS": "韓國氣候能源環境部化學物質安全院（NICS）法令情報與行政預告專區，監測有害化學物質指定告示、化學物質危害性審查結果（유해성심사）及分類標示修訂。",
    "韓國 K-REACH 資訊系統": "韓國化學物質資訊處理系統（K-REACH／화평법）官方公告專區，監測化學物質登錄、重點管理物質（중점관리물질）、豁免特例與試驗指引意見徵集。",
    "澳洲環境部 IChEMS": "澳洲氣候變遷、能源、環境與水資源部（DCCEEW）工業化學品環境管理標準（IChEMS）與 Online Register 核心附表（Schedule 6/7、PFHxS 等）專區，追蹤高關注持久性物質管制標準、PFAS 與修法路線圖。",
    "澳洲工業化學品署 AICIS": "澳洲工業化學品導入計畫（AICIS）官方新聞與公告中心，監測工業化學品評估報告（含 PFAS 草案評估）、名錄（Inventory）增修與公眾諮詢。",
    "日本製品評價技術基盤機構 NITE": "日本 NITE 化學物質綜合情報提供系統（NITE-CHRIP）更新履歷與七大法定清單（化審法第一種／第二種特定、監視、優先評估 PACSs 及毒劇法毒物／特定毒物／劇物清單）。",
    "日本 e-Gov 法令 API（化審法・毒劇法）": "日本數位廳 e-Gov 官方公開法令 API v2（laws.e-gov.go.jp），即時監測《化審法》本法、《化審法施行令》與《毒物及劇物指定令》之最新政令公布日、施行日與修訂履歷。",
    "日本厚生勞動省 MHLW": "日本厚生勞動省化學物質安全對策、化審法、化管法、內分泌干擾物質、毒物劇物及勞動安全衛生法（安衛法 SDS／標籤義務）專區與最新公告。",
    "日本環境省 MOE": "日本環境省化學物質審查與環境風險評估新聞專區，監測化審法審議結果、POPs 國內實施計畫、PFOS／PFOA 與甲基汞環境基準及調查報告。",
    "日本經濟產業省 METI": "日本經濟產業省《化學物質審查及製造等規制法（化審法）》專區，監測第一種／第二種特定化學物質指定、製造輸入許可規定及產業合規公告。",
    "歐洲化學品管理局 ECHA": "歐洲化學品管理局（ECHA）官方首頁與 REACH／CLP 最新法規動態（支援英／德文頁面關鍵字判讀與繁體中文摘要），追蹤 SVHC、附錄 17 限制與公眾諮詢。",
    "歐盟官方公報網 EUR-Lex": "歐盟官方公報與法規檢索網（EUR-Lex／歐盟出版局 Cellar 官方公開 API），鎖定 15.10.20.50 Chemicals 化學品目錄及 REACH（1907/2006）、CLP（1272/2008）、POPs（2019/1021）、PFAS、汞相關正式法規、授權法規與實施法規。",
    "歐盟化學品資料庫 ECHA Chem": "歐洲化學品管理局新一代化學品資料庫（ECHA Chem 官方公開清單 API），直接監測 SVHC 候選清單、REACH 附錄 XIV 授權清單、附錄 XVII 限制清單、POPs 清單與 CLP 附錄 VI 調和分類標示（CLH）清單之筆數與新增條目異動。",
    "歐盟執委會 European Commission": "歐盟執委會總站環境與化學品永續策略專區（含歐洲綠色政綱、零污染與水資源韌性策略），追蹤歐盟高階環境與化學品政策方向。",
    "歐盟執委會環境總署 EC": "歐盟執委會環境總署（DG Environment）官方新聞與政策平台，監測歐盟化學品永續戰略、PFAS 限制提案、REACH 附錄 17 修訂動態及相關公眾諮詢公告。",
    "歐盟官方入口 European Union": "歐盟官方總入口（european-union.europa.eu）環境政策與焦點新聞專區，追蹤跨機構環境與化學品治理重大政策新聞。",
    "汞水俣公約 Minamata Convention": "聯合國《汞水俣公約》（Minamata Convention on Mercury）官方網站，監測最新新聞（News）、締約方大會（COP）會議議程、汞產品／製程淘汰時程與決議文件更新。",
    "斯德哥爾摩公約": "聯合國《關於持久性有機污染物的斯德哥爾摩公約》官方資訊交換所，監測締約方大會（COP）決議、POPRC 審查委員會評估、新增列管物質及特定豁免到期動態。",
    "鹿特丹公約 Rotterdam Convention": "聯合國《鹿特丹公約（PIC）》官方英文主站，監測附錄 III 事前知情同意管制清單、建議列管／候選化學品、化學品審查委員會（CRC）及締約方大會（COP）最新動態。",
    "英國 UK REACH (GOV.UK / HSE)": "英國政府官方網站（GOV.UK）與健康安全執行局（HSE）／環境食品及鄉村事務部（Defra）官方 Atom 訂閱源，監測 UK REACH 授權清單建議與決定、優先審查物質、替代過渡登錄（ATRm）公眾諮詢及 PFAS／化學品環境管制動態。",
    "英國國家法規庫 Legislation.gov.uk": "英國國家檔案館官方國家法規庫（Legislation.gov.uk）Atom 訂閱源，直接追蹤 UK REACH、UK POPs 持久性有機污染物與化學品管制法定文書（Statutory Instruments）之最新修法與生效。",
}


def extract_iso_date(raw: str) -> str:
    if not raw:
        return ""
    m = ISO_DATE_RE.search(str(raw))
    return m.group(1) if m else ""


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


def resolve_page_source(url: str, info: dict, host_to_name: dict[str, str]) -> str:
    if isinstance(info, dict) and info.get("source"):
        return normalize_chem_terms(str(info["source"]))
    host = (urlparse(url).hostname or "").lower()
    for allowed_host, name in sorted(host_to_name.items(), key=lambda kv: len(kv[0]), reverse=True):
        if host == allowed_host or host.endswith("." + allowed_host):
            return name
    return "其他來源"


def load_crawl_health(path: Path = HEALTH_PATH) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


CRITICAL_HEALTH_ERROR_TYPES = {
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


def _extract_critical_health_error(errors: list) -> dict | None:
    if not isinstance(errors, list):
        return None
    for target_type in ("anti_bot_block", "url_not_found", "http_403", "http_404", "http_410", "waf_challenge", "transient_server_error", "timeout"):
        for err in errors:
            if not isinstance(err, dict):
                continue
            if err.get("error_type") == target_type or (
                target_type == "http_403" and err.get("http_status") == 403
            ) or (
                target_type == "http_404" and err.get("http_status") == 404
            ) or (
                target_type == "http_410" and err.get("http_status") == 410
            ):
                return err
    for err in errors:
        if not isinstance(err, dict):
            continue
        if err.get("error_type") in CRITICAL_HEALTH_ERROR_TYPES or (
            isinstance(err.get("http_status"), int)
            and err["http_status"] in (403, 404, 410, 429, 500, 502, 503, 504)
        ):
            return err
    return None


def resolve_source_health(
    name: str,
    page_count: int,
    health_sources: dict,
    cfg: dict | None = None,
) -> dict:
    """回傳單一機構的標準化健康度欄位（供 docs/dashboard_data.json 與 dashboard.py 共用）。

    燈號判定優先級：
    - manual / manual_review（藍燈「手動檢視」）：遇防爬蟲驗證自動轉藍燈，顯示確切原因與最後探測時間，下次排程自動重試。
    - 純官方管道（官方 RSS / 官方 API）或條件式 HTTP 304 無異動：維持綠燈正常。
    - 自動巡查來源：紅燈（連線異常） > 橘燈（數量驟減） > 綠燈（正常）。
    """
    cfg_dict = cfg if isinstance(cfg, dict) else {}
    cfg_mode = str(cfg_dict.get("mode", "")).lower()
    rec = health_sources.get(name) if isinstance(health_sources, dict) else None
    rec_status = str(rec.get("status", "")).lower() if isinstance(rec, dict) else ""
    rec_channel = str(rec.get("fetch_channel", "")).lower() if isinstance(rec, dict) else ""

    def _extra_diag_fields(raw_rec: dict | None) -> dict:
        if not isinstance(raw_rec, dict):
            return {
                "fetch_channel": "direct_html",
                "diagnosis": "",
                "diagnosis_reason": "",
                "last_direct_probe_at": "",
            }
        return {
            "fetch_channel": str(raw_rec.get("fetch_channel") or "direct_html"),
            "diagnosis": str(raw_rec.get("diagnosis") or ""),
            "diagnosis_reason": str(raw_rec.get("diagnosis_reason") or ""),
            "last_direct_probe_at": str(raw_rec.get("last_direct_probe_at") or raw_rec.get("checked_at") or ""),
        }

    def _make_manual_review(raw_rec: dict | None = None) -> dict:
        raw_note = str(raw_rec.get("note") or "") if isinstance(raw_rec, dict) else ""
        if raw_note and "冷卻至" in raw_note:
            raw_note = re.sub(r"冷卻至\s*\d{4}-\d{2}-\d{2}", "下次排程自動重試", raw_note)
            raw_note = re.sub(r"^防爬蟲封鎖[（(](.+?)[）)]", r"官網設有防爬蟲驗證（\1）", raw_note)
        manual_note = str(
            raw_note
            or cfg_dict.get("manual_note")
            or "官網設有防爬蟲驗證｜下次排程自動重試"
        )
        prev_cnt = (
            int(raw_rec.get("last_success_count") or raw_rec.get("prev_success_count") or page_count)
            if isinstance(raw_rec, dict)
            else page_count
        )
        return {
            "health_status": "manual_review",
            "health_label": "手動檢視",
            "health_note": manual_note,
            "manual_link_label": str(cfg_dict.get("manual_link_label") or "請點擊開啟官網 ↗"),
            "http_status": raw_rec.get("http_status") if isinstance(raw_rec, dict) else None,
            "last_run_count": int(raw_rec.get("observed_count", page_count)) if isinstance(raw_rec, dict) else page_count,
            "prev_success_count": prev_cnt,
            "failure_count": 0,
            **_extra_diag_fields(raw_rec),
        }

    if cfg_mode == "manual" or rec_status in ("manual_review", "manual"):
        return _make_manual_review(rec)

    if cfg_mode == "probe_crawl":
        if not isinstance(rec, dict):
            return _make_manual_review(None)
        if rec_status == "ok" and rec_channel in ("official_rss", "official_api"):
            return {
                "health_status": "ok",
                "health_label": str(rec.get("label") or "正常"),
                "health_note": str(rec.get("note") or "運作正常（官方 RSS）"),
                "http_status": rec.get("http_status") or 200,
                "last_run_count": int(rec.get("observed_count", page_count)),
                "prev_success_count": int(rec.get("prev_success_count", 0)),
                "failure_count": int(rec.get("failure_count", 0)),
                **_extra_diag_fields(rec),
            }
        p_obs = int(rec.get("observed_count", page_count))
        p_prev = int(rec.get("prev_success_count", 0))
        p_http = rec.get("http_status")
        p_below_half = p_prev > 0 and p_obs < p_prev * 0.5
        if (
            rec_status != "ok"
            or p_obs <= 0
            or p_below_half
            or (isinstance(p_http, int) and p_http in (202, 403, 429))
        ):
            return _make_manual_review(rec)

    if isinstance(rec, dict) and rec.get("status") in ("ok", "warning", "error"):
        status = str(rec["status"])
        observed_count = int(rec.get("observed_count", page_count))
        prev_success_count = int(rec.get("prev_success_count", 0))
        http_status = rec.get("http_status")
        errors = rec.get("errors") or []
        critical_err = _extract_critical_health_error(errors)
        raw_note = str(rec.get("note") or "")

        is_healthy_indirect = (
            status == "ok"
            and not errors
            and (
                rec_channel in ("official_rss", "official_api")
                or http_status == 304
            )
            and observed_count > 0
        )

        # 強制執行紅燈最高優先級（但排除已走官方 RSS / API 或 HTTP 304 正常運作之來源）
        has_red_signal = (not is_healthy_indirect) and (
            status == "error"
            or observed_count <= 0
            or (isinstance(http_status, int) and http_status in (202, 403, 404, 410, 429, 500, 502, 503, 504))
            or critical_err is not None
            or bool(re.search(r"HTTP\s*(202|403|404|410|429|502|503)|官網頁面異動|官網暫時無法連線|AWS\s*WAF|[防反]爬蟲驗證|Timeout|連線逾時|抓到頁面數為\s*0", raw_note, re.IGNORECASE))
        )

        if has_red_signal:
            status = "error"
            label = "連線異常"
            if critical_err is not None:
                if critical_err.get("http_status") is not None:
                    http_status = critical_err.get("http_status")
                base_reason = str(critical_err.get("reason") or raw_note or "連線異常")
                if (
                    prev_success_count > 0
                    and observed_count < prev_success_count * 0.5
                    and "本次" not in base_reason
                    and "404" not in base_reason
                    and "410" not in base_reason
                ):
                    note = f"{base_reason}（本次僅抓到 {observed_count:,} 頁／上次 {prev_success_count:,} 頁，已保留既有基準）"
                else:
                    note = base_reason
            elif observed_count <= 0 and not raw_note:
                note = "抓到頁面數為 0（疑似官網改版或連線異常）"
            else:
                note = raw_note or "連線異常"
        else:
            default_label = {"ok": "正常", "warning": "數量驟減", "error": "連線異常"}[status]
            label = str(rec.get("label") or default_label)
            note = raw_note or ("正常（HTTP 200）" if status == "ok" else "偵測到巡查異常")

        return {
            "health_status": status,
            "health_label": label,
            "health_note": note,
            "http_status": http_status,
            "last_run_count": observed_count,
            "prev_success_count": prev_success_count,
            "failure_count": int(rec.get("failure_count", 0)),
            **_extra_diag_fields(rec),
        }

    # 尚未產生 crawl_health.json 時，依現有基準線頁數自動備援判定
    if page_count <= 0:
        return {
            "health_status": "error",
            "health_label": "連線異常",
            "health_note": "抓到頁面數為 0（疑似官網改版或連線異常）",
            "http_status": None,
            "last_run_count": 0,
            "prev_success_count": 0,
            "failure_count": 0,
            **_extra_diag_fields(None),
        }
    return {
        "health_status": "ok",
        "health_label": "正常",
        "health_note": "正常（HTTP 200）",
        "http_status": 200,
        "last_run_count": page_count,
        "prev_success_count": page_count,
        "failure_count": 0,
        **_extra_diag_fields(None),
    }


def build_health_summary(
    sources_out: list[dict],
    raw_health: dict,
    fallback_checked_at: str,
) -> dict:
    alerts: list[dict] = []
    err_cnt = 0
    warn_cnt = 0
    ok_cnt = 0
    manual_cnt = 0

    for s in sources_out:
        st_code = s.get("health_status", "ok")
        if st_code in ("manual_review", "manual"):
            manual_cnt += 1
        elif st_code == "error":
            err_cnt += 1
            alerts.append(
                {
                    "source": s["name"],
                    "status": "error",
                    "label": s.get("health_label", "連線異常"),
                    "note": s.get("health_note", "連線異常"),
                }
            )
        elif st_code == "warning":
            warn_cnt += 1
            alerts.append(
                {
                    "source": s["name"],
                    "status": "warning",
                    "label": s.get("health_label", "數量驟減"),
                    "note": s.get("health_note", "抓取數量驟減，疑似網站改版"),
                }
            )
        else:
            ok_cnt += 1

    raw_ai = raw_health.get("ai_audit") if isinstance(raw_health.get("ai_audit"), dict) else {}
    ai_audit = {
        "changed_pages_detected": int(raw_ai.get("changed_pages_detected", 0)),
        "ai_attempted": int(raw_ai.get("ai_attempted", 0)),
        "ai_succeeded": int(raw_ai.get("ai_succeeded", 0)),
        "ai_irrelevant_filtered": int(raw_ai.get("ai_irrelevant_filtered", 0)),
        "ai_relevant_matched": int(raw_ai.get("ai_relevant_matched", 0)),
        "ai_archived": int(raw_ai.get("ai_archived", 0)),
        "ai_failed": int(raw_ai.get("ai_failed", 0)),
        "completion_rate": float(raw_ai.get("completion_rate", 100.0)),
        "failures": list(raw_ai.get("failures") or []),
    }

    alerts.sort(key=lambda a: 0 if a.get("status") == "error" else 1)

    if err_cnt > 0:
        overall = "error"
    elif warn_cnt > 0 or ai_audit["ai_failed"] > 0:
        overall = "warning"
    else:
        overall = "ok"

    return {
        "checked_at": str(raw_health.get("checked_at") or fallback_checked_at),
        "has_audit_log": bool(raw_health.get("sources")),
        "overall_status": overall,
        "error_count": err_cnt,
        "warning_count": warn_cnt,
        "manual_count": manual_cnt,
        "ok_count": ok_cnt,
        "attention_count": err_cnt + warn_cnt + manual_cnt,
        "alerts": alerts,
        "ai_audit": ai_audit,
    }


def _register_cjk_fonts(pdf) -> str:
    """註冊跨平台（Windows / Linux Ubuntu / macOS）中、日、韓完整支援之字型與備援鏈。"""
    # 1. 主字型候選：(regular_path, bold_path_or_none, collection_index)
    primary_candidates: list[tuple[str, str | None, int]] = [
        # Linux Ubuntu: 思源黑體 Pan-CJK（index 3 為繁體中文，涵蓋中/日/韓全字集）
        (
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            3,
        ),
        (
            "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
            3,
        ),
        # Linux 備援開源中文字型
        ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", None, 0),
        ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", None, 0),
        # Windows: 微軟正黑體（繁體中文＋日文漢字/假名）
        (r"C:\Windows\Fonts\msjh.ttc", r"C:\Windows\Fonts\msjhbd.ttc", 0),
        (r"C:\Windows\Fonts\mingliu.ttc", None, 0),
        # macOS
        ("/System/Library/Fonts/PingFang.ttc", None, 0),
    ]

    primary_family = None
    for reg_path, bold_path, face_idx in primary_candidates:
        if Path(reg_path).exists():
            kwargs = {"collection_font_number": face_idx} if reg_path.lower().endswith((".ttc", ".otc")) else {}
            pdf.add_font("cjk_main", "", reg_path, **kwargs)
            if bold_path and Path(bold_path).exists():
                b_kwargs = {"collection_font_number": face_idx} if bold_path.lower().endswith((".ttc", ".otc")) else {}
                pdf.add_font("cjk_main", "B", bold_path, **b_kwargs)
            else:
                pdf.add_font("cjk_main", "B", reg_path, **kwargs)
            primary_family = "cjk_main"
            break

    if not primary_family:
        raise RuntimeError(
            "找不到支援 CJK 的系統字型，請安裝 fonts-noto-cjk（Ubuntu）或確認系統字型目錄。"
        )

    # 2. 備援字型（確保韓文 Hangul 與日文假名在各平台零缺字）
    fallback_candidates: list[tuple[str, str, str | None]] = [
        ("cjk_kr", r"C:\Windows\Fonts\malgun.ttf", r"C:\Windows\Fonts\malgunbd.ttf"),
        ("cjk_jp", r"C:\Windows\Fonts\YuGothR.ttc", r"C:\Windows\Fonts\YuGothB.ttc"),
        (
            "cjk_kr_linux",
            "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
            "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
        ),
        (
            "cjk_jp_linux",
            "/usr/share/fonts/truetype/ipafont-gothic/ipag.ttf",
            None,
        ),
        ("cjk_kr_mac", "/System/Library/Fonts/AppleSDGothicNeo.ttc", None),
    ]

    fallbacks: list[str] = []
    for fam, reg_path, bold_path in fallback_candidates:
        if Path(reg_path).exists():
            pdf.add_font(fam, "", reg_path)
            if bold_path and Path(bold_path).exists():
                pdf.add_font(fam, "B", bold_path)
            else:
                pdf.add_font(fam, "B", reg_path)
            fallbacks.append(fam)

    if fallbacks:
        pdf.set_fallback_fonts(fallbacks)

    return primary_family


def _compact_pdf_yellow_summary(text: str, max_len: int = 35) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(clean) <= max_len + 3:
        return clean
    return clean[:max_len].rstrip("，、；： ") + "…"


def generate_pdf_report(
    records: list[dict],
    generated_at: str,
    last_updated: str,
    out_path: Path | None = None,
    source_count: int = 24,
    region_count: int = 7,
) -> bytes:
    """產出橫向 A4 專業摘要 PDF 報表（支援中／日／韓與可點擊超連結）。"""
    from fpdf import FPDF
    from fpdf.enums import TableCellFillMode, VAlign, WrapMode
    from fpdf.fonts import FontFace

    class RegReportPDF(FPDF):
        def footer(self):
            self.set_y(-11)
            self.set_font("cjk_main", "", 8)
            self.set_text_color(100, 116, 139)
            self.cell(
                0,
                6,
                f"國際化學品法規與趨勢監測系統 自動產出報表｜產出時間：{generated_at}",
                align="L",
            )
            self.set_x(-40)
            self.cell(28, 6, f"第 {self.page_no()} / {{nb}} 頁", align="R")

    pdf = RegReportPDF(orientation="L", unit="mm", format="A4")
    pdf.alias_nb_pages()
    pdf.set_margins(left=12, top=12, right=12)
    pdf.set_auto_page_break(auto=True, margin=15)

    main_font = _register_cjk_fonts(pdf)
    pdf.add_page()

    usable_w = pdf.w - pdf.l_margin - pdf.r_margin  # 297 - 24 = 273mm

    # --- 頂部深藍高質感抬頭橫幅 ---
    red_cnt = sum(1 for r in records if r.get("color") == "red")
    yel_cnt = sum(1 for r in records if r.get("color") == "yellow")

    banner_y = pdf.get_y()
    pdf.set_fill_color(15, 23, 42)  # #0F172A
    pdf.rect(pdf.l_margin, banner_y, usable_w, 22, style="F")
    # 底部亮青裝飾線
    pdf.set_fill_color(0, 212, 255)  # #00D4FF
    pdf.rect(pdf.l_margin, banner_y + 21.2, usable_w, 0.8, style="F")

    pdf.set_xy(pdf.l_margin + 6, banner_y + 3.2)
    pdf.set_font(main_font, "B", 15)
    pdf.set_text_color(255, 255, 255)
    pdf.cell(usable_w - 12, 8, "國際化學品法規與趨勢監測摘要報表", align="L")

    pdf.set_xy(pdf.l_margin + 6, banner_y + 12.2)
    pdf.set_font(main_font, "", 8.8)
    pdf.set_text_color(186, 230, 253)
    meta_line = (
        f"監測範圍：{region_count} 大板塊／{source_count:,} 個官方來源　｜　最後巡查：{last_updated}　｜　"
        f"彙整動態：共 {len(records):,} 筆（紅色警示 {red_cnt:,} 筆、黃色關注 {yel_cnt:,} 筆）"
    )
    pdf.cell(usable_w - 12, 6, meta_line, align="L")

    pdf.set_y(banner_y + 25.5)
    pdf.set_fill_color(255, 255, 255)

    # 簡短操作提示
    pdf.set_font(main_font, "", 8.2)
    pdf.set_text_color(71, 85, 105)
    pdf.cell(
        usable_w,
        5,
        "說明：紅色警示顯示完整摘要與研析建議；黃色關注僅列精簡標題與 35 字以內摘要；點擊藍色底線標題開啟官方原文網頁。",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(1.5)

    # --- 四欄摘要表格（來源 / 原文標題與超連結 / 分類 / 中文摘要） ---
    pdf.set_font(main_font, "", 8.4)
    pdf.set_draw_color(203, 213, 225)  # #CBD5E1
    pdf.set_line_width(0.25)

    heading_style = FontFace(
        emphasis="BOLD",
        color=(255, 255, 255),
        fill_color=(30, 41, 59),  # #1E293B
    )
    red_cat_style = FontFace(
        emphasis="BOLD",
        color=(185, 28, 28),  # #B91C1C
        fill_color=(254, 202, 202),  # #FECACA
    )
    yellow_cat_style = FontFace(
        emphasis="BOLD",
        color=(120, 96, 38),  # #786026
        fill_color=(250, 246, 234),  # #FAF6EA
    )

    col_widths = (43, 76, 33, 121)  # 總寬 273mm

    with pdf.table(
        col_widths=col_widths,
        headings_style=heading_style,
        repeat_headings=1,
        line_height=4.8,
        padding=(2.5, 2.8, 2.5, 2.8),
        text_align="LEFT",
        v_align=VAlign.T,
        borders_layout="ALL",
        cell_fill_mode=TableCellFillMode.NONE,
        wrapmode=WrapMode.CHAR,
    ) as table:
        hdr = table.row()
        hdr.cell("來源")
        hdr.cell("原文標題與超連結（點擊開啟官網）")
        hdr.cell("分類")
        hdr.cell("中文摘要與研析建議（紅燈含研析建議／黃燈精簡）")

        if not records:
            empty_row = table.row()
            empty_row.cell("目前尚無有效法規動態歸檔紀錄。", colspan=4)
        else:
            for idx, r in enumerate(records):
                row = table.row()
                row_bg = (255, 255, 255) if idx % 2 == 0 else (244, 247, 251)
                source_style = FontFace(emphasis="BOLD", color=(15, 23, 42), fill_color=row_bg)
                link_style = FontFace(emphasis="UNDERLINE", color=(2, 132, 199), fill_color=row_bg)
                summary_style = FontFace(color=(30, 41, 59), fill_color=row_bg)

                src_text = str(r.get("source", "")).strip()
                p_upd = str(r.get("page_updated", "")).strip()
                reg_eff = str(r.get("effective_date", "")).strip()
                src_lines = [src_text]
                if p_upd and p_upd != "未標註":
                    src_lines.append(f"({p_upd})")
                if reg_eff:
                    src_lines.append(f"生效：{reg_eff}")
                src_display = "\n".join(src_lines)

                title_text = str(r.get("title", "")).strip() or "（無標題）"
                url_text = str(r.get("url", "")).strip()
                is_red = r.get("color") == "red"
                cat_label = f"[{'重大' if is_red else '重要'}]\n{r.get('sub_category', '')}"
                summary_text = str(r.get("summary", "")).strip()
                action_text = str(r.get("action", "")).strip()
                if is_red:
                    detail_text = (
                        f"{summary_text}\n【研析建議】{action_text}"
                        if action_text
                        else summary_text
                    )
                else:
                    detail_text = _compact_pdf_yellow_summary(summary_text, max_len=35)

                row.cell(src_display, style=source_style)
                row.cell(title_text, link=url_text if url_text else None, style=link_style)
                row.cell(cat_label, style=red_cat_style if is_red else yellow_cat_style)
                row.cell(detail_text, style=summary_style)

    pdf_bytes = bytes(pdf.output())
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(pdf_bytes)
    return pdf_bytes


def build() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    sources_cfg: list[dict] = (
        json.loads(SOURCES_PATH.read_text(encoding="utf-8"))
        if SOURCES_PATH.exists()
        else []
    )
    cfg_by_name = {s["name"]: s for s in sources_cfg if "name" in s}
    state: dict = (
        json.loads(STATE_PATH.read_text(encoding="utf-8"))
        if STATE_PATH.exists()
        else {}
    )
    tw_baseline: dict = (
        json.loads(TW_BASELINE_PATH.read_text(encoding="utf-8"))
        if TW_BASELINE_PATH.exists()
        else {}
    )
    raw_gap_cache: dict = (
        json.loads(TW_GAP_CACHE_PATH.read_text(encoding="utf-8"))
        if TW_GAP_CACHE_PATH.exists()
        else {}
    )
    gap_cache_records: dict = (
        raw_gap_cache.get("records")
        if isinstance(raw_gap_cache, dict) and isinstance(raw_gap_cache.get("records"), dict)
        else {}
    )

    host_to_name = {
        s["allowed_host"].lower(): s["name"]
        for s in sources_cfg
        if "allowed_host" in s and "name" in s
    }

    today_str = now_taipei().strftime("%Y-%m-%d")

    def _safe_past_iso(raw_val: str) -> tuple[str, str]:
        iso = extract_iso_date(str(raw_val or ""))
        if not iso:
            return "", ""
        if iso > today_str:
            return "", iso
        return iso, ""

    records: list[dict] = []
    gap_cache_by_url: dict[str, dict] = {}
    for gk, gv in gap_cache_records.items():
        if isinstance(gv, dict) and "|" in str(gk):
            g_url = str(gk).split("|", 1)[0]
            if g_url and g_url not in gap_cache_by_url:
                gap_cache_by_url[g_url] = gv

    if ARCHIVE_PATH.exists():
        with ARCHIVE_PATH.open("r", encoding="utf-8-sig", newline="") as f:
            raw_rows = list(csv.DictReader(f))
        seen_record_by_url: dict[str, int] = {}
        for idx_rev, r in enumerate(reversed(raw_rows)):
            lv = str(r.get("分級", "")).strip()
            if lv not in ("重大", "重要"):
                continue
            url = str(r.get("網址", "")).strip()
            norm_u = _normalize_url_for_gap_key(url)
            st_info = state.get(url) if isinstance(state.get(url), dict) else {}

            reg_effective_date = (
                extract_iso_date(str(r.get("法規生效日期") or r.get("effective_date") or ""))
                or extract_iso_date(str(st_info.get("effective_date") or ""))
            )

            page_upd = ""
            for cand in (
                str(r.get("頁面更新時間", "")).strip(),
                str(st_info.get("page_updated", "")).strip(),
                str(st_info.get("lastmod", "")).strip(),
                extract_iso_date(url),
            ):
                if not cand or cand == "未標註":
                    continue
                pub_iso, fut_iso = _safe_past_iso(cand)
                if fut_iso:
                    if not reg_effective_date:
                        reg_effective_date = fut_iso
                    continue
                if pub_iso:
                    page_upd = pub_iso
                    break
            if not page_upd:
                page_upd = "未標註"

            title = normalize_chem_terms(str(r.get("頁面標題", "")).strip())
            summary = normalize_chem_terms(str(r.get("中文摘要", "")).strip())
            sub_cat = str(r.get("細分類", "")).strip()
            if sub_cat not in ALL_VALID_CATS:
                sub_cat = infer_sub_category(lv, title, summary)
            crawl_time = str(r.get("巡查時間") or r.get("日期") or "").strip()

            crawl_iso, _ = _safe_past_iso(crawl_time)
            st_first_iso, _ = _safe_past_iso(str(st_info.get("first_seen") or ""))
            if st_first_iso and crawl_iso:
                first_seen = min(st_first_iso, crawl_iso)
            else:
                first_seen = st_first_iso or crawl_iso or ""

            # 篩選與排序基準日期：優先使用發布/更新日；若「未標註」則以首次巡查日期（first_seen）為準，且嚴格 ≤ 今日
            pub_for_filter, _ = _safe_past_iso(page_upd)
            sort_filter_date = pub_for_filter or first_seen
            if sort_filter_date and sort_filter_date > today_str:
                sort_filter_date = today_str
            month_key = sort_filter_date[:7] if len(sort_filter_date) >= 7 else "未標註日期"
            color = CAT_COLOR_MAP.get(sub_cat, "yellow")

            legacy_action_col = "\u5efa\u8b70\u8655\u7f6e"
            raw_action = normalize_chem_terms(
                str(r.get("研析建議") or r.get(legacy_action_col) or "").strip()
            )

            # 合併第二階段國內落差評估欄位（優先讀 tw_gap_cache.json，次之讀 site_state.json，並支援標準化 URL 回退）
            rec_gap_key = make_record_gap_key(url, page_upd, title)
            p2_entry = gap_cache_records.get(rec_gap_key)
            if not isinstance(p2_entry, dict) and isinstance(st_info, dict):
                by_key = st_info.get("phase2_gap_by_key")
                if isinstance(by_key, dict) and isinstance(by_key.get(rec_gap_key), dict):
                    p2_entry = by_key.get(rec_gap_key)
                elif isinstance(st_info.get("phase2_gap"), dict):
                    p2_entry = st_info.get("phase2_gap")
            if not isinstance(p2_entry, dict) and norm_u:
                p2_entry = gap_cache_by_url.get(norm_u)
            if not isinstance(p2_entry, dict):
                p2_entry = {}

            mentioned_cas = [
                str(c).strip()
                for c in (p2_entry.get("mentioned_cas") or [])
                if _validate_cas(str(c).strip())
            ]
            chemical_group = [str(g).strip() for g in (p2_entry.get("chemical_group") or []) if str(g).strip()]
            intl_restricted_uses = [
                normalize_chem_terms(str(u).strip())
                for u in (p2_entry.get("intl_restricted_uses") or [])
                if str(u).strip()
            ]
            intl_use_tags = [str(t).strip() for t in (p2_entry.get("intl_use_tags") or []) if str(t).strip()]
            intl_limits = normalize_chem_terms(str(p2_entry.get("intl_limits"))) if p2_entry.get("intl_limits") else None
            use_gap_diff = _sanitize_use_gap_diff(p2_entry.get("use_gap_diff")) if isinstance(p2_entry.get("use_gap_diff"), dict) else None

            rec_source = normalize_chem_terms(str(r.get("來源機構") or "斯德哥爾摩公約").strip())
            rec_region = str(
                (cfg_by_name.get(rec_source) or {}).get("region")
                or SOURCE_REGIONS.get(rec_source, "")
            ).strip()
            rec_meta = {
                "source": rec_source,
                "region": rec_region,
                "title": title,
                "summary": summary,
                "sub_category": sub_cat,
            }

            if tw_baseline:
                tw_gap_assessment = evaluate_tw_gap_deterministic(
                    {
                        "mentioned_cas": mentioned_cas,
                        "chemical_group": chemical_group,
                        "intl_use_tags": intl_use_tags,
                    },
                    tw_baseline,
                    record_meta=rec_meta,
                )
            else:
                fallback_status, fallback_basis = classify_tw_gap_status(
                    source=rec_source,
                    title=title,
                    summary=summary,
                    sub_category=sub_cat,
                    region=rec_region,
                    mentioned_cas=mentioned_cas,
                    tw_matched_ids=[],
                    group_tw_coverage=[],
                )
                tw_gap_assessment = {
                    "status": fallback_status,
                    "status_label": TW_GAP_STATUS_LABELS[fallback_status],
                    "is_group_case": len(mentioned_cas) == 0,
                    "match_basis": fallback_basis,
                    "matched_cas": [],
                    "unmatched_cas": mentioned_cas,
                    "tw_matched_ids": [],
                    "tw_matched_substances": [],
                    "group_tw_coverage": [],
                    "inter_ministerial_alerts": [],
                }

            rec_obj = {
                "page_updated": page_upd,
                "effective_date": reg_effective_date,
                "first_seen": first_seen,
                "source": rec_source,
                "title": title,
                "url": url,
                "change_type": str(r.get("變更類型", "")).strip(),
                "level": lv,
                "sub_category": sub_cat,
                "summary": summary,
                "action": raw_action if color == "red" else "",
                "crawl_time": crawl_time,
                "eff_date": sort_filter_date,
                "month_key": month_key,
                "color": color,
                "mentioned_cas": mentioned_cas,
                "chemical_group": chemical_group,
                "intl_restricted_uses": intl_restricted_uses,
                "intl_use_tags": intl_use_tags,
                "intl_limits": intl_limits,
                "tw_gap_assessment": tw_gap_assessment,
                "use_gap_diff": use_gap_diff,
                "_orig": idx_rev,
            }

            # 依標準化 URL 去重：同網址保留最高等級／最新巡查／資訊最完整的一筆
            if norm_u and norm_u in seen_record_by_url:
                dup_pos = seen_record_by_url[norm_u]
                prev = records[dup_pos]
                prev_rank = (1 if prev["level"] == "重大" else 0, len(prev["summary"]), str(prev["crawl_time"]))
                curr_rank = (1 if rec_obj["level"] == "重大" else 0, len(rec_obj["summary"]), str(rec_obj["crawl_time"]))
                if curr_rank > prev_rank:
                    # 保留較早 first_seen 與較新 crawl_time / 有效生效日 / 較新合法頁面更新日
                    if prev["crawl_time"] > rec_obj["crawl_time"]:
                        rec_obj["crawl_time"] = prev["crawl_time"]
                    if not rec_obj["effective_date"] and prev["effective_date"]:
                        rec_obj["effective_date"] = prev["effective_date"]
                    if prev["page_updated"] != "未標註" and (
                        rec_obj["page_updated"] == "未標註" or prev["page_updated"] > rec_obj["page_updated"]
                    ):
                        rec_obj["page_updated"] = prev["page_updated"]
                    records[dup_pos] = rec_obj
                else:
                    if rec_obj["crawl_time"] > prev["crawl_time"]:
                        prev["crawl_time"] = rec_obj["crawl_time"]
                    if not prev["effective_date"] and rec_obj["effective_date"]:
                        prev["effective_date"] = rec_obj["effective_date"]
                    if rec_obj["page_updated"] != "未標註" and (
                        prev["page_updated"] == "未標註" or rec_obj["page_updated"] > prev["page_updated"]
                    ):
                        prev["page_updated"] = rec_obj["page_updated"]
                continue

            if norm_u:
                seen_record_by_url[norm_u] = len(records)
            records.append(rec_obj)

    # 三層級排序邏輯（與 docs/index.html、dashboard.py 一致）：
    # 1. 風險色系（紅色警示置頂） 2. 8 大法規分類固定順序集中 3. 同分類內依更新／巡查時間由新到舊
    def _crawl_ts(raw_time: str) -> float:
        dt = parse_to_taipei(raw_time)
        return dt.timestamp() if dt is not None else 0.0

    records.sort(
        key=lambda x: (
            0 if x["color"] == "red" else 1,
            CAT_ORDER_MAP.get(x["sub_category"], len(CATEGORIES_META)),
            -(int(x["eff_date"].replace("-", "")) if len(x["eff_date"]) == 10 else -1),
            -_crawl_ts(x["crawl_time"]),
            x["_orig"],
        )
    )
    for rec in records:
        rec.pop("_orig", None)

    source_names: list[str] = [s["name"] for s in sources_cfg if "name" in s]
    for rec in records:
        if rec["source"] and rec["source"] not in source_names:
            source_names.append(rec["source"])

    state_by_source: dict[str, list[dict]] = {name: [] for name in source_names}
    for url, info in state.items():
        if not isinstance(info, dict):
            continue
        sname = resolve_page_source(url, info, host_to_name)
        state_by_source.setdefault(sname, []).append(info)

    raw_health = load_crawl_health(HEALTH_PATH)
    health_sources = raw_health.get("sources") if isinstance(raw_health.get("sources"), dict) else {}
    sources_out: list[dict] = []
    all_last_times: list[str] = []

    for name in source_names:
        cfg = cfg_by_name.get(name, {})
        pages_list = state_by_source.get(name, [])
        last_times = [str(p.get("last_checked", "")) for p in pages_list if p.get("last_checked")]
        h_rec = health_sources.get(name) if isinstance(health_sources, dict) else None
        if isinstance(h_rec, dict) and h_rec.get("checked_at"):
            last_times.append(str(h_rec["checked_at"]))
        all_last_times.extend(last_times)
        last_checked = latest_taipei_str(last_times, default="尚未巡查")
        att_total = sum(len(p.get("attachments") or []) for p in pages_list)
        health_info = resolve_source_health(name, len(pages_list), health_sources, cfg)

        mode = str(cfg.get("mode", "crawl"))
        target_url = str(
            cfg.get("display_url")
            or (
                cfg.get("rss_url")
                if mode == "rss"
                else (
                    cfg.get("sitemap_url")
                    if mode == "sitemap"
                    else (cfg.get("api_url") if mode == "api" else cfg.get("start_url", ""))
                )
            )
        )
        prefixes = cfg.get("allowed_prefixes") or []
        prefix_str = "、".join(prefixes) if prefixes else "全站核心區塊"
        if mode == "rss":
            mode_desc = f"官方 RSS / Atom 訂閱源（支援 ETag / 304｜路徑：{prefix_str}）"
        elif mode == "probe_crawl":
            mode_desc = f"單次探測＋防戳熔斷（遇防爬驗證自動轉藍燈，下次排程重試｜路徑：{prefix_str}）"
        elif mode == "manual":
            mode_desc = "手動檢視（官方公告直達連結，不發送自動請求）"
        elif mode == "api":
            mode_desc = f"官方開放 API 巡查（路徑：{prefix_str}）"
        elif mode == "fixed_pages":
            mode_desc = f"專區定點巡查（支援 ETag / 304｜路徑：{prefix_str}）"
        elif mode == "sitemap":
            mode_desc = f"Sitemap 智慧比對（支援 ETag / 304｜路徑：{prefix_str}）"
        elif mode == "board":
            mode_desc = f"官方公告列表巡查（支援 ETag / 304｜路徑：{prefix_str}）"
        else:
            mode_desc = f"專區爬蟲巡查（支援 ETag / 304｜路徑：{prefix_str}）"

        region = str(cfg.get("region") or SOURCE_REGIONS.get(name, "其他"))
        sources_out.append(
            {
                "name": name,
                "short_name": SOURCE_SHORT_NAMES.get(name, name),
                "region": region,
                "definition": SOURCE_DEFINITIONS.get(
                    name,
                    "監測該官方機構發布之 PFAS、POPs、汞、內分泌干擾物與化學品管制法規異動。",
                ),
                "mode": mode,
                "mode_desc": mode_desc,
                "display_url": target_url,
                "page_count": len(pages_list),
                "attachment_count": att_total,
                "last_checked": last_checked,
                **health_info,
            }
        )

    region_rank = {r: idx for idx, r in enumerate(REGION_ORDER)}
    sources_out.sort(key=lambda s: region_rank.get(s["region"], len(REGION_ORDER)))

    region_names: list[str] = []
    for r_name in REGION_ORDER:
        if any(s["region"] == r_name for s in sources_out):
            region_names.append(r_name)
    for s in sources_out:
        if s["region"] not in region_names:
            region_names.append(s["region"])
    regions_out = [
        {
            "name": r_name,
            "sources": [s["name"] for s in sources_out if s["region"] == r_name],
        }
        for r_name in region_names
    ]

    generated_at = now_taipei().strftime("%Y-%m-%d %H:%M")
    last_updated = latest_taipei_str(all_last_times, default=generated_at)
    last_run_log = LOG_PATH.read_text(encoding="utf-8").strip() if LOG_PATH.exists() else ""
    health_summary = build_health_summary(sources_out, raw_health, last_updated)

    substance_groups = build_substance_groups(records, tw_baseline)
    baseline_meta = tw_baseline.get("metadata") if isinstance(tw_baseline.get("metadata"), dict) else {}
    baseline_stats = baseline_meta.get("stats") if isinstance(baseline_meta.get("stats"), dict) else {}
    tw_gap_summary = {
        "convention_adopted_count": sum(
            1 for r in records if (r.get("tw_gap_assessment") or {}).get("status") == "CONVENTION_ADOPTED"
        ),
        "us_eu_listed_review_count": sum(
            1 for r in records if (r.get("tw_gap_assessment") or {}).get("status") == "US_EU_LISTED_REVIEW"
        ),
        "other_regulations_watch_count": sum(
            1 for r in records if (r.get("tw_gap_assessment") or {}).get("status") == "OTHER_REGULATIONS_WATCH"
        ),
        "convention_deliberation_count": sum(
            1 for r in records if (r.get("tw_gap_assessment") or {}).get("status") == "CONVENTION_DELIBERATION"
        ),
        "unique_listed_substances_hit": sum(
            1 for g in substance_groups if g.get("group_type") == "listed"
        ),
        "baseline_version": str(baseline_meta.get("schema_version") or ""),
        "baseline_generated_at": str(baseline_meta.get("generated_at") or ""),
        "baseline_total_substances": int(baseline_stats.get("total_substances", len(tw_baseline.get("substances") or []))),
        "baseline_total_cas": int(baseline_stats.get("total_unique_cas_indexed", len(tw_baseline.get("cas_index") or {}))),
    }

    payload = {
        "generated_at": generated_at,
        "last_updated": last_updated,
        "last_run_log": last_run_log,
        "health_summary": health_summary,
        "tw_gap_summary": tw_gap_summary,
        "substance_groups": substance_groups,
        "categories": [
            {"name": n, "color": c, "desc": d} for n, c, d in CATEGORIES_META
        ],
        "regions": regions_out,
        "sources": sources_out,
        "records": records,
    }

    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    DATA_OUT_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    if TW_BASELINE_PATH.exists():
        shutil.copy2(TW_BASELINE_PATH, BASELINE_OUT_PATH)
    if ARCHIVE_PATH.exists():
        legacy_action_col = "\u5efa\u8b70\u8655\u7f6e"
        with ARCHIVE_PATH.open("r", encoding="utf-8-sig", newline="") as f_in:
            csv_rows = list(csv.reader(f_in))
        if csv_rows:
            csv_rows[0] = ["研析建議" if col == legacy_action_col else col for col in csv_rows[0]]
        with CSV_OUT_PATH.open("w", encoding="utf-8-sig", newline="") as f_out:
            csv.writer(f_out).writerows(csv_rows)
    NOJEKYLL_PATH.write_text("", encoding="utf-8")

    pdf_bytes = generate_pdf_report(
        records=records,
        generated_at=payload["generated_at"],
        last_updated=payload["last_updated"],
        out_path=PDF_OUT_PATH,
        source_count=len(sources_out),
        region_count=len(regions_out),
    )

    print(
        f"已建置 GitHub Pages 靜態資料：{DATA_OUT_PATH} "
        f"（來源 {len(sources_out)} 個、有效紀錄 {len(records)} 筆）"
    )
    print(
        f"已產出 PDF 摘要報表：{PDF_OUT_PATH}（大小：{len(pdf_bytes) / 1024:.1f} KB）"
    )


if __name__ == "__main__":
    build()
