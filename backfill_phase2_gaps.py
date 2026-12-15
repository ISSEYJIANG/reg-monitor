#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backfill_phase2_gaps.py — 第二階段既有 92 筆歸檔動態一次性安全回補腳本
========================================================================
功能：
  1. 執行寫入前自動將既有 Phase 1 資料檔備份為 *.phase1.bak.json（不覆蓋既有備份、不納入前端讀取）。
  2. 讀取既有 92 筆歸檔動態，呼叫 crawler.py 之兩層式國內落差比對引擎：
     - Layer 1：補齊 mentioned_cas（經標準 CAS Checksum 校驗）、chemical_group、
                intl_restricted_uses、intl_use_tags、intl_limits，並以確定性函式
                evaluate_tw_gap() 產出 tw_gap_assessment（🔴/🟡/⚪ + 跨部會覆核提示）。
     - Layer 2：僅針對 🟡 LISTED_NEW_ACTION 案件呼叫雙語法條級語意比對，產出 use_gap_diff。
  3. 內建斷點續跑快取（tw_gap_cache.json），每處理完一筆即原子落盤，已處理者自動跳過，
     並於完成後同步寫入 site_state.json。

使用範例：
  python backfill_phase2_gaps.py --dry-run --limit 5
  python backfill_phase2_gaps.py --limit 5
  python backfill_phase2_gaps.py
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from collections import Counter
from pathlib import Path

from dotenv import load_dotenv
from google import genai

import crawler

BASE_DIR = Path(__file__).resolve().parent
DOCS_DATA_PATH = BASE_DIR / "docs" / "dashboard_data.json"
DOCS_DATA_BAK_PATH = BASE_DIR / "docs" / "dashboard_data.phase1.bak.json"
SITE_STATE_PATH = BASE_DIR / "site_state.json"
SITE_STATE_BAK_PATH = BASE_DIR / "site_state.phase1.bak.json"
TW_BASELINE_PATH = BASE_DIR / "tw_baseline.json"
TW_GAP_CACHE_PATH = BASE_DIR / "tw_gap_cache.json"

STATUS_ICON = {
    "UNLISTED_PRIORITY": "🔴",
    "LISTED_NEW_ACTION": "🟡",
    "GROUP_OR_NO_CAS": "⚪",
}


def ensure_phase1_backups(dry_run: bool = False) -> list[str]:
    """在任何回補寫入前，自動將原始 Phase 1 資料檔備份為 *.phase1.bak.json（僅建立一次，絕不覆蓋）。"""
    created: list[str] = []
    pairs = [
        (DOCS_DATA_PATH, DOCS_DATA_BAK_PATH),
        (SITE_STATE_PATH, SITE_STATE_BAK_PATH),
    ]
    for src, dst in pairs:
        if not src.exists():
            continue
        if dst.exists():
            print(f"[備份保護] 已存在 Phase 1 備份檔：{dst.relative_to(BASE_DIR)}（保留原始快照）", flush=True)
            continue
        if dry_run:
            print(f"[Dry-Run] 正式執行時將建立備份：{src.relative_to(BASE_DIR)} -> {dst.relative_to(BASE_DIR)}", flush=True)
        else:
            shutil.copy2(src, dst)
            created.append(str(dst.relative_to(BASE_DIR)))
            print(f"[備份完成] 已建立 Phase 1 原始備份：{dst.relative_to(BASE_DIR)}", flush=True)
    return created


def load_archived_records() -> list[dict]:
    """優先讀取 docs/dashboard_data.json 內之 92 筆標準化歸檔紀錄（與前端 100% 對應）。"""
    src_path = DOCS_DATA_PATH if DOCS_DATA_PATH.exists() else DOCS_DATA_BAK_PATH
    if not src_path.exists():
        raise FileNotFoundError(f"找不到歸檔資料檔：{DOCS_DATA_PATH}，請先確認第一階段建置資料存在。")
    data = json.loads(src_path.read_text(encoding="utf-8"))
    records = data.get("records") if isinstance(data, dict) else None
    if not isinstance(records, list):
        raise ValueError(f"{src_path} 缺少有效的 records 陣列。")
    return records


def is_record_complete(cached_entry: dict | None) -> bool:
    """檢查快取條目是否已完成 Layer 1 及（若為黃燈）Layer 2 處理。"""
    if not isinstance(cached_entry, dict):
        return False
    gap = cached_entry.get("tw_gap_assessment")
    if not isinstance(gap, dict) or gap.get("status") not in STATUS_ICON:
        return False
    if gap.get("status") == "LISTED_NEW_ACTION":
        if not isinstance(cached_entry.get("use_gap_diff"), dict):
            return False
    return True


def sync_cache_to_site_state(state_path: Path, cache: dict, records: list[dict]) -> int:
    """將已完成之 Phase 2 回補結果同步寫入 site_state.json（不覆蓋既有爬蟲欄位）。"""
    if not state_path.exists():
        return 0
    state = json.loads(state_path.read_text(encoding="utf-8"))
    if not isinstance(state, dict):
        return 0
    cache_records = cache.get("records") or {}
    synced = 0
    for rec in records:
        url = str(rec.get("url") or "").strip()
        if not url:
            continue
        rec_key = crawler.make_record_gap_key(
            url,
            str(rec.get("page_updated") or ""),
            str(rec.get("title") or ""),
        )
        entry = cache_records.get(rec_key)
        if not isinstance(entry, dict):
            continue
        st_info = state.get(url)
        if not isinstance(st_info, dict):
            st_info = {"url": url, "source": rec.get("source", "")}
            state[url] = st_info
        st_info["phase2_gap"] = entry
        by_key = st_info.get("phase2_gap_by_key")
        if not isinstance(by_key, dict):
            by_key = {}
            st_info["phase2_gap_by_key"] = by_key
        by_key[rec_key] = entry
        synced += 1

    tmp = state_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(state_path)
    return synced


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(
        description="第二階段既有 92 筆法規動態安全回補腳本（臺灣《毒管法》國內落差評估雷達）"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="試跑模式：呼叫比對引擎並印出結果，但不寫入 tw_gap_cache.json 與 site_state.json",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="本次最多處理筆數（0 代表全量處理所有尚未回補之紀錄；建議先用 --limit 5 驗證）",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="強制重跑已快取之紀錄（預設會跳過已完成者以支援斷點續跑）",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=1.2,
        help="每次 Gemini API 呼叫間隔秒數（預設 1.2 秒）",
    )
    args = parser.parse_args()

    tw_baseline = crawler.load_tw_baseline(TW_BASELINE_PATH)
    if not tw_baseline or not tw_baseline.get("substances"):
        raise SystemExit(f"[錯誤] 找不到有效的靜態基準庫：{TW_BASELINE_PATH}")

    meta_stats = (tw_baseline.get("metadata") or {}).get("stats") or {}
    print(
        f"=== 第二階段《毒管法》國內落差回補作業 ===\n"
        f"基準庫版本：{(tw_baseline.get('metadata') or {}).get('schema_version', 'unknown')}｜"
        f"列管物質 {meta_stats.get('total_substances', len(tw_baseline.get('substances', [])))} 筆｜"
        f"唯一 CAS {meta_stats.get('total_unique_cas_indexed', len(tw_baseline.get('cas_index', {})))} 組",
        flush=True,
    )

    # 1. 強制先備份 Phase 1 原始資料檔
    ensure_phase1_backups(dry_run=args.dry_run)

    # 2. 載入既有 92 筆歸檔紀錄、site_state 原文快取、與斷點快取
    records = load_archived_records()
    site_state = json.loads(SITE_STATE_PATH.read_text(encoding="utf-8")) if SITE_STATE_PATH.exists() else {}
    cache = crawler.load_tw_gap_cache(TW_GAP_CACHE_PATH)
    cache_records: dict = cache.setdefault("records", {})

    load_dotenv(BASE_DIR / ".env", override=False)
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key or "請貼上" in api_key or "貼這裡" in api_key:
        raise SystemExit("[錯誤] 未偵測到有效的 GEMINI_API_KEY，無法執行第二階段回補。")

    client = genai.Client(api_key=api_key, http_options=dict(api_version="v1beta"))

    pending: list[tuple[int, dict, str]] = []
    skipped_cached = 0
    for idx, rec in enumerate(records, start=1):
        rec_key = crawler.make_record_gap_key(
            str(rec.get("url") or ""),
            str(rec.get("page_updated") or ""),
            str(rec.get("title") or ""),
        )
        if not args.force and is_record_complete(cache_records.get(rec_key)):
            skipped_cached += 1
            continue
        pending.append((idx, rec, rec_key))

    if args.limit and args.limit > 0:
        targets = pending[: args.limit]
    else:
        targets = pending

    print(
        f"歸檔總筆數：{len(records)} 筆｜已快取跳過：{skipped_cached} 筆｜"
        f"待處理：{len(pending)} 筆｜本次執行：{len(targets)} 筆"
        f"{'（DRY-RUN 試跑）' if args.dry_run else ''}\n",
        flush=True,
    )

    run_counts: Counter = Counter()
    l2_calls = 0
    errors: list[tuple[int, str, str]] = []

    for run_i, (orig_idx, rec, rec_key) in enumerate(targets, start=1):
        url = str(rec.get("url") or "").strip()
        title = str(rec.get("title") or "").strip()
        source = str(rec.get("source") or "").strip()
        st_info = site_state.get(url) if isinstance(site_state.get(url), dict) else {}
        cached_text = str(st_info.get("cached_text") or "")

        rec_context = {
            "source": source,
            "title": title,
            "url": url,
            "page_updated": rec.get("page_updated", ""),
            "effective_date": rec.get("effective_date", ""),
            "summary": rec.get("summary", ""),
            "cached_text": cached_text,
        }

        if run_i > 1 and args.delay > 0:
            time.sleep(args.delay)

        print(f"[{run_i}/{len(targets)}] (#{orig_idx}) [{source}] {title[:72]}", flush=True)
        try:
            existing = cache_records.get(rec_key) if (not args.force and isinstance(cache_records.get(rec_key), dict)) else None
            # 若已有 Layer 1 結果僅缺 Layer 2，直接延用 Layer 1 以節省 API 額度
            if existing and isinstance(existing.get("tw_gap_assessment"), dict):
                phase2_fields = {
                    "mentioned_cas": existing.get("mentioned_cas") or [],
                    "chemical_group": existing.get("chemical_group") or [],
                    "intl_restricted_uses": existing.get("intl_restricted_uses") or [],
                    "intl_use_tags": existing.get("intl_use_tags") or [],
                    "intl_limits": existing.get("intl_limits"),
                }
            else:
                phase2_fields = crawler.extract_phase2_fields_with_gemini(client, rec_context, tw_baseline)

            # 第一層確定性國內落差比對
            tw_gap = crawler.evaluate_tw_gap(phase2_fields, tw_baseline)
            status = tw_gap["status"]
            icon = STATUS_ICON.get(status, "⚪")
            run_counts[status] += 1

            # 第二層：僅針對 🟡 LISTED_NEW_ACTION 執行雙語條文語意對照
            use_gap_diff = None
            if status == "LISTED_NEW_ACTION":
                if args.delay > 0:
                    time.sleep(args.delay)
                l2_calls += 1
                use_gap_diff = crawler.analyze_use_gap_diff_with_gemini(
                    client,
                    rec_context,
                    phase2_fields,
                    tw_gap,
                    tw_baseline,
                )

            payload = {
                **phase2_fields,
                "tw_gap_assessment": tw_gap,
                "use_gap_diff": use_gap_diff,
                "assessed_at": crawler.now_taipei().isoformat(timespec="seconds"),
            }

            im_agencies = sorted({a["agency"] for a in (tw_gap.get("inter_ministerial_alerts") or [])})
            print(
                f"    -> {icon} {status}（{tw_gap['status_label']}）\n"
                f"       CAS: {phase2_fields['mentioned_cas']} | 家族: {phase2_fields['chemical_group']} | 用途代碼: {phase2_fields['intl_use_tags']}\n"
                f"       國際限值: {phase2_fields['intl_limits']} | 命中國內: {tw_gap['tw_matched_ids']}\n"
                f"       跨部會提醒: {im_agencies or ['（無特定代碼）']}",
                flush=True,
            )
            if status == "GROUP_OR_NO_CAS" and tw_gap.get("group_tw_coverage"):
                cov_str = "；".join(
                    f"{g['group']}（國內現行 {g['total_count']} 筆）"
                    for g in tw_gap["group_tw_coverage"]
                )
                print(f"       同家族國內涵蓋：{cov_str}", flush=True)
            if use_gap_diff:
                gaps = use_gap_diff.get("suspected_gaps") or []
                gap_brief = "；".join(
                    f"{g.get('tw_id')}:{g.get('gap_type')}" for g in gaps[:3]
                )
                print(
                    f"       [Layer 2] 疑似落差({len(gaps)}): {gap_brief}\n"
                    f"                 限值備註: {use_gap_diff.get('conc_gap_note', '')[:90]}\n"
                    f"                 政策覆核: {use_gap_diff.get('policy_review_note', '')[:100]}",
                    flush=True,
                )

            if not args.dry_run:
                cache_records[rec_key] = payload
                crawler.save_tw_gap_cache(TW_GAP_CACHE_PATH, cache)
        except Exception as exc:
            errors.append((orig_idx, title[:60], f"{type(exc).__name__}: {exc}"))
            print(f"    [失敗] #{orig_idx} 回補異常：{exc}", flush=True)

    # 同步寫回 site_state.json
    if not args.dry_run and targets:
        synced_cnt = sync_cache_to_site_state(SITE_STATE_PATH, cache, records)
        print(f"\n[同步完成] 已將 {synced_cnt} 筆第二階段落差資料寫入 {SITE_STATE_PATH.name} 與 {TW_GAP_CACHE_PATH.name}", flush=True)

    # 統計總結（本次＋累計快取）
    cum_counts: Counter = Counter()
    for rec in records:
        rk = crawler.make_record_gap_key(
            str(rec.get("url") or ""),
            str(rec.get("page_updated") or ""),
            str(rec.get("title") or ""),
        )
        entry = cache_records.get(rk)
        if isinstance(entry, dict) and isinstance(entry.get("tw_gap_assessment"), dict):
            cum_counts[entry["tw_gap_assessment"].get("status", "UNKNOWN")] += 1

    print("\n================ 第二階段回補統計總結 ================", flush=True)
    print(f"本次處理：{len(targets)} 筆（成功 {len(targets) - len(errors)}、失敗 {len(errors)}、Layer 2 呼叫 {l2_calls} 次）", flush=True)
    print(
        f"  本次分布：🔴 UNLISTED_PRIORITY = {run_counts['UNLISTED_PRIORITY']} 筆"
        f" ｜ 🟡 LISTED_NEW_ACTION = {run_counts['LISTED_NEW_ACTION']} 筆"
        f" ｜ ⚪ GROUP_OR_NO_CAS = {run_counts['GROUP_OR_NO_CAS']} 筆",
        flush=True,
    )
    if not args.dry_run:
        total_done = sum(cum_counts.values())
        print(
            f"  累計進度（{total_done}/{len(records)} 筆）："
            f"🔴 {cum_counts['UNLISTED_PRIORITY']} ｜ 🟡 {cum_counts['LISTED_NEW_ACTION']} ｜ ⚪ {cum_counts['GROUP_OR_NO_CAS']}",
            flush=True,
        )
    if errors:
        print("  失敗清單：", flush=True)
        for e_idx, e_title, e_msg in errors:
            print(f"    - #{e_idx} {e_title}: {e_msg}", flush=True)
    print("======================================================", flush=True)


if __name__ == "__main__":
    main()
