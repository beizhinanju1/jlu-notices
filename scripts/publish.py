#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""一键发布：生成 deploy/ 发布包并通过 Netlify API 覆盖线上站点。

令牌从 .secrets/netlify_token.txt 读取（不会打印、不会写日志）。

用法：
  python scripts/publish.py
"""
import os
import subprocess
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
SITE_URL = "https://jlu-notices.netlify.app"


def run(args):
    print(">>>", " ".join(args), flush=True)
    r = subprocess.run(args, cwd=BASE)
    if r.returncode != 0:
        print("发布中止：上一步失败（退出码 %d）" % r.returncode, file=sys.stderr)
        sys.exit(r.returncode)


def main():
    # 1) 生成干净的 deploy/，并把社交元信息写成绝对地址
    run([PY, os.path.join(BASE, "scripts", "make_deploy.py"), "--site-url", SITE_URL])
    # 2) 通过 Netlify API 覆盖已有站点（令牌自动从 .secrets 读取）
    run([PY, os.path.join(BASE, "scripts", "netlify_api_deploy.py")])
    print("发布流程完成：", SITE_URL, flush=True)


if __name__ == "__main__":
    main()
