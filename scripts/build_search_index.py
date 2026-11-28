#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
生成本地语义搜索索引（不依赖外部模型 / agent）。

思路：
  1. 中文按 2-gram 切分，英文/数字按 token 切分，过滤高频虚词组合；
  2. 标题、概述、行动项、时间节点、单位、分类、受众分别加权，形成文档词频；
  3. 输出倒排索引 postings / df / 文档长度，前端用 BM25 打分；
  4. 附带同义词表与主题词表，前端做「概念扩展 + 主题加分」，实现不使用 embedding 的语义检索。

产物：
  data/search_index.json   供程序消费
  data/search_index.js     window.__JLU_SEARCH__ = {...}，供页面 file:// 直接加载
"""
import datetime as dt
import json
import os
import re

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
NOTICES_PATH = os.path.join(DATA_DIR, "notices.json")
OUT_JSON = os.path.join(DATA_DIR, "search_index.json")
OUT_JS = os.path.join(DATA_DIR, "search_index.js")

# 高频虚词：含这些字的 bigram 不进索引，降低噪声与体积
STOP_CHARS = set(
    "的了是在有和与及为对请于将按各等并或就都也很更最把被让给从向到过着呢吗啊吧么之其以而且但如所"
    "这那此该些个我你他她它们"
)

# 同义词 / 近义词组：查询命中任意一个词，整组以较低权重一起参与检索
SYNONYMS = {
    "奖学金": ["助学金", "资助", "补助", "助学贷款", "勤工助学", "困难补助", "励志", "学费减免"],
    "助学金": ["奖学金", "资助", "补助", "助学贷款", "困难补助", "勤工助学"],
    "考试": ["四六级", "四级", "六级", "期末", "补考", "重修", "缓考", "等级考试", "普通话", "考场"],
    "四六级": ["英语四级", "英语六级", "CET", "外语水平考试", "口语考试"],
    "保研": ["推免", "推荐免试", "免试攻读", "直博"],
    "选课": ["退补选", "公选课", "通识选修", "选修", "课程", "学分"],
    "转专业": ["专业分流", "大类招生", "转专业", "跨专业"],
    "就业": ["招聘", "宣讲会", "双选会", "实习", "三方协议", "求职", "选调生", "西部计划", "创业"],
    "实习": ["就业", "实践", "实训", "见习"],
    "竞赛": ["比赛", "大赛", "学科竞赛", "创新创业", "大创", "挑战杯", "数学建模", "程序设计"],
    "出国": ["公派", "留学", "交流", "交换", "联合培养", "国际交流", "访学"],
    "宿舍": ["住宿", "公寓", "寝室", "宿舍调整", "生活园区"],
    "心理": ["心理咨询", "心理健康", "疏导", "心理测评", "讲座"],
    "医保": ["医疗", "报销", "体检", "保险", "校医院"],
    "军训": ["国防教育", "军事训练", "军训"],
    "讲座": ["报告", "讲堂", "论坛", "沙龙", "学术报告", "宣讲"],
    "评优": ["评选", "三好学生", "优秀学生", "标兵", "表彰", "评奖", "先进集体"],
    "入党": ["党员", "党组织", "党课", "积极分子", "发展对象"],
    "社团": ["学生组织", "学生会", "社团招新", "志愿服务"],
    "毕业": ["毕业论文", "毕业设计", "学位", "离校", "毕业手续", "答辩"],
    "图书馆": ["借阅", "自习", "馆藏", "开馆"],
    "校园卡": ["一卡通", "补办", "校园卡"],
    "放假": ["假期", "节假日", "寒假", "暑假", "调休"],
    "校历": ["教学周", "学期", "开学", "报到"],
    "考试时间": ["考试安排", "考场", "准考证", "考试时间"],
}

# 主题词表：用于「查询意图 → 主题 → 文档」的额外加分
TOPIC_KEYWORDS = {
    "奖助学金": ["奖学金", "助学金", "资助", "补助", "助学贷款", "勤工助学", "困难"],
    "考试考务": ["四六级", "四级", "六级", "考试", "补考", "重修", "缓考", "普通话", "等级考试", "期末"],
    "选课培养": ["选课", "退补选", "公选课", "通识", "选修", "培养方案", "学分", "转专业", "专业分流", "辅修"],
    "推免保研": ["推免", "保研", "推荐免试", "免试攻读"],
    "实习就业": ["就业", "招聘", "宣讲", "双选会", "实习", "三方协议", "求职", "选调生", "西部计划", "创业"],
    "学科竞赛": ["竞赛", "比赛", "大赛", "数学建模", "挑战杯", "创新创业", "大创"],
    "国际交流": ["公派", "留学", "交流", "交换", "联合培养", "国际"],
    "评奖评优": ["评优", "评选", "三好", "优秀", "标兵", "表彰", "评奖"],
    "学生活动": ["讲座", "报告", "论坛", "沙龙", "讲堂", "文化节", "志愿", "社团", "运动会"],
    "事务服务": ["宿舍", "住宿", "公寓", "心理", "医保", "体检", "军训", "校园卡", "一卡通", "档案", "户籍"],
    "科研学术": ["科研", "课题", "基金", "项目", "论文", "学术"],
    "人事人才": ["招聘", "人才", "职称", "岗位", "聘任", "干部", "教师"],
}


def normalize(text):
    """全角转半角 + 小写，保证索引与查询同一口径。"""
    out = []
    for ch in (text or ""):
        code = ord(ch)
        if code == 0x3000:
            out.append(" ")
        elif 0xFF01 <= code <= 0xFF5E:
            out.append(chr(code - 0xFEE0))
        else:
            out.append(ch)
    return "".join(out).lower()


def tokens(text):
    t = normalize(text)
    for m in re.finditer(r"[a-z]{2,}[0-9]*|[0-9]{2,}", t):
        yield m.group()
    for seg in re.findall(r"[\u4e00-\u9fa5]+", t):
        if len(seg) < 2:
            continue
        for i in range(len(seg) - 1):
            bg = seg[i:i + 2]
            if bg[0] in STOP_CHARS or bg[1] in STOP_CHARS:
                continue
            yield bg


def match_topics(notice):
    text = normalize(" ".join([
        notice.get("title", ""),
        notice.get("summary", ""),
        " ".join(notice.get("actions") or []),
        " ".join((d.get("label", "") + " " + d.get("time", "")) for d in notice.get("deadlines") or []),
        notice.get("category", ""),
    ]))
    topics = []
    for topic, kws in TOPIC_KEYWORDS.items():
        if any(k in text for k in kws):
            topics.append(topic)
    return topics


def build():
    with open(NOTICES_PATH, encoding="utf-8") as f:
        payload = json.load(f)

    docs, postings, df = [], {}, {}
    for day in payload.get("days", []):
        date = day.get("date", "")
        for n in day.get("notices", []):
            terms = {}

            def add(text, weight):
                for t in tokens(text):
                    terms[t] = terms.get(t, 0) + weight

            add(n.get("title", ""), 3)
            add(n.get("summary", ""), 2)
            # 正文前 500 字也进索引，提升「四六级」这类只在正文出现的词的召回
            add((n.get("full_text") or "")[:500], 1)
            add(" ".join(n.get("actions") or []), 2)
            add(" ".join((d.get("label", "") + " " + d.get("time", "")) for d in n.get("deadlines") or []), 2)
            add(n.get("unit", ""), 1)
            add(n.get("category", ""), 1)
            add(" ".join(n.get("audiences") or []), 1)
            # 附件名也参与检索：搜「报名表」「汇总表」能找到带这类附件的通知
            add(" ".join((a.get("name", "") + " " + a.get("hint", "")) for a in n.get("attachments") or []), 2)

            di = len(docs)
            docs.append({
                "id": str(n.get("id", "")),
                "date": date,
                "title": n.get("title", ""),
                "summary": n.get("summary", ""),
                "audiences": n.get("audiences") or [],
                "unit": n.get("unit", ""),
                "key_time": n.get("key_time"),
                "len": sum(terms.values()),
                "topics": match_topics(n),
            })
            for t, tf in terms.items():
                postings.setdefault(t, []).append([di, tf])
                df[t] = df.get(t, 0) + 1

    n_docs = len(docs)
    avgdl = round(sum(d["len"] for d in docs) / max(1, n_docs), 2)

    # 超过 45% 文档都出现的词区分度太低，剔除（主要是「学生」「通知」这类）
    common = {t for t, d in df.items() if d > n_docs * 0.45}
    postings = {t: v for t, v in postings.items() if t not in common}
    df = {t: d for t, d in df.items() if t not in common}

    out = {
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "N": n_docs,
        "avgdl": avgdl,
        "docs": docs,
        "postings": postings,
        "df": df,
        "synonyms": SYNONYMS,
        "topics": TOPIC_KEYWORDS,
    }

    os.makedirs(DATA_DIR, exist_ok=True)
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    with open(OUT_JS, "w", encoding="utf-8") as f:
        f.write("window.__JLU_SEARCH__ = ")
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
        f.write(";\n")

    size = os.path.getsize(OUT_JS) / 1024.0
    print("已生成语义搜索索引：%d 条文档 / %d 个词项 / %.0f KB" % (n_docs, len(postings), size))
    return out


if __name__ == "__main__":
    build()
