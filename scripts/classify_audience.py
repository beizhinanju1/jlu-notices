#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
对 raw/*.json 中全部通知做受众判定（本科生 / 研究生 / 博士生 / 教师），多标签。
判定依据全部来自标题与 body_text 原文关键词，不臆造；结果写入 data/audience_map.json。

用法：
  python scripts/classify_audience.py
"""
import glob
import json
import os
import re

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW_DIR = os.path.join(BASE_DIR, "raw")
DATA_DIR = os.path.join(BASE_DIR, "data")

# 受众判定规则：命中即打标签，一种通知可命中多类
# 顺序：先按正文抬头（最强信号），再按标题，最后按正文全文关键词
RULES = {
    "博士生": {
        "title": [r"博士研究生", r"博士生", r"博士、硕士", r"博士硕士", r"博士.*学位", r"博士后"],
        "head": [r"博士研究生", r"博士生", r"博士、硕士"],
        "body": [r"博士研究生", r"博士生", r"在读博士", r"博士一年级", r"博士二年级", r"博士三年级"],
    },
    "研究生": {
        "title": [r"研究生", r"硕士", r"研[一二三]年级", r"推免"],
        "head": [r"研究生培养单位", r"全体研究生", r"相关研究生", r"广大研究生", r"研究生院", r"各培养单位"],
        "body": [r"研究生培养单位", r"全体研究生", r"广大研究生", r"硕士研究生", r"研究生本人",
                 r"研究生须", r"研究生可", r"研究生请", r"研究生填写", r"研究生登录",
                 r"研究生管理系统", r"研究生服务平台", r"研究生奖学金", r"研究生国家奖学金"],
    },
    "本科生": {
        "title": [r"本科生", r"本科学生", r"本（预）科", r"本\(预\)科", r"本科.*招生", r"高考"],
        "head": [r"本科生", r"本科学生", r"全体在校学生", r"全体学生", r"全校同学", r"广大同学"],
        "body": [r"本科生", r"本科学生", r"本（预）科", r"本\(预\)科", r"全日制本科", r"在校本科",
                 r"本科阶段", r"本科大[一二三四]", r"全体同学", r"全体在校学生", r"广大同学",
                 r"全校师生", r"全体师生", r"同学们"],
    },
    "教师": {
        "title": [r"教师", r"教职工", r"教工", r"老师", r"人才计划", r"岗位聘任", r"职称",
                  r"科级干部", r"处级干部", r"任免", r"任职", r"拟聘", r"招聘工作人员",
                  r"科研项目", r"重点研发", r"重点专项", r"申报指南", r"指南征求意见",
                  r"课题", r"基金", r"项目申报", r"专家征集", r"招标", r"采购", r"审计"],
        "head": [r"各教学单位", r"各学院", r"校内各", r"各有关单位", r"各基层工会", r"各院级党组织",
                 r"课题负责人", r"项目负责人", r"教师", r"教职工"],
        "body": [r"教师", r"教职工", r"教工", r"老师", r"在编", r"在岗", r"专职教师", r"任课教师",
                 r"教学科研", r"科研秘书", r"人才计划", r"项目负责人", r"课题负责人", r"申报人",
                 r"科技人员", r"科研人员", r"高级职称", r"博士学位.*在职"],
    },
}

# 明确排除的噪声词（命中则该类不计）
# - 「拟聘/任免」类通知里的「本科生院」是单位名，不是受众；学生服务类不应归教师
NEGATIVE = {
    "本科生": [r"本科生院正科级", r"本科生院.*拟聘", r"本科生院.*任职",
               r"教材选用", r"教材征订", r"教材订购"],
    "教师": [r"本科生导师", r"学业导师.*学生", r"研究生导师.*招生",
             r"校医院报销学生医疗费", r"学生医疗费报销"],
}


def first_line(body):
    for ln in (body or "").split("\n")[:3]:
        ln = ln.strip()
        if ln and not re.match(r"^(Normal|Microsoft|1111|\d{4}年\d{1,2}月\d{1,2}日)", ln):
            return ln[:60]
    return ""


def classify(item):
    title = item.get("title", "") or ""
    body = item.get("body_text", "") or ""
    head = first_line(body)
    hit = {k: [] for k in RULES}
    for audience, groups in RULES.items():
        for field, text in (("head", head), ("title", title), ("body", body)):
            for pat in groups.get(field, []):
                if re.search(pat, text):
                    hit[audience].append("%s:%s" % (field, pat))
        # 负向词抵消
        for pat in NEGATIVE.get(audience, []):
            if re.search(pat, body) and hit[audience]:
                hit[audience].append("neg:" + pat)

    labels = [a for a in RULES if hit[a] and not any(x.startswith("neg:") for x in hit[a])]
    if not labels:
        # 兜底优先按受众角色判断：
        # 明确面向「师生/学生」但未命中具体学生关键词 → 本科生+研究生
        if re.search(r"师生|学生|同学|读者|居民|全校", head + title + body[:300]):
            labels = ["本科生", "研究生"]
            hit["本科生"].append("fallback:面向师生但未区分学历层次")
        else:
            # 其余以校内单位/教职工为主要受众（干部任免、决定、科研管理等）
            labels = ["教师"]
            hit["教师"].append("fallback:无明确受众线索")
    return labels, hit, head


def brief_summary(body, limit=180):
    """从正文原文摘取核心开头，不臆造；只做截断与空白归一化。"""
    lines = [ln.strip() for ln in (body or "").split("\n") if ln.strip()]
    lines = [ln for ln in lines if not re.match(r"^(Normal|Microsoft|1111)", ln)]
    if not lines:
        return ""
    # 跳过抬头（以「：」或「:」结尾且长度短）
    start = 1 if len(lines[0]) <= 24 and lines[0].endswith(("：", ":")) else 0
    text = " ".join(lines[start:])
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        cut = text[:limit]
        p = max(cut.rfind("。"), cut.rfind("；"), cut.rfind("，"))
        text = cut[:p + 1] if p > limit * 0.6 else cut + "…"
    return text


def classify_from_audience(audience_text):
    """对已在 summaries 中精读判定的通知，直接依据人工 audience 字段归类（更准确）。"""
    text = audience_text or ""
    labels = []
    if re.search(r"博士", text):
        labels.append("博士生")
    if re.search(r"研究生|硕士|推免", text):
        labels.append("研究生")
    if re.search(r"本科生|本科学生|本（预）科|本\(预\)科", text):
        labels.append("本科生")
    if re.search(r"教师|教职工|辅导员|学工干部|老师|干部", text):
        labels.append("教师")
    if not labels:
        if re.search(r"学生|同学|师生", text):
            labels = ["本科生", "研究生"]
        else:
            labels = ["本科生"]
    return labels


def main():
    out = {}
    total = 0
    dist = {}
    # 已有概述的条目：id -> audience 文本；若概述自带 audiences 数组则直接采用（更准确）
    human = {}
    human_aud = {}
    sum_dir = os.path.join(BASE_DIR, "summaries")
    for sf in glob.glob(os.path.join(sum_dir, "*.json")):
        s = json.load(open(sf, encoding="utf-8"))
        for n in s.get("notices", []):
            nid = str(n["id"])
            human[nid] = n.get("audience", "")
            auds = n.get("audiences")
            if isinstance(auds, list) and auds:
                picked = [a for a in auds if a in RULES]
                if picked:
                    human_aud[nid] = picked

    for rf in sorted(glob.glob(os.path.join(RAW_DIR, "*.json"))):
        date = os.path.basename(rf)[:-5]
        r = json.load(open(rf, encoding="utf-8"))
        for it in r.get("items", []):
            nid = str(it["id"])
            if nid in human:
                labels = human_aud.get(nid) or classify_from_audience(human[nid])
                hit = {"source": "summaries.audience（概述已判定）", "audience_text": human[nid],
                       "audiences": labels}
                head = first_line(it.get("body_text", ""))
            else:
                labels, hit, head = classify(it)
            total += 1
            for a in labels:
                dist[a] = dist.get(a, 0) + 1
            out[nid] = {
                "audiences": labels,
                "matched": hit,
                "head": head,
                "auto_summary": brief_summary(it.get("body_text", "")),
                "date": date,
                "source": "human" if nid in human else "rule",
            }
    os.makedirs(DATA_DIR, exist_ok=True)
    path = os.path.join(DATA_DIR, "audience_map.json")
    json.dump(out, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("已判定 %d 条通知，写入 %s" % (total, path))
    for a in ["本科生", "研究生", "博士生", "教师"]:
        print("  %s: %d" % (a, dist.get(a, 0)))
    multi = sum(1 for v in out.values() if len(v["audiences"]) > 1)
    print("  多标签通知: %d" % multi)


if __name__ == "__main__":
    main()
