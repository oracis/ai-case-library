# -*- coding: utf-8 -*-
"""独立只读双回读：B站二号 picoo 匿名空间列表标题命中 + viewinfo 正文/封面。"""
import os,sys,json
ROOT=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0,os.path.join(ROOT,'scripts'))
for k in ("http_proxy","https_proxy","HTTP_PROXY","HTTPS_PROXY","all_proxy","ALL_PROXY"): os.environ.pop(k,None)
import wechat_publish as wp, bili_draft_api as ba
TITLE="Roblox 里的 AI 代码与模型协作工具形态拆解"
MID=409825959
wp._autostart_chrome_if_needed(9224, profile=os.path.expandvars(r"%USERPROFILE%\chrome-bili2-profile"))
cdp=wp.CDP(9224); ba._bili_tab(cdp)
arts=ba.list_published_articles(cdp,mid=MID) or []
print("空间已发表列表 %d 条"%len(arts))
hits=[a for a in arts if TITLE in (a.get('title') or '')]
if not hits:
    print("✗ 列表未命中；最新3条：")
    for a in arts[:3]: print("  ",a.get('id'),a.get('title'))
    raise SystemExit(2)
a=hits[0]; aid=str(a.get('id'))
print("✓ 列表命中 id=%s ｜ %s"%(aid,a.get('title')))
print("  summary=%s"%(str(a.get('summary'))[:120]))
# viewinfo 核正文
js='fetch("https://api.bilibili.com/x/article/viewinfo?id='+aid+'",{credentials:"include"}).then(r=>r.text())'
d=json.loads(cdp.eval(js)); info=d.get('data') or {}
print("viewinfo code=%s words=%s image_urls=%s"%(d.get('code'),info.get('words'),len(info.get('image_urls') or [])))
KW=["Roblox","AI 协作者","快照"]
s=str(a.get('summary') or '') + ' ' + str(info.get('summary') or '')
miss=[k for k in KW if k not in s and k not in a.get('title','')]
print("命中",[k for k in KW if k in s or k in a.get('title','')],"缺失",miss)
if miss: raise SystemExit(5)
print("✓ 双回读通过")
