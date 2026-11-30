#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
把 raw/<日期>.json（抓取原文）+ summaries/<日期>.json（精写概述）+ data/audience_map.json（受众判定）
合并成站点数据，覆盖全部通知而不只是本科生相关：

  data/index.json / index.js   —— 轻量索引：每天一行 + 全局截止事件，首屏只加载这个
  data/days/<日期>.js          —— 按天分片：当天全部通知（含全文），点哪天加载哪天
  data/notices.json            —— 全量数据，供程序消费 / 搜索索引构建

页面不再加载 4.7MB 的 notices.js：首屏从 7.6MB 降到约 150KB。

每条通知含 audiences（本科生/研究生/博士生/教师，多标签）、content_level（精写/摘要）、
key_time（从原文时间线索里挑出的关键节点，带 ISO 时间，供倒计时与分享卡使用）。

用法：
  python scripts/build_site.py              # 重建全部日期
  python scripts/build_site.py --date 2026-09-17
"""
import argparse
import datetime as dt
import glob
import json
import os
import re

import textutil

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
DAY_DIR = os.path.join(DATA_DIR, "days")
SUM_DIR = os.path.join(BASE_DIR, "summaries")
RAW_DIR = os.path.join(BASE_DIR, "raw")
SOURCE_URL = "https://oa.jlu.edu.cn/defaultroot/PortalInformation!jldxList.action?channelId=179577"
AUDIENCES = ["本科生", "研究生", "博士生", "教师"]

# 时间线索里出现的日期：中文写法与 ISO 写法
CN_DATE_RE = re.compile(
    r"(?:(\d{4})\s*年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*日"
    r"(?:\s*[（(][^）)]{0,14}[）)])?"
    r"(?:\s*(?:上午|下午|晚上|中午|晚)?\s*(\d{1,2})\s*[:：]\s*(\d{2}))?"
)
ISO_DATE_RE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2}))?")

# 「需要动手」的节点权重最高，其次是活动时间，最后是普通日期
DEADLINE_WORDS = ("截止", "报名", "提交", "申请", "报送", "反馈", "推荐", "确认",
                  "缴费", "领取", "登记", "填报", "上传", "发送")
EVENT_WORDS = ("时间", "地点", "活动", "讲座", "考试", "答辩", "面试", "签到",
               "会议", "培训", "宣讲", "比赛", "沙龙", "论坛", "仪式")


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def norm_deadlines(deadlines):
    out = []
    for d in deadlines or []:
        if isinstance(d, str):
            out.append({"label": "", "time": d})
        else:
            out.append({"label": d.get("label", ""), "time": d.get("time", "")})
    return out


def parse_datetime(text, pub_date):
    """从一段中文里取出第一个日期时间；取不到返回 None。"""
    if not text:
        return None

    m = ISO_DATE_RE.search(text)
    if m:
        try:
            return dt.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                               int(m.group(4) or 0), int(m.group(5) or 0))
        except ValueError:
            pass

    m = CN_DATE_RE.search(text)
    if m:
        year = int(m.group(1)) if m.group(1) else pub_date.year
        month, day = int(m.group(2)), int(m.group(3))
        # 12 月发布、写「1 月 5 日」的，按次年处理
        if not m.group(1) and pub_date.month >= 10 and month <= 2:
            year += 1
        hour, minute = int(m.group(4) or 0), int(m.group(5) or 0)
        if m.group(4):
            # 「下午 4:30」要按 16:30 算；「24 点」按当天 23:59 算
            pre = text[max(0, m.start(4) - 4):m.start(4)]
            if any(w in pre for w in ("下午", "晚上", "晚")) and hour < 12:
                hour += 12
            elif "中午" in pre and hour < 11:
                hour += 12
            if hour == 24:
                hour, minute = 23, 59
        try:
            return dt.datetime(year, month, day, hour, minute)
        except ValueError:
            return None
    return None


def normalize_label(raw_label, text):
    """把各种写法收敛成短标签，便于卡片与分享卡展示。
    「系统申请截止（逾期视为放弃）」→「截止」；「一、时 间 …」→「时间」。
    """
    probe = (raw_label or "") + " " + (text or "")
    rules = [
        ("截止", ("截止", "截至")),
        ("报名", ("报名", "预报")),
        ("提交", ("提交", "报送", "反馈", "申报", "上传", "发送")),
        ("申请", ("申请",)),
        ("答辩", ("答辩",)),
        ("面试", ("面试", "笔试")),
        ("考试", ("考试", "考核")),
        ("签到", ("签到", "入场")),
        ("缴费", ("缴费", "交费")),
        ("会议", ("会议", "开会")),
        ("培训", ("培训",)),
        ("活动", ("讲座", "报告", "沙龙", "论坛", "宣讲", "活动", "比赛", "仪式")),
        ("地点", ("地点", "地址", "地点：")),
        ("时间", ("时间",)),
    ]
    for label, words in rules:
        if any(w in probe for w in words):
            return label
    return "时间"


def key_time_of(deadlines, pub_date):
    """从多条时间线索里挑一条最值得展示的，带 ISO 时间。"""
    cands = []
    for d in deadlines:
        text = (d.get("time") or "").strip()
        if not text:
            continue
        value = parse_datetime(text, pub_date)
        if not value:
            continue
        raw_label = (d.get("label") or "").strip()
        label = normalize_label(raw_label, text)

        if label in ("截止", "报名", "提交", "申请"):
            rank = 0
        elif label in ("活动", "考试", "答辩", "面试", "签到", "会议", "培训", "缴费"):
            rank = 1
        else:
            rank = 2
        cands.append({
            "label": label,
            "text": re.sub(r"\s+", " ", text)[:160],
            "iso": value.strftime("%Y-%m-%dT%H:%M"),
            "rank": rank,
            "_sort": value,
        })
    if not cands:
        return None
    cands.sort(key=lambda x: (x["rank"], x["_sort"]))
    best = cands[0]
    best.pop("_sort", None)
    return best


def auto_notice(src, am):
    """为未精写的通知生成基于原文的信息（不臆造）。"""
    body = src.get("body_text", "")
    summary = am.get("auto_summary") or ""
    if not summary:
        lines = [ln.strip() for ln in body.split("\n") if ln.strip()]
        summary = " ".join(lines[:3])[:180]
    # 时间线索：从正文重新提取完整句子（不依赖 raw 里可能被旧逻辑截断的缓存）
    clues = textutil.extract_deadline_sentences(body, limit=8)
    deadlines = [{"label": "原文时间线索", "time": c} for c in clues]
    return {
        "id": str(src.get("id", "")),
        "title": src.get("title", ""),
        "unit": src.get("unit", ""),
        "published_at": src.get("published_at", ""),
        "url": src.get("url", ""),
        "category": "校内通知",
        "audiences": am.get("audiences") or ["教师"],
        "audience": (am.get("head") or "见原文受众说明"),
        "summary": summary,
        "deadlines": deadlines,
        "actions": ["详见 OA 原文及附件"],
        "content_level": "摘要",
        "has_full_text": bool(body),
        "full_text": body,
        "attachments": [textutil.describe_attachment(a) for a in src.get("attachments", [])],
    }


def build_day(date, raw, summ, amap):
    sum_map = {str(n.get("id")): n for n in summ.get("notices", [])}
    # 人工判定明确排除的 ID：摘要里写 excluded_ids 后，即便 raw 里有也不再兜底收进来。
    excluded = {str(x) for x in (summ.get("excluded_ids") or [])}
    notices = []
    for src in raw.get("items", []):
        nid = str(src.get("id", ""))
        if nid in excluded:
            continue
        am = amap.get(nid, {})
        if nid in sum_map:
            n = sum_map[nid]
            # 概述里若自带 audiences（AI 整理或人工补齐）优先采用，其次用受众判定结果
            auds = n.get("audiences")
            if not (isinstance(auds, list) and auds):
                auds = am.get("audiences") or ["本科生"]
            notices.append({
                "id": nid,
                "title": n.get("title") or src.get("title", ""),
                "unit": n.get("unit") or src.get("unit", ""),
                "published_at": n.get("published_at") or src.get("published_at", ""),
                "url": n.get("url") or src.get("url", ""),
                "category": n.get("category", "本科生通知"),
                "audiences": auds,
                "audience": n.get("audience", ""),
                "summary": n.get("summary", ""),
                "deadlines": norm_deadlines(n.get("deadlines")),
                "actions": n.get("actions", []) or [],
                "content_level": n.get("content_level") or "精写",
                "has_full_text": bool(src.get("body_text")),
                "full_text": src.get("body_text", ""),
                "attachments": [textutil.describe_attachment(a) for a in src.get("attachments", [])],
            })
        else:
            notices.append(auto_notice(src, am))
    notices.sort(key=lambda x: (x["published_at"] or "", x["id"]))

    pub_date = dt.date.fromisoformat(date)
    for n in notices:
        n["key_time"] = key_time_of(n.get("deadlines") or [], pub_date)
        n["has_attachments"] = bool(n.get("attachments"))

    aud_counts = {a: 0 for a in AUDIENCES}
    for n in notices:
        for a in n["audiences"]:
            if a in aud_counts:
                aud_counts[a] += 1

    scanned = [{
        "id": n["id"], "title": n["title"], "unit": n["unit"],
        "published_at": n["published_at"], "relevant": True,
    } for n in notices]

    return {
        "date": date,
        "updated_at": summ.get("updated_at") or dt.datetime.now().isoformat(timespec="seconds"),
        "total_scanned": summ.get("total_scanned", len(notices)) or len(notices),
        "relevant_count": len(notices),
        "undergrad_count": sum(1 for n in notices if "本科生" in n["audiences"]),
        "audience_counts": aud_counts,
        "summary_note": summ.get("note", ""),
        "excluded_note": summ.get("excluded_note", ""),
        "has_summary": bool(summ),
        "notices": notices,
        "scanned": scanned,
    }


def empty_day_from_summary(date, summ):
    return {
        "date": date,
        "updated_at": summ.get("updated_at") or dt.datetime.now().isoformat(timespec="seconds"),
        "total_scanned": summ.get("total_scanned", 0),
        "relevant_count": len(summ.get("notices", [])),
        "undergrad_count": 0,
        "audience_counts": {a: 0 for a in AUDIENCES},
        "summary_note": summ.get("note", ""),
        "excluded_note": summ.get("excluded_note", ""),
        "has_summary": True,
        "notices": [],
        "scanned": [],
    }


def audience_weight(n):
    """首屏是给大多数同学看的：本科生相关优先，其次研究生/博士，教师专属靠后。
    这不影响列表完整性，只影响「今天最该看」的三条。"""
    auds = n.get("audiences") or []
    if "本科生" in auds:
        return 0
    if "研究生" in auds or "博士生" in auds:
        return 1
    return 2


def top_notices(day, limit=3):
    """挑「今天最该看」：学生相关 + 有截止/报名类节点 + 时间最早。"""
    ranked = []
    for n in day["notices"]:
        kt = n.get("key_time")
        rank = kt["rank"] if kt else 3
        iso = kt["iso"] if kt else "9999"
        # 同权重时，有附件的略微靠前（通常是要填的表）
        bonus = 0 if n.get("has_attachments") else 1
        ranked.append(((audience_weight(n), rank, iso, bonus, n["published_at"]), n))
    ranked.sort(key=lambda x: x[0])
    out = []
    for _, n in ranked[:limit]:
        out.append({
            "id": n["id"],
            "title": n["title"],
            "unit": n["unit"],
            "audiences": n["audiences"],
            "category": n["category"],
            "key_time": n.get("key_time"),
            "has_attachments": n.get("has_attachments", False),
        })
    return out


def build():
    amap = load_json(os.path.join(DATA_DIR, "audience_map.json")) \
        if os.path.exists(os.path.join(DATA_DIR, "audience_map.json")) else {}
    raw_files = sorted(glob.glob(os.path.join(RAW_DIR, "*.json")))
    sum_files = sorted(glob.glob(os.path.join(SUM_DIR, "*.json")))
    sum_by_date = {}
    for sf in sum_files:
        date = os.path.splitext(os.path.basename(sf))[0]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            sum_by_date[date] = load_json(sf)

    raw_by_date = {}
    for rf in raw_files:
        date = os.path.splitext(os.path.basename(rf))[0]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            raw_by_date[date] = load_json(rf)

    days = []
    for date in sorted(set(raw_by_date) | set(sum_by_date)):
        summ = sum_by_date.get(date, {})
        if date in raw_by_date:
            days.append(build_day(date, raw_by_date[date], summ, amap))
        else:
            days.append(empty_day_from_summary(date, summ))
    days.sort(key=lambda d: d["date"], reverse=True)

    cats = []
    for d in days:
        for n in d["notices"]:
            if n["category"] and n["category"] not in cats:
                cats.append(n["category"])

    all_aud_counts = {a: sum(d["audience_counts"].get(a, 0) for d in days) for a in AUDIENCES}
    payload = {
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "source_name": "吉林大学电子校务平台 · 校内通知",
        "source_url": SOURCE_URL,
        "all_categories": cats,
        "audiences": AUDIENCES,
        "audience_counts": all_aud_counts,
        "total_notices": sum(d["relevant_count"] for d in days),
        "days": days,
    }

    # ---------- 轻量索引：首屏只需要它 ----------
    index_days = []
    for d in days:
        index_days.append({
            "date": d["date"],
            "total_scanned": d["total_scanned"],
            "relevant_count": d["relevant_count"],
            "undergrad_count": d["undergrad_count"],
            "audience_counts": d["audience_counts"],
            "updated_at": d["updated_at"],
            "top": top_notices(d, 3),
        })
    # 轻量截止事件索引：首屏「近 3 天截止提醒」按当前日期动态过滤，不依赖当天数据
    events = []
    for d in days:
        for n in d["notices"]:
            kt = n.get("key_time")
            if not kt or not kt.get("iso") or kt.get("rank", 3) != 0:
                continue
            events.append({
                "id": n["id"],
                "date": d["date"],
                "iso": kt["iso"],
                "label": kt.get("label", ""),
                "text": (kt.get("text") or "")[:60],
                "title": n["title"][:80],
                "audiences": n.get("audiences", []),
            })
    events.sort(key=lambda e: e["iso"])

    index = {
        "generated_at": payload["generated_at"],
        "source_name": payload["source_name"],
        "source_url": payload["source_url"],
        "audiences": AUDIENCES,
        "audience_counts": all_aud_counts,
        "total_notices": payload["total_notices"],
        "all_categories": cats,
        "events": events,
        "days": index_days,
    }

    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(DAY_DIR, exist_ok=True)

    # ---------- 按天分片 ----------
    for d in days:
        path = os.path.join(DAY_DIR, d["date"] + ".js")
        with open(path, "w", encoding="utf-8") as f:
            f.write("(window.__JLU_DAYS__=window.__JLU_DAYS__||{})[%s]=" % json.dumps(d["date"]))
            json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
            f.write(";\n")

    with open(os.path.join(DATA_DIR, "notices.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    with open(os.path.join(DATA_DIR, "index.json"), "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=2)
    with open(os.path.join(DATA_DIR, "index.js"), "w", encoding="utf-8") as f:
        f.write("window.__JLU_INDEX__=")
        json.dump(index, f, ensure_ascii=False, separators=(",", ":"))
        f.write(";\n")

    # 旧版整包数据不再需要（页面已改为按天加载），避免分享包里多背 4.7MB
    legacy = os.path.join(DATA_DIR, "notices.js")
    if os.path.exists(legacy):
        os.remove(legacy)

    idx_kb = os.path.getsize(os.path.join(DATA_DIR, "index.js")) / 1024.0
    day_kb = [os.path.getsize(os.path.join(DAY_DIR, d["date"] + ".js")) / 1024.0 for d in days]
    print("已生成站点数据：%d 个日期，共 %d 条通知" % (len(days), payload["total_notices"]))
    print("  受众分布：" + "、".join("%s %d" % (a, all_aud_counts[a]) for a in AUDIENCES))
    print("  首屏索引 %.0f KB；单日分片平均 %.0f KB / 最大 %.0f KB"
          % (idx_kb, sum(day_kb) / max(1, len(day_kb)), max(day_kb or [0])))

    # 搜索索引按需在浏览器加载，但需要随数据更新，避免新增通知搜不到
    try:
        import build_search_index
        build_search_index.build()
    except Exception as e:  # noqa: BLE001
        print("  ! 搜索索引生成失败：%s" % e)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", action="append", help="兼容旧用法；数据量小，现在总是全量重建")
    a = ap.parse_args()
    build()
