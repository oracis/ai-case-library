#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""各平台排版美化单一源（式样归本文件，文字调性归 platform_tone.py）。

背景（2026-12-24 实测）：
  · 技术社区（开源中国 v-md-editor / 思否 CodeMirror / 51CTO / CSDN / 博客园等）
    原生渲染 Markdown，MCP 同步的正文 6 个 h2、65 个 <code>、1 个 <pre> 全正常，
    裸反引号/裸星号/可见注释均为 0 —— 这类平台**只投 Markdown，不投内联 HTML**。
    `out/articles/*.html` 那套公众号内联 HTML 里行内反引号未转 <code>，贴过去会露馅。
  · 富文本平台（公众号 / 头条 / B站专栏 / 小红书）会剥 <style> 与 class，
    必须全内联样式；历史上 md2wechat.py（金色 #e5b567）与 game_rebrand.py
    （蓝色 #2f6fed）各维护一套，本文件把两套合并为单一源。
  · 外围字段（封面比例/分辨率、标签上限）也按平台实测收敛到这里，例如思否
    明确「封面图比例 21:9，推荐分辨率 790*338@2x，最多 5 个标签」。

只作用于新生成/草稿；已发布内容不动（红线 #35 口径）。
"""
import re

FONT = ("-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',"
        "sans-serif")
MONO = "Consolas,Monaco,'Courier New',monospace"

# mode: markdown = 投原生 Markdown；html = 投全内联 HTML；cards = 卡片图形态
# accent: 标题左边框色；cover: (宽比, 高比, 推荐像素)
STYLES = {
    "wechat": {
        "label": "公众号「万物解释者」", "mode": "html",
        "accent": "#e5b567", "body_size": 17, "line_height": 1.8,
        "cover": (2.35, 1, (900, 383)), "tags": 0,
    },
    "wechat_game": {
        "label": "公众号游戏厅（历史蓝色口径）", "mode": "html",
        "accent": "#2f6fed", "body_size": 16, "line_height": 1.75,
        "cover": (2.35, 1, (900, 383)), "tags": 0,
    },
    "toutiao": {
        "label": "今日头条", "mode": "html",
        "accent": "#d9534f", "body_size": 16, "line_height": 1.75,
        "cover": (16, 9, (1280, 720)), "tags": 0,
    },
    "bilibili": {
        "label": "B站专栏", "mode": "html",
        "accent": "#00a1d6", "body_size": 16, "line_height": 1.75,
        "cover": (16, 9, (1280, 720)), "tags": 0,
    },
    "xhs": {
        "label": "小红书", "mode": "cards",
        "accent": "#8a5a00", "body_size": 15, "line_height": 1.7,
        "cover": (3, 4, (1080, 1440)), "tags": 5,
    },
    "oschina": {
        "label": "开源中国", "mode": "markdown",
        "accent": "#2f6fed", "body_size": 16, "line_height": 1.75,
        "cover": (16, 9, (1280, 720)), "tags": 3,
    },
    "segmentfault": {
        "label": "思否 SegmentFault", "mode": "markdown",
        "accent": "#009a61", "body_size": 16, "line_height": 1.75,
        "cover": (21, 9, (1580, 676)), "tags": 5,
    },
    "51cto": {
        "label": "51CTO", "mode": "markdown",
        "accent": "#2b74d4", "body_size": 16, "line_height": 1.75,
        "cover": (16, 9, (1280, 720)), "tags": 3,
    },
    "csdn": {
        "label": "CSDN", "mode": "markdown",
        "accent": "#fc5531", "body_size": 16, "line_height": 1.75,
        "cover": (16, 9, (1280, 720)), "tags": 5,
    },
    "cnblogs": {
        "label": "博客园", "mode": "markdown",
        "accent": "#2f6fed", "body_size": 16, "line_height": 1.75,
        "cover": (16, 9, (1280, 720)), "tags": 3,
    },
    "juejin": {
        "label": "掘金", "mode": "markdown",
        "accent": "#1e80ff", "body_size": 16, "line_height": 1.75,
        "cover": (16, 9, (1280, 720)), "tags": 5,
    },
    "tencentcloud": {
        "label": "腾讯云开发者社区", "mode": "markdown",
        "accent": "#006eff", "body_size": 16, "line_height": 1.75,
        "cover": (16, 9, (1280, 720)), "tags": 3,
    },
    "aliyun": {
        "label": "阿里云开发者社区", "mode": "markdown",
        "accent": "#ff6a00", "body_size": 16, "line_height": 1.75,
        "cover": (16, 9, (1280, 720)), "tags": 3,
    },
    "zhihu": {
        "label": "知乎", "mode": "html",
        "accent": "#0066ff", "body_size": 16, "line_height": 1.75,
        "cover": (16, 9, (1280, 720)), "tags": 0,
    },
}


def profile(platform):
    return STYLES.get(platform) or STYLES["wechat"]


def inline_style(platform="wechat"):
    """全内联 CSS 字典（公众号/头条/B站/知乎/小红书共用一套生成器，配色分平台）。

    键名与 md2wechat.py 既有常量一一对应，改这里即改全部内联路径。
    """
    p = profile(platform)
    accent = p["accent"]
    fs = p["body_size"]
    lh = p["line_height"]
    return {
        "S_SHELL": ("font-family:%s;color:#2b2b2b;font-size:16px;"
                    "line-height:1.85;letter-spacing:.2px;" % FONT),
        "S_H1": "font-size:22px;font-weight:700;line-height:1.4;margin:0 0 18px;",
        "S_H2": ("font-size:17px;font-weight:700;margin:26px 0 12px;"
                 "padding-left:10px;border-left:3px solid %s;" % accent),
        "S_H3": "font-size:16px;font-weight:700;margin:22px 0 10px;color:#1f2328;",
        "S_P": ("font-size:%dpx;line-height:%s;color:rgba(0,0,0,0.9);"
                "margin:0 0 14px;" % (fs, lh)),
        "S_QUOTE": ("font-size:%dpx;line-height:%s;margin:0 0 18px;"
                    "padding:12px 14px;background:#f6f8fa;"
                    "border-left:3px solid #d0d7de;color:#57606a;" % (fs, lh)),
        "S_PRE": ("background:#f6f8fa;border:1px solid #eaeef2;border-radius:6px;"
                  "padding:14px 16px;margin:0 0 16px;font-size:14px;line-height:1.6;"
                  "white-space:pre-wrap;word-break:break-word;font-family:%s;"
                  "color:#1f2328;" % MONO),
        "S_UL": ("font-size:%dpx;line-height:%s;color:rgba(0,0,0,0.9);"
                 "margin:0 0 14px;padding-left:22px;" % (fs, lh)),
        "S_LI": "margin:0 0 8px;",
        "S_TABLE": ("border-collapse:collapse;width:100%;table-layout:fixed;"
                    "font-size:15px;line-height:1.6;margin:0 0 18px;"),
        "S_TH": ("border:1px solid #d0d7de;background:#f6f8fa;padding:8px 10px;"
                 "font-weight:700;text-align:left;word-break:break-word;"),
        "S_TD": ("border:1px solid #d0d7de;padding:8px 10px;vertical-align:top;"
                 "word-break:break-word;"),
        "S_CODE": ("font-family:%s;font-size:15px;background:#f6f8fa;"
                   "border:1px solid #eaeef2;border-radius:4px;padding:1px 5px;"
                   "color:#0a3069;word-break:break-word;" % MONO),
        "S_STRONG": "font-weight:700;color:#1f2328;",
        "S_HR": "border:none;border-top:1px solid #e1e4e8;margin:28px 0 18px;",
    }


# 游戏厅历史内联口径（game_rebrand.py 调用，蓝色左边框，与公众号金框并存）
GAME_H2_OPEN = ('<h2 style="font-size:18px;line-height:1.5;color:#111;'
                'margin:30px 0 12px;padding-left:10px;border-left:4px solid %s">'
                % STYLES["wechat_game"]["accent"])
GAME_P_OPEN = '<p style="line-height:1.75;font-size:16px;color:#333;margin:0 0 16px">'


def cover_spec(platform):
    """返回 (宽比, 高比, 推荐像素 (w, h))。"""
    rw, rh, px = profile(platform)["cover"]
    return rw, rh, px


def tag_limit(platform):
    return profile(platform)["tags"]


_TONE_NOTE_RE = re.compile(r"^\s*<!--\s*调性体检：[^\n]*?-->\s*$", re.M)


def normalize_markdown(platform, text):
    """Markdown 平台落盘前规范化：剥首行 h1 与体检注释、代码围栏补语言标记。

    只做确定性式样清理，不重写事实、不动数字、不增删段落；返回清理后的正文。
    """
    if profile(platform)["mode"] != "markdown":
        return text
    s = _TONE_NOTE_RE.sub("", text or "")
    lines = s.splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    if lines and re.match(r"^#\s+\S", lines[0]):
        lines = lines[1:]          # h1 由平台标题栏承载
        while lines and not lines[0].strip():
            lines.pop(0)
    out = []
    in_fence = False
    for line in lines:
        m = re.match(r"^(\s*)```(\S*)\s*$", line)
        if m and not in_fence:
            # 开围栏未标语言时补 text，避免社区高亮器按散文渲染；闭围栏不补
            out.append("%s```%s" % (m.group(1), m.group(2) or "text"))
            in_fence = True
        else:
            out.append(line)
            if m and in_fence:
                in_fence = False
    return "\n".join(out).rstrip() + "\n"


def split_title_body(text):
    """从 Markdown 抽出 (标题, 正文)；无标题时标题返回空串。"""
    lines = (text or "").splitlines()
    while lines and (not lines[0].strip() or lines[0].lstrip().startswith("<!--")):
        lines.pop(0)
    if lines and re.match(r"^#\s+\S", lines[0]):
        return re.sub(r"^#\s+", "", lines[0]).strip(), "\n".join(lines[1:]).strip()
    return "", "\n".join(lines).strip()


def oschina_rules_issues(title, body):
    """按 OSCHINA 发稿规范体检正文，返回问题列表；空列表=合规。

    依据社区规范第五章（禁营销推广/导流/商业案例展示）与征稿指南
    （技术原理着手、必要处附示例代码/复现、默认样式、从 h2 起、中文标点）。
    """
    import meta_scrub
    from gen_platform_md import body_char_count

    issues = []
    s = (body or "").strip()
    if not s.startswith("## "):
        issues.append("正文须从 h2 起")
    if s.count("```") < 2:
        issues.append("缺示例代码或复现代码块")
    if re.search(r"https?://", s):
        issues.append("正文禁外链导流")
    if re.search(r"\b(?:style|class)\s*=", s):
        issues.append("正文禁额外 CSS")
    if meta_scrub.scan(s):
        issues.append("命中来源元叙述")
    if re.search(r"出处[：:][^\n]*官方官网", s):
        issues.append("命中来源行")
    if body_char_count((title or "") + "\n" + s) < 2000:
        issues.append("正文不足 2000 字")
    if re.search(r"第\s*\d+\s*期|[—–-]{2,}", title or ""):
        issues.append("标题含期号或破折号")
    return issues


if __name__ == "__main__":
    for k, v in STYLES.items():
        print("%-14s %-9s %-8s cover=%s tags=%s" %
              (k, v["mode"], v["accent"], v["cover"][2], v["tags"]))
