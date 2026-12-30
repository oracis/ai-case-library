#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""内容禁区：用户明确「任何平台都不发」的稿，选稿阶段就剔除。

2026-12-06 用户两条硬指令（优先于 FIFO「发最久未发」和闸全绿）：
  1. 「什么和宗教相关的，都不要发」——宗教题材全平台、任何形态永不再发。
  2. 「这篇已经被拒了，不要发布这篇了」——用户口头否决的稿（如 quran-unlock）
     不得改稿再发、不得换平台重发。

为什么独立成模块：FIFO 入口（公众号/B站/小红书/B站二号/头条）都按「存入最久」
选稿，被否决/宗教稿会一直排在队首；只靠人记每次都会漏（12-06 公众号最久
未发就是已否决的《Quran Unlock》）。统一在这里判，各入口只管调用。

判据用**稳定键**：case id（norm 后）优先，标题关键词兜底（认不出 case 的
孤儿草稿也要拦）。匹配任意一个即判禁发。
"""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# 用户明确否决/被拒的稿：case id（norm 后比较）
VETOED_CASES = frozenset({
    "quran-unlock",
    # 宗教题材（联合宗教团体扩大声量 / 定制领袖戒除经验分享），
    # score_china_fit 记 blocker="宗教/涉性内容审核" ⇒ 按「什么和宗教相关的都不要发」
    # 全平台永不再发；case id 不含宗教词，靠关键词兜不住，显式入名单。
    "wagiff-app",
})

# 宗教题材关键词：标题 / case id 命中即全平台禁发。
# 语义级判定，宁可多拦；用户口径是「什么和宗教相关的都不要发」。
RELIGIOUS_PATTERNS = (
    "宗教", "古兰", "古兰经", "quran", "koran", "bible", "圣经",
    "礼拜", "斋月", "清真", "佛经", "诵经", "教义", "传教",
)


def norm(cid):
    """与 fifo_dedupe.norm 同口径：去 ext- 前缀、转小写、连字符归一。"""
    s = re.sub(r"[^a-z0-9]+", "-", str(cid or "").lower()).strip("-")
    return re.sub(r"^ext-", "", s)


def is_banned(case=None, title=""):
    """返回 (是否禁发, 原因)。case 与 title 任一命中即禁发。"""
    c = norm(case)
    t = str(title or "")
    if c in VETOED_CASES:
        return True, "用户否决稿（case=%s）" % case
    for kw in RELIGIOUS_PATTERNS:
        if kw in t.lower() or kw in c:
            return True, "宗教题材禁发（命中「%s」）" % kw
    return False, ""


def filter_candidates(rows, case_of=None):
    """过滤 FIFO 候选 rows（元素 (ts, aid, item)），返回 (kept, banned)。

    case_of(aid) -> case id；认不出时只用标题判。被拦的写进 banned 供打印。
    """
    kept, banned = [], []
    for r in rows or []:
        ts, aid, item = r[0], r[1], r[2]
        title = str((item or {}).get("title") or "")
        cid = None
        if case_of:
            try:
                cid = case_of(aid)
            except Exception:                              # noqa: BLE001
                cid = None
        bad, why = is_banned(cid, title)
        if bad:
            banned.append((aid, title, why))
        else:
            kept.append(r)
    return kept, banned
