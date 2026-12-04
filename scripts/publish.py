#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""一键发布：把站点同步到 GitHub Pages（2026-12-04 起为唯一线上主站）。

流程：重建 deploy/ → 生成 docs/ → git add/commit/push，全部由 sync_github.py 完成。
Netlify 站点与令牌已于 2026-12-04 确认失效（站点 404、API 401），本脚本不再走 Netlify。

用法：
  python scripts/publish.py
"""
import os
import subprocess
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
SITE_URL = "https://beizhinanju1.github.io/jlu-notices/"


def main():
    print(">>> 发布到 GitHub Pages（%s）" % SITE_URL, flush=True)
    r = subprocess.run([PY, os.path.join(BASE, "scripts", "sync_github.py")], cwd=BASE)
    if r.returncode != 0:
        print("发布失败：sync_github.py 退出码 %d" % r.returncode, file=sys.stderr)
        return r.returncode
    print("发布流程完成：", SITE_URL, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
