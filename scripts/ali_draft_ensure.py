#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阿里云建稿前的双重查重：台账 + 平台草稿箱，返回可复用的 aid。

为什么需要（2026-12-02）
------------------------
`yun_draft_cdp.create_aliyun()` 只在**建完之后**按标题回读 aid，不在建之前查
「这个标题是不是已经有草稿」。于是「建稿成功但记账失败」（崩在中间 / --dry
只建不记）会让台账为空、平台却有草稿 ⇒ 下一次再建就是第二份（11-01
trustmrr、11-19 getdavid 同型）。

本脚本把查重固化成代码，输出三种结果，供上层（人或定时任务）判断：

    REUSE:<aid>           找到可复用草稿（来源写在同一行 detail）
    CREATE                台账和平台都没有 ⇒ 可以安全新建
    BLOCKED:<reason>      查不了平台（登录态掉/接口失败）⇒ 不许盲目新建

用法
----
    python scripts/ali_draft_ensure.py --case 3dplotter \
        --title '六边形战棋怎么算：读韦诺之战的地形规则'
    python scripts/ali_draft_ensure.py ... --write-back   # 平台命中时补台账

⛔ 只读为主：默认不改任何文件；只有 --write-back 且平台命中时才单条补台账。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from cdp_core import close_tab  # noqa: E402  先关 tab 再关 WS 单一源

YUN_FINALIZE = os.path.join(ROOT, "data", "yun_finalize.json")
LONGTAIL = os.path.join(ROOT, "data", "longtail_sync.json")
LIST_DRAFT_EP = "/developer/api/articleDraft/listDraft?pageSize=30&pageNum=1"


def _read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def check_ledger(case):
    """查本地台账：yun_finalize.al_draft + longtail_sync 的 draftId。

    返回 (aid, source)；都没有返回 ("", "")。
    真值以 db 为准，但两朵云建稿脚本会双写这两个 JSON，查它们足够判「记过没」。
    """
    d = _read_json(YUN_FINALIZE, {}) or {}
    rec = d.get(case) or {}
    aid = str(rec.get("al_draft") or "").strip()
    if aid and aid != "0":
        return aid, "yun_finalize"

    ls = _read_json(LONGTAIL, {}) or {}
    hits = []
    for key, val in ls.items():
        if not isinstance(val, dict) or val.get("case") != case:
            continue
        did = ((val.get("platforms") or {}).get("aliyun") or {}).get("draftId")
        if did:
            hits.append(str(did))
    if hits:
        # 同名多条时取最大 aid（最新建的），与 yun_draft_cdp._aliyun_find_draft 同口径
        try:
            return max(hits, key=lambda x: int(x)), "longtail_sync"
        except ValueError:
            return hits[-1], "longtail_sync"
    return "", ""


def check_platform(title):
    """查平台草稿箱。返回 (aid, blocked_reason)。

    aid 非空 ⇒ 命中；blocked_reason 非空 ⇒ 查不了（登录态/接口），上层必须停。
    """
    try:
        import yun_draft_cdp as Y
    except Exception as e:                                  # noqa: BLE001
        return "", "import yun_draft_cdp 失败: %s" % e

    proc, cdp = Y._connect()
    try:
        cdp.open("https://developer.aliyun.com/article/new#/")
        time.sleep(5)
        href = str(cdp.eval("location.href") or "")
        if "account.aliyun.com" in href or "/login" in href:
            return "", "LOGIN_REQUIRED: %s" % href[:120]

        r = cdp.eval("""
fetch(%s, {credentials:"include"})
  .then(function(x){return x.text().then(function(t){return x.status+"|"+t;});})
  .catch(function(e){return "ERR|"+e;})""" % json.dumps(LIST_DRAFT_EP))
        if not isinstance(r, str) or r.startswith("ERR|"):
            return "", "FETCH_FAIL: %s" % str(r)[:160]
        status, _, payload = r.partition("|")
        if status != "200":
            return "", "HTTP_%s: %s" % (status, payload[:120])
        try:
            data = (json.loads(payload).get("data") or [])
        except Exception as e:                              # noqa: BLE001
            return "", "BAD_JSON: %s" % e
        if isinstance(data, dict):
            data = data.get("list") or data.get("records") or []
        hit = [x for x in data if isinstance(x, dict)
               and (x.get("title") or "").strip() == title.strip()]
        if not hit:
            return "", ""
        aids = [int(x.get("aid") or 0) for x in hit if x.get("aid")]
        return (str(max(aids)) if aids else ""), ""
    finally:
        try:
            try:
                close_tab(cdp)
            except Exception:                                  # noqa: BLE001  先关 tab 再关 WS；关 tab 失败不阻断 WS 关闭
                pass
            cdp.bws.close()
        except Exception:                                   # noqa: BLE001  关 WS 失败不阻断清理
            pass
        if proc is not None:
            try:
                proc.terminate()
            except Exception:                               # noqa: BLE001  结束临时 Chrome 失败不阻断清理
                pass


def write_back(case, aid, title):
    """平台命中但台账没记时，单条补进 yun_finalize.json（不整本重建）。"""
    d = _read_json(YUN_FINALIZE, {}) or {}
    rec = d.get(case) or {}
    rec["al_draft"] = str(aid)
    rec.setdefault("note", "")
    rec["note"] = (rec["note"] + "｜11-02 平台草稿箱查重认领（标题精确命中）").strip("｜")
    rec["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    d[case] = rec
    with open(YUN_FINALIZE, "w", encoding="utf-8", newline="") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    # 长尾台账也补一条，与建稿脚本双写口径一致
    ls = _read_json(LONGTAIL, {}) or {}
    key = "%s-%s-draft-reuse" % (case, time.strftime("%Y-%m-%d"))
    ls[key] = {"case": case, "title": title,
               "platforms": {"aliyun": {"ok": True, "draftId": str(aid)}},
               "via": "ali_draft_ensure", "ts": time.strftime("%Y-%m-%d %H:%M:%S")}
    with open(LONGTAIL, "w", encoding="utf-8", newline="") as f:
        json.dump(ls, f, ensure_ascii=False, indent=2)
    return key


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--case", required=True)
    ap.add_argument("--title", required=True, help="平台草稿标题（精确匹配）")
    ap.add_argument("--write-back", action="store_true",
                    help="平台命中时把 aid 补进台账（默认只读）")
    a = ap.parse_args(argv)

    aid, source = check_ledger(a.case)
    if aid:
        print("REUSE:%s detail=台账命中(%s)" % (aid, source))
        return 0

    aid, blocked = check_platform(a.title)
    if blocked:
        print("BLOCKED:%s" % blocked)
        return 3
    if aid:
        if a.write_back:
            key = write_back(a.case, aid, a.title)
            print("REUSE:%s detail=平台草稿箱命中,已补台账(%s)" % (aid, key))
        else:
            print("REUSE:%s detail=平台草稿箱命中(未补台账,加 --write-back 可补)" % aid)
        return 0

    print("CREATE detail=台账与平台草稿箱均无此标题")
    return 0


if __name__ == "__main__":
    sys.exit(main())
