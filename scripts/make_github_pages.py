#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""准备 GitHub Pages 镜像站的 docs/ 目录（从 deploy/ 同步，元信息改成 Pages 地址）。

用法：
  python scripts/make_github_pages.py https://<用户名>.github.io/<仓库名>/

生成的 docs/ 会被 GitHub Pages 识别并发布（仓库 Settings → Pages → Deploy from a branch → main /docs）。
不改动 deploy/（Netlify 仍用它）。
"""
import argparse
import os
import re
import shutil

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(BASE, "deploy")
DST = os.path.join(BASE, "docs")


def patch_meta(path, site_url):
    url = site_url.rstrip("/") + "/"
    with open(path, encoding="utf-8") as f:
        t = f.read()
    pairs = [
        (r'<link rel="canonical" href="[^"]*"\s*/>',
         '<link rel="canonical" href="%s" />' % url),
        (r'<meta property="og:url" content="[^"]*"\s*/>',
         '<meta property="og:url" content="%s" />' % url),
        (r'<meta property="og:image" content="[^"]*"\s*/>',
         '<meta property="og:image" content="%sassets/og-cover.png" />' % url),
        (r'<meta name="twitter:image" content="[^"]*"\s*/>',
         '<meta name="twitter:image" content="%sassets/og-cover.png" />' % url),
    ]
    for pat, new in pairs:
        t, n = re.subn(pat, new, t, count=1, flags=re.I)
        if n == 0:
            print("  警告：未找到待替换的元信息：", pat[:40])
    with open(path, "w", encoding="utf-8") as f:
        f.write(t)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("site_url", help="GitHub Pages 地址，如 https://beizhi.github.io/jlu-notices/")
    args = ap.parse_args()

    if not os.path.isdir(SRC):
        print("找不到 deploy/，请先运行 python scripts/make_deploy.py")
        raise SystemExit(2)

    # 原地覆盖写入，不整目录删除：避免触发批量删除保护，可安全重复执行。
    os.makedirs(DST, exist_ok=True)
    shutil.copytree(SRC, DST, dirs_exist_ok=True)

    patch_meta(os.path.join(DST, "index.html"), args.site_url)
    # GitHub Pages 用 Jekyll，带下划线前缀的目录会被忽略；放个空文件禁用
    open(os.path.join(DST, ".nojekyll"), "w").close()

    total = 0
    cnt = 0
    for root, _, files in os.walk(DST):
        for f in files:
            total += os.path.getsize(os.path.join(root, f))
            cnt += 1
    print("docs/ 已生成：%d 个文件，%.2f MB" % (cnt, total / 1024 / 1024))
    print("社交元信息指向：%s" % args.site_url.rstrip("/") + "/")
    print("下一步：git add docs/ && git commit && git push，然后在仓库 Settings → Pages 选 main /docs。")


if __name__ == "__main__":
    main()
