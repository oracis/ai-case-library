# -*- coding: utf-8 -*-
"""Betting Tips：草稿箱里的旧稿（10-25 建）原地更新标题+厚稿正文+封面并正式发表。

为什么不用 `publish_existing_draft`：它是按 `meta.json` 的标题在草稿箱里认亲，
而这篇要换新标题（“Betting Tips：每日赛事建议 App 的订阅账”），草稿箱里还是
旧标题（“Betting Tips：为足球、篮球、网球、美式足球和棒球”）⇒ 按标题认不上。
这里改用标题前缀「Betting Tips」唯一命中草稿 → `save_draft_api(pgc_id=gid,
send=True)`（更新与发表同一个端点）→ 回读已发表列表按新标题命中 → 落账。

用法：
  python -X utf8 scripts/_oneoff/tt_publish_existing_betting_20261220.py --dry
  python -X utf8 scripts/_oneoff/tt_publish_existing_betting_20261220.py --go
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import toutiao_publish as T

CID = "betting-tips"
DRY = "--dry" in sys.argv


def main():
    with open(os.path.join(T.OUT, CID, "meta.json"), encoding="utf-8") as f:
        meta = json.load(f)
    with open(os.path.join(T.OUT, CID, "article.html"), encoding="utf-8") as f:
        full = f.read()
    body_html = full.split("\n", 1)[1] if full.startswith("<h1>") else full
    print("本地稿：%s（%d 字）" % (meta["title"], len(meta.get("plain", ""))))

    sess = T.open_api_session()
    if not sess:
        print("✗ 编辑器页打不开（Chrome 没起/掉登录）")
        return 3
    cdp, tid = sess
    try:
        token = T.grab_anti_token(cdp)
        print("tt-anti-token：%s" % ("已取（%d 字符）" % len(token) if token else "没取到"))
        if not token:
            return 3
        raw = T.fetch_draft_api_raw(cdp) or []
        hits = [x for x in raw if "Betting Tips" in (x.get("title") or "")]
        print("草稿箱命中 %d 条：" % len(hits))
        for x in hits:
            print("   gid=%s | %s" % (x.get("gid"), x.get("title")))
        if len(hits) != 1:
            print("✗ 预期唯一命中，实际 %d 条 ⇒ 放弃（不新建第二份）" % len(hits))
            return 2
        gid = str(hits[0].get("gid"))
        if DRY:
            print("[dry] 将原地更新 gid=%s 并发表（save=1）" % gid)
            return 0
        cp = T.cover_path(CID)
        if not cp or not os.path.isfile(cp):
            print("✗ 没有本地封面（%s）⇒ 放弃，不裸发" % cp)
            return 2
        cu, curi, cmsg, wh = T.upload_cover_api(cdp, cp, token)
        if not cu:
            print("✗ 封面上传失败：%s ⇒ 放弃" % cmsg)
            return 2
        print("封面上传：✓ %s（%dx%d）" % (cu[-36:], wh[0], wh[1]))
        pid, msg = T.save_draft_api(cdp, meta["title"], body_html,
                                    pgc_id=gid, anti_token=token,
                                    cover=(cu, curi, cmsg, wh), send=True)
        print("API 发表：%s（pgc_id=%s）" % (msg, pid or "无"))
        if str(msg).startswith("code="):
            print("✗ 发表被拒：%s" % msg)
            return 2
        if not pid:
            print("✗ 没回 pgc_id，无法确认落到哪一篇")
            return 2
        if str(pid) != gid:
            print("⚠ 返回 pgc_id=%s ≠ 草稿 gid=%s（可能新发了一篇）" % (pid, gid))
        arts = T.fetch_published_articles(cdp, max_page=3) or []
        hit = [a for a in arts
               if (a.get("title") or "").strip() == meta["title"].strip()]
        if not hit:
            print("✗ 已发表列表里还没见到《%s》⇒ 不写台账，请稍后人工核对" % meta["title"])
            return 1
        print("已发表列表回读命中：%s" % json.dumps(
            [{"title": a.get("title"), "gid": a.get("gid")} for a in hit],
            ensure_ascii=False))
        T.mark_published_remote(CID, gid, "send_existing_draft:草稿箱旧稿原地更新标题+厚稿正文并发表")
        print("已落账：toutiao / %s published gid=%s" % (CID, gid))
        return 0
    finally:
        try:
            T.cleanup_probe_draft(cdp)
        except Exception as e:                          # noqa: BLE001
            print("[warn] 清理探针草稿异常：%s" % e)
        try:
            cdp.close_target(tid)
        except Exception:                               # noqa: BLE001
            pass


if __name__ == "__main__":
    sys.exit(main())
