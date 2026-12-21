"""只读轮询：等用户手动点确认+拖滑块后，检测阿里云文章发表成功。

不写盘、不点任何按钮——只探测页面 URL 与草稿箱，打印 article id 供落账。
"""
import json
import os
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import juejin_publish as J  # noqa: E402

PORT = 9228
HOLD = 300
CASE = "100percentmarket"
DRAFT = "1769637"


def tabs():
    return json.load(urllib.request.urlopen(
        "http://127.0.0.1:%d/json/list" % PORT, timeout=5))


def ev_of(tab, js):
    c = J._CDP.__new__(J._CDP)
    c.ws = J._WS(tab["webSocketDebuggerUrl"])
    c._id = 0
    c._id += 1
    c.ws.send_text(json.dumps({
        "id": c._id, "method": "Runtime.evaluate",
        "params": {"expression": js, "returnByValue": True, "awaitPromise": True},
    }))
    while True:
        r = json.loads(c.ws.recv_text())
        if r.get("id") == c._id:
            return r.get("result", {}).get("result", {}).get("value")


def main():
    print("[wait] 等待手动点「确认」+拖滑块...（最多 %ds）" % HOLD, flush=True)
    t0 = time.time()
    last = ""
    while time.time() - t0 < HOLD:
        try:
            urls = [t.get("url", "") for t in tabs()
                    if t.get("type") == "page"]
            # 成功标志：出现 /article/<7位数字>（排除 /article/new）
            import re
            art = [u for u in urls
                   if re.search(r"developer\.aliyun\.com/article/\d{6,}", u)]
            if art:
                aid = re.search(r"/article/(\d{6,})", art[0]).group(1)
                print("[OK] 发表成功 articleId=%s url=%s" % (aid, art[0]),
                      flush=True)
                return
            state = "pages=%d" % len(urls)
            if state != last:
                print("[poll] %s | %s" % (state, [u[:60] for u in urls[-2:]]),
                      flush=True)
                last = state
        except Exception as e:
            print("[warn] %s" % str(e)[:80], flush=True)
        time.sleep(3)
    print("[timeout] %ds 内未检测到文章页" % HOLD, flush=True)


if __name__ == "__main__":
    main()
