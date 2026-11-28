#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
回填历史 raw 中缺失的附件信息。

背景：OA 详情页的附件不是普通 <a href>，而是
  <span id="文件名" title="附件：..." onclick="downloadthis(this)">
需要 POST BASEEncoderAjax.jsp 换出编码后再拼下载地址。旧版 collect.py 只扫 <a href>，
导致 851 条通知里附件全部为空。collect.py 已修正，本脚本用于补齐历史 raw。

用法：
  python scripts/backfill_attachments.py            # 回填所有「正文提到附件但 attachments 为空」的条目
  python scripts/backfill_attachments.py --all      # 不判断正文，逐条进详情页检查（慢）
"""
import argparse
import glob
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import collect  # noqa: E402

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW_DIR = os.path.join(BASE_DIR, "raw")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="不按正文关键词过滤，检查全部条目")
    ap.add_argument("--workers", type=int, default=3)
    args = ap.parse_args()

    files = sorted(glob.glob(os.path.join(RAW_DIR, "*.json")))
    payloads, targets = {}, []
    for path in files:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:  # noqa: BLE001
            continue
        payloads[path] = data
        for item in data.get("items", []):
            if item.get("attachments"):
                continue
            body = item.get("body_text", "")
            if args.all or ("附件" in body or "附表" in body):
                targets.append((path, item))

    print("待检查条目：%d" % len(targets))
    changed = {}
    found = 0
    errors = 0
    done = 0

    def work(item):
        try:
            detail = collect.parse_detail(collect.http_get(item["url"]))
            return item, detail.get("attachments") or []
        except Exception as e:  # noqa: BLE001
            return item, e

    ex = ThreadPoolExecutor(max_workers=max(1, args.workers))
    futures = {ex.submit(work, it): (path, it) for path, it in targets}
    for fut in as_completed(futures):
        path, item = futures[fut]
        done += 1
        try:
            _, atts = fut.result()
            if isinstance(atts, Exception):
                errors += 1
                if errors <= 5:
                    print("  ! %s: %s" % (item["id"], atts))
            elif atts:
                item["attachments"] = atts
                changed[path] = True
                found += 1
        except Exception as e:  # noqa: BLE001
            errors += 1
            print("  ! %s: %s" % (item["id"], e))
        if done % 25 == 0 or done == len(targets):
            print("  进度 %d/%d，已找到附件 %d 条" % (done, len(targets), found))
        time.sleep(0.12)
    ex.shutdown(wait=True)

    for path in changed:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payloads[path], f, ensure_ascii=False, indent=2)
    print("完成：%d 条通知补上附件，写入 %d 个 raw 文件，失败 %d" % (found, len(changed), errors))


if __name__ == "__main__":
    main()
