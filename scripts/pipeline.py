#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
采集 + 大模型整理 + 建站 的编排层，供 serve.py（网页「立即更新」）调用，
也可单独在命令行运行。

设计要点：
  * 模型接口为 OpenAI 兼容格式（POST {base_url}/chat/completions）。
  * API 密钥只从 .secrets/model_config.json 读取，永不写进 raw/summaries/data/日志。
  * 只整理「尚无概述」的通知；已有精写概述的人工条目不会被模型覆盖。
  * 单条失败不影响整批：失败条目保留原文摘要，错误汇总到结果里。
  * 所有事实来自通知正文；提示词明确禁止编造时间、地点与联系方式。

命令行用法：
  python scripts/pipeline.py --dates 2026-11-28 --mode auto
  python scripts/pipeline.py --days 3 --mode auto
  python scripts/pipeline.py --dates 2026-11-27 --mode collect
"""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(SCRIPTS_DIR)
RAW_DIR = os.path.join(BASE_DIR, "raw")
SUM_DIR = os.path.join(BASE_DIR, "summaries")
DATA_DIR = os.path.join(BASE_DIR, "data")
SECRET_DIR = os.path.join(BASE_DIR, ".secrets")
CONFIG_PATH = os.path.join(SECRET_DIR, "model_config.json")

if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)
import collect as collector  # noqa: E402

AUDIENCES = ["本科生", "研究生", "博士生", "教师"]
# 与站点已有分类保持一致，避免同类通知被拆成两个标签
CATEGORIES = ["本科生培养", "选课与考试", "奖助学金", "评奖评优", "实习就业",
              "学生活动", "本科生事务服务", "科研学术", "人事人才", "行政事务", "校内通知"]
CATEGORY_SET = set(CATEGORIES)

DEFAULT_CONFIG = {
    "base_url": "https://api.deepseek.com/v1",
    "model": "deepseek-chat",
    "api_key": "",
    "temperature": 0.2,
    "timeout": 120,
    "updated_at": "",
}

MAX_BODY_CHARS = 5000
MAX_WORKERS = 3

SYSTEM_PROMPT = """你是吉林大学校内通知整理助手。用户会给你一条 OA 校内通知的标题、发布单位、发布时间和正文全文。
请只依据正文中的事实，输出一个 JSON 对象（不要输出解释、不要用 Markdown 代码块），字段如下：

{
  "category": "从以下分类中选一个：本科生培养、选课与考试、奖助学金、评奖评优、实习就业、学生活动、本科生事务服务、科研学术、人事人才、行政事务、校内通知",
  "audiences": ["从 本科生、研究生、博士生、教师 中选择，可多选"],
  "audience": "一句话说明适用对象，尽量沿用正文中的表述",
  "summary": "用一段通顺的中文说清核心内容（100-200字），包含对象、事项、关键时间与地点，不要写空话",
  "deadlines": [{"label": "事项（如报名截止、活动时间、材料提交）", "time": "正文中的原文时间表述"}],
  "actions": ["受众需要采取的具体行动，写清时间、地点、邮箱、电话等正文信息；没有就给空数组"]
}

规则：
1. 所有事实必须来自正文，严禁编造标题、时间、地点、联系人或网址；正文没有的时间节点一律不写。
2. audiences 依据正文中明确的受众表述判断：写「全校师生/全体学生/同学们」时选 本科生+研究生；只写「研究生」时不要加本科生；写「博士生/博士研究生」时加博士生；面向教职工、教师、干部、科研人员的选教师。
3. 若正文主要是行政公示、机构调整、干部任免、科研项目申报等与个人办事无关的内容，category 选 行政事务/人事人才/科研学术，summary 客观概括即可，actions 可为空数组。
4. deadlines 只保留真正的时间节点，按时间先后排列，最多 6 条；time 尽量用正文原话（如「2026年12月4日16:00前」）。
5. 不要输出 JSON 以外的任何内容。"""


class ModelError(RuntimeError):
    pass


class Cancelled(RuntimeError):
    pass


# ------------------------------------------------------------------ config
def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                for k in DEFAULT_CONFIG:
                    if k in data:
                        cfg[k] = data[k]
        except Exception:  # noqa: BLE001
            pass
    return cfg


def save_config(patch):
    """合并保存配置；api_key 为空字符串时表示清除。"""
    cfg = load_config()
    cfg["base_url"] = (patch.get("base_url") or cfg.get("base_url") or "").strip().rstrip("/")
    cfg["model"] = (patch.get("model") or cfg.get("model") or "").strip()
    if "api_key" in patch:
        cfg["api_key"] = (patch.get("api_key") or "").strip()
    try:
        cfg["temperature"] = max(0.0, min(2.0, float(patch.get("temperature", cfg.get("temperature", 0.2)))))
    except (TypeError, ValueError):
        cfg["temperature"] = 0.2
    try:
        cfg["timeout"] = max(10, min(600, int(patch.get("timeout", cfg.get("timeout", 120)))))
    except (TypeError, ValueError):
        cfg["timeout"] = 120
    cfg["updated_at"] = dt.datetime.now().isoformat(timespec="seconds")

    os.makedirs(SECRET_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    try:
        os.chmod(CONFIG_PATH, 0o600)
    except OSError:
        pass
    return cfg


def mask_key(key):
    key = key or ""
    if not key:
        return ""
    if len(key) <= 10:
        return "****"
    return key[:3] + "…" + key[-4:]


def public_config(cfg=None):
    cfg = cfg or load_config()
    return {
        "base_url": cfg.get("base_url", ""),
        "model": cfg.get("model", ""),
        "temperature": cfg.get("temperature", 0.2),
        "has_key": bool(cfg.get("api_key")),
        "api_key_masked": mask_key(cfg.get("api_key")),
        "updated_at": cfg.get("updated_at", ""),
        "configured": bool(cfg.get("api_key") and cfg.get("model") and cfg.get("base_url")),
    }


# ------------------------------------------------------------------ model
def endpoint_of(base_url):
    url = (base_url or "").strip().rstrip("/")
    if url.endswith("/chat/completions"):
        return url
    return url + "/chat/completions"


def call_chat(cfg, messages, max_tokens=1400, temperature=None):
    if not cfg.get("api_key"):
        raise ModelError("尚未配置模型接口密钥")
    if not cfg.get("base_url") or not cfg.get("model"):
        raise ModelError("模型接口地址或模型名称未填写")

    payload = {
        "model": cfg["model"],
        "messages": messages,
        "temperature": cfg.get("temperature", 0.2) if temperature is None else temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    url = endpoint_of(cfg["base_url"])
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + cfg["api_key"],
            "Accept": "application/json",
            "User-Agent": "jlu-notices/1.0",
        },
        method="POST",
    )
    # 本机模型（Ollama / LM Studio 等）直连，绕开系统代理
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    else:
        opener = urllib.request.build_opener()
    try:
        with opener.open(req, timeout=cfg.get("timeout", 120)) as r:
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            body = e.read().decode("utf-8", "replace")
            j = json.loads(body)
            detail = (j.get("error") or {}).get("message") if isinstance(j, dict) else ""
            if not detail:
                detail = body[:300]
        except Exception:  # noqa: BLE001
            detail = ""
        raise ModelError("模型接口返回 HTTP %s%s" % (e.code, ("：" + detail) if detail else "")) from None
    except urllib.error.URLError as e:
        raise ModelError("无法连接模型接口：%s" % (getattr(e, "reason", e),)) from None
    except TimeoutError:
        raise ModelError("模型接口请求超时（%s 秒）" % cfg.get("timeout", 120)) from None

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise ModelError("模型接口返回的不是 JSON（地址可能填错）") from None

    if isinstance(data, dict) and data.get("error"):
        msg = data["error"]
        raise ModelError("模型接口报错：%s" % (msg.get("message") if isinstance(msg, dict) else msg))

    choices = data.get("choices") or []
    if not choices:
        raise ModelError("模型接口未返回任何结果")
    content = (choices[0].get("message") or {}).get("content") or ""
    if not content.strip():
        raise ModelError("模型返回了空内容")
    return content


def test_connection(cfg=None):
    cfg = cfg or load_config()
    started = time.time()
    reply = call_chat(cfg, [{"role": "user", "content": "请只回复两个字：正常"}], max_tokens=20, temperature=0)
    return {
        "ok": True,
        "reply": reply.strip()[:50],
        "latency_ms": int((time.time() - started) * 1000),
        "model": cfg.get("model", ""),
        "endpoint": endpoint_of(cfg.get("base_url", "")),
    }


def extract_json(text):
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*", "", t, flags=re.I)
    t = re.sub(r"\s*```$", "", t)
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型未返回 JSON 对象")
    return json.loads(t[start:end + 1])


def _fallback_summary(body):
    lines = [ln.strip() for ln in (body or "").split("\n") if ln.strip()]
    lines = [ln for ln in lines if not re.match(r"^(Normal|Microsoft|1111)", ln)]
    if lines and len(lines[0]) <= 24 and lines[0].endswith(("：", ":")):
        lines = lines[1:]
    text = re.sub(r"\s+", " ", " ".join(lines)).strip()
    return text[:180] + ("…" if len(text) > 180 else "")


def normalize_result(obj, item):
    cat = obj.get("category") if isinstance(obj, dict) else ""
    if cat not in CATEGORY_SET:
        cat = "校内通知"
    auds = []
    for a in (obj.get("audiences") or []):
        if a in AUDIENCES and a not in auds:
            auds.append(a)
    if not auds:
        auds = ["教师"]

    deadlines = []
    for d in (obj.get("deadlines") or [])[:6]:
        if isinstance(d, str):
            label, when = "", d.strip()
        elif isinstance(d, dict):
            label, when = str(d.get("label") or "").strip(), str(d.get("time") or "").strip()
        else:
            continue
        if when:
            deadlines.append({"label": label, "time": when})

    actions = [str(x).strip() for x in (obj.get("actions") or []) if str(x).strip()][:8]
    summary = str(obj.get("summary") or "").strip() or _fallback_summary(item.get("body_text", ""))
    audience = str(obj.get("audience") or "").strip() or "、".join(auds)
    return {
        "category": cat,
        "audiences": auds,
        "audience": audience,
        "summary": summary,
        "deadlines": deadlines,
        "actions": actions,
    }


def summarize_one(cfg, item):
    body = (item.get("body_text") or "").strip()
    if not body:
        raise ValueError("正文为空，无法整理")
    user = "标题：%s\n发布单位：%s\n发布时间：%s\n正文：\n%s" % (
        item.get("title", ""), item.get("unit", ""), item.get("published_at", ""),
        body[:MAX_BODY_CHARS],
    )
    content = call_chat(cfg, [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ], max_tokens=1400)
    obj = extract_json(content)
    out = normalize_result(obj, item)
    out["content_level"] = "AI整理"
    out["ai_model"] = cfg.get("model", "")
    out["ai_at"] = dt.datetime.now().isoformat(timespec="seconds")
    return out


# ------------------------------------------------------------------ collect
def collect_date(date_str, log=None, progress=None, should_cancel=None):
    """采集指定日期；与已有 raw 合并，不丢历史条目。"""
    log = log or (lambda *_: None)
    target = dt.date.fromisoformat(date_str)
    today = dt.date.today()
    raw_path = os.path.join(RAW_DIR, date_str + ".json")

    rows, seen = [], set()
    pages_read = 0
    for page in range(1, 9):
        if should_cancel and should_cancel():
            raise Cancelled()
        url = collector.LIST_URL + "&searchDate=1" if page == 1 else collector.LIST_PAGE_TPL.format(page=page)
        try:
            page_html = collector.http_get(url)
        except Exception as e:  # noqa: BLE001
            if page == 1:
                raise RuntimeError("抓取 OA 列表失败：%s" % e) from None
            log("列表第 %d 页抓取失败，已停止翻页：%s" % (page, e))
            break
        pages_read = page
        items = collector.parse_list(page_html, today)
        if not items:
            break
        fresh = [i for i in items if i["id"] not in seen]
        if not fresh:
            break
        for i in fresh:
            seen.add(i["id"])
        rows.extend(fresh)
        dates = [i["list_date"] for i in fresh if i["list_date"]]
        if dates and max(dates) < date_str:
            break

    candidates = [i for i in rows if i["list_date"] == date_str]
    old = {"items": []}
    if os.path.exists(raw_path):
        try:
            old = load_json(raw_path)
        except Exception:  # noqa: BLE001
            old = {"items": []}
    merged = {str(i.get("id")): i for i in old.get("items", [])}

    new_count = 0
    errors = 0
    total = len(candidates)
    if progress:
        progress(0, total)
    for idx, it in enumerate(candidates, 1):
        if should_cancel and should_cancel():
            raise Cancelled()
        nid = str(it["id"])
        if nid in merged:
            if progress:
                progress(idx, total)
            continue
        try:
            detail = collector.parse_detail(collector.http_get(it["url"]))
        except Exception as e:  # noqa: BLE001
            errors += 1
            log("详情页抓取失败 %s：%s" % (nid, e))
            if progress:
                progress(idx, total)
            continue
        published = detail["published_at"] or (it["list_date"] + " " + (it.get("list_time") or "00:00"))
        if not published.startswith(date_str):
            if progress:
                progress(idx, total)
            continue
        unit = detail.get("unit") or it.get("unit", "")
        score, cats, hints = collector.heuristic_score(it["title"], unit, detail.get("body_text", ""))
        merged[nid] = {
            "id": nid,
            "title": detail.get("title") or it["title"],
            "unit": unit,
            "pinned": it.get("pinned", False),
            "published_at": published,
            "url": it["url"],
            "list_date_text": it.get("list_date_text", ""),
            "relevance_score": score,
            "suggested_categories": cats,
            "hints": hints,
            "deadline_clues": collector.extract_deadline_sentences(detail.get("body_text", "")),
            "body_text": detail.get("body_text", ""),
            "attachments": detail.get("attachments", []),
        }
        new_count += 1
        if progress:
            progress(idx, total)
        time.sleep(0.2)

    if not merged:
        note = ("OA 列表最近 %d 页中未出现 %s 的通知。" % (pages_read, date_str))
        if target != today:
            note += "该日期可能已超出 OA 列表可回溯范围（约十余天），无法补采。"
        log("采集 %s：列表命中 0 条%s" % (date_str, "（可能是空日）" if target == today else ""))
        return {"date": date_str, "scanned": len(candidates), "new": 0, "total": 0,
                "pages": pages_read, "note": note, "written": False, "errors": errors}

    items = sorted(merged.values(), key=lambda x: (x.get("published_at", ""), str(x.get("id", ""))))
    payload = {
        "date": date_str,
        "collected_at": dt.datetime.now().isoformat(timespec="seconds"),
        "source_url": collector.LIST_URL,
        "total_today": len(items),
        "likely_relevant": sum(1 for i in items if i.get("relevance_score", 0) > 0),
        "items": items,
    }
    os.makedirs(RAW_DIR, exist_ok=True)
    with open(raw_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    log("采集 %s：列表命中 %d 条，新增 %d 条，累计 %d 条" % (date_str, len(candidates), new_count, len(items)))
    return {"date": date_str, "scanned": len(candidates), "new": new_count, "total": len(items),
            "pages": pages_read, "note": "", "written": True, "errors": errors}


# ------------------------------------------------------------------ summarize
def summarize_date(date_str, cfg, target="missing", limit=None, log=None, progress=None, should_cancel=None):
    """用模型整理指定日期。target=missing 只补没有概述的；target=all 重整理非人工条目。"""
    log = log or (lambda *_: None)
    raw_path = os.path.join(RAW_DIR, date_str + ".json")
    if not os.path.exists(raw_path):
        log("跳过 %s：没有采集数据" % date_str)
        return {"date": date_str, "targets": 0, "ok": 0, "failed": 0, "skipped": True}

    raw = load_json(raw_path)
    items = {str(i["id"]): i for i in raw.get("items", [])}
    sum_path = os.path.join(SUM_DIR, date_str + ".json")
    old = {"date": date_str, "notices": []}
    if os.path.exists(sum_path):
        try:
            old = load_json(sum_path)
        except Exception:  # noqa: BLE001
            old = {"date": date_str, "notices": []}
    existing = {str(n.get("id")): n for n in old.get("notices", [])}

    todo = []
    for nid, it in items.items():
        if nid not in existing:
            todo.append(it)
        elif target == "all" and existing[nid].get("content_level") != "精写":
            todo.append(it)
    todo.sort(key=lambda x: x.get("published_at", ""))
    if limit:
        todo = todo[:int(limit)]
    if not todo:
        log("%s：没有需要模型整理的通知" % date_str)
        return {"date": date_str, "targets": 0, "ok": 0, "failed": 0, "skipped": False}

    log("AI 整理 %s：%d 条待处理（%s）" % (date_str, len(todo), cfg.get("model", "")))
    if progress:
        progress(0, len(todo))
    ok = failed = 0
    errors = []
    done = 0
    ex = ThreadPoolExecutor(max_workers=MAX_WORKERS)
    try:
        futures = {ex.submit(summarize_one, cfg, it): it for it in todo}
        for fut in as_completed(futures):
            if should_cancel and should_cancel():
                raise Cancelled()
            it = futures[fut]
            done += 1
            try:
                res = fut.result()
                existing[str(it["id"])] = {
                    "id": str(it["id"]),
                    "title": it.get("title", ""),
                    "unit": it.get("unit", ""),
                    "published_at": it.get("published_at", ""),
                    "url": it.get("url", ""),
                    **res,
                }
                ok += 1
            except Exception as e:  # noqa: BLE001
                failed += 1
                msg = "%s：%s" % (str(it.get("title", ""))[:20], e)
                errors.append(msg)
                if len(errors) <= 5:
                    log("  ! 整理失败 " + msg)
            if progress:
                progress(done, len(todo))
            if done % 5 == 0:
                log("  进度 %d/%d" % (done, len(todo)))
    finally:
        ex.shutdown(wait=False, cancel_futures=True)

    notices = sorted(existing.values(), key=lambda x: (x.get("published_at", ""), str(x.get("id", ""))))
    ai_count = sum(1 for n in notices if n.get("content_level") == "AI整理")
    note = str(old.get("note") or "").strip()
    added_note = "当日共扫描 %d 条通知，收录 %d 条" % (len(items), len(notices))
    if ai_count:
        added_note += "，其中 %d 条由 %s 自动整理" % (ai_count, cfg.get("model", "模型"))
    note = (added_note + "。") if not note else (added_note + "。" + note)

    payload = {
        "date": date_str,
        "updated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "total_scanned": len(items),
        "note": note,
        "excluded_note": old.get("excluded_note", ""),
        "notices": notices,
    }
    os.makedirs(SUM_DIR, exist_ok=True)
    with open(sum_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    log("AI 整理 %s：成功 %d 条，失败 %d 条" % (date_str, ok, failed))
    return {"date": date_str, "targets": len(todo), "ok": ok, "failed": failed,
            "skipped": False, "errors": errors[:10]}


# ------------------------------------------------------------------ build
def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def run_script(name, log=None):
    log = log or (lambda *_: None)
    path = os.path.join(SCRIPTS_DIR, name)
    if not os.path.exists(path):
        raise RuntimeError("缺少脚本：%s" % name)
    proc = subprocess.run([sys.executable, path], cwd=BASE_DIR, capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    out = (proc.stdout or "").strip()
    if proc.returncode != 0:
        raise RuntimeError("%s 执行失败：%s" % (name, (proc.stderr or out)[-500:]))
    for line in out.splitlines():
        log("  " + line)
    return out


def rebuild(log=None):
    log = log or (lambda *_: None)
    run_script("classify_audience.py", log)
    run_script("build_site.py", log)


# ------------------------------------------------------------------ refresh
def refresh(dates, mode="auto", limit=None, cfg=None, log=None, stage=None,
            progress=None, should_cancel=None):
    """dates: ['YYYY-MM-DD', ...]；mode: auto(采集+AI) / collect(仅采集) / resummarize(仅AI)。"""
    log = log or (lambda *_: None)
    stage = stage or (lambda *_: None)
    cfg = cfg or load_config()
    dates = sorted(set(dates))
    result = {"dates": [], "collected": 0, "new": 0, "summarized": 0, "failed": 0,
              "errors": [], "mode": mode, "started_at": dt.datetime.now().isoformat(timespec="seconds")}

    for date_str in dates:
        if should_cancel and should_cancel():
            raise Cancelled()
        entry = {"date": date_str, "new": 0, "summarized": 0, "failed": 0}
        if mode in ("auto", "collect"):
            stage("collect", "正在采集 %s 的通知…" % date_str)
            st = collect_date(date_str, log=log, progress=progress, should_cancel=should_cancel)
            entry["new"] = st.get("new", 0)
            result["new"] += st.get("new", 0)
            result["collected"] += 1
            if st.get("note"):
                log(st["note"])
        if mode in ("auto", "resummarize"):
            if not (cfg.get("api_key") and cfg.get("model")):
                raise RuntimeError("尚未配置模型接口密钥，请先在「接口设置」中填写")
            stage("ai", "正在调用模型整理 %s 的通知…" % date_str)
            st = summarize_date(date_str, cfg, target=("all" if mode == "resummarize" else "missing"),
                                limit=limit, log=log, progress=progress, should_cancel=should_cancel)
            entry["summarized"] = st.get("ok", 0)
            entry["failed"] = st.get("failed", 0)
            result["summarized"] += st.get("ok", 0)
            result["failed"] += st.get("failed", 0)
            result["errors"].extend(st.get("errors", []))
        result["dates"].append(entry)

    stage("build", "正在重建站点数据…")
    rebuild(log=log)
    result["finished_at"] = dt.datetime.now().isoformat(timespec="seconds")
    return result


def main():
    ap = argparse.ArgumentParser(description="采集 + 模型整理 + 建站")
    ap.add_argument("--dates", nargs="*", default=None)
    ap.add_argument("--days", type=int, default=None, help="最近 N 天（含今天）")
    ap.add_argument("--mode", choices=["auto", "collect", "resummarize"], default="auto")
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()

    if args.dates:
        dates = args.dates
    elif args.days:
        today = dt.date.today()
        dates = [(today - dt.timedelta(days=i)).isoformat() for i in range(args.days)]
    else:
        dates = [dt.date.today().isoformat()]

    def log(msg):
        print(msg, flush=True)

    res = refresh(dates, mode=args.mode, limit=args.limit, log=log, stage=lambda s, m: log(m))
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
