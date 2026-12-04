#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""整理 GitHub Pages / 任意静态托管用的发布包。

只复制线上真正会加载的文件，不包含 raw/、summaries/、scripts/、serve.py
以及 data 下给程序消费的大 JSON（notices.json 等）。

用法：
  python scripts/make_deploy.py
  python scripts/make_deploy.py --site-url https://beizhinanju1.github.io/jlu-notices/

传 --site-url 时会自动把 deploy/index.html 里的 canonical / og:url /
og:image / twitter:image 改成线上绝对地址，便于微信、QQ 抓取封面。
每次数据更新（build_site.py 跑完）后重新执行一次即可。
"""
import argparse
import os
import shutil

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEPLOY_DIR = os.path.join(BASE_DIR, "deploy")

DATA_FILES = ["index.js", "search_index.js"]
DATA_DAYS = "days"


def pretty_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            total += os.path.getsize(os.path.join(root, f))
    return total / 1024.0 / 1024.0


def patch_meta(path, site_url):
    if not site_url:
        return
    url = site_url.rstrip("/") + "/"
    with open(path, encoding="utf-8") as f:
        t = f.read()
    pairs = [
        ('<link rel="canonical" href="./index.html" />',
         '<link rel="canonical" href="%s" />' % url),
        ('<meta property="og:url" content="./index.html" />',
         '<meta property="og:url" content="%s" />' % url),
        ('<meta property="og:image" content="assets/og-cover.png" />',
         '<meta property="og:image" content="%sassets/og-cover.png" />' % url),
        ('<meta name="twitter:image" content="assets/og-cover.png" />',
         '<meta name="twitter:image" content="%sassets/og-cover.png" />' % url),
    ]
    for old, new in pairs:
        if old not in t:
            print("  警告：未找到待替换的元信息：", old[:60])
        t = t.replace(old, new, 1)
    with open(path, "w", encoding="utf-8") as f:
        f.write(t)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site-url", default="", help="部署后的站点根地址，如 https://<用户名>.github.io/<仓库>/")
    args = ap.parse_args()

    # 原地覆盖写入，不整目录删除：站点文件只会增加不会减少，覆盖即可；
    # 也避免触发批量删除保护，且可重复执行。
    os.makedirs(DEPLOY_DIR, exist_ok=True)

    for name in ["index.html", "manifest.webmanifest"]:
        src = os.path.join(BASE_DIR, name)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(DEPLOY_DIR, name))
        else:
            print("  警告：缺少", name)

    src_assets = os.path.join(BASE_DIR, "assets")
    if os.path.isdir(src_assets):
        shutil.copytree(src_assets, os.path.join(DEPLOY_DIR, "assets"), dirs_exist_ok=True)

    dst_data = os.path.join(DEPLOY_DIR, "data")
    os.makedirs(dst_data, exist_ok=True)
    for name in DATA_FILES:
        src = os.path.join(BASE_DIR, "data", name)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(dst_data, name))
        else:
            print("  警告：缺少 data/" + name)
    src_days = os.path.join(BASE_DIR, "data", DATA_DAYS)
    if os.path.isdir(src_days):
        shutil.copytree(src_days, os.path.join(dst_data, DATA_DAYS), dirs_exist_ok=True)

    idx = os.path.join(DEPLOY_DIR, "index.html")
    if os.path.exists(idx):
        patch_meta(idx, args.site_url)

    print("发布包已生成：%s" % DEPLOY_DIR)
    print("  体积：%.2f MB" % pretty_size(DEPLOY_DIR))
    print("  包含：index.html、assets/、data/index.js、data/search_index.js、data/days/、manifest.webmanifest")
    if args.site_url:
        print("  社交元信息已指向：%s" % args.site_url.rstrip("/") + "/")
    else:
        print("  未传 --site-url，社交元信息仍为相对路径；拿到线上地址后重新运行一次。")


if __name__ == "__main__":
    main()
