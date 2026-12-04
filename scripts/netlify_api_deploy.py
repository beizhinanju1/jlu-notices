#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""【已停用 2026-12-04】通过 Netlify REST API 把 deploy/ 覆盖部署到 jlu-notices.netlify.app。

站点已 404、令牌 401，本脚本仅作历史保留，不要运行。
当前唯一发布通道是 GitHub Pages，用 `python scripts/publish.py`（内部走 sync_github.py）。

不依赖 netlify-cli / npm，只用 Python 标准库。

用法：
  python scripts/netlify_api_deploy.py <TOKEN>

TOKEN 是 Netlify Personal Access Token。为不落盘，脚本从命令行参数或
环境变量 NETLIFY_TOKEN 读取，不写入任何文件。
"""
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEPLOY_DIR = os.path.join(BASE, "deploy")
SITE = "jlu-notices.netlify.app"
API = "https://api.netlify.com/api/v1"


def sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def collect_files():
    files = {}
    for root, _, names in os.walk(DEPLOY_DIR):
        for name in names:
            full = os.path.join(root, name)
            rel = os.path.relpath(full, DEPLOY_DIR).replace(os.sep, "/")
            files["/" + rel] = (full, sha1(full))
    return files


def request(method, url, token, body=None, content_type=None, raw=None):
    data = None
    headers = {"Authorization": "Bearer " + token}
    if raw is not None:
        data = raw
        headers["Content-Type"] = content_type or "application/octet-stream"
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            text = r.read().decode("utf-8", "replace")
            return r.status, json.loads(text) if text else None
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        raise RuntimeError("HTTP %s %s -> %s\n%s" % (method, url, e.code, detail[:600]))


def load_token():
    """优先级：命令行参数 > 环境变量 > .secrets/netlify_token.txt。"""
    if len(sys.argv) > 1 and sys.argv[1].strip():
        return sys.argv[1].strip()
    env = os.environ.get("NETLIFY_TOKEN", "").strip()
    if env:
        return env
    secret = os.path.join(BASE, ".secrets", "netlify_token.txt")
    if os.path.exists(secret):
        with open(secret, encoding="utf-8") as f:
            return f.read().strip()
    return ""


def main():
    token = load_token()
    if not token:
        print("缺少 TOKEN：请把它写入 .secrets/netlify_token.txt，或用参数/环境变量传入。")
        sys.exit(2)
    if not os.path.isdir(DEPLOY_DIR):
        print("找不到 deploy 目录：", DEPLOY_DIR)
        sys.exit(2)

    files = collect_files()
    digest_map = {sha: path for path, (_, sha) in files.items()}
    print("待部署文件数：%d" % len(files))

    # 1) 创建 deploy（提交所有文件的 SHA1）
    payload = {"files": {path: sha for path, (_, sha) in files.items()}}
    print("创建 deploy ...")
    _, deploy = request("POST", "%s/sites/%s/deploys" % (API, SITE), token, body=payload)
    deploy_id = deploy["id"]
    required = set(deploy.get("required", []))
    print("deploy id：%s，需要上传 %d 个文件" % (deploy_id, len(required)))

    # 2) 上传 Netlify 尚缺的文件
    for i, sha in enumerate(sorted(required), 1):
        path = digest_map.get(sha)
        if not path:
            print("  跳过未知 SHA：", sha)
            continue
        full = files[path][0]
        url_path = path.lstrip("/")
        url = "%s/deploys/%s/files/%s" % (API, deploy_id, urllib.parse.quote(url_path))
        with open(full, "rb") as f:
            raw = f.read()
        request("PUT", url, token, content_type="application/octet-stream", raw=raw)
        if i % 10 == 0 or i == len(required):
            print("  已上传 %d/%d" % (i, len(required)))

    # 3) 轮询到 ready
    print("等待 Netlify 处理并上线 ...")
    for _ in range(90):
        _, st = request("GET", "%s/deploys/%s" % (API, deploy_id), token)
        state = st.get("state")
        if state == "ready":
            print("部署完成：https://%s" % SITE)
            print("permalink:", st.get("permalink", ""))
            return
        if state in ("error", "canceled"):
            print("部署失败，state =", state)
            sys.exit(1)
        time.sleep(2)
    print("超时：deploy 未在预期时间内 ready，请到 Netlify 后台查看 deploy", deploy_id)
    sys.exit(1)


if __name__ == "__main__":
    main()
