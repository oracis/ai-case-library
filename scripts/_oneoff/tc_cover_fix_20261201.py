#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给腾讯云**已发布**文章重设封面（创作中心编辑页 write-new/<articleId>）。

为什么要单独一支：`yun_finalize.upload_image()` 是**阿里云**的「文章图片」路径；
腾讯云的封面是发布抽屉里的独立槽位
`input.img-cover-input`（accept="image/png, image/jpg, image/jpeg"），
落库后线上卡片缩略图换成 `developer.qcloudimg.com/http-save/...jpg`。

链路（9228 CDP，与草稿发布同一个 profile）：
  1) 打开 `https://cloud.tencent.com/developer/article/write-new/<aid>`
  2) 真实鼠标点「去发布」开抽屉（合成 click 腾讯云不认）
  3) `DOM.setFileInputFiles` 给 `input.img-cover-input` 塞图
  4) 轮询 `.editor-publish-drawer__img-cover` 是否还是 `is-empty` + 读 `.img-cover-img` 背景图
  5) 点抽屉底部发布按钮（`--go` 才点），提交后进审核
  6) 独立回读：创作中心文章卡片缩略图 background-image 换成新图

⚠ 改已发布文章会**重进审核**（腾讯云审核较严）。`--go` 前先看 dry 的按钮清单。

用法：
  python -X utf8 scripts/_oneoff/tc_cover_fix_20261201.py --aid 2798210 --case aesty
  ... --go
"""
import argparse
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
           "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)
os.environ.setdefault("NO_PROXY", "*")

import yun_draft_cdp as Y            # noqa: E402
import yun_finalize as YJ            # noqa: E402

EDIT_URL = "https://cloud.tencent.com/developer/article/write-new/%s"

JS_COVER_STATE = r"""(function(){
  var slot = document.querySelector('.editor-publish-drawer__img-cover');
  if (!slot) return 'no-slot';
  var empty = slot.className.indexOf('is-empty') >= 0;
  var im = slot.querySelector('.img-cover-img');
  var bg = im ? (getComputedStyle(im).backgroundImage || '') : '';
  return JSON.stringify({empty: empty, bg: bg.slice(0, 220)});
})()"""

JS_BUTTONS = r"""(function(){
  var d = document.querySelector('.editor-publish-drawer') || document.body;
  return JSON.stringify([].slice.call(d.querySelectorAll('button,[role=button],a,span,div'))
    .filter(function(e){ return e.offsetParent !== null; })
    .map(function(e){ return {t:(e.textContent||'').trim(), c:e.className, tag:e.tagName}; })
    .filter(function(o){ return o.t && o.t.length <= 8; })
    .slice(0, 40));
})()"""


def open_drawer(cdp, log=print):
    pos = YJ._pos_of(cdp, """
      [].filter.call(document.querySelectorAll('button,[role=button],a,span,div'),
        function(e){ return e.offsetParent !== null
          && (e.textContent||'').trim() === '去发布'; })[0]""")
    if not isinstance(pos, dict):
        return "NOT_FOUND"
    YJ._click_real(cdp, pos)
    time.sleep(6)
    return "ok" if cdp.eval("!!document.querySelector('.editor-publish-drawer')") else "NO_DRAWER"


def feed_cover(cdp, cover, log=print):
    """挂封面。**必须走 YJ.inject_cover**（页内构造 File 赋给 input.files）。

    🚨 2026-12-01 实测：`DOM.setFileInputFiles` 对这个隐藏 input 返回成功
      但什么都不做（files.length 恒 0、封面区毫无变化）——与 11-03 同型，
      `yun_finalize.inject_cover` 的 docstring 早写过这条，别再造一次。
    ⚠ 判据只能看封面区 `img.src`，不能看 `is-empty` class（设好了仍然是 is-empty）。
    ⚠ state=`staged`（blob:/裁剪框）是正常态：正式上传发生在「确认发布」那一刻。
    """
    state, info = YJ.inject_cover(cdp, cover)
    log("  inject_cover → %s（%s）" % (state, str(info)[:90]))
    if state in ("landed", "staged"):
        return state, ""
    return "", str(info)


def click_publish(cdp, log=print):
    """抽屉底部的「确认发布」（文案实测为「确认发布」，别点「存草稿」）。"""
    box = cdp.eval(r"""(function(){
      var d = document.querySelector('.editor-publish-drawer') || document.body;
      var all = [].slice.call(d.querySelectorAll('button,[role=button]')).filter(function(e){
        return e.offsetParent !== null && /^(确认发布|发布)$/.test((e.textContent||'').trim()); });
      if (!all.length) return '';
      var b = all[all.length - 1], r = b.getBoundingClientRect();
      return JSON.stringify({x: r.left + r.width/2, y: r.top + r.height/2, cls: b.className,
                             t: (b.textContent||'').trim()});
    })()""")
    if not box:
        return "NOT_FOUND"
    import json as _json
    b = _json.loads(box)
    log("  发布按钮：「%s」class=%s" % (b.get("t"), b.get("cls")))
    YJ._click_real(cdp, {"x": b["x"], "y": b["y"]})
    time.sleep(12)
    log("  页面提示：%s" % str(cdp.eval(
        "document.body.innerText.replace(/\\s+/g,'|').slice(0,240)"))[:240])
    return "clicked"


def card_cover(cdp, aid):
    """创作中心文章列表里该文的卡片缩略图 background-image。"""
    cdp.open("https://cloud.tencent.com/developer/creator/article")
    time.sleep(12)
    js = r"""(function(){
      var as = [].slice.call(document.querySelectorAll('a'));
      var hit = null;
      for (var i=0;i<as.length;i++){
        if ((as[i].getAttribute('href')||'').indexOf('/article/%s') > -1) { hit = as[i]; break; }
      }
      if (!hit) return 'NO_CARD';
      var n = hit, bg = '';
      for (var k=0;k<8 && n;k++){
        var cand = [].slice.call(n.querySelectorAll('[style*=background]'));
        for (var j=0;j<cand.length;j++){
          var s = getComputedStyle(cand[j]).backgroundImage || '';
          if (s && s !== 'none') { bg = s; break; }
        }
        if (bg) break;
        n = n.parentElement;
      }
      return bg.slice(0, 300) || 'NO_BG';
    })()""" % aid
    return str(cdp.eval(js))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--aid", required=True)
    ap.add_argument("--case", required=True)
    ap.add_argument("--cover", default="")
    ap.add_argument("--go", action="store_true")
    a = ap.parse_args()
    cover = a.cover or os.path.join(ROOT, "out", "toutiao", a.case, "cover.png")
    if not os.path.isfile(cover):
        raise SystemExit("✗ 封面源图不存在 %s" % cover)

    proc, cdp = Y._connect()
    print("9228 %s" % ("复用常驻" if proc is None else "新起"))
    try:
        cdp.open(EDIT_URL % a.aid)
        time.sleep(14)
        here = str(cdp.eval("location.href"))
        if a.aid not in here:
            raise SystemExit("✗ 编辑页没打开（%s）" % here[:90])
        title = str(cdp.eval(
            "(document.querySelector('textarea[placeholder=请输入标题]')||{}).value||''"))
        print("文章 %s「%s」" % (a.aid, title[:50]))

        st = open_drawer(cdp)
        print("开抽屉：%s" % st)
        if st != "ok":
            return 1
        print("封面槽现值：src=%s" % (YJ._cover_src(cdp) or "（空）"))
        if not a.go:
            print("抽屉按钮：%s" % str(cdp.eval(JS_BUTTONS))[:500])
            print("[dry] 未上传未提交。加 --go 执行。")
            return 0

        got, err = feed_cover(cdp, cover)
        if err:
            print("✗ %s" % err)
            return 1
        print("✓ 封面已挂上（%s）：%s" % (got, str(YJ._cover_src(cdp))[:160]))
        print("发布：%s" % click_publish(cdp))
        print("① 回读封面 src：%s" % (YJ._cover_src(cdp) or "（空）")[:180])
        print("② 回读卡片缩略图：%s" % card_cover(cdp, a.aid)[:220])
        return 0
    finally:
        try:
            cdp.bws.close()
        except Exception:                                     # noqa: BLE001
            pass
        if proc:
            proc.terminate()


if __name__ == "__main__":
    sys.exit(main())
