#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""一次性：把 polifly 的 summary 素材卡近 30 天收入从表格行改回台账裁定的 snapshot 行。

背景（红线 38 / PLAYBOOK-data #38）：
  同一份 TrustMRR .md 里有两个「近 30 天」——表格行 `| Last 30 days | $72,073 |`
  与 snapshot 行 `Last 30 days revenue snapshot: $72,286`。
  fetch_tm_md.summarize() 只认表格行；但本项目台账（candidates.json.metric_note）
  一律按 snapshot 行 $72,286 裁定，且已写明「挂牌倍数按 $72,286 年化」。
  起草脚本 facts_card() 把 summary 的 rev_30d 印成「近 30 天收入（快照）」喂给模型，
  若用表格值 72073 会与台账 $72,286 自相矛盾。

  2026-12-01 16:08 误触 `fetch_tm_md.py --help`（脚本未接 argparse，实际执行了一次
  本地缓存重算）把 summary 重写回表格值，故本脚本把 polifly 的 rev_30d 修正回快照值。

只改 tmp/tm_md/summary.json 的 rev_30d 一个字段，不改 .md 原文（那是伪造一手档案），
不改 candidates.json（台账已是正确裁定）。带备份 + 写前后回读 + 幂等。
"""
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import atomicio  # noqa: E402

SUMMARY = os.path.join(ROOT, "tmp", "tm_md", "summary.json")
CID = "polifly"
SNAPSHOT_REV30D = 72286.0   # 台账 metric_note 裁定值（.md 的 snapshot 行）
TABLE_REV30D = 72073.0      # .md 表格行（summarize() 默认取这个）


def main():
    apply = "--go" in sys.argv
    data = atomicio.read_json(SUMMARY)
    before = data.get(CID, {}).get("rev_30d")
    print("before rev_30d =", before)

    if before == SNAPSHOT_REV30D:
        print("ALREADY CORRECT — nothing to do (idempotent)")
        return

    if before != TABLE_REV30D:
        raise SystemExit("unexpected current rev_30d %r; refuse to overwrite" % (before,))

    # 留痕：把表格值另存字段，便于回溯分歧（facts_card 不读这两个字段，安全）
    data[CID]["_rev_30d_table"] = TABLE_REV30D
    data[CID]["rev_30d"] = SNAPSHOT_REV30D
    data[CID]["_caliber_note"] = (
        "近30天收入按 .md 的 snapshot 行 $72,286 裁定（与 candidates.json.metric_note "
        "一致）；表格行 $72,073 仅留 _rev_30d_table 备查，不喂起草。"
    )

    if not apply:
        print("DRY RUN — would set rev_30d =", SNAPSHOT_REV30D)
        return

    bak = SUMMARY + ".bak-polifly-caliber-20261201"
    shutil.copy2(SUMMARY, bak)
    print("backup ->", bak)

    atomicio.write_json(SUMMARY, data, indent=2)

    # 回读验证
    after = atomicio.read_json(SUMMARY)
    assert after[CID]["rev_30d"] == SNAPSHOT_REV30D, after[CID]["rev_30d"]
    assert after[CID]["_rev_30d_table"] == TABLE_REV30D
    assert len(after) == len(data)
    b = open(SUMMARY, "rb").read()
    assert b.count(b"\r\n") == 0, "CRLF leaked into summary.json"
    print("OK: rev_30d 72073 -> 72286, %d keys, 0 CRLF" % len(after))


if __name__ == "__main__":
    main()
