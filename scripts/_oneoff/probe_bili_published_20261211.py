# -*- coding: utf-8 -*-
"""只读：读 B站一号已发布 aid=54330424 的正文，确认是否为薄稿。"""
import sys, os, re
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
    os.environ.pop(k, None)
os.environ["no_proxy"] = "127.0.0.1,localhost"
import wechat_publish as wp
wp._autostart_chrome_if_needed(port=9223)
import bili_edit_published as bep
import bili_draft_api as ba
import bilibili_publish as bp

cdp = wp.CDP(bp.PUB_PORT)  # 9223
ba._member_tab(cdp)
view = bep.article_view(cdp, "54330424")
opus = view.get("opus") or {}
title = opus.get("title") or ""

raw_content = view.get("content")
if isinstance(raw_content, str):
    body = raw_content
    npara = None
else:
    oc = opus.get("content") or {}
    paras = oc.get("paragraphs", []) if isinstance(oc, dict) else []
    npara = len(paras)
    texts = []
    for p in paras:
        tx = p.get("text", {})
        nodes = tx.get("nodes", []) if isinstance(tx, dict) else []
        for n in nodes:
            w = (n.get("word", {}) or {}).get("words", "") if isinstance(n, dict) else ""
            if w:
                texts.append(w)
    body = "\n".join(texts)

zh = len(re.findall(r"[\u4e00-\u9fff]", body))
print("标题:", title)
print("正文中文字数:", zh, "| 段落数:", npara,
      "| edit_times:", view.get("edit_times"), "| editable:", view.get("editable"))
print("开头:", body[:180].replace("\n", " "))
print("含厚稿标志[源码生态为什么能长期积累]:", "源码生态为什么能长期积累" in body)
print("含旧稿标志[顺手看看代码]:", "顺手看看代码" in body)
