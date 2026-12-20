#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""单次跑公众号只读对账（供 A/B 配对用）。`--mode old|new`。

`old` = 复刻 2026-12-19 之前的行为：
  · `_enable_and_grab_context` 用 `send()` 发 Runtime.enable、读 `params.id`
    （恒 None）、等满 timeout；
  · `_xhr_json` 每页都 `refresh_context=True`。
`new` = 当前工作区实现。

**只读**：跑的是 `wechat_fifo.py` 默认模式（对账 + 打印候选），不带 `--go`。
"""

import json
import os
import runpy
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
for p in (SCRIPTS, ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

import cdp_core                                                # noqa: E402
import wechat_sync as ws                                       # noqa: E402


def _legacy_ctx(self, timeout=6, full=False):
    """旧实现：send() 会吞事件帧 + 读错参数层级 ⇒ 永远抓不到、白等满 timeout。"""
    try:
        self.send("Runtime.enable")
    except Exception:                                          # noqa: BLE001
        pass
    end = time.time() + timeout
    best = None
    while time.time() < end:
        if not self._ws_readable(0.3):
            if best is not None:
                break
            continue
        try:
            raw = self.ws.recv_text()
        except Exception:                                      # noqa: BLE001
            break
        try:
            ev = json.loads(raw)
        except Exception:                                      # noqa: BLE001
            continue
        if ev.get("method") == "Runtime.executionContextCreated":
            p = ev.get("params", {})
            if p.get("auxData", {}).get("isDefault"):
                best = p.get("id")
        elif ev.get("method") == "Runtime.executionContextsCleared":
            best = None
    return best


def main():
    mode = "new"
    if "--mode" in sys.argv:
        mode = sys.argv[sys.argv.index("--mode") + 1]
    if mode == "old":
        cdp_core.CDP._enable_and_grab_context = _legacy_ctx
        _orig = ws._xhr_json
        ws._xhr_json = lambda cdp, url, refresh=True: _orig(cdp, url, True)

    target = os.path.join(SCRIPTS, "wechat_fifo.py")
    sys.argv = [target]
    t0 = time.time()
    rc = 0
    try:
        runpy.run_path(target, run_name="__main__")
    except SystemExit as e:
        rc = int(e.code or 0)
    wall = time.time() - t0
    sys.stderr.write("\n@@WALL %.1f mode=%s rc=%d\n" % (wall, mode, rc))
    return rc


if __name__ == "__main__":
    sys.exit(main())
