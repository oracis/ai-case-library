import sys, json
sys.path.insert(0, 'scripts')
from cdp_core import CDP
import wechat_publish as wp
import wechat_sync as ws

c = CDP(9222)
# 找 home tab
tabs = [t for t in c.list_targets() if t.get('type') == 'page' and 'cgi-bin/home' in t.get('url', '')]
if not tabs:
    tabs = [t for t in c.list_targets() if t.get('type') == 'page' and 'mp.weixin.qq.com' in t.get('url', '')]
home_tid = tabs[0]['id'] if tabs else None
c.connect_target(home_tid)
tok = wp._get_token(c)
print('token:', tok)
pubs, ok = ws.fetch_published_remote(c, tok)
print('已发表数:', len(pubs), 'ok=', ok)
hit = [p for p in pubs if '法国录音棚' in p.get('title', '') or '混音做成了订阅' in p.get('title', '')]
for p in hit:
    print('HIT:', json.dumps({k: p.get(k) for k in ('appmsg_id','title','content_url','publish_type')}, ensure_ascii=False))
if not hit:
    # 打全部标题尾部看看
    for p in pubs[:6]:
        print('  pub:', p.get('appmsg_id'), p.get('title', '')[:40], p.get('content_url', '')[:60])
