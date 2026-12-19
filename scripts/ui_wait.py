#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""条件等待原语（2026-12-18 发布提速）：把固定 `time.sleep(N)` 换成
「条件成立立刻返回，到期按原时长兜底」的轮询。

背景：发布链里大量固定等待（页面打开后睡 10s、点发布后睡 16s、等封面回图睡
4s×10 …）是按「最慢的一次」拍的时间常数。单平台发布 wall time 200s+ 里绝大多数
是这些空等 —— 实际页面/接口往往 0.5~2s 就好了。

铁律（不改变发布语义）：
  · **最坏等待不增加**：`timeout` 一律取原来的固定秒数（个别 +0.5s 容差已注明），
    条件一直不成立时和旧代码睡满一样久，失败路径/超时判据原样保留。
  · **早退只认可观测就绪条件**（DOM 元素出现 / URL 跳转 / 接口值回填），
    不猜、不缩短超时上限。
  · 人工等待（滑块、扫码）不归这里管 —— 那是人的时间，不是机器空等。
  · 逃生开关 `CASE_LIB_FAST_WAIT=0`：关闭早退，退回固定 sleep（A/B 配对、
    线上兜底、回滚都不用改代码）。
  · 轮询异常一律当「未就绪」（页面跳转瞬间 eval 会抛错，下一拍再试）。

用法：
    import ui_wait as W
    W.wait_js(cdp, "!!document.querySelector('.drawer')", 5.0)   # 等元素出现
    v, waited = W.wait_value(lambda: cdp.eval(JS), 18.0)         # 等非空返回值
    W.wait_until(lambda: cond(), 3.0, dwell=0.2)                 # 自定义判定
"""
import os
import time

GAP = 0.3            # 默认轮询间隔（秒）：足够灵敏，又不至于把 CDP eval 打满


def enabled():
    """默认开；`CASE_LIB_FAST_WAIT=0/false/off/no` 退回固定 sleep。"""
    return str(os.environ.get("CASE_LIB_FAST_WAIT", "1")).strip().lower() \
        not in ("0", "false", "off", "no")


def wait_until(check, timeout, gap=GAP, dwell=0.0, min_wait=0.0):
    """轮询 `check()` 直到返回真值或超时。返回 (ok, waited_seconds)。

    · `check()` 抛异常 = 未就绪（不向上冒泡）。
    · `dwell`：条件需连续成立这么久才算过（防 DOM 半渲染抖动二次闪现，
      例如下拉菜单先出现空壳再塞选项）。
    · `min_wait`：无论多快就绪，至少等这么久（模拟极短 settle，给框架一拍）。
    · 关闭 fast-wait：直接 `time.sleep(timeout)`，返回 (False, timeout)。
    """
    timeout = max(0.0, float(timeout))
    if not enabled():
        if timeout > 0:
            time.sleep(timeout)
        return False, timeout
    t0 = time.time()
    deadline = t0 + timeout
    ready_since = None
    while True:
        ok = False
        try:
            ok = bool(check())
        except Exception:                                  # noqa: BLE001
            ok = False
        now = time.time()
        if ok:
            if dwell <= 0:
                if now - t0 >= min_wait:
                    return True, now - t0
            else:
                if ready_since is None:
                    ready_since = now
                elif now - ready_since >= dwell and now - t0 >= min_wait:
                    return True, now - t0
        else:
            ready_since = None
        if now >= deadline:
            done = bool(ok and dwell <= 0 and now - t0 >= min_wait)
            return done, now - t0
        # 下一拍：不超过 deadline，也不为负
        step = min(float(gap), max(0.01, deadline - now))
        if min_wait > 0 and now - t0 < min_wait:
            step = min(step, max(0.01, min_wait - (now - t0)))
        time.sleep(step)


def wait_js(cdp, js, timeout, gap=GAP, dwell=0.0, min_wait=0.0):
    """轮询页内 JS 表达式直到 truthy。返回 (ok, waited_seconds)。"""
    return wait_until(lambda: cdp.eval(js), timeout, gap=gap, dwell=dwell,
                      min_wait=min_wait)


def wait_value(fetch, timeout, gap=GAP, dwell=0.0, min_wait=0.0):
    """轮询 `fetch()` 直到返回 truthy；返回 (最后一次的值, waited_seconds)。

    超时返回最后一次读到的值（可能是 falsy / None），调用方按原逻辑处理失败。
    关闭早退（`CASE_LIB_FAST_WAIT=0`）时退回「睡满 timeout 再读一次」——
    与 wait_until 的固定 sleep 回退一致，调用方拿到最终值而不是 None。
    """
    last = {"v": None}

    def _probe():
        v = fetch()
        last["v"] = v
        return v

    if not enabled():
        if timeout > 0:
            time.sleep(float(timeout))
        try:
            _probe()
        except Exception:                                  # noqa: BLE001
            pass
        return last["v"], float(timeout)
    ok, waited = wait_until(_probe, timeout, gap=gap, dwell=dwell,
                            min_wait=min_wait)
    # 条件在最后一拍成立但 dwell/min_wait 没走完时，也把值交回调用方
    return (last["v"] if ok or last["v"] is not None else None), waited


def wait_card(cdp, js, timeout, gap=GAP, dwell=0.0):
    """轮询 JS 直到返回真值，返回该值字符串（配合 `CARD_JS` 这类返回
    JSON 字符串/空串'{}' 的判据；空串/`'{}'` 当未就绪）。"""
    def _probe():
        v = cdp.eval(js)
        return v if (v and str(v) not in ("{}", "[]", "null", "undefined")) \
            else None
    val, _ = wait_value(_probe, timeout, gap=gap, dwell=dwell)
    return val
