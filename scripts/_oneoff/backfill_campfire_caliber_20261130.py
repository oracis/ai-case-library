#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 campfire 的 $500K 从 MRR 改成 ARR（2026-11-30 回源纠正）。

回源结论（howtomakemi.com/cases/campfire/，2026-11-30 21:0x 现场核对）：
  来源页现写「💰 月收入 ¥28万 · ARR ÷ 12」——¥28万是 ARR 的月折算，
  ¥336万 ÷ 站点汇率 6.72 ≈ $500,000 是 ARR（年化运行率），不是月收入/MRR。
  2026-10-26 入库时把 ¥336万 记成「月收入」属误记，现按 ARR 口径纠正。

用户 2026-11-30 裁定（三点均按倾向）：
  1. verified_at 保持 2026-10-26（快照日不动），updated_at 前移到 11-30；
  2. verification 维持 partial（仍无一手链接、未标时点）；
  3. caliber_consistent_ai 保持 false（人工覆盖留痕）。

改动范围（严格 4 处）：
  A. data/ledger.db → case_library 一行：caliber / metrics / updated_at
  B. data/cases.json（A 的导出镜像，由 db.export_cases_to_json 重导）
  C. data/verifications.json → ["campfire"]：caliber / caliber_reason / note /
     corrections[0] / updated_at
  D. data/ledger.db → verifications 一行：caliber / caliber_reason / note / checked_at
     （单行 UPDATE，不走 import_verifications() 全量导入，避免刷新无关行）

用法::
    python scripts/_oneoff/backfill_campfire_caliber_20261130.py          # 干跑
    python scripts/_oneoff/backfill_campfire_caliber_20261130.py --apply  # 真写
"""
import argparse
import datetime
import json
import os
import shutil
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import db  # noqa: E402

DB_PATH = os.path.join(ROOT, "data", "ledger.db")
MIRROR = os.path.join(ROOT, "data", "cases.json")
VERIF = os.path.join(ROOT, "data", "verifications.json")
CID = "campfire"
STAMP = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
CHECKED = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

OLD_HEADLINE = "MRR 约 ¥336万（≈$500K，页面月收入栏），十二周连融两轮共一亿美金"
NEW_HEADLINE = ("ARR ≈$500K（¥336万，按站点汇率 6.72 折算）；"
                "页面「月收入 ¥28万」实为 ARR÷12，聚合站转述")

NEW_NOTE = (
    "页面原文（2026-10-26 摘录，howtomakemi.com/cases/campfire/）：「月收入栏 ¥336万」；"
    "「2024-02 种子轮 ¥2,352万（Foundation Capital 领投）、2025-08 A 轮 ¥2.35亿（Accel 领投）、"
    "2025-10 B 轮 ¥4.37亿（Accel 与 Ribbit 联合领投），十二周内一共募了一亿美金，累计约 1.08 亿」"
    "「年内营收十倍增长」「有客户月结从 15 天压到 3 天」。¥→$ 按站点汇率 6.72 折算。\n\n"
    "⚠ 2026-10-26 AI 核验（原结论，留存备查）：当时把「月收入 ¥336万」判为「撑不到 MRR」，"
    "理由：①未标统计时点；②未定义「经常性」——公司按年收费，该数可能是某月确认收入或平均数；"
    "③仅见聚合站转述，页面摘录里没有任何一手链接。另两条不能当收入用：「年内营收十倍增长」"
    "只给倍数不给基期绝对值；累计约 ¥1.08亿 是股权融资额（种子 ¥2,352万 + A 轮 ¥2.35亿 + "
    "B 轮 ¥4.37亿），绝不可折算成营收。\n\n"
    "✅ 2026-11-30 回源纠正：来源页现写「💰 月收入 ¥28万 · ARR ÷ 12」——¥28万是 ¥336万 ARR 的"
    "月折算，不是独立观测的月收入；¥336万 ÷ 6.72 ≈ $500,000 应标为 ARR（年化运行率），不是 MRR。"
    "上一版把 ¥336万 记为「月收入」属误记，现按 ARR 口径入库（caliber=mrr→arr，metrics.mrr→arr）。"
    "仍无一手链接、未标时点、仅聚合站转述，verification 维持 partial；verified_at 保留 "
    "2026-10-26 快照日，updated_at 前移 2026-11-30。"
)

NEW_VERIF_REASON = (
    "2026-11-30 回源纠正：howtomakemi.com/cases/campfire/ 现写「💰 月收入 ¥28万 · ARR ÷ 12」——"
    "¥28万是 ¥336万 ARR 的月折算，不是独立观测的月收入；¥336万 ÷ 站点汇率 6.72 ≈ $500,000 "
    "应按 ARR（年化运行率）入库，不按 MRR。2026-10-26 把 ¥336万 当「月收入」、2026-11-03 "
    "把它判成「最接近 MRR 但待核」均为误记，现已纠正为 caliber=arr。"
    "硬伤仍在：①页面未标 ARR 时点；②无公司公告 / CFO Brew / Breaking Fintech News 的一手链接，"
    "仅见聚合站转述，故 verification 维持 partial、caliber_consistent_ai 保持 false（人工覆盖留痕）。"
    "另：「年内营收十倍增长」只给倍数不给基期绝对值，不能反推收入；融资额（累计约 $108M）"
    "绝不可当收入。"
)

NEW_VERIF_NOTE = (
    "AI 自动核实（deepseek-ai/DeepSeek-V4.1-Flash-1017，2026-10-26 21:22，置信度 36%）。"
    "美国 AI 原生 ERP（自研会计大模型 LAM + Ember AI），按规模和模块向 50–5000 人企业收年费替换 "
    "NetSuite，累计融资约 $108M；收入数字仅见聚合站转述的「月收入 ¥336万」，时点与经常性口径"
    "均未核实。\n"
    "✅ 2026-11-30 人工回源纠正：来源页现写「月收入 ¥28万 · ARR ÷ 12」，¥336万 ≈ $500K 实为 "
    "ARR 而非月收入/MRR；caliber 改 arr、caliber_consistent_ai 维持 false、verification 维持 "
    "partial（仍无一手链接、未标时点）。原 AI 判定留痕如上，不改写。"
)

NEW_CORRECTION = {
    "claim": "把 ¥336万 当「月收入 / MRR ≈ $500K」入库",
    "truth": ("来源页现写「月收入 ¥28万 · ARR ÷ 12」：¥28万 是 ¥336万 ARR 的月折算，"
              "¥336万 ÷ 6.72 ≈ $500K 应按 ARR（年化运行率）入库；它不是独立观测的 MRR。"
              "仍仅见聚合站转述、无一手链接、未标时点，verification 维持 partial。"),
    "source": "https://howtomakemi.com/cases/campfire/",
}


def backup(tag):
    d = os.path.join(ROOT, "tmp", "campfire_caliber_%s_%s" %
                     (tag, datetime.datetime.now().strftime("%Y%m%d_%H%M%S")))
    os.makedirs(d, exist_ok=True)
    src = sqlite3.connect(DB_PATH)
    dst = sqlite3.connect(os.path.join(d, "ledger.db"))
    src.backup(dst)          # 一致快照，不是裸 cp（WAL 下更稳）
    dst.close()
    src.close()
    for p in (MIRROR, VERIF):
        shutil.copy2(p, os.path.join(d, os.path.basename(p)))
    print("备份：%s" % d)
    return d


def read_verif_json():
    raw = open(VERIF, "rb").read()
    text = raw.decode("utf-8")
    data = json.loads(text)
    # 防整本重排：任何写盘前先证明 round-trip 字节相等（已实测 CRLF、无尾换行）
    canon = json.dumps(data, ensure_ascii=False, indent=2).replace("\n", "\r\n")
    if canon.encode("utf-8") != raw:
        raise SystemExit("⛔ verifications.json round-trip 不字节相等，拒绝写盘")
    return data


def write_verif_json(data):
    s = json.dumps(data, ensure_ascii=False, indent=2).replace("\n", "\r\n")
    with open(VERIF, "w", encoding="utf-8", newline="") as f:
        f.write(s)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真写（默认干跑）")
    args = ap.parse_args()

    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    row = con.execute("SELECT * FROM case_library WHERE id=?", (CID,)).fetchone()
    if row is None:
        raise SystemExit("⛔ case_library 没有 %s" % CID)
    c = dict(row)
    metrics = json.loads(c["metrics"]) if isinstance(c["metrics"], str) else dict(c["metrics"])
    vrow = con.execute("SELECT * FROM verifications WHERE case_id=?", (CID,)).fetchone()
    if vrow is None:
        raise SystemExit("⛔ verifications 表没有 %s" % CID)
    v = dict(vrow)
    vdata = read_verif_json()
    vj = vdata.get(CID)
    if not isinstance(vj, dict):
        raise SystemExit("⛔ verifications.json 没有 %s" % CID)

    # ---- 前置硬闸：只处理预期的旧值，任何漂移都 refuse ----
    if c.get("caliber") != "mrr" or metrics.get("mrr") != 500000:
        raise SystemExit("⛔ case_library caliber/metrics 已非旧值，拒绝重复或错位写盘")
    if metrics.get("headline") != OLD_HEADLINE:
        raise SystemExit("⛔ case_library headline 与预期不符，拒绝写盘")
    if metrics.get("arr") is not None:
        raise SystemExit("⛔ case_library metrics.arr 已存在，拒绝写盘")
    if c.get("verified_at") != "2026-10-26" or c.get("verification") != "partial":
        raise SystemExit("⛔ verified_at / verification 与预期不符，拒绝写盘")
    if v.get("caliber") != "mrr" or vj.get("caliber") != "mrr":
        raise SystemExit("⛔ 两处 verifications caliber 已非 mrr，拒绝写盘")
    if vj.get("caliber_consistent_ai") is not False or vj.get("verification") != "partial":
        raise SystemExit("⛔ caliber_consistent_ai / verification 与用户裁定不符，拒绝写盘")

    # ---- 构造新值 ----
    c2 = dict(c)
    c2["caliber"] = "arr"
    c2["updated_at"] = "2026-11-30"       # 只前移 updated_at；verified_at 原样保留
    m2 = dict(metrics)
    del m2["mrr"]
    m2["arr"] = 500000
    m2["headline"] = NEW_HEADLINE
    m2["metric_note"] = NEW_NOTE
    c2["metrics"] = json.dumps(m2, ensure_ascii=False)

    vj2 = dict(vj)
    vj2["caliber"] = "arr"
    vj2["caliber_reason"] = NEW_VERIF_REASON
    vj2["note"] = NEW_VERIF_NOTE
    vj2["updated_at"] = STAMP
    if isinstance(vj2.get("corrections"), list) and vj2["corrections"]:
        vj2["corrections"][0] = dict(NEW_CORRECTION)
    else:
        raise SystemExit("⛔ verifications.json corrections 为空，拒绝写盘")
    # caliber_consistent_ai / verification / source_kinds 一律不动

    print("=== 拟写改动 ===")
    print("case_library: caliber %s→%s | metrics.mrr 500000→metrics.arr 500000" %
          (c["caliber"], c2["caliber"]))
    print("              headline: %s → %s" % (OLD_HEADLINE, NEW_HEADLINE))
    print("              updated_at %s→%s | verified_at %s(不动) | verification %s(不动)" %
          (c["updated_at"], c2["updated_at"], c["verified_at"], c["verification"]))
    print("verifications.json/db: caliber mrr→arr | caliber_reason/note 改写 | "
          "corrections[0] 改写 | updated_at→%s / checked_at→%s" % (STAMP, CHECKED))
    print("                caliber_consistent_ai false(不动) | verification partial(不动)")
    if not args.apply:
        print("\n[DRY-RUN] 未写盘。加 --apply 执行。")
        con.close()
        return 0

    b = backup("pre")

    # A+B：单条 upsert + 全量镜像重导（db.export_cases_to_json 保证只 campfire 一条变化）
    db.upsert_case(con, c2)
    con.commit()
    n = db.export_cases_to_json(con, MIRROR)
    print("case_library 写入 + cases.json 重导 %d 条" % n)

    # C：verifications.json 原位写（CRLF / 键序 / 无尾换行保持不变）
    vdata[CID] = vj2
    write_verif_json(vdata)

    # D：verifications 表单行 UPDATE（只 4 列，不碰 id/gates/musts/bonus/source_kinds）
    con.execute("UPDATE verifications SET caliber=?, caliber_reason=?, note=?, checked_at=? "
                "WHERE case_id=?",
                ("arr", NEW_VERIF_REASON, NEW_VERIF_NOTE, CHECKED, CID))
    con.commit()
    con.close()

    # ---- 回读验收 ----
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    nc = dict(con.execute("SELECT * FROM case_library WHERE id=?", (CID,)).fetchone())
    nv = dict(con.execute("SELECT * FROM verifications WHERE case_id=?", (CID,)).fetchone())
    nm = json.loads(nc["metrics"]) if isinstance(nc["metrics"], str) else nc["metrics"]
    nj = json.load(open(VERIF, encoding="utf-8"))[CID]
    mirror = json.load(open(MIRROR, encoding="utf-8"))
    mc = (mirror["cases"] if isinstance(mirror, dict) and "cases" in mirror else mirror)
    mm = [x for x in mc if x.get("id") == CID]
    checks = {
        "db caliber=arr": nc["caliber"] == "arr",
        "db metrics.arr=500000": nm.get("arr") == 500000 and "mrr" not in nm,
        "db verified_at 未动": nc["verified_at"] == "2026-10-26",
        "db verification 未动": nc["verification"] == "partial",
        "db updated_at 前移": nc["updated_at"] == "2026-11-30",
        "db note 含回源纠正": "2026-11-30 回源纠正" in nm.get("metric_note", ""),
        "verif.json caliber=arr": nj["caliber"] == "arr",
        "verif.json consistent=false": nj.get("caliber_consistent_ai") is False,
        "verif.json verification=partial": nj.get("verification") == "partial",
        "verif.json corrections[0] 改写": "$500K" in nj["corrections"][0]["truth"],
        "verif 表 checked_at 前移": nv["checked_at"] == CHECKED,
        "verif 表 caliber=arr": nv["caliber"] == "arr",
        "镜像只有一条 campfire": len(mm) == 1,
        "镜像同步 caliber": bool(mm) and mm[0].get("caliber") == "arr",
        "镜像同步 arr": bool(mm) and (mm[0].get("metrics") or {}).get("arr") == 500000,
    }
    con.close()
    bad = [k for k, ok in checks.items() if not ok]
    for k, ok in checks.items():
        print("  %s %s" % ("[OK]" if ok else "[FAIL]", k))
    print("回读：%d/%d 通过；备份 %s" % (len(checks) - len(bad), len(checks), b))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
