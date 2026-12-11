# -*- coding: utf-8 -*-
"""只读：从已发表列表拿 NetHack 厚稿那篇的 link + 公开页回读正文。"""
import sys, os, json, re
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
for k in ("http_proxy","https_proxy","HTTP_PROXY","HTTPS_PROXY","all_proxy","ALL_PROXY"):
    os.environ.pop(k, None)
os.environ["no_proxy"] = "127.0.0.1,localhost"
os.environ["CHROME_HEADED"] = "1"
import wechat_publish as wp
wp._autostart_chrome_if_needed(port=9222)
import wechat_sync as ws

cdp = wp.CDP(9222)
home_tid, tok = wp._connect_mp(cdp)
print("token:", tok[:12] if tok else "(无)")
if not tok:
    sys.exit("无token")

# 拉已发表列表，找 2247485133 / 标题命中
found = None
for begin in range(0, ws.PAGE * ws.MAX_PAGES, ws.PAGE):
    url = ("https://mp.weixin.qq.com/cgi-bin/appmsgpublish?sub=list"
           "&search_field=null&begin=%d&count=%d&token=%s&lang=zh_CN&f=json&ajax=1"
           % (begin, ws.PAGE, tok))
    d = wp._list_from_home(cdp, home_tid, url)
    if not isinstance(d, dict): break
    pp = d.get("publish_page")
    if isinstance(pp, str):
        try: pp = json.loads(pp)
        except ValueError: break
    lst = (pp or {}).get("publish_list") or []
    if not lst: break
    for it in lst:
        for f in ws._flatten_publish_item(it):
            if str(f.get("appmsg_id")) == "2247485133" or "ASCII 画面下的规则引擎" in (f.get("title") or ""):
                found = f
                # 从原始 item 挖 link（flatten 可能不含）
                if not (f.get('link') or ''):
                    for kk in ('link','url','appmsg_url','content_url'):
                        if it.get(kk): found = dict(found); found['link'] = it[kk]; break
    if len(lst) < ws.PAGE: break

if not found:
    print("已发表列表未找到目标文章")
    sys.exit(1)
print("命中标题:", found.get("title"))
print("appmsg_id:", found.get("appmsg_id"))
link = found.get("link") or ""
print("link:", link[:160])

# 公开页回读
import urllib.request
if link.startswith("http://") or link.startswith("https://"):
    try:
        req = urllib.request.Request(link, headers={"User-Agent": "Mozilla/5.0"})
        html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
        body = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S)
        body = re.sub(r"<[^>]+>", " ", body)
        import html as _h
        body = _h.unescape(body)
        zh = len(re.findall(r"[\u4e00-\u9fff]", body))
        print("公开页中文字数:", zh)
        for kw in ["规则引擎", "状态管理", "ASCII", "源码生态", "组合爆炸", "归属判定"]:
            print("  [%s]:" % kw, kw in html)
    except Exception as e:
        print("公开页回读失败:", e)
