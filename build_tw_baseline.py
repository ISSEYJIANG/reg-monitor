#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_tw_baseline.py (v2.1 Lean) — 臺灣《毒管法》列管基準庫離線建置腳本
================================================================================
專案：國際化學物質法規自動監測系統（reg-monitor）第二階段
設計原則（極簡國際比對導向）：
  - 聚焦「CAS No.」、「用途管制（禁止／得使用／豁免）」與「國際可比對之管制濃度門檻」。
  - 全面剔除臺灣特有行政管理欄位（分級運作量、定期申報頻率、逐筆記錄、分子式、歷次公告日等），
    降低靜態 JSON 體積並維持 GitHub Pages 前端毫秒級載入。
  - 同時整合：
      1. 毒性化學物質（附表一主表＋附件一～三 PFAS 508 項＋附表二禁止事項＋附表三得使用用途）
      2. 關注化學物質（民生議題類 5 項＋具食安風險疑慮類 5 項＋爆裂物先驅類 9 項，含附註用途禁令）

使用方式：
  python build_tw_baseline.py --data-dir . --output tw_baseline.json --audit tw_baseline_audit.md
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pdfplumber

# ---------------------------------------------------------------------------
# 一、雙語受控用途大類（15 大類）與跨部會覆核對應表（Single Source of Truth）
# ---------------------------------------------------------------------------
USE_TAXONOMY: List[Dict[str, Any]] = [
    {
        "code": "USE_RDE",
        "zh_label": "研究、試驗、教育與檢測",
        "en_label": "Research, testing, analysis, laboratory and education",
        "zh_keywords": ["研究、試驗、教育", "試驗、研究、教育", "研究", "試驗", "教育", "分析試劑", "實驗試劑", "參考標準", "校準儀器", "閃爍計數器"],
        "inter_ministerial": [],
    },
    {
        "code": "USE_CHEMICAL_INTERMEDIATE",
        "zh_label": "化學合成中間體、單體與觸媒",
        "en_label": "Chemical synthesis intermediate, monomer, catalyst and polymerization aid",
        "zh_keywords": ["中間體", "中間物", "中間產物", "有機合成", "催化劑", "觸媒", "起始劑", "抑制劑", "聚合", "合成原料", "單體", "安定劑", "抗氧化劑", "加速劑", "硫化劑", "熟化劑", "架橋劑", "烷化劑", "氯化劑", "甲基化劑", "乙基化", "氧化劑", "螯合劑", "界面活性劑", "表面活性劑", "乳化劑", "分散劑", "潤濕劑", "六氯環己烷"],
        "inter_ministerial": ["MOL_OSHA"],
    },
    {
        "code": "USE_PLASTICS_RUBBER_RESIN",
        "zh_label": "塑膠、橡膠、樹脂與塑化劑",
        "en_label": "Plastics, rubber, resins, polyurethane foam and plasticizers",
        "zh_keywords": ["塑化劑", "可塑劑", "增塑劑", "塑膠", "橡膠", "樹脂", "樹酯", "泡綿", "泡沫", "PU", "聚氨酯", "聚氯乙烯", "PVC", "聚苯乙烯", "EPS", "XPS", "ABS", "聚碳酸酯", "彈性體", "聚四氟乙烯", "PTFE", "PVDF", "FEP", "環氧樹脂", "壓克力", "發泡劑", "軟化劑", "輸送帶"],
        "inter_ministerial": ["MOEA_BSMI_ROHS", "MOHW_FDA_FCM"],
    },
    {
        "code": "USE_ELECTRONICS_SEMICONDUCTOR",
        "zh_label": "電子電器、半導體、光電與電池",
        "en_label": "Electronics, electrical equipment, semiconductors, displays and batteries",
        "zh_keywords": ["半導體", "光蝕刻", "蝕刻", "黃光製程", "光阻", "電路板", "電子", "電器", "液晶顯示器", "顯示器", "電池", "蓄電池", "高壓電線", "電纜", "螢光燈", "燈管", "燈泡", "偏光板", "銅箔", "太陽能", "太陽光發電", "磊晶", "光電", "顯像管", "整流器", "電極", "厚膜導電", "電腦零件", "射頻開關"],
        "inter_ministerial": ["MOEA_BSMI_ROHS"],
    },
    {
        "code": "USE_TEXTILE_LEATHER_PAPER",
        "zh_label": "紡織、服飾、皮革與造紙",
        "en_label": "Textiles, apparel, leather treatment and pulp/paper manufacturing",
        "zh_keywords": ["紡織", "衣服", "纖維", "人造絲", "人造棉", "壓克力纖維", "羊毛", "防縮毛條", "皮革", "合成皮", "生皮", "鞋油", "皮鞋", "造紙", "紙漿", "紙張", "加工紙", "包裝紙", "染整", "漿紗", "媒染劑", "撥油", "撥水性"],
        "inter_ministerial": ["MOEA_BSMI_TEXTILE"],
    },
    {
        "code": "USE_PAINTS_COATINGS_INKS_DYES",
        "zh_label": "塗料、油漆、油墨、染料與顏料",
        "en_label": "Paints, coatings, printing inks, dyes, pigments and adhesives",
        "zh_keywords": ["塗料", "油漆", "漆料", "烤漆", "瓷漆", "修補漆", "塗層", "清漆", "脫漆劑", "顏料", "染料", "染劑", "色素", "色粉", "色母", "油墨", "墨水", "印刷", "接著劑", "黏著劑", "黏合劑", "粘接劑", "膠黏劑", "膠粘劑", "膠水", "膠帶", "填縫劑", "密封劑", "防水劑", "光亮劑", "著色劑"],
        "inter_ministerial": ["MOL_OSHA", "MOEA_BSMI_TOYS"],
    },
    {
        "code": "USE_CLEANING_SOLVENT_DEGREASING",
        "zh_label": "清潔劑、乾洗、脫脂與工業溶劑",
        "en_label": "Cleaning agents, detergents, dry cleaning, degreasing and solvents",
        "zh_keywords": ["清潔劑", "清洗劑", "清洗", "乾洗", "脫脂", "去脂", "油污去除", "溶劑", "稀釋劑", "稀釋液", "萃取", "文具", "修正液", "簽字筆"],
        "inter_ministerial": ["MOEA_BSMI_CONSUMER", "MOL_OSHA"],
    },
    {
        "code": "USE_TOYS_CHILDCARE_CONSUMER",
        "zh_label": "玩具、兒童用品與一般消費品",
        "en_label": "Toys, childcare articles, mats and general consumer goods",
        "zh_keywords": ["玩具", "兒童用品", "塑膠地墊", "地墊", "家用清潔劑", "地板亮光劑", "芳香劑", "除臭劑", "肥皂", "火柴", "禁止吸食", "限工業用"],
        "inter_ministerial": ["MOEA_BSMI_TOYS", "MOEA_BSMI_CONSUMER"],
    },
    {
        "code": "USE_FOOD_COSMETICS_PHARMA",
        "zh_label": "食品、化粧品、醫藥與醫療量測器材",
        "en_label": "Food/food-contact, cosmetics, pharmaceuticals and medical/measuring devices",
        "zh_keywords": ["食品", "化粧品", "化妝品", "香精", "香水", "冷燙藥水", "殺精劑", "理容", "醫藥", "製藥", "藥物", "原料藥", "家畜藥物", "醫用消毒劑", "外科器械", "採血管", "血壓計", "氣壓計", "濕度計", "壓力計", "比重計", "測量儀器", "麻醉劑", "鎮靜劑", "維他命"],
        "inter_ministerial": ["MOHW_FDA_FCM", "MOHW_FDA_COSMETICS", "MOHW_FDA_DRUG_MD"],
    },
    {
        "code": "USE_PESTICIDE_BIOCIDE_ANTIFOULING",
        "zh_label": "農藥、環境用藥、殺生物劑、防污漆與木材防腐",
        "en_label": "Pesticides, biocides, antifouling coatings and wood preservatives",
        "zh_keywords": ["農藥", "殺蟲劑", "除草劑", "殺菌劑", "殺鼠劑", "殺生物劑", "防污漆", "防污系統", "木材防腐", "木材保存", "防腐劑", "煙燻劑", "煙薰劑", "燻蒸劑", "土壤消毒", "消毒劑", "巴拉刈", "大滅松", "錳乃浦", "六氯環己烷"],
        "inter_ministerial": ["MOA_PESTICIDE", "MOENV_ENV_AGENT", "MOTC_SHIPPING"],
    },
    {
        "code": "USE_METAL_PLATING_WATER_TREATMENT",
        "zh_label": "金屬加工、表面處理、電鍍、冶煉與水處理",
        "en_label": "Metalworking, electroplating, surface treatment, metallurgy and water treatment",
        "zh_keywords": ["電鍍", "金屬加工", "金屬處理", "表面處理", "硬金屬電鍍", "冶煉", "煉製", "提煉", "合金", "焊接", "滲碳", "滲氮", "緩蝕劑", "腐蝕抑制劑", "防蝕", "水處理", "淨水", "廢水處理", "下水處理", "除氣除渣", "選礦", "鋼片", "鋼鐵"],
        "inter_ministerial": ["MOL_OSHA"],
    },
    {
        "code": "USE_AUTOMOTIVE_AEROSPACE_CONSTRUCTION",
        "zh_label": "車輛、航空器、軌道機械、建築與工業設備",
        "en_label": "Automotive, aerospace, rail, heavy machinery, construction and insulation",
        "zh_keywords": ["車輛", "汽車", "飛機", "航空器", "太空科技", "軌道交通", "工業機械", "建築隔熱", "水泥", "注漿", "堵漏", "鋼結構", "發電機", "風力發電", "油氣探勘", "核反應爐", "熱交換器", "汽油", "燃料", "潤滑油", "潤滑劑", "抗凍劑", "阻凍劑", "火箭", "飛彈"],
        "inter_ministerial": ["MOEA_INDUSTRY", "MOL_OSHA"],
    },
    {
        "code": "USE_REFRIGERANT_PROPELLANT_FIRE_PHOTO",
        "zh_label": "冷媒、噴霧推進劑、滅火劑與攝影沖洗",
        "en_label": "Refrigerants, aerosol propellants, fire-fighting agents and photography",
        "zh_keywords": ["冷卻劑", "冷媒", "噴霧推進劑", "氣溶膠", "滅火劑", "滅火器", "海龍", "攝影", "底片", "相紙", "相片紙", "照相", "照像", "感光", "炸藥", "焰火", "煙火", "煙幕", "催淚劑"],
        "inter_ministerial": ["MOENV_ODS", "MOI_FIRE"],
    },
    {
        "code": "USE_CHEMICAL_WEAPONS_MILITARY",
        "zh_label": "化學武器、軍事與爆裂物先驅管制",
        "en_label": "Chemical weapons, military uses and explosive precursors",
        "zh_keywords": ["化學武器", "濾毒罐", "軍事目的", "軍事機關", "爆裂物"],
        "inter_ministerial": ["MOEA_TITA_SHTC"],
    },
]

INTER_MINISTERIAL_CATALOG: Dict[str, Dict[str, str]] = {
    "MOHW_FDA_COSMETICS": {
        "agency": "衛生福利部食品藥物管理署（TFDA）",
        "scope": "化粧品禁用與限用成分規範（《化粧品衛生安全管理法》）",
    },
    "MOHW_FDA_FCM": {
        "agency": "衛生福利部食品藥物管理署（TFDA）",
        "scope": "食品器具容器包裝衛生標準及非法食品添加物規範（《食安法》）",
    },
    "MOHW_FDA_DRUG_MD": {
        "agency": "衛生福利部食品藥物管理署（TFDA）",
        "scope": "藥品、原料藥與醫療器材管理規範（《藥事法》／《醫材法》）",
    },
    "MOEA_BSMI_TOYS": {
        "agency": "經濟部標準檢驗局（BSMI）",
        "scope": "玩具（CNS 4797）、兒童用品及塑膠地墊商品檢驗限值",
    },
    "MOEA_BSMI_ROHS": {
        "agency": "經濟部標準檢驗局（BSMI）",
        "scope": "電機電子設備限用化學物質標示（CNS 15663 / 臺灣 RoHS）",
    },
    "MOEA_BSMI_TEXTILE": {
        "agency": "經濟部標準檢驗局（BSMI）",
        "scope": "紡織品安全規範（CNS 15290）與服飾商品標示",
    },
    "MOEA_BSMI_CONSUMER": {
        "agency": "經濟部標準檢驗局（BSMI）",
        "scope": "家用清潔劑、文具及一般消費商品應施檢驗標準",
    },
    "MOEA_TITA_SHTC": {
        "agency": "經濟部國際貿易署（TITA）",
        "scope": "戰略性高科技貨品（SHTC）輸出入管制清單",
    },
    "MOEA_INDUSTRY": {
        "agency": "經濟部產業發展署／能源署",
        "scope": "車輛、油品、工業製程及特定產業主管法規",
    },
    "MOL_OSHA": {
        "agency": "勞動部職業安全衛生署（OSHA）",
        "scope": "勞工作業場所容許暴露標準、優先管理及特定化學物質危害預防標準",
    },
    "MOA_PESTICIDE": {
        "agency": "農業部動植物防疫檢疫署",
        "scope": "《農藥管理法》禁用農藥與核准登記用途",
    },
    "MOENV_ENV_AGENT": {
        "agency": "環境部化學物質管理署",
        "scope": "《環境用藥管理法》環境衛生用藥與微生物製劑規範",
    },
    "MOENV_ODS": {
        "agency": "環境部氣候變遷署／大氣環境司",
        "scope": "蒙特婁議定書列管破壞臭氧層物質及氫氟碳化物（HFCs）管制",
    },
    "MOTC_SHIPPING": {
        "agency": "交通部航港局",
        "scope": "國際海事組織（IMO）控制船舶有害防污系統公約（AFS 公約）",
    },
    "MOI_FIRE": {
        "agency": "內政部消防署",
        "scope": "滅火藥劑認可基準及公共危險物品管理規範",
    },
}

# ---------------------------------------------------------------------------
# 二、工具函式：CAS 校驗、文字清理、精簡管制濃度、家族與用途標註
# ---------------------------------------------------------------------------
CAS_TOKEN_RE = re.compile(r"(\d{2,7}-\d{2}-\d)")


def validate_cas(cas: str) -> bool:
    if not cas or not re.fullmatch(r"\d{2,7}-\d{2}-\d", cas):
        return False
    digits = cas.replace("-", "")
    check_digit = int(digits[-1])
    body = digits[:-1]
    checksum = sum(int(d) * (idx + 1) for idx, d in enumerate(reversed(body)))
    return (checksum % 10) == check_digit


def extract_cas_smart(raw_text: str) -> Tuple[List[str], List[str], bool]:
    if not raw_text:
        return [], [], False
    has_etc = "等" in raw_text
    cleaned = re.sub(r"-\s*\n\s*", "-", raw_text)
    cleaned = re.sub(r"-\s+", "-", cleaned)
    cleaned = re.sub(r"(-\d{2}-\d)(?=\d)", r"\1 ", cleaned)
    candidates = CAS_TOKEN_RE.findall(cleaned)
    valid: List[str] = []
    warnings: List[str] = []
    seen = set()
    for c in candidates:
        if validate_cas(c):
            if c not in seen:
                valid.append(c)
                seen.add(c)
        else:
            warnings.append(f"invalid_checksum:{c}")
    rem = CAS_TOKEN_RE.sub("", cleaned)
    leftover_digits = re.findall(r"\d+", rem)
    if leftover_digits:
        warnings.append(f"leftover_digits:{leftover_digits}")
    return valid, warnings, has_etc


def clean_zh_name(raw_name: str) -> Tuple[str, List[str]]:
    s = re.sub(r"\s+", "", raw_name or "")
    notes = re.findall(r"註\d+", s)
    clean = re.sub(r"註\d+$", "", s).strip()
    return clean, notes


def clean_en_name(raw_name: str) -> str:
    if not raw_name:
        return ""
    s = re.sub(r"-\s*\n\s*", "-", raw_name)
    s = re.sub(r"\s*\n\s*", " ", s)
    s = re.sub(r"\s{2,}", " ", s)
    return s.strip()


def format_conc_compact(raw_conc: str, extra_note: str = "") -> str:
    """產出給國際比對用的精簡濃度門檻字串（如 '10%'、'全濃度'、'六價鉻含量1%以上'）。"""
    s = re.sub(r"\s+", "", raw_conc or "")
    if "全濃度" in s:
        base = "全濃度"
    else:
        m = re.fullmatch(r"(?:註\d+)?(\d+(?:\.\d+)?)(?:註\d+)?", s)
        base = f"{m.group(1)}%" if m else s
    return f"{base}（{extra_note}）" if extra_note else base


def parse_toxicity_classes(raw_tox: str) -> List[int]:
    return sorted({int(x) for x in re.findall(r"[1-4]", raw_tox or "")})


def classify_chemical_groups(listed_no: str, zh: str, en: str, concern_type: Optional[str] = None) -> List[str]:
    groups: List[str] = []
    en_l = (en or "").lower()

    if listed_no == "169" or any(k in zh for k in ["全氟", "多氟"]) or any(k in en_l for k in ["perfluoro", "pfos", "pfoa", "pfhxs"]):
        groups.append("PFAS")
    if listed_no in {"068", "080"} or "鄰苯二甲酸" in zh or "phthalate" in en_l:
        groups.append("鄰苯二甲酸酯")
    if listed_no == "166" or "雙酚" in zh or "bisphenol" in en_l:
        groups.append("雙酚類")
    if listed_no == "194" or "氯化石蠟" in zh or "chlorinated paraffin" in en_l:
        groups.append("氯化石蠟")
    if listed_no in {"091", "171", "174"} or any(k in zh for k in ["溴二苯醚", "溴聯苯", "六溴環十二烷"]):
        groups.append("溴化阻燃劑")
    if listed_no in {"030", "148"} or ("錫" in zh and ("三丁錫" in zh or "三苯錫" in zh or "三丙錫" in zh or "錫蟎丹" in zh or ("錫" in zh and "tin" in en_l))):
        groups.append("有機錫化合物")
    if listed_no == "165" or "壬基酚" in zh or "nonylphenol" in en_l:
        groups.append("壬基酚類")
    if listed_no in {"009", "022", "037", "045", "055", "059", "099", "151", "F001"}:
        groups.append("重金屬及其化合物")
    if listed_no in {"046", "103"} or "氰化" in zh:
        groups.append("氰化物")
    if listed_no in {"048", "074"} or "異氰酸" in zh or "isocyanate" in en_l:
        groups.append("異氰酸酯與聚氨酯原料")
    if listed_no == "197" or "uv-328" in en_l or "苯并三唑" in zh:
        groups.append("苯并三唑紫外線吸收劑")
    if listed_no in {"036", "175", "180", "181", "182", "183", "187", "188", "189", "190", "191", "192", "193"}:
        groups.append("工業染料與偶氮類")
    if listed_no in {"001", "002", "004", "005", "006", "007", "008", "010", "011", "012", "013", "019", "058", "094", "150", "167", "168", "170", "172", "195", "196"}:
        groups.append("多氯有機物與POPs農藥")
    if listed_no in {"053", "054", "063", "064", "065", "075", "076", "077", "078", "079", "113", "147", "149", "155"}:
        groups.append("揮發性氯代烴與有機溶劑")
    if listed_no in {"175", "176", "177", "178", "179", "180", "181", "182", "183", "184", "185", "186", "187", "188", "189", "190", "191", "192", "193"} or concern_type == "具食安風險疑慮類":
        groups.append("具食安風險化學物質")
    if concern_type == "爆裂物先驅類":
        groups.append("爆裂物先驅物質")
    if listed_no == "L005" or "cybutryne" in en_l or "環丁烴" in zh:
        groups.append("防污漆與殺生物劑")
    if concern_type == "民生議題類" and "防污漆與殺生物劑" not in groups:
        groups.append("民生議題關注物質")

    return groups


def split_numbered_clauses(text: Optional[str]) -> List[str]:
    if not text:
        return []
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    merged: List[str] = []
    for ln in lines:
        if re.match(r"^(?:\d+[\.．]|\(\d+\)|（\d+）)", ln):
            merged.append(ln)
        elif merged:
            merged[-1] += ln
        else:
            merged.append(ln)
    joined = "\n".join(merged)
    parts = re.split(r"(?<=[。；;])\s*(?=\d+[\.．]?[^\d\.])", joined)
    return [sub.strip() for p in parts for sub in p.splitlines() if sub.strip()]


def tag_uses(raw_text: Optional[str], is_prohibited: bool = False) -> Tuple[List[str], List[str]]:
    if not raw_text:
        return [], []
    flat = re.sub(r"\s+", "", raw_text)
    tags: List[str] = []
    alerts: List[str] = []

    if is_prohibited and (
        re.search(r"禁止製造、輸入、販賣(?:，並全面禁止|及)使用", flat)
        or ("禁止製造" in flat and "禁止輸入、販賣及使用" in flat)
    ):
        tags.append("ALL_COMMERCIAL_PROHIBITED")
        if "附表三另有規定" in flat:
            tags.append("EXEMPTIONS_SEE_SCHEDULE3")
        return tags, alerts

    for tax in USE_TAXONOMY:
        if is_prohibited and tax["code"] == "USE_RDE":
            continue
        if any(kw in flat for kw in tax["zh_keywords"]):
            tags.append(tax["code"])
            for a in tax["inter_ministerial"]:
                if a not in alerts:
                    alerts.append(a)
    return tags, alerts


def infer_extra_alerts(groups: List[str], zh: str, tier: str) -> List[str]:
    extra: List[str] = []
    if "具食安風險化學物質" in groups or "雙酚類" in groups or "鄰苯二甲酸酯" in groups:
        extra.append("MOHW_FDA_FCM")
    if "鄰苯二甲酸酯" in groups or "氯化石蠟" in groups or "溴化阻燃劑" in groups:
        extra.append("MOEA_BSMI_TOYS")
    if "PFAS" in groups or "重金屬及其化合物" in groups or "溴化阻燃劑" in groups:
        extra.append("MOEA_BSMI_ROHS")
    if "有機錫化合物" in groups or "防污漆與殺生物劑" in groups:
        extra.append("MOTC_SHIPPING")
    if "多氯有機物與POPs農藥" in groups:
        extra.append("MOA_PESTICIDE")
    if "爆裂物先驅物質" in groups:
        extra.append("MOEA_TITA_SHTC")
        extra.append("MOI_FIRE")
    if "化粧品" in zh or "1,4-二氧陸圜" in zh:
        extra.append("MOHW_FDA_COSMETICS")
    if "第一至三類" in tier or "爆裂物" in tier:
        extra.append("MOL_OSHA")
    return extra


# ---------------------------------------------------------------------------
# 三、毒性化學物質 PDF 解析器（附表一、二、三）
# ---------------------------------------------------------------------------
def get_major_vlines(page: pdfplumber.page.Page, min_height: float = 40.0) -> List[float]:
    xs = [
        e["x0"]
        for e in page.edges
        if abs(e["x0"] - e["x1"]) < 1.5 and (e["bottom"] - e["top"]) > min_height
    ]
    xs.sort()
    clustered: List[float] = []
    for x in xs:
        if not clustered or x - clustered[-1] > 3.0:
            clustered.append(x)
    return clustered


def parse_toxic_schedule1(pdf_path: Path) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    audit = {"main_pages_parsed": 0, "cas_warnings": [], "merged_continuation_rows": 0}

    with pdfplumber.open(pdf_path) as pdf:
        in_main = True
        for pno, page in enumerate(pdf.pages, 1):
            raw_txt = (page.extract_text() or "").strip()
            if re.search(r"^附件[一二三]", raw_txt) or (not in_main and len(raw_txt) < 50):
                in_main = False
                continue
            if not in_main:
                continue
            vlines = get_major_vlines(page)
            if len(vlines) < 10:
                in_main = False
                continue

            audit["main_pages_parsed"] += 1
            tables = page.extract_tables(
                table_settings={
                    "vertical_strategy": "explicit",
                    "explicit_vertical_lines": vlines,
                    "horizontal_strategy": "lines",
                    "snap_tolerance": 3,
                    "join_tolerance": 3,
                }
            )
            if not tables:
                continue
            for r_idx, row in enumerate(tables[0]):
                if r_idx == 0:
                    continue
                vals = [(c or "").strip() for c in row]
                if not any(vals):
                    continue
                if re.fullmatch(r"\d{3}", vals[0]) and re.fullmatch(r"\d{2}", vals[1]):
                    records.append(
                        {
                            "listed_no": vals[0],
                            "series_no": vals[1],
                            "chinese_name_raw": vals[2],
                            "english_name_raw": vals[3],
                            "cas_raw": vals[5],
                            "control_conc_raw": vals[6],
                            "toxicity_class_raw": vals[8],
                        }
                    )
                elif records:
                    audit["merged_continuation_rows"] += 1
                    prev = records[-1]
                    for field, idx in [
                        ("chinese_name_raw", 2),
                        ("english_name_raw", 3),
                        ("cas_raw", 5),
                        ("control_conc_raw", 6),
                        ("toxicity_class_raw", 8),
                    ]:
                        if idx < len(vals) and vals[idx]:
                            prev[field] = (prev[field] + "\n" + vals[idx]).strip() if prev[field] else vals[idx]
    return records, audit


def parse_toxic_schedule2(pdf_path: Path) -> Dict[Tuple[str, str], str]:
    rows_out: List[Dict[str, str]] = []
    cur_listed: Optional[str] = None
    cur_prohibited = ""

    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            tables = page.extract_tables()
            if not tables:
                continue
            for r_idx, row in enumerate(tables[0]):
                if r_idx == 0:
                    continue
                c0, c1, _, c3 = [(c or "").strip() for c in row[:4]]
                if not any([c0, c1, c3]):
                    continue
                if not c0 and not c1:
                    if rows_out and c3:
                        rows_out[-1]["prohibited"] = (rows_out[-1]["prohibited"] + "\n" + c3).strip()
                        cur_prohibited = rows_out[-1]["prohibited"]
                    continue
                if c0:
                    cur_listed = c0.zfill(3) if c0.isdigit() else c0
                if c3:
                    cur_prohibited = c3
                rows_out.append(
                    {
                        "listed_no": cur_listed or "",
                        "series_no": c1.zfill(2) if c1.isdigit() else c1,
                        "prohibited": cur_prohibited,
                    }
                )
    return {(r["listed_no"], r["series_no"]): r["prohibited"] for r in rows_out}


def parse_toxic_schedule3(pdf_path: Path) -> Dict[Tuple[str, str], str]:
    groups: List[Dict[str, Any]] = []
    cur_listed: Optional[str] = None
    cur_group: Optional[Dict[str, Any]] = None

    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            tables = page.extract_tables()
            if not tables:
                continue
            for r_idx, row in enumerate(tables[0]):
                if r_idx == 0:
                    continue
                c0, c1, _, c3 = [(c or "").strip() for c in row[:4]]
                if not any([c0, c1, c3]):
                    continue
                if not c0 and not c1:
                    if cur_group is not None and c3:
                        cur_group["text"] = (cur_group["text"] + "\n" + c3).strip()
                    continue
                if c0:
                    cur_listed = c0.zfill(3) if c0.isdigit() else c0
                series = c1.zfill(2) if c1.isdigit() else c1
                is_new_uses = bool(c3 and re.match(r"^1[\.．、]|^研究", c3.lstrip()))
                if is_new_uses or cur_group is None:
                    cur_group = {"members": [(cur_listed, series)], "text": c3}
                    groups.append(cur_group)
                else:
                    cur_group["members"].append((cur_listed, series))
                    if c3:
                        cur_group["text"] = (cur_group["text"] + "\n" + c3).strip()

    out: Dict[Tuple[str, str], str] = {}
    for g in groups:
        for k in g["members"]:
            out[k] = g["text"]
    return out


# ---------------------------------------------------------------------------
# 四、關注化學物質 PDF 解析器（民生議題類、具食安風險疑慮類、爆裂物先驅類）
# ---------------------------------------------------------------------------
CONCERN_ID_RE = re.compile(r"^[LFE]\d{3}$")


def parse_concern_pdf(pdf_path: Path, concern_type: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    解析關注化學物質運作方法附表 PDF（15 欄結構），僅萃取國際比對核心資訊：
      - 列管編號、序號、中英文名稱、CAS No.（含跨頁切斷縫合，如 E003-01 疊氮化鈉）
      - 管制濃度（含註記說明如 L002-01 0.1%/10% 分級）
      - 用途面規定：
          * 附註明文禁用（如 L005-01 環丁烴註6 禁用於防污漆、防污系統及殺生物劑）
          * 實質用途禁令標示（如食安類「禁止用於食品」、笑氣「限工業用、禁止吸食」）
          * 不受本法管制之目的用途或物品（含跨列／跨頁垂直合併繼承，如 E001-01..04 與 E002..E005）
    """
    raw_items: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    footnotes_map: Dict[str, str] = {}

    with pdfplumber.open(pdf_path) as pdf:
        cur_exception: Optional[str] = None
        for page in pdf.pages:
            txt = page.extract_text() or ""
            # 擷取附註編號（如 4. ... 5. ... 6. ...）
            if "註：" in txt:
                m_fn = re.search(r"註[：:](.*)", txt, re.S)
                if m_fn:
                    fn_body = m_fn.group(1)
                    for m_item in re.finditer(r"(?:^|\n)(\d+)\.([^\n]+(?:\n(?!\d+\.)[^\n]+)*)", fn_body):
                        footnotes_map[f"註{m_item.group(1)}"] = re.sub(r"\s+", "", m_item.group(2))

            tables = page.extract_tables()
            if not tables:
                continue
            for row in tables[0]:
                vals = [(c or "").strip() for c in row]
                if not any(vals):
                    continue
                # 跳過表頭列（注意：第 2 頁可能無重複表頭，不可無條件跳過 r_idx==0）
                if "列管" in vals[0] or "Listed" in vals[0]:
                    continue

                c0 = re.sub(r"\s+", "", vals[0])
                c1 = re.sub(r"\s+", "", vals[1])
                c2 = vals[2] if len(vals) > 2 else ""
                c3 = vals[3] if len(vals) > 3 else ""
                c5 = vals[5] if len(vals) > 5 else ""
                c6 = vals[6] if len(vals) > 6 else ""
                c11 = vals[11] if len(vals) > 11 else ""
                c12 = vals[12] if len(vals) > 12 else ""

                # 垂直合併儲存格續列（如運送／製造兩列，或跨頁續列如 E003-01 疊氮化鈉）
                if not CONCERN_ID_RE.fullmatch(c0):
                    if raw_items:
                        prev = raw_items[-1]
                        if c2:
                            prev["chinese_name_raw"] += c2
                        if c3:
                            prev["english_name_raw"] += "\n" + c3
                        if c5:
                            prev["cas_raw"] = (prev["cas_raw"] + c5).strip()
                        if c11 and c11 not in {"—", "-", "－"}:
                            prev["exception_raw"] = (prev["exception_raw"] + "\n" + c11).strip() if prev["exception_raw"] else c11
                            cur_exception = prev["exception_raw"]
                    continue

                # 新物質列：判斷不受管制用途欄（c11）
                if c11 in {"—", "-", "－"}:
                    cur_exception = None
                    exc_val = None
                elif c11:
                    cur_exception = c11
                    exc_val = c11
                else:
                    # c11 為 None 代表與上方垂直合併儲存格共用（如 E001-02..04、E003..E005）
                    exc_val = cur_exception

                raw_items.append(
                    {
                        "listed_no": c0,
                        "series_no": c1.zfill(2) if c1.isdigit() else c1,
                        "chinese_name_raw": c2,
                        "english_name_raw": c3,
                        "cas_raw": c5,
                        "control_conc_raw": c6,
                        "exception_raw": exc_val,
                        "packaging_raw": None if c12 in {"", "—", "-", "－"} else c12,
                    }
                )

    substances: List[Dict[str, Any]] = []
    for item in raw_items:
        listed_no = item["listed_no"]
        series_no = item["series_no"]
        sub_id = f"CON-{listed_no}-{series_no}"

        zh_name, zh_notes = clean_zh_name(item["chinese_name_raw"])
        en_name = clean_en_name(item["english_name_raw"])
        for broken, fixed in [
            ("thiocyanat e", "thiocyanate"),
            ("Nitrometha ne", "Nitromethane"),
            ("cyclopropy l", "cyclopropyl"),
            ("methylthi o", "methylthio"),
            ("Cybutryn e", "Cybutryne"),
            ("tetrametho xy", "tetramethoxy"),
            ("dibenzo[de ,g]quinolin e", "dibenzo[de,g]quinoline"),
        ]:
            en_name = en_name.replace(broken, fixed)
        # 修正部分 PDF 斷行造成無空白英文詞（E001-04 原表印為 Calcium ammonium，保留原樣或清理換行）
        cas_list, cas_warns, has_etc = extract_cas_smart(item["cas_raw"])
        if cas_warns:
            warnings.append({"id": sub_id, "warnings": cas_warns, "raw": item["cas_raw"]})

        # 從附註與包裝規定萃取「實質用途限制」
        prohibited_parts: List[str] = []
        extra_exempt_notes: List[str] = []
        conc_extra = ""

        for nkey in zh_notes:
            ntxt = footnotes_map.get(nkey, "")
            if not ntxt:
                continue
            if "不得使用" in ntxt or "禁止" in ntxt:
                prohibited_parts.append(ntxt)
            elif "添加二氧化硫" in ntxt:
                extra_exempt_notes.append(ntxt)
            elif "未達百分之十" in ntxt:
                conc_extra = "0.1%至未達10%僅標示SDS；10%以上全面納管"

        pkg = re.sub(r"\s+", "", item["packaging_raw"] or "")
        if "禁止用於食品" in pkg:
            prohibited_parts.append("禁止用於食品（包裝容器應以中文記明「禁止用於食品」）。")
        if "限工業用" in pkg or "禁止吸食" in pkg:
            prohibited_parts.append("限工業用、禁止吸食（包裝容器應加註警語）。")

        prohibited_raw = "\n".join(prohibited_parts) if prohibited_parts else None
        exc_parts = []
        if item["exception_raw"]:
            exc_parts.append(re.sub(r"\s+", "", item["exception_raw"]))
        exc_parts.extend(extra_exempt_notes)
        exception_raw = "\n".join(exc_parts) if exc_parts else None

        chem_groups = classify_chemical_groups(listed_no, zh_name, en_name, concern_type=concern_type)
        prohibited_tags, alerts_p = tag_uses(prohibited_raw, is_prohibited=True)
        exempt_tags, alerts_e = tag_uses(exception_raw, is_prohibited=False)

        tier = f"關注化學物質（{concern_type}）"
        extra_alerts = infer_extra_alerts(chem_groups, zh_name, tier)
        all_alerts: List[str] = []
        for a in alerts_p + alerts_e + extra_alerts:
            if a not in all_alerts:
                all_alerts.append(a)

        reg_mode = "CONCERN_USE_RESTRICTED" if prohibited_raw else "CONCERN_TRACKED_NO_USE_BAN"

        substances.append(
            {
                "id": sub_id,
                "category": "關注化學物質",
                "regulatory_tier": tier,
                "listed_no": listed_no,
                "series_no": series_no,
                "chinese_name": zh_name,
                "english_name": en_name,
                "cas_list": cas_list,
                "is_group_or_etc": has_etc,
                "chemical_groups": chem_groups,
                "control_conc": format_conc_compact(item["control_conc_raw"], conc_extra),
                "regulatory_mode": reg_mode,
                "prohibited_uses_raw": prohibited_raw,
                "prohibited_use_tags": prohibited_tags,
                "permitted_uses_raw": None,
                "permitted_uses_items": [],
                "permitted_use_tags": [],
                "exemptions_raw": exception_raw,
                "exemption_tags": exempt_tags,
                "inter_ministerial_alerts": all_alerts,
            }
        )

    return substances, warnings


# ---------------------------------------------------------------------------
# 五、PFAS 附件載入器與主建置流程
# ---------------------------------------------------------------------------
def load_pfas_annex_data(
    annex_seed_path: Optional[Path],
    standalone_annex_pdfs: Dict[str, Optional[Path]],
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    annex_data: Dict[str, Dict[str, Any]] = {}
    annex_audit: Dict[str, Any] = {"mode": "seed+native_crosscheck", "annexes": {}}
    seed_obj: Dict[str, Any] = {}
    if annex_seed_path and annex_seed_path.exists():
        seed_obj = json.loads(annex_seed_path.read_text(encoding="utf-8"))
    else:
        annex_audit["mode"] = "native_text_only_incomplete"

    for key in ["附件一", "附件二", "附件三"]:
        native_cas: set[str] = set()
        pdf_p = standalone_annex_pdfs.get(key)
        text_pages = image_pages = 0
        if pdf_p and pdf_p.exists():
            with pdfplumber.open(pdf_p) as pdf:
                for p in pdf.pages:
                    t = (p.extract_text() or "").strip()
                    if len(t) < 50:
                        image_pages += 1
                    else:
                        text_pages += 1
                    for c in CAS_TOKEN_RE.findall(t):
                        if validate_cas(c):
                            native_cas.add(c)

        if key in seed_obj:
            items = seed_obj[key]["items"]
            valid_cas = [it["cas"] for it in items if it.get("cas") and validate_cas(it["cas"])]
            no_cas_names = [it.get("english_name", f"item_{it['item']}") for it in items if not it.get("cas")]
            missing_from_seed = sorted(native_cas - set(valid_cas))
            annex_data[key] = {"total_items": len(items), "cas_list": valid_cas, "no_cas_names": no_cas_names}
            annex_audit["annexes"][key] = {
                "total_items": len(items),
                "valid_cas_count": len(valid_cas),
                "no_cas_count": len(no_cas_names),
                "pdf_text_pages": text_pages,
                "pdf_image_only_pages": image_pages,
                "native_cas_missing_from_seed": missing_from_seed,
            }
        else:
            sorted_native = sorted(native_cas)
            annex_data[key] = {"total_items": len(sorted_native), "cas_list": sorted_native, "no_cas_names": []}
            annex_audit["annexes"][key] = {
                "warning": "未載入 tw_pfas_annex_seed.json，影像掃描頁將遺漏！",
                "valid_cas_count": len(sorted_native),
                "pdf_text_pages": text_pages,
                "pdf_image_only_pages": image_pages,
            }
    return annex_data, annex_audit


def discover_file(data_dir: Path, must_contain: List[str]) -> Optional[Path]:
    for p in sorted(data_dir.glob("*.pdf")):
        if all(kw in p.name for kw in must_contain):
            return p
    return None


def determine_toxic_mode(tox_classes: List[int], permitted_raw: Optional[str], permitted_items: List[str]) -> str:
    if not any(c in {1, 2, 3} for c in tox_classes):
        return "CLASS4_DECLARED_ONLY"
    if (permitted_items and len(permitted_items) == 1 and "研究、試驗、教育" in permitted_items[0]) or (
        permitted_raw and re.fullmatch(r"(?:1[\.．])?研究、試驗、教育[。．]?", re.sub(r"\s+", "", permitted_raw))
    ):
        return "FULL_BAN_RDE_ONLY"
    return "POSITIVE_LIST_STRICT"


def build_baseline(data_dir: Path, annex_seed_path: Optional[Path]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    tox_s1 = discover_file(data_dir, ["附表一", "毒性化學物質"])
    tox_s2 = discover_file(data_dir, ["附表二", "毒性化學物質"])
    tox_s3 = discover_file(data_dir, ["附表三", "毒性化學物質"])
    if not tox_s1 or not tox_s2 or not tox_s3:
        sys.exit("錯誤：找不到完整的毒性化學物質附表一～三 PDF。")

    concern_files = [
        ("民生議題類", discover_file(data_dir, ["民生議題類", "關注化學物質"])),
        ("具食安風險疑慮類", discover_file(data_dir, ["具食安風險", "關注化學物質"])),
        ("爆裂物先驅類", discover_file(data_dir, ["爆裂物先驅", "關注化學物質"])),
    ]
    standalone_annex = {
        "附件一": discover_file(data_dir, ["附件一"]),
        "附件二": discover_file(data_dir, ["附件二"]),
        "附件三": discover_file(data_dir, ["附件三"]),
    }

    main_rows, s1_audit = parse_toxic_schedule1(tox_s1)
    s2_map = parse_toxic_schedule2(tox_s2)
    s3_map = parse_toxic_schedule3(tox_s3)
    annex_data, annex_audit = load_pfas_annex_data(annex_seed_path, standalone_annex)

    substances: List[Dict[str, Any]] = []
    cas_index: Dict[str, List[str]] = defaultdict(list)
    group_index: Dict[str, List[str]] = defaultdict(list)
    mode_counts: Dict[str, int] = defaultdict(int)
    main_keys = set()

    # 1. 毒性化學物質（343 筆）
    for row in main_rows:
        listed_no, series_no = row["listed_no"], row["series_no"]
        key = (listed_no, series_no)
        main_keys.add(key)
        sub_id = f"TOX-{listed_no}-{series_no}"

        zh_name, _ = clean_zh_name(row["chinese_name_raw"])
        en_name = clean_en_name(row["english_name_raw"])
        tox_classes = parse_toxicity_classes(row["toxicity_class_raw"])

        cas_raw_clean = re.sub(r"\s+", "", row["cas_raw"])
        is_group_or_etc = False
        no_cas_annex_names: List[str] = []
        if cas_raw_clean in {"附件一", "附件二", "附件三"}:
            is_group_or_etc = True
            adata = annex_data.get(cas_raw_clean, {})
            cas_list = list(adata.get("cas_list", []))
            no_cas_annex_names = list(adata.get("no_cas_names", []))
        else:
            cas_list, cas_warns, has_etc = extract_cas_smart(row["cas_raw"])
            is_group_or_etc = has_etc
            if cas_warns:
                s1_audit["cas_warnings"].append({"id": sub_id, "warnings": cas_warns, "raw": row["cas_raw"]})

        # 精簡濃度註記（對國際比對具關鍵意義之 ppm 級非故意添加限值）
        conc_extra = ""
        if sub_id == "TOX-169-01":
            conc_extra = "非故意添加總濃度≦10 mg/kg免管"
        elif sub_id == "TOX-169-04":
            conc_extra = "非故意添加PFOA及鹽類≦0.025 mg/kg、相關化合物≦1 mg/kg免管"
        elif sub_id == "TOX-169-05":
            conc_extra = "非故意添加PFHxS及鹽類≦0.025 mg/kg、相關化合物≦1 mg/kg免管"
        elif sub_id == "TOX-197-01":
            conc_extra = "非故意添加116.08.31前≦10 mg/kg、118.08.31前≦1 mg/kg免管"

        prohibited_raw = s2_map.get(key)
        permitted_raw = s3_map.get(key)
        permitted_items = split_numbered_clauses(permitted_raw)

        chem_groups = classify_chemical_groups(listed_no, zh_name, en_name)
        prohibited_tags, alerts_p2 = tag_uses(prohibited_raw, is_prohibited=True)
        permitted_tags, alerts_p3 = tag_uses(permitted_raw, is_prohibited=False)

        tier = f"第{','.join(map(str, tox_classes))}類毒性化學物質" + ("（第一至三類正面表列）" if any(c in {1, 2, 3} for c in tox_classes) else "（僅第四類）")
        extra_alerts = infer_extra_alerts(chem_groups, zh_name, tier)
        all_alerts: List[str] = []
        for a in alerts_p2 + alerts_p3 + extra_alerts:
            if a not in all_alerts:
                all_alerts.append(a)

        reg_mode = determine_toxic_mode(tox_classes, permitted_raw, permitted_items)
        mode_counts[reg_mode] += 1

        rec: Dict[str, Any] = {
            "id": sub_id,
            "category": "毒性化學物質",
            "regulatory_tier": tier,
            "listed_no": listed_no,
            "series_no": series_no,
            "chinese_name": zh_name,
            "english_name": en_name,
            "cas_list": cas_list,
            "is_group_or_etc": is_group_or_etc,
            "chemical_groups": chem_groups,
            "control_conc": format_conc_compact(row["control_conc_raw"], conc_extra),
            "regulatory_mode": reg_mode,
            "prohibited_uses_raw": prohibited_raw,
            "prohibited_use_tags": prohibited_tags,
            "permitted_uses_raw": permitted_raw,
            "permitted_uses_items": permitted_items,
            "permitted_use_tags": permitted_tags,
            "exemptions_raw": None,
            "exemption_tags": [],
            "inter_ministerial_alerts": all_alerts,
        }
        if no_cas_annex_names:
            rec["no_cas_annex_names"] = no_cas_annex_names
        substances.append(rec)

    # 2. 關注化學物質（民生議題、食安風險、爆裂物先驅）
    concern_counts: Dict[str, int] = {}
    concern_sources: Dict[str, Optional[str]] = {}
    concern_warnings: List[Dict[str, Any]] = []
    for ctype, cpath in concern_files:
        concern_sources[ctype] = cpath.name if cpath else None
        if cpath and cpath.exists():
            c_subs, c_warns = parse_concern_pdf(cpath, ctype)
            concern_counts[ctype] = len(c_subs)
            concern_warnings.extend(c_warns)
            for cs in c_subs:
                mode_counts[cs["regulatory_mode"]] += 1
                substances.append(cs)
        else:
            concern_counts[ctype] = 0

    # 3. 建立 O(1) 反向索引
    for s in substances:
        for c in s["cas_list"]:
            if s["id"] not in cas_index[c]:
                cas_index[c].append(s["id"])
        for g in s["chemical_groups"]:
            if s["id"] not in group_index[g]:
                group_index[g].append(s["id"])

    # 4. 稽核統計
    s2_orphans = sorted([f"{k[0]}-{k[1]}" for k in set(s2_map.keys()) - main_keys])
    s3_orphans = sorted([f"{k[0]}-{k[1]}" for k in set(s3_map.keys()) - main_keys])
    tox_subs = [s for s in substances if s["category"] == "毒性化學物質"]
    con_subs = [s for s in substances if s["category"] == "關注化學物質"]
    cas_overlap = sorted([c for c, ids in cas_index.items() if len(ids) > 1])

    stats = {
        "total_substances": len(substances),
        "toxic_substances": len(tox_subs),
        "concern_substances": len(con_subs),
        "concern_breakdown": concern_counts,
        "total_unique_cas_indexed": len(cas_index),
        "overlapping_cas_across_entries": cas_overlap,
        "schedule2_matched": sum(1 for s in tox_subs if s["prohibited_uses_raw"]),
        "schedule3_matched": sum(1 for s in tox_subs if s["permitted_uses_raw"]),
        "regulatory_mode_breakdown": dict(mode_counts),
        "chemical_group_counts": {k: len(v) for k, v in sorted(group_index.items(), key=lambda x: -len(x[1]))},
        "s2_orphan_keys": s2_orphans,
        "s3_orphan_keys": s3_orphans,
        "cas_validation_warnings": s1_audit["cas_warnings"] + concern_warnings,
    }

    baseline = {
        "metadata": {
            "schema_version": "2.1.0-lean",
            "generated_at": dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(timespec="seconds"),
            "law": "毒性及關注化學物質管理法",
            "design_note": "極簡國際比對架構：聚焦 CAS No.、中英文名稱、用途（禁止／得使用／豁免）、管制濃度門檻與跨部會覆核；已剔除臺灣特有行政欄位（分級運作量、申報頻率、記錄方式、分子式、歷次公告日）。",
            "sources": {
                "toxic_schedule1": tox_s1.name,
                "toxic_schedule2": tox_s2.name,
                "toxic_schedule3": tox_s3.name,
                "pfas_annex_seed": annex_seed_path.name if (annex_seed_path and annex_seed_path.exists()) else None,
                "concern_schedules": concern_sources,
            },
            "stats": stats,
        },
        "use_taxonomy": USE_TAXONOMY,
        "inter_ministerial_catalog": INTER_MINISTERIAL_CATALOG,
        "cas_index": dict(sorted(cas_index.items())),
        "group_index": dict(sorted(group_index.items())),
        "substances": substances,
    }

    audit = {"s1_audit": s1_audit, "annex_audit": annex_audit, "stats": stats}
    return baseline, audit


def write_audit_md(audit: Dict[str, Any], out_path: Path) -> None:
    st = audit["stats"]
    anx = audit["annex_audit"]
    lines = [
        "# 臺灣《毒管法》極簡靜態基準庫（`tw_baseline.json` v2.1）稽核報告",
        "",
        f"- **產出時間**：{dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S +08:00')}",
        f"- **列管物質總筆數**：**{st['total_substances']} 筆**（毒性化學物質 {st['toxic_substances']} 筆 ＋ 關注化學物質 {st['concern_substances']} 筆）",
        f"  - 關注化學物質細分：民生議題類 {st['concern_breakdown'].get('民生議題類', 0)} 筆、具食安風險疑慮類 {st['concern_breakdown'].get('具食安風險疑慮類', 0)} 筆、爆裂物先驅類 {st['concern_breakdown'].get('爆裂物先驅類', 0)} 筆",
        f"- **已索引唯一 CAS No. 總數**：**{st['total_unique_cas_indexed']} 組**（跨條目重複 CAS：{len(st['overlapping_cas_across_entries'])} 組）",
        f"- **毒化物附表二／附表三勾稽**：附表二 {st['schedule2_matched']} 筆（孤兒 {len(st['s2_orphan_keys'])}）、附表三 {st['schedule3_matched']} 筆（孤兒 {len(st['s3_orphan_keys'])}）",
        f"- **CAS 校驗碼異常／殘留數字警告**：{len(st['cas_validation_warnings'])} 筆",
        "",
        "## 一、管制模式分布（Use-Gap Matrix 核心邏輯）",
        "",
        "| 管制模式（`regulatory_mode`） | 筆數 | 國際落差比對判讀規則 |",
        "| :--- | ---: | :--- |",
        f"| `FULL_BAN_RDE_ONLY` | {st['regulatory_mode_breakdown'].get('FULL_BAN_RDE_ONLY', 0)} | 毒化物全面禁止商業運作（僅允許研究、試驗、教育） |",
        f"| `POSITIVE_LIST_STRICT` | {st['regulatory_mode_breakdown'].get('POSITIVE_LIST_STRICT', 0)} | 第一至三類毒化物採正面表列，附表三未列用途依法不得使用 |",
        f"| `CLASS4_DECLARED_ONLY` | {st['regulatory_mode_breakdown'].get('CLASS4_DECLARED_ONLY', 0)} | 僅第四類毒化物（未納入附表二／附表三用途管制） |",
        f"| `CONCERN_USE_RESTRICTED` | {st['regulatory_mode_breakdown'].get('CONCERN_USE_RESTRICTED', 0)} | 關注化學物質且具明文用途禁令（如環丁烴禁防污漆／食安類禁食品／笑氣限工業用） |",
        f"| `CONCERN_TRACKED_NO_USE_BAN` | {st['regulatory_mode_breakdown'].get('CONCERN_TRACKED_NO_USE_BAN', 0)} | 關注化學物質（運作追蹤管理，無明文禁止用途，具軍事／學術豁免） |",
        "",
        "## 二、PFAS 附件展開覆核",
        "",
        "| 附件 | 公告項次 | 有效 CAS | 無 CAS 項目 | 原生文字漏網數 |",
        "| :--- | ---: | ---: | ---: | ---: |",
    ]
    for k in ["附件一", "附件二", "附件三"]:
        info = anx["annexes"].get(k, {})
        lines.append(
            f"| {k} | {info.get('total_items', '-')} | {info.get('valid_cas_count', 0)} | "
            f"{info.get('no_cas_count', 0)} | {len(info.get('native_cas_missing_from_seed', []))} |"
        )
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="建置臺灣《毒管法》極簡基準檔 tw_baseline.json (v2.1 Lean)")
    parser.add_argument("--data-dir", type=Path, default=Path("."), help="放置官方 PDF 與種子檔目錄")
    parser.add_argument("--annex-seed", type=Path, default=None, help="PFAS 附件校驗種子檔 JSON")
    parser.add_argument("--output", type=Path, default=Path("tw_baseline.json"), help="輸出基準 JSON")
    parser.add_argument("--audit", type=Path, default=Path("tw_baseline_audit.md"), help="輸出稽核報表")
    args = parser.parse_args()

    seed = args.annex_seed or (args.data_dir / "tw_pfas_annex_seed.json")
    baseline, audit = build_baseline(args.data_dir, seed if seed.exists() else None)

    # 輸出緊湊但可讀的 JSON；同時亦支援前端載入極致體積
    args.output.write_text(json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8")
    write_audit_md(audit, args.audit)

    st = baseline["metadata"]["stats"]
    print(f"[OK] {args.output} ({args.output.stat().st_size:,} bytes) | {args.audit}")
    print(
        f"     總物質={st['total_substances']}筆 (毒化物={st['toxic_substances']} + 關注={st['concern_substances']}) | "
        f"索引唯一CAS={st['total_unique_cas_indexed']}組 | CAS警告={len(st['cas_validation_warnings'])}筆"
    )


if __name__ == "__main__":
    main()
