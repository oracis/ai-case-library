#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""登录判据守卫 —— 把 2026-12-01 那 40 分钟的弯路固化成可执行的判据。

为什么要有这个文件
------------------
12-01 给 B站二号换封面，在「以为已登录 → 扫码 → 仍 -101」上耗掉 40 分钟。
三个假象共同点是：**脚本视角一切正常，人视角完全不可用**。

  ① 无头假象 —— `chrome_cdp_launch.build_args()` 默认加 `--headless=new`。
     无头 Chrome 没有窗口，但 CDP 一切正常：能开标签页、
     `Page.captureScreenshot` 能截出一张清晰二维码、`innerText` 有内容。
     于是脚本打印「已打开登录页，请扫码」，而屏幕上根本没有窗口。
  ② HttpOnly 假象 —— 用 `document.cookie` 找不到 SESSDATA 就判「会话没了」是错的。
     SESSDATA 是 HttpOnly，JS 永远读不到；必须走 CDP `Network.getAllCookies`。
  ③ 存在 ≠ 有效 —— cookie 在、`expires` 还有半年（6 个月期），服务端 `nav` 却回
     `-101`。`expires` 只能**反推上次登录时间**，不是有效性证明。

三条判据各自可单跑，也可组合成 `preflight` 给别的脚本前置调用。

判据
----
  window   该端口背后的 Chrome 有没有**可见窗口**（Windows 看 MainWindowHandle）
  cookies  登录类 cookie 是否真的存在（`Network.getAllCookies` + 按域按名筛）
  verdict  服务端认不认（bilibili：`x/web-interface/nav` 必须 code=0 且 isLogin）

用法
----
  python -X utf8 scripts/login_guard.py check --port 9224
  python -X utf8 scripts/login_guard.py window --port 9224
  python -X utf8 scripts/login_guard.py repair --port 9224            # 干跑，只说会做什么
  python -X utf8 scripts/login_guard.py repair --port 9224 --go       # 清脏 cookie + 重开干净登录页
  python -X utf8 scripts/login_guard.py wait --port 9224 --timeout 900
  python -X utf8 scripts/login_guard.py preflight --port 9224

退出码（`check` / `preflight` / `wait` 共用）
  0 OK / 3 未登录或已失效（可 repair）/ 4 端口不通 / 5 无可见窗口 / 6 判据不足

⚠ **5 与 3 必须分开**：无窗口时让人扫码是白等，先修窗口再谈登录。
"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

BILI_TTL = 15552000          # SESSDATA 有效期 6 个月，用于反推上次登录时间
BILI_DOMAINS = (".bilibili.com", ".biligame.com", ".bilibili.cn", ".huasheng.cn")
BILI_LOGIN_NAMES = ("SESSDATA", "DedeUserID", "DedeUserID__ckMd5",
                    "bili_jct", "sid", "bili_ticket")
BILI_NAV = "https://api.bilibili.com/x/web-interface/nav"
BILI_LOGIN_URL = ("https://passport.bilibili.com/login"
                  "?gourl=https%3A%2F%2Fmember.bilibili.com%2Fplatform%2Fhome")


def _p(tpl):
    return os.path.expandvars(tpl)


# --------------------------------------------------------------------------
# 端口 → (profile, 平台) 注册表
# ⚠ 一个账号一个 profile、一个 profile 一个端口，绝不共用（共用必然互相顶掉登录态）。
#   这张表是「判据 1」的唯一输入：窗口检查必须知道该查哪个 profile 的进程。
# --------------------------------------------------------------------------
ACCOUNTS = {
    9222: {
        "label": "公众号", "platform": "wechat",
        "profile": r"%LOCALAPPDATA%\Google\ChromeCDP",
        "home": "https://mp.weixin.qq.com/",
        "login_url": "https://mp.weixin.qq.com/",
        "domains": (".qq.com",), "names": ("slave_sid", "slave_user", "bizuin"),
    },
    9223: {
        "label": "三平台(头条/B站一号/小红书)", "platform": "bilibili",
        "profile": r"%USERPROFILE%\chrome-debug-profile",
        "home": "https://member.bilibili.com/platform/home",
        "login_url": BILI_LOGIN_URL,
        "domains": BILI_DOMAINS, "names": BILI_LOGIN_NAMES,
    },
    9224: {
        "label": "B站二号", "platform": "bilibili",
        "profile": r"%USERPROFILE%\chrome-bili2-profile",
        "home": "https://member.bilibili.com/platform/home",
        "login_url": BILI_LOGIN_URL,
        "domains": BILI_DOMAINS, "names": BILI_LOGIN_NAMES,
    },
    9226: {
        "label": "CSDN", "platform": "csdn",
        "profile": r"%USERPROFILE%\chrome-csdn-profile",
        "home": "https://editor.csdn.net/md/",
        "login_url": "https://passport.csdn.net/login",
        "domains": (".csdn.net",),
        "names": ("UserToken", "UserInfo", "UserName", "UserNick"),
    },
    9228: {
        "label": "腾讯云/阿里云", "platform": "yun",
        "profile": r"%USERPROFILE%\chrome-yun-profile",
        "home": "https://cloud.tencent.com/developer/creator/article",
        "login_url": "https://cloud.tencent.com/login",
        "domains": (".cloud.tencent.com", ".aliyun.com", ".taobao.com"),
        "names": (),          # 两家云 cookie 名不成体系，只报存在不判有效性
    },
}

# 状态 → 退出码。⚠ 语义化，别让调用方去猜数字。
RC = {
    "OK": 0,
    "NO_COOKIE": 3,
    "EXPIRED": 3,
    "NO_CDP": 4,
    "NO_WINDOW": 5,
    "UNKNOWN": 6,
}


def log(msg):
    print(msg, flush=True)


def spec_of(port):
    """取端口对应的账号配置；没有就直接抛，绝不猜。"""
    port = int(port)
    if port not in ACCOUNTS:
        raise SystemExit(
            "未知端口 %d；已登记：%s。新账号请先加进 login_guard.ACCOUNTS"
            % (port, " / ".join(str(p) for p in sorted(ACCOUNTS))))
    s = dict(ACCOUNTS[port])
    s["profile"] = _p(s["profile"])
    return s


def clear_proxy():
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
              "ALL_PROXY", "all_proxy"):
        os.environ.pop(k, None)
    os.environ.setdefault("NO_PROXY", "*")


def port_alive(port, timeout=2):
    """CDP 端口是否在监听。用 urllib 绕开系统代理（curl 会带上）。"""
    try:
        OPENER.open("http://127.0.0.1:%d/json/version" % int(port),
                    timeout=timeout).read(64)
        return True
    except Exception:                                        # noqa: BLE001
        return False


def connect(port):
    """连 CDP；连不上返回 None。

    ⚠ `wechat_publish.CDP.__init__` 连不上会抛 **SystemExit**，
      `except Exception` 捕不住 —— 这里必须显式接。
    ⚠ 函数内 import：模块级 import 会和 chrome_cdp_launch 形成环。
    """
    try:
        import wechat_publish as wp
        return wp.CDP(int(port))
    except SystemExit:
        return None
    except Exception:                                        # noqa: BLE001
        return None


def _close(cdp):
    for attr in ("ws", "bws"):
        obj = getattr(cdp, attr, None)
        try:
            obj and obj.close()
        except Exception:                                    # noqa: BLE001
            pass


def ensure_tab(cdp, url_hint):
    """连一个已存在的同域标签页；没有就新开一个。

    读 cookie 其实只需要任意一个已连接的 target（cookie 是浏览器级的），
    但 `Network.getAllCookies` 要求先 `Network.enable`，所以必须挂在某个 tab 上。
    """
    host = urllib.parse.urlsplit(url_hint or "").netloc
    for t in cdp.list_targets() or ():
        if t.get("type") != "page":
            continue
        if host and host in (t.get("url") or "") and cdp.connect_target(t["id"]):
            return t["id"]
    for t in cdp.list_targets() or ():
        if t.get("type") == "page" and cdp.connect_target(t["id"]):
            return t["id"]
    tid = cdp.new_target(url_hint or "about:blank")["id"]
    cdp.connect_target(tid)
    return tid


def all_cookies(cdp):
    """⚠ 登录态只能从这里读：`document.cookie` 看不到 HttpOnly 的 SESSDATA。"""
    try:
        cdp.send("Network.enable")
    except Exception:                                        # noqa: BLE001
        pass
    r = cdp.send("Network.getAllCookies", {})
    return ((r or {}).get("result") or {}).get("cookies") or []


def pick_cookies(cookies, domains=None, names=None):
    """按域名后缀 + cookie 名筛出登录类 cookie。返回 name → cookie（取最长的值）。"""
    want_domains = [d.lstrip(".").lower() for d in (domains or ())]
    want_names = set(names or ())
    out = {}
    for c in cookies or ():
        name = c.get("name") or ""
        if want_names and name not in want_names:
            continue
        if want_domains:
            host = (c.get("domain") or "").lstrip(".").lower()
            if not any(host == d or host.endswith("." + d) for d in want_domains):
                continue
        prev = out.get(name)
        if prev is None or len(c.get("value") or "") > len(prev.get("value") or ""):
            out[name] = c
    return out


def cookie_brief(cookies):
    """压缩成可打印/可断言的摘要（**绝不打印值本身**）。"""
    out = {}
    for name, c in (cookies or {}).items():
        exp = c.get("expires")
        out[name] = {
            "domain": c.get("domain"),
            "httpOnly": bool(c.get("httpOnly")),
            "len": len(c.get("value") or ""),
            "expires": exp if exp and exp > 0 else None,
            "login_estimate": estimate_login_at(exp),
        }
    return out


def estimate_login_at(expires):
    """用 SESSDATA 的 6 个月有效期反推**上次登录时间**。

    ⚠ 这只是线索：`expires` 说明「这条 cookie 是什么时候下发的」，
      不说明服务端还认不认（12-01 那条 expires 到 2027-05 仍然 -101）。
    """
    try:
        exp = float(expires)
    except (TypeError, ValueError):
        return None
    if exp <= 0:
        return None
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(exp - BILI_TTL))


def bili_nav(cookies):
    """把 cookie 原样发给 nav 接口，看服务端认不认。返回响应 JSON。"""
    ck = "; ".join("%s=%s" % (k, c.get("value") or "")
                   for k, c in (cookies or {}).items())
    req = urllib.request.Request(BILI_NAV, headers={
        "Cookie": ck,
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/131.0.0.0 Safari/537.36"),
        "Referer": "https://www.bilibili.com/",
    })
    try:
        with OPENER.open(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:                                   # noqa: BLE001
        return {"code": "ERR", "message": str(e)[:120]}


def account_name(mid):
    """mid → 账号名（data/bili_accounts.json）。只读，读不到返回 None。"""
    try:
        with open(os.path.join(ROOT, "data", "bili_accounts.json"),
                  encoding="utf-8") as f:
            for name, v in json.load(f).items():
                if str(v.get("mid")) == str(mid):
                    return name
    except Exception:                                        # noqa: BLE001
        pass
    return None


# --------------------------------------------------------------------------
# 判据 1：窗口
# --------------------------------------------------------------------------
PS_WINDOW = r"""
$ErrorActionPreference='SilentlyContinue'
try { [Console]::OutputEncoding=[Text.Encoding]::UTF8 } catch {}
Get-CimInstance Win32_Process -Filter "Name='chrome.exe'" | ForEach-Object {
  $h = 0
  $p = Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue
  if ($p) { $h = [int64]$p.MainWindowHandle }
  "$($_.ProcessId)`t$h`t$($_.CommandLine)"
}
"""


def _ps_rows():
    """列 chrome.exe 的 (pid, MainWindowHandle, 命令行)。

    返回 None 表示**拿不到**（非 Windows / PowerShell 失败）——
    ⚠ None ≠ 无窗口，判据不足时绝不能报「无头」。
    """
    if os.name != "nt":
        return None
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", PS_WINDOW],
            capture_output=True, timeout=30)
    except Exception:                                        # noqa: BLE001
        return None
    raw = r.stdout or b""
    txt = raw.decode("utf-8", "replace")
    if "\ufffd" in txt:                     # 中文用户名会被 GBK 写出来
        try:
            txt = raw.decode("gbk", "replace")
        except Exception:                                    # noqa: BLE001
            pass
    rows = []
    for line in txt.splitlines():
        parts = line.split("\t")
        if len(parts) < 3 or not parts[0].strip().isdigit():
            continue
        try:
            handle = int(parts[1].strip() or 0)
        except ValueError:
            handle = 0
        rows.append({"pid": int(parts[0].strip()), "handle": handle,
                     "cmd": "\t".join(parts[2:])})
    return rows


def _norm(p):
    return os.path.normcase(os.path.normpath(str(p or ""))).replace("/", "\\")


def _path_in_cmd(profile, cmd):
    """profile 路径是否作为**完整路径**出现在命令行里。

    ⚠ 不能直接 `in`：`C:\\p` 会命中 `C:\\Program Files\\...`（单测抓到过），
      判据就会在「拿错 profile」时误报「窗口可见」。
      路径后面必须是结尾 / 引号 / 空格 / 反斜杠，才算真的匹配。
    """
    want = _norm(profile).rstrip("\\")
    hay = _norm(cmd)
    if not want or not hay:
        return False
    idx = hay.find(want)
    while idx != -1:
        nxt = hay[idx + len(want): idx + len(want) + 1]
        if nxt in ("", "\\", '"', " ", "'"):
            return True
        idx = hay.find(want, idx + 1)
    return False


def window_state(profile, rows=None):
    """该 profile 的 Chrome 有没有**可见窗口**。

    返回 {"visible": True|False|None, "reason": str, "pids": [...]}
    ⚠ `visible is None` = 判据不足，调用方必须当成「不知道」，
      不能当成「无头」（否则又会白扫一次码）。
    """
    if rows is None:
        rows = _ps_rows()
    if rows is None:
        return {"visible": None, "pids": [], "window_pids": [],
                "reason": "拿不到进程列表（非 Windows 或 PowerShell 不可用）"}

    mine = [r for r in rows if _path_in_cmd(profile, r.get("cmd"))]
    if not mine:
        return {"visible": None, "pids": [], "window_pids": [],
                "reason": "没有该 profile 的 chrome 进程（profile=%s）" % profile}

    shown = [r for r in mine if r.get("handle")]
    if shown:
        return {"visible": True, "pids": [r["pid"] for r in mine],
                "window_pids": [r["pid"] for r in shown],
                "reason": "有可见窗口（pid=%s）"
                          % ",".join(str(p) for p in (r["pid"] for r in shown))}
    return {"visible": False, "pids": [r["pid"] for r in mine], "window_pids": [],
            "reason": "进程在跑但 MainWindowHandle 全为 0 ⇒ 无头，**屏幕上没有窗口可扫**"}


# --------------------------------------------------------------------------
# 判据 2 + 3：cookie 存在性 + 服务端有效性
# --------------------------------------------------------------------------
def check(port, deep=True, with_window=True):
    """跑完整判据链，返回结构化结果。

    state ∈ OK / NO_COOKIE / EXPIRED / NO_CDP / NO_WINDOW / UNKNOWN
    ⚠ 顺序：先窗口（无窗就无法扫码，后面都白搭）→ 端口 → cookie → 服务端。
    """
    spec = spec_of(port)
    res = {"port": int(port), "label": spec["label"], "platform": spec["platform"],
           "state": "UNKNOWN", "reason": "", "cookies": {}, "nav": None,
           "window": None, "account": None}

    if with_window:
        win = window_state(spec["profile"])
        res["window"] = win
        if win["visible"] is False:
            res["state"] = "NO_WINDOW"
            res["reason"] = win["reason"]
            return res

    if not port_alive(port):
        res["state"] = "NO_CDP"
        res["reason"] = "CDP 端口 %d 没有监听" % int(port)
        return res

    cdp = connect(port)
    if cdp is None:
        res["state"] = "NO_CDP"
        res["reason"] = "端口 %d 通，但 CDP 握手失败" % int(port)
        return res

    try:
        ensure_tab(cdp, spec["home"])
        picked = pick_cookies(all_cookies(cdp), spec["domains"], spec["names"])
        res["cookies"] = cookie_brief(picked)

        if not picked:
            res["state"] = "NO_COOKIE"
            res["reason"] = "该 profile 下没有登录类 cookie（%s）" % (
                "/".join(spec["names"]) or "任意")
            return res

        if spec["platform"] == "bilibili":
            if "SESSDATA" not in picked:
                res["state"] = "NO_COOKIE"
                res["reason"] = ("有 cookie 但没有 SESSDATA —— HttpOnly 只能从 "
                                 "Network.getAllCookies 看，别用 document.cookie 判")
                return res
            if deep:
                nav = bili_nav(picked)
                d = nav.get("data") or {}
                res["nav"] = {"code": nav.get("code"),
                              "message": nav.get("message"),
                              "isLogin": d.get("isLogin"),
                              "uname": d.get("uname"),
                              "mid": d.get("mid")}
                if nav.get("code") == 0 and d.get("isLogin"):
                    res["state"] = "OK"
                    res["account"] = d.get("uname") or account_name(d.get("mid"))
                    res["reason"] = "nav code=0 isLogin=true（%s / mid=%s）" % (
                        d.get("uname"), d.get("mid"))
                else:
                    res["state"] = "EXPIRED"
                    res["reason"] = ("cookie 在但服务端不认：nav=%s %s。"
                                     "expires 只能反推上次登录时间，不是有效证明"
                                     % (nav.get("code"), nav.get("message")))
                return res

        res["state"] = "UNKNOWN"
        res["reason"] = "该平台只做了存在性检查（%d 类 cookie 在），未做服务端校验" % len(picked)
        return res
    finally:
        _close(cdp)


def clear_login_cookies(cdp, spec):
    """清掉登录类 cookie（4 个域 × N 个名）。返回 (成功次数, 失败列表)。"""
    n, fails = 0, []
    for d in spec["domains"]:
        for name in spec["names"] or ("",):
            if not name:
                continue
            try:
                cdp.send("Network.deleteCookies", {"name": name, "domain": d})
                n += 1
            except Exception as e:                           # noqa: BLE001
                fails.append("%s@%s: %r" % (name, d, e))
    return n, fails


def open_login_page(cdp, spec):
    """开（且只开）一个干净的登录页。"""
    tid = cdp.new_target(spec["login_url"])["id"]
    cdp.connect_target(tid)
    try:
        cdp.send("Page.bringToFront")
    except Exception:                                        # noqa: BLE001
        pass
    return tid


def repair(port, go=False):
    """清脏登录态 + 重开干净登录页。默认干跑。"""
    spec = spec_of(port)
    win = window_state(spec["profile"])
    if win["visible"] is False:
        log("✗ 拒绝修复：%s" % win["reason"])
        log("  先把它换成有头再谈登录 —— 无头时清 cookie、开登录页都做了，人还是没处扫。")
        log("  修法：python -X utf8 scripts/_launch_cdp.py --port %d --name %s --headed"
            % (port, _name_of(spec)))
        return RC["NO_WINDOW"]
    if win["visible"] is None:
        log("· 窗口判据不足（%s），继续按「可能有窗」处理" % win["reason"])

    log("■ 计划：清 %d 个域 × %d 个登录 cookie，关多余登录页，重开 1 个干净登录页"
        % (len(spec["domains"]), len(spec["names"])))
    if not go:
        log("[dry] 未执行。加 --go 真做。")
        return 0

    cdp = connect(port)
    if cdp is None:
        log("✗ CDP 连不上（端口 %d）" % int(port))
        return RC["NO_CDP"]
    try:
        ensure_tab(cdp, spec["home"])
        n, fails = clear_login_cookies(cdp, spec)
        log("  删除调用 %d 次，失败 %d 次" % (n, len(fails)))
        for f in fails[:5]:
            log("    - %s" % f)

        left = pick_cookies(all_cookies(cdp), spec["domains"], spec["names"])
        log("  回读残留：%s" % (sorted(left) or "无"))

        for t in cdp.list_targets() or ():
            if t.get("type") == "page" and "passport" in (t.get("url") or ""):
                cdp.close_target(t["id"])
                log("  关闭旧登录页 %s" % t["id"][:8])

        tid = open_login_page(cdp, spec)
        log("  已开干净登录页 target=%s" % tid[:8])
        log("  现在去窗口里扫码（本脚本**不再刷新页面**，刷新会让二维码失效）")
        return 0
    finally:
        _close(cdp)


def _name_of(spec):
    """profile 目录名反推 `--name`（chrome-bili2-profile → bili2）。"""
    base = os.path.basename(spec["profile"])
    if base.startswith("chrome-") and base.endswith("-profile"):
        return base[len("chrome-"):-len("-profile")]
    return base


def wait_login(port, timeout=900, interval=8, open_page=False, launch=False,
               hold_after=False):
    """只读轮询直到 nav 认了。**不 reload、不新建 target**。

    ⚠ 12-01 的教训：扫码期间任何 reload 都会废掉当前二维码的 poll key，
      手机端提示「已失效」，浏览器收不到新 SESSDATA。
    ⚠ `hold_after=True` 时登录成功后继续挂着进程 —— Chrome 是这个进程的
      子进程，脚本一退它就被整组回收，后续改用不了那个登录态。
    """
    spec = spec_of(port)
    proc = None
    if not port_alive(port) and launch:
        import chrome_cdp_launch as L
        L.clear_proxy()
        L.remove_lock(spec["profile"])
        chrome, label = L.pick_chrome()
        if not chrome:
            log("✗ 找不到 Chrome 可执行文件")
            return 1
        log("启动 %d（headed / %s）…" % (port, label))
        proc = subprocess.Popen(
            L.build_args(chrome, spec["profile"], port=port, headless=False),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL)
        if not L.wait_cdp(proc, timeout=60, port=port):
            log("✗ %d 没起来（Chrome exit=%s）" % (port, proc.poll()))
            return 1

    win = window_state(spec["profile"])
    if win["visible"] is False:
        log("✗ %s" % win["reason"])
        log("  无窗口时扫码请求是无效的，直接中止（这一步以前要浪费 40 分钟）。")
        return RC["NO_WINDOW"]
    if win["visible"] is True:
        log("· 窗口已确认可见：%s" % win["reason"])
    else:
        log("· 窗口判据不足：%s" % win["reason"])

    cur = check(port, deep=True, with_window=False)
    if cur["state"] == "OK":
        log("✓ 已是登录态：%s" % cur["reason"])
        return 0

    cdp = connect(port)
    if cdp is None:
        log("✗ CDP 连不上（端口 %d）" % int(port))
        return RC["NO_CDP"]
    if open_page:
        ensure_tab(cdp, spec["home"])
        open_login_page(cdp, spec)
        log("已打开登录页 —— 请在浏览器窗口里扫码（账号：%s）" % spec["label"])
    else:
        log("未登录（%s），轮询中…" % cur["reason"])

    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        time.sleep(interval)
        try:
            now = check(port, deep=True, with_window=False)
        except Exception as e:                               # noqa: BLE001
            log("  poll 异常 %r" % (e,))
            continue
        if now["state"] != last:
            log("  state=%s %s" % (now["state"], now["reason"][:120]))
            last = now["state"]
        if now["state"] == "OK":
            log("LOGIN_OK %s" % now["reason"])
            if hold_after:
                log("（继续挂着以留住 Chrome，直到 %ds 到期；Ctrl+C 可提前结束）"
                    % timeout)
                while time.time() < deadline:
                    time.sleep(5)
                log("值守到超时，退出（Chrome 随之回收）")
            return 0
    log("LOGIN_TIMEOUT（%ds 内未变成 OK）" % timeout)
    return RC["EXPIRED"]


def print_check(res, as_json=False):
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return
    log("端口 %d · %s（%s）" % (res["port"], res["label"], res["platform"]))
    if res["window"] is not None:
        w = res["window"]
        log("  窗口 : %s — %s" % (
            {True: "可见", False: "无头", None: "判据不足"}[w["visible"]], w["reason"]))
    if res["cookies"]:
        log("  cookie：")
        for name, b in sorted(res["cookies"].items()):
            log("    %-16s len=%-4d httpOnly=%-5s 上次登录≈%s"
                % (name, b["len"], b["httpOnly"], b["login_estimate"] or "?"))
    if res["nav"]:
        log("  nav  : %s" % json.dumps(res["nav"], ensure_ascii=False))
    log("结论 : %s — %s" % (res["state"], res["reason"]))
    log("退出码: %d" % RC.get(res["state"], 6))


def build_parser():
    ap = argparse.ArgumentParser(description="登录判据守卫（窗口 / cookie / 服务端）")
    sub = ap.add_subparsers(dest="action", required=True)

    def common(p, default_port=9223):
        # ⚠ 默认 9223（三平台）而不是 9222：这套判据是给「卡登录」用的，
        #   公众号有自己的 `_connect_mp` 三级兜底，别抢它的默认。
        p.add_argument("--port", type=int, default=default_port,
                       help="CDP 端口（9222 公众号 / 9223 三平台 / 9224 B站二号 / "
                            "9226 CSDN / 9228 两朵云）")
        p.add_argument("--json", action="store_true", help="机器可读输出")

    p_check = sub.add_parser("check", help="跑完整判据链")
    common(p_check)
    p_check.add_argument("--shallow", action="store_true",
                         help="只查 cookie 存在性，不请求 nav")

    p_win = sub.add_parser("window", help="只查有没有可见窗口")
    common(p_win)

    p_fix = sub.add_parser("repair", help="清脏 cookie + 重开干净登录页")
    common(p_fix)
    p_fix.add_argument("--go", action="store_true", help="真写（默认干跑）")

    p_wait = sub.add_parser("wait", help="只读轮询到登录成功")
    common(p_wait)
    p_wait.add_argument("--timeout", type=int, default=900)
    p_wait.add_argument("--interval", type=int, default=8)
    p_wait.add_argument("--open-page", action="store_true",
                        help="先把登录页打开（仍不会 reload）")
    p_wait.add_argument("--launch", action="store_true",
                        help="端口没起时以 headed 模式拉起来")
    p_wait.add_argument("--hold-after", action="store_true",
                        help="登录成功后继续挂着进程（Chrome 是子进程，退了就没了）")

    p_pre = sub.add_parser("preflight", help="给别的脚本做前置校验（只读）")
    common(p_pre)

    return ap


def main():
    a = build_parser().parse_args()
    clear_proxy()

    if a.action == "window":
        spec = spec_of(a.port)
        win = window_state(spec["profile"])
        if a.json:
            print(json.dumps(win, ensure_ascii=False, indent=1))
        else:
            log("%s · %s\n%s — %s" % (
                a.port, spec["label"],
                {True: "可见窗口", False: "无头（无窗口）", None: "判据不足"}[win["visible"]],
                win["reason"]))
        if win["visible"] is False:
            return RC["NO_WINDOW"]
        return 0 if win["visible"] else RC["UNKNOWN"]

    if a.action == "repair":
        return repair(a.port, go=a.go)

    if a.action == "wait":
        return wait_login(a.port, timeout=a.timeout, interval=a.interval,
                          open_page=a.open_page, launch=a.launch,
                          hold_after=a.hold_after)

    res = check(a.port, deep=not getattr(a, "shallow", False))
    print_check(res, as_json=a.json)
    return RC.get(res["state"], 6)


if __name__ == "__main__":
    sys.exit(main())
