#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""harvest_sync.py 的测试：临时仓库 + 本地 bare remote 验完整提交流程，不联网。

覆盖点（harvest.py 用假脚本替代，只验 git 机制与失败路径）：
  · 首建 data 分支（无父提交）；后续提交的父必须是 origin/data 旧 tip
  · 无新增（队列与 origin/data 逐字节一致）不造空提交
  · 采集失败 / JSON 写坏 / 被追踪 data 文件被脏 / 暂存区有改动 → 中止，远程不动
  · --dry-run 透传 --dry-run 给 harvest.py 且不提交
  · 推送失败返回 1 且远程不动
  · 本机 main 指针不动、索引始终干净（队列文件不留在暂存区）
  · 取回队列按字节还原（LF 不被翻成 CRLF），坏文件下次运行会被 origin/data 覆盖修复

用法：python -X utf8 -m unittest scripts.test_harvest_sync
"""
import argparse
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, "scripts", "harvest_sync.py")
BOOT = os.path.join(REPO, "scripts", "_bootstrap.py")

FAKE_HARVEST = """# -*- coding: utf-8 -*-
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
mode = ""
mp = os.path.join(ROOT, "scripts", "_fake_mode.txt")
if os.path.exists(mp):
    with open(mp, encoding="utf-8") as f:
        mode = f.read().strip()
kind, _, arg = mode.partition(":")
add = int(arg) if arg else 0

with open(os.path.join(ROOT, "harvest_calls.txt"), "a", encoding="utf-8") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")

if kind == "fail":
    print("采集源挂了")
    sys.exit(3)

if "--dry-run" in sys.argv:
    print("dry-run: 不写入")
    sys.exit(0)


def read_json(p, default):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


inbox_p = os.path.join(ROOT, "data", "inbox.json")
arch_p = os.path.join(ROOT, "data", "inbox_archive.json")
last_p = os.path.join(ROOT, "data", "last_harvest.json")

if kind == "badjson":
    with open(inbox_p, "w", encoding="utf-8") as f:
        f.write("{broken")
    print("写了坏 JSON")
    sys.exit(0)

if kind == "dirtycases":
    with open(os.path.join(ROOT, "data", "cases.json"), "a", encoding="utf-8") as f:
        f.write("\\n")
    print("弄脏了 cases.json")
    sys.exit(0)

if kind == "add":
    inbox = read_json(inbox_p, [])
    arch = read_json(arch_p, [])
    for i in range(add):
        inbox.append({"id": "new-%d-%d" % (len(inbox), i)})
    with open(inbox_p, "w", encoding="utf-8") as f:
        json.dump(inbox, f)
    with open(arch_p, "w", encoding="utf-8") as f:
        json.dump(arch, f)
    report = {"added": add, "by_source": {"hn": add}, "inbox_total": len(inbox),
              "archive_total": len(arch),
              "top": [{"name": "Demo", "source": "hn", "headline": "h", "url": "u"}]}
    with open(last_p, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False)
    print("fake harvest added %d" % add)
sys.exit(0)
"""


class HarvestSyncTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp_root = tempfile.mkdtemp(prefix="hs_test_")
        empty = os.path.join(cls._tmp_root, "empty.gitconfig")
        with open(empty, "w", encoding="utf-8", newline="") as f:
            f.write("")
        cls._old_env = {}
        # 隔离本机 git 全局/系统配置，避免测试受 user.name / 代理 / 钩子影响
        for k, v in (("GIT_CONFIG_GLOBAL", empty), ("GIT_CONFIG_SYSTEM", empty),
                     ("GIT_TERMINAL_PROMPT", "0")):
            cls._old_env[k] = os.environ.get(k)
            os.environ[k] = v

    @classmethod
    def tearDownClass(cls):
        for k, v in cls._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(cls._tmp_root, ignore_errors=True)

    # ---------- 辅助 ----------
    def _git(self, cwd, *args, timeout=60):
        p = subprocess.run(["git"] + list(args), cwd=cwd, env=dict(os.environ),
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        return p.returncode, ((p.stdout or "") + (p.stderr or "")).strip()

    def _remote_bytes(self, remote, *args):
        p = subprocess.run(["git"] + list(args), cwd=remote, env=dict(os.environ),
                           capture_output=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout

    def _write(self, path, content):
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(content)

    def _make_repo(self, name):
        base = os.path.join(self._tmp_root, "%s_%s" % (self._testMethodName, name))
        remote = os.path.join(base, "remote.git")
        repo = os.path.join(base, "repo")
        os.makedirs(base)
        rc, out = self._git(base, "init", "--bare", remote)
        self.assertEqual(rc, 0, out)
        os.makedirs(os.path.join(repo, "scripts"))
        os.makedirs(os.path.join(repo, "data"))
        self._write(
            os.path.join(repo, ".gitignore"),
            "data/inbox.json\ndata/inbox_archive.json\ndata/last_harvest.json\n"
            "logs/\nscripts/_fake_mode.txt\nharvest_calls.txt\n")
        self._write(os.path.join(repo, "data", "cases.json"), "[]\n")
        shutil.copy2(SRC, os.path.join(repo, "scripts", "harvest_sync.py"))
        shutil.copy2(BOOT, os.path.join(repo, "scripts", "_bootstrap.py"))
        self._write(os.path.join(repo, "scripts", "harvest.py"), FAKE_HARVEST)
        self._write(os.path.join(repo, "scripts", "_fake_mode.txt"), "noop\n")
        self._git(repo, "init")
        self._git(repo, "config", "--local", "user.name", "tester")
        self._git(repo, "config", "--local", "user.email", "tester@example.com")
        self._git(repo, "add", "-A")
        rc, out = self._git(repo, "commit", "-m", "seed")
        self.assertEqual(rc, 0, out)
        rc, out = self._git(repo, "remote", "add", "origin", remote.replace("\\", "/"))
        self.assertEqual(rc, 0, out)
        branch = self._git(repo, "rev-parse", "--abbrev-ref", "HEAD")[1].strip()
        rc, out = self._git(repo, "push", "-u", "origin", branch)
        self.assertEqual(rc, 0, out)
        return repo, remote

    def _load(self, repo):
        """从临时仓库加载 harvest_sync 模块（它的 _bootstrap 指向临时仓库）。"""
        scripts_dir = os.path.join(repo, "scripts")
        old_path = list(sys.path)
        old_mod = sys.modules.pop("_bootstrap", None)
        sys.path.insert(0, scripts_dir)
        try:
            path = os.path.join(scripts_dir, "harvest_sync.py")
            spec = importlib.util.spec_from_file_location(
                "hs_%s_%s" % (self._testMethodName, os.path.basename(repo)), path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        finally:
            sys.path[:] = old_path
            sys.modules.pop("_bootstrap", None)
            if old_mod is not None:
                sys.modules["_bootstrap"] = old_mod
        self.assertEqual(os.path.normcase(mod.ROOT), os.path.normcase(repo))
        return mod

    def _set_mode(self, repo, mode):
        self._write(os.path.join(repo, "scripts", "_fake_mode.txt"), mode + "\n")

    def _args(self, **kw):
        d = {"source": "all", "limit": 40, "max_inbox": None, "dry_run": False}
        d.update(kw)
        return argparse.Namespace(**d)

    def _run(self, mod, args):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = mod.run(args)
        return rc, buf.getvalue()

    def _tip(self, remote):
        rc, out = self._git(remote, "rev-parse", "--verify", "-q", "refs/heads/data")
        return out.strip() if rc == 0 else ""

    def _staged(self, repo):
        return self._git(repo, "diff", "--cached", "--name-only")[1]

    # ---------- 用例 ----------
    def test_01_first_run_creates_data_branch(self):
        repo, remote = self._make_repo("r1")
        mod = self._load(repo)
        main_before = self._git(repo, "rev-parse", "HEAD")[1]
        self._set_mode(repo, "add:2")
        rc, out = self._run(mod, self._args())
        self.assertEqual(rc, 0, out)
        tip = self._tip(remote)
        self.assertTrue(tip, "data 分支未创建")
        _, parents = self._git(remote, "rev-list", "--parents", "-n", "1", tip)
        self.assertEqual(len(parents.split()), 1, "首建应无父提交：" + parents)
        _, subj = self._git(remote, "log", "-1", "--format=%s", tip)
        day = datetime.now().strftime("%Y-%m-%d")
        self.assertEqual(subj, "采集：新增 2 条素材（%s）" % day)
        raw = self._remote_bytes(remote, "show", tip + ":data/inbox.json")
        self.assertEqual(len(json.loads(raw.decode("utf-8"))), 2)
        self.assertNotIn(b"\r\n", raw, "队列写回/入树不能有 CRLF")
        self.assertEqual(self._git(repo, "rev-parse", "HEAD")[1], main_before,
                         "本地 main 指针不许动")
        self.assertEqual(self._staged(repo), "")
        self.assertEqual(self._git(repo, "status", "--porcelain")[1], "")
        with open(os.path.join(repo, "data", "inbox.json"), encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)), 2, "本地工作区队列应已更新")

    def test_02_increment_parents_on_origin_data(self):
        repo, remote = self._make_repo("r2")
        mod = self._load(repo)
        main_before = self._git(repo, "rev-parse", "HEAD")[1]
        self._set_mode(repo, "add:2")
        self.assertEqual(self._run(mod, self._args())[0], 0)
        tip1 = self._tip(remote)
        self._set_mode(repo, "add:1")
        rc, out = self._run(mod, self._args())
        self.assertEqual(rc, 0, out)
        tip2 = self._tip(remote)
        self.assertNotEqual(tip2, tip1)
        _, parents = self._git(remote, "rev-list", "--parents", "-n", "1", tip2)
        self.assertEqual(parents.split()[1:], [tip1], "父提交必须是 origin/data 旧 tip")
        _, subj = self._git(remote, "log", "-1", "--format=%s", tip2)
        self.assertIn("新增 1 条素材", subj)
        raw = self._remote_bytes(remote, "show", tip2 + ":data/inbox.json")
        self.assertEqual(len(json.loads(raw.decode("utf-8"))), 3,
                         "应在旧队列上追加而不是覆盖")
        self.assertEqual(self._git(repo, "rev-parse", "HEAD")[1], main_before)
        self.assertEqual(self._staged(repo), "")

    def test_03_nochange_no_commit(self):
        repo, remote = self._make_repo("r3")
        mod = self._load(repo)
        self._set_mode(repo, "add:2")
        self.assertEqual(self._run(mod, self._args())[0], 0)
        tip = self._tip(remote)
        self._set_mode(repo, "noop")
        rc, out = self._run(mod, self._args())
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._tip(remote), tip, "无新增不该造提交")
        self.assertIn("队列与 data 分支一致", out)
        self.assertEqual(self._staged(repo), "")

    def test_04_first_run_no_files_is_noop(self):
        repo, remote = self._make_repo("r4")
        mod = self._load(repo)
        self._set_mode(repo, "noop")
        rc, out = self._run(mod, self._args())
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._tip(remote), "", "没采集结果不该创建空 data 分支")
        self.assertIn("没有队列文件可提交", out)
        self.assertEqual(self._staged(repo), "")

    def test_05_bad_json_aborts_and_next_run_restores(self):
        repo, remote = self._make_repo("r5")
        mod = self._load(repo)
        self._set_mode(repo, "add:2")
        self.assertEqual(self._run(mod, self._args())[0], 0)
        tip = self._tip(remote)
        self._set_mode(repo, "badjson")
        rc, out = self._run(mod, self._args())
        self.assertEqual(rc, 1, out)
        self.assertIn("校验失败", out)
        self.assertEqual(self._tip(remote), tip, "JSON 坏时远程必须不动")
        self._set_mode(repo, "noop")
        rc, out = self._run(mod, self._args())
        self.assertEqual(rc, 0, out)
        with open(os.path.join(repo, "data", "inbox.json"), encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)), 2, "坏文件应被 origin/data 版本覆盖修复")

    def test_06_harvest_failure_aborts(self):
        repo, remote = self._make_repo("r6")
        mod = self._load(repo)
        self._set_mode(repo, "add:2")
        self.assertEqual(self._run(mod, self._args())[0], 0)
        tip = self._tip(remote)
        self._set_mode(repo, "fail")
        rc, out = self._run(mod, self._args())
        self.assertEqual(rc, 1, out)
        self.assertIn("采集失败", out)
        self.assertEqual(self._tip(remote), tip)
        self.assertEqual(self._staged(repo), "")

    def test_07_dirty_tracked_data_aborts(self):
        repo, remote = self._make_repo("r7")
        mod = self._load(repo)
        self._set_mode(repo, "add:2")
        self.assertEqual(self._run(mod, self._args())[0], 0)
        tip = self._tip(remote)
        self._set_mode(repo, "dirtycases")
        rc, out = self._run(mod, self._args())
        self.assertEqual(rc, 1, out)
        self.assertIn("被追踪的 data/ 文件被改动", out)
        self.assertEqual(self._tip(remote), tip)
        self.assertEqual(self._staged(repo), "")

    def test_08_dirty_index_aborts_before_harvest(self):
        repo, remote = self._make_repo("r8")
        mod = self._load(repo)
        self._write(os.path.join(repo, "README.txt"), "x\n")
        self._git(repo, "add", "README.txt")
        self._set_mode(repo, "add:2")
        rc, out = self._run(mod, self._args())
        self.assertEqual(rc, 1, out)
        self.assertIn("暂存区里已有别的改动", out)
        self.assertEqual(self._tip(remote), "")
        self.assertIn("README.txt", self._staged(repo), "人工暂存改动必须原样保留")
        self.assertFalse(os.path.exists(os.path.join(repo, "harvest_calls.txt")),
                         "前置检查失败时不该跑采集")

    def test_09_dry_run_via_cli(self):
        repo, remote = self._make_repo("r9")
        mod = self._load(repo)
        self._set_mode(repo, "add:2")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = mod.main(["--source", "hn", "--limit", "5", "--dry-run"])
        out = buf.getvalue()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._tip(remote), "")
        with open(os.path.join(repo, "harvest_calls.txt"), encoding="utf-8") as f:
            calls = f.read()
        self.assertIn("--source hn", calls)
        self.assertIn("--limit 5", calls)
        self.assertIn("--dry-run", calls)
        self.assertIn("演练结束", out)
        self.assertEqual(self._staged(repo), "")

    def test_10_push_failure_returns_1_and_keeps_remote(self):
        repo, remote = self._make_repo("r10")
        mod = self._load(repo)
        self._set_mode(repo, "add:2")
        self.assertEqual(self._run(mod, self._args())[0], 0)
        tip = self._tip(remote)
        self._set_mode(repo, "add:1")
        orig = mod.push_data
        mod.push_data = lambda sha: (1, "! [rejected] non-fast-forward")
        try:
            rc, out = self._run(mod, self._args())
        finally:
            mod.push_data = orig
        self.assertEqual(rc, 1, out)
        self.assertIn("推送失败", out)
        self.assertEqual(self._tip(remote), tip)
        self.assertEqual(self._staged(repo), "")

    def test_11_missing_queue_on_disk_aborts_stage(self):
        repo, remote = self._make_repo("r11")
        mod = self._load(repo)
        self._set_mode(repo, "add:2")
        self.assertEqual(self._run(mod, self._args())[0], 0)
        tip = self._tip(remote)
        os.remove(os.path.join(repo, "data", "inbox.json"))
        status, info = mod.stage_and_commit(True, "采集：测试")
        self.assertEqual(status, "error")
        self.assertIn("放弃本次提交", info)
        self.assertEqual(self._tip(remote), tip)
        self.assertEqual(self._staged(repo), "")

    def test_12_heal_remote_data_ref(self):
        repo, remote = self._make_repo("r12")
        mod = self._load(repo)
        self._set_mode(repo, "add:2")
        self.assertEqual(self._run(mod, self._args())[0], 0)
        tip = self._tip(remote)
        self._git(repo, "update-ref", "-d", "refs/remotes/origin/data")
        self.assertNotEqual(self._git(repo, "rev-parse", "--verify", "-q",
                                      "origin/data")[0], 0)
        note = mod.heal_remote_data_ref(tip)
        self.assertTrue(note, "引用缺失时应补齐并给提示")
        rc, cur = self._git(repo, "rev-parse", "--verify", "-q", "origin/data")
        self.assertEqual(rc, 0, cur)
        self.assertEqual(cur.strip(), tip)


if __name__ == "__main__":
    unittest.main()
