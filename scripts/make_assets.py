#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""生成站点图标与社交分享封面（Pillow，无需联网）。

产物：
  assets/icon-192.png / icon-512.png   PWA / 主屏图标
  assets/og-cover.png                  微信、QQ、Twitter 等链接预览图（1200×630）

用法：python scripts/make_assets.py
"""
import os
from PIL import Image, ImageDraw, ImageFont

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(BASE_DIR, "assets")
FONT_REG = r"C:\Windows\Fonts\msyh.ttc"
FONT_BOLD = r"C:\Windows\Fonts\msyhbd.ttc"


def font(size, bold=True):
    path = FONT_BOLD if bold and os.path.exists(FONT_BOLD) else FONT_REG
    return ImageFont.truetype(path, size)


def gradient(size, top, bottom):
    w, h = size
    img = Image.new("RGB", size, top)
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(1, h - 1)
        c = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
        d.line([(0, y), (w, y)], fill=c)
    return img


def round_mask(size, radius):
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size[0] - 1, size[1] - 1], radius=radius, fill=255)
    return mask


def make_icon(size, path):
    img = gradient((size, size), (18, 58, 120), (34, 104, 196)).convert("RGBA")
    d = ImageDraw.Draw(img, "RGBA")
    f = font(int(size * 0.52))
    text = "吉"
    box = d.textbbox((0, 0), text, font=f)
    tw, th = box[2] - box[0], box[3] - box[1]
    d.text(((size - tw) / 2 - box[0], (size - th) / 2 - box[1]), text, font=f, fill="white")
    img.putalpha(round_mask((size, size), int(size * 0.22)))
    img.save(path, "PNG")
    print("wrote", os.path.relpath(path, BASE_DIR), img.size)


def make_cover(path):
    W, H = 1200, 630
    img = gradient((W, H), (16, 48, 95), (34, 104, 196)).convert("RGBA")
    d = ImageDraw.Draw(img, "RGBA")

    d.text((72, 78), "吉大通知速览", font=font(76), fill="white")
    d.text((76, 190), "每天 3 分钟，看完校内通知", font=font(42, bold=False), fill=(230, 240, 255, 240))

    # 受众标签
    tags = ["本科生", "研究生", "博士生", "教师"]
    x = 76
    y = 278
    for t in tags:
        f = font(25, bold=False)
        tw = d.textlength(t, font=f)
        d.rounded_rectangle([x, y, x + tw + 34, y + 44], radius=22, outline=(255, 255, 255, 120), width=2)
        d.text((x + 17, y + 8), t, font=f, fill=(255, 255, 255, 235))
        x += tw + 48

    d.text((76, 396), "今天有什么 · 哪条快截止 · 一键转发", font=font(30, bold=False), fill=(255, 255, 255, 205))
    d.text((76, 520), "数据来自吉林大学 OA 校内通知 · 非官方整理", font=font(23, bold=False), fill=(255, 255, 255, 150))

    # 右侧“卡片”示意：只讲怎么用，不放具体日期，避免被当成真实通知
    card = (720, 96, 1136, 534)
    d.rounded_rectangle(card, radius=26, fill=(255, 255, 255, 245))
    d.text((756, 132), "你可以这样用", font=font(27), fill=(18, 58, 120))
    d.line([(756, 178), (1100, 178)], fill=(228, 233, 242, 255), width=2)

    rows = [("奖学金什么时候截止", "搜一句话就有答案"),
            ("四六级报名到哪天", "按受众筛，不漏掉"),
            ("这条通知跟我有关吗", "看标签和时间节点")]
    ry = 204
    for i, (title, sub) in enumerate(rows):
        d.rounded_rectangle([756, ry, 798, ry + 42], radius=10, fill=(233, 240, 251, 255))
        d.text((766, ry + 5), str(i + 1), font=font(21), fill=(18, 58, 120))
        d.text((816, ry + 0), title, font=font(23), fill=(23, 33, 47))
        d.text((816, ry + 34), sub, font=font(19, bold=False), fill=(124, 135, 152))
        ry += 94
    d.text((756, 486), "每天 21:00 更新 · 支持转发", font=font(19, bold=False), fill=(124, 135, 152))

    img.convert("RGB").save(path, "PNG", quality=92)
    print("wrote", os.path.relpath(path, BASE_DIR), (W, H))


if __name__ == "__main__":
    os.makedirs(ASSETS, exist_ok=True)
    make_icon(192, os.path.join(ASSETS, "icon-192.png"))
    make_icon(512, os.path.join(ASSETS, "icon-512.png"))
    make_cover(os.path.join(ASSETS, "og-cover.png"))
