"""將最新法規監測資料（sources.json / site_state.json / archive.csv）建置為 GitHub Pages 靜態資料檔。"""

import csv
import json
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent
SOURCES_PATH = BASE_DIR / "sources.json"
STATE_PATH = BASE_DIR / "site_state.json"
ARCHIVE_PATH = BASE_DIR / "archive.csv"
LOG_PATH = BASE_DIR / "last_run.log"
DOCS_DIR = BASE_DIR / "docs"
DATA_OUT_PATH = DOCS_DIR / "dashboard_data.json"
CSV_OUT_PATH = DOCS_DIR / "archive.csv"
NOJEKYLL_PATH = DOCS_DIR / ".nojekyll"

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
ALL_VALID_CATS: list[str] = [name for name, _, _ in CATEGORIES_META]

SOURCE_SHORT_NAMES: dict[str, str] = {
    "斯德哥爾摩公約": "斯德哥爾摩公約",
    "歐盟執委會環境總署 EC": "歐盟執委會 EC",
    "美國 US EPA": "美國 US EPA",
    "日本環境省 MOE": "日本環境省 MOE",
    "日本經濟產業省 METI": "日本經產省 METI",
    "澳洲工業化學品署 AICIS": "澳洲 AICIS",
    "澳洲環境部 IChEMS": "澳洲 IChEMS",
    "韓國化學物質安全院 NICS": "韓國 NICS",
    "韓國 K-REACH 資訊系統": "韓國 K-REACH",
}

SOURCE_DEFINITIONS: dict[str, str] = {
    "斯德哥爾摩公約": "聯合國《關於持久性有機污染物的斯德哥爾摩公約》官方資訊交換所，監測締約方大會（COP）決議、POPRC 審查委員會評估、新增列管物質及特定豁免到期動態。",
    "歐盟執委會環境總署 EC": "歐盟執委會環境總署官方新聞與政策平台，監測歐盟化學品永續戰略、PFAS 限制提案、REACH 附錄 17 修訂動態及相關公眾諮詢公告。",
    "美國 US EPA": "美國環境保護署（EPA）PFAS 專責新聞與管制專區，追蹤聯邦飲用水標準、TSCA 申報與限制規範、PFAS 管制清單更新及最新執法政策。",
    "日本環境省 MOE": "日本環境省化學物質審查與環境風險評估新聞專區，監測化審法審議結果、POPs 國內實施計畫、PFOS／PFOA 等物質環境基準與調查報告。",
    "日本經濟產業省 METI": "日本經濟產業省《化學物質審查及製造等規制法（化審法）》專區，監測第一種／第二種特定化學物質指定、製造輸入許可規定及產業合規公告。",
    "澳洲工業化學品署 AICIS": "澳洲工業化學品導入計畫（AICIS）官方新聞與公告中心，監測工業化學品評估報告（含 PFAS 草案評估）、名錄（Inventory）增修與公眾諮詢。",
    "澳洲環境部 IChEMS": "澳洲氣候變遷、能源、環境與水務部（DCCEEW）工業化學品環境管理標準（IChEMS）與 PFAS 專區，追蹤高關注持久性物質附表管制標準與修法路線圖。",
    "韓國化學物質安全院 NICS": "韓國氣候能源環境部化學物質安全院（NICS）法令情報與行政預告專區，監測有害化學物質指定告示、化學物質危害性審查結果（유해성심사）及分類標示修訂。",
    "韓國 K-REACH 資訊系統": "韓國化學物質資訊處理系統（K-REACH／화평법）官方公告專區，監測化學物質登錄、重點管理物質（중점관리물질）、豁免特例與試驗指引意見徵集。",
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
            or "附錄 17" in blob
            or "附錄17" in blob
            or ("reach" in blob and "k-reach" not in blob)
        ):
            return "REACH Annex XVII規定變動"
        if any(
            k in blob
            for k in ("pfas", "pfos", "pfoa", "pfhxs", "全氟", "과불화화합물", "과불화")
        ):
            return "PFAS管制清單更新"
        if any(k in blob for k in ("豁免", "exemption", "면제", "특례")):
            return "豁免到期"
        if any(
            k in blob
            for k in (
                "新增",
                "列管",
                "指定",
                "第一種特定",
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
                "views",
                "comment",
                "have your say",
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
                "poprc",
                "회의",
                "설명회",
                "공청회",
                "위원회",
            )
        ):
            return "會議預告"
        return "修法草案討論"


def resolve_page_source(url: str, info: dict, host_to_name: dict[str, str]) -> str:
    if isinstance(info, dict) and info.get("source"):
        return str(info["source"])
    host = (urlparse(url).hostname or "").lower()
    for allowed_host, name in host_to_name.items():
        if host == allowed_host or host.endswith("." + allowed_host):
            return name
    return "其他來源"


def build() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    sources_cfg: list[dict] = (
        json.loads(SOURCES_PATH.read_text(encoding="utf-8"))
        if SOURCES_PATH.exists()
        else []
    )
    state: dict = (
        json.loads(STATE_PATH.read_text(encoding="utf-8"))
        if STATE_PATH.exists()
        else {}
    )

    host_to_name = {
        s["allowed_host"].lower(): s["name"]
        for s in sources_cfg
        if "allowed_host" in s and "name" in s
    }

    records: list[dict] = []
    if ARCHIVE_PATH.exists():
        with ARCHIVE_PATH.open("r", encoding="utf-8-sig", newline="") as f:
            raw_rows = list(csv.DictReader(f))
        for idx_rev, r in enumerate(reversed(raw_rows)):
            lv = str(r.get("分級", "")).strip()
            if lv not in ("重大", "重要"):
                continue
            url = str(r.get("網址", "")).strip()
            st_info = state.get(url) if isinstance(state.get(url), dict) else {}
            page_upd = (
                str(r.get("頁面更新時間", "")).strip()
                or str(st_info.get("page_updated", "")).strip()
                or extract_iso_date(str(st_info.get("lastmod", "")))
                or extract_iso_date(url)
                or "未標註"
            )
            title = str(r.get("頁面標題", "")).strip()
            summary = str(r.get("中文摘要", "")).strip()
            sub_cat = str(r.get("細分類", "")).strip()
            if sub_cat not in ALL_VALID_CATS:
                sub_cat = infer_sub_category(lv, title, summary)
            crawl_time = str(r.get("巡查時間") or r.get("日期") or "").strip()
            eff_date = extract_iso_date(page_upd) or extract_iso_date(crawl_time) or ""
            month_key = eff_date[:7] if len(eff_date) >= 7 else "未標註日期"
            color = CAT_COLOR_MAP.get(sub_cat, "yellow")

            records.append(
                {
                    "page_updated": page_upd,
                    "source": str(r.get("來源機構") or "斯德哥爾摩公約").strip(),
                    "title": title,
                    "url": url,
                    "change_type": str(r.get("變更類型", "")).strip(),
                    "level": lv,
                    "sub_category": sub_cat,
                    "summary": summary,
                    "action": str(r.get("建議處置", "")).strip(),
                    "crawl_time": crawl_time,
                    "eff_date": eff_date,
                    "month_key": month_key,
                    "color": color,
                    "_orig": idx_rev,
                }
            )

    # 與 dashboard.py 完全一致的排序邏輯：紅色置頂 -> 日期由新到舊 -> 最新巡查在前
    records.sort(
        key=lambda x: (
            0 if x["color"] == "red" else 1,
            -(int(x["eff_date"].replace("-", "")) if len(x["eff_date"]) == 10 else -1),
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

    cfg_by_name = {s["name"]: s for s in sources_cfg if "name" in s}
    sources_out: list[dict] = []
    all_last_times: list[str] = []

    for name in source_names:
        cfg = cfg_by_name.get(name, {})
        pages_list = state_by_source.get(name, [])
        last_times = [str(p.get("last_checked", "")) for p in pages_list if p.get("last_checked")]
        all_last_times.extend(last_times)
        last_checked = max(last_times)[:16].replace("T", " ") if last_times else "尚未巡查"
        att_total = sum(len(p.get("attachments") or []) for p in pages_list)

        mode = str(cfg.get("mode", "crawl"))
        target_url = str(
            cfg.get("display_url")
            or (cfg.get("sitemap_url") if mode == "sitemap" else cfg.get("start_url", ""))
        )
        prefixes = cfg.get("allowed_prefixes") or []
        prefix_str = "、".join(prefixes) if prefixes else "全站核心區塊"
        if mode == "sitemap":
            mode_desc = f"Sitemap 智慧比對（路徑：{prefix_str}）"
        elif mode == "board":
            mode_desc = f"官方公告列表巡查（路徑：{prefix_str}）"
        else:
            mode_desc = f"專區爬蟲巡查（路徑：{prefix_str}）"

        sources_out.append(
            {
                "name": name,
                "short_name": SOURCE_SHORT_NAMES.get(name, name),
                "definition": SOURCE_DEFINITIONS.get(
                    name,
                    "監測該官方機構發布之 PFAS、POPs、內分泌干擾物與化學品管制法規異動。",
                ),
                "mode": mode,
                "mode_desc": mode_desc,
                "display_url": target_url,
                "page_count": len(pages_list),
                "attachment_count": att_total,
                "last_checked": last_checked,
            }
        )

    last_updated = (
        max(all_last_times)[:16].replace("T", " ")
        if all_last_times
        else datetime.now().strftime("%Y-%m-%d %H:%M")
    )
    last_run_log = LOG_PATH.read_text(encoding="utf-8").strip() if LOG_PATH.exists() else ""

    payload = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "last_updated": last_updated,
        "last_run_log": last_run_log,
        "categories": [
            {"name": n, "color": c, "desc": d} for n, c, d in CATEGORIES_META
        ],
        "sources": sources_out,
        "records": records,
    }

    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    DATA_OUT_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    if ARCHIVE_PATH.exists():
        shutil.copyfile(ARCHIVE_PATH, CSV_OUT_PATH)
    NOJEKYLL_PATH.write_text("", encoding="utf-8")

    print(
        f"已建置 GitHub Pages 靜態資料：{DATA_OUT_PATH} "
        f"（來源 {len(sources_out)} 個、有效紀錄 {len(records)} 筆）"
    )


if __name__ == "__main__":
    build()
