# -*- coding: utf-8 -*-
"""探测端砚端点新模型连通性：关思考(extra) / 不关思考 两种，record 耗时/JSON/内容。"""
import json, sys, time, urllib.request, urllib.error

sys.path.insert(0, "scripts")
import ai_verify as A

BASE = A.AI_BASE.rstrip("/")
KEY = A.AI_KEY

MODELS = ["Atria-Dawn", "Sage-S2.1-Flash", "Sage-A1.5-1124", "Sage-A1.5",
          "deepseek-v4.1-flash-1017", "glm-5.3", "kimi-k3.1-pro", "qwen3.8-27b"]


def call(model, extra=None, response_format=None, timeout=90):
    body = {
        "model": model,
        "messages": [{"role": "user", "content":
                      "只输出这个 JSON，不要别的：{\"ok\":1,\"n\":\"<模型名>\"}"}],
        "temperature": 0.0,
        "max_tokens": 800,
    }
    if extra:
        body.update(extra)
    if response_format:
        body["response_format"] = response_format
    req = urllib.request.Request(
        BASE + "/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        dt = time.time() - t0
        ch = (data.get("choices") or [{}])[0]
        msg = ch.get("message") or {}
        content = msg.get("content") or ""
        rc = msg.get("reasoning_content") or ""
        usage = data.get("usage") or {}
        return {"ok": True, "dt": round(dt, 2), "finish": ch.get("finish_reason"),
                "content": content[:80].replace("\n", " "), "rc_len": len(rc),
                "usage": {k: usage.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens") if usage.get(k) is not None}}
    except urllib.error.HTTPError as e:
        dt = time.time() - t0
        txt = e.read().decode("utf-8", "replace")[:160]
        return {"ok": False, "dt": round(dt, 2), "code": e.code, "err": txt}
    except Exception as e:
        return {"ok": False, "dt": round(time.time() - t0, 2), "err": type(e).__name__ + ": " + str(e)[:120]}


def main():
    only = sys.argv[1:] or MODELS
    for m in only:
        for label, extra in (("关思考", {"chat_template_kwargs": {"enable_thinking": False}}), ("默认", None)):
            r = call(m, extra=extra)
            print(f"[{m}] {label}: {json.dumps(r, ensure_ascii=False)}", flush=True)


if __name__ == "__main__":
    main()
