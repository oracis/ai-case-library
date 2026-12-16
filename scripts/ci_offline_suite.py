#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CI 扩展离线测试套件：把平时本地跑、没进 ci.yml 的核心测试纳入自动门禁。

为什么单独一个脚本而不是在 ci.yml 里堆 18 行 unittest：
  · CI checkout 后**没有 data/ledger.db**（它被 gitignore），必须先从 JSON
    播种临时库，再把整个测试进程钉在 LEDGER_DB 上——否则测试会读空库/真库
    导致假绿或假红（PRD #63 真值在 SQLite）；
  · 白名单收在一处，避免 ci.yml 与测试文件清单两处漂移；
  · 跑完校验 data/*.json 指纹未变，任何测试偷写真值当场现形。

白名单原则（别往里塞）：
  ✅ 纯逻辑、有临时库/临时目录隔离、单文件 <5s、无平台依赖、无网络；
  ❌ 各 *_publish / *_draft / cover_theme / prerender 等慢测试或需浏览器。
     它们保持本地按需跑（python scripts/run_all_tests.py）。

2026-12-16 清掉 4 个「已知红灯」——它们早已不是红灯，白名单却没更新：
  · test_fit_ready / test_score_value_parity —— 当年真值库 564→589 新增案例
    缺评分表；库 599→615 时评分已补齐（见 test_score_value_parity 注释），
    现在只读 cases.json 全绿（26 + 19 项）。
  · test_jargon —— 当年依赖真库可见字段、seed 前后不稳；现脚本已用固定
    baseline 快照（scripts/_jargon_baseline/cases.json）复现，seed 无关，17 项绿。
  · test_make_article —— **脚本式测试**（chk/passed/fails + sys.exit，无
    unittest.TestCase），`-m unittest scripts.test_make_article` 会加载成 0 项
    假绿 ⇒ 必须直接 `python scripts/test_make_article.py` 跑、认退出码，87 项绿。
    它因此单独放在 SCRIPT_TESTS 组，不走 unittest 加载器。

2026-12-16 P1 纳入 test_pub_reconcile：`pub_reconcile.py` 是为收敛「oneoff
写真值」造的正式对账脚本，`test_pub_reconcile.py` 16 项纯函数测试（不联网、
不碰 db、无写盘副作用）此前只被本地 run_all_tests 的 glob 发现，CI 白名单
漏收 ⇒ 补进 SUITE，让对账判据也受 CI 门禁保护。

2026-12-16 工具 A/B/C/D（backfill_remote_id / fix_published_at / fix_case_fields
/ ingest_cases）的隔离测试一并进 SUITE：四个工具都只接受调用方核验过的真值，
默认干跑、--apply 才写，测试全程临时库 + 临时 manifest/镜像，不碰真台账。
D 收敛批量造新 case（4 个 ingest oneoff），C 改已有 case 字段，动作不同。

用法：python scripts/ci_offline_suite.py
退出码：0 全绿 / 1 有失败 / 2 播种失败（环境问题，不算测试失败）
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile

from _bootstrap import DATA, ROOT, SCRIPTS  # noqa: E402  统一入口样板（P1-1）

# 顺序固定：先底层数据，再规则/闸，最后 E2E 判据
SUITE = [
    "test_case_store", "test_candidate_store", "test_atomicio",
    "test_ledger", "test_ledger_health", "test_scheduled_health",
    "test_zhihu_ledger_sync",
    "test_fifo_dedupe",
    "test_publish_one", "test_publish_slot", "test_verify_rules",
    "test_cdp_core", "test_wechat_text", "test_money_scale", "test_title_match",
    "test_score_table_guard", "test_handoff_contract",
    "test_reconcile_verdict", "test_hn_evidence",
    # 本轮新增
    "test_core_guards", "test_e2e_platform_readback",
    # 2026-12-16 P1：正式对账脚本的纯函数回归锁（本地早有，CI 白名单漏收）
    "test_pub_reconcile",
    # 2026-12-16 P1：manifest 字段修复的隔离测试（临时文件 + mock，不碰真台账）
    "test_repair_manifest_fields",
    # 2026-12-16 工具A：remote_id 回填的隔离测试（临时库 + 临时 manifest，不碰真台账）
    "test_backfill_remote_id",
    # 2026-12-16 工具B：published_at 只前进修正的隔离测试（同上，不碰真台账）
    "test_fix_published_at",
    # 2026-12-16 工具C：case 字段路径修正的隔离测试（临时库 + 临时镜像，不碰真台账）
    "test_fix_case_fields",
    # 2026-12-16 工具D：批量造新 case 的隔离测试（同上，收敛 4 个 ingest oneoff）
    "test_ingest_cases",
    # 公网 E2E：CI 无外网时脚本会 skipTest（诚实跳过，不假绿）
    "test_public_site_e2e",
    # 2026-12-16 从红灯收回（评分数据债已补 + baseline 快照隔离，见文件头）
    "test_fit_ready", "test_score_value_parity", "test_jargon",
    # 白名单自身的回归锁（防止红灯再次被悄悄移出 / 脚本式测试假绿）
    "test_ci_offline_suite",
]

# 脚本式测试：无 unittest.TestCase，`-m unittest` 加载会得到 0 项假绿。
# 必须直接执行脚本、认退出码（0 全绿 / 非 0 失败）。
SCRIPT_TESTS = ["test_make_article"]


def _fingerprint():
    """data/*.json 的 (size, sha256)，用于跑后校验零污染。"""
    out = {}
    for name in sorted(os.listdir(DATA)):
        if not name.endswith(".json"):
            continue
        p = os.path.join(DATA, name)
        with open(p, "rb") as f:
            b = f.read()
        out[name] = (len(b), hashlib.sha256(b).hexdigest())
    return out


def _seed(tmpdir):
    """从 JSON 播种临时库；CI 无 ledger.db 时这是唯一真值来源。"""
    db_path = os.path.join(tmpdir, "ledger.db")
    env = dict(os.environ, LEDGER_DB=db_path)
    r = subprocess.run(
        [sys.executable, "-X", "utf8", os.path.join(SCRIPTS, "import_to_db.py")],
        env=env, cwd=ROOT, capture_output=True, text=True,
        encoding="utf-8", errors="replace")
    if r.returncode != 0:
        sys.stderr.write(r.stdout + "\n" + r.stderr)
        return None, env
    return db_path, env


def main():
    before = _fingerprint()
    tmpdir = tempfile.mkdtemp(prefix="ci_suite_")
    db_path, env = _seed(tmpdir)
    if not db_path:
        print("✗ 播种临时库失败 —— 环境问题，不算测试失败", file=sys.stderr)
        return 2

    modules = ["scripts." + n for n in SUITE]
    r = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "unittest"] + modules,
        env=env, cwd=ROOT)
    rc = r.returncode

    # 脚本式测试（无 unittest.TestCase）：直接执行、认退出码，防止 0 项假绿。
    for name in SCRIPT_TESTS:
        path = os.path.join(SCRIPTS, name + ".py")
        s = subprocess.run([sys.executable, "-X", "utf8", path],
                           env=env, cwd=ROOT, timeout=300)
        if s.returncode:
            rc = 1
            print("✗ 脚本式测试 %s 失败（rc=%d）" % (name, s.returncode),
                  file=sys.stderr)

    after = _fingerprint()
    keys = sorted(set(before) | set(after))
    dirty = [k for k in keys if before.get(k) != after.get(k)]
    if dirty:
        print("✗ data/*.json 被测试改动：%s" % ", ".join(dirty), file=sys.stderr)
        rc = 1

    print("\n[ci_offline_suite] %d 个 unittest 模块 + %d 个脚本式测试，rc=%d，真值%s" % (
        len(SUITE), len(SCRIPT_TESTS), rc, "零污染" if not dirty else "被污染"))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
