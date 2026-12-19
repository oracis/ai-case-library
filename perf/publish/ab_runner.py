#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`ab_cmd.py` 的子进程执行器：`python ab_runner.py <old|new> <脚本> [参数…]`。

`old` 时把 `cdp_core.CDP._enable_and_grab_context` 换回 2026-12-19 之前的实现
（`send()` 发 Runtime.enable → 吞事件帧；读 `params.id` → 恒 None；等满 timeout）。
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


def _legacy_ctx(self, timeout=6, full=False):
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
    mode = sys.argv[1]
    rest = sys.argv[2:]
    if mode == "old":
        cdp_core.CDP._enable_and_grab_context = _legacy_ctx
    target = rest[0]
    if not os.path.isabs(target):
        target = os.path.join(ROOT, target)
    sys.argv = [target] + rest[1:]
    try:
        runpy.run_path(target, run_name="__main__")
    except SystemExit as e:
        return int(e.code or 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
