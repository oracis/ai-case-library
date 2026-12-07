import sys
sys.path.insert(0, 'scripts')
from cdp_core import CDP

c = CDP(9223)
tabs = [t for t in c.list_targets()
        if t.get('type') == 'page' and 'xiaohongshu.com' in t.get('url', '')]
print('关前 tab 数:', len(tabs))
# 保留第一个，关掉其余（都是 dry 残留的编辑器页）
keep = tabs[0]['id'] if tabs else None
for t in tabs:
    if t['id'] == keep:
        continue
    try:
        c.send_browser('Target.closeTarget', {'targetId': t['id']})
        print('closed', t['id'][:16])
    except Exception as e:
        print('ERR', t['id'][:16], e)
left = [t for t in c.list_targets()
        if t.get('type') == 'page' and 'xiaohongshu.com' in t.get('url', '')]
print('关后 tab 数:', len(left))
