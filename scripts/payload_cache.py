#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""/api/data 装配结果缓存层。

背景（2026-12-18 实测基线）：`build_payload()` p75=307ms，其中
load_json("cases")=192ms（每次从 SQLite 全量重载 3.7MB）、json.dumps=66ms。
但 cases/candidates/inbox/... 都是读多写少的数据，两次写之间结果完全相同。

本模块缓存两样东西：
  1. 装配好的 payload dict（供 golden 校验 / 静态构建使用）
  2. 预序列化好的 JSON 字节模板（供 /api/data 直接用，连 dumps 都省掉）

缓存失效：依赖文件的 (mtime_ns, size) 签名。任一数据源变化 → 签名变 → 重建。
cases 真值在 SQLite，但写库必重导 cases.json 镜像（case_store.save_cases），
两个都纳入签名；WAL 模式额外看 -wal/-shm。

回滚开关：环境变量 CASE_LIB_NO_CACHE=1 → 每次都真算（A/B 配对测用 A 组）。

注意：绝不把缓存里的可变对象直接借给调用方 —— scripts/build_static.py 会改
payload["inbox"]=[] 和 stats["inbox_included"]；golden_check 会 pop generated_at。
"""
import copy
import json
import os
import threading
import time

_GEN_KEY = "generated_at"
_SENTINEL = "__FLASH_GEN_TS_SENTINEL__"       # 构建时占位，发送时替换成当前时间
_SENTINEL_BYTES = ('"%s"' % _SENTINEL).encode("utf-8")

_JSON_DEPS = ("candidates", "inbox", "sources", "graveyard", "anti_cases",
              "site", "verifications", "admin")
_DB_DEPS = ("cases.json", "ledger.db", "ledger.db-wal", "ledger.db-shm")

_LOCK = threading.RLock()
_CACHE = {}     # (private, sig) -> {"dict": payload, "tmpl": bytes}


def enabled():
    return os.environ.get("CASE_LIB_NO_CACHE") != "1"


def _data_dir():
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


def signature(data_dir=None):
    d = data_dir or _data_dir()
    parts = []
    for name in _JSON_DEPS:
        p = os.path.join(d, name + ".json")
        try:
            st = os.stat(p)
            parts.append((name, st.st_mtime_ns, st.st_size))
        except OSError:
            parts.append((name, None, None))
    for name in _DB_DEPS:
        p = os.path.join(d, name)
        try:
            st = os.stat(p)
            parts.append((name, st.st_mtime_ns, st.st_size))
        except OSError:
            parts.append((name, None, None))
    return tuple(parts)


def _make_entry(payload):
    body = dict(payload)
    body[_GEN_KEY] = _SENTINEL
    tmpl = json.dumps(body, ensure_ascii=False).encode("utf-8")
    # 断言模板里确实有且仅有这一个占位，避免静默替换失败
    if tmpl.count(_SENTINEL_BYTES) != 1:
        raise RuntimeError("payload 序列化后 generated_at 占位符数量不为 1，拒绝缓存")
    return {"dict": payload, "tmpl": tmpl}


def _get_entry(include_private, build_fn, data_dir=None):
    sig = signature(data_dir)
    key = (bool(include_private), sig)
    with _LOCK:
        entry = _CACHE.get(key)
        if entry is None:
            entry = _make_entry(build_fn())
            # 只留最近 4 个签名（反复写时旧签名自动淘汰）
            if len(_CACHE) >= 4:
                _CACHE.clear()
            _CACHE[key] = entry
        return entry


def get_dict(include_private, build_fn, data_dir=None):
    """返回 payload dict 的隔离副本（generated_at 刷成当前秒）。"""
    if not enabled():
        return build_fn()
    entry = _get_entry(include_private, build_fn, data_dir)
    out = dict(entry["dict"])
    out["inbox"] = list(out.get("inbox") or [])
    out["stats"] = copy.deepcopy(out.get("stats") or {})
    if include_private and out.get("verifications"):
        out["verifications"] = copy.deepcopy(out["verifications"])
    out[_GEN_KEY] = time.strftime("%Y-%m-%d %H:%M:%S")
    return out


def get_json_bytes(include_private, build_fn, data_dir=None):
    """返回可直接发送的 JSON 字节（generated_at 是当前秒）。"""
    if not enabled():
        payload = build_fn()
        return json.dumps(payload, ensure_ascii=False).encode("utf-8")
    entry = _get_entry(include_private, build_fn, data_dir)
    ts = ('"%s"' % time.strftime("%Y-%m-%d %H:%M:%S")).encode("utf-8")
    return entry["tmpl"].replace(_SENTINEL_BYTES, ts)


def clear():
    with _LOCK:
        _CACHE.clear()


def stats():
    with _LOCK:
        return {"entries": len(_CACHE), "enabled": enabled()}
