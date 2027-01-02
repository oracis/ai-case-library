#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""人工闸提醒（扫码 / 拖滑块）：把浏览器窗口拉到最前 + 响一声。

为什么要有它（2027-01-02）
--------------------------
发布链路里只剩两个人动手的闸：公众号「微信验证」扫码、阿里云滑块。
两条脚本本来就会打印提示并原地等待，但**只打印到 stdout**：
  · `publish_parallel` 用管道收集子进程输出再加前缀，终端上混在十几路日志里；
  · 9222 / 9228 两个有头 Chrome 常驻在后台，新弹的验证框可能被别的窗口挡住；
  · 人离开屏幕/看别的窗口时没有任何声音提示，等超时重跑等于白等一轮。

这里只做两件不改变任何协议的小事：
  1. `bring_to_front(cdp)` —— 让已连接的页面 `Page.bringToFront`（Chrome 会把
     对应标签页/窗口提到最前；Tab 在常驻浏览器里最常用）。
  2. `beep(n)` —— Windows 走 `MessageBeep`，其它平台退化为 stdout `\\a`。
任何一步失败都**静默吞掉**：提醒是锦上添花，绝不能把正在等的发布打挂。

关掉响铃（批量自测/安静环境）：设环境变量 `CASE_LIB_ALERT_BEEP=0`。
"""
from __future__ import print_function

import os
import sys


def _beep_enabled():
    return str(os.environ.get("CASE_LIB_ALERT_BEEP", "1")).strip() != "0"


def bring_to_front(cdp=None):
    """把 cdp 当前页面所在标签页提到最前。失败返回 False，不抛异常。"""
    if cdp is None:
        return False
    fn = getattr(cdp, "send", None)
    if not callable(fn):
        return False
    try:
        fn("Page.bringToFront")
        return True
    except Exception:                                       # noqa: BLE001
        # 有些调用方（单测假对象 / 未 attach 页面的 CDP）没有页面会话
        return False


def beep(times=1):
    """响 `times` 声提示音。Windows 用 MessageBeep，其余平台打印 \\a。"""
    if not _beep_enabled():
        return False
    try:
        n = max(1, int(times))
    except (TypeError, ValueError):
        n = 1
    if sys.platform == "win32":
        try:
            import ctypes
            for _ in range(n):
                # 0x00000040 = MB_ICONASTERISK（系统默认提示音，不抢焦点）
                ctypes.windll.user32.MessageBeep(0x00000040)
            return True
        except Exception:                                   # noqa: BLE001
            pass
    try:
        sys.stdout.write("\a" * n)
        sys.stdout.flush()
        return True
    except Exception:                                       # noqa: BLE001
        return False


def alert(cdp=None, beep_times=1, text=""):
    """置前 + 响铃（+ 可选打印一行并 flush）。永不抛异常。"""
    ok_front = bring_to_front(cdp)
    if _beep_enabled():
        beep(beep_times)
    if text:
        try:
            print(text, flush=True)
        except Exception:                                   # noqa: BLE001
            pass
    return ok_front


__all__ = ["bring_to_front", "beep", "alert"]
