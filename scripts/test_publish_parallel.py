#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""并行发布执行器回归锁（2026-12-19 发布提速第二轮新建）。

钉死五件事：
1. **分组**：同浏览器的平台必须落在同一条 lane（组内串行），不同浏览器才并行；
   未登记 lane 的平台直接拒绝，不许默默塞进某条 lane。
2. **门禁**：缺省干跑 —— 子进程命令里不许出现 `--yes`；真发才带。
3. **人工道**：公众号（扫码）与阿里云（滑块）分属不同 lane，但同一时刻只放一个。
4. **逃生开关**：`CASE_LIB_PUBLISH_PARALLEL=0` 退回全串行。
5. **并发写盘**：manifest 的「读-改-写」在多线程/多进程下不丢账（后写者不吃先写者）。
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import publish_parallel as PP                                  # noqa: E402
from multiplatform import state as S                           # noqa: E402


class TestLanes(unittest.TestCase):
    def test_十个平台分五条lane(self):
        groups = PP.lanes_for(list(PP.LANE_OF))
        self.assertEqual(len(groups), 5)
        by_lane = dict(groups)
        self.assertEqual(by_lane["cdp:9223"], ["toutiao", "xhs", "bilibili"])
        self.assertEqual(by_lane["cdp:9224"], ["bilibili2", "csdn"])
        self.assertEqual(by_lane["cdp:9228"], ["tencentcloud", "aliyun"])
        self.assertEqual(by_lane["cdp:9222"], ["wechat"])
        self.assertEqual(by_lane["rest"], ["cnblogs", "zhihu"])

    def test_同浏览器平台必须同lane(self):
        """头条/小红书/B站一号共用 9223 —— 拆开并行就是互相抢 tab。"""
        lanes = {p: l for l, ps in PP.lanes_for(list(PP.LANE_OF)) for p in ps}
        self.assertEqual(lanes["toutiao"], lanes["xhs"])
        self.assertEqual(lanes["xhs"], lanes["bilibili"])
        self.assertEqual(lanes["tencentcloud"], lanes["aliyun"])
        self.assertNotEqual(lanes["bilibili"], lanes["bilibili2"])
        self.assertNotEqual(lanes["csdn"], lanes["toutiao"])

    def test_未登记平台拒绝(self):
        with self.assertRaises(SystemExit):
            PP.lanes_for(["juejin"])

    def test_lane内保持传入顺序(self):
        groups = dict(PP.lanes_for(["bilibili", "xhs", "toutiao"]))
        self.assertEqual(groups["cdp:9223"], ["bilibili", "xhs", "toutiao"])


class TestEscapeSwitch(unittest.TestCase):
    def test_默认开启(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CASE_LIB_PUBLISH_PARALLEL", None)
            self.assertTrue(PP.parallel_enabled())

    def test_置0退回串行(self):
        with mock.patch.dict(os.environ, {"CASE_LIB_PUBLISH_PARALLEL": "0"}):
            self.assertFalse(PP.parallel_enabled())

    def test_串行时只有一条lane(self):
        """逃生开关打开 ⇒ run() 内部把全部平台并成一条串行 lane。"""
        seen = []

        def fake(platform, yes, extra, timeout, log_path):
            seen.append(platform)
            return {"platform": platform, "rc": 0, "seconds": 0.0, "log": ""}

        with mock.patch.dict(os.environ, {"CASE_LIB_PUBLISH_PARALLEL": "0"}), \
                mock.patch.object(PP, "_run_platform", fake):
            rc, res = PP.run(["wechat", "toutiao", "csdn"], yes=False)
        self.assertEqual(rc, 0)
        self.assertEqual(seen, ["wechat", "toutiao", "csdn"])   # 顺序不乱
        self.assertEqual(len(res), 3)


class FakePopen(object):
    """最小可用的 Popen 替身：立刻吐完输出并返回 rc。"""

    def __init__(self, cmd, **kw):
        self.cmd = cmd
        self.kwargs = kw
        self.stdout = iter(["（干跑）将会执行：…\n"])
        self.killed = False

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.killed = True


class TestYesGate(unittest.TestCase):
    def _capture(self, yes):
        cmds = []

        def fake_popen(cmd, **kw):
            cmds.append(list(cmd))
            return FakePopen(cmd, **kw)

        with mock.patch.object(PP.subprocess, "Popen", fake_popen), \
                mock.patch.object(PP, "LOG_DIR", tempfile.mkdtemp()):
            rc, res = PP.run(["cnblogs"], yes=yes)
        self.assertEqual(rc, 0)
        return cmds

    def test_干跑不带yes(self):
        for cmd in self._capture(False):
            self.assertNotIn("--yes", cmd)
            self.assertIn("--platform", cmd)

    def test_真发才带yes(self):
        for cmd in self._capture(True):
            self.assertIn("--yes", cmd)

    def test_每个平台一个独立子进程(self):
        cmds = self._capture(False)
        self.assertEqual(len(cmds), 1)
        self.assertTrue(cmds[0][-2] in ("--platform", "cnblogs")
                        or "cnblogs" in cmds[0])


class TestHumanLane(unittest.TestCase):
    def test_人工平台不并发(self):
        """公众号与阿里云在不同 lane，但人工道同一时刻只放一个。"""
        spans = []
        lock = threading.Lock()

        def fake(platform, yes, extra, timeout, log_path):
            t0 = time.time()
            time.sleep(0.25)
            with lock:
                spans.append((platform, t0, time.time()))
            return {"platform": platform, "rc": 0, "seconds": 0.25, "log": ""}

        with mock.patch.object(PP, "_run_platform", fake):
            rc, _ = PP.run(["wechat", "aliyun", "cnblogs"], yes=False)
        self.assertEqual(rc, 0)
        human = [s for s in spans if s[0] in PP.HUMAN_PLATFORMS]
        self.assertEqual(len(human), 2)
        # 两段人工区间不许重叠
        a, b = sorted(human, key=lambda s: s[1])
        self.assertGreaterEqual(b[1], a[2] - 0.02,
                                "人工道被击穿：%s 与 %s 同时在跑" % (a[0], b[0]))

    def test_自动平台不受人工道限制(self):
        """自动平台该并行还是并行（人工道只卡人工平台）。"""
        spans = []
        lock = threading.Lock()

        def fake(platform, yes, extra, timeout, log_path):
            t0 = time.time()
            time.sleep(0.25)
            with lock:
                spans.append((platform, t0, time.time()))
            return {"platform": platform, "rc": 0, "seconds": 0.25, "log": ""}

        with mock.patch.object(PP, "_run_platform", fake):
            PP.run(["cnblogs", "zhihu", "csdn"], yes=False)
        # cnblogs/zhihu 同 lane（rest）串行；csdn 在 9224 lane ⇒ 与 rest 有重叠
        by = {p: (a, b) for p, a, b in spans}
        self.assertGreater(by["csdn"][0], 0)
        overlap = min(by["csdn"][1], by["cnblogs"][1]) - max(
            by["csdn"][0], by["cnblogs"][0])
        self.assertGreater(overlap, 0.05, "跨 lane 没有并行：%r" % (spans,))


class TestManifestConcurrentPatch(unittest.TestCase):
    """并行发布最危险的一处：manifest 读-改-写竞态（红线 #22/#24 的并发版）。"""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "publish_manifest.json")
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({}, f)

    def test_多线程不丢账(self):
        def worker(w):
            for i in range(10):
                S.patch_manifest_one("case-%d-%d" % (w, i), "wechat",
                                     {"state": "published", "remote_id": str(i)},
                                     path=self.path)

        ts = [threading.Thread(target=worker, args=(w,)) for w in range(6)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        disk = json.load(open(self.path, encoding="utf-8"))
        self.assertEqual(len(disk), 60, "丢了 %d 条" % (60 - len(disk)))

    def test_多进程不丢账(self):
        code = (
            "import sys, os; sys.path.insert(0, %r)\n"
            "from multiplatform import state as S\n"
            "w = int(sys.argv[2])\n"
            "for i in range(10):\n"
            "    S.patch_manifest_one('case-%%d-%%d' %% (w, i), 'wechat',\n"
            "                        {'state': 'published'}, path=sys.argv[1])\n"
            % HERE)
        procs = [subprocess.Popen([sys.executable, "-X", "utf8", "-c", code,
                                   self.path, str(w)],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                 for w in range(4)]
        for p in procs:
            out, err = p.communicate(timeout=120)
            self.assertEqual(p.returncode, 0, err.decode("utf-8", "replace"))
        disk = json.load(open(self.path, encoding="utf-8"))
        self.assertEqual(len(disk), 40, "多进程 patch 丢了 %d 条" % (40 - len(disk)))

    def test_临时文件名带pid(self):
        """两个进程同时写同一个 `.tmp` 再各自 replace ⇒ 可能换上半截内容。"""
        seen = []
        real_replace = os.replace

        def spy(src, dst):
            seen.append(src)
            return real_replace(src, dst)

        with mock.patch.object(S.os, "replace", spy):
            S.save_manifest_obj({"a": {"wechat": {"state": "published"}}},
                                self.path)
        self.assertTrue(seen)
        self.assertIn(str(os.getpid()), os.path.basename(seen[0]))

    def test_写后不留临时文件(self):
        S.save_manifest_obj({"a": {}}, self.path)
        leftovers = [f for f in os.listdir(self.dir) if ".tmp" in f]
        self.assertEqual(leftovers, [])


class TestDbBusyTimeout(unittest.TestCase):
    def test_写锁等待30秒(self):
        import db
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.db")
            with mock.patch.dict(os.environ, {"LEDGER_DB": p}):
                conn = db.get_conn()
                try:
                    v = conn.execute("PRAGMA busy_timeout").fetchone()[0]
                finally:
                    db.close_conn()
        self.assertEqual(v, 30000)


if __name__ == "__main__":
    unittest.main()
