#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公众号文章证据通道：只读校验 + 代码裁定核实等级/口径。

背景（PRD #224 一线）：11-23 从公众号文章人工摘出的 vocal-cut / loudly /
vocal-remover 三条没有 TrustMRR 档案，也不是 HN 证据条目，S4 起草一律
「无素材」。本模块把文章原文逐字引文固化为 `data/article_evidence.json`，
并给起草脚本提供与 hn_facts_card 同规格的事实卡。

两条硬规则（不交给模型）：
  * 文中没有支付侧/官方收入披露 ⇒ `caliber=undisclosed`；
  * 收入未披露时 `verification` 封顶 `founder`。模型把「抓到官网」写成
    `official` 属于等级误标，这里按代码驳回，不放宽规则引擎。

用法：
    python article_evidence.py                       # 只读体检
    python article_evidence.py --enforce --yes        # 只改这 3 条核实草稿的派生字段
"""
import argparse
import datetime as dt
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import atomicio  # noqa: E402
import candidate_store as CSt  # noqa: E402

EVIDENCE = os.path.join(ROOT, "data", "article_evidence.json")
VERIF = os.path.join(ROOT, "data", "verifications.json")
CAND = os.path.join(ROOT, "data", "candidates.json")
BACKUPS = os.path.join(ROOT, "_backups")


def load_items():
    if not os.path.isfile(EVIDENCE):
        return {}
    with open(EVIDENCE, encoding="utf-8") as f:
        return (json.load(f) or {}).get("items") or {}


def derive_verification(item):
    """事实裁定归代码：未披露收入的等级上限是 founder。"""
    if item.get("caliber") != "undisclosed":
        raise ValueError("文章证据通道只收 caliber=undisclosed")
    if item.get("revenue"):
        raise ValueError("文章证据通道不收金额字段；有金额请走 TrustMRR / hn_evidence")
    return "founder"


def check(items=None):
    items = load_items() if items is None else items
    errs = []
    for cid, item in items.items():
        if item.get("caliber") != "undisclosed":
            errs.append("%s: caliber 必须是 undisclosed" % cid)
        if item.get("verification") != derive_verification(item):
            errs.append("%s: verification 必须由代码推导为 founder" % cid)
        for key in ("article_url", "source_kinds", "article_facts", "note", "checked_at"):
            if not item.get(key):
                errs.append("%s: 缺 %s" % (cid, key))
        # 引文必须逐字回到原文快照，不能只存在于事实卡里
        raw = os.path.join(ROW_DIR(item), "wechat_8Ml0F4k2RxQFhjVQNlB9Yw.txt")
        if not os.path.isfile(raw):
            errs.append("%s: 文章原文快照缺失 %s" % (cid, raw))
        else:
            with open(raw, encoding="utf-8") as f:
                text = f.read()
            for fact in item.get("article_facts") or []:
                if fact.get("quote") not in text:
                    errs.append("%s: 引文不在原文 %s" % (cid, fact.get("quote", "")[:30]))
    return errs


def ROW_DIR(_item):
    return os.path.join(ROOT, "data", "article_evidence_raw")


def enforce(ids, yes=False):
    """把派生字段写回核实草稿；只碰点名的 id 与点名的字段。"""
    items = load_items()
    unknown = [i for i in ids if i not in items]
    if unknown:
        raise SystemExit("证据台账里没有：%s" % ", ".join(unknown))
    with open(VERIF, encoding="utf-8") as f:
        vers = json.load(f)
    before = json.loads(json.dumps(vers, ensure_ascii=False))
    for cid in ids:
        v = vers.get(cid)
        if not isinstance(v, dict):
            raise SystemExit("%s 没有核实草稿，先跑 S3" % cid)
        item = items[cid]
        v["caliber"] = "undisclosed"
        v["verification"] = derive_verification(item)
        v["caliber_reason"] = (
            "[代码裁定 %s] 官网/文章均未披露支付侧或官方收入；"
            "作者估算不得当事实。等级按规则封顶 founder。"
            % dt.date.today().isoformat()
        )
        musts = list(dict.fromkeys((v.get("musts") or []) +
                                   ["caliber_decided", "caliber_consistent"]))
        v["musts"] = musts
        # ⚠ human_read 永不代勾：这里只写派生字段，不动这个键。
    changed = [k for k in vers if json.dumps(vers[k], sort_keys=True, ensure_ascii=False)
               != json.dumps(before.get(k), sort_keys=True, ensure_ascii=False)]
    leaked = [k for k in changed if k not in ids]
    if leaked:
        raise SystemExit("越界改动：%s" % leaked)
    for cid in ids:
        b = before.get(cid) or {}
        a = vers[cid]
        allowed = {"caliber", "verification", "caliber_reason", "musts"}
        diff = {k for k in set(a) | set(b)
                if json.dumps(a.get(k), sort_keys=True, ensure_ascii=False)
                != json.dumps(b.get(k), sort_keys=True, ensure_ascii=False)}
        if diff - allowed:
            raise SystemExit("%s 越界字段：%s" % (cid, sorted(diff - allowed)))
    print("将改 %d 条：%s（仅派生字段；human_read 不动）" % (len(ids), ", ".join(ids)))
    if not yes:
        print("干跑，未写盘。")
        return 0
    os.makedirs(BACKUPS, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = os.path.join(BACKUPS, "verifications_before_article_enforce_%s.json" % stamp)
    shutil.copy2(VERIF, bak)
    indent, _nl, tail = CSt.detect_fmt(path=VERIF)
    # 缩进跟随磁盘（要保持历史 diff 干净），行尾恒 LF —— `.gitattributes` 全局
    # `eol=lf`，跟随磁盘的 CRLF 只会把它固化（2026-12-01 实测该文件曾整本 CRLF）。
    atomicio.write_json(VERIF, vers, indent=indent, newline="\n")
    with open(VERIF, encoding="utf-8") as f:
        again = json.load(f)
    assert again == vers, "回读不一致"
    assert tail is False, "原文件本无尾换行，回读格式需复核"
    print("已写 %s；备份 %s" % (VERIF, bak))

    # 候选门面必须有同一个口径字段，否则 pipeline_status 仍报「口径错位」
    # （它按 metrics.caliber != verifications.caliber 判，缺键也算错位）。
    cands = CSt.load_candidates(path=CAND)
    cbefore = json.loads(json.dumps(cands, ensure_ascii=False))
    hit = 0
    for c in cands:
        if c.get("id") in ids:
            c.setdefault("metrics", {})["caliber"] = "undisclosed"
            hit += 1
    if hit != len(ids):
        raise SystemExit("候选池命中 %d/%d，先核对 id" % (hit, len(ids)))
    for old, new in zip(cbefore, cands):
        diff = {k for k in set(old) | set(new)
                if json.dumps(old.get(k), sort_keys=True, ensure_ascii=False)
                != json.dumps(new.get(k), sort_keys=True, ensure_ascii=False)}
        if diff - {"metrics"}:
            raise SystemExit("候选池越界字段：%s" % sorted(diff - {"metrics"}))
    cbak = os.path.join(BACKUPS, "candidates_before_article_enforce_%s.json" % stamp)
    shutil.copy2(CAND, cbak)
    CSt.save_candidates(cands, path=CAND, validate=False)
    print("已写 %s（%d 条 metrics.caliber=undisclosed）；备份 %s" % (CAND, hit, cbak))
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--enforce", action="store_true", help="写回核实草稿的派生字段")
    ap.add_argument("--yes", action="store_true", help="真写；缺省干跑")
    ap.add_argument("--ids", default="", help="只处理指定 id（逗号分隔）")
    args = ap.parse_args()
    items = load_items()
    errs = check(items)
    print("文章证据 %d 条，体检 %s" % (len(items), "PASS" if not errs else "FAIL"))
    for e in errs:
        print("  -", e)
    if errs:
        return 1
    if args.enforce:
        ids = [x.strip() for x in args.ids.split(",") if x.strip()] or list(items)
        return enforce(ids, args.yes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
