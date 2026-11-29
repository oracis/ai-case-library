# -*- coding: utf-8 -*-
"""删掉误建的 nitra 阿里云草稿副本（--dry 误建的第二份 aid=1738821）。

背景：yun_draft_cdp.py 的 --dry 只是「不落账」，仍会真建草稿。
第一次建稿 aid=1737898（已落账 longtail_sync + db），第二次 --dry 误建 1738821。
本脚本只删标题匹配 nitra 且 aid != 1737898 的草稿，保留已落账那份。
默认只读；--apply 才真删；删完重新拉全量回读。

用法：
  python scripts/_oneoff/yun_delete_nitra_dup.py            # 只读
  python scripts/_oneoff/yun_delete_nitra_dup.py --apply    # 真删
"""
import os
import sys
import json

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import yun_draft_cdp as Y            # noqa: E402

EP_LIST = "/developer/api/articleDraft/listDraft?pageSize=30&pageNum=1"
EP_DEL = "/developer/api/articleDraft/deleteDraft?aid=%s"
KEEP_AID = 1737898
TITLE_KEY = "Nitra"


def fetch_all(cdp):
    r = cdp.eval("""
fetch(%s, {credentials:"include"})
  .then(function(x){return x.text().then(function(t){return x.status+"|"+t;});})
  .catch(function(e){return "ERR|"+e;})""" % json.dumps(EP_LIST))
    if not isinstance(r, str) or not r[0].isdigit():
        raise RuntimeError("listDraft 失败: %s" % str(r)[:160])
    _, _, payload = r.partition("|")
    rows = json.loads(payload).get("data") or []
    if isinstance(rows, dict):
        rows = rows.get("list") or rows.get("records") or []
    seen, out = set(), []
    for x in rows:
        aid = int(x.get("aid") or 0)
        if aid in seen:
            continue
        seen.add(aid)
        out.append(x)
    return out


def delete_ali(cdp, aid):
    r = cdp.eval("""
fetch(%s, {credentials:"include"})
  .then(function(x){return x.text().then(function(t){return x.status+"|"+t;});})
  .catch(function(e){return "ERR|"+e;})""" % json.dumps(EP_DEL % aid))
    if not isinstance(r, str):
        return "BAD_RESP"
    _, _, payload = r.partition("|")
    try:
        d = json.loads(payload)
    except Exception:
        return "JSON_FAIL %s" % payload[:100]
    return "success=%s code=%s %s" % (
        d.get("success"), d.get("code"), str(d.get("message") or "")[:40])


def main():
    apply = "--apply" in sys.argv
    proc, cdp = Y._connect()
    try:
        # Y._connect() 只起端口不 attach ⇒ 先 open 一个 aliyun 页面 attach，否则 eval 的 ws 为 None
        import time
        cdp.open("https://developer.aliyun.com/article/new#/")
        time.sleep(6)
        href = str(cdp.eval("location.href") or "")
        if "account.aliyun.com" in href or "/login" in href:
            print("LOGIN_REQUIRED", href[:160])
            return 3
        rows = fetch_all(cdp)
        print("草稿箱共 %d 条" % len(rows))
        nitra = [x for x in rows if TITLE_KEY in (x.get("title") or "")]
        print("标题含 %s 的草稿 %d 条：" % (TITLE_KEY, len(nitra)))
        for x in nitra:
            print("  aid=%s | %s" % (x.get("aid"), x.get("title")))
        targets = [x for x in nitra if int(x.get("aid") or 0) != KEEP_AID]
        print("待删（保留 aid=%s）：%d 条" % (KEEP_AID, len(targets)))
        for x in targets:
            print("   → %s" % x.get("aid"))
        if not apply:
            print("（只读）加 --apply 才真删")
            return 0
        for x in targets:
            aid = x.get("aid")
            print("删 %s: %s" % (aid, delete_ali(cdp, aid)))
        rows2 = fetch_all(cdp)
        nitra2 = [x for x in rows2 if TITLE_KEY in (x.get("title") or "")]
        print("回读：草稿箱共 %d 条，nitra %d 条" % (len(rows2), len(nitra2)))
        for x in nitra2:
            print("   aid=%s | %s" % (x.get("aid"), x.get("title")))
        return 0
    finally:
        try:
            cdp.bws.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
