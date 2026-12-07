import sys, json, base64, time
sys.path.insert(0, 'scripts')
from cdp_core import CDP

c = CDP(9222)
tabs = [t for t in c.list_targets() if t.get('type') == 'page' and 'mp.weixin.qq.com' in t.get('url', '')]
print('公众号页数:', len(tabs))
if not tabs:
    sys.exit()
tid = tabs[0]['id']
c.connect_target(tid)
# 把该 target 激活+置前
try:
    c.send_browser('Target.activateTarget', {'targetId': tid})
except Exception as e:
    print('activateTarget:', e)
try:
    c.send('Page.bringToFront')
except Exception as e:
    print('bringToFront:', e)
time.sleep(1)
# 截图
r = c.send('Page.captureScreenshot', {'format': 'png'})
data = r.get('result', {}).get('data')
if data:
    open('tmp/_wechat_screen.png', 'wb').write(base64.b64decode(data))
    print('截图已存 tmp/_wechat_screen.png')
else:
    print('截图失败:', str(r)[:300])
