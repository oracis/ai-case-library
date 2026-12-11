# -*- coding: utf-8 -*-
"""只读：查小红书已发布列表里有没有 quake 那篇。"""
import sys, os, time
ROOT="D:/ai-case-library"; sys.path.insert(0,ROOT+"/scripts")
for k in ("http_proxy","https_proxy","HTTP_PROXY","HTTPS_PROXY","all_proxy","ALL_PROXY"): os.environ.pop(k,None)
os.environ["no_proxy"]="127.0.0.1,localhost"; os.environ["CHROME_HEADED"]="1"
import xhs_publish as xhs
import wechat_publish as wp
wp._autostart_chrome_if_needed(port=xhs.PUB_PORT)
sub=wp.CDP(xhs.PUB_PORT)
# 连一个 creator tab 或新建
tid=None
for t in sub.list_targets():
    if "creator.xiaohongshu.com" in (t.get("url") or ""): tid=t["id"]; break
if not tid:
    tid=sub.new_target(xhs.NOTE_MANAGER_URL)["id"]
sub.connect_target(tid)
title="Quake：1999 年开源的雷神之锤"
ok=xhs._readback_published(sub, title, timeout=50)
print("READBACK:", ok)
# 附：导出页面文本片段
txt=sub.eval("document.body.innerText") or ""
import re
lines=[l.strip() for l in txt.split("\n") if l.strip()]
print("含Quake行:",[l for l in lines if "Quake" in l or "雷神" in l][:5])
print("页面前10行:",lines[:10])
