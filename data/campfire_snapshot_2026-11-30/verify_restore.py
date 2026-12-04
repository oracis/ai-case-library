#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""复验本目录的 campfire 双重编码中间态（B）。

B 是 2026-11-30 那轮口径纠正留下的唯一不可再生快照（原在 `tmp/`，清理时删除、
且从未进过 git）。这里验它「确实是当年那个中间态」，五项检查，任一失败 rc=1：

  ① A / C 与 git 对应 blob 逐条相等（本目录有副本；缺失时取 git，取不到则 SKIP）
  ② C 按导出口径重新 dump 能与原 blob 逐字节相等（格式保真）
  ③ 对 C 的 campfire 每个 JSON 字段再 dumps 一次 == B（重建规则）
  ④ 用真 db 模块在 scratch 库重现 #264 的 bug，导出结果 == B（经验对齐）
  ⑤ 按 repair_campfire_metrics_doublejson_20261130.py 的 decode_field() 解 B == C

A（mrr 前置态，blob bee9a61b）与 C（arr 净态，blob 12a914ac）2026-12-04 起在本目录
也留了副本（#317），落盘时用 `git hash-object --path` 校过与 blob 全 sha 相同。
副本被删也不影响复验：自动退回 `git cat-file`，取不到才标 SKIP（2026-12-04 前
本目录只有 B 时，① 的两条即为 SKIP）。

用法::
    python -X utf8 data/campfire_snapshot_2026-11-30/verify_restore.py
"""
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import db  # noqa: E402

GIT_A = "bee9a61b"    # 口径纠正前（caliber=mrr）
GIT_C = "12a914ac"    # 修复后净态（caliber=arr），提交 ba17b8b
CID = "campfire"
A_NAME = "A_mrr_pre_602.cases.json"
C_NAME = "C_arr_clean_602.cases.json"


def cases_of(obj):
    return obj["cases"] if isinstance(obj, dict) and "cases" in obj else obj


def find(lst):
    for x in lst:
        if x.get("id") == CID:
            return x
    raise RuntimeError("找不到 %s" % CID)


def git_blob(sha):
    """取 git 对象原文；失败抛 RuntimeError（调用方降级为 SKIP）。"""
    r = subprocess.run(["git", "-C", ROOT, "cat-file", "-p", sha],
                       capture_output=True)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or b"").decode("utf-8", "replace").strip()[:120])
    return r.stdout


def load_side(name, sha):
    """返回 (cases, 来源)。本地文件优先，缺失退回 git blob；都拿不到返回 (None, 原因)。"""
    p = os.path.join(HERE, name)
    if os.path.isfile(p):
        with open(p, encoding="utf-8") as f:
            return cases_of(json.load(f)), "file"
    try:
        return cases_of(json.loads(git_blob(sha))), "git:" + sha
    except Exception as e:                                     # noqa: BLE001
        return None, "缺失（%s）" % e


def decode_field(v):
    """与 repair 脚本同语义：解到不是 str 为止（最多 3 层）。"""
    for _ in range(3):
        if not isinstance(v, str):
            return v
        nxt = db.json_field(v)
        if nxt == v:
            return v
        v = nxt
    return v


def main():
    results = []

    def say(no, title, passed, extra=""):
        """passed 为 True/False 判 PASS/FAIL；为 None 判 SKIP（不计失败）。"""
        if passed is None:
            tag = "SKIP"
        else:
            tag = "PASS" if passed else "FAIL"
            results.append(passed)
        print("  [%s] %s %s%s" % (tag, no, title, ("  — " + extra) if extra else ""))

    print("campfire 中间态（B）复验")

    b_path = os.path.join(HERE, "B_doubleencoded_602.cases.json")
    if not os.path.isfile(b_path):
        print("  [FAIL] 本目录缺少 %s" % os.path.basename(b_path))
        return 1
    with open(b_path, encoding="utf-8") as f:
        B = json.load(f)

    A, a_src = load_side(A_NAME, GIT_A)
    C, c_src = load_side(C_NAME, GIT_C)
    print("  B %d 条（本目录）/ A 来源 %s / C 来源 %s" % (len(B), a_src, c_src))

    # ① A/C 与 git 原文一致（文件落在本地时才比对）
    for label, cases, sha, name in (("A", A, GIT_A, A_NAME), ("C", C, GIT_C, C_NAME)):
        if not os.path.isfile(os.path.join(HERE, name)):
            say("①", "%s 未落盘，按 git %s 取，跳过比对" % (label, sha), None)
            continue
        try:
            ok = cases_of(json.loads(git_blob(sha))) == cases
            say("①", "%s 与 git %s 逐条相等" % (label, sha), ok)
        except Exception as e:                                 # noqa: BLE001
            say("①", "%s 无法比对" % label, None, str(e))

    if C is None:
        print("  [FAIL] 缺少 C（净态），③④⑤ 无法进行")
        return 1

    # ② 格式保真
    try:
        raw = git_blob(GIT_C).decode("utf-8")
        say("②", "C 重 dump 与原 blob 逐字节相等",
            json.dumps(C, ensure_ascii=False, indent=2) == raw, "%d B" % len(raw))
    except Exception as e:                                     # noqa: BLE001
        say("②", "格式保真（需 git）", None, str(e))

    # ③ 重建规则：B 的 campfire == 对 C 再 dumps 一次
    c_rec = find(C)
    expect = {}
    for k, v in c_rec.items():
        expect[k] = (json.dumps(v, ensure_ascii=False)
                     if (k in db.CASE_JSON_FIELDS and v is not None) else v)
    say("③", "B 的 campfire == 对 C 再 dumps 一次", find(B) == expect,
        "%d 个 JSON 字段被编码" % sum(1 for k in expect
                                     if k in db.CASE_JSON_FIELDS and isinstance(expect[k], str)))

    # ④ 重现 #264 的 bug
    scratch = os.path.join(ROOT, "tmp", "_verify_campfire_bug")
    shutil.rmtree(scratch, ignore_errors=True)
    os.makedirs(scratch)
    try:
        conn = db.get_conn(os.path.join(scratch, "ledger.db"))
        raw_row = {}
        for k, v in c_rec.items():
            raw_row[k] = (json.dumps(v, ensure_ascii=False)
                          if (k in db.CASE_JSON_FIELDS and v is not None) else v)
        # 当年脚本还手动 dumps 了一次 metrics，然后整行回传 upsert_case
        raw_row["metrics"] = json.dumps(c_rec["metrics"], ensure_ascii=False)
        db.upsert_case(conn, raw_row)
        conn.commit()
        out_json = os.path.join(scratch, "cases.json")
        db.export_cases_to_json(conn, out_json)
        conn.close()
        with open(out_json, encoding="utf-8") as f:
            sim = find(json.load(f))
        say("④", "重现 #264 bug 的导出 == B", sim == find(B))
    except Exception as e:                                     # noqa: BLE001
        say("④", "重现 bug", False, str(e)[:120])
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    # ⑤ 解码还原
    bb = find(B)
    bad = [k for k in set(bb) | set(c_rec)
           if k != "rowid" and decode_field(bb.get(k)) != c_rec.get(k)]
    total = len(set(bb) & set(c_rec))
    say("⑤", "decode_field(B) == C", not bad, "%d/%d 字段" % (total - len(bad), total))
    if bad:
        print("       不等字段：%s" % ", ".join(sorted(bad)[:8]))

    ok = all(results) if results else False
    print("\n结论：%s" % ("全部通过" if ok else "有失败项"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
