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
ct = d.get('content') or ''
print('content type:', type(ct).__name__, 'len:', len(str(ct)))
print('content head:', str(ct)[:200])
opus = d.get('opus')
print()
print('opus type:', type(opus).__name__)
if isinstance(opus, str):
    print('opus head:', opus[:300])
elif isinstance(opus, dict):
    print('opus keys:', list(opus.keys()))
    print('opus.content type:', type(opus.get('content')).__name__)
    print('opus.content head:', str(opus.get('content'))[:300])
