# -*- coding: utf-8 -*-
"""阿里云已发布文章 1802095（20-0）换封面：旧首图误用公众号模板（「拆解海外 · 第 1 篇」）。

走已发布文章编辑入口 `/article/new/cloudnative?publish=<aid>`：
  开页 → 过滑块（人工）→ 确认正文带出 → 传新封面（文章图片 firstImg）
  → 点「发布文章」→ 确认框（真实点击）→ 可能二次滑块（人工）→ 等跳转。

默认 dry（只开页面确认正文带出 + 检查当前文章图片列表）；--go 才传图+提交。
"""
import argparse
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import yun_finalize as F   # noqa: E402

IMGS_JS = r"""(function(){
  var items = [].slice.call(document.querySelectorAll('.next-upload-list-item'));
  return JSON.stringify(items.map(function(it){
    var img = it.querySelector('img');
    return img ? (img.src || '') : '';
  }));
})()"""

DIAG_JS = r"""(function(){
  var vis = function(e){ return !!(e.offsetWidth || e.offsetHeight); };
  var btns = [].slice.call(document.querySelectorAll('button')).filter(vis)
    .map(function(b){ return (b.textContent||'').trim(); }).filter(Boolean).slice(0, 20);
  var dlg = [].slice.call(document.querySelectorAll('.next-dialog')).filter(vis)
    .map(function(d){ return [].slice.call(d.querySelectorAll('button'))
      .map(function(b){ return (b.textContent||'').trim(); }).join(','); });
  var cap = ''; var e = document.querySelector('.aliyunCaptcha-top');
  if (e) { var r = e.getBoundingClientRect(); cap = Math.round(r.width)+'x'+Math.round(r.height); }
  return JSON.stringify({href: location.href, btns: btns, dlg: dlg, cap: cap});
})()"""

CONFIRM_JS = """(function(){
  var cands = [].slice.call(document.querySelectorAll('.next-dialog button')).filter(function(b){
    var t = (b.textContent||'').trim();
    return (t === '确认' || t === '继续发布') && b.offsetParent !== null;
  });
  return cands[0] || null;
})()"""


def diag(cdp):
    try:
        return json.loads(cdp.eval(DIAG_JS) or "{}")
    except Exception:      # noqa: BLE001
        return {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--aid", default="1802095")
    ap.add_argument("--cover", default=os.path.join(ROOT, "out", "articles", "20-0-cover.png"))
    ap.add_argument("--go", action="store_true", help="真的传图并点发布")
    ap.add_argument("--captcha-wait", type=int, default=420)
    a = ap.parse_args()

    if not os.path.isfile(a.cover):
        raise SystemExit("封面文件不存在：" + a.cover)
    proc, cdp = F._connect(headed=True)
    try:
        url = "https://developer.aliyun.com/article/new/cloudnative?publish=%s" % a.aid
        print("打开编辑页:", url)
        cdp.open(url)
        cdp.ws.sock.settimeout(90)
        cdp.bws.sock.settimeout(90)
        time.sleep(12)
        F._wait_captcha(cdp, a.captcha_wait, where="（开编辑页时）")
        state = F._aliyun_content_state(cdp)
        print("  当前页：标题 %d 字 / 正文 %d 字" % (state["title"], state["body"]))
        if state["title"] == 0 or state["body"] == 0:
            raise SystemExit("✗ 已发布正文没带出来，停手（不点发布）")
        print("  改前文章图片:", (cdp.eval(IMGS_JS) or "")[:300])
        if not a.go:
            print("（dry，未传图）")
            return 0
        u = F.upload_image(cdp, a.cover)
        print("  传图结果:", u or "(空)")
        if not u:
            raise SystemExit("✗ 封面没传上，停手")
        time.sleep(1.5)
        print("  改后文章图片:", (cdp.eval(IMGS_JS) or "")[:300])

        # 点「发布文章」
        pos = F._pos_of(cdp, """
          [].filter.call(document.querySelectorAll('button'),
            function(e){ return (e.textContent||'').trim() === '发布文章'; })[0]""")
        if not isinstance(pos, dict):
            raise SystemExit("✗ 没找到「发布文章」按钮")
        print("  点「发布文章」@ %s,%s" % (pos["x"], pos["y"]))
        F._click_real(cdp, pos)
        time.sleep(3)
        print("  点击后:", diag(cdp))

        # 循环：确认框 / 滑块 / 跳转
        deadline = time.time() + 60 + a.captcha_wait
        clicked_confirm = 0
        warned = False
        while time.time() < deadline:
            d = diag(cdp)
            href = d.get("href") or ""
            if re.search(r"/article/%s" % a.aid, href):
                print("  ✅ 已跳转回文章页:", href)
                return 0
            if d.get("dlg"):
                p = F._pos_of(cdp, CONFIRM_JS)
                if isinstance(p, dict) and clicked_confirm < 6:
                    print("  确认框 → 真实点击 (%s,%s) 弹窗按钮=%s" % (p["x"], p["y"], d["dlg"]))
                    F._click_real(cdp, p)
                    clicked_confirm += 1
                    time.sleep(2.5)
                    continue
            cap = d.get("cap") or ""
            if cap and cap not in ("0x0", ""):
                if not warned:
                    print("  ⚠ 滑块弹出了（%s）：请在 9228 窗口里人工拖一下，脚本原地等" % cap)
                    warned = True
                F._wait_captcha(cdp, a.captcha_wait, where="（点发布后）")
                time.sleep(2)
                continue
            time.sleep(1.5)
        print("  最终状态:", diag(cdp))
        try:
            import base64
            dat = (cdp.send("Page.captureScreenshot", {"format": "png"}).get("result") or {}).get("data")
            if dat:
                open(os.path.join(ROOT, "tmp", "ali_cover_fix_stuck.png"), "wb").write(base64.b64decode(dat))
                print("  截图: tmp/ali_cover_fix_stuck.png")
        except Exception as e:      # noqa: BLE001
            print("  截图失败:", e)
        return 2
    finally:
        try:
            cdp.close()
        except Exception:      # noqa: BLE001
            pass


if __name__ == "__main__":
    sys.exit(main())
