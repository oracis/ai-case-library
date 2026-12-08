import sys, json, time
sys.path.insert(0, 'scripts')
import bili_draft_api as B
from cdp_core import CDP

port = 9224
aid = sys.argv[1] if len(sys.argv) > 1 else "379229"
c = CDP(port)
tabs = [t for t in c.list_targets() if t.get('type') == 'page']
bi = [t for t in tabs if 'bilibili.com' in t.get('url', '')]
c.connect_target(bi[0]['id'] if bi else tabs[0]['id'])
time.sleep(1)

d = B.view_draft(c, aid)
print('== view_draft 关键字段 ==')
for k in ['article_id', 'title', 'template_id', 'image_urls', 'banner_url', 'reprint']:
    v = d.get(k)
    print('%s = %r' % (k, (str(v)[:120] if v is not None else None)))
print('content 长度:', len(d.get('content') or ''))
print('所有 keys:', sorted(d.keys()))
