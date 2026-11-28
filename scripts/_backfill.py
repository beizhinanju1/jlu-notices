# -*- coding: utf-8 -*-
"""临时脚本：按 startPage 翻页补采指定日期，逐条进详情页按 published_at 校验后写 raw/<date>.json。
用法: python scripts/_backfill.py 2026-10-28 2026-10-29"""
import os, sys, json, time, datetime as dt

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "scripts"))
from collect import fetch_list, parse_detail, http_get, heuristic_score, extract_deadline_sentences  # noqa

today = dt.date.today()
targets = sys.argv[1:] or ["2026-10-29", "2026-10-30"]

print("抓取列表(翻页) ...", file=sys.stderr)
rows = fetch_list(today, all_pages=True)
print("列表共 %d 条" % len(rows), file=sys.stderr)

for tstr in targets:
    cand = [r for r in rows if r["list_date"] == tstr]
    print("\n=== %s 候选 %d 条 ===" % (tstr, len(cand)))
    items = []
    for n, it in enumerate(cand, 1):
        try:
            d = parse_detail(http_get(it["url"]))
        except Exception as e:
            print("  ! 详情失败 %s: %s" % (it["id"], e), file=sys.stderr)
            continue
        pub = d["published_at"] or (it["list_date"] + " " + (it["list_time"] or "00:00"))
        if not pub.startswith(tstr):
            print("  - 跳过(发布时间 %s): %s" % (pub, it["title"][:30]))
            continue
        score, cats, hints = heuristic_score(it["title"], d["unit"] or it["unit"], d["body_text"])
        items.append({
            "id": it["id"], "title": d["title"] or it["title"],
            "unit": d["unit"] or it["unit"], "pinned": it["pinned"],
            "published_at": pub, "url": it["url"],
            "list_date_text": it["list_date_text"],
            "relevance_score": score, "suggested_categories": cats, "hints": hints,
            "deadline_clues": extract_deadline_sentences(d["body_text"]),
            "body_text": d["body_text"], "attachments": d["attachments"],
        })
        print("  %2d/%d [%s] %s" % (n, len(cand), ("%+d" % score).center(4), (d["title"] or it["title"])[:40]))
        time.sleep(0.2)
    items.sort(key=lambda x: x["published_at"])
    payload = {
        "date": tstr,
        "collected_at": dt.datetime.now().isoformat(timespec="seconds"),
        "source_url": "https://oa.jlu.edu.cn/defaultroot/PortalInformation!jldxList.action?channelId=179577",
        "total_today": len(items),
        "likely_relevant": sum(1 for i in items if i["relevance_score"] > 0),
        "backfilled": True,
        "items": items,
    }
    p = os.path.join(BASE, "raw", tstr + ".json")
    json.dump(payload, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("  -> 写入 %s （%d 条，其中启发式相关 %d）" % (p, len(items), payload["likely_relevant"]))
