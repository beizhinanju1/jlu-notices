#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
吉大校内通知日报 · 本地服务

作用：
  1. 提供静态页面（index.html / assets / data）；
  2. 保存模型接口配置（密钥只落盘到 .secrets/model_config.json，不下发浏览器）；
  3. 提供「立即更新」接口：采集 OA → 调用模型整理 → 重建站点数据；
  4. 通过任务接口回报进度、日志与错误。

启动：
  python serve.py                 # http://127.0.0.1:8765
  python serve.py --port 9000
  python serve.py --open          # 启动后自动打开浏览器

安全：
  * 只监听回环地址 127.0.0.1，不对局域网开放；
  * 页面注入一次性随机 token，所有 /api 请求必须携带 X-JLU-Token，
    跨站页面既读不到 token 也过不了预检；
  * 密钥不会出现在任何接口响应、页面源码或日志中，只返回脱敏串（sk-…abcd）。
"""
import argparse
import datetime as dt
import json
import os
import re
import secrets
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.join(BASE_DIR, "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import pipeline  # noqa: E402
INDEX_PATH = os.path.join(BASE_DIR, "index.html")
DATA_JSON = os.path.join(BASE_DIR, "data", "notices.json")
TOKEN_PLACEHOLDER = "__JLU_SERVER_TOKEN__"

TOKEN = secrets.token_urlsafe(24)
JOB_LOCK = threading.Lock()
CURRENT = {"job": None}

# 模型接入总开关：北枳要求暂时关闭（安全审查中）。
# 关闭后：密钥配置 / 测试 / 清除、AI 整理全部拒绝；只保留「仅采集」模式与静态页面。
# 恢复时把这里改成 True 即可，其余代码无需改动。
MODEL_ENABLED = False

MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}


def now_str():
    return dt.datetime.now().isoformat(timespec="seconds")


class Job:
    def __init__(self, dates, mode, limit):
        self.id = secrets.token_hex(6)
        self.dates = dates
        self.mode = mode
        self.limit = limit
        self.status = "running"
        self.stage = "prepare"
        self.message = "准备开始…"
        self.done = 0
        self.total = 0
        self.logs = []
        self.result = None
        self.error = ""
        self.started_at = now_str()
        self.finished_at = ""
        self.cancel_flag = False
        self._lock = threading.Lock()

    # --- thread-safe helpers ---
    def log(self, msg):
        line = {"t": time.strftime("%H:%M:%S"), "msg": str(msg)[:500]}
        with self._lock:
            self.logs.append(line)
            if len(self.logs) > 300:
                self.logs = self.logs[-300:]

    def set(self, **kw):
        with self._lock:
            for k, v in kw.items():
                setattr(self, k, v)

    def bump(self, done, total):
        with self._lock:
            self.done = done
            self.total = total

    def cancel(self):
        with self._lock:
            self.cancel_flag = True
            self.status = "cancelling"

    def cancelled(self):
        with self._lock:
            return self.cancel_flag

    def snapshot(self):
        with self._lock:
            return {
                "id": self.id,
                "dates": self.dates,
                "mode": self.mode,
                "status": self.status,
                "stage": self.stage,
                "message": self.message,
                "done": self.done,
                "total": self.total,
                "logs": self.logs[-80:],
                "result": self.result,
                "error": self.error,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
            }


def run_job(job):
    def log(msg):
        job.log(msg)

    def stage(name, msg):
        job.set(stage=name, message=msg)
        job.log(msg)

    def progress(done, total):
        job.bump(done, total)

    try:
        cfg = pipeline.load_config()
        res = pipeline.refresh(
            job.dates, mode=job.mode, limit=job.limit, cfg=cfg,
            log=log, stage=stage, progress=progress, should_cancel=job.cancelled,
        )
        job.set(status="done", stage="done", message="更新完成", result=res, finished_at=now_str())
        job.log("更新完成：新增 %d 条，AI 整理 %d 条，失败 %d 条"
                % (res.get("new", 0), res.get("summarized", 0), res.get("failed", 0)))
    except pipeline.Cancelled:
        job.set(status="cancelled", message="已停止", finished_at=now_str())
        job.log("任务已被手动停止")
    except Exception as e:  # noqa: BLE001
        job.set(status="error", message="更新失败", error=str(e), finished_at=now_str())
        job.log("更新失败：%s" % e)
        traceback.print_exc()
    finally:
        with JOB_LOCK:
            pass


def data_overview():
    try:
        with open(DATA_JSON, encoding="utf-8") as f:
            d = json.load(f)
        days = d.get("days") or []
        return {
            "days": len(days),
            "total_notices": d.get("total_notices", 0),
            "latest_date": days[0]["date"] if days else "",
            "earliest_date": days[-1]["date"] if days else "",
            "generated_at": d.get("generated_at", ""),
        }
    except Exception:  # noqa: BLE001
        return {"days": 0, "total_notices": 0, "latest_date": "", "earliest_date": "", "generated_at": ""}


def summaries_overview(dates):
    """统计指定日期中「还没有精写/AI 概述」的条数，供界面提示工作量。"""
    out = {}
    for date_str in dates:
        raw_path = os.path.join(BASE_DIR, "raw", date_str + ".json")
        sum_path = os.path.join(BASE_DIR, "summaries", date_str + ".json")
        raw_total = 0
        if os.path.exists(raw_path):
            try:
                raw_total = len(pipeline.load_json(raw_path).get("items", []))
            except Exception:  # noqa: BLE001
                raw_total = 0
        done_ids = set()
        if os.path.exists(sum_path):
            try:
                for n in pipeline.load_json(sum_path).get("notices", []):
                    done_ids.add(str(n.get("id")))
            except Exception:  # noqa: BLE001
                pass
        out[date_str] = {"raw": raw_total, "summarized": len(done_ids),
                         "missing": max(0, raw_total - len(done_ids))}
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "JLUNotices/1.0"

    def log_message(self, fmt, *args):  # 静默访问日志，避免刷屏
        pass

    # ---------------------------------------------------------- helpers
    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, msg, status=400):
        self._json({"error": msg}, status)

    def _check_token(self):
        return self.headers.get("X-JLU-Token", "") == TOKEN

    def _body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            raise ValueError("请求体不是合法 JSON") from None

    # ---------------------------------------------------------- routes
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/"):
            return self._api_get(path, parse_qs(parsed.query))
        return self._static(path)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if not path.startswith("/api/"):
            return self._error("Not found", 404)
        if not self._check_token():
            return self._error("本地服务校验失败，请刷新页面重试", 403)
        try:
            payload = self._body()
        except ValueError as e:
            return self._error(str(e), 400)
        try:
            return self._api_post(path, payload)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._error("服务内部错误：%s" % e, 500)

    def _api_get(self, path, query):
        if not self._check_token():
            return self._error("本地服务校验失败，请刷新页面重试", 403)
        if path == "/api/health":
            return self._json({"ok": True, "time": now_str()})
        if path == "/api/status":
            job = CURRENT.get("job")
            body = {
                "server": True,
                "token_ok": True,
                "model_enabled": MODEL_ENABLED,
                "data": data_overview(),
                "job": job.snapshot() if job else None,
            }
            # 模型关闭时，不返回任何接口配置信息（连脱敏串也不下发）
            if MODEL_ENABLED:
                pub = pipeline.public_config()
                body.update({
                    "configured": pub["configured"],
                    "config": pub,
                    "secret_file": os.path.relpath(pipeline.CONFIG_PATH, BASE_DIR),
                })
            return self._json(body)
        if path == "/api/job":
            jid = (query.get("id") or [""])[0]
            job = CURRENT.get("job")
            if not job or (jid and job.id != jid):
                return self._error("任务不存在或已过期", 404)
            return self._json(job.snapshot())
        if path == "/api/estimate":
            dates = query.get("dates") or []
            dates = [d for d in dates if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d)]
            return self._json({"dates": summaries_overview(dates[:31])})
        return self._error("未知接口", 404)

    def _api_post(self, path, payload):
        # 模型接入暂停期间，所有密钥与 AI 整理入口直接拒绝
        if not MODEL_ENABLED and path.startswith("/api/config"):
            return self._error("模型接入已暂时关闭（安全审查中）", 403)
        if not MODEL_ENABLED and path == "/api/refresh":
            if (payload.get("mode") or "auto") != "collect":
                return self._error("模型接入已暂时关闭，仅保留「仅采集」模式", 403)

        if path == "/api/config":
            base = (payload.get("base_url") or "").strip()
            model = (payload.get("model") or "").strip()
            if not base:
                return self._error("请填写模型接口地址", 400)
            if not re.match(r"^https?://", base):
                return self._error("接口地址必须以 http:// 或 https:// 开头", 400)
            if not model:
                return self._error("模型名称不能为空", 400)
            # 空密钥 = 保持原密钥不变；只有显式调用 /api/config/clear 才清除
            key = (payload.get("api_key") or "").strip()
            if key:
                payload["api_key"] = key
            else:
                payload.pop("api_key", None)
            cfg = pipeline.save_config(payload)
            return self._json({"ok": True, "config": pipeline.public_config(cfg),
                               "configured": pipeline.public_config(cfg)["configured"]})

        if path == "/api/config/clear":
            cfg = pipeline.load_config()
            cfg["api_key"] = ""
            cfg["updated_at"] = now_str()
            os.makedirs(pipeline.SECRET_DIR, exist_ok=True)
            with open(pipeline.CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
            try:
                os.chmod(pipeline.CONFIG_PATH, 0o600)
            except OSError:
                pass
            return self._json({"ok": True, "config": pipeline.public_config(cfg)})

        if path == "/api/config/test":
            cfg = pipeline.load_config()
            if not cfg.get("api_key"):
                return self._error("尚未保存密钥，请先填写并保存", 400)
            try:
                res = pipeline.test_connection(cfg)
            except pipeline.ModelError as e:
                return self._error(str(e), 400)
            return self._json(res)

        if path == "/api/refresh":
            dates = payload.get("dates") or []
            mode = payload.get("mode") or "auto"
            if mode not in ("auto", "collect", "resummarize"):
                return self._error("未知更新方式", 400)
            dates = sorted({d for d in dates if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(d))})
            if not dates:
                dates = [dt.date.today().isoformat()]
            if len(dates) > 31:
                return self._error("一次最多更新 31 天", 400)
            if mode in ("auto", "resummarize"):
                cfg = pipeline.load_config()
                if not (cfg.get("api_key") and cfg.get("model") and cfg.get("base_url")):
                    return self._error("请先在「接口设置」中配置模型接口地址、模型名称和密钥", 400)

            with JOB_LOCK:
                running = CURRENT.get("job")
                if running and running.status in ("running", "cancelling"):
                    return self._error("已有更新任务在进行中，请等待完成", 409)
                limit = payload.get("limit")
                try:
                    limit = int(limit) if limit else (20 if mode == "resummarize" else None)
                except (TypeError, ValueError):
                    limit = 20
                job = Job(dates, mode, limit)
                CURRENT["job"] = job
                t = threading.Thread(target=run_job, args=(job,), daemon=True)
                t.start()
            return self._json({"ok": True, "job": job.snapshot()})

        if path == "/api/cancel":
            job = CURRENT.get("job")
            if not job or job.status not in ("running", "cancelling"):
                return self._error("没有正在运行的任务", 400)
            job.cancel()
            return self._json({"ok": True, "job": job.snapshot()})

        return self._error("未知接口", 404)

    # ---------------------------------------------------------- static
    def _static(self, path):
        if path in ("", "/"):
            path = "/index.html"
        rel = path.lstrip("/")
        if any(seg.startswith(".") for seg in rel.split("/")):
            return self._error("Not found", 404)
        full = os.path.normpath(os.path.join(BASE_DIR, rel))
        if not full.startswith(BASE_DIR + os.sep):
            return self._error("Forbidden", 403)
        ext = os.path.splitext(full)[1].lower()
        if ext not in MIME:
            return self._error("Not found", 404)
        if not os.path.isfile(full):
            return self._error("Not found", 404)

        try:
            with open(full, "rb") as f:
                body = f.read()
            if ext == ".html":
                text = body.decode("utf-8")
                if TOKEN_PLACEHOLDER in text:
                    text = text.replace(TOKEN_PLACEHOLDER, TOKEN)
                elif "</head>" in text:
                    # 页面没有占位符时补一个 meta，供同源脚本读取（本身不是密钥）
                    text = text.replace(
                        "</head>",
                        '<meta name="jlu-token" content="%s" />\n</head>' % TOKEN,
                        1,
                    )
                body = text.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", MIME[ext])
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
        except Exception as e:  # noqa: BLE001
            self._error("读取文件失败：%s" % e, 500)


def main():
    ap = argparse.ArgumentParser(description="吉大校内通知日报本地服务")
    ap.add_argument("--host", default="127.0.0.1", help="监听地址，默认仅本机")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    args = ap.parse_args()

    url = "http://%s:%d/" % (args.host, args.port)
    print("=" * 60)
    print("吉大校内通知日报 · 本地服务")
    print("  地址：%s" % url)
    if MODEL_ENABLED:
        pub = pipeline.public_config()
        print("  模型接口：%s" % (("已配置（%s，%s）" % (pub["model"], pub["api_key_masked"]))
                                 if pub["configured"] else "未配置"))
        print("  密钥文件：%s（仅本机可读，不会发送到浏览器）"
              % os.path.relpath(pipeline.CONFIG_PATH, BASE_DIR))
    else:
        print("  模型接入：已暂时关闭（MODEL_ENABLED=False）")
        print("  可用能力：静态页面 / 仅采集；密钥与 AI 接口一律拒绝")
    print("  按 Ctrl+C 停止")
    print("=" * 60)

    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    srv.daemon_threads = True
    if args.open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
