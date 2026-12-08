import sys, json, time
sys.path.insert(0, 'scripts')
import bili_draft_api as B
from cdp_core import CDP
port = int(sys.argv[1]); aid = str(sys.argv[2])
c = CDP(port)
tabs = [t for t in c.list_targets() if t.get('type') == 'page']
bi = [t for t in tabs if 'bilibili.com' in t.get('url', '')]
c.connect_target(bi[0]['id'] if bi else tabs[0]['id'])
time.sleep(1)
d = B.view_draft(c, aid)
print('title = %r (len=%d)' % (d.get('title'), len(d.get('title') or '')))
print('content_len =', len(d.get('content') or ''))
print('images =', len(d.get('image_urls') or []))
