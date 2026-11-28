#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
吉林大学 OA「校内通知」当日采集器。

职责：
  1. 抓取列表页 https://oa.jlu.edu.cn/defaultroot/PortalInformation!jldxList.action?channelId=179577
  2. 解析出当日新发布的全部通知（列表页用「今天/昨天」相对日期 + 「YYYY-MM-DD」绝对日期两种写法）
  3. 逐条进入详情页，以详情页的发布时间为准做二次校验，确保只保留当日通知
  4. 清洗正文全文、抽取可能的时间节点、给出「是否与本科生相关」的启发式评分（仅供人工/模型复核）
  5. 输出 raw/<日期>.json

用法：
  python scripts/collect.py                     # 采集当天
  python scripts/collect.py --date 2026-09-17   # 指定日期（补采）
  python scripts/collect.py --all-pages         # 翻页采集（列表可能有多页时）

仅依赖标准库。
"""
import argparse
import datetime as dt
import html as htmlmod
import json
import os
import re
import ssl
import sys
import time
import urllib.parse
import urllib.request

import textutil

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW_DIR = os.path.join(BASE_DIR, "raw")

LIST_URL = "https://oa.jlu.edu.cn/defaultroot/PortalInformation!jldxList.action?channelId=179577"
# 分页：参数是 startPage（每页 30 条），pager.offset / pager.currentPage 实测无效
LIST_PAGE_TPL = ("https://oa.jlu.edu.cn/defaultroot/PortalInformation!jldxList.action"
                 "?1=1&channelId=179577&startPage={page}")
DETAIL_TPL = "https://oa.jlu.edu.cn/defaultroot/PortalInformation!getInformation.action?id={id}&channelId=179577"
SITE_ROOT = "https://oa.jlu.edu.cn/defaultroot/"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE


# ---------------------------------------------------------------- http utils
def http_get(url, retry=3, timeout=30):
    last = None
    for i in range(retry):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA,
                "Accept": "text/html,application/xhtml+xml,*/*;q=0.9",
                "Accept-Language": "zh-CN,zh;q=0.9",
                "Referer": LIST_URL,
            })
            with urllib.request.urlopen(req, timeout=timeout, context=_ctx) as r:
                raw = r.read()
            for enc in ("utf-8", "gb18030"):
                try:
                    return raw.decode(enc)
                except UnicodeDecodeError:
                    continue
            return raw.decode("utf-8", "ignore")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError("抓取失败: %s (%s)" % (url, last))


# ---------------------------------------------------------------- clean utils
ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff\u00a0"), None)


def strip_tags(fragment):
    fragment = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", fragment)
    fragment = re.sub(r"(?i)<br\s*/?>", "\n", fragment)
    fragment = re.sub(r"(?i)</(p|div|tr|li|h[1-6]|table)>", "\n", fragment)
    fragment = re.sub(r"(?i)</td>", "  ", fragment)
    text = re.sub(r"<[^>]+>", "", fragment)
    text = htmlmod.unescape(text)
    text = text.replace("&nbsp;", " ").replace("&ensp;", " ").translate(ZERO_WIDTH)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.split("\n")]
    # 去掉因片段截断残留的不完整标签
    if lines:
        lines[-1] = re.sub(r"</?[A-Za-z][^<>]{0,60}$", "", lines[-1]).strip()
    out, blank = [], 0
    for ln in lines:
        if not ln:
            blank += 1
            if blank > 1:
                continue
        else:
            blank = 0
        out.append(ln)
    return "\n".join(out).strip()


def extract_div_block(page, start_pos):
    """从某个 <div ...> 起始位置开始，做 div 深度配平，返回该 div 的完整 HTML 片段。"""
    depth, i, n = 0, start_pos, len(page)
    while i < n:
        m = re.compile(r"(?i)<(/?)\s*div\b").search(page, i)
        if not m:
            break
        if m.group(1):
            depth -= 1
            if depth == 0:
                return page[start_pos:m.end()]
        else:
            depth += 1
        i = m.end()
    return page[start_pos:start_pos + 8000]


# ---------------------------------------------------------------- list parse
ITEM_RE = re.compile(r'(?is)<DIV class="li rel">(.*?)</DIV>')
LINK_RE = re.compile(r'(?is)<A class="font14"\s+href="([^"]+)">(.*?)</A>')
UNIT_RE = re.compile(r'(?is)<A class="column"\s+href="[^"]*orgname=([^"&]+)">([^<]*)</A>')
TIME_RE = re.compile(r'(?is)<SPAN class="time"[^>]*>(.*?)</SPAN>')
ID_RE = re.compile(r"id=(\d+)")


def resolve_date(text, today):
    """把「今天   15:59」「昨天 10:57」「2026-09-11」解析为 (date, time_str)。"""
    t = strip_tags(text).replace("\u00a0", " ").strip()
    t = re.sub(r"\s+", " ", t)
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", t)
    if m:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))), ""
    hm = re.search(r"(\d{1,2}):(\d{2})", t)
    hms = "%02d:%s" % (int(hm.group(1)), hm.group(2)) if hm else ""
    if "今天" in t:
        return today, hms
    if "前天" in t:
        return today - dt.timedelta(days=2), hms
    if "昨天" in t:
        return today - dt.timedelta(days=1), hms
    return None, hms


def parse_list(page, today):
    items, seen = [], set()
    for blk in ITEM_RE.findall(page):
        lm = LINK_RE.search(blk)
        if not lm:
            continue
        href, raw_title = lm.group(1), lm.group(2)
        im = ID_RE.search(href)
        if not im:
            continue
        nid = im.group(1)
        if nid in seen:
            continue
        seen.add(nid)

        title = strip_tags(raw_title)
        pinned = bool(re.search(r"置顶", title))
        title = re.sub(r"^\[?\s*置顶\s*\]?\s*", "", title).strip()

        um = UNIT_RE.search(blk)
        unit = htmlmod.unescape(um.group(1)).strip() if um else ""

        tm = TIME_RE.search(blk)
        date_text = strip_tags(tm.group(1)).replace("\u00a0", " ").strip() if tm else ""
        d, hms = resolve_date(date_text, today)

        items.append({
            "id": nid,
            "title": title,
            "unit": unit,
            "pinned": pinned,
            "list_date_text": date_text,
            "list_date": d.isoformat() if d else None,
            "list_time": hms,
            "url": DETAIL_TPL.format(id=nid),
        })
    return items


def fetch_list(today, all_pages=False):
    """列表范围为「近一月」足够覆盖当日；默认单页（当日通知恒排在前面）。

    补采/回溯需翻页时用 all_pages=True。注意分页参数是 **startPage**（每页 30 条），
    不是 pager.offset —— 实测 pager.offset / pager.currentPage 均无效，返回与首页完全相同。
    全库共约 2505 页 / 75143 条，startPage=N 可取第 N 页（按发布时间连续倒序）。
    """
    pages = [LIST_URL + "&searchDate=1"]
    if all_pages:
        for p in range(2, 13):
            pages.append(LIST_PAGE_TPL.format(page=p))
    out, seen = [], set()
    for u in pages:
        try:
            out.extend(parse_list(http_get(u), today))
        except Exception as e:  # noqa: BLE001
            print("  ! 列表页抓取异常:", e, file=sys.stderr)
    dedup = []
    for it in out:
        if it["id"] not in seen:
            seen.add(it["id"])
            dedup.append(it)
    return dedup


# ---------------------------------------------------------------- detail parse
CN_TIME_RE = re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日\s*(\d{1,2})[:：](\d{2})")

# OA 的附件不是 <a href>，而是 <span id="文件名" title="附件：..." onclick="downloadthis(this)">
# 需要先 POST BASEEncoderAjax.jsp 换出编码，再拼 attachdownload.jsp?res=...
ATT_SPAN_RE = re.compile(r"(?is)<span\b[^>]*onclick=\"downloadthis\(this\)\"[^>]*>")
ATT_HREF_RE = re.compile(r"(?is)<a[^>]+href=\"([^\"]+)\"[^>]*>(.*?)</a>")
ATT_ID_RE = re.compile(r'(?i)\bid="([^"]+)"')
ATT_TITLE_RE = re.compile(r'(?i)\btitle="([^"]+)"')
ENCODER_URL = "https://oa.jlu.edu.cn/defaultroot/rd/download/BASEEncoderAjax.jsp"
DOWNLOAD_TPL = "https://oa.jlu.edu.cn/defaultroot/rd/download/attachdownload.jsp?res="
INFO_ID_RE = re.compile(r"informationId\s*=\s*'(\d+)'")


def encode_attachment(attsave, attname, info_id):
    """把附件编码成可直接下载的 URL；失败返回空串。"""
    if not (attsave and info_id):
        return ""
    payload = urllib.parse.urlencode({"res": "%s@%s@%s" % (attsave, attname, info_id)}).encode("utf-8")
    req = urllib.request.Request(
        ENCODER_URL, data=payload,
        headers={
            "User-Agent": UA,
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "X-Requested-With": "XMLHttpRequest",
            "Referer": DETAIL_TPL.format(id=info_id),
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20, context=_ctx) as r:
            enc = re.sub(r"\s+", "", r.read().decode("utf-8", "ignore"))
        if not enc:
            return ""
        return DOWNLOAD_TPL + urllib.parse.quote(enc, safe="")
    except Exception:  # noqa: BLE001
        return ""


def parse_attachments(page, info_id=""):
    """解析详情页附件：名称、类型线索、可直接下载的 URL。"""
    if not info_id:
        m = INFO_ID_RE.search(page)
        info_id = m.group(1) if m else ""
    detail_url = DETAIL_TPL.format(id=info_id) if info_id else SITE_ROOT
    out, seen = [], set()

    for m in ATT_SPAN_RE.finditer(page):
        tag = m.group(0)
        im = ATT_ID_RE.search(tag)
        tm = ATT_TITLE_RE.search(tag)
        attsave = im.group(1).strip() if im else ""
        title = htmlmod.unescape(tm.group(1)).strip() if tm else ""
        name = re.sub(r"^附件\s*[:：]?\s*", "", title or attsave).strip()
        if not name:
            continue
        url = encode_attachment(attsave, title or name, info_id) if attsave else ""
        key = name
        if key in seen:
            continue
        seen.add(key)
        out.append({"name": name, "url": url or detail_url, "direct": bool(url)})

    for ah, at in ATT_HREF_RE.findall(page):
        if not re.search(r"(?i)\.(doc|docx|xls|xlsx|pdf|zip|rar|ppt|pptx|jpg|jpeg|png)$", ah):
            continue
        name = strip_tags(at) or os.path.basename(ah)
        name = re.sub(r"^附件\s*[:：]?\s*", "", name).strip()
        url = ah if ah.startswith("http") else SITE_ROOT + ah.lstrip("/")
        if name in seen:
            continue
        seen.add(name)
        out.append({"name": name, "url": url, "direct": True})
    return out


def parse_detail(page):
    title = ""
    mt = re.search(r'(?is)<div class="content_t"[^>]*>(.*?)</div>', page)
    if mt:
        title = strip_tags(mt.group(1))

    published_at, unit = "", ""
    mtime = re.search(r'(?is)<div class="content_time"[^>]*>(.*?)</div>', page)
    if mtime:
        raw = strip_tags(mtime.group(1))
        cm = CN_TIME_RE.search(raw)
        if cm:
            published_at = "%s-%02d-%02d %02d:%s" % (cm.group(1), int(cm.group(2)), int(cm.group(3)),
                                                     int(cm.group(4)), cm.group(5))
        su = re.search(r'(?is)<span>(.*?)</span>', mtime.group(1))
        if su:
            unit = strip_tags(su.group(1))
        if unit and raw.endswith(unit):
            raw = raw[: -len(unit)]
        raw = raw.strip()

    body = ""
    mb = re.search(r'(?i)<div[^>]*class="content_font[^"]*"[^>]*>', page)
    if mb:
        block = extract_div_block(page, mb.start())
        body = strip_tags(block)

    if not published_at:
        cm = CN_TIME_RE.search(page)
        if cm:
            published_at = "%s-%02d-%02d %02d:%s" % (cm.group(1), int(cm.group(2)), int(cm.group(3)),
                                                     int(cm.group(4)), cm.group(5))

    atts = parse_attachments(page)
    return {"title": title, "published_at": published_at, "unit": unit,
            "body_text": body, "attachments": atts}


# ---------------------------------------------------------------- heuristics
CATEGORY_RULES = [
    ("本科生培养", ["培养方案", "学籍", "转专业", "专业分流", "大类", "学业导师", "学业预警", "导师制",
                "毕业论文", "毕业设计", "推免", "推荐免试", "保研", "交流派出", "联合培养", "交换生",
                "微专业", "辅修", "双学位", "学分认定", "创新学分", "科研训练", "大创", "拔尖计划"]),
    ("选课与考试", ["选课", "退补选", "公选课", "通识选修", "专业选修", "任选课", "重修", "补考", "缓考",
                "免听", "期末考试", "初修", "四六级", "六级", "四级", "外语水平考试", "WSK",
                "计算机等级", "普通话", "考风", "考场", "准考证", "统考"]),
    ("奖助学金", ["奖学金", "助学金", "助学贷款", "勤工助学", "困难补助", "临时困难", "学费减免",
               "国家励志", "国家助学", "社会资助", "资助", "补助", "学费补偿", "基层就业代偿"]),
    ("评奖评优", ["评优", "评选", "三好学生", "优秀毕业生", "优秀学生", "优秀学生干部", "先进集体",
               "先进个人", "五四", "表彰", "学风", "标兵", "自强自立", "公示无异议"]),
    ("实习就业", ["就业", "招聘", "双选会", "宣讲会", "实习", "生涯", "职业规划", "求职", "简历",
               "就业手续", "三方协议", "就业协议书", "派遣", "报到证", "创业补贴", "选调生", "三支一扶",
               "西部计划", "征兵", "就业质量"]),
    ("学生活动", ["竞赛", "比赛", "大赛", "演讲", "辩论", "征文", "文化节", "志愿服务", "社会实践",
               "青春告白", "社团", "学生会", "学生委员会", "科普", "讲座", "课堂", "培训班",
               "体验活动", "沙龙", "论坛", "评选活动", "运动会", "志愿服务"]),
    ("学生服务", ["住宿", "宿舍", "公寓", "心理健康", "心理咨询", "医保", "体检", "军训", "安全教育",
               "户籍", "档案", "通行证", "校车", "校园卡", "一卡通", "防火", "反诈"]),
]

EXCLUDE_KEYWORDS = [
    "人才计划", "职称", "岗位聘任", "拟聘人选", "任前公示", "干部任免", "公开招聘（工作人员）",
    "科级干部", "处级干部", "教职工", "教工", "离退休", "青年教师出国研修", "访问学者",
    "国家重点研发", "国家自然科学基金", "国家社科基金", "申报指南", "专家征集", "智库",
    "课题征集", "招标", "中标公告", "采购", "审计", "巡视", "党建", "支部", "工会", "妇委会工作",
]

UG_POSITIVE = ["本科生", "本专科生", "本预科生", "全日制本科", "在校本科", "全体学生", "全体在校学生",
               "在校生", "广大同学", "同学们", "本科阶段", "预科生"]
GRAD_ONLY = ["研究生", "博士生", "硕士生", "推免生资格", "导师"]


def heuristic_score(title, unit, body):
    text = title + " " + body
    hits, cats = [], []
    for cat, kws in CATEGORY_RULES:
        got = [k for k in kws if k in text]
        if got:
            cats.append(cat)
            hits.append("%s→%s" % (cat, "、".join(got[:4])))

    score = 0
    hints = []
    if title:
        for cat, kws in CATEGORY_RULES:
            if any(k in title for k in kws):
                score += 2
                hints.append("标题命中「%s」类关键词" % cat)
                break
    pos = [k for k in UG_POSITIVE if k in body]
    if pos:
        score += 3
        hints.append("正文提及对象：" + "、".join(pos[:5]))
    grad = [k for k in GRAD_ONLY[:3] if k in body]
    if grad and not pos:
        score -= 3
        hints.append("疑似仅面向研究生：" + "、".join(grad))
    exc = [k for k in EXCLUDE_KEYWORDS if k in title]
    if exc:
        score -= 4
        hints.append("命中教职工事务负向词：" + "、".join(exc[:3]))
    if re.search(r"(教职工|教代会|各单位负责人|各教学科研单位领导班子)", title) and not pos:
        score -= 2
    return score, cats, hints


DATE_EXPR = textutil.DATE_EXPR
ACTION_HINT = textutil.ACTION_HINT


def extract_deadline_sentences(body, limit=10):
    """提取包含日期/时间的完整句子（详见 textutil.extract_deadline_sentences）。"""
    return textutil.extract_deadline_sentences(body, limit)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="指定采集日期 YYYY-MM-DD，默认今天")
    ap.add_argument("--all-pages", action="store_true", help="翻页采集列表")
    ap.add_argument("--out", help="输出目录，默认 raw/")
    args = ap.parse_args()

    today = dt.date.fromisoformat(args.date) if args.date else dt.date.today()
    out_dir = args.out or RAW_DIR
    os.makedirs(out_dir, exist_ok=True)

    print("[1/4] 抓取列表页 ...")
    all_items = fetch_list(today, args.all_pages)
    print("      列表共解析到 %d 条" % len(all_items))

    candidates = [it for it in all_items if it["list_date"] == today.isoformat()]
    print("[2/4] 列表日期命中当日的候选 %d 条" % len(candidates))

    items = []
    for n, it in enumerate(candidates, 1):
        try:
            d = parse_detail(http_get(it["url"]))
        except Exception as e:  # noqa: BLE001
            print("  ! 详情页失败 %s: %s" % (it["id"], e), file=sys.stderr)
            continue
        published = d["published_at"] or (it["list_date"] + " " + (it["list_time"] or "00:00"))
        # 以详情页发布时间为准做二次校验，杜绝混入往日通知
        if not published.startswith(today.isoformat()):
            print("  - 跳过（详情页发布时间 %s 非当日）: %s" % (published, it["title"][:24]))
            continue
        score, cats, hints = heuristic_score(it["title"], d["unit"] or it["unit"], d["body_text"])
        items.append({
            "id": it["id"],
            "title": d["title"] or it["title"],
            "unit": d["unit"] or it["unit"],
            "pinned": it["pinned"],
            "published_at": published,
            "url": it["url"],
            "list_date_text": it["list_date_text"],
            "relevance_score": score,
            "suggested_categories": cats,
            "hints": hints,
            "deadline_clues": extract_deadline_sentences(d["body_text"]),
            "body_text": d["body_text"],
            "attachments": d["attachments"],
        })
        print("  %2d/%d [%s] %s" % (n, len(candidates),
                                   ("%+d" % score).center(4), (d["title"] or it["title"])[:38]))
        time.sleep(0.3)

    items.sort(key=lambda x: x["published_at"])
    payload = {
        "date": today.isoformat(),
        "collected_at": dt.datetime.now().isoformat(timespec="seconds"),
        "source_url": LIST_URL,
        "total_today": len(items),
        "likely_relevant": sum(1 for i in items if i["relevance_score"] > 0),
        "items": items,
    }
    path = os.path.join(out_dir, "%s.json" % today.isoformat())
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print("[3/4] 当日通知 %d 条，其中启发式判定可能相关 %d 条"
          % (len(items), payload["likely_relevant"]))
    print("[4/4] 已写入 %s" % path)


if __name__ == "__main__":
    main()
