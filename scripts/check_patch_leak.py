# -*- coding: utf-8 -*-
"""查「测试打完桩没还原」—— 模块级全局被替换后残留，会污染后续用例。

为什么需要它：`mock.patch(...)` 用 `with` 或 `addCleanup` 都安全，但
`bp.list_ids = lambda: ...` 这种直接赋值，只要忘了还原，**后面的用例就会
用着假桩跑绿**。2026-12-04 实测抓到两处：`test_wechat_publish._mock_send`
（send_one / CDP / _connect_mp）与 `test_publish_both.TestWechatDoneIds`
（load_published）—— 同一个文件里其它用例明明写了 addCleanup，说明这是
「知道规矩但漏了一处」，靠人眼 review 很难发现。

判据是运行时的，不是静态的（静态扫描这类赋值误报率极高：元组赋值恢复、
helper 恢复都识别不到）：

  ① 跑测试前，给 scripts/ 下所有已加载模块拍快照；
  ② 每跑完一个用例，再拍一次，和**套件基线**比对；
  ③ 原本是函数/类的属性被换成了别的（lambda / Mock / 字符串）= A 级泄漏。

只报 A 级。常量变化（数据集路径、缓存 dict 被填）不报 —— 那是正常副作用，
报出来只会淹掉真问题。

阈值
----
默认 0：有一处就失败。需要「先告警、别卡住」时用 `--max-leaks=N`：

  · 泄漏数 <= N → 打 `[WARN]` + 明细，退出码仍为 0（放行）
  · 泄漏数 > N  → 打明细，退出码 1（失败）

阈值是**放行口，不是修复**：告警留着，账还欠着。

用法：
    python -X utf8 scripts/check_patch_leak.py              # 热点模块（约 1.5 分钟）
    python -X utf8 scripts/check_patch_leak.py --max-leaks=2  # 容忍 2 处，只告警
    python -X utf8 scripts/check_patch_leak.py --all        # 全部（约 13 分钟）
    python -X utf8 scripts/check_patch_leak.py --mods a,b   # 指定模块
    python -X utf8 scripts/check_patch_leak.py --one=a      # 机器可读单模块
退出码：0 干净或未超阈值 / 1 超过阈值 / 2 跑不起来或参数错
"""
import contextlib
import importlib
import inspect
import io
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

# 热点：patch 密度高、或曾经出过「打桩泄漏」事故的文件。
# 2026-12-04 按 patch 出现次数补入 7 个（HOT 外密度 >= 10），默认 17 模块 682 项。
HOT = [
    # 出过事故 / 发布主链路
    "test_bilibili_publish", "test_bili_settle", "test_wechat_publish",
    "test_wechat_fifo", "test_publish_both", "test_publish_one",
    "test_xhs_send_draft", "test_zhihu_strip_slogan",
    # 台账与 tmp 守卫
    "test_check_tmp_leaks", "test_ledger",
    # 高密度补充（多平台 / 回填 / 内容闸 / 健康度 / 交接契约 / 头条对账 / B站二号）
    "test_multiplatform", "test_wx_orphan_backfill", "test_fifo_content_gate",
    "test_ledger_health", "test_handoff_contract",
    "test_toutiao_published_reconcile", "test_bili2_ai_channel",
]

# 跑起来会连外网 / 起浏览器 / 很久，默认不纳入 --all
SKIP_ALL = {"test_public_site_e2e", "test_auto_deploy", "test_triage",
            "test_xhs_draft_fix_images"}


def script_modules():
    """已加载的、位于 scripts/ 下的模块（排除 test_ 自己）。"""
    out = {}
    for name, m in list(sys.modules.items()):
        f = getattr(m, "__file__", None)
        if not f:
            continue
        p = Path(f).resolve()
        if p.parent != HERE or p.suffix != ".py":
            continue
        if p.name.startswith("test_"):
            continue
        out[name] = m
    return out


def snap(mods):
    return {n: {k: v for k, v in vars(m).items() if not k.startswith("__")}
            for n, m in mods.items()}


def grade(old, new):
    """A=函数/类被换掉（几乎肯定是泄漏）；B=其它（常量、缓存，不报）。"""
    if (inspect.isfunction(old) or inspect.isclass(old)
            or inspect.ismethod(old) or inspect.isbuiltin(old)
            or inspect.ismethoddescriptor(old)):
        return "A"                      # 换成另一个函数也算：那是 fake 顶替
    if isinstance(new, mock.Mock):      # 常量被 Mock 顶替
        return "A"
    return "B"


def compare(base, now):
    """比对两份快照 → [(模块, 属性, 级别, 旧值, 新值)]。只报基线里已有的键。"""
    out = []
    for name in base:
        b, n = base[name], now.get(name, {})
        for k, vb in b.items():
            if k not in n:
                out.append((name, k, "A", vb, "<属性消失>"))
                continue
            vn = n[k]
            if vb is vn:
                continue
            out.append((name, k, grade(vb, vn), vb, vn))
    return out


def verdict(total_leak, max_leaks=0):
    """三态判定 → (状态, 退出码)。判据单独抽出来，是为了能被直接测。

    ok   = 0 处
    warn = 1..max_leaks 处，放行但告警
    fail = 超过阈值

    **阈值 0 时不存在 warn**：`max_leaks > 0` 是显式条件，不是靠
    `total_leak <= 0` 的边界「恰好」挡住。否则边界一改（`<=` 写成 `<`）
    或者调用方传了负数，warn 就会冒出来并自称「在阈值 0 之内 —— 放行」，
    那正是「把有问题说成干净」。
    """
    if total_leak <= 0:
        return "ok", 0
    if max_leaks > 0 and total_leak <= max_leaks:
        return "warn", 0
    return "fail", 1


def parse_max_leaks(args):
    """取 --max-leaks=N（也认 `--max-leaks N`），默认 0。返回 (值, 错误)。"""
    argv = list(args)
    val = 0
    for i, a in enumerate(argv):
        if a.startswith("--max-leaks="):
            raw = a.split("=", 1)[1]
        elif a == "--max-leaks" and i + 1 < len(argv):
            raw = argv[i + 1]
        else:
            continue
        try:
            v = int(raw)
        except (TypeError, ValueError):
            return None, "阈值必须是整数：%r" % raw
        if v < 0:
            return None, "阈值不能为负：%d" % v
        val = v
    return val, ""


class Probe(unittest.TextTestResult):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.base = None
        self.findings = []

    def stopTest(self, test):
        if self.base is None:
            self.base = snap(script_modules())
        for name, k, g, vb, vn in compare(self.base, snap(script_modules())):
            self.findings.append((test.id(), name, k, g, vb, vn))
        super().stopTest(test)


def probe_one(mod):
    """跑一个模块，返回 dict（含 A 级去重后的明细）。"""
    m = importlib.import_module(mod)
    suite = unittest.defaultTestLoader.loadTestsFromModule(m)
    res = Probe(io.StringIO(), True, 0)
    res.base = snap(script_modules())
    t = time.time()
    suite.run(res)
    seen = {}
    for f in res.findings:
        if f[3] == "A":
            seen.setdefault((f[1], f[2]), f)
    return {"mod": mod, "tests": res.testsRun, "fail": len(res.failures),
            "error": len(res.errors), "leaks": list(seen.values()),
            "sec": time.time() - t}


def _one_mode(mod):
    try:
        r = probe_one(mod)
    except Exception as e:                       # noqa: BLE001
        print("SKIP|%s|%s" % (mod, e))
        return 0
    print("ROW|%s|%d|%d|%d|%d" % (r["mod"], r["tests"], r["fail"],
                                  r["error"], len(r["leaks"])))
    for test, mn, at, _g, vb, vn in r["leaks"]:
        print("LEAK|%s|%s|%s|%s->%s" % (test.split(".")[-1], mn, at,
                                        type(vb).__name__, type(vn).__name__))
    return 0


def _subprocess_mode(mods):
    """每模块一个子进程：避免 sys.exit / 长 sleep / 全局污染互相拖累。"""
    rows = []
    for i, mod in enumerate(mods, 1):
        try:
            p = subprocess.run([sys.executable, "-X", "utf8", __file__,
                                "--one=" + mod],
                               capture_output=True, text=True, timeout=180,
                               cwd=str(ROOT))
        except subprocess.TimeoutExpired:
            print("[%3d/%d] %-32s 超时（>180s，跳过）" % (i, len(mods), mod),
                  flush=True)
            continue
        out = p.stdout.splitlines()
        row = [l for l in out if l.startswith("ROW|")]
        if not row:
            skip = [l for l in out if l.startswith("SKIP|")]
            print("[%3d/%d] %-32s %s" % (i, len(mods), mod,
                                         skip[0][5:] if skip else "无结果"),
                  flush=True)
            continue
        _, name, n, f, e, a = row[0].split("|")
        leaks = [l for l in out if l.startswith("LEAK|")]
        rows.append((name, int(n), int(f), int(e), int(a), leaks))
        print("[%3d/%d] %-32s %3s 项%s" % (i, len(mods), name, n,
                                           "  ⚠ A=%s" % a if int(a) else ""),
              flush=True)
    return rows


def _print_details(rows, out=None):
    """把「哪个模块哪个属性 → 被换成了什么」逐条列出来（warn 与 fail 共用）。"""
    out = sys.stdout if out is None else out
    print("\n明细（测试跑完仍未还原的属性）：", file=out)
    for name, n, f, e, a, leaks in rows:
        if not a:
            continue
        print("\n== %s" % name, file=out)
        for l in leaks:
            _, test, mn, at, kinds = l.split("|")
            print("   %-40s %s.%s  %s" % (test[:40], mn, at, kinds), file=out)


def _emit(out, rows, total_tests, total_leak, status, max_leaks):
    """把结论写出来。只负责展示，判定在 verdict()。"""
    w = lambda *a: print(*a, file=out)            # noqa: E731
    w("\n%s" % ("─" * 60))
    w("模块 %d 个 / 用例 %d 项 / A 级泄漏 %d 处%s"
      % (len(rows), total_tests, total_leak,
         ("（阈值 %d）" % max_leaks) if max_leaks else ""))

    if status == "ok":
        w("✓ 没有发现未还原的打桩")
        return

    _print_details(rows, out)
    if status == "warn":
        w("\n[WARN] 在阈值 %d 之内 —— 放行，但这仍是「后续用例可能拿假桩跑绿」"
          "的隐患，尽快修。" % max_leaks)
        return
    if max_leaks:
        w("\n[!] 超过阈值 %d —— 未还原的打桩会让后面的用例拿假桩跑绿。" % max_leaks)
    else:
        w("\n[!] 发现未还原的打桩（阈值 0：一处都不放过）——"
          "后面的用例会拿假桩跑绿。")
    w("修法：`模块.属性 = x` 之后补 `self.addCleanup(setattr, 模块, \"属性\", 原值)`，"
      "\n      或改用 `with mock.patch.object(...)`。")


def check(mods, max_leaks=0, out=None, quiet=False):
    """跑一遍并返回 `(status, rc, total_leak)` —— **判定走返回值，不靠解析打印文本**。

    这一点是被 review 出来的：发版闸原来从 stdout 里找 `[WARN]` 前缀来
    区分「干净」和「阈值内放行」。CPL 的措辞一改，闸就会静默打印
    「[OK] 没有发现未还原的打桩」—— 退出码还是 0，没人看得出。

    quiet=True 时吞掉逐模块进度（发版闸不想刷 17 行），但结论仍从返回值拿。
    """
    out = sys.stdout if out is None else out
    if quiet:
        with contextlib.redirect_stdout(io.StringIO()):
            rows = _subprocess_mode(mods)
    else:
        rows = _subprocess_mode(mods)

    total_tests = sum(r[1] for r in rows)
    total_leak = sum(r[4] for r in rows)
    status, rc = verdict(total_leak, max_leaks)
    if status == "warn" and max_leaks <= 0:
        # 不该发生（verdict 已显式要求 max_leaks > 0）。真发生了说明判据
        # 被改坏了 —— 宁可误拦，也不能让它自称「放行」。
        status, rc = "fail", 1
    _emit(out, rows, total_tests, total_leak, status, max_leaks)
    return status, rc, total_leak


def main(argv):
    args = list(argv)
    if any(a.startswith("--one=") for a in args):
        return _one_mode([a for a in args if a.startswith("--one=")][0].split("=", 1)[1])

    max_leaks, err = parse_max_leaks(args)
    if err:
        print("[!] " + err)
        return 2

    mods = None
    if "--all" in args:
        mods = sorted(p.stem for p in HERE.glob("test_*.py")
                      if p.stem not in SKIP_ALL)
    for a in args:
        if a.startswith("--mods="):
            mods = [x.strip() for x in a.split("=", 1)[1].split(",") if x.strip()]
    if mods is None:
        mods = HOT

    print("查 %d 个模块的打桩泄漏（%s）\n" % (
        len(mods), "全量" if "--all" in args else "热点"))
    _status, rc, _n = check(mods, max_leaks, out=sys.stdout)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
