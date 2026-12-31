#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CSDN 发布 —— 纯 REST（Cookie + 阿里云网关签名），不开浏览器填表。

这是第六个平台接入。与掘金同构：有真服务端写接口，cookie 鉴权；
比掘金多一层**阿里云 API 网关签名**（CSDN 没有官方公开 API，接口是
编辑器 `editor.csdn.net` 用的私有端点，走 bizapi.csdn.net）。

## 实测结论（2026-10-28，本机探针 + 真发真删，见 _probe_csdn.py）

| 项 | 结论 | 依据 |
|---|---|---|
| 端点 | `POST https://bizapi.csdn.net/blog-console-api/v3/mdeditor/saveArticle` | 无 Cookie POST → `401 请登录后操作！`（业务层响应，说明签名先过了） |
| 签名 secret | `9znpamsyl2c7cdrr9sas0le9vbc3r6ba`（社区流传固定值） | 签名与实际头一致时网关放行；故意不一致 → `HMAC signature does not match` 反向验证 |
| to_sign 形状 | `POST\\n{accept}\\n\\n{ctype}\\n\\nx-ca-key:…\\nx-ca-nonce:…\\n{path}` | accept 用 `*/*` 或 `application/json` 都行——**网关只要求与实际头一致** |
| 🚨 无草稿语义 | `pubStatus:"draft"` **被服务端无视，直接发表** | 两篇「草稿」上了公开博客列表（get-business-list 可见）；配额正是按发表计的 |
| 🚨 日配额 | **2 篇/天（低等级账号），按发表计** | 超限报 `400300011 今天发表文章数量已达到限制的2篇` |
| 401 迷团 | 同 payload 有时 401 有时 400300011 | 疑似后端节点不一致；**见 401 先查配额，别急着重登** |
| 探活 | 空 body POST → `code:200,data:"成功"`，不建稿 | ⚠ `/v1/user/info` 对任何登录态恒 401，不能当探活 |
| 假成功 | 缺字段也回 200「成功」但不建稿 | **判成功必须看 `data.id`/`data.url`** |
| 回读 | `GET blog.csdn.net/community/home-api/v1/get-business-list`（blog 域，免签名，纯 Cookie） | 发布成功唯一判据 = 此列表按标题命中 |
| 删除 | `POST bizapi.csdn.net/blog/phoenix/console/v1/article/del` body `{"articleId":<int>}` | 实测连删 3 篇（已发表+自动保存草稿）全 `data:true` |
| 老接口 | `mp.csdn.net/mdeditor/saveArticle` 已死（405）；MetaWeblog 已死（461） | 实测 |
| WAF | blog 域接口请求过密会 521 | list 已带退避重试 + 翻页间隔 |
| Cookie | 约 30 天、绑设备；过期信号 401 | 公开资料多源一致 |

⚠ **payload 两个字段必须分开传**：`markdowncontent`（原始 MD）与
`content`（渲染后 HTML）。混塞会全文格式乱（多来源一致 + DAMO 示例）。

⚠ 签名头四件套：`x-ca-key`(固定 203803574) / `x-ca-nonce`(每次 uuid4，重复判重放)
/ `x-ca-signature`(HMAC-SHA256+Base64) / `x-ca-signature-headers: x-ca-key,x-ca-nonce`。

## 用法

```bash
python scripts/csdn_publish.py login            # 首次：开浏览器登录并存 cookie（独立 profile，不动其他平台）
python scripts/csdn_publish.py whoami           # 验登录态 + 签名（空 body 探活）
python scripts/csdn_publish.py publish --file drafts/wechat/xxx.md --case xxx
                                                # 🚨 直接发表（日配额 2 篇！无草稿语义）
python scripts/csdn_publish.py list [--query 标题子串]   # 已发表列表回读（判据）
python scripts/csdn_publish.py delete --article-id <id>  # 删除（已实测）
```

⚠ `draft` 子命令**故意不可用**：saveArticle 没有存草稿语义，真草稿端点
未确认（编辑器「保存草稿」的请求待 hook，合成 click 触发不了 Vue handler）。
"""

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)
from cdp_core import close_tab  # noqa: E402  先关 tab 再关 WS 单一源

import db  # noqa: E402  SQLite 统一台账：CSDN 发布记录写 platform_posts (platform='csdn')
import ui_wait as W  # noqa: E402  条件等待：页面就绪即继续（原固定 sleep(5)）

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

API = "https://bizapi.csdn.net"
CA_KEY = "203803574"                            # 阿里云网关 app 标识（固定值）
SECRET = "9znpamsyl2c7cdrr9sas0le9vbc3r6ba"     # 网关签名 secret（2026-10-28 实测有效）
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/154.0.0.0 Safari/537.36")
ACCEPT = "*/*"
CTYPE = "application/json;charset=UTF-8"

COOKIE_FILE = os.path.join(ROOT, "data", "csdn_cookie.json")
DRAFT_FILE = os.path.join(ROOT, "data", "csdn_drafts.json")
LOGIN_PROFILE = os.path.expandvars(r"%USERPROFILE%\chrome-csdn-profile")
LOGIN_PORT = 9226
LOGIN_URL = "https://editor.csdn.net/md/"
# 登录 cookie 里的参考票据名——只作线索打印，不作硬判据
# （2026-10-28 实测：UserToken/UserName_tt 的旧命名已对不上，别拿它当门卫）
LOGIN_MARKERS = ("UserToken", "UserName_tt")


class LoginRequired(Exception):
    pass


class ApiError(Exception):
    pass


# --------------------------------------------------------------------------
# 签名（2026-10-28 无登录探针实锤；形状对但头不一致会被网关拒）
# --------------------------------------------------------------------------

def csdn_sign(method, path):
    """返回 (headers_extra, to_sign)。accept/ctype 必须与请求头完全一致。"""
    nonce = str(uuid.uuid4())
    to_sign = "%s\n%s\n\n%s\n\nx-ca-key:%s\nx-ca-nonce:%s\n%s" % (
        method, ACCEPT, CTYPE, CA_KEY, nonce, path)
    sig = base64.b64encode(hmac.new(SECRET.encode(), to_sign.encode(),
                                    hashlib.sha256).digest()).decode()
    return {
        "x-ca-key": CA_KEY,
        "x-ca-nonce": nonce,
        "x-ca-signature": sig,
        "x-ca-signature-headers": "x-ca-key,x-ca-nonce",
    }, to_sign


def _opener():
    # 系统代理会掐请求；CSDN 是国内站，直连即可
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _api_direct(path, data=None, cookie=None, method=None, timeout=30):
    """统一入口。data 为 dict 时转 JSON。返回 (http_status, dict|str)。

    ⚠ path 带 query 时也**只签 path**——实测 saveArticle 是 POST 无 query；
      GET 带 query 的路由如果报 HMAC 错，先怀疑 query 没参与签名，别急着改别的。
    """
    method = method or ("POST" if data is not None else "GET")
    url = API + path
    extra, to_sign = csdn_sign(method, path)
    headers = {
        "User-Agent": UA,
        "Accept": ACCEPT,
        "Content-Type": CTYPE,
        "Origin": "https://editor.csdn.net",
        "Referer": "https://editor.csdn.net/",
    }
    headers.update(extra)
    if cookie:
        headers["Cookie"] = cookie
    body = None
    if data is not None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, method=method)
    for k, v in headers.items():
        req.add_header(k, v)
    op = _opener()
    try:
        with op.open(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            status = r.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        status = e.code
    except Exception as e:                                   # noqa: BLE001
        raise ApiError("网络错误: %r" % (e,))
    try:
        parsed = json.loads(raw)
    except ValueError:
        parsed = raw[:300]
    if status == 401 or (isinstance(parsed, dict) and parsed.get("code") == 401):
        raise LoginRequired("401 请登录 | HTTP %s | %s"
                            % (status, json.dumps(parsed, ensure_ascii=False)[:300]))
    if status >= 400:
        raise ApiError("HTTP %s: %s" % (status, raw[:200]))
    return status, parsed


def api(path, data=None, cookie=None, method=None, timeout=30, via="auto"):
    """统一入口。`via`：

    - `"auto"`（默认）：先直连，遇 401 自动改走浏览器内请求；
    - `"direct"`：只直连（历史行为）；
    - `"browser"`：直接走浏览器内请求（CDP 端口见 `CDP_PORT` / `CDP_CSDN_PORT`）。
    """
    if via == "browser":
        return browser_api(path, data=data, method=method)
    try:
        return _api_direct(path, data=data, cookie=cookie, method=method,
                           timeout=timeout)
    except LoginRequired:
        if via == "direct":
            raise
        # 直连被网关当成「非浏览器请求」拒了，换个发起点重试一次
        return browser_api(path, data=data, method=method)


# --------------------------------------------------------------------------
# 浏览器内发请求（2026-10-31 新增，解决「直连恒 401」）
# --------------------------------------------------------------------------
# 🚨 症状：cookie 明明是刚扫码拿的、whoami 前一刻还通过，直接从 python 发
#   `saveArticle` 却恒定 `401 请登录后操作！`。同一份签名、同一份 cookie，
#   **从浏览器页面内 fetch 就是 200**。
#   ⇒ 网关判的不是登录态，而是「这个请求是不是浏览器发出的」（TLS/JA3、
#     请求形态这类）。所以别再折腾 cookie、别再重登 —— 换发起点就行。
#   签名算法无需改：WebCrypto 的 HMAC-SHA256 与 python hmac 完全等价。

CDP_PORT = int(os.environ.get("CDP_CSDN_PORT") or 9224)

_BROWSER_JS = r"""
(async function(argStr){
  var a = JSON.parse(argStr);
  var CA_KEY='%(ca_key)s', SECRET='%(secret)s';
  var ACCEPT='%(accept)s', CTYPE='%(ctype)s';
  var nonce = crypto.randomUUID();
  // ⚠ 只对 POST 有效。GET（如 `article/list?status=draft`）试过三版全失败：
  //   ① 整串含 query 去签 ② 只签 pathname ③ 再叠「GET 时 Content-Type 取空」
  //   —— 服务端一律回 `HMAC signature does not match`。签名算法还差条件没摸到，
  //   **别再用 browser_api 发 GET**；查草稿/文章列表走 `csdn_list_drafts.py`
  //   （页面点 tab + 抓自己的请求，已验证可用）。POST 无 query，一直正常。
  var isGet = (a.method === 'GET');
  var signPath = a.path.split('?')[0];
  var signCType = isGet ? '' : CTYPE;
  var toSign = a.method + '\n' + ACCEPT + '\n\n' + signCType + '\n\nx-ca-key:' + CA_KEY
             + '\nx-ca-nonce:' + nonce + '\n' + signPath;
  var enc = new TextEncoder();
  var key = await crypto.subtle.importKey('raw', enc.encode(SECRET),
                        {name:'HMAC', hash:'SHA-256'}, false, ['sign']);
  var sig = await crypto.subtle.sign('HMAC', key, enc.encode(toSign));
  var u8 = new Uint8Array(sig), bin = '';
  for (var i=0;i<u8.length;i++) bin += String.fromCharCode(u8[i]);
  var hdrs = {'Accept': ACCEPT,
              'x-ca-key': CA_KEY, 'x-ca-nonce': nonce,
              'x-ca-signature': btoa(bin),
              'x-ca-signature-headers': 'x-ca-key,x-ca-nonce'};
  if (!isGet) hdrs['Content-Type'] = CTYPE;
  var opt = {method: a.method, credentials: 'include', headers: hdrs};
  if (a.body !== null && a.body !== undefined) opt.body = JSON.stringify(a.body);
  try {
    var r = await fetch('https://bizapi.csdn.net' + a.path, opt);
    return r.status + '|' + (await r.text()).slice(0, 4000);
  } catch (e) {
    return '0|' + String(e);
  }
})(%(arg)s)
"""


def _cdp_eval(js, port=None):
    """在已登录 CSDN 的浏览器里求值。每次新开一个编辑器页，用完即关。"""
    import wechat_publish as wp
    port = port or CDP_PORT
    cdp = wp.CDP(port)
    tid = cdp.new_target(LOGIN_URL)["id"]
    try:
        if not cdp.connect_target(tid):
            raise ApiError("连不上 CDP target（端口 %s）" % port)
        # 原固定 sleep(5)「等编辑器把会话刷出来」：等页面真正加载到
        # editor.csdn.net（readyState=complete + 原点已就位）即继续，
        # 上限仍 5s；这里只依赖浏览器上下文的 cookie/origin，不依赖 Vue 挂载。
        W.wait_js(cdp, "(document.readyState === 'complete' && "
                       "location.hostname.indexOf('csdn.net') >= 0 && "
                       "typeof fetch === 'function' && !!document.cookie)",
                  5.0, gap=0.2, dwell=0.15)
        return cdp.eval(js)
    finally:
        try:
            cdp.close_target(tid)
        except Exception:                   # noqa: BLE001  关 tab 失败不阻断清理
            pass


def browser_api(path, data=None, port=None, method=None):
    """与 api() 同语义，但请求从浏览器内部发出。"""
    method = method or ("POST" if data is not None else "GET")
    arg = json.dumps({"path": path, "method": method,
                      "body": data if data is not None else None},
                     ensure_ascii=False)
    js = _BROWSER_JS % {"ca_key": CA_KEY, "secret": SECRET, "accept": ACCEPT,
                        "ctype": CTYPE, "arg": json.dumps(arg)}
    out = _cdp_eval(js, port)
    if not isinstance(out, str) or "|" not in out:
        raise ApiError("浏览器内请求没返回结果: %r" % (out,))
    status_s, raw = out.split("|", 1)
    try:
        status = int(status_s)
    except ValueError:
        raise ApiError("浏览器内请求状态异常: %r" % (out[:200],))
    try:
        parsed = json.loads(raw)
    except ValueError:
        parsed = raw[:300]
    if status == 401 or (isinstance(parsed, dict) and parsed.get("code") == 401):
        raise LoginRequired("401 请登录（浏览器内）| %s"
                            % json.dumps(parsed, ensure_ascii=False)[:200])
    if status >= 400:
        raise ApiError("HTTP %s: %s" % (status, raw[:200]))
    return status, parsed


# --------------------------------------------------------------------------
# cookie 读写（与 juejin_cookie.json 同约定：atomicio 落盘）
# --------------------------------------------------------------------------

def load_cookie():
    if not os.path.exists(COOKIE_FILE):
        raise LoginRequired("没有 cookie 文件，先跑: python scripts/csdn_publish.py login")
    with open(COOKIE_FILE, "r", encoding="utf-8") as f:
        raw = json.load(f)
    return raw.get("cookie_string", "")


def save_cookie(cookie_string):
    import atomicio
    atomicio.write_json(COOKIE_FILE, {
        "cookie_string": cookie_string,
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    })
    print("✓ cookie 落盘: %s" % os.path.relpath(COOKIE_FILE, ROOT))


def remember(case_id, article_id, title, url=""):
    """记账：CSDN 发表。优先写 SQLite（platform_posts, platform='csdn'），
    同时双写 JSON 快照（供 publish_slot 等旧脚本只读兼容）。

    🚨 这里必须是 `state="published"`：`saveArticle` 没有草稿语义（见文件头
    「无草稿语义」条），调用本函数时文章已在公开博客列表上、配额已按发表计。
    2026-11-14 前误写 `draft` + `published_at` 同时存在，导致 dedupe 漏判、
    每发一篇都要手工补账（ext-ep-009-lichess、1lookup 各补一次）。

    ⚠ db 写仅当 `DRAFT_FILE` 是默认路径时生效（测试注入临时文件时不碰真库，
    与 `Manifest._db_write` 同一先例）。
    """
    if DRAFT_FILE == os.path.join(ROOT, "data", "csdn_drafts.json"):
        conn = db.get_conn()
        try:
            db.upsert_post(conn, case_id, "csdn", {
                "state": "published",
                "remote_id": str(article_id) if article_id else "",
                "url": url or "",
                "title": title or "",
                "draft_id": str(article_id) if article_id else "",
                "attempt": 0,
                "published_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "note": "",
            })
        finally:
            db.close_conn()

    # 双写 JSON 快照（保持原格式，供旧脚本只读兼容）
    import atomicio
    ledger = {}
    if os.path.exists(DRAFT_FILE):
        with open(DRAFT_FILE, "r", encoding="utf-8") as f:
            ledger = json.load(f)
    ledger[case_id] = {
        "article_id": article_id, "title": title, "url": url,
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    atomicio.write_json(DRAFT_FILE, ledger)
    try:
        shown = os.path.relpath(DRAFT_FILE, ROOT)   # 跨盘符会 ValueError
    except ValueError:
        shown = DRAFT_FILE
    print("✓ 台账: %s ← %s" % (shown, case_id))


# --------------------------------------------------------------------------
# 最小 md→html（受限语法：标题/粗斜体/代码块/行内码/链接/图片/列表/引用/段落）
# --------------------------------------------------------------------------

def _inline(s):
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    s = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)",
               r'<img src="\2" alt="\1"/>', s)
    s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    return s


def _split_row(ln):
    """`| a | b |` → ['a', 'b']（去掉首尾空列，单元格内 `\\|` 视为字面竖线）。"""
    s = ln.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", s)]


def _is_table_sep(ln):
    return bool(re.match(r"^\s*\|?[\s:-]*-[\s|:-]*\|?\s*$", ln)) and "-" in ln


def md_to_html(md):
    """草稿 md → HTML。支持标题/引用/列表/表格/围栏代码；不支持嵌套列表。"""
    out, i = [], 0
    lines = md.split("\n")
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("```"):
            fence = ln[3:].strip()
            i += 1
            code = []
            while i < len(lines) and not lines[i].startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1                                   # 跳过收尾 ```
            cls = ' class="language-%s"' % fence if fence else ""
            out.append("<pre><code%s>%s</code></pre>"
                       % (cls, "\n".join(code).replace("&", "&amp;")
                          .replace("<", "&lt;").replace(">", "&gt;")))
            continue
        # 表格：表头行 + 分隔行（|---|）才算数，否则按普通段落走
        if (ln.strip().startswith("|") and i + 1 < len(lines)
                and _is_table_sep(lines[i + 1])):
            head = _split_row(ln)
            i += 2
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(_split_row(lines[i]))
                i += 1
            th = "".join("<th>%s</th>" % _inline(c) for c in head)
            tb = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % _inline(c) for c in r)
                         for r in rows)
            out.append("<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>"
                       % (th, tb))
            continue
        m = re.match(r"^(#{1,4})\s+(.*)$", ln)
        if m:
            n = len(m.group(1))
            out.append("<h%d>%s</h%d>" % (n, _inline(m.group(2)), n))
        elif ln.startswith("> "):
            out.append("<blockquote><p>%s</p></blockquote>" % _inline(ln[2:]))
        elif re.match(r"^[-*]\s+", ln):
            items = []
            while i < len(lines) and re.match(r"^[-*]\s+", lines[i]):
                items.append("<li>%s</li>" % _inline(re.sub(r"^[-*]\s+", "", lines[i])))
                i += 1
            out.append("<ul>%s</ul>" % "".join(items))
            continue
        elif re.match(r"^\d+\.\s+", ln):
            items = []
            while i < len(lines) and re.match(r"^\d+\.\s+", lines[i]):
                items.append("<li>%s</li>" % _inline(re.sub(r"^\d+\.\s+", "", lines[i])))
                i += 1
            out.append("<ol>%s</ol>" % "".join(items))
            continue
        elif ln.strip():
            out.append("<p>%s</p>" % _inline(ln.strip()))
        i += 1
    return "\n".join(out)


def split_md(md):
    """首行 `# 标题` 抽出来做 title，其余做正文（CSDN 标题是独立字段）。

    ⚠ 先剥 HTML 注释 `<!-- … -->`：那是写稿/调性体检注释，不是读者该看的正文。
    不剥的话 `<!-- 调性体检：… -->` 落在首行会被当成标题、留在正文里会被
    md_to_html 转义成可见的 `<p>&lt;!-- … --&gt;</p>`（2026-12-14 知乎稿实测）。
    """
    md = re.sub(r"<!--.*?-->", "", md or "", flags=re.S)
    lines = md.split("\n")
    title, body = "", md
    for idx, ln in enumerate(lines):
        if ln.startswith("# "):
            title = ln[2:].strip()
            body = "\n".join(lines[:idx] + lines[idx + 1:])
            break
        if ln.strip():
            break
    if not title:
        m = re.search(r"^(.+)", md.strip())
        title = (m.group(1) if m else "untitled")[:60]
    return title, body.strip()


# --------------------------------------------------------------------------
# 发布动作
# --------------------------------------------------------------------------

def whoami(via="auto"):
    """探活：saveArticle 空 body POST。

    2026-10-28 实测：空 body 返回 `code:200, data:"成功"`，**不建稿**
    （连 articleId 都不回）。⚠ 别用 `/blog-console-api/v1/user/info` 做
    探活——它对任何登录态都回 401（登录循环因此空转了 8 分钟）。
    """
    st, body = api("/blog-console-api/v3/mdeditor/saveArticle", data={}, via=via)
    if isinstance(body, dict) and body.get("code") == 200:
        return {"_note": "会话有效", "detail": body.get("data", "")}
    raise LoginRequired("探活未通过: %s" % json.dumps(body, ensure_ascii=False)[:200])


def escape_math_dollars(md_body):
    """把 `$` 转义成 `\\$`，避开 CSDN 的 KaTeX 自动渲染。

    🚨 2026-11-01 实测：一篇稿子里同一段落出现**两个** `$`
    （`…$18,380 MRR；…最大一笔 $85,000`），CSDN 会把中间整段吃成
    行内公式 —— 正文里直接渲染成 `18,380𝑀𝑅𝑅；45天时…`，字距全乱、
    `MRR` 变斜体。单个 `$`（`约 $40K`）不受影响，所以这个 bug 只在
    「一段里两笔以上金额」时炸，很容易漏。

    ⚠ 这条只修**行内公式误判**，不要用它替代「文字里别堆符号」的判断：
    跨段落不会触发，所以按段落独立判断即可（全量转义更省事）。
    """
    return md_body.replace("$", "\\$")


def save_article(title, md_body, pub=True, tags="人工智能", article_id=None,
                 via="auto", cover_images=None, cover_type=None):
    """直接发表（唯一已验证的写入语义）。

    🚨 **saveArticle 没有「存草稿」语义**：2026-10-28 实测 `pubStatus:"draft"`
    被服务端无视，**直接发表**（文章出现在公开博客 + 计入日配额 2 篇）。
    真草稿端点未确认（编辑器「保存草稿」按钮的请求待 hook，合成 click
    触发不了 Vue handler）。所以本函数只有发表一种行为，名字也如实叫 publish。

    `cover_images` / `cover_type`：封面。**不传就不动封面**（更新老文章时
    务必传回原值，否则可能把已设好的封面清掉）。取值来自 getArticle：
    本地上传后是 `cover_type="1"` + `cover_images=[<csdnimg url>]`。
    """
    payload = {
        "title": title,
        "markdowncontent": md_body,          # 原始 MD
        "content": md_to_html(md_body),      # 渲染后 HTML，两字段必须分开
        "readType": "public",
        "type": "original",
        "pubStatus": "publish",
        "tags": tags,
        "status": 0,
        "source": "pc_mdeditor",
    }
    if cover_images is not None:
        payload["cover_images"] = list(cover_images)
    if cover_type is not None:
        payload["cover_type"] = cover_type
    if article_id:
        # 🚨 字段名是 `id`，不是 `articleId`。2026-11-01 实测：传 `articleId`
        # 服务端**当没看见**，直接新建一篇（同一标题两篇并存，postTime 也是新的）。
        # 证据 = 前端 payload 拼装 `d={id:t.articleid, title:...}`。
        payload["id"] = str(article_id)
    st, body = api("/blog-console-api/v3/mdeditor/saveArticle", data=payload,
                   via=via)
    if not (isinstance(body, dict) and body.get("code") == 200):
        raise ApiError("saveArticle 未返回 code=200: %s" % json.dumps(body, ensure_ascii=False)[:300])
    data = body.get("data") or {}
    return data.get("articleId") or article_id, data.get("url", ""), payload["title"]


LIST_API = ("https://blog.csdn.net/community/home-api/v1/get-business-list"
            "?page=%(page)s&size=20&businessType=blog&orderby=&noMore=false"
            "&year=&month=&username=%(username)s")
# blog 域接口不签名、纯 Cookie；但请求过密会被边缘 WAF 521，串行加间隔
USERNAME = ""                                   # 留空则从 cookie 里取 UserName


def _username_from_cookie(cookie):
    if USERNAME:
        return USERNAME
    m = re.search(r"UserName=([^;]+)", cookie)
    if not m:
        raise ApiError("cookie 里找不到 UserName，list 命令需要登录 cookie")
    return m.group(1)


def list_published(cookie=None, pages=1):
    """已发表文章列表（回读判据：发布成功 = 这里按标题命中）。"""
    import time as _t
    cookie = cookie or load_cookie()
    username = _username_from_cookie(cookie)
    out = []
    op = _opener()
    for page in range(1, pages + 1):
        url = LIST_API % {"page": page, "username": username}
        req = urllib.request.Request(url)
        req.add_header("User-Agent", UA)
        req.add_header("Accept", "application/json, text/plain, */*")
        req.add_header("Referer", "https://blog.csdn.net/%s?type=blog" % username)
        req.add_header("Cookie", cookie)
        for attempt in range(3):                 # 521 退避重试
            try:
                data = json.loads(op.open(req, timeout=15).read().decode("utf-8", "replace"))
                break
            except urllib.error.HTTPError as e:
                if e.code in (521, 502) and attempt < 2:
                    _t.sleep(6 * (attempt + 1))
                    continue
                raise
        d = data.get("data") or {}
        for it in d.get("list") or []:
            out.append({"id": it.get("id") or (it.get("url") or "").rstrip("/").split("/")[-1],
                        "title": it.get("title"), "url": it.get("url"),
                        "postTime": it.get("postTime")})
        if page * 20 >= int(d.get("total") or 0):
            break
        _t.sleep(2)                              # 别把 WAF 惹毛
    return out


def delete_article(article_id, cookie=None, deep=False):
    """删除已发表文章/草稿。

    ✅ 2026-10-28 实测：`POST /blog/phoenix/console/v1/article/del`
    body {"articleId": <int>} → `{"code":200,"data":true}`，已发表与
    编辑器自动保存草稿都能删（连删 3 篇验证）。

    ✅ 2026-11-04 实测：body 再带 `"deep": true` = **彻底删除**（不进回收站、不可恢复），
    回收站里的条目也能这么删。日常优先用默认的「进回收站」，确认无误再 deep。
    """
    cookie = cookie or load_cookie()
    payload = {"articleId": int(article_id)}
    if deep:
        payload["deep"] = True
    st, body = api("/blog/phoenix/console/v1/article/del",
                   data=payload, cookie=cookie)
    if not (isinstance(body, dict) and body.get("code") == 200):
        raise ApiError("del 未返回 code=200: %s" % json.dumps(body, ensure_ascii=False)[:200])
    return True


def list_articles():
    """已发表列表（回读判据），薄封装方便 CLI。"""
    return list_published()


# --------------------------------------------------------------------------
# login（独立 profile，不动公众号/头条的浏览器）
# --------------------------------------------------------------------------

# juejin_publish 里的 stdlib CDP 客户端（_WS/_CDP）直接复用
from juejin_publish import _CDP          # noqa: E402


def _collect_csdn_cookie(cdp):
    """抓 csdn.net 域全部 cookie 拼成头。

    ⚠ 别用固定 cookie 名当登录判据（UserToken/UserName_tt 实测已对不上
    新版命名）——有没有登录交给 whoami() 的 401 判定，这里只负责收集。
    """
    cdp.send("Network.enable")
    r = cdp.send("Network.getAllCookies")
    items = (r.get("result") or {}).get("cookies") or []
    csdn = [c for c in items if "csdn.net" in (c.get("domain") or "")]
    if not csdn:
        return None
    return "; ".join("%s=%s" % (c["name"], c["value"])
                     for c in csdn if not c["name"].startswith("__"))


def cmd_login(args):
    import chrome_cdp_launch as L
    L.clear_proxy()
    L.remove_lock(LOGIN_PROFILE)
    chrome, label = L.pick_chrome()
    if not chrome:
        raise SystemExit("找不到 Chrome")
    args_chrome = L.build_args(chrome, LOGIN_PROFILE, port=args.port,
                               headless=False)          # 登录必须有头
    print("[login] 启动 %s（独立 profile: %s，端口 %d）"
          % (label, LOGIN_PROFILE, args.port), flush=True)
    proc = subprocess.Popen(args_chrome, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    if not L.wait_cdp(proc, timeout=45, port=args.port):
        raise SystemExit("Chrome CDP 没起来")
    cdp = _CDP(args.port)
    try:
        cdp.open(args.url)
        print("已打开 %s —— 请在浏览器里登录 CSDN（扫码/手机号）。" % args.url)
        print("脚本每 5 秒自动验一次，登录成功即停（最多等 %d 秒）。" % args.wait)
        deadline = time.time() + args.wait
        while time.time() < deadline:
            time.sleep(5)
            try:
                cookie = _collect_csdn_cookie(cdp)
            except Exception:                            # noqa: BLE001
                continue                                 # 页面还在跳
            if not cookie:
                continue
            try:
                save_cookie(cookie)                      # 先落盘再验
                info = whoami()
            except LoginRequired:
                continue                                 # cookie 有了还没生效
            print("✓ 登录成功并已验证: %s" % json.dumps(info, ensure_ascii=False)[:200])
            return 0
        raise SystemExit("✗ 等了 %d 秒仍未检测到登录。确认在 %d 端口那个浏览器里"
                         "登录了 CSDN，再重跑一次。" % (args.wait, args.port))
    finally:
        try:
            try:
                close_tab(cdp)
            except Exception:                                  # noqa: BLE001  先关 tab 再关 WS；关 tab 失败不阻断 WS 关闭
                pass
            cdp.bws.close()
        except Exception:                                # noqa: BLE001  关 WS 失败不阻断清理
            pass
        try:
            proc.terminate()
        except Exception:                                # noqa: BLE001  结束临时 Chrome 失败不阻断清理
            pass


def main():
    global CDP_PORT                      # 必须先声明，后面解析参数时才用得到
    ap = argparse.ArgumentParser(description="CSDN 发布（纯 REST + 网关签名）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("login", help="开浏览器登录一次并存 cookie")
    p.add_argument("--port", type=int, default=LOGIN_PORT)
    p.add_argument("--url", default=LOGIN_URL)
    p.add_argument("--wait", type=int, default=300)
    p.set_defaults(fn=cmd_login)

    p = sub.add_parser("whoami", help="验登录态 + 签名")
    p.add_argument("--via", default="auto",
                   choices=["auto", "direct", "browser"],
                   help="auto=先直连、401 自动改走浏览器内请求（默认）")
    p.add_argument("--port", type=int, default=None,
                   help="浏览器内请求用的 CDP 端口（默认 %d）" % CDP_PORT)
    p.set_defaults(fn=lambda a: print(json.dumps(
        whoami(via=a.via), ensure_ascii=False)[:500]))

    p = sub.add_parser("publish", help="发表文章（🚨 日配额 2 篇；saveArticle 无草稿语义）")
    p.add_argument("--file", required=True, help="markdown 文件")
    p.add_argument("--case", default="", help="案例 id（台账键，缺省用文件名）")
    p.add_argument("--tags", default="人工智能")
    p.add_argument("--cover", default="", help="封面图（本地 png/jpg）。传了就先上传拿 csdnimg 地址，"
                                              "再随 saveArticle 的 cover_images 一起提交")
    p.add_argument("--force", action="store_true",
                   help="跳过《创作规范》合规闸（csdn_rules 命中 block 才需要）")
    p.add_argument("--via", default="auto",
                   choices=["auto", "direct", "browser"],
                   help="auto=先直连、401 自动改走浏览器内请求（默认）")
    p.add_argument("--port", type=int, default=None,
                   help="浏览器内请求用的 CDP 端口（默认 %d）" % CDP_PORT)

    p = sub.add_parser("draft", help="🚫 不可用：saveArticle 的 pubStatus=draft 被服务端"
                                     "无视、会直接发表（2026-10-28 实测）。真草稿端点未确认")
    p.set_defaults(fn=lambda a: None)

    p = sub.add_parser("list", help="已发表文章列表（回读判据：发布成功 = 按标题命中）")
    p.add_argument("--pages", type=int, default=1)
    p.add_argument("--query", default="", help="按标题子串过滤")
    p.set_defaults(fn=lambda a: print(json.dumps(
        [it for it in list_published(pages=a.pages)
         if not a.query or a.query in (it.get("title") or "")],
        ensure_ascii=False, indent=1)))

    p = sub.add_parser("delete", help="删除已发表文章/草稿（phoenix del，已实测）")
    p.add_argument("--article-id", required=True)

    args = ap.parse_args()
    if getattr(args, "port", None):
        CDP_PORT = args.port
    if args.cmd == "draft":
        raise SystemExit(
            "🚫 draft 不可用：saveArticle 的 `pubStatus:\"draft\"` 被服务端无视，\n"
            "  实测会**直接发表**并计入日配额（2026-10-28，两篇测试稿因此上了公开博客）。\n"
            "  要发表请用 `publish`；真草稿端点待从编辑器 hook（合成 click 触发不了 Vue handler）。")
    if args.cmd == "publish":
        with open(args.file, "r", encoding="utf-8") as f:
            md = f.read()
        # 发布前的确定性清洗（剥管线水印 / 抹验证平台 / 去口径旁注）+ 合规闸
        import csdn_rules as R
        md = R.clean(md)
        title, body = split_md(md)
        verdict = R.scan(title, body)
        for it in verdict["block"]:
            print("✗ 规范 %s 命中「%s」%d 处（样例「%s」）"
                  % (it["spec"], it["rule"], it["count"], it["sample"]))
        for it in verdict["warn"]:
            print("⚠ 低质风险「%s」%d 处" % (it["rule"], it["count"]))
        if verdict["block"] and not args.force:
            raise SystemExit("✗ 未过《CSDN 社区内容创作规范》，拒绝发表（确要发加 --force）")
        if re.search(r"[$¥€£]\s*\d|\d[\d,.]*\s*(?:美元|美金|美刀|元|万|亿|RMB|USD|MRR|ARR)",
                     title, re.I):
            print("⚠ 标题疑似含金额（「标题禁金额」铁律）：", title)

        # 封面：先上传拿 URL，再塞进 saveArticle 的 cover_images（CSDN 唯一的封面口径）
        # 2026-11-05 修：CSDN 直连恒 401 ⇒ save_article 必走浏览器内请求回退，
        # 旧写法在 save_article 之前就 proc.terminate() ⇒ 回退连 9224 必死
        # （症状：封面上传成功后报「连不上 Chrome 调试端口」）。
        # 改成 Chrome 活到 save_article 结束；封面上传抽屉偶发渲染慢（racy），
        # 加一次重试。
        cover_images = cover_type = None
        proc = None
        try:
            if args.cover:
                cover_path = os.path.abspath(args.cover)
                if not os.path.isfile(cover_path):
                    raise SystemExit("✗ 封面不存在：%s" % cover_path)
                import csdn_set_cover as SC
                proc, cdp = SC.open_cdp()
                url = err = None
                for attempt in (1, 2):
                    url, err = SC.upload_cover_url(cdp, cover_path)
                    if not err:
                        break
                    print("⚠ 封面上传第 %d 次失败：%s（重试）" % (attempt, err))
                if err:
                    raise SystemExit("✗ 封面上传失败：%s" % err)
                cover_images, cover_type = [url], "1"
                print("✓ 封面：%s" % url)

            aid, url, title = save_article(title, body, tags=args.tags,
                                           via=args.via,
                                           cover_images=cover_images,
                                           cover_type=cover_type)
        finally:
            if proc is not None:
                proc.terminate()
        remember(args.case or os.path.splitext(os.path.basename(args.file))[0],
                 aid, title, url)
        print("✓ 已发表: article_id=%s url=%s" % (aid, url))
        print("  回读验证: python scripts/csdn_publish.py list --query %r" % title[:20])
        return
    if args.cmd == "delete":
        delete_article(args.article_id)
        print("✓ 已删除 article_id=%s（复核: list 命令）" % args.article_id)
        return
    args.fn(args)


if __name__ == "__main__":
    main()
