# -*- coding: utf-8 -*-
"""小红书 fastwrite.io 公开页双回读 + note_id 单条回填。

同进程起有头 9223 → user/posted 回读 note_id → 浏览器打开公开页读正文
→ 只有「列表命中 + 公开页正文命中」才回填 note_id（db 单条 UPDATE + JSON 单条改）。
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
          "ALL_PROXY", "all_proxy"):
    os.environ.pop(k, None)
os.environ["CHROME_HEADED"] = "1"

import wechat_publish as wp  # noqa: E402
import chrome_cdp_launch as L  # noqa: E402
import xhs_publish as X  # noqa: E402
import xhs_webapi as W  # noqa: E402
from atomicio import write_json  # noqa: E402

CID = "fastwrite-io"
TITLE = "fastwrite.io：提升学术写作"
KW = ["fastwrite", "学术", "AI", "写作"]


def main():
    wp._autostart_chrome_if_needed(X.PUB_PORT, profile=L.PLAT_PROFILE)
    cdp, _page = W.connect()
    if cdp is None:
        raise SystemExit("✗ 9223 上没有 creator 页面")
    notes, _ = W.posted_notes(pages=30, page_size=30, cdp=cdp)
    hits = [n for n in notes if "fastwrite" in (n.get("title") or "").lower()]
    print("已发布 %d 条，命中 %d 条" % (len(notes), len(hits)))
    if len(hits) != 1:
        raise SystemExit("✗ 命中数不是 1，停止（不回填）")
    n = hits[0]
    nid = n.get("note_id") or n.get("id") or ""
    print("note_id=%s title=%s time=%s" % (nid, n.get("title"), n.get("time")))
    print("原始字段: %s" % json.dumps(n, ensure_ascii=False)[:1200])
    if not nid:
        raise SystemExit("✗ note_id 为空，停止")
    try:
        cdp.close_target(cdp.tid)
    except Exception:
        pass

    xsec = n.get("xsec_token") or n.get("xsecToken") or ""
    url = "https://www.xiaohongshu.com/explore/%s" % nid
    if xsec:
        url += "?xsec_token=%s&xsec_source=pc_user" % xsec
    c = wp.CDP(X.PUB_PORT)
    tid = c.new_target(url)["id"]
    if not c.connect_target(tid):
        raise SystemExit("✗ 公开页打不开")
    time.sleep(15)
    txt = c.eval("document.body.innerText", refresh_context=True) or ""
    html = c.eval("document.documentElement.outerHTML", refresh_context=True) or ""
    print("URL=%s" % (c.eval("location.href") or "")[:160])
    print("title=%s" % (c.eval("document.title") or "")[:120])
    print("公开页 innerText %d 字 / HTML %d 字" % (len(txt), len(html)))
    print(txt[:500].replace("\n", " | "))
    # SPA 正文常在 HTML 里但 innerText 尚未渲染；两路都认
    hit_text = all(k.lower() in txt.lower() for k in KW)
    hit_html = all(k.lower() in html.lower() for k in KW)
    print("关键词命中 innerText=%s html=%s" % (hit_text, hit_html))
    miss = [] if (hit_text or hit_html) else KW
    try:
        c.close_target(tid)
    except Exception:
        pass
    if miss:
        raise SystemExit("✗ 公开页关键词未命中：%s（不回填）" % miss)
    print("✓ 公开页正文回读通过：%s" % KW)

    # 回填：db 单条 UPDATE（remote_id 空 → nid），JSON 单条改
    import sqlite3
    db = os.path.join(ROOT, "data", "ledger.db")
    con = sqlite3.connect(db)
    try:
        cur = con.execute(
            "update platform_posts set remote_id=?, url=?, updated_at=? "
            "where case_id=? and platform='xhs' and state='published' "
            "and remote_id=''",
            (nid, url, time.strftime("%Y-%m-%d %H:%M"), CID))
        if cur.rowcount != 1:
            con.rollback()
            raise SystemExit("✗ db 回填 rowcount=%s（期望 1）" % cur.rowcount)
        con.commit()
    finally:
        con.close()
    xj = os.path.join(ROOT, "data", "xhs_published.json")
    x = json.load(open(xj, encoding="utf-8"))
    for rec in x:
        if str(rec.get("id", "")).lower() == CID:
            rec["note_id"] = nid
            rec["url"] = url
            rec["note"] = str(rec.get("note", "")) + "｜公开页正文回读通过，note_id 已回填"
    write_json(xj, x)
    print("✓ note_id 已回填 db + JSON：%s" % nid)
    return 0


if __name__ == "__main__":
    sys.exit(main())
