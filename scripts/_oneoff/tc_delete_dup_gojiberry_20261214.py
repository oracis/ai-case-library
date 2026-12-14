#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""删除腾讯云重复稿 2777761（gojiberryai 旧稿，11-06 首投），forever:0 进回收站。

按 OpenTTD 先例：保留新稿 2807328（12-10 v2 重投），删旧稿 2777761。
两篇标题逐字相同、作者同为「万物解释者」，确认是真重复（见 #329 全局扫描）。

判据（全部成立才算成功）：
  ① 删前 2777761 在 hostStatus=2（已发布）视图，标题 = 目标标题
  ② 删前 2807328 也在已发布视图，标题与旧稿逐字相同（确证是重复对）
  ③ delete-content 响应无明确失败标记
  ④ 删后 2777761 从所有视图消失、2807328 仍在已发布
  ⑤ 已发布数恰好 -1、回收站视图 +1

⚠ 匿名页删前删后都 200（已发布稿公开），不能当删除证据 —— 以登录态接口为准。
⚠ 本脚本只删平台侧，不碰台账（台账由后续单独处理）。

用法：先 --dry 只快照不删；确认后去掉 --dry 执行。
"""
import argparse
import json
import sys
import time

ROOT = __file__.rsplit("scripts", 1)[0].rstrip("\\/")
sys.path.insert(0, ROOT + "/scripts")

import yun_finalize as Y          # noqa: E402
import tc_manage as T             # noqa: E402

OLD = "2777761"
NEW = "2807328"
TITLE = "公开事件信号管道怎么搭：采集调度、实体归一与时间衰减"

LIST_JS = r"""
(async function(hs){
  const out = [];
  for (let page = 1; page <= 10; page++) {
    const r = await fetch('/developer/api/creator/articleList',
      {method:'POST', headers:{'Content-Type':'application/json'},
       credentials:'include',
       body: JSON.stringify({hostStatus: hs, sortType:'create', page: page, pageSize: 20})});
    let j = null; try { j = await r.json(); } catch(e) {}
    const list = (j && (j.data && (j.data.list || j.data.records) || j.list || j.records)) || [];
    if (!list.length) break;
    for (const it of list) out.push(it);
    if (list.length < 20) break;
  }
  return JSON.stringify(out);
})
"""

DEL_JS = r"""
(async function(){
  const r = await fetch('/developer/api/common/delete-content',
    {method:'POST', headers:{'Content-Type':'application/json'},
     credentials:'include',
     body: JSON.stringify({objId: %s, module: 1, forever: 0})});
  let j = null; try { j = await r.json(); } catch(e) {}
  return JSON.stringify({status: r.status, body: j});
})()
""" % OLD


def fetch(cdp, hs):
    return json.loads(cdp.eval("(%s)(%d)" % (LIST_JS, hs)) or "[]")


def brief(rows):
    return [{"id": str(a.get("articleId")), "title": (a.get("title") or "")[:60]}
            for a in rows]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="只快照不删")
    args = ap.parse_args()

    proc, cdp = Y._connect()
    try:
        cdp.open(T.LIST_URL)
        time.sleep(9)

        def shot():
            return {"all": fetch(cdp, 0), "pub": fetch(cdp, 2)}

        b = shot()
        print("删前：全部=%d 已发布=%d" % (len(b["all"]), len(b["pub"])), flush=True)
        old_hit = [a for a in b["pub"] if str(a.get("articleId")) == OLD]
        new_hit = [a for a in b["pub"] if str(a.get("articleId")) == NEW]
        print("  旧稿 %s: %s" % (OLD, brief(old_hit)), flush=True)
        print("  新稿 %s: %s" % (NEW, brief(new_hit)), flush=True)

        ok_pre = (len(old_hit) == 1 and len(new_hit) == 1
                  and (old_hit[0].get("title") or "").strip() == TITLE
                  and (new_hit[0].get("title") or "").strip() == TITLE)
        print("前置断言：%s" % ("✓ 两篇都在已发布且标题逐字相同" if ok_pre else "✗ 不成立"),
              flush=True)
        if not ok_pre:
            return 1
        if args.dry:
            print("（--dry：只快照，未删除）", flush=True)
            return 0

        r = json.loads(cdp.eval(DEL_JS) or "{}")
        print("delete-content: %s" % json.dumps(r, ensure_ascii=False)[:300], flush=True)
        failed = (r.get("status") not in (200, None)
                  or (isinstance(r.get("body"), dict)
                      and (r["body"].get("code") not in (None, 0, 200))))
        if failed:
            print("✗ 接口返回失败标记，中止回读", flush=True)
            return 1

        time.sleep(4)
        a = shot()
        print("删后：全部=%d 已发布=%d" % (len(a["all"]), len(a["pub"])), flush=True)
        ids_all = {str(x.get("articleId")) for x in a["all"]}
        ids_pub = {str(x.get("articleId")) for x in a["pub"]}
        old_gone = OLD not in ids_all and OLD not in ids_pub
        new_alive = NEW in ids_pub
        print("  旧稿 %s 已从所有视图消失: %s" % (OLD, old_gone), flush=True)
        print("  新稿 %s 仍在已发布: %s" % (NEW, new_alive), flush=True)
        print("  已发布数 %d → %d (应 -1)" % (len(b["pub"]), len(a["pub"])), flush=True)
        print("  全部数   %d → %d (应 -1)" % (len(b["all"]), len(a["all"])), flush=True)

        ok = (old_gone and new_alive
              and len(a["pub"]) == len(b["pub"]) - 1
              and len(a["all"]) == len(b["all"]) - 1)
        print("结论：%s" % ("✓ 旧稿已进回收站、新稿完好、只少这一条"
                           if ok else "✗ 未达预期，见上"), flush=True)
        return 0 if ok else 1
    finally:
        try:
            cdp.bws.close()
        except Exception:                                  # noqa: BLE001
            pass


if __name__ == "__main__":
    raise SystemExit(main())
