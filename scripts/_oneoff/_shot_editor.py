import sys, base64, time
sys.path.insert(0, 'scripts')
from cdp_core import CDP

c = CDP(9222)
tabs = [t for t in c.list_targets() if t.get('type') == 'page' and 'appmsg_edit' in t.get('url', '')]
print('编辑器页数:', len(tabs))
if not tabs:
    # fallback: 任意公众号页
    tabs = [t for t in c.list_targets() if t.get('type') == 'page' and 'mp.weixin.qq.com' in t.get('url', '')]
if not tabs:
    sys.exit()
tid = tabs[0]['id']
c.connect_target(tid)
r = c.send('Page.captureScreenshot', {'format': 'png'})
data = r.get('result', {}).get('data')
if data:
    open('tmp/_wechat_editor.png', 'wb').write(base64.b64decode(data))
    print('截图已存 tmp/_wechat_editor.png')
else:
    print('截图失败:', str(r)[:300])
