import html
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from build_pages import (
    REGION_ORDER,
    SOURCE_DEFINITIONS,
    SOURCE_REGIONS,
    SOURCE_SHORT_NAMES,
    build_health_summary,
    infer_sub_category,
    latest_taipei_str,
    load_crawl_health,
    now_taipei,
    parse_to_taipei,
    resolve_source_health,
)

BASE_DIR = Path(__file__).resolve().parent
SOURCES_PATH = BASE_DIR / "sources.json"
ARCHIVE_PATH = BASE_DIR / "archive.csv"
STATE_PATH = BASE_DIR / "site_state.json"
CRAWLER_PATH = BASE_DIR / "crawler.py"
ISO_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
PFAS_KEYWORD_RE = re.compile(r"PFAS|PFOS|PFOA|PFHxS|PFCA|全氟|多氟", re.IGNORECASE)


def is_pfas_mask(frame: pd.DataFrame) -> pd.Series:
    if frame.empty:
        return pd.Series(False, index=frame.index, dtype=bool)
    sub_col = frame["細分類"].fillna("").astype(str) if "細分類" in frame.columns else pd.Series("", index=frame.index)
    title_col = frame["頁面標題"].fillna("").astype(str) if "頁面標題" in frame.columns else pd.Series("", index=frame.index)
    summary_col = frame["中文摘要"].fillna("").astype(str) if "中文摘要" in frame.columns else pd.Series("", index=frame.index)
    return (
        sub_col.str.contains("PFAS", case=False, na=False)
        | title_col.str.contains(PFAS_KEYWORD_RE, na=False)
        | summary_col.str.contains(PFAS_KEYWORD_RE, na=False)
    )

# 8 大法規動態類別定義：(類別名稱, 色系邏輯 'red'|'yellow', 判定定義說明)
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

st.set_page_config(
    page_title="國際法規與趨勢監測儀表板",
    layout="wide",
)

st.markdown(
    """
<style>
.hero-tag {
    color: #00D4FF;
    font-size: 0.85rem;
    font-weight: 700;
    letter-spacing: 0.12em;
    margin-bottom: 0.2rem;
    text-align: left;
}
.hero-title {
    font-size: 2rem;
    font-weight: 800;
    margin-top: 0;
    margin-bottom: 0.3rem;
    text-align: left;
}
.hero-sub {
    color: #94A3B8;
    font-size: 1rem;
    margin-bottom: 1.1rem;
}
/* 頂部國家／機構純文字按鈕卡片樣式 */
section.main [data-testid="stHorizontalBlock"] button,
section[data-testid="stMain"] [data-testid="stHorizontalBlock"] button {
    min-height: 76px !important;
    border-radius: 12px !important;
    padding: 12px 10px !important;
    font-weight: 700 !important;
    font-size: 1rem !important;
    line-height: 1.45 !important;
    white-space: pre-line !important;
    transition: all 0.18s ease !important;
}
section.main [data-testid="stHorizontalBlock"] button[kind="secondary"],
section[data-testid="stMain"] [data-testid="stHorizontalBlock"] button[kind="secondary"] {
    background: #141B2D !important;
    border: 1px solid #2A3954 !important;
    color: #CBD5E1 !important;
}
section.main [data-testid="stHorizontalBlock"] button[kind="secondary"]:hover,
section[data-testid="stMain"] [data-testid="stHorizontalBlock"] button[kind="secondary"]:hover {
    border-color: #00D4FF !important;
    background: #1A2740 !important;
    color: #FFFFFF !important;
    transform: translateY(-2px);
}
section.main [data-testid="stHorizontalBlock"] button[kind="primary"],
section[data-testid="stMain"] [data-testid="stHorizontalBlock"] button[kind="primary"] {
    background: linear-gradient(135deg, #0B314E 0%, #172A4A 100%) !important;
    border: 2px solid #00D4FF !important;
    box-shadow: 0 0 16px rgba(0, 212, 255, 0.32) !important;
    color: #FFFFFF !important;
}
/* 頂部統計區容器查詢（>= 1050px 左右 3:7 並排，< 1050px 自動退回 100% 上下堆疊） */
.top-stats-container {
    width: 100%;
    container-type: inline-size;
    container-name: st-main-area;
}
.top-stats-layout {
    display: grid;
    grid-template-columns: 1fr;
    gap: 20px;
    margin-top: 4px;
}
.stats-kpi-panel,
.stats-cat-panel {
    display: flex;
    flex-direction: column;
    min-width: 0;
}
.stats-panel-head {
    display: flex;
    flex-direction: column;
    justify-content: flex-end;
    margin-bottom: 10px;
}
.stats-section-title {
    font-size: 1.18rem;
    font-weight: 800;
    color: #F8FAFC;
    line-height: 1.35;
    margin: 0 0 4px 0;
}
.stats-section-caption {
    font-size: 0.84rem;
    color: #94A3B8;
    line-height: 1.48;
    margin: 0;
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
}
.stats-dot {
    display: inline-block;
    width: 8px;
    height: 8px;
    border-radius: 50%;
    flex-shrink: 0;
}
.stats-dot-red { background: #FF4B7D; }
.stats-dot-yellow { background: #F59E0B; }
.kpi-grid-2 {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 14px;
}
.kpi-focus-card {
    background: #141B2D;
    border: 1px solid #1E293B;
    border-radius: 12px;
    padding: 15px 16px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    gap: 10px;
}
.kpi-focus-red {
    border-left: 4px solid #FF4B7D;
    background: linear-gradient(180deg, rgba(255, 75, 125, 0.12) 0%, #141B2D 52%);
    border-color: rgba(255, 75, 125, 0.36);
}
.kpi-focus-yellow {
    border-left: 4px solid #F59E0B;
    background: linear-gradient(180deg, rgba(245, 158, 11, 0.12) 0%, #141B2D 52%);
    border-color: rgba(245, 158, 11, 0.36);
}
.kpi-card-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
}
.kpi-label {
    font-size: 0.96rem;
    font-weight: 700;
    color: #F8FAFC;
    display: inline-flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
    min-width: 0;
}
.kpi-scope-chip {
    display: inline-flex;
    align-items: center;
    padding: 1px 8px;
    border-radius: 999px;
    font-size: 0.72rem;
    font-weight: 700;
    background: #1E293B;
    border: 1px solid #334155;
    color: #CBD5E1;
}
.kpi-value {
    font-size: 1.78rem;
    font-weight: 800;
    line-height: 1;
    white-space: nowrap;
    flex-shrink: 0;
    padding: 3px 10px;
    border-radius: 8px;
    font-variant-numeric: tabular-nums;
}
.kpi-value-red {
    background: rgba(255, 75, 125, 0.2);
    border: 1px solid rgba(255, 75, 125, 0.45);
    color: #FF85A6;
}
.kpi-value-yellow {
    background: rgba(245, 158, 11, 0.2);
    border: 1px solid rgba(245, 158, 11, 0.45);
    color: #FCD34D;
}
.kpi-unit {
    font-size: 0.85rem;
    font-weight: 600;
    margin-left: 3px;
    opacity: 0.9;
}
.kpi-sub {
    font-size: 0.82rem;
    color: #94A3B8;
    line-height: 1.48;
    border-top: 1px solid #222F46;
    padding-top: 8px;
}
/* 8 大法規類別卡片網格（4 欄 × 2 列） */
.cat-grid-8 {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 12px;
    margin-top: 0;
}
.cat-card {
    background: #141B2D;
    border-radius: 12px;
    padding: 13px 14px 12px 14px;
    border: 1px solid #1E293B;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    min-width: 0;
}
.cat-card-red {
    border-top: 4px solid #FF4B7D;
    background: linear-gradient(180deg, rgba(255, 75, 125, 0.08) 0%, #141B2D 45%);
}
.cat-card-yellow {
    border-top: 4px solid #F59E0B;
    background: linear-gradient(180deg, rgba(245, 158, 11, 0.08) 0%, #141B2D 45%);
}
.cat-card-top {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 6px;
    margin-bottom: 8px;
}
.cat-card-title {
    font-size: 0.9rem;
    font-weight: 700;
    color: #F8FAFC;
    line-height: 1.32;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
    overflow-wrap: break-word;
}
.cat-card-num-red {
    font-size: 1.42rem;
    font-weight: 800;
    color: #FF6B93;
    line-height: 1;
    white-space: nowrap;
    flex-shrink: 0;
    padding: 2px 8px;
    border-radius: 7px;
    background: rgba(255, 75, 125, 0.16);
    border: 1px solid rgba(255, 75, 125, 0.36);
}
.cat-card-num-yellow {
    font-size: 1.42rem;
    font-weight: 800;
    color: #FBBF24;
    line-height: 1;
    white-space: nowrap;
    flex-shrink: 0;
    padding: 2px 8px;
    border-radius: 7px;
    background: rgba(245, 158, 11, 0.16);
    border: 1px solid rgba(245, 158, 11, 0.36);
}
.cat-card-unit {
    font-size: 0.78rem;
    font-weight: 600;
    color: #CBD5E1;
    margin-left: 2px;
}
.cat-card-desc {
    font-size: 0.8rem;
    color: #94A3B8;
    line-height: 1.46;
    border-top: 1px solid #222F46;
    padding-top: 8px;
}
@container st-main-area (min-width: 1050px) {
    .top-stats-layout {
        grid-template-columns: minmax(0, 3fr) minmax(0, 7fr);
        grid-template-rows: auto 1fr;
        column-gap: 18px;
        row-gap: 0;
        align-items: stretch;
    }
    .stats-kpi-panel,
    .stats-cat-panel {
        display: grid;
        grid-template-rows: subgrid;
        grid-row: span 2;
    }
    .stats-kpi-panel .kpi-grid-2 {
        grid-template-columns: 1fr;
        grid-template-rows: 1fr 1fr;
        gap: 12px;
        height: 100%;
    }
    .stats-kpi-panel .kpi-focus-card {
        height: 100%;
    }
    .stats-kpi-panel .kpi-card-top {
        align-items: flex-start;
    }
    .stats-kpi-panel .kpi-value {
        font-size: 1.65rem;
    }
    .stats-cat-panel .cat-grid-8 {
        grid-template-columns: repeat(4, minmax(0, 1fr));
        gap: 10px;
        height: 100%;
    }
    .stats-cat-panel .cat-card {
        padding: 11px 12px 10px;
    }
    .stats-cat-panel .cat-card-title {
        font-size: 0.84rem;
    }
    .stats-cat-panel .cat-card-num-red,
    .stats-cat-panel .cat-card-num-yellow {
        font-size: 1.28rem;
    }
    .stats-cat-panel .cat-card-desc {
        font-size: 0.76rem;
        line-height: 1.42;
    }
}
@container st-main-area (min-width: 1050px) and (max-width: 1240px) {
    .top-stats-layout {
        column-gap: 14px;
    }
    .stats-kpi-panel .kpi-focus-card {
        padding: 12px 13px;
    }
    .stats-kpi-panel .kpi-value {
        font-size: 1.45rem;
    }
    .stats-cat-panel .cat-grid-8 {
        gap: 8px;
    }
    .stats-cat-panel .cat-card {
        padding: 10px 10px 9px;
    }
    .stats-cat-panel .cat-card-title {
        font-size: 0.8rem;
    }
    .stats-cat-panel .cat-card-num-red,
    .stats-cat-panel .cat-card-num-yellow {
        font-size: 1.15rem;
        padding: 2px 6px;
    }
}
@container st-main-area (max-width: 860px) {
    .cat-grid-8 {
        grid-template-columns: repeat(2, minmax(0, 1fr));
    }
}
@container st-main-area (max-width: 640px) {
    .kpi-grid-2 {
        grid-template-columns: 1fr;
    }
}
@container st-main-area (max-width: 540px) {
    .cat-grid-8 {
        grid-template-columns: 1fr;
    }
}
/* 自適應自動換行紀錄表（零水平捲軸） */
.reg-table {
    width: 100%;
    table-layout: fixed;
    border-collapse: collapse;
    background: #141B2D;
    border-radius: 12px;
    overflow: hidden;
    border: 1px solid #1E293B;
    font-size: 0.9rem;
    margin-top: 6px;
}
.reg-table th {
    background: #1B253B;
    color: #94A3B8;
    font-weight: 700;
    text-align: left;
    padding: 12px 10px;
    border-bottom: 1px solid #293548;
}
.reg-table td {
    padding: 12px 10px;
    border-bottom: 1px solid #1E293B;
    color: #E2E8F0;
    vertical-align: top;
    white-space: normal;
    word-break: break-word;
    line-height: 1.55;
}
.reg-table tr:hover td {
    background: #192236;
}
.reg-link {
    color: #38BDF8;
    text-decoration: none;
    font-weight: 600;
}
.reg-link:hover {
    text-decoration: underline;
}
.cat-badge-red {
    display: inline-block;
    background: rgba(255, 75, 125, 0.18);
    color: #FF85A6;
    border: 1px solid #FF4B7D;
    padding: 3px 9px;
    border-radius: 7px;
    font-size: 0.8rem;
    font-weight: 700;
}
.cat-badge-yellow {
    display: inline-block;
    background: rgba(245, 158, 11, 0.18);
    color: #FCD34D;
    border: 1px solid #F59E0B;
    padding: 3px 9px;
    border-radius: 7px;
    font-size: 0.8rem;
    font-weight: 700;
}
.muted-time {
    color: #64748B;
    font-size: 0.82rem;
}
.seq-badge {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    min-width: 32px;
    padding: 2px 8px;
    margin-right: 6px;
    border-radius: 999px;
    background: rgba(148, 163, 184, 0.16);
    border: 1px solid #475569;
    color: #F8FAFC;
    font-size: 0.78rem;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
}
/* 可折疊商務卡片橫條樣式 */
[data-testid="stExpander"] details {
    background: #141B2D;
    border: 1px solid #2A3954;
    border-radius: 12px;
    transition: border-color 0.18s ease;
}
[data-testid="stExpander"] details:hover {
    border-color: rgba(56, 189, 248, 0.55);
}
[data-testid="stExpander"] summary {
    cursor: pointer;
    font-weight: 700;
}
[data-testid="stExpander"] summary:hover {
    background: #1A2740;
    border-radius: 11px;
}
/* 爬蟲健康度純 CSS 狀態圓點 */
.health-status-cell {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    font-weight: 700;
    white-space: nowrap;
}
.health-dot {
    display: inline-block;
    width: 8px;
    height: 8px;
    border-radius: 50%;
    flex-shrink: 0;
}
.health-dot-ok { background: #22C55E; }
.health-dot-manual { background: #3B82F6; }
.health-dot-warn { background: #F59E0B; }
.health-dot-err { background: #EF4444; }
.health-status-ok { color: #4ADE80; }
.health-status-manual { color: #60A5FA; }
.health-status-warn { color: #FBBF24; }
.health-status-err { color: #FCA5A5; }
.health-note-ok { color: #94A3B8; font-size: 0.84rem; }
.health-note-manual { color: #E2E8F0; font-size: 0.84rem; }
.health-note-warn { color: #FBBF24; font-size: 0.84rem; font-weight: 600; }
.health-note-err { color: #FCA5A5; font-size: 0.84rem; font-weight: 600; }
/* 頂部單一彙整「監測狀態」膠囊按鈕（依最高嚴重度動態變色） */
[class*="st-key-top_health_status_btn_"] button {
    min-height: 46px !important;
    border-radius: 999px !important;
    padding: 8px 18px !important;
    font-size: 0.92rem !important;
    font-weight: 700 !important;
    line-height: 1.3 !important;
    white-space: nowrap !important;
    display: inline-flex !important;
    align-items: center !important;
    justify-content: center !important;
    gap: 8px !important;
    transition: all 0.16s ease !important;
}
[class*="st-key-top_health_status_btn_"] button::before {
    content: "";
    display: inline-block;
    width: 9px;
    height: 9px;
    border-radius: 50%;
    flex-shrink: 0;
}
.st-key-top_health_status_btn_ok button {
    background: rgba(34, 197, 94, 0.14) !important;
    border: 1px solid rgba(74, 222, 128, 0.45) !important;
    color: #86EFAC !important;
}
.st-key-top_health_status_btn_ok button:hover {
    background: rgba(34, 197, 94, 0.24) !important;
    border-color: #4ADE80 !important;
    color: #DCFCE7 !important;
}
.st-key-top_health_status_btn_ok button::before {
    background: #22C55E;
    box-shadow: 0 0 6px rgba(34, 197, 94, 0.7);
}
.st-key-top_health_status_btn_manual button {
    background: rgba(59, 130, 246, 0.15) !important;
    border: 1px solid rgba(96, 165, 250, 0.48) !important;
    color: #93C5FD !important;
}
.st-key-top_health_status_btn_manual button:hover {
    background: rgba(59, 130, 246, 0.26) !important;
    border-color: #60A5FA !important;
    color: #DBEAFE !important;
}
.st-key-top_health_status_btn_manual button::before {
    background: #3B82F6;
    box-shadow: 0 0 6px rgba(59, 130, 246, 0.7);
}
.st-key-top_health_status_btn_warn button {
    background: rgba(249, 115, 22, 0.16) !important;
    border: 1px solid rgba(251, 146, 60, 0.52) !important;
    color: #FDBA74 !important;
}
.st-key-top_health_status_btn_warn button:hover {
    background: rgba(249, 115, 22, 0.28) !important;
    border-color: #FB923C !important;
    color: #FFEDD5 !important;
}
.st-key-top_health_status_btn_warn button::before {
    background: #F97316;
    box-shadow: 0 0 6px rgba(249, 115, 22, 0.75);
}
.st-key-top_health_status_btn_err button {
    background: rgba(239, 68, 68, 0.16) !important;
    border: 1px solid rgba(248, 113, 113, 0.52) !important;
    color: #FCA5A5 !important;
}
.st-key-top_health_status_btn_err button:hover {
    background: rgba(239, 68, 68, 0.28) !important;
    border-color: #F87171 !important;
    color: #FEE2E2 !important;
}
.st-key-top_health_status_btn_err button::before {
    background: #F95738;
    box-shadow: 0 0 6px rgba(249, 87, 56, 0.8);
}
/* PFAS 焦點專區一鍵切換膠囊按鈕（高對比、等寬數字、覆寫水平卡片按鈕最小高度） */
section.main [data-testid="stHorizontalBlock"] [class*="st-key-pfas_focus_btn_"] button,
section[data-testid="stMain"] [data-testid="stHorizontalBlock"] [class*="st-key-pfas_focus_btn_"] button,
[class*="st-key-pfas_focus_btn_"] button {
    min-height: 40px !important;
    height: 40px !important;
    border-radius: 999px !important;
    padding: 0 14px !important;
    font-size: 0.88rem !important;
    font-weight: 700 !important;
    line-height: 1.2 !important;
    white-space: nowrap !important;
    font-variant-numeric: tabular-nums !important;
    display: inline-flex !important;
    align-items: center !important;
    justify-content: center !important;
    gap: 7px !important;
    transform: none !important;
    transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease, box-shadow 0.15s ease !important;
}
[class*="st-key-pfas_focus_btn_"] button::before {
    content: "";
    display: inline-block;
    width: 7px;
    height: 7px;
    border-radius: 50%;
    flex-shrink: 0;
}
section.main [data-testid="stHorizontalBlock"] .st-key-pfas_focus_btn_off button,
section[data-testid="stMain"] [data-testid="stHorizontalBlock"] .st-key-pfas_focus_btn_off button,
.st-key-pfas_focus_btn_off button {
    background: #0F2942 !important;
    border: 1.5px solid #38BDF8 !important;
    color: #BAE6FD !important;
    box-shadow: none !important;
}
section.main [data-testid="stHorizontalBlock"] .st-key-pfas_focus_btn_off button:hover,
section[data-testid="stMain"] [data-testid="stHorizontalBlock"] .st-key-pfas_focus_btn_off button:hover,
.st-key-pfas_focus_btn_off button:hover {
    background: #163B5E !important;
    border-color: #7DD3FC !important;
    color: #F0F9FF !important;
    transform: none !important;
}
.st-key-pfas_focus_btn_off button::before {
    background: #38BDF8;
    box-shadow: 0 0 6px rgba(56, 189, 248, 0.75);
}
section.main [data-testid="stHorizontalBlock"] .st-key-pfas_focus_btn_on button,
section[data-testid="stMain"] [data-testid="stHorizontalBlock"] .st-key-pfas_focus_btn_on button,
.st-key-pfas_focus_btn_on button {
    background: #38BDF8 !important;
    border: 1.5px solid #7DD3FC !important;
    color: #082F49 !important;
    box-shadow: 0 0 0 3px rgba(56, 189, 248, 0.28), 0 2px 10px rgba(56, 189, 248, 0.30) !important;
}
section.main [data-testid="stHorizontalBlock"] .st-key-pfas_focus_btn_on button:hover,
section[data-testid="stMain"] [data-testid="stHorizontalBlock"] .st-key-pfas_focus_btn_on button:hover,
.st-key-pfas_focus_btn_on button:hover {
    background: #7DD3FC !important;
    border-color: #BAE6FD !important;
    color: #082F49 !important;
    transform: none !important;
}
.st-key-pfas_focus_btn_on button::before {
    background: #082F49;
    box-shadow: none;
}
@media (prefers-color-scheme: light) {
    section.main [data-testid="stHorizontalBlock"] .st-key-pfas_focus_btn_off button,
    section[data-testid="stMain"] [data-testid="stHorizontalBlock"] .st-key-pfas_focus_btn_off button,
    .st-key-pfas_focus_btn_off button {
        background: #E0F2FE !important;
        border: 1.5px solid #0284C7 !important;
        color: #0369A1 !important;
    }
    section.main [data-testid="stHorizontalBlock"] .st-key-pfas_focus_btn_off button:hover,
    section[data-testid="stMain"] [data-testid="stHorizontalBlock"] .st-key-pfas_focus_btn_off button:hover,
    .st-key-pfas_focus_btn_off button:hover {
        background: #BAE6FD !important;
        border-color: #0369A1 !important;
        color: #0C4A6E !important;
    }
    .st-key-pfas_focus_btn_off button::before {
        background: #0284C7;
        box-shadow: none;
    }
    section.main [data-testid="stHorizontalBlock"] .st-key-pfas_focus_btn_on button,
    section[data-testid="stMain"] [data-testid="stHorizontalBlock"] .st-key-pfas_focus_btn_on button,
    .st-key-pfas_focus_btn_on button {
        background: #0369A1 !important;
        border: 1.5px solid #0369A1 !important;
        color: #FFFFFF !important;
        box-shadow: 0 0 0 3px rgba(2, 132, 199, 0.22), 0 2px 8px rgba(3, 105, 161, 0.25) !important;
    }
    section.main [data-testid="stHorizontalBlock"] .st-key-pfas_focus_btn_on button:hover,
    section[data-testid="stMain"] [data-testid="stHorizontalBlock"] .st-key-pfas_focus_btn_on button:hover,
    .st-key-pfas_focus_btn_on button:hover {
        background: #075985 !important;
        border-color: #075985 !important;
        color: #FFFFFF !important;
    }
    .st-key-pfas_focus_btn_on button::before {
        background: #FFFFFF;
        box-shadow: none;
    }
}
/* 紅燈完整卡片與黃燈單行折疊降噪樣式 */
.record-stack {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin-top: 6px;
}
.red-record-card {
    background: #141B2D;
    border: 1px solid rgba(255, 75, 125, 0.42);
    border-left: 4px solid #FF4B7D;
    border-radius: 10px;
    padding: 12px 15px;
}
.red-record-meta {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 6px;
    margin-bottom: 6px;
}
.red-record-badges {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
}
.meta-pill-dark {
    display: inline-flex;
    align-items: center;
    height: 23px;
    padding: 0 9px;
    border-radius: 999px;
    font-size: 0.76rem;
    font-weight: 700;
    background: #1E293B;
    border: 1px solid #334155;
    color: #E2E8F0;
    white-space: nowrap;
}
.meta-pill-effective {
    display: inline-flex;
    align-items: center;
    height: 23px;
    padding: 0 9px;
    border-radius: 999px;
    font-size: 0.76rem;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
    background: rgba(139, 92, 246, 0.22);
    border: 1px solid rgba(167, 139, 250, 0.60);
    color: #DDD6FE;
    white-space: nowrap;
}
.red-record-title {
    font-size: 0.98rem;
    font-weight: 700;
    margin-bottom: 6px;
}
.red-record-summary {
    color: #E2E8F0;
    font-size: 0.88rem;
    line-height: 1.55;
}
.red-record-action {
    margin-top: 8px;
    padding: 7px 11px;
    border-radius: 7px;
    background: #0F172A;
    border: 1px solid #293548;
    font-size: 0.84rem;
    color: #CBD5E1;
}
details.yellow-compact-item {
    background: #141B2D;
    border: 1px solid #24324B;
    border-left: 3px solid #F59E0B;
    border-radius: 9px;
    overflow: hidden;
    transition: background-color 0.15s ease, border-color 0.15s ease;
}
details.yellow-compact-item:hover {
    background: #1A253B;
    border-color: rgba(245, 158, 11, 0.55);
}
details.yellow-compact-item summary {
    list-style: none;
    cursor: pointer;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 12px;
    min-height: 40px;
}
details.yellow-compact-item summary::-webkit-details-marker {
    display: none;
}
.yellow-title-cell {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: 0.9rem;
    font-weight: 700;
}
.yellow-arrow {
    color: #94A3B8;
    font-size: 0.72rem;
    flex-shrink: 0;
    transition: transform 0.18s ease, color 0.15s ease;
}
details.yellow-compact-item[open] .yellow-arrow {
    transform: rotate(180deg);
    color: #FCD34D;
}
.yellow-summary-body {
    padding: 9px 14px 10px 16px;
    border-top: 1px solid #24324B;
    background: #0F172A;
    color: #E2E8F0;
    font-size: 0.86rem;
    line-height: 1.55;
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 12px;
}
</style>
""",
    unsafe_allow_html=True,
)


def extract_iso_date(raw: str) -> str:
    if not raw:
        return ""
    m = ISO_DATE_RE.search(str(raw))
    return m.group(1) if m else ""


def load_sources() -> list[dict]:
    if not SOURCES_PATH.exists():
        return []
    try:
        return json.loads(SOURCES_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def load_site_state() -> dict:
    if not STATE_PATH.exists():
        return {}
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def load_archive(state: dict) -> pd.DataFrame:
    legacy_action_col = "\u5efa\u8b70\u8655\u7f6e"
    cols = [
        "頁面更新時間",
        "法規生效日期",
        "來源機構",
        "頁面標題",
        "網址",
        "變更類型",
        "分級",
        "細分類",
        "中文摘要",
        "研析建議",
        "巡查時間",
    ]
    if not ARCHIVE_PATH.exists():
        return pd.DataFrame(columns=cols + ["_first_seen", "_eff_date", "_month_key", "_color"])
    df = pd.read_csv(ARCHIVE_PATH, encoding="utf-8-sig").fillna("")
    if "研析建議" not in df.columns and legacy_action_col in df.columns:
        df = df.rename(columns={legacy_action_col: "研析建議"})

    if "分級" in df.columns:
        df = df[df["分級"].isin(["重大", "重要"])].copy()

    if "來源機構" not in df.columns:
        df["來源機構"] = "斯德哥爾摩公約"
    if "巡查時間" not in df.columns:
        df["巡查時間"] = df["日期"] if "日期" in df.columns else ""
    if "法規生效日期" not in df.columns:
        df["法規生效日期"] = ""

    today_str = now_taipei().strftime("%Y-%m-%d")

    def _safe_past(raw_val: str) -> tuple[str, str]:
        iso = extract_iso_date(str(raw_val or ""))
        if not iso:
            return "", ""
        if iso > today_str:
            return "", iso
        return iso, ""

    clean_pub_dates: list[str] = []
    clean_reg_eff_dates: list[str] = []
    first_seen_dates: list[str] = []
    for _, row in df.iterrows():
        u = str(row.get("網址", "")).strip()
        st_info = state.get(u) if isinstance(state.get(u), dict) else {}
        reg_eff = (
            extract_iso_date(str(row.get("法規生效日期", "")))
            or extract_iso_date(str(st_info.get("effective_date", "")))
        )
        pub_dt = ""
        for cand in (
            str(row.get("頁面更新時間", "")).strip() if "頁面更新時間" in df.columns else "",
            str(st_info.get("page_updated", "")).strip(),
            str(st_info.get("lastmod", "")).strip(),
            extract_iso_date(u),
        ):
            if not cand or cand == "未標註":
                continue
            p_iso, fut_iso = _safe_past(cand)
            if fut_iso:
                if not reg_eff:
                    reg_eff = fut_iso
                continue
            if p_iso:
                pub_dt = p_iso
                break
        clean_pub_dates.append(pub_dt or "未標註")
        clean_reg_eff_dates.append(reg_eff)

        c_iso, _ = _safe_past(str(row.get("巡查時間", "")))
        s_iso, _ = _safe_past(str(st_info.get("first_seen", "")))
        if s_iso and c_iso:
            first_seen_dates.append(min(s_iso, c_iso))
        else:
            first_seen_dates.append(s_iso or c_iso or "")

    df["頁面更新時間"] = clean_pub_dates
    df["法規生效日期"] = clean_reg_eff_dates
    df["_first_seen"] = first_seen_dates

    if "細分類" not in df.columns:
        df["細分類"] = ""

    fixed_subs: list[str] = []
    for _, row in df.iterrows():
        lv = str(row["分級"]).strip()
        sc = str(row["細分類"]).strip()
        if sc not in ALL_VALID_CATS:
            sc = infer_sub_category(lv, str(row.get("頁面標題", "")), str(row.get("中文摘要", "")))
        fixed_subs.append(sc)
    df["細分類"] = fixed_subs

    for c in cols:
        if c not in df.columns:
            df[c] = ""
    df = df[cols + ["_first_seen"]].iloc[::-1].reset_index(drop=True)

    eff_dates: list[str] = []
    for _, r in df.iterrows():
        d1, _ = _safe_past(str(r["頁面更新時間"]))
        d2, _ = _safe_past(str(r["_first_seen"]))
        base_d = d1 or d2 or ""
        if base_d and base_d > today_str:
            base_d = today_str
        eff_dates.append(base_d)
    df["_eff_date"] = eff_dates
    df["_month_key"] = [d[:7] if len(d) >= 7 else "未標註日期" for d in eff_dates]
    df["_color"] = [CAT_COLOR_MAP.get(str(c), "yellow") for c in df["細分類"]]

    # 三層級排序邏輯：1. 紅色警示置頂 2. 同色系內依 8 大分類固定順序集中 3. 同分類內依更新／巡查時間由新到舊
    df["_priority"] = df["_color"].map({"red": 0, "yellow": 1}).fillna(2)
    df["_cat_order"] = [CAT_ORDER_MAP.get(str(c), len(CATEGORIES_META)) for c in df["細分類"]]
    df["_crawl_ts"] = [
        dt.timestamp() if (dt := parse_to_taipei(str(t))) is not None else 0.0
        for t in df["巡查時間"]
    ]
    df["_orig_order"] = range(len(df))
    df = (
        df.sort_values(
            by=["_priority", "_cat_order", "_eff_date", "_crawl_ts", "_orig_order"],
            ascending=[True, True, False, False, True],
            kind="mergesort",
        )
        .drop(columns=["_priority", "_cat_order", "_crawl_ts", "_orig_order"])
        .reset_index(drop=True)
    )
    return df


def resolve_page_source(url: str, page_info: dict, host_to_name: dict[str, str]) -> str:
    if isinstance(page_info, dict) and page_info.get("source"):
        return str(page_info["source"])
    host = (urlparse(url).hostname or "").lower()
    for allowed_host, name in sorted(host_to_name.items(), key=lambda kv: len(kv[0]), reverse=True):
        if host == allowed_host or host.endswith("." + allowed_host):
            return name
    return "其他來源"


def render_category_badge(cat_name: str) -> str:
    safe_cat = html.escape(cat_name)
    if CAT_COLOR_MAP.get(cat_name) == "red":
        return f'<span class="cat-badge-red">🔴 {safe_cat}</span>'
    return f'<span class="cat-badge-yellow">🟡 {safe_cat}</span>'


def render_records_table(
    target_df: pd.DataFrame,
    expand_all_yellow: bool = False,
    key_prefix: str = "recent",
    total_red_count: int | None = None,
    total_yellow_count: int | None = None,
) -> None:
    red_items_html: list[str] = []
    yellow_items_html: list[str] = []
    open_attr = " open" if expand_all_yellow else ""
    for seq_idx, (_, r) in enumerate(target_df.iterrows(), start=1):
        p_upd = html.escape(str(r["頁面更新時間"] or "未標註"))
        reg_eff_raw = str(r.get("法規生效日期", "") or "").strip()
        eff_badge_html = (
            f"<span class='meta-pill-effective' title='法規預計生效／施行日期'>生效：{html.escape(reg_eff_raw)}</span>"
            if reg_eff_raw
            else ""
        )
        src = html.escape(str(r["來源機構"]))
        title = html.escape(str(r["頁面標題"]))
        url = html.escape(str(r["網址"]))
        cat_badge = render_category_badge(str(r["細分類"]))
        summary = html.escape(str(r["中文摘要"]))
        action = html.escape(str(r["研析建議"]))
        c_time = html.escape(str(r["巡查時間"]))
        is_red = str(r.get("_color", "")) == "red"

        if is_red:
            action_html = (
                f"<div class='red-record-action'><b>研析建議：</b>{action}</div>"
                if action
                else ""
            )
            red_items_html.append(
                f"<div class='red-record-card'>"
                f"<div class='red-record-meta'>"
                f"<div class='red-record-badges'>"
                f"<span class='seq-badge'>#{seq_idx}</span>"
                f"<span class='meta-pill-dark'>{p_upd}</span>"
                f"<span class='meta-pill-dark'>{src}</span>"
                f"{eff_badge_html}"
                f"{cat_badge}"
                f"</div>"
                f"<span class='muted-time'>巡查：{c_time}</span>"
                f"</div>"
                f"<div class='red-record-title'><a class='reg-link' href='{url}' target='_blank'>{title} ↗</a></div>"
                f"<div class='red-record-summary'>{summary}</div>"
                f"{action_html}"
                f"</div>"
            )
        else:
            # 黃色關注（程序動態）：單行精簡折疊列，完全不顯示研析建議框
            yellow_items_html.append(
                f"<details class='yellow-compact-item'{open_attr}>"
                f"<summary>"
                f"<span class='seq-badge'>#{seq_idx}</span>"
                f"<span class='meta-pill-dark'>{p_upd}</span>"
                f"<span class='meta-pill-dark'>{src}</span>"
                f"{eff_badge_html}"
                f"{cat_badge}"
                f"<span class='yellow-title-cell'><a class='reg-link' href='{url}' target='_blank'>{title} ↗</a></span>"
                f"<span class='yellow-arrow'>▼</span>"
                f"</summary>"
                f"<div class='yellow-summary-body'>"
                f"<span>{summary}</span>"
                f"<span class='muted-time' style='white-space:nowrap;'>巡查：{c_time}</span>"
                f"</div>"
                f"</details>"
            )

    if red_items_html:
        disp_red_cnt = total_red_count if total_red_count is not None else len(red_items_html)
        st.markdown(
            f"<div style='display:flex;align-items:center;gap:9px;margin:4px 0 10px;padding:0 2px;border:none;background:transparent;color:#F8FAFC;font-size:16.5px;font-weight:600;line-height:1.35;'>"
            f"<span style='display:inline-block;width:9px;height:9px;border-radius:50%;background:#FF4B7D;'></span>"
            f"<span>紅色警示動態（共 {disp_red_cnt:,} 筆）</span>"
            f"</div>",
            unsafe_allow_html=True,
        )
        st.markdown(f"<div class='record-stack'>{''.join(red_items_html)}</div>", unsafe_allow_html=True)

    if yellow_items_html:
        disp_yel_cnt = total_yellow_count if total_yellow_count is not None else len(yellow_items_html)
        yel_top_margin = "20px" if red_items_html else "4px"
        yel_bar_l, yel_bar_r = st.columns([4.2, 1.3])
        with yel_bar_l:
            st.markdown(
                f"<div style='display:flex;align-items:center;gap:9px;margin:{yel_top_margin} 0 10px;padding:0 2px;border:none;background:transparent;color:#F8FAFC;font-size:16.5px;font-weight:600;line-height:1.35;'>"
                f"<span style='display:inline-block;width:9px;height:9px;border-radius:50%;background:#F59E0B;'></span>"
                f"<span>黃色關注動態（共 {disp_yel_cnt:,} 筆）</span>"
                f"</div>",
                unsafe_allow_html=True,
            )
        with yel_bar_r:
            st.markdown("<div style='height:14px;'></div>", unsafe_allow_html=True)
            yel_btn_lbl = "收合全部黃燈摘要" if expand_all_yellow else "展開全部黃燈摘要"
            if st.button(f"🟡 {yel_btn_lbl}", key=f"toggle_all_yellow_{key_prefix}", use_container_width=True):
                st.session_state["expand_all_yellow"] = not st.session_state["expand_all_yellow"]
                st.rerun()
        st.markdown(f"<div class='record-stack'>{''.join(yellow_items_html)}</div>", unsafe_allow_html=True)


sources_cfg = load_sources()
host_to_name = {s["allowed_host"].lower(): s["name"] for s in sources_cfg if "allowed_host" in s and "name" in s}
state = load_site_state()
df_all = load_archive(state)

cfg_by_name = {s["name"]: s for s in sources_cfg if "name" in s}
source_names: list[str] = [s["name"] for s in sources_cfg if "name" in s]
for src_in_csv in df_all["來源機構"].unique().tolist():
    if src_in_csv and src_in_csv not in source_names:
        source_names.append(src_in_csv)

source_region_map: dict[str, str] = {
    name: str((cfg_by_name.get(name) or {}).get("region") or SOURCE_REGIONS.get(name, "其他"))
    for name in source_names
}
_region_rank = {r: idx for idx, r in enumerate(REGION_ORDER)}
source_names.sort(key=lambda n: _region_rank.get(source_region_map.get(n, "其他"), len(REGION_ORDER)))
sources_cfg.sort(
    key=lambda s: _region_rank.get(
        str(s.get("region") or SOURCE_REGIONS.get(str(s.get("name", "")), "其他")),
        len(REGION_ORDER),
    )
)

region_names: list[str] = [r for r in REGION_ORDER if any(source_region_map[n] == r for n in source_names)]
for n in source_names:
    if source_region_map[n] not in region_names:
        region_names.append(source_region_map[n])

GLOBAL_VIEW_KEY = "全球總覽"
region_options = [GLOBAL_VIEW_KEY] + region_names
if "selected_region" not in st.session_state or st.session_state["selected_region"] not in region_options:
    st.session_state["selected_region"] = GLOBAL_VIEW_KEY
if "selected_view" not in st.session_state:
    st.session_state["selected_view"] = GLOBAL_VIEW_KEY

state_by_source: dict[str, list[dict]] = {name: [] for name in source_names}
for url, info in state.items():
    if not isinstance(info, dict):
        continue
    sname = resolve_page_source(url, info, host_to_name)
    state_by_source.setdefault(sname, []).append(info)

raw_health = load_crawl_health()
health_sources_raw = raw_health.get("sources") if isinstance(raw_health.get("sources"), dict) else {}
source_health_map: dict[str, dict] = {
    name: resolve_source_health(name, len(state_by_source.get(name, [])), health_sources_raw, cfg_by_name.get(name))
    for name in source_names
}
health_sources_list = [{"name": name, **source_health_map[name]} for name in source_names]
health_summary = build_health_summary(
    health_sources_list,
    raw_health,
    now_taipei().strftime("%Y-%m-%d %H:%M"),
)

# --- 依目前選定時間頁籤計算全站同步母體（左側欄、KPI、8 大類別、下方列表 100% 同步） ---
TIME_RANGE_MAP: dict[str, tuple[str, int | None]] = {
    "7": ("近 7 天", 7),
    "30": ("近 30 天", 30),
    "all": ("全部歷史", None),
}
if "time_range_key" not in st.session_state or st.session_state["time_range_key"] not in TIME_RANGE_MAP:
    st.session_state["time_range_key"] = "7"
if "overview_expanded" not in st.session_state:
    st.session_state["overview_expanded"] = False
if "archive_limit" not in st.session_state:
    st.session_state["archive_limit"] = 20


def _filter_df_by_time_range(src_df: pd.DataFrame, range_key: str) -> pd.DataFrame:
    _, days_val = TIME_RANGE_MAP[range_key]
    if src_df.empty or days_val is None:
        return src_df.copy()
    today_str = now_taipei().strftime("%Y-%m-%d")
    cutoff_str = (now_taipei() - timedelta(days=days_val)).strftime("%Y-%m-%d")
    mask = (src_df["_eff_date"] == "") | ((src_df["_eff_date"] >= cutoff_str) & (src_df["_eff_date"] <= today_str))
    return src_df[mask].copy()


_cur_range_key = st.session_state["time_range_key"]
active_range_label, _cur_days_val = TIME_RANGE_MAP[_cur_range_key]
sidebar_scoped_df = _filter_df_by_time_range(df_all, _cur_range_key)

# --- 左側控制面板（支援原生整欄收合／展開、各板塊折疊導覽，且數字與目前時間範圍 100% 同步） ---
with st.sidebar:
    st.markdown("### 🛰️ 監測控制中心")
    st.caption(f"已納管 {len(source_names):,} 個國際官方機構（{len(region_names):,} 大板塊）")
    st.caption("核心主題：PFAS、POPs、汞（汞水俣公約）、內分泌干擾物、REACH / TSCA / K-REACH / 化審法")
    st.divider()

    st.markdown(f"**機構／國家視角**（{active_range_label}）")
    if st.button(
        f"全球總覽（{len(sidebar_scoped_df):,} 筆）",
        key="sb_nav_global",
        use_container_width=True,
        type="primary" if st.session_state["selected_view"] == GLOBAL_VIEW_KEY else "secondary",
    ):
        st.session_state["selected_region"] = GLOBAL_VIEW_KEY
        st.session_state["selected_view"] = GLOBAL_VIEW_KEY
        st.session_state["archive_limit"] = 20
        st.rerun()

    for r_name in region_names:
        r_srcs = [n for n in source_names if source_region_map[n] == r_name]
        r_rec_cnt = int(sidebar_scoped_df["來源機構"].isin(r_srcs).sum()) if not sidebar_scoped_df.empty else 0
        with st.expander(f"【{r_name}】（{r_rec_cnt:,} 筆）", expanded=(st.session_state["selected_region"] == r_name)):
            reg_view_key = f"region:{r_name}"
            if st.button(
                f"全部【{r_name}】（{len(r_srcs):,} 機構）",
                key=f"sb_reg_{r_name}",
                use_container_width=True,
                type="primary" if st.session_state["selected_view"] == reg_view_key else "secondary",
            ):
                st.session_state["selected_region"] = r_name
                st.session_state["selected_view"] = reg_view_key
                st.session_state["archive_limit"] = 20
                st.rerun()
            for s_name in r_srcs:
                s_rec_cnt = int((sidebar_scoped_df["來源機構"] == s_name).sum()) if not sidebar_scoped_df.empty else 0
                h_st = source_health_map.get(s_name, {}).get("health_status", "ok")
                dot = "🔵" if h_st in ("manual_review", "manual") else ("🔴" if h_st == "error" else ("🟠" if h_st == "warning" else "🟢"))
                if st.button(
                    f"{dot} {SOURCE_SHORT_NAMES.get(s_name, s_name)} ({s_rec_cnt:,})",
                    key=f"sb_src_{s_name}",
                    use_container_width=True,
                    type="primary" if st.session_state["selected_view"] == s_name else "secondary",
                ):
                    st.session_state["selected_region"] = r_name
                    st.session_state["selected_view"] = s_name
                    st.session_state["archive_limit"] = 20
                    st.rerun()

    st.divider()

    if st.button("🚀 立即執行一次巡查", use_container_width=True, type="primary"):
        with st.spinner("正在巡查多國官網並呼叫 Gemini AI 判讀，請稍候..."):
            proc = subprocess.run(
                [sys.executable, str(CRAWLER_PATH)],
                cwd=str(BASE_DIR),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            st.session_state["last_log"] = (proc.stdout or "") + "\n" + (proc.stderr or "")
            st.session_state["last_code"] = proc.returncode
        st.rerun()

    if "last_log" in st.session_state:
        if st.session_state.get("last_code") == 0:
            st.success("巡查完成，數據已更新！")
        else:
            st.error("執行過程中出現錯誤，請展開紀錄查看。")
        with st.expander("查看上次執行紀錄"):
            st.code(st.session_state["last_log"], language="text")

    st.divider()
    if not df_all.empty:
        pdf_bytes: bytes | None = None
        try:
            from build_pages import generate_pdf_report

            pdf_records = [
                {
                    "page_updated": str(r["頁面更新時間"]),
                    "effective_date": str(r.get("法規生效日期", "") or ""),
                    "source": str(r["來源機構"]),
                    "title": str(r["頁面標題"]),
                    "url": str(r["網址"]),
                    "sub_category": str(r["細分類"]),
                    "summary": str(r["中文摘要"]),
                    "action": str(r["研析建議"]) if str(r["_color"]) == "red" else "",
                    "color": str(r["_color"]),
                }
                for _, r in df_all.iterrows()
            ]
            all_times = [
                str(p.get("last_checked", ""))
                for plist in state_by_source.values()
                for p in plist
                if p.get("last_checked")
            ]
            now_str = now_taipei().strftime("%Y-%m-%d %H:%M")
            last_upd_str = latest_taipei_str(all_times, default=now_str)
            pdf_bytes = generate_pdf_report(
                records=pdf_records,
                generated_at=now_str,
                last_updated=last_upd_str,
                source_count=len(source_names),
                region_count=len(region_names),
            )
        except Exception:
            fallback_pdf = BASE_DIR / "docs" / "reg_report.pdf"
            if fallback_pdf.exists():
                pdf_bytes = fallback_pdf.read_bytes()

        if pdf_bytes:
            st.download_button(
                label="📄 下載 PDF 摘要報表",
                data=pdf_bytes,
                file_name="國際化學品法規監測摘要報表.pdf",
                mime="application/pdf",
                type="primary",
                use_container_width=True,
            )

        export_cols = [c for c in df_all.columns if not c.startswith("_")]
        csv_bytes = df_all[export_cols].to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig")
        st.download_button(
            label="📥 下載完整歸檔 (CSV)",
            data=csv_bytes,
            file_name="reg_monitor_report.csv",
            mime="text/csv",
            type="secondary",
            use_container_width=True,
        )

# --- 主畫面頂部標題 ---
st.markdown('<div class="hero-tag">REGULATORY INTELLIGENCE MONITOR</div>', unsafe_allow_html=True)
st.markdown('<div class="hero-title">國際法規與趨勢監測儀表板</div>', unsafe_allow_html=True)
st.markdown(
    '<div class="hero-sub">自動巡查國際公約（汞水俣／斯德哥爾摩／鹿特丹）、美國、韓國、澳洲、日本、歐盟與英國官方網站變更，追蹤化學品管制動態</div>',
    unsafe_allow_html=True,
)

ai_audit = health_summary.get("ai_audit") or {}
ai_failed_cnt = int(ai_audit.get("ai_failed", 0))

# --- 頂部區域板塊與機構視角切換卡片 ---
st.caption("1. 點擊下方板塊快速切換檢視區域（目前亮框為作用中板塊）：")
reg_cols = st.columns(len(region_options))
for r_idx, reg_opt in enumerate(region_options):
    is_reg_active = st.session_state["selected_region"] == reg_opt
    if reg_opt == GLOBAL_VIEW_KEY:
        r_pages = sum(len(v) for v in state_by_source.values())
        r_caption = f"全球總覽\n{len(source_names):,} 機構｜{r_pages:,} 頁"
    else:
        r_srcs = [n for n in source_names if source_region_map[n] == reg_opt]
        r_pages = sum(len(state_by_source.get(n, [])) for n in r_srcs)
        r_caption = f"【{reg_opt}】\n{len(r_srcs):,} 機構｜{r_pages:,} 頁"
    if reg_cols[r_idx].button(
        r_caption,
        key=f"reg_btn_{r_idx}",
        use_container_width=True,
        type="primary" if is_reg_active else "secondary",
    ):
        st.session_state["selected_region"] = reg_opt
        st.session_state["selected_view"] = GLOBAL_VIEW_KEY if reg_opt == GLOBAL_VIEW_KEY else f"region:{reg_opt}"
        st.rerun()

active_region = st.session_state["selected_region"]
if active_region != GLOBAL_VIEW_KEY:
    region_sources = [n for n in source_names if source_region_map[n] == active_region]
    sub_view_options = [f"region:{active_region}"] + region_sources
    if st.session_state.get("selected_view") not in sub_view_options:
        st.session_state["selected_view"] = f"region:{active_region}"
    st.caption(f"2. 細選【{active_region}】板塊內單一官方機構：")
    sub_cols = st.columns(len(sub_view_options))
    for s_idx, opt in enumerate(sub_view_options):
        is_active = st.session_state["selected_view"] == opt
        if opt.startswith("region:"):
            short_label = f"【{active_region}】全部"
            page_cnt = sum(len(state_by_source.get(n, [])) for n in region_sources)
        else:
            short_label = SOURCE_SHORT_NAMES.get(opt, opt)
            page_cnt = len(state_by_source.get(opt, []))
        h_st = source_health_map.get(opt, {}).get("health_status", "ok") if not opt.startswith("region:") else "ok"
        badge_dot = "🔵 " if h_st in ("manual_review", "manual") else ("🔴 " if h_st == "error" else "")
        btn_caption = f"{badge_dot}{short_label}\n監測 {page_cnt:,} 頁"
        if sub_cols[s_idx].button(
            btn_caption,
            key=f"sub_nav_btn_{active_region}_{s_idx}",
            use_container_width=True,
            type="primary" if is_active else "secondary",
        ):
            st.session_state["selected_view"] = opt
            st.rerun()
else:
    st.session_state["selected_view"] = GLOBAL_VIEW_KEY

selected_view_key = st.session_state["selected_view"]
if selected_view_key == GLOBAL_VIEW_KEY:
    selected_view = GLOBAL_VIEW_KEY
    active_source_names = source_names
    df = df_all.copy()
    active_pages = [p for plist in state_by_source.values() for p in plist]
elif selected_view_key.startswith("region:"):
    reg_name = selected_view_key.split(":", 1)[1]
    selected_view = f"【{reg_name}】板塊總覽"
    active_source_names = [n for n in source_names if source_region_map[n] == reg_name]
    df = df_all[df_all["來源機構"].isin(active_source_names)].copy()
    active_pages = [p for n in active_source_names for p in state_by_source.get(n, [])]
else:
    selected_view = selected_view_key
    active_source_names = [selected_view_key]
    df = df_all[df_all["來源機構"] == selected_view_key].copy()
    active_pages = state_by_source.get(selected_view_key, [])

st.write("")

# --- 依目前選定機構／板塊裁切同步統計母體（所見即所得） ---
if selected_view_key == GLOBAL_VIEW_KEY:
    active_period_df = sidebar_scoped_df.copy()
else:
    active_period_df = (
        sidebar_scoped_df[sidebar_scoped_df["來源機構"].isin(active_source_names)].copy()
        if not sidebar_scoped_df.empty
        else sidebar_scoped_df.copy()
    )

# --- 頂部監測規模概覽 ＋ 單一彙整「監測狀態」膠囊入口 ---
total_pages = len(active_pages)
total_attachments = sum(len(p.get("attachments") or []) for p in active_pages)
red_count = int((active_period_df["_color"] == "red").sum()) if not active_period_df.empty else 0
yellow_count = int((active_period_df["_color"] == "yellow").sum()) if not active_period_df.empty else 0
ok_total_cnt = int(health_summary.get("ok_count", 0))
manual_total_cnt = int(health_summary.get("manual_count", 0))
warn_total_cnt = int(health_summary.get("warning_count", 0))
err_total_cnt = int(health_summary.get("error_count", 0))
attention_total_cnt = manual_total_cnt + warn_total_cnt + err_total_cnt

if err_total_cnt > 0:
    health_btn_state = "err"
elif warn_total_cnt > 0:
    health_btn_state = "warn"
elif manual_total_cnt > 0:
    health_btn_state = "manual"
else:
    health_btn_state = "ok"

health_btn_label = (
    "監測狀態：全數正常"
    if attention_total_cnt == 0
    else f"監測狀態（共 {attention_total_cnt:,} 項需留意）"
)
tooltip_parts = [f"正常 {ok_total_cnt:,}", f"手動檢視 {manual_total_cnt:,}"]
if warn_total_cnt > 0:
    tooltip_parts.append(f"數量驟減 {warn_total_cnt:,}")
tooltip_parts.append(f"異常 {err_total_cnt:,}")
if ai_failed_cnt > 0:
    tooltip_parts.append(f"AI 失敗 {ai_failed_cnt:,}")
error_source_names = [
    name
    for name in source_names
    if source_health_map.get(name, {}).get("health_status") == "error"
]
tooltip_lines = ["｜".join(tooltip_parts)]
if error_source_names:
    tooltip_lines.append(f"異常機構：{'、'.join(error_source_names)}")
tooltip_lines.append("點擊捲動並展開底部「各國／機構監測狀態總表」")
health_btn_help = "  \n".join(tooltip_lines)

c1, c2, c3 = st.columns([1.15, 1.15, 1.35])
c1.metric("監測中官方頁面", f"{total_pages:,} 頁")
c2.metric("追蹤附件總數", f"{total_attachments:,} 份")
with c3:
    st.markdown("<div style='height:12px;'></div>", unsafe_allow_html=True)
    if st.button(
        health_btn_label,
        key=f"top_health_status_btn_{health_btn_state}",
        use_container_width=True,
        help=health_btn_help,
    ):
        st.session_state["selected_region"] = GLOBAL_VIEW_KEY
        st.session_state["selected_view"] = GLOBAL_VIEW_KEY
        st.session_state["overview_expanded"] = True
        st.session_state["scroll_to_overview"] = True
        st.rerun()

# --- 頂部統計區：左右 3:7 並排（>= 1050px）＋ 容器查詢 @container 自動退回上下堆疊（< 1050px） ---
st.divider()
cards_html = []
for cat_name, color_key, desc in CATEGORIES_META:
    cnt = int((active_period_df["細分類"] == cat_name).sum()) if not active_period_df.empty else 0
    card_cls = "cat-card-red" if color_key == "red" else "cat-card-yellow"
    num_cls = "cat-card-num-red" if color_key == "red" else "cat-card-num-yellow"
    dot_cls = "stats-dot-red" if color_key == "red" else "stats-dot-yellow"
    cards_html.append(
        f'<div class="cat-card {card_cls}">'
        f'<div class="cat-card-top">'
        f'<span class="cat-card-title"><span class="stats-dot {dot_cls}"></span>{html.escape(cat_name)}</span>'
        f'<span class="{num_cls}">{cnt:,}<span class="cat-card-unit">筆</span></span>'
        f'</div>'
        f'<div class="cat-card-desc">{html.escape(desc)}</div>'
        f'</div>'
    )

safe_view = html.escape(selected_view)
safe_range = html.escape(active_range_label)
top_stats_html = (
    '<div class="top-stats-container">'
    '<section class="top-stats-layout">'
    '<div class="stats-kpi-panel">'
    '<div class="stats-panel-head">'
    '<div class="stats-section-title">警示分級總覽</div>'
    '<div class="stats-section-caption">依目前視角與時間區間即時統計紅／黃警示筆數</div>'
    '</div>'
    '<div class="kpi-grid-2">'
    '<div class="kpi-focus-card kpi-focus-red">'
    '<div class="kpi-card-top">'
    f'<div class="kpi-label"><span class="stats-dot stats-dot-red"></span><span>紅色警示（管制動態）</span><span class="kpi-scope-chip">{safe_range}</span></div>'
    f'<div class="kpi-value kpi-value-red">{red_count:,}<span class="kpi-unit">筆</span></div>'
    '</div>'
    '<div class="kpi-sub">管制加嚴、新增列管、REACH 附錄 17、PFAS 清單與豁免到期</div>'
    '</div>'
    '<div class="kpi-focus-card kpi-focus-yellow">'
    '<div class="kpi-card-top">'
    f'<div class="kpi-label"><span class="stats-dot stats-dot-yellow"></span><span>黃色關注（程序動態）</span><span class="kpi-scope-chip">{safe_range}</span></div>'
    f'<div class="kpi-value kpi-value-yellow">{yellow_count:,}<span class="kpi-unit">筆</span></div>'
    '</div>'
    '<div class="kpi-sub">締約方會議預告、修法草案討論與官方公眾諮詢</div>'
    '</div>'
    '</div>'
    '</div>'
    '<div class="stats-cat-panel">'
    '<div class="stats-panel-head">'
    f'<div class="stats-section-title">法規動態 8 大類別統計與定義（{safe_view}｜{safe_range}）</div>'
    '<div class="stats-section-caption">'
    '<span>視覺圖例：</span>'
    '<span class="stats-dot stats-dot-red"></span>'
    '<span>紅色警示（5 項）管制動態，需啟動研析</span>'
    '<span>｜</span>'
    '<span class="stats-dot stats-dot-yellow"></span>'
    '<span>黃色關注（3 項）前期程序動態，持續追蹤</span>'
    '</div>'
    '</div>'
    f'<div class="cat-grid-8">{"".join(cards_html)}</div>'
    '</div>'
    '</section>'
    '</div>'
)
st.markdown(top_stats_html, unsafe_allow_html=True)

st.divider()

# --- 法規變更紀錄（紅燈完整展開、黃燈單行降噪折疊，紅色警示固定排最前面） ---
if "expand_all_yellow" not in st.session_state:
    st.session_state["expand_all_yellow"] = False

st.session_state.setdefault("pfas_only", False)
pfas_only = bool(st.session_state["pfas_only"])
pfas_title_suffix = "｜PFAS 焦點專區" if pfas_only else ""
st.subheader(f"📋 法規動態明細（{selected_view}｜{active_range_label}{pfas_title_suffix}）")

if df.empty:
    st.warning(f"「{selected_view}」目前尚無有效法規動態紀錄。")
else:
    labeled_cat_options = [
        f"{'🔴' if color == 'red' else '🟡'} {name}" for name, color, _ in CATEGORIES_META
    ]
    label_to_raw_cat = {
        f"{'🔴' if color == 'red' else '🟡'} {name}": name for name, color, _ in CATEGORIES_META
    }

    view_total_cnt = len(active_period_df)
    view_red_cnt = int((active_period_df["_color"] == "red").sum()) if not active_period_df.empty else 0
    view_yellow_cnt = int((active_period_df["_color"] == "yellow").sum()) if not active_period_df.empty else 0
    pfas_cnt = int(is_pfas_mask(active_period_df).sum()) if not active_period_df.empty else 0
    color_labels = {
        "all": f"全部色系（共 {view_total_cnt:,} 筆）",
        "red": f"🔴 僅看紅色警示（{view_red_cnt:,} 筆）",
        "yellow": f"🟡 僅看黃色關注（{view_yellow_cnt:,} 筆）",
    }

    f0, f1, f2, f3 = st.columns([1.3, 1.2, 2.0, 1.9], vertical_alignment="bottom")
    with f0:
        if st.button(
            f"PFAS 焦點專區 ({pfas_cnt:,})",
            key="pfas_focus_btn_on" if pfas_only else "pfas_focus_btn_off",
            use_container_width=True,
            help="一鍵篩選跨分類 PFAS 相關動態（含公眾諮詢、修法草案與管制清單）；再次點擊恢復全覽",
        ):
            st.session_state["pfas_only"] = not pfas_only
            st.rerun()
    with f1:
        color_filter = st.selectbox(
            "1. 色系快篩",
            options=["all", "red", "yellow"],
            format_func=lambda k: color_labels[k],
            index=0,
        )
    with f2:
        selected_cat_labels = st.multiselect(
            "2. 指定類別標籤（留空＝顯示全部）",
            options=labeled_cat_options,
            default=[],
            placeholder="點選一或多個類別縮小範圍...",
        )
    with f3:
        keyword = st.text_input("3. 關鍵字搜尋", placeholder="輸入例如：PFAS、REACH、EUR-Lex、化審法、IChEMS、화평법...")

    filtered = df.copy()
    if pfas_only:
        filtered = filtered[is_pfas_mask(filtered)]

    if color_filter == "red":
        filtered = filtered[filtered["_color"] == "red"]
    elif color_filter == "yellow":
        filtered = filtered[filtered["_color"] == "yellow"]

    if selected_cat_labels:
        chosen_raw = [label_to_raw_cat[lbl] for lbl in selected_cat_labels]
        filtered = filtered[filtered["細分類"].isin(chosen_raw)]

    if keyword.strip():
        kw = keyword.strip()
        mask = (
            filtered["頁面標題"].str.contains(kw, case=False, na=False)
            | filtered["細分類"].str.contains(kw, case=False, na=False)
            | filtered["中文摘要"].str.contains(kw, case=False, na=False)
            | filtered["研析建議"].str.contains(kw, case=False, na=False)
            | filtered["來源機構"].str.contains(kw, case=False, na=False)
        )
        filtered = filtered[mask]

    df_7d = _filter_df_by_time_range(filtered, "7")
    df_30d = _filter_df_by_time_range(filtered, "30")
    df_all_range = filtered

    range_tab_labels = {
        "7": f"近 7 天（{len(df_7d):,} 筆）",
        "30": f"近 30 天（{len(df_30d):,} 筆）",
        "all": f"全部歷史（{len(df_all_range):,} 筆）",
    }
    selected_range_key = st.radio(
        "時間範圍",
        options=["7", "30", "all"],
        format_func=lambda k: range_tab_labels[k],
        horizontal=True,
        label_visibility="collapsed",
        key="time_range_key",
    )

    active_rows_df = df_7d if selected_range_key == "7" else (df_30d if selected_range_key == "30" else df_all_range)
    _arch_sig = (
        selected_view_key,
        pfas_only,
        color_filter,
        tuple(selected_cat_labels),
        keyword.strip(),
        selected_range_key,
    )
    if st.session_state.get("archive_filter_sig") != _arch_sig:
        st.session_state["archive_filter_sig"] = _arch_sig
        st.session_state["archive_limit"] = 20

    if active_rows_df.empty:
        if selected_range_key == "all":
            st.info("目前篩選條件下無符合的法規動態紀錄。")
        else:
            st.info(f"在「{TIME_RANGE_MAP[selected_range_key][0]}」內無符合條件的法規動態，可點擊右側「近 30 天」或「全部歷史」檢視更早紀錄。")
    else:
        should_paginate = selected_range_key == "all" and len(active_rows_df) > 20
        arch_limit = int(st.session_state.get("archive_limit", 20))
        visible_df = active_rows_df.iloc[:arch_limit] if should_paginate else active_rows_df
        remaining_cnt = max(0, len(active_rows_df) - len(visible_df)) if should_paginate else 0
        total_red_cnt = int((active_rows_df["_color"] == "red").sum())
        total_yel_cnt = int((active_rows_df["_color"] != "red").sum())

        render_records_table(
            visible_df,
            expand_all_yellow=st.session_state["expand_all_yellow"],
            key_prefix=f"range_{selected_range_key}",
            total_red_count=total_red_cnt,
            total_yellow_count=total_yel_cnt,
        )
        if remaining_cnt > 0:
            _, btn_mid, _ = st.columns([2, 2, 2])
            with btn_mid:
                if st.button(
                    f"載入更多（剩餘 {remaining_cnt:,} 筆）",
                    key="archive_load_more_btn",
                    use_container_width=True,
                ):
                    st.session_state["archive_limit"] = arch_limit + 20
                    st.rerun()

st.divider()

# --- 底部第一區：各國／機構監測狀態總表（在「全球總覽」與「區域板塊」視角顯示，預設收合，可由上方監測狀態按鈕展開） ---
if (selected_view_key == GLOBAL_VIEW_KEY or selected_view_key.startswith("region:")) and active_source_names:
    st.markdown('<div id="overview-anchor"></div>', unsafe_allow_html=True)
    with st.expander(
        f"各國／機構監測狀態總表（{selected_view}）",
        expanded=bool(st.session_state.get("overview_expanded", False)),
    ):
        manual_cnt = int(health_summary.get("manual_count", 0))
        manual_part = f" ／ 手動檢視 {manual_cnt:,}" if manual_cnt > 0 else ""
        if health_summary.get("has_audit_log"):
            st.caption(
                f"健康度統計：正常 {health_summary['ok_count']:,}{manual_part} ／ 數量驟減 {health_summary['warning_count']:,} ／ "
                f"連線異常 {health_summary['error_count']:,} ｜ "
                f"AI 判讀完整率：{ai_audit.get('completion_rate', 100.0)}%（偵測變更 {ai_audit.get('changed_pages_detected', 0):,} 頁、"
                f"完成判讀 {ai_audit.get('ai_succeeded', 0):,} 頁、入庫 {ai_audit.get('ai_archived', 0):,} 筆）"
            )
        else:
            st.caption(
                f"健康度統計：正常 {health_summary['ok_count']:,}{manual_part} ／ 數量驟減 {health_summary['warning_count']:,} ／ "
                f"連線異常 {health_summary['error_count']:,} ｜ AI 判讀稽核將於下次巡查後自動寫入"
            )

        st.markdown(
            "<div style='display:flex;align-items:flex-start;gap:9px;padding:10px 13px;margin:6px 0 10px 0;"
            "border-radius:8px;background:rgba(59,130,246,0.12);border:1px solid rgba(96,165,250,0.30);"
            "border-left:4px solid #3B82F6;color:#BFDBFE;font-size:0.84rem;line-height:1.55;'>"
            "<span style='display:inline-block;width:8px;height:8px;border-radius:50%;background:#3B82F6;"
            "margin-top:6px;flex-shrink:0;'></span>"
            "<span>提示：標示為『手動檢視（藍燈）』之官方網站因設有安全驗證機制阻擋自動巡查，建議點擊下方連結檢視最新公告；"
            "系統每次排程仍會自動單次探測，若官網放寬存取將自動恢復綠燈。</span>"
            "</div>",
            unsafe_allow_html=True,
        )

        overview_rows_html = []
        for name in active_source_names:
            pages_list = state_by_source.get(name, [])
            sub_df = df_all[df_all["來源機構"] == name] if not df_all.empty else pd.DataFrame()
            last_times = [p.get("last_checked", "") for p in pages_list if p.get("last_checked")]
            h_rec_raw = health_sources_raw.get(name) if isinstance(health_sources_raw, dict) else None
            if isinstance(h_rec_raw, dict) and h_rec_raw.get("checked_at"):
                last_times.append(str(h_rec_raw["checked_at"]))
            last_checked = latest_taipei_str(last_times, default="尚未巡查")
            att_total = sum(len(p.get("attachments") or []) for p in pages_list)
            red_sub = int((sub_df["_color"] == "red").sum()) if not sub_df.empty else 0
            yel_sub = int((sub_df["_color"] == "yellow").sum()) if not sub_df.empty else 0

            h_info = source_health_map.get(name, {})
            h_status = h_info.get("health_status", "ok")
            h_label = h_info.get("health_label", "正常")
            h_note = h_info.get("health_note", "正常（HTTP 200）")
            is_manual = h_status in ("manual_review", "manual")
            dot_cls = (
                "health-dot-err"
                if h_status == "error"
                else ("health-dot-warn" if h_status == "warning" else ("health-dot-manual" if is_manual else "health-dot-ok"))
            )
            st_cls = (
                "health-status-err"
                if h_status == "error"
                else ("health-status-warn" if h_status == "warning" else ("health-status-manual" if is_manual else "health-status-ok"))
            )
            note_cls = (
                "health-note-err"
                if h_status == "error"
                else ("health-note-warn" if h_status == "warning" else ("health-note-manual" if is_manual else "health-note-ok"))
            )

            direct_link_html = ""
            if is_manual:
                src_cfg_item = cfg_by_name.get(name, {})
                m_url = str(src_cfg_item.get("display_url") or src_cfg_item.get("start_url") or "")
                m_link_lbl = str(h_info.get("manual_link_label") or "請點擊開啟官網 ↗")
                if m_url:
                    sep = "" if h_note.endswith(("，", ",")) else "，"
                    direct_link_html = (
                        f"{sep}<a class='reg-link' href='{html.escape(m_url)}' target='_blank' "
                        f"rel='noopener noreferrer' style='white-space:nowrap;'>{html.escape(m_link_lbl)}</a>"
                    )

            reg_lbl = html.escape(source_region_map.get(name, ""))
            reg_badge = f"<span class='seq-badge' style='margin-right:6px;'>{reg_lbl}</span>" if reg_lbl else ""
            overview_rows_html.append(
                f"<tr>"
                f"<td>{reg_badge}<b>{html.escape(name)}</b></td>"
                f"<td><span class='health-status-cell {st_cls}'><span class='health-dot {dot_cls}'></span>{html.escape(h_label)}</span></td>"
                f"<td>{len(pages_list):,}</td>"
                f"<td>{att_total:,}</td>"
                f"<td style='color:#FCA5A5;font-weight:700;'>{red_sub:,}</td>"
                f"<td style='color:#FDE68A;font-weight:700;'>{yel_sub:,}</td>"
                f"<td class='muted-time'>{html.escape(last_checked)}</td>"
                f"<td class='{note_cls}'>{html.escape(h_note)}{direct_link_html}</td>"
                f"</tr>"
            )

        overview_table_html = (
            "<table class='reg-table'>"
            "<colgroup>"
            "<col style='width:20%;'>"
            "<col style='width:11%;'>"
            "<col style='width:8%;'>"
            "<col style='width:8%;'>"
            "<col style='width:8%;'>"
            "<col style='width:8%;'>"
            "<col style='width:13%;'>"
            "<col style='width:24%;'>"
            "</colgroup>"
            "<thead><tr>"
            "<th>來源機構</th>"
            "<th>巡查狀態</th>"
            "<th>監測頁數</th>"
            "<th>追蹤附件</th>"
            "<th>紅色警示</th>"
            "<th>黃色關注</th>"
            "<th>最後巡查時間</th>"
            "<th>異常原因／狀態備註</th>"
            "</tr></thead>"
            f"<tbody>{''.join(overview_rows_html)}</tbody>"
            "</table>"
        )
        st.markdown(overview_table_html, unsafe_allow_html=True)

# --- 底部第二區：監測資料來源網址與個別定義說明（預設收合） ---
with st.expander("監測資料來源與範圍定義", expanded=False):
    st.caption(f"目前共納管 {len(sources_cfg):,} 個國際官方監測來源，以下列出各來源之監測入口網址、技術模式與個別業務定義：")

    if sources_cfg:
        src_rows_html = []
        for s in sources_cfg:
            s_name = html.escape(str(s.get("name", "未命名來源")))
            mode = str(s.get("mode", "crawl"))
            target_url = str(
                s.get("display_url")
                or (
                    s.get("rss_url")
                    if mode == "rss"
                    else (
                        s.get("sitemap_url")
                        if mode == "sitemap"
                        else (s.get("api_url") if mode == "api" else s.get("start_url", ""))
                    )
                )
            )
            safe_url = html.escape(target_url)
            prefixes = s.get("allowed_prefixes") or []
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
            definition = SOURCE_DEFINITIONS.get(
                str(s.get("name", "")),
                "監測該官方機構發布之 PFAS、POPs、汞、內分泌干擾物與化學品管制法規異動。",
            )
            reg_lbl = html.escape(str(s.get("region") or SOURCE_REGIONS.get(str(s.get("name", "")), "")))
            reg_badge = f"<span class='seq-badge' style='margin-right:6px;'>{reg_lbl}</span>" if reg_lbl else ""
            src_rows_html.append(
                f"<tr>"
                f"<td>{reg_badge}<b>{s_name}</b></td>"
                f"<td><a class='reg-link' href='{safe_url}' target='_blank'>{safe_url} ↗</a></td>"
                f"<td>{html.escape(mode_desc)}</td>"
                f"<td>{html.escape(definition)}</td>"
                f"</tr>"
            )

        src_table_html = (
            "<table class='reg-table'>"
            "<colgroup>"
            "<col style='width:16%;'>"
            "<col style='width:28%;'>"
            "<col style='width:20%;'>"
            "<col style='width:36%;'>"
            "</colgroup>"
            "<thead><tr>"
            "<th>來源機構</th>"
            "<th>監測入口／Sitemap 網址</th>"
            "<th>巡查模式與鎖定路徑</th>"
            "<th>個別監測定義與範圍說明</th>"
            "</tr></thead>"
            f"<tbody>{''.join(src_rows_html)}</tbody>"
            "</table>"
        )
        st.markdown(src_table_html, unsafe_allow_html=True)

if st.session_state.pop("scroll_to_overview", False):
    components.html(
        """
        <script>
          const target = window.parent.document.getElementById('overview-anchor');
          if (target) {
            target.scrollIntoView({ behavior: 'smooth', block: 'start' });
          }
        </script>
        """,
        height=0,
    )
