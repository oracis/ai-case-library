#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""补登 wx- 假 id 认回的真 case 到 wechat_title_overrides / cover_readback。

承接 #247 / EDITORIAL_WEIGHT 补登（09b4202）：6 条 wx-<appmsgid> 独立稿认回
5 个真 case 后，这两张按 case id 索引的表仍缺项。本次按「认回真 case 补缺」
口径补齐，值一律取**线上已发表列表**现场证据，不照抄台账 title
（台账 title 曾被证明存过线上从未用过的长标题，见 #247）。

口径
----
* `wechat_title_overrides.titles[真case]` = 线上已发表列表里的真实标题。
  TITLE_OVERRIDES 若已存在同 id 条目，**不覆盖**（手改表优先级更高）；
  这里只让 AI 覆盖表按 case id 查时不落空，作兜底。
* `cover_readback[真case].wechat` = state `none` + evidence 附线上 URL/appmsgid。
  公众号能力表 `CAP['wechat']['mode']='none'`（脚本不上封面、个人号默认首图），
  没有可回读的独立封面字段 ⇒ 绝不写 `ok`（那是假绿）；写 `none` 与能力表一致，
  仅补键覆盖，不改变任何发布判据。

用法::
    python scripts/_oneoff/backfill_title_cover_20261130.py          # 干跑
    python scripts/_oneoff/backfill_title_cover_20261130.py --apply  # 写盘
"""
import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import atomicio  # noqa: E402

TITLE = os.path.join(ROOT, "data", "wechat_title_overrides.json")
COVER = os.path.join(ROOT, "data", "cover_readback.json")
PUB = os.path.join(ROOT, "data", "wechat_published.json")
REMOTE = os.path.join(ROOT, "tmp", "wx_publist_backfill_20261130.json")

# 真 case → wx- 假 id（承接 09b4202 的认回结论）
PAIRS = {
    "uplinked-b-v": "wx-100000267",
    "startclaw": "wx-100000212",
    "meerkats-ai": "wx-100000204",
    "wpconvert-ai-convert-ai-sites-to-wordpress": "wx-wpconvert-clean",
    "coral": "wx-100000530",
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真写盘（缺省干跑）")
    args = ap.parse_args()

    titles_obj = atomicio.read_json(TITLE, {}) or {}
    titles = titles_obj.get("titles") or {}
    cover = atomicio.read_json(COVER, {}) or {}
    pub = atomicio.read_json(PUB, {}) or {}
    remote = atomicio.read_json(REMOTE, []) or []
    byid = {}
    for x in remote:
        if isinstance(x, dict) and x.get("appmsg_id"):
            byid.setdefault(str(x["appmsg_id"]), []).append(x)

    title_add, cover_add, refuse = {}, {}, []
    now = time.strftime("%Y-%m-%d %H:%M:%S")

    for real, wx in PAIRS.items():
        aid = str((pub.get(wx) or {}).get("published_appmsgid") or "")
        hits = byid.get(aid, [])
        if not aid or len(hits) != 1:
            refuse.append((real, "线上 appmsgid=%s 命中 %d 条（需唯一）" % (aid, len(hits))))
            continue
        hit = hits[0]
        if hit.get("is_deleted") or not (hit.get("title") or "").strip():
            refuse.append((real, "线上文章已删或无标题，不认"))
            continue
        online_title = str(hit["title"]).strip()
        url = str(hit.get("content_url") or "").strip()

        # ① 标题覆盖表：已有条目就不动，缺才补
        if real in titles:
            print("TITLE 已存在 %-46s = %s" % (real, str(titles[real])[:40]))
        else:
            title_add[real] = online_title
            print("TITLE 补 %-46s = %s" % (real, online_title[:48]))

        # ② 封面回读表：按能力表写 none，evidence 附线上证据
        slot = cover.get(real) or {}
        if "wechat" in slot:
            print("COVER 已存在 %-46s = %s" % (real, slot["wechat"].get("state")))
        else:
            cover_add[real] = {
                "state": "none",
                "evidence": ("线上已发表列表 appmsgid=%s 标题=%s url=%s；"
                             "公众号脚本不上封面（CAP wechat mode=none，个人号默认首图），"
                             "无可回读独立字段 ⇒ none，非现场封面回读"
                             % (aid, online_title[:60], url)),
                "at": now,
                "source": "case-id-backfill-20261130",
                "remote_id": aid,
            }
            print("COVER 补 %-46s = none (appmsgid=%s)" % (real, aid))

    for cid, why in refuse:
        print("REFUSE %-46s %s" % (cid, why))

    print("\n汇总：标题补 %d、封面补 %d、拒绝 %d" %
          (len(title_add), len(cover_add), len(refuse)))
    if not args.apply:
        print("（干跑，未写盘；加 --apply 生效）")
        return 0
    if refuse:
        print("有拒绝项，整体不写盘")
        return 2

    stamp = time.strftime("%Y%m%d-%H%M%S")
    for p in (TITLE, COVER):
        bak = os.path.join(ROOT, "tmp", "backfill_%s_%s.json" % (stamp, os.path.basename(p)))
        with open(p, encoding="utf-8", newline="") as f:
            raw = f.read()
        with open(bak, "w", encoding="utf-8", newline="") as f:
            f.write(raw)
        print("备份:", bak)

    if title_add:
        titles.update(title_add)
        atomicio.write_json(TITLE, titles_obj, indent=2, sort_keys=False, newline="")
    if cover_add:
        for cid, rec in cover_add.items():
            cover.setdefault(cid, {})["wechat"] = rec
        atomicio.write_json(COVER, cover, indent=1, sort_keys=True, newline="")
    print("写盘完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
