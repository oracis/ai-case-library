"""ext-ep-* 游戏稿的统一标题覆盖源（去期号 + 短钩子）。

2026-12-22 事故：头条 / 阿里云 / 腾讯云三条发布路径各自从游戏仓 md 的 h1
取标题，绕过了 `data/toutiao_titles.json` 与 `strip_episode_no()`，导致
「游戏厅第19期：VVVVVV」带序号发到线上。本模块是单一源，所有平台发布前
对 `ext-ep-*` 调 `title_for(case, default)`。
"""
import json
import os
import re

from _bootstrap import DATA, ROOT

TABLE = os.path.join(DATA, "toutiao_titles.json")
_EP = re.compile(r"^\s*(?:游戏厅)?第\s*\d+\s*期\s*[：:·\-—]?\s*")


def strip_episode_no(t):
    return _EP.sub("", t or "").strip()


def table_title(case):
    if not case or not str(case).startswith("ext-ep-"):
        return ""
    try:
        with open(TABLE, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return ""
    row = d.get(case) if isinstance(d, dict) else None
    if isinstance(row, dict):
        t = row.get("title") or ""
    elif isinstance(row, str):
        t = row
    else:
        return ""
    return strip_episode_no(t)


def title_for(case, default=""):
    t = table_title(case)
    return t if t else strip_episode_no(default)
