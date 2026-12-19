#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""入库链路基准 / 配对测：S3 AI 预核（verify_one 真实抓取+LLM）+ S4 起草（draft_one 真实 LLM）。

用法：
  python -X utf8 perf/ingest/bench_ingest.py --stage verify --out perf/ingest/baseline_verify.json
  python -X utf8 perf/ingest/bench_ingest.py --stage draft  --out perf/ingest/baseline_draft.json
  python -X utf8 perf/ingest/bench_ingest.py --stage both   --out perf/ingest/baseline.json

口径：
  · S3 用 `ai_verify.verify_one` + FakeAdmin（get_draft=None、put_draft=VRULES.evaluate），
    不写 data/verifications.json、不起 5053 后台；覆盖真实网络抓取与真实 LLM。
  · S4 直接调 `draft_case_text.draft_one`（只返回 dict，不写 tmp/draft_text.json）。
  · 固定 5 条 fixture（来自 data/inbox_archive.json + tmp/tm_md/summary.json，真实候选形状）。
  · 并发/串行由被测代码的环境变量开关控制（CASE_LIB_INGEST_WORKERS / CASE_LIB_FETCH_WORKERS），
    本脚本只负责计时和汇总，不改被测代码行为。
"""
import argparse
import json
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

os.environ.setdefault("no_proxy", "127.0.0.1,localhost,::1")
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost,::1")

import ai_verify as AV      # noqa: E402
import verify_rules as VR   # noqa: E402
import draft_case_text as DC  # noqa: E402

# 固定 fixture：收入/页面形态各异（含大、中、小、App Store 页面），避免只挑好跑的
VERIFY_FIXTURE = ["vsub", "wireflow-ai", "bankconv", "sceneai", "ai-keyboard-orki"]
DRAFT_FIXTURE = ["vsub", "wireflow-ai", "bankconv", "ai-keyboard-orki", "playr-ai-soccer-coach"]


class FakeAdmin:
    """不写盘的 Admin 替身：只做 verify_one 的输入/输出占位。"""

    def get_draft(self, cid):
        return None

    def put_draft(self, cid, draft):
        try:
            return VR.evaluate(draft)
        except Exception:
            return {"verdict": "ok"}


def build_candidates(ids):
    """从归档/inbox 记录构造候选池形状的 fixture（不写任何文件）。"""
    recs = {}
    for name in ("inbox_archive.json", "inbox.json"):
        p = os.path.join(ROOT, "data", name)
        try:
            with open(p, encoding="utf-8") as f:
                for r in json.load(f):
                    if isinstance(r, dict) and r.get("id"):
                        recs.setdefault(r["id"], r)
        except Exception:
            pass
    out = []
    for cid in ids:
        r = recs.get(cid)
        if not r:
            raise SystemExit("fixture 缺失：%s 不在 inbox/archive" % cid)
        c = dict(r)
        c.setdefault("verification", "partial")
        c.pop("added_at", None)
        out.append(c)
    return out


class _Stats:
    def __init__(self):
        self.lock = threading.Lock()
        self.llm_calls = []
        self.fetch_calls = []
        self.search_calls = []
        self.render_calls = []

    def add(self, bucket, item):
        with self.lock:
            bucket.append(item)


def run_verify(ids, warmup=False):
    cands = build_candidates(ids)
    st = _Stats()
    orig = (AV.llm, AV.fetch_text, AV.search, AV.render_page)
    t_zero = time.time()

    def w_llm(messages, temperature=0.2, max_tokens=None):
        s = time.time()
        try:
            out = orig[0](messages, temperature, max_tokens)
        except Exception as e:
            st.add(st.llm_calls, {"start": round(s - t_zero, 2), "sec": round(time.time() - s, 2),
                                  "ok": False, "err": str(e)[:120]})
            raise
        st.add(st.llm_calls, {"start": round(s - t_zero, 2), "sec": round(time.time() - s, 2),
                              "ok": True, "len": len(out or "")})
        return out

    def w_fetch(url, cap=6000):
        s = time.time()
        try:
            return orig[1](url, cap)
        finally:
            st.add(st.fetch_calls, {"start": round(s - t_zero, 2), "sec": round(time.time() - s, 2),
                                    "url": str(url)[:100]})

    def w_search(q, per_query=6):
        s = time.time()
        try:
            return orig[2](q, per_query)
        finally:
            st.add(st.search_calls, {"start": round(s - t_zero, 2), "sec": round(time.time() - s, 2),
                                     "q": str(q)[:80]})

    def w_render(url, timeout=40, budget_ms=8000):
        s = time.time()
        try:
            return orig[3](url, timeout, budget_ms)
        finally:
            st.add(st.render_calls, {"start": round(s - t_zero, 2), "sec": round(time.time() - s, 2),
                                     "url": str(url)[:100]})

    AV.llm, AV.fetch_text, AV.search, AV.render_page = w_llm, w_fetch, w_search, w_render
    # 条级计时：包一层 verify_one（verify_many 从模块全局取它）
    real_verify_one = AV.verify_one
    item_times = {}
    tlock = threading.Lock()

    def w_verify_one(cand, admin, publish=False, min_score=0, log=None):
        s = time.time()
        try:
            return real_verify_one(cand, admin, publish=publish,
                                   min_score=min_score, log=log)
        finally:
            with tlock:
                item_times[cand.get("id")] = round(time.time() - s, 2)

    AV.verify_one = w_verify_one
    admin = FakeAdmin()
    t0 = time.time()
    try:
        workers = AV._ingest_workers()
        payload = AV.verify_many(cands, admin, publish=False, workers=workers,
                                 emit=lambda *a, **k: None)
    finally:
        AV.verify_one = real_verify_one
        AV.llm, AV.fetch_text, AV.search, AV.render_page = orig
    total = round(time.time() - t0, 2)
    items = []
    for it in payload:
        c = it["cand"]
        r = it.get("result") or {}
        err = it.get("error")
        dt = item_times.get(c["id"], 0.0)
        items.append({"id": c["id"], "sec": dt, "ok": bool(r.get("ok")),
                      "verdict": r.get("verdict"), "score": r.get("score"),
                      "pages": r.get("pages"),
                      "err": ("%s: %s" % (type(err).__name__, err)) if err else None})
        print("  [verify] %-28s %6.2fs ok=%s pages=%s %s" % (
            c["id"], dt, bool(r.get("ok")), r.get("pages"),
            err or ""), flush=True)
    res = {
        "stage": "verify", "total_s": total, "items": items,
        "counts": {"fetch": len(st.fetch_calls), "search": len(st.search_calls),
                   "render": len(st.render_calls), "llm": len(st.llm_calls)},
        "timings": {"llm": st.llm_calls, "fetch": st.fetch_calls,
                    "search": st.search_calls, "render": st.render_calls},
        "workers": {"ingest": os.environ.get("CASE_LIB_INGEST_WORKERS", ""),
                    "fetch": os.environ.get("CASE_LIB_FETCH_WORKERS", "")},
    }
    return res


def run_draft(ids):
    summ = {}
    p = os.path.join(ROOT, "tmp", "tm_md", "summary.json")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            summ = json.load(f)
    recs = {}
    for name in ("inbox_archive.json", "inbox.json"):
        with open(os.path.join(ROOT, "data", name), encoding="utf-8") as f:
            for r in json.load(f):
                if isinstance(r, dict) and r.get("id"):
                    recs.setdefault(r["id"], r)
    import article_evidence as AE
    real_draft_one = DC.draft_one
    rec = {}

    def w_draft_one(cid, slug, summ_, retries=2, ev=None, article_ev=None):
        s = time.time()
        try:
            data, err = real_draft_one(cid, slug, summ_, retries=retries, ev=ev,
                                       article_ev=article_ev)
        except Exception as e:                                # noqa: BLE001
            data, err = None, "%s: %s" % (type(e).__name__, e)
        rec[cid] = {"slug": slug, "sec": round(time.time() - s, 2),
                    "data": data, "err": err}
        return data, err

    targets = []
    for cid in ids:
        slug = (summ.get(cid) or {}).get("slug") or cid
        targets.append((cid, slug))
    DC.draft_one = w_draft_one
    stage = {}
    t0 = time.time()
    try:
        workers = AV._ingest_workers()
        ok, fail = DC.draft_targets(targets, recs, summ, stage,
                                    article_items=AE.load_items(), sleep=0,
                                    workers=workers, save=None,
                                    log=lambda *a, **k: None)
    finally:
        DC.draft_one = real_draft_one
    total = round(time.time() - t0, 2)
    items = []
    for cid, slug in targets:
        r = rec.get(cid) or {}
        data = stage.get(cid) or r.get("data")
        probs = (data or {}).get("_problems") or []
        items.append({"id": cid, "slug": slug, "sec": r.get("sec", 0.0),
                      "ok": bool(data), "needs_human": bool((data or {}).get("_needs_human")),
                      "problems": probs[:5], "err": r.get("err")})
        print("  [draft]  %-28s %6.2fs ok=%s problems=%d %s" % (
            cid, r.get("sec", 0.0), bool(data), len(probs), r.get("err") or ""),
            flush=True)
    return {"stage": "draft", "total_s": total, "ok": ok, "fail": fail,
            "items": items,
            "workers": {"ingest": os.environ.get("CASE_LIB_INGEST_WORKERS", "")}}


def main():
    ap = argparse.ArgumentParser(description="入库链路基准（S3 预核 / S4 起草）")
    ap.add_argument("--stage", choices=["verify", "draft", "both"], default="both")
    ap.add_argument("--ids", default="", help="逗号分隔；缺省用固定 5 条 fixture")
    ap.add_argument("--out", default="", help="结果 JSON 输出路径")
    args = ap.parse_args()

    out = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "results": {}}
    if args.stage in ("verify", "both"):
        ids = [x.strip() for x in args.ids.split(",") if x.strip()] or VERIFY_FIXTURE
        print("== S3 verify %d 条：%s" % (len(ids), ",".join(ids)), flush=True)
        out["results"]["verify"] = run_verify(ids)
        print("  -> total %.2fs" % out["results"]["verify"]["total_s"], flush=True)
    if args.stage in ("draft", "both"):
        ids = [x.strip() for x in args.ids.split(",") if x.strip()] or DRAFT_FIXTURE
        print("== S4 draft %d 条：%s" % (len(ids), ",".join(ids)), flush=True)
        out["results"]["draft"] = run_draft(ids)
        print("  -> total %.2fs" % out["results"]["draft"]["total_s"], flush=True)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
            f.write("\n")
        print("saved:", args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
