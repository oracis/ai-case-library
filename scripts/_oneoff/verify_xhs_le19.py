# -*- coding: utf-8 -*-
"""独立只读回读：小红书 le19emetrou 是否真发布（独立于 xhs_publish 发布流程）"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import xhs_publish as X

sub = X._draft_cdp()
title = "高尔夫开瓶器"
try:
    # 回读1：笔记管理页已发布列表按标题命中
    hit = X._readback_published(sub, title, timeout=40)
    print("回读1 已发布列表命中《%s》: %s" % (title, "YES" if hit else "NO"))
    # 回读2：草稿箱是否还有该稿
    drafts = X.fetch_drafts(sub)
    still = [d.get("title") for d in drafts if "高尔夫开瓶器" in (d.get("raw") or d.get("title") or "")]
    print("回读2 草稿箱仍含该稿: %s (草稿总数 %d)" % (still if still else "无（已移出）", len(drafts)))
finally:
    try:
        X.close_own_tab(sub)
    except Exception:
        pass
