#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把当前站点同步到 GitHub Pages（2026-12-04 起为唯一线上主站）。

流程：用真实 Pages 地址重建 docs/ → git add → 有变动才 commit → push。
依赖本机已缓存 GitHub 凭据（首次 push 成功后即缓存）。

注意：Pages 已是唯一发布通道，任一环节失败都会返回非零退出码，
避免定时任务把「没推上去」误报成成功。

用法：
  python scripts/sync_github.py
"""
import datetime as dt
import os
import subprocess
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
SITE_URL = "https://beizhinanju1.github.io/jlu-notices/"

# Git 解释器选择：
# WorkBuddy 自带的 PortableGit 里 credential.helper=helper-selector，取不到缓存的 GitHub 凭据，
# 且 schannel 吊销检查在本机会报 CRYPT_E_NO_REVOCATION_CHECK。系统装的 Git（带 GCM）
# 才有可用凭据，所以优先用它。
GIT_CANDIDATES = [
    r"D:\Program Files\Git\cmd\git.exe",
    r"C:\Program Files\Git\cmd\git.exe",
]
GIT = next((p for p in GIT_CANDIDATES if os.path.exists(p)), "git")


def git(*args):
    cmd = [GIT]
    if GIT != "git":
        # 本机 schannel 无法完成证书吊销检查，仅对本地这条命令关闭
        cmd += ["-c", "http.schannelCheckRevoke=false"]
    cmd += list(args)
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    r = subprocess.run(cmd, cwd=BASE, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env)
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


def main():
    # 0) 先重建 deploy/：docs/ 是从 deploy/ 复制来的，不重建就会一直用上一次的旧包，
    #    新增日期的分片永远进不了 docs（11-29 的 404 就是这么来的）。
    print(">>> 重建 deploy/ 发布包", flush=True)
    r = subprocess.run([PY, os.path.join(BASE, "scripts", "make_deploy.py"),
                        "--site-url", SITE_URL], cwd=BASE)
    if r.returncode != 0:
        print("重建 deploy/ 失败，发布中止。", file=sys.stderr)
        return 1

    # 1) 用真实 Pages 地址重建 docs/（元信息写对）
    print(">>> 生成 docs/（Pages 地址 %s）" % SITE_URL, flush=True)
    r = subprocess.run([PY, os.path.join(BASE, "scripts", "make_github_pages.py"), SITE_URL],
                       cwd=BASE)
    if r.returncode != 0:
        print("生成 docs/ 失败，发布中止。", file=sys.stderr)
        return 1

    # 2) 暂存变动
    code, out, err = git("add", "-A")
    if code != 0:
        print("git add 失败：", err, file=sys.stderr)
        return 1

    # 3) 有无变动？没有就跳过提交
    code, out, err = git("diff", "--cached", "--quiet")
    if code == 0:
        print("GitHub 镜像已是最新，无需提交。")
        return 0

    # 4) 提交
    day = dt.date.today().isoformat()
    code, out, err = git("commit", "-m", "自动更新站点 %s" % day)
    if code != 0:
        print("git commit 失败：", err, file=sys.stderr)
        return 1

    # 5) 推送
    code, out, err = git("push", "origin", "main")
    if code != 0:
        print("git push 失败（可能是凭据过期或网络问题）：", err, file=sys.stderr)
        print("本地提交已生成，请手动在该目录执行：git push origin main", file=sys.stderr)
        return 1

    print("GitHub 镜像已同步：%s" % SITE_URL, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
