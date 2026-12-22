"""改头条【已发表】图文封面 / 标题（稳定名复用）。

复用 toutiao_publish 的 retitle 编辑页路径 + upload_cover 图库面板：
  打开 ?pgc_id= 编辑页 → 读旧封面 src → 换封面（或改标题）→ 点发布 →
  重开编辑页回读封面 src / 标题（确认线上落库）+ 已发列表按标题命中。

用法:
  python -X utf8 scripts/_oneoff/toutiao_published_recover.py <pgc_id> <cover.png> [--dry]
  python -X utf8 scripts/_oneoff/toutiao_published_recover.py <pgc_id> --retitle "新标题"
"""
import argparse
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import toutiao_publish as T
import wechat_publish as wp

COVER_JS = ("(function(){var i=document.querySelector('.article-cover-img-wrap img')"
            "||document.querySelector('.article-cover img');"
            "return i?i.src:'';})()")


def cover_upload_ready(li_src, disabled):
    """图库面板上传完成判据：线上 URL（非 blob 预览）+ 确定按钮可用。

    2026-12-22 事故：只等 imgs 增加就点选，拿到 blob 预览、确定按钮 disabled，
    假成功后发出去仍是旧封面。
    """
    return bool(li_src) and not str(li_src).startswith("blob:") \
        and str(disabled) == "false"


def cover_sha_from_url(cover_url):
    """从头条封面 URL 取 16 位以上 hex sha（用于审核通过后判定封面已换）。"""
    import re
    m = re.search(r"tos-cn-i-[^/]+/([0-9a-f]{16,})", str(cover_url or ""))
    return m.group(1) if m else ""


def retitle_ok(title2, target, idx):
    """改标题成功判据：编辑页回读一致 + 已发表列表按标题命中，缺一不可。"""
    want = (target or "").strip()
    return bool(want) and title2.strip() == want and title2 in idx


def cover_changed(live, old_src):
    """换封面成功判据：线上回读有值且不同于旧图 src。"""
    return bool(live) and live != old_src


def _open_editor(cdp, gid):
    url = "https://mp.toutiao.com/profile_v4/graphic/publish?pgc_id=%s" % gid
    tid = cdp.new_target(url)["id"]
    box = wp.CDP(T.CDP_PORT)
    box.connect_target(tid)
    T._check_login(box)
    cur = ""
    for _ in range(24):
        time.sleep(1.5)
        cur = str(box.eval("(function(){var e=document.querySelector(%s);"
                           "return e?e.value:'';})()"
                           % __import__("json").dumps(T._SEL_TT_TITLE)) or "")
        if cur.strip():
            break
    return box, tid, cur.strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("gid")
    ap.add_argument("cover", nargs="?")
    ap.add_argument("--retitle", help="把编辑页标题改成此值并点发布")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--probe-upload", action="store_true")
    ap.add_argument("--readback", action="store_true")
    ap.add_argument("--wait-cover", help="旧封面 sha，轮询到 CoverImage 变化为止")
    a = ap.parse_args()
    cp = os.path.abspath(a.cover) if a.cover else ""
    if not a.retitle and not os.path.isfile(cp) and not (
            a.probe or a.probe_upload or a.readback or a.wait_cover):
        raise SystemExit("封面不存在: %s" % cp)

    cdp = wp.CDP(T.CDP_PORT)
    if a.wait_cover:
        import json as _json
        import re
        old_sha = a.wait_cover
        for i in range(30):
            tid = cdp.new_target(T.TT_ARTICLES_PAGE)["id"]
            box = wp.CDP(T.CDP_PORT)
            box.connect_target(tid)
            try:
                import ui_wait as W
                W.wait_js(box, "document.readyState==='complete'", 4.0, gap=0.2)
                box.send("Page.navigate", {"url": T._article_api_url(0, 1)})
                txt = ""
                for _ in range(20):
                    time.sleep(0.3)
                    txt = str(box.eval("(document.body.innerText||'')") or "")
                    if txt.startswith("{"):
                        break
                d = _json.loads(txt)
                cover_url, status = "", ""
                for it in d.get("data") or []:
                    t = T._extract_article_title(it)
                    if "VVVVVV" in t:
                        ex = ((it.get("assembleCell") or {}).get("itemCell") or {}).get("extra") or {}
                        oc = _json.loads(ex.get("origin_content") or "{}")
                        aa = oc.get("ArticleAttr") or {}
                        cover_url = (aa.get("CoverImage") or {}).get("ImageURL") or ""
                        status = aa.get("StatusDesc") or ""
                        break
                sha = cover_sha_from_url(cover_url)
                print("[%d] status=%s cover_sha=%s" % (i, status, sha[:16]), flush=True)
                if sha and not sha.startswith(old_sha):
                    print("✅ 审核通过，封面已换成新图: %s" % cover_url[:160])
                    return
            finally:
                cdp.close_target(tid)
            time.sleep(10)
        print("⚠ 等待 5 分钟封面仍未更新")
        return
    if a.readback:
        import json
        tid = cdp.new_target(T.TT_ARTICLES_PAGE)["id"]
        box = wp.CDP(T.CDP_PORT)
        box.connect_target(tid)
        try:
            import ui_wait as W
            W.wait_js(box, "document.readyState==='complete'", 4.0, gap=0.2)
            box.send("Page.navigate", {"url": T._article_api_url(0, 1)})
            txt = ""
            for _ in range(20):
                time.sleep(0.3)
                txt = str(box.eval("(document.body.innerText||'')") or "")
                if txt.startswith("{"):
                    break
            d = json.loads(txt)
            for it in d.get("data") or []:
                t = T._extract_article_title(it)
                if "VVVVVV" in t:
                    print("HIT:", t)
                    print("RAW:", json.dumps(it, ensure_ascii=False)[:3000])
                    break
            else:
                print("未在第1页命中")
        finally:
            cdp.close_target(tid)
        return
    box, tid, title = _open_editor(cdp, a.gid)
    try:
        old_src = str(box.eval(COVER_JS) or "")
        print("编辑页标题: %s" % title[:60])
        print("旧封面 src: %s" % old_src[:160])
        if a.probe:
            import json
            probe_js = """(function(){
              var out={};
              out.cover_cls=[].slice.call(document.querySelectorAll('[class*=cover]')).slice(0,25).map(function(e){return e.className+'|'+e.tagName+'|'+(e.innerText||'').slice(0,40);});
              out.imgs=[].slice.call(document.querySelectorAll('.article-cover img')).map(function(e){
                return (e.parentElement?e.parentElement.className:'')+'|'+e.className+'|'+e.getAttribute('src').slice(0,160);});
              return JSON.stringify(out);
            })()"""
            print("PROBE:", box.eval(probe_js)[:3000])
            return
        if a.probe_upload:
            import json
            st = lambda: json.loads(box.eval(T._COVER_STATE) or "{}")
            print("初始 state:", st())
            r1 = T._click_selector(box, ".article-cover-img-replace", 2.0, 6)
            print("点 .article-cover-img-replace:", r1)
            time.sleep(2)
            print("点后 state:", st())
            node = T._panel_file_input(box)
            print("panel file input:", node)
            if node:
                box.send("DOM.setFileInputFiles", {"files": [cp], "nodeId": node})
                for i in range(20):
                    time.sleep(1.5)
                    s = st()
                    li_src = str(box.eval("""(function(){var e=document.querySelector('.upload-image-panel .image-list li img');return e?e.getAttribute('src'):'';})()""") or "")
                    dis = str(box.eval("""(function(){var e=document.querySelector('.upload-image-panel .confirm-btns button.byte-btn-primary');return e?String(e.disabled):'?';})()""") or "")
                    print("  [%d] state=%s src=%s disabled=%s" % (i, s, li_src[:80], dis))
                    if cover_upload_ready(li_src, dis):
                        break
                detail = """(function(){
                  var li=[].slice.call(document.querySelectorAll('.upload-image-panel .image-list li')).map(function(e){return e.className+'|'+((e.querySelector('img')||{}).src||'').slice(0,120);});
                  var bt=[].slice.call(document.querySelectorAll('.upload-image-panel .confirm-btns button')).map(function(e){var b=e.getBoundingClientRect();return e.className+'|'+e.innerText+'|disabled='+e.disabled+'|'+JSON.stringify({x:b.x,y:b.y,w:b.width,h:b.height});});
                  return JSON.stringify({li:li,bt:bt,tail:(document.querySelector('.upload-image-panel')||{}).innerText.slice(-200)});
                })()"""
                print("点选前 detail:", box.eval(detail)[:1200])
                r3 = T._click_selector(box,
                    ".upload-image-panel .image-list li.pic-select-image-item-wrap", 1.5, 8)
                print("点选图片:", r3)
                print("点选后 detail:", box.eval(detail)[:1200])
                r4 = T._click_selector(box,
                    ".upload-image-panel .confirm-btns button.byte-btn-primary", 2.0, 8)
                print("点确定:", r4)
                time.sleep(3)
                print("最终 state:", st())
                print("最终 detail:", box.eval(detail)[:1200])
                print("最终封面 src:", str(box.eval(COVER_JS) or "")[:160])
            return
        if a.dry:
            print("[dry] 不换图、不发布")
            return
        if a.retitle:
            import json as _json
            new_t = a.retitle.strip()
            title_js = ("(function(){var e=document.querySelector(%s);"
                        "return e?e.value:'';})()"
                        % _json.dumps(T._SEL_TT_TITLE))
            print("目标新标题: %s" % new_t)
            r = T._replace_textarea(box, T._SEL_TT_TITLE, new_t)
            if r != "ok":
                raise SystemExit("改标题失败: %s" % r)
            now = str(box.eval(title_js) or "").strip()
            if now != new_t:
                raise SystemExit("编辑器标题回读不一致: %r" % now)
            pos = T._button_pos(box, "发布")
            if not pos:
                raise SystemExit("找不到「发布」按钮")
            T._click_pos(box, pos)
            time.sleep(6)
            for label in ("确定", "确认发布", "发布"):
                p2 = T._button_pos(box, label)
                if p2:
                    T._click_pos(box, p2)
                    time.sleep(4)
                    break
            time.sleep(5)
        else:
            # 自己走完整替换流程：upload_cover 只在 imgs>before 时就点选，
            # 那时图还是 blob 预览、确定按钮 disabled，会假成功（见 2026-12-22）。
            if not T._click_selector(box, ".article-cover-add", 2.0, 4):
                if not T._click_selector(box, ".article-cover-img-replace", 2.0, 6):
                    raise SystemExit("找不到封面替换入口")
            node = T._panel_file_input(box)
            if not node:
                raise SystemExit("找不到图库面板 file input")
            box.send("DOM.setFileInputFiles", {"files": [cp], "nodeId": node})
            li_src_js = ("(function(){var e=document.querySelector("
                         "'.upload-image-panel .image-list li img');"
                         "return e?e.getAttribute('src'):'';})()")
            dis_js = ("(function(){var e=document.querySelector("
                      "'.upload-image-panel .confirm-btns button.byte-btn-primary');"
                      "return e?String(e.disabled):'?';})()")
            ready = False
            for i in range(24):
                time.sleep(1.5)
                li_src = str(box.eval(li_src_js) or "")
                dis = str(box.eval(dis_js) or "")
                if cover_upload_ready(li_src, dis):
                    print("  [%d] 上传完成: %s" % (i, li_src[:120]))
                    ready = True
                    break
            if not ready:
                raise SystemExit("封面上传 36s 未完成，拒绝点发布")
            if not T._click_selector(box,
                    ".upload-image-panel .image-list li.pic-select-image-item-wrap",
                    1.5, 8):
                raise SystemExit("点选图片失败")
            if not T._click_selector(box,
                    ".upload-image-panel .confirm-btns button.byte-btn-primary",
                    2.0, 8):
                raise SystemExit("点确定失败")
            time.sleep(3)
            new_src = str(box.eval(COVER_JS) or "")
            print("编辑器新封面 src: %s" % new_src[:160])
            if not new_src or new_src == old_src:
                raise SystemExit("编辑器封面 src 没变，拒绝点发布")
            pos = T._button_pos(box, "发布")
            if not pos:
                raise SystemExit("找不到「发布」按钮")
            T._click_pos(box, pos)
            time.sleep(6)
            for label in ("确定", "确认发布", "发布"):
                p2 = T._button_pos(box, label)
                if p2:
                    T._click_pos(box, p2)
                    time.sleep(4)
                    break
            time.sleep(5)
    finally:
        try:
            cdp.close_target(tid)
        except Exception:  # noqa: BLE001
            pass

    # 重开编辑页回读线上封面（按 sha/文件名比对）
    box2, tid2, title2 = _open_editor(cdp, a.gid)
    try:
        live = str(box2.eval(COVER_JS) or "")
        print("回读线上封面 src: %s" % live[:160])
        print("回读标题: %s" % title2[:60])
    finally:
        try:
            cdp.close_target(tid2)
        except Exception:  # noqa: BLE001
            pass
    idx = T.published_index(cdp)
    print("已发表列表命中: %s" % (title2 in idx))
    if a.retitle:
        ok = retitle_ok(title2, a.retitle, idx)
        print("✅ 标题已改：%s" % title2 if ok else "⚠ 标题未生效，需等审核或人工复核")
    elif cover_changed(live, old_src):
        print("✅ 封面已换（线上编辑页 src 不同于旧图）")
    else:
        print("⚠ 回读未确认封面变化，需人工复核")


if __name__ == "__main__":
    main()
