#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""补更：检测最近 N 天缺数据的日期，翻页补采并按 id 合并，导出待判定正文。

设计：
- 采集（机械活）由本脚本完成：翻页 → 按 list_date 取目标日 → 详情页校验 → 合并进 raw。
- 判定（要读正文的活）仍由 agent 完成：脚本把待判定日期的正文导出到
  scripts/_catchup_bodies.txt，agent 逐条读后写 summaries/<date>.json。

用法：
  python scripts/catchup.py            # 默认补最近 7 天
  python scripts/catchup.py --days 10  # 补最近 10 天

输出：stdout 打印需要 agent 判定并写 summaries 的日期清单（CATCHUP_TODO 行）。
"""
import argparse
import datetime as dt
import json
import os
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "scripts"))
from collect import (fetch_list, parse_detail, http_get, heuristic_score,  # noqa: E402
                     extract_deadline_sentences)

RAW = os.path.join(BASE, "raw")
SUM = os.path.join(BASE, "summaries")
SCRIPTS = os.path.join(BASE, "scripts")
SOURCE = ("https://oa.jlu.edu.cn/defaultroot/PortalInformation!jldxList.action"
          "?channelId=179577")


def load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def detect_missing(days):
    """返回两类日期：缺 raw 的、缺 summaries 的（后者需 raw 已存在）。"""
    today = dt.date.today()
    dates = [(today - dt.timedelta(days=i)).isoformat() for i in range(days)][::-1]
    missing_raw, missing_sum = [], []
    for d in dates:
        rp = os.path.join(RAW, d + ".json")
        sp = os.path.join(SUM, d + ".json")
        raw = load_json(rp, None)
        if raw is None:
            missing_raw.append(d)
            missing_sum.append(d)  # raw 都没有，summaries 自然也要写
        else:
            s = load_json(sp, None)
            if s is None:
                missing_sum.append(d)
    # 已有 summaries 的日期不重复处理（除非 raw 缺）
    missing_sum = [d for d in missing_sum if d in missing_raw or
                   not os.path.exists(os.path.join(SUM, d + ".json"))]
    return missing_raw, missing_sum, dates


def build_item(it, d, tstr):
    pub = d["published_at"] or (tstr + " " + (it.get("list_time") or "00:00"))
    if not pub.startswith(tstr):
        return None
    score, cats, hints = heuristic_score(it["title"], d["unit"] or it.get("unit", ""), d["body_text"])
    return {
        "id": it["id"], "title": d["title"] or it["title"],
        "unit": d["unit"] or it.get("unit", ""), "pinned": it.get("pinned", False),
        "published_at": pub, "url": it["url"],
        "list_date_text": it.get("list_date_text", ""),
        "relevance_score": score, "suggested_categories": cats, "hints": hints,
        "deadline_clues": extract_deadline_sentences(d["body_text"]),
        "body_text": d["body_text"], "attachments": d["attachments"],
    }


def backfill_raw(tstr, rows):
    """翻页结果里取该日通知，按 id 合并进现有 raw（不覆盖已有条目）。"""
    rp = os.path.join(RAW, tstr + ".json")
    existing = load_json(rp, {"date": tstr, "items": []})
    items = existing.get("items", [])
    have = {i["id"] for i in items}
    cand = [r for r in rows if r["list_date"] == tstr]
    added = 0
    for it in cand:
        if it["id"] in have:
            continue
        try:
            d = parse_detail(http_get(it["url"]))
        except Exception as e:
            print("  ! 详情失败 %s: %s" % (it["id"], e), file=sys.stderr)
            continue
        item = build_item(it, d, tstr)
        if item:
            items.append(item)
            have.add(item["id"])
            added += 1
        time.sleep(0.2)
    items.sort(key=lambda x: x.get("published_at", ""))
    payload = {
        "date": tstr,
        "collected_at": dt.datetime.now().isoformat(timespec="seconds"),
        "source_url": SOURCE,
        "total_today": len(items),
        "likely_relevant": sum(1 for i in items if i.get("relevance_score", 0) > 0),
        "backfilled": added > 0 or existing.get("backfilled", False),
        "items": items,
    }
    with open(rp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return added, len(items)


def export_bodies(dates):
    """把待判定日期的正文导出，供 agent 逐条阅读。"""
    out = os.path.join(SCRIPTS, "_catchup_bodies.txt")
    with open(out, "w", encoding="utf-8") as f:
        for d in dates:
            raw = load_json(os.path.join(RAW, d + ".json"), {"items": []})
            items = raw.get("items", [])
            f.write("\n\n########## %s （%d 条） ##########\n" % (d, len(items)))
            for i, it in enumerate(items, 1):
                f.write("\n--- [%d] id=%s | %s | %s ---\n" % (
                    i, it.get("id", ""), it.get("published_at", ""), it.get("title", "")))
                f.write("单位：%s\n" % it.get("unit", ""))
                f.write((it.get("body_text") or "")[:6000])
                f.write("\n")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7, help="回看天数（默认 7）")
    args = ap.parse_args()

    missing_raw, missing_sum, dates = detect_missing(args.days)
    print("回看最近 %d 天：%s ~ %s" % (args.days, dates[0], dates[-1]))
    print("缺 raw：%s" % (missing_raw or "无"))
    print("缺 summaries：%s" % (missing_sum or "无"))

    if not missing_raw and not missing_sum:
        print("CATCHUP_TODO: NONE")
        return

    print("抓取列表（翻页 12 页）...", file=sys.stderr)
    rows = fetch_list(dt.date.today(), all_pages=True)
    print("列表共 %d 条" % len(rows), file=sys.stderr)

    for d in missing_raw:
        try:
            added, total = backfill_raw(d, rows)
            print("  补采 %s：新增 %d 条，现有 %d 条" % (d, added, total))
        except Exception as e:
            print("  ! %s 补采失败：%s" % (d, e), file=sys.stderr)

    out = export_bodies(missing_sum)
    print("正文已导出：%s" % out)
    print("CATCHUP_TODO: " + ",".join(missing_sum))
    print("请逐条阅读上述日期的正文，为每天写 summaries/<date>.json，再重建站点并发布。")


if __name__ == "__main__":
    main()
