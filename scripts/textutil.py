#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
文本处理小工具：句子切分、时间线索提取、附件描述。

时间线索的取舍原则：**返回完整句子（或完整分句）**，不做固定字符窗口截断。
旧实现按「日期前后各 45 字」截取，会把句子拦腰截断（例如「…受助学生识别与差」），
本模块改为先按换行 / 句末标点 / 「一、二、三、」编号切分，再取包含日期的完整段落。
"""
import os
import re

# 日期 / 时间表达式（与 collect.py 历史口径一致）
DATE_EXPR = re.compile(
    r"(\d{4}年)?\d{1,2}月\d{1,2}日(\s*[（(][^）)]{0,4}[）)])?(\s*\d{1,2}[:：]\d{2})?"
    r"(\s*[—\-~～至到]\s*(\d{1,2}月)?\d{1,2}日?(\s*\d{1,2}[:：]\d{2})?)?"
    r"|\d{4}-\d{1,2}-\d{1,2}(\s*\d{1,2}:\d{2})?"
)

# 出现这些关键词时，该段时间线索大概率是「需要采取行动」的节点
ACTION_HINT = re.compile(
    r"(截止|截至|报名|预报|报送|提交|提报|反馈|反馈表|反馈意见|签到|领取|报到|学院推荐|"
    r"考核|答辩|面试|笔试|初审|公示|调整|完成|申请|拟推荐|自备|携带会议论文)"
)

# 「一、时间」「二、地点」这类只有标签、没有内容的短段，可与下一段合并
LABEL_RE = re.compile(
    r"^(?:第?[一二三四五六七八九十百\d]{1,4}[、.．]\s*)?"
    r"(?:时\s*间|地\s*点|对\s*象|主\s*题|内\s*容|方\s*式|要\s*求|报\s*名|联系人|联系电话|电\s*话|"
    r"备\s*注|安\s*排|议\s*程|参加人员|活动时间|活动地点|活动主题|活动内容|截止时间|报名时间)"
    r"[:：]?$"
)

# 在「一、」「二、」等编号前切段，但要求编号前是空白或标点，避免把「统一、」误切
SECTION_SPLIT = re.compile(r"(?<=[\s　，。；：、])(?=(?:第)?[一二三四五六七八九十]{1,3}、)")

SENT_END = "。！？!?；;"


def _split_line_sections(line):
    parts = SECTION_SPLIT.split(line)
    return [p.strip() for p in parts if p and p.strip()]


def split_sentences(text):
    """按换行 → 编号 → 句末标点切分，返回句子/段落列表（内容保持完整）。"""
    out = []
    for raw_line in (text or "").split("\n"):
        line = raw_line.replace("\u00a0", " ").replace("\u3000", " ").strip()
        if not line:
            continue
        for sec in _split_line_sections(line):
            start = 0
            for m in re.finditer(r"[。！？!?；;]", sec):
                seg = sec[start:m.end()].strip()
                if seg:
                    out.append(seg)
                start = m.end()
            rest = sec[start:].strip()
            if rest:
                out.append(rest)

    # 合并「标签 + 内容」：如「一、时间」+「2026年12月1日（星期二）14:00」
    merged = []
    for seg in out:
        if merged and LABEL_RE.match(merged[-1]) and not DATE_EXPR.search(merged[-1]):
            merged[-1] = merged[-1] + " " + seg
        else:
            merged.append(seg)
    return merged


def _clause_around(text, match, limit=300):
    """超长段落只在逗号/顿号处分句，保留包含日期的那一个完整分句。"""
    if len(text) <= limit:
        return text
    s, e = match.start(), match.end()
    left = max(text.rfind("，", 0, s), text.rfind("、", 0, s), text.rfind("；", 0, s), text.rfind(" ", 0, s))
    left = left + 1 if left >= 0 else 0
    rights = [x for x in (text.find("，", e), text.find("、", e), text.find("；", e), text.find(" ", e)) if x != -1]
    right = min(rights) if rights else len(text)
    seg = text[left:right].strip(" ，、；")
    if left > 0:
        seg = "…" + seg
    if right < len(text):
        seg = seg + "…"
    return seg or text[:limit]


def extract_deadline_sentences(body, limit=10):
    """提取包含日期/时间的完整句子，含行动动词的优先，最多 limit 条。"""
    if not body:
        return []
    out, seen = [], set()
    for seg in split_sentences(body):
        m = DATE_EXPR.search(seg)
        if not m:
            continue
        text = re.sub(r"\s+", " ", seg).strip()
        if len(text) > 300:
            text = _clause_around(text, m)
        key = re.sub(r"\s+", "", text)[:40]
        if key in seen:
            continue
        seen.add(key)
        out.append(text)
        if len(out) >= limit:
            break
    out.sort(key=lambda x: 0 if ACTION_HINT.search(x) else 1)
    return out


def brief_summary(body, limit=180):
    """从正文取开头若干完整句子，不截断句子。"""
    segs = [s for s in split_sentences(body) if not re.match(r"^(Normal|Microsoft|1111)", s)]
    if not segs:
        return ""
    # 跳过纯抬头（短且以冒号结尾）
    if len(segs[0]) <= 24 and segs[0].endswith(("：", ":")):
        segs = segs[1:]
    out = ""
    for s in segs:
        if len(out) + len(s) + 1 > limit:
            break
        out = (out + " " + s).strip()
    if out:
        return out
    # 极端情况：第一句就超长，返回该完整句
    return segs[0]


ATT_KIND = {
    ".doc": "Word 文档", ".docx": "Word 文档",
    ".xls": "Excel 表格", ".xlsx": "Excel 表格", ".csv": "CSV 表格",
    ".pdf": "PDF 文档", ".zip": "压缩包", ".rar": "压缩包", ".7z": "压缩包",
    ".ppt": "PPT 演示文稿", ".pptx": "PPT 演示文稿",
    ".jpg": "图片", ".jpeg": "图片", ".png": "图片", ".gif": "图片",
    ".txt": "文本文件", ".wps": "WPS 文档", ".et": "WPS 表格",
}

ATT_HINTS = [
    ("报名表", "报名表"), ("申请表", "申请表"), ("汇总表", "汇总表"), ("统计表", "统计表"),
    ("名单", "名单"), ("公示", "公示名单"), ("指南", "指南文件"), ("说明", "说明文档"),
    ("承诺书", "承诺书"), ("模板", "模板"), ("表格", "表格"), ("流程图", "流程图"),
    ("日程", "日程安排"), ("议程", "议程"), ("回执", "回执"), ("简历", "简历模板"),
]


def describe_attachment(att):
    """给附件补上「是什么类型、大概是什么材料」，方便不点开也能判断。"""
    name = (att.get("name") or "").strip()
    url = (att.get("url") or "").strip()
    ext = os.path.splitext(name or url)[1].lower()
    kind = ATT_KIND.get(ext) or ((ext.lstrip(".").upper() + " 文件") if ext else "文件")
    base = os.path.splitext(name)[0] if name else ""
    hint = ""
    for kw, label in ATT_HINTS:
        if kw in base:
            hint = label
            break
    if hint and hint in base:
        hint = ""
    return {
        "name": name or os.path.basename(url) or "未命名附件",
        "url": url,
        "kind": kind,
        "hint": hint,
    }
