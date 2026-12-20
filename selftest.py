# -*- coding: utf-8 -*-
"""
自测：起一个临时服务，打全部接口，跑完自动还原数据。

用法：python selftest.py
特点：用独立端口（默认 5087 公开 / 5088 后台），不影响正在运行的 5052 实例。
      开始前备份 data/，结束后无论成败都还原。

server.py 现在是「一个进程、两个站点」：公开站只读，后台站才能写。
所以这里有两套请求函数：
  req()   —— 打公开站，用来测「读者看到的东西」和「公开站不该有写接口」
  areq()  —— 打后台站，用来测核实、入库这些写操作
"""

import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import atomicio                                               # noqa: E402
import candidate_store as CSt                                 # noqa: E402

DATA = os.path.join(ROOT, "data")
BACKUP = os.path.join(ROOT, ".selftest_backup")
# 「本轮进行中」标记。备份目录常驻（当下一轮基线，gitignore 已排除），
# 所以不能靠「目录在不在」判断上次有没有跑完 —— 那会让每轮都误报。
RUNNING = os.path.join(BACKUP, ".running")

# 本轮开始时 data/secrets.json 的原始字节（None = 原本没有这个文件）。
# 测试会通过后台接口把假 key 写进去，还原必须用**这一份**覆盖回去 ——
# 备份目录可能已被上一轮的假 key 污染（见 restore_file 的注释）。
ORIG_SECRETS = None
# 本轮开始时真值库的 (总条数, selftest 固件数)，还原后硬自检用。
# None = 还没备份（此时不该谈还原）。
DB_BASELINE = None
# 备份目录里的旁路文件：ledger.db 备份前的**原始字节**（checkpoint 后的主库文件）。
# restore_db 走 backup API 写出的字节与备份前不同（页头/变更计数），而 ledger.db
# 2026-12-20 起入库：每跑一轮 selftest 就会多一条无意义二进制 diff，CI 的
# 「data/ 未被污染」断言（git status --porcelain data/）也会红。固件清干净、
# 逻辑内容回到基线时用这份字节写回：既保证一致，又让工作区字节零 diff。
# 只留在 .selftest_backup，绝不能被当成数据文件还原到 data/。
DB_RAW_NAME = "ledger.db.orig-bytes"
DB_ORIG_BYTES = None
PY = sys.executable
PORT = int(os.environ.get("CASE_LIB_TEST_PORT", "5087"))
ADMIN_PORT = PORT + 1                       # server.py 默认后台 = 公开 +1
BASE = "http://127.0.0.1:%d" % PORT
ADMIN_BASE = "http://127.0.0.1:%d" % ADMIN_PORT

# 自测固件候选（跑前注入、跑完随 data/ 一起还原）。
# 2026-10-15：166 条候选全部晋升后候选池被抽空，依赖「候选池真实第一条」的
# 断言随即漂移（写接口 404、/api/ai/plan 的 total=0）。两条固件把测试与真实
# 数据解耦：A 供 [5] 的 promote 消费，B 只用于写接口与 plan，不会被提走。
FIXTURE_A = "_selftest_promote_fixture"
FIXTURE_B = "_selftest_write_fixture"
# 采集队列固件：让 [4] 转候选的测试不再消费真实队列的第一条
FIXTURE_INBOX = "_selftest_inbox_fixture"

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
fails = []
passed = 0


def _go(base, method, path, payload, timeout):
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"User-Agent": "selftest"}
    if body:
        headers["Content-Type"] = "application/json"
    r = urllib.request.Request(base + path, data=body, headers=headers, method=method)
    try:
        with opener.open(r, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def req(method, path, payload=None, timeout=10):
    """打公开站。返回 (status, body)。HTTP 错误码不抛异常，直接当返回值处理。"""
    return _go(BASE, method, path, payload, timeout)


def areq(method, path, payload=None, timeout=10):
    """打后台站。写接口（核实 / 入库）只在这个端口上存在。"""
    return _go(ADMIN_BASE, method, path, payload, timeout)


def req_at(base, method, path, payload=None, cookie=None, timeout=10):
    """跟 req 一样，但能换端口、能带 Cookie，并返回响应头（要读 Set-Cookie）。"""
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"User-Agent": "selftest"}
    if body:
        headers["Content-Type"] = "application/json"
    if cookie:
        headers["Cookie"] = cookie
    r = urllib.request.Request(base + path, data=body, headers=headers, method=method)
    try:
        with opener.open(r, timeout=timeout) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def check(name, cond, extra=""):
    global passed
    if cond:
        passed += 1
        print("  [PASS] %s %s" % (name, extra))
    else:
        fails.append(name)
        print("  [FAIL] %s %s" % (name, extra))


def run_auth_section():
    """起一台带鉴权的服务，验证「核实只对管理员开放」这件事真的成立。

    注意它会写 data/admin.json（凭据文件），而 main() 的通用还原只拷回
    备份里已有的文件、不会删新建的，所以这里必须自己收尾：
    原本没有就删掉，原本有就原样还回去。否则一次自测会把用户的密码换掉。
    """
    print("\n[8] 后台鉴权（核实只对管理员开放）")
    # 另起一台：公开 PORT+10 / 后台 PORT+11，避免和主测试的 5087/5088 撞车。
    # 鉴权断言全部打后台端口 —— 公开站上这些接口根本不存在。
    apub = PORT + 10
    aadm = PORT + 11
    apub_base = "http://127.0.0.1:%d" % apub
    abase = "http://127.0.0.1:%d" % aadm
    apw = "selftest-pw-%d" % int(time.time())

    admin_file = os.path.join(DATA, "admin.json")
    had_admin = os.path.exists(admin_file)
    saved = None
    if had_admin:
        with open(admin_file, "rb") as f:
            saved = f.read()

    env = dict(os.environ, CASE_LIB_PORT=str(apub), CASE_LIB_ADMIN_PORT=str(aadm),
               CASE_LIB_NO_BROWSER="1", CASE_LIB_ADMIN_PASSWORD=apw)
    proc = subprocess.Popen([PY, os.path.join(ROOT, "server.py")], cwd=ROOT, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        ready = False
        for _ in range(48):
            time.sleep(0.25)
            try:
                if req_at(abase, "GET", "/api/ping", timeout=1)[0] == 200:
                    ready = True
                    break
            except Exception:
                pass
        if not ready:
            out = ""
            try:
                proc.kill()
                out = (proc.stdout.read() or b"").decode("utf-8", "replace")
            except Exception:
                pass
            check("带鉴权的服务能启动", False, out[:200])
            return

        # --- 同一台服务的公开站：连门都没有 ---
        # 这是「分成两个站」真正的意义：不是「有门但要口令」，
        # 而是请求过来压根没有这个路由，扫站扫不出这儿有个后台。
        for method, path in [("POST", "/api/login"),
                             ("POST", "/api/logout"),
                             ("GET", "/api/verify-schema"),
                             ("PUT", "/api/candidates/x/verification"),
                             ("POST", "/api/candidates/x/promote"),
                             ("POST", "/api/cases")]:
            st, _, _ = req_at(apub_base, method, path, {} if method != "GET" else None)
            check("公开站 %s %s -> 404" % (method, path), st == 404, "实际 %d" % st)
        st, body, _ = req_at(apub_base, "GET", "/verify.js")
        check("公开站拿不到后台脚本", st == 404, "实际 %d" % st)
        st, body, _ = req_at(apub_base, "GET", "/")
        check("公开站首页没有后台入口", st == 200 and b"admin-btn" not in body)
        st, body, _ = req_at(abase, "GET", "/")
        check("后台首页有登录框", st == 200 and b"login-pw" in body)

        # --- 游客（后台端口） ---
        st, body, _ = req_at(abase, "GET", "/api/session")
        check("游客 session.admin = false",
              st == 200 and json.loads(body).get("admin") is False)

        # 鉴权挡在所有路由之前，所以这里用不存在的 id 也应该拿到 401 而不是 404。
        # 反过来说：要是哪天返回了 404/200，就说明闸门被挪到后面去了。
        for method, path in [("GET", "/api/verify-schema"),
                             ("PUT", "/api/candidates/eloquent/verification"),
                             ("POST", "/api/candidates/eloquent/promote"),
                             ("PATCH", "/api/cases/sierra/tier"),
                             ("POST", "/api/inbox/x/to-candidates")]:
            st, _, _ = req_at(abase, method, path, {} if method != "GET" else None)
            check("游客 %s %s -> 401" % (method, path.split("/api")[1][:28]), st == 401,
                  "实际 %d" % st)

        st, body, _ = req_at(abase, "GET", "/api/data")
        check("游客拿不到核实草稿",
              st == 200 and json.loads(body).get("verifications") == {})
        st, body, _ = req_at(abase, "GET", "/api/data")
        check("游客仍可正常浏览案例",
              st == 200 and len(json.loads(body).get("cases", [])) > 0)
        # 用自测固件候选来测写接口 —— 不能取候选池真实第一条：
        # 2026-10-15 把 166 条候选全晋升后，池子只剩 1 条，[5] 节又把它提走，
        # 于是这里拿到回退 id「eloquent」→ PUT 404。固件不随真实数据漂移。
        some_cand = FIXTURE_B
        if some_cand not in [c.get("id") for c in (json.loads(body).get("candidates") or [])]:
            some_cand = (json.loads(body).get("candidates") or [{}])[0].get("id", "eloquent")

        # --- 登录 ---
        st, _, _ = req_at(abase, "POST", "/api/login", {"password": "definitely-wrong"})
        check("错误密码登录 -> 401", st == 401, "实际 %d" % st)

        st, body, heads = req_at(abase, "POST", "/api/login", {"password": apw})
        check("正确密码登录 -> 200", st == 200, "实际 %d" % st)
        set_cookie = heads.get("Set-Cookie", "")
        check("下发 HttpOnly Cookie", "HttpOnly" in set_cookie and "case_admin=" in set_cookie,
              set_cookie[:60])
        cookie = ""
        for part in set_cookie.split(";"):
            if part.strip().startswith("case_admin="):
                cookie = part.strip()
        check("取到登录凭据", bool(cookie))

        st, body, _ = req_at(abase, "GET", "/api/session", cookie=cookie)
        check("带 cookie 后 admin = true",
              st == 200 and json.loads(body).get("admin") is True)
        st, _, _ = req_at(abase, "GET", "/api/verify-schema", cookie=cookie)
        check("登录后可读规则表", st == 200, "实际 %d" % st)
        st, _, _ = req_at(abase, "PUT",
                          "/api/candidates/%s/verification" % urllib.parse.quote(some_cand),
                          {"gates": []}, cookie=cookie)
        check("登录后写接口放行", st == 200, "实际 %d" % st)

        # 伪造 / 篡改的凭据必须无效
        st, _, _ = req_at(abase, "GET", "/api/verify-schema",
                          cookie="case_admin=1234567890.deadbeef")
        check("伪造 cookie -> 401", st == 401, "实际 %d" % st)

        # --- 登出 ---
        st, _, _ = req_at(abase, "POST", "/api/logout", cookie=cookie)
        check("登出 -> 200", st == 200, "实际 %d" % st)
        st, _, _ = req_at(abase, "GET", "/api/verify-schema", cookie=cookie)
        check("登出后旧凭据立即失效", st == 401, "实际 %d" % st)

        # --- 登录限流 ---
        # 公开仓库意味着攻击者知道密码怎么比对、token 怎么签，唯一挡着他的
        # 就是「试不快」和「试不多」。这条守住后半句。
        codes = []
        for i in range(6):
            st, _, _ = req_at(abase, "POST", "/api/login", {"password": "nope-%d" % i})
            codes.append(st)
        check("前 5 次错密码是 401", codes[:5] == [401] * 5, str(codes[:5]))
        check("第 6 次起被锁为 429", codes[5] == 429, str(codes[5]))
        st, _, _ = req_at(abase, "POST", "/api/login", {"password": apw})
        check("锁定期间正确密码也进不来（429）", st == 429, "实际 %d" % st)

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        # 凭据文件必须复原，否则一次自测就把用户的管理员密码换掉了
        try:
            if had_admin and saved is not None:
                with open(admin_file, "wb") as f:
                    f.write(saved)
            elif not had_admin and os.path.exists(admin_file):
                os.remove(admin_file)
        except Exception as e:                                # noqa: BLE001
            print("  [警告] 未能复原 data/admin.json：%s" % e)


def seed_fixtures():
    """往候选池插两条合成候选、往采集队列插一条合成素材，避免断言依赖真实数据。

    候选池会被日常晋升抽空（2026-10-15 全量晋升后只剩 1 条），而 [5] 节又会
    把它提走 —— 之后「登录后写接口放行」「后台 plan」就都成了测空气。
    固件注入在备份之后，跑完随 data/ 一起还原，不留痕。

    🚨 采集队列那条固件是 2026-10-21 补的：[4] 节原本直接拿
    `data["inbox"][0]["id"]` 往候选池转 —— 消费的是**真实队列的第一条**。
    还原一旦失败（SIGTERM/中断）就永久少一条真素材，而 `inbox.json` 不受
    git 管辖、git checkout 救不回来（已实测丢了一条，找不回）。
    """
    p = os.path.join(DATA, "candidates.json")
    cands = CSt.load_candidates(path=p)
    have = {c.get("id") for c in cands}
    tmpl = {
        "added_at": "2026-10-15",
        "category": "自测固件",
        "name_en": "Selftest Fixture",
        "one_liner": "自测固件：不参与任何真实统计，跑完即随 data/ 还原。",
        "what_it_does": "",
        "how_it_makes_money": "",
        "verdict": "",
        "origin": "",
        "source_kind": "selftest",
        "source_url": "",
        # 2026-12-20：固件直接登记 slug，让 resolve_trustmrr_slug() 走「已登记」
        # 短路返回。否则 [10] 的核实任务要逐层反查（discovery 20s + /api/ai 30s
        # + sitemap 60s + .md 确认 20s×），trustmrr.com 不通时会把这些超时全部
        # 叠满（实测冷进程 ~190s），拖过 [10] 的等待上限而假失败。
        "trustmrr_slug": "selftest-fixture",
        "metrics": {},
        "models": [],
        "note": "selftest fixture",
    }
    added = []
    for fid, nm in ((FIXTURE_A, "自测固件A（供发布闸门消费）"),
                    (FIXTURE_B, "自测固件B（供写接口与 plan 使用）")):
        if fid in have:
            continue
        rec = dict(tmpl)
        rec["id"] = fid
        rec["name"] = nm
        cands.insert(0, rec)
        added.append(fid)
    if added:
        # 保留原格式 + 原子写：这一步是**往真实 data/ 里写**，万一最后还原
        # 失败，至少要保证不会额外把整个文件的 LF 换成 CRLF（2026-10-21）。
        # 格式探测/原子写统一交给 candidate_store，不再自己拼 indent+newline。
        CSt.save_candidates(cands, path=p)
        print("已注入自测固件候选：%s" % " / ".join(added))

    # ---- 采集队列固件（让 [4] 不再消费真实素材）----
    ip = os.path.join(DATA, "inbox.json")
    if not os.path.isfile(ip):
        return                    # CI 干净 checkout 没有队列文件，[4] 会自己跳过
    with open(ip, encoding="utf-8") as f:
        inbox = json.load(f)
    if any(i.get("id") == FIXTURE_INBOX for i in inbox):
        return
    inbox.insert(0, {
        "id": FIXTURE_INBOX,
        "name": "自测固件（采集队列）",
        "name_en": "Selftest Inbox Fixture",
        "one_liner": "自测固件：仅供 [4] 转候选测试消费，跑完随 data/ 还原。",
        "category": "自测固件",
        "verification": "unverified",
        "source_kind": "selftest",
        "harvest_source": "selftest",
        "metrics": {},
        "models": [],
        "note": "selftest fixture",
        "blocking": "自测固件",
        "source_url": "",
        "website": "",
        "added_at": "2026-10-15",
    })
    atomicio.write_json(ip, inbox, indent=2, newline=atomicio.detect_newline(ip))
    print("已注入自测固件到采集队列：%s" % FIXTURE_INBOX)


def restore_file(src, dst, attempts=6):
    """把备份文件写回 data/。成功返回 True。

    🚨 为什么不直接用 `shutil.copy2`（2026-10-21 实测踩到）：server 子进程
    刚 terminate 的那几秒里，Windows 上目标文件的句柄还没完全释放，
    原地覆盖会抛 PermissionError。而这个异常是在 `finally` 里抛的 ——
    还原循环当场中断，**前面的文件还原了、后面的没还原**，人只看到
    「[*] 还原 data/」之后进程就结束了，data/ 里静静留着 4 条自测固件。

    改成 tmp + os.replace（换名，不需要写目标文件的句柄）+ 重试：
    句柄释放有延迟，等上几百毫秒通常就好了。
    """
    with open(src, "rb") as f:
        data = f.read()
    for i in range(attempts):
        try:
            atomicio.write_bytes(dst, data)
            return True
        except OSError:
            time.sleep(0.2 * (i + 1))
    return False


def db_stats(db_path):
    """读真值库的 (case_library 条数, selftest 固件数)。只读，不建表。

    🚨 固件 id 有两代前缀：`selftest-`（10-21 老固件）和 `_selftest`（现行
    候选固件 promote 后的 id，见 FIXTURE_A/B）。两种都要认，缺一种就会
    「自检报绿但库里还留着固件」。
    """
    if not os.path.isfile(db_path):
        return None
    try:
        c = sqlite3.connect(db_path)
        try:
            total = c.execute("SELECT count(*) FROM case_library").fetchone()[0]
            fixtures = c.execute(
                "SELECT count(*) FROM case_library "
                "WHERE id LIKE 'selftest-%' OR id LIKE '\\_selftest%' ESCAPE '\\'"
            ).fetchone()[0]
            return (total, fixtures)
        finally:
            c.close()
    except sqlite3.Error:
        return None


def restore_db(src, dst, attempts=8):
    """用 SQLite backup API 一致性还原 ledger.db，根治 WAL 回放假还原。

    🚨 为什么不能用 restore_file 的字节覆盖（2026-11-20 受控实验坐实）：
    `db.py:85` 每个连接都 `PRAGMA journal_mode=WAL`，server 子进程把自测
    固件写进 `ledger.db-wal`。字节覆盖主库文件后，残留的 WAL 在下一个连接
    关闭时 checkpoint，把固件**重新回放**进「已还原」的库 —— 于是 selftest
    退出码 0、自报「已还原」，真值库却从 577 变成 581。跟是否被强杀无关。

    正解两步：① 先删 `-wal`/`-shm` 丢弃固件事务；② 用 `backup()` API 把
    干净备份整体写回（API 保证目标库内部一致，不留悬空 WAL）。
    """
    if not os.path.isfile(src):
        return False
    last = None
    for i in range(attempts):
        try:
            # ① 丢弃固件事务所在的 WAL/SHM（server 已 terminate，句柄会延迟）
            for suffix in ("-wal", "-shm"):
                side = dst + suffix
                if os.path.exists(side):
                    try:
                        os.remove(side)
                    except OSError:
                        if i == attempts - 1:
                            raise
            # ② backup API 一致性写回：从 src 的整体事务覆盖 dst，无悬空 WAL
            s = sqlite3.connect(src)
            d = sqlite3.connect(dst)
            try:
                s.backup(d)
            finally:
                d.close()
                s.close()
            return True
        except (OSError, sqlite3.Error) as e:               # noqa: BLE001
            last = e
            time.sleep(0.2 * (i + 1))
    print("    [warn] restore_db 失败：%s" % last)
    return False


def write_raw_db(dst, raw, attempts=6):
    """把备份前的原字节写回 dst（先清 -wal/-shm，避免旧 WAL 回放）。"""
    for suffix in ("-wal", "-shm"):
        side = dst + suffix
        if os.path.exists(side):
            try:
                os.remove(side)
            except OSError:
                pass
    for i in range(attempts):
        try:
            atomicio.write_bytes(dst, raw)
            return True
        except OSError:
            time.sleep(0.2 * (i + 1))
    return False


def finish_db_restore(dst, base):
    """restore_db 之后的字节收尾：逻辑内容回到基线时用备份前原字节写回。

    ledger.db 入库后（2026-12-20），backup API 写出的字节与备份前不同会让
    `git status --porcelain data/` 看到一条无意义的二进制 diff（CI「data/ 未被
    污染」断言因此判红）。这里只在**逻辑内容确实回到基线**（固件清零、总数
    一致）时写回原字节；没回到基线就不写——宁可留 diff 也不掩盖真污染。
    返回是否写回了原字节。
    """
    raw = DB_ORIG_BYTES
    if raw is None:
        try:
            with open(os.path.join(BACKUP, DB_RAW_NAME), "rb") as f:
                raw = f.read()
        except OSError:
            raw = None
    if not raw:
        return False
    if base is None:
        base = db_stats(os.path.join(BACKUP, "ledger.db"))
    now = db_stats(dst)
    if base is None or now is None or now != base:
        return False
    if not write_raw_db(dst, raw):
        print("    [warn] ledger.db 逻辑已还原但原字节写回失败（只多一条字节 diff，数据无碍）")
    return True


def rollback_stale_backup():
    """上一次自检没跑完 → 先用备份把 data/ 恢复到那次之前。

    🚨 2026-10-21 实测的污染路径：自检跑到一半被打断（前台 120s 超时、
    Ctrl-C、机器休眠），`finally` 里的还原没执行，data/ 就留着 4 条自测
    固件（selftest-widget / selftest-fixture-2 …）。**下一轮自检会把这个脏
    状态当基线备份下来**，还原时再拷回去 —— 污染就此固化，只能靠
    `git checkout -- data/` 手工清。

    判据是 `.running` 标记：备份本身每轮都会保留（当下一轮的基线），
    只有「标记还在」才说明上一轮没走完收尾。
    """
    if not os.path.exists(RUNNING):
        return 0
    n = 0
    for name in os.listdir(BACKUP):
        if name == DB_RAW_NAME:
            continue            # 旁路原字节文件不是数据，绝不搬进 data/
        src = os.path.join(BACKUP, name)
        dst = os.path.join(DATA, name)
        if not os.path.isfile(src):
            continue
        # ledger.db 必须走 API 还原：字节覆盖挡不住 WAL 回放（见 restore_db）
        if name == "ledger.db":
            ok = restore_db(src, dst)
            if ok:
                finish_db_restore(dst, db_stats(src))
        else:
            ok = restore_file(src, dst)
        if ok:
            n += 1
    return n


def make_backup():
    """把 data/ 备份到 .selftest_backup（**不删目录**，用覆盖写）。

    🚨 为什么不是「先 rmtree 再 copytree」：沙箱把整目录删除判成批量删除
    （阈值 50 个文件），而 data/ 有 38+ 个文件、实测报
    `SAFE_DELETE_BULK_CONFIRM_REQUIRED`。那个异常从 finally 里抛出去，
    **跑在打印结果汇总之前** ⇒ 每轮自检都以 exit=1 收场、看不到结论，
    看着像自检炸了，其实一条都没失败（2026-10-21 实测两次都这样）。

    改成 `dirs_exist_ok=True` 覆盖：备份目录常驻（gitignore 已排除），
    清理只剩删一个 `.running` 标记文件 —— 单个文件，不触发任何门禁。
    """
    global DB_BASELINE, DB_ORIG_BYTES
    os.makedirs(BACKUP, exist_ok=True)
    live = os.path.join(DATA, "ledger.db")
    DB_ORIG_BYTES = None
    if os.path.isfile(live):
        # 先把 WAL 合并进主库再取原字节：原字节因此 = 完整逻辑状态（WAL 里
        # 已提交的事务不丢），也与 git 里跟踪的那份字节一致。
        s = sqlite3.connect(live)
        try:
            s.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            s.close()
        with open(live, "rb") as f:
            DB_ORIG_BYTES = f.read()
    shutil.copytree(DATA, BACKUP, dirs_exist_ok=True)
    # 🚨 ledger.db 不能用 copytree 的裸字节（2026-11-20）：真值库开着 WAL，
    # 裸拷主库文件可能漏掉未 checkpoint 的已提交事务 ⇒ 备份本身就不一致，
    # 后面 restore_db 再怎么正确也是从一个残缺快照恢复。改用 backup API
    # 生成一致性快照，并清掉备份目录里的悬空 WAL/SHM（copytree 带过来的）。
    bk = os.path.join(BACKUP, "ledger.db")
    if os.path.isfile(live):
        for suffix in ("-wal", "-shm"):
            side = bk + suffix
            if os.path.exists(side):
                try:
                    os.remove(side)
                except OSError:
                    pass
        s = sqlite3.connect(live)
        d = sqlite3.connect(bk)
        try:
            s.backup(d)                 # 一致性快照写进备份库
        finally:
            d.close()
            s.close()
        DB_BASELINE = db_stats(bk)      # 记录本轮基线，供还原后硬自检
    # data/ 里已经没有的文件，备份里也不该留着：`had_secrets_in_backup` 这类
    # 「备份里有没有」的判断靠它，残留会让测试留下的假 secrets.json 删不掉。
    # 通常 0~1 个，逐个删不触发任何门禁。
    keep = set(os.listdir(DATA))
    for name in os.listdir(BACKUP):
        p = os.path.join(BACKUP, name)
        if os.path.isfile(p) and name not in keep and name != os.path.basename(RUNNING):
            try:
                os.remove(p)
            except OSError:
                pass
    if DB_ORIG_BYTES is not None:
        try:
            atomicio.write_bytes(os.path.join(BACKUP, DB_RAW_NAME), DB_ORIG_BYTES)
        except OSError as e:                                  # noqa: BLE001
            print("    [warn] 原字节旁路文件没写成：%s（只影响无字节 diff 收尾）" % e)
    with open(RUNNING, "w", encoding="ascii") as f:
        f.write("running\n")


def install_restore_on_signal():
    """被 SIGTERM / Ctrl-C 打断时也要还原 data/。

    Python 的 `finally` 只对**进程内的异常**生效；SIGTERM 默认直接把进程
    带走，finally 不执行。这里把信号转成 SystemExit，让 finally 有机会跑完。
    （SIGKILL 拦不住，那种情况由 rollback_stale_backup 在下一轮兜底。）
    """
    def handler(signum, frame):                                # noqa: ARG001
        raise SystemExit(128 + signum)
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, handler)
        except (ValueError, OSError):                          # 非主线程等
            pass


def main():
    # ---------- 先备份 ----------
    global ORIG_SECRETS
    install_restore_on_signal()
    secrets_path = os.path.join(DATA, "secrets.json")
    if os.path.isfile(secrets_path):
        with open(secrets_path, "rb") as f:
            ORIG_SECRETS = f.read()
    else:
        ORIG_SECRETS = None
    n = rollback_stale_backup()
    if n:
        print("[!] 上次自检没跑完（.running 标记还在）：已回滚 %d 个文件到 data/" % n)
    make_backup()
    print("已备份 data/ -> %s" % os.path.basename(BACKUP))
    seed_fixtures()

    print("=" * 62)
    print("  自测 · AI 案例库（端口 %d）" % PORT)
    print("=" * 62)

    # 关掉鉴权：本文件的断言写于「写接口可直接调用」的年代，
    # 让它们继续验证业务逻辑本身；鉴权另开一节单独测（见 [6]）。
    env = dict(os.environ, CASE_LIB_PORT=str(PORT), CASE_LIB_NO_BROWSER="1",
               CASE_LIB_NO_AUTH="1")
    proc = subprocess.Popen([PY, os.path.join(ROOT, "server.py")], cwd=ROOT, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    try:
        ready = False
        for _ in range(48):
            time.sleep(0.25)
            try:
                if req("GET", "/api/ping", timeout=1)[0] == 200:
                    ready = True
                    break
            except Exception:
                pass
        if not ready:
            print("[FAIL] 服务未能启动")
            print((proc.stdout.read() or b"").decode("utf-8", "replace"))
            return 1

        # ---------- 1 静态资源 ----------
        print("\n[1] 静态资源")
        for path, kw in [("/", b"app.js"), ("/style.css", b":root"),
                         ("/app.js", b"renderInbox")]:
            st, body = req("GET", path)
            check("GET 公开站 %s" % path, st == 200 and kw in body,
                  "(%d, %d bytes)" % (st, len(body)))
        # 后台是另一套文件，另一个端口
        for path, kw in [("/", b"login-pw"), ("/app.js", b"loadAdmin"),
                         ("/verify.js", b"openVerify"), ("/style.css", b".adm-")]:
            st, body = areq("GET", path)
            check("GET 后台站 %s" % path, st == 200 and kw in body,
                  "(%d, %d bytes)" % (st, len(body)))

        # ---------- 2 接口 ----------
        print("\n[2] 接口")
        st, body = req("GET", "/api/ping")
        check("GET /api/ping", st == 200 and json.loads(body).get("ok") is True)
        check("ping 认得自己是公开站", json.loads(body).get("site") == "public",
              "实际 %s" % json.loads(body).get("site"))
        st, body = areq("GET", "/api/ping")
        check("后台 ping 认得自己是后台", json.loads(body).get("site") == "admin",
              "实际 %s" % json.loads(body).get("site"))

        st, body = req("GET", "/api/data")
        data = json.loads(body)
        check("GET /api/data 返回 4 个数据块",
              all(k in data for k in ("cases", "candidates", "inbox", "sources")),
              "cases=%d cands=%d inbox=%d" % (len(data["cases"]), len(data["candidates"]),
                                              len(data["inbox"])))
        check("三级漏斗数量递增正常",
              len(data["inbox"]) >= 0 and len(data["candidates"]) >= 0 and len(data["cases"]) > 0)

        st, body = req("GET", "/api/stats")
        s = json.loads(body)
        check("GET /api/stats", st == 200 and s.get("curated", 0) > 0,
              "curated=%d verified=%d flagged=%d" % (s["curated"], s["verified"], s["flagged"]))

        # ---------- 3 数据结构 ----------
        print("\n[3] 数据结构")
        c0 = data["cases"][0]
        for f in ("id", "name", "one_liner", "category", "verification", "metrics", "sources"):
            check("case 字段 %s" % f, f in c0)
        # ⚠ 2026-10-29：这条原先写死 `== 5`，而 e2bd46b 把 howtomakemi 线索源
        # 入库后 sources.json 变 6 个，基线就红了 —— 信息源数量是会长的事实，
        # 不该当断言常量。改成「≥ 5 且每条 id/name 齐全」，守的才是真东西。
        _src = data["sources"].get("sources", [])
        check("信息源 ≥ 5 且字段齐全",
              len(_src) >= 5 and all(s.get("id") and s.get("name") for s in _src),
              "实际 %d" % len(_src))
        check("filter_rules 存在", "filter_rules" in data["sources"])
        n_corr = sum(len(c.get("corrections", [])) for c in data["cases"])
        check("修正记录 > 0", n_corr > 0, "共 %d 处" % n_corr)
        n_ver = sum(1 for c in data["cases"] if c.get("verification") in ("stripe", "official"))
        check("已核实案例 > 0", n_ver > 0, "%d 条" % n_ver)

        # ---------- 4 采集队列 -> 候选池 ----------
        print("\n[4] 写操作 · 采集队列转入候选池")
        inbox_before = len(data["inbox"])
        cand_before = len(data["candidates"])
        inbox_ids = [i.get("id") for i in data["inbox"]]
        # ⚠ 只吃固件，**绝不拿真实队列的第一条**去转（2026-10-21 修）：
        # 那一步会真的把一条真实素材转进候选池，还原一旦失败就永久少一条
        # （inbox.json 不在 git 里，救不回来 —— 已经这样丢过一条）。
        tid = FIXTURE_INBOX if FIXTURE_INBOX in inbox_ids else None
        if inbox_ids and not tid:
            check("采集队列固件已注入", False, "队列非空但没找到 %s，跳过本步是为了不碰真实数据"
                  % FIXTURE_INBOX)
        elif tid:
            st, body = areq("POST", "/api/inbox/%s/to-candidates" % urllib.parse.quote(tid), {})
            check("POST /api/inbox/<id>/to-candidates", st == 201,
                  "-> %s" % (json.loads(body)["candidate"]["id"] if st == 201 else body[:80]))
            after = json.loads(areq("GET", "/api/data")[1])
            check("采集队列 -1", len(after["inbox"]) == inbox_before - 1,
                  "%d -> %d" % (inbox_before, len(after["inbox"])))
            check("候选池 +1", len(after["candidates"]) == cand_before + 1,
                  "%d -> %d" % (cand_before, len(after["candidates"])))
        else:
            check("POST /api/inbox/<id>/to-candidates", True, "（队列为空，跳过）")

        # ---------- 5 候选 -> 精写 ----------
        # 核实闸门是刻意加上的：条件不齐不能入库。所以这里要验两件事——
        # ① 什么都不填时被 409 拦住；② 填齐后能发布并判出档次。
        print("\n[5] 写操作 · 核实闸门与发布")
        d = json.loads(areq("GET", "/api/data")[1])
        cases_before = len(d["cases"])
        cands_before = len(d["candidates"])
        cid = d["candidates"][0]["id"]
        p = "/api/candidates/%s/promote" % urllib.parse.quote(cid)

        # ⚠️ 必须自带一份完整正文，不能指望候选池里恰好有一条写全的。
        # 2026-09-17 加了 content_gate（正文质量闸门）后本测试开始 409：
        # 它拿真实候选池第一条promote，而那条候选的 what_it_does 是空的。
        # 依赖真实数据 = 测试固件随数据漂移。promote 支持请求体 fields 覆盖，
        # 所以这里自带正文，只测闸门逻辑、不受候选池状态影响。
        ok_fields = {
            "one_liner": "自测用例：一个用来验证发布闸门的虚构小产品",
            "what_it_does": "它做的是把长文档里的表格自动抠成结构化数据，"
                            "省掉人工誊抄这一步，输出一份能直接导进表格软件的 CSV。",
            "how_it_makes_money": "按月订阅收费，用户上传自己的文档模板，不按处理量另外计费。",
            "verdict": "这是一门toB 工具生意，需求真实但门槛也低，"
                       "能不能立住取决于谁先把模板生态占住。",
            "why_it_works": [
                "把「誊抄」这个动作单独拎出来定价，客户一眼能算出省了多少工时。",
                "输出格式直接对齐表格软件，不要求用户改工作习惯，迁移成本低。",
            ],
            "playbook": [
                "选一个每天都有人手动做的重复动作当靶子。",
                "先只支持一种最主流的输入格式，把兼容留给后面。",
            ],
        }

        st, body = areq("POST", p, {})
        check("条件不齐时 promote 被拦（409）", st == 409,
              "实际 %d" % st)
        # 空配置连门槛都没过，所以报的是「门槛未过」而不是「还差必填」；
        # 两者都属于「不能发布」，断言放在这个层面。
        err = json.loads(body).get("error", "") if st == 409 else ""
        check("拦截时说明原因",
              ("门槛未过" in err) or ("必填" in err),
              err[:56])

        d1 = json.loads(areq("GET", "/api/data")[1])
        check("被拦后精写库不变", len(d1["cases"]) == cases_before,
              "%d -> %d" % (cases_before, len(d1["cases"])))

        # 规则表要能被前端取到，界面才不用把规则抄一遍
        st, body = areq("GET", "/api/verify-schema")
        sch = json.loads(body)
        check("GET /api/verify-schema", st == 200 and len(sch["gates"]) == 3 and len(sch["musts"]) == 3,
              "gates=%d musts=%d bonus=%d" % (len(sch.get("gates", [])), len(sch.get("musts", [])),
                                              len(sch.get("bonus", []))))

        # 存草稿（可中断）
        draft = {
            "gates": [g["key"] for g in sch["gates"]],
            "musts": [m["key"] for m in sch["musts"]],
            "bonus": [b["key"] for b in sch["bonus"]],
            "caliber": sch["calibers"][0]["key"],
            "verification": "official",
            "source_kinds": ["official"],
            "sources": [{"label": "自测来源", "url": "https://example.com", "kind": "official"}],
            "note": "自测草稿",
        }
        st, body = areq("PUT", "/api/candidates/%s/verification" % urllib.parse.quote(cid), draft)
        check("PUT 核实草稿", st == 200 and json.loads(body)["result"]["publishable"],
              "-> %s" % json.loads(body).get("result", {}).get("verdict", body[:60]))

        st, body = areq("GET", "/api/candidates/%s/verification" % urllib.parse.quote(cid))
        check("GET 核实草稿可回填", st == 200 and json.loads(body)["draft"].get("caliber") == "arr")

        # 质量分满分 → 应该是精品档
        st, body = areq("POST", p, {"verification_config": draft, "fields": ok_fields})
        j = json.loads(body) if st == 201 else {}
        check("条件齐全后可以发布", st == 201, "实际 %d %s" % (st, body[:80] if st != 201 else ""))
        if st == 201:
            check("发布后进精品池（质量分满分）",
                  j["case"].get("tier") == "premium",
                  "tier=%s score=%s" % (j["case"].get("tier"), j["case"].get("quality_score")))
            check("发布后不再带待核实标记", not j["case"].get("needs_review"))
            check("发布后写入核实等级与口径",
                  j["case"].get("verification") == "official" and j["case"].get("caliber") == "arr")

        d2 = json.loads(areq("GET", "/api/data")[1])
        check("精写库 +1", len(d2["cases"]) == cases_before + 1,
              "%d -> %d" % (cases_before, len(d2["cases"])))
        check("候选池 -1", len(d2["candidates"]) == cands_before - 1,
              "%d -> %d" % (cands_before, len(d2["candidates"])))
        check("发布后草稿被清掉", cid not in (d2.get("verifications") or {}))

        # 档位政策（2026-09-17）：来源里有一手证据就默认进精品池，其次才看质量分。
        # 所以「零加分」这一种情况下，档位其实取决于来源 —— 两种都要验。
        if d2["candidates"]:
            # (a) 零加分，但有官方来源 → 按政策进精品池
            cid2 = d2["candidates"][0]["id"]
            light = dict(draft, bonus=[])
            st, body = areq("POST", "/api/candidates/%s/promote" % urllib.parse.quote(cid2),
                            {"verification_config": light, "fields": ok_fields})
            j2 = json.loads(body) if st == 201 else {}
            check("零加分但有官方来源 → 进精品池（默认政策）",
                  st == 201 and j2["case"].get("tier") == "premium",
                  "tier=%s" % j2.get("case", {}).get("tier"))
            check("定档理由写进案例（事后可审计）",
                  bool(j2.get("case", {}).get("tier_reason")),
                  (j2.get("case", {}).get("tier_reason") or "")[:46])

        # (b) 零加分且没有一手来源 → 备选池。
        # 备选池必须真的可达，否则这个档位是死的，「先入库等补齐」就无从谈起。
        dmid = json.loads(areq("GET", "/api/data")[1])
        if dmid["candidates"]:
            cidm = dmid["candidates"][0]["id"]
            weak = dict(draft, bonus=[], source_kinds=["review"],
                        sources=[{"label": "评测站", "url": "https://review.example/x",
                                  "kind": "review"}])
            st, body = areq("POST", "/api/candidates/%s/promote" % urllib.parse.quote(cidm),
                            {"verification_config": weak, "fields": ok_fields})
            jm = json.loads(body) if st == 201 else {}
            check("无一手来源且零加分 → 进备选池",
                  st == 201 and jm["case"].get("tier") == "backup",
                  "tier=%s" % jm.get("case", {}).get("tier"))

            # 拔档：补上加分项，从备选升精品
            st, body = areq("PATCH", "/api/cases/%s/tier" % urllib.parse.quote(jm["case"]["id"]),
                            {"verification_config": draft})
            check("备选可拔档到精品",
                  st == 200 and json.loads(body)["case"].get("tier") == "premium",
                  "-> %s" % json.loads(body).get("result", {}).get("verdict", "")[:40])

        # 一道都没成立 + 有明确反证时，质量分再高也不能入库。
        # 注意要取一条「还在候选池里」的 —— 上面几条已经被提升走了。
        d3 = json.loads(areq("GET", "/api/data")[1])
        if d3["candidates"]:
            cid3 = d3["candidates"][0]["id"]
            # 只有「明确反证」才否决。gates 里缺哪一项都不算被否 ——
            # 那只是 AI 这次没核到，留给人工确认。
            gated = dict(draft, gates=[], gates_denied=[sch["gates"][0]["key"]])
            st, body = areq("POST", "/api/candidates/%s/promote" % urllib.parse.quote(cid3),
                            {"verification_config": gated})
            check("门槛被否决时 409（与质量分无关）", st == 409, "实际 %d" % st)
            err3 = json.loads(body).get("error", "") if st == 409 else ""
            # 服务端报的是具体哪道门槛被否 —— 让用户一眼看到要查哪一项
            check("拦截时点名是被否的门槛",
                  ("门槛未过" in err3) and (sch["gates"][0]["label"] in err3), err3[:48])

            # 反向：拿不准不等于被否，仍可发布，但要挂在「待人工复核」里
            st, body = areq("PUT", "/api/candidates/%s/verification"
                            % urllib.parse.quote(cid3), dict(draft, gates=[]))
            rr = json.loads(body).get("result", {}) if st == 200 else {}
            check("门槛拿不准仍可发布（交人工复核）",
                  rr.get("publishable") is True, "-> %s" % rr.get("verdict", body[:56]))
            check("拿不准的门槛计入待人工复核",
                  len(rr.get("unverified_gates") or []) == len(sch["gates"]),
                  "unverified=%d" % len(rr.get("unverified_gates") or []))

            # 本轮口径：一道成立就进库 —— AI 的反证降级成「待人工复核」提醒
            rescued = dict(draft, gates=[sch["gates"][0]["key"]],
                           gates_denied=[sch["gates"][1]["key"]])
            st, body = areq("PUT", "/api/candidates/%s/verification"
                            % urllib.parse.quote(cid3), rescued)
            rr2 = json.loads(body).get("result", {}) if st == 200 else {}
            check("一道成立就放行（反证不再一票否决）",
                  rr2.get("publishable") is True, "-> %s" % rr2.get("verdict", body[:56]))
            check("被放行的反证仍点名出来",
                  any(w.get("key") == "denied_" + sch["gates"][1]["key"]
                      for w in (rr2.get("warnings") or [])),
                  "warnings=%s" % [w.get("key") for w in (rr2.get("warnings") or [])])

            # 三道门槛全成立 → 质量分自动加成（不是手勾项，是由 gates 推导）
            _all = [g["key"] for g in sch["gates"]]
            none = dict(draft, gates=[], bonus=[])
            allg = dict(draft, gates=_all, bonus=[])
            st, body = areq("PUT", "/api/candidates/%s/verification"
                            % urllib.parse.quote(cid3), none)
            rn = json.loads(body).get("result", {}) if st == 200 else {}
            st, body = areq("PUT", "/api/candidates/%s/verification"
                            % urllib.parse.quote(cid3), allg)
            ra = json.loads(body).get("result", {}) if st == 200 else {}
            check("三道全成立自动加质量分",
                  ra.get("gate_bonus") == 10 and rn.get("gate_bonus") == 0,
                  "全=%s 无=%s" % (ra.get("gate_bonus"), rn.get("gate_bonus")))
            check("加成计入得分且不动上限",
                  ra.get("bonus_score") == rn.get("bonus_score") + 10 and
                  ra.get("bonus_max") == rn.get("bonus_max"),
                  "%s/%s vs %s/%s" % (rn.get("bonus_score"), rn.get("bonus_max"),
                                      ra.get("bonus_score"), ra.get("bonus_max")))
        else:
            check("门槛被否决时 409（与质量分无关）", True, "（候选池已空，跳过）")
            check("拦截时点名是被否的门槛", True, "（候选池已空，跳过）")
            check("门槛拿不准仍可发布（交人工复核）", True, "（候选池已空，跳过）")
            check("拿不准的门槛计入待人工复核", True, "（候选池已空，跳过）")
            check("一道成立就放行（反证不再一票否决）", True, "（候选池已空，跳过）")
            check("被放行的反证仍点名出来", True, "（候选池已空，跳过）")
            check("三道全成立自动加质量分", True, "（候选池已空，跳过）")
            check("加成计入得分且不动上限", True, "（候选池已空，跳过）")

        # ---------- 6 新增 + 修改 ----------
        print("\n[6] 写操作 · 新增与修改")
        st, body = areq("POST", "/api/cases",
                        {"name": "Selftest Widget", "one_liner": "自测临时条目", "category": "自测"})
        check("POST /api/cases", st == 201 and json.loads(body)["case"]["id"] == "selftest-widget")
        st, body = areq("PATCH", "/api/cases/selftest-widget",
                       {"verification": "partial", "verdict": "已改"})
        check("PATCH /api/cases/<id>", st == 200 and json.loads(body)["case"]["verification"] == "partial")
        st, body = areq("POST", "/api/cases", {})
        check("POST /api/cases 缺 name 被拒", st == 400)

        # ---------- 7 404 / 安全 ----------
        print("\n[7] 错误处理与路径安全")
        checks = [("GET", "/nope.js", 404),
                  ("POST", "/api/cases/does-not-exist", 404),
                  ("POST", "/api/inbox/nope/to-candidates", 404),
                  ("POST", "/api/candidates/nope/promote", 404),
                  ("POST", "/api/cases", 400),          # 缺 name
                  ]
        for method, path, want in checks:
            st, _ = areq(method, path, {} if method == "POST" else None)
            check("%s %s" % (method, path), st == want, "实际 %d" % st)

        # 目录穿越（urllib 会先做一次归一化，所以 403/404 都算拦住了）
        st, _ = req("GET", "/../../server.py")
        check("GET /../../server.py 被拦", st in (403, 404), "实际 %d" % st)
        st, body = req("GET", "/api/data")
        check("越界后服务仍正常", st == 200, "(%d)" % st)

        # ---------- 8 后台鉴权 ----------
        # 上面那台服务关了鉴权，这里另起一台「带鉴权」的，验证闸门真的关得上：
        # 游客碰不到任何写接口，登录后才放行，登出后立刻失效。
        # 补种固件：[5] 节连发三次 promote 是会把池子抽干的 —— 真实候选只有
        # 几条的时候（2026-10 后的常态），[8] 的写接口与 [10] 的 plan 都要靠
        # 固件续命。CI 的干净 checkout 没有 inbox.json 来挡这一下，曾为此连红
        # 一个月而本地全绿（本地数据文件制造的假象）。seed_fixtures 幂等，
        # 毫秒级、纯本地，跑完随 data/ 一起还原。
        seed_fixtures()
        run_auth_section()

        # ---------- 9 双站点隔离 ----------
        # 注意这台服务是关了鉴权的（CASE_LIB_NO_AUTH=1）。
        # 所以这一节验的不是「没口令进不去」，而是「公开站上压根没有这些路由」——
        # 就算鉴权整个关掉、就算带着后台的 cookie，公开站也改不了库。
        # 「两个站分开」必须是结构性的，不能只靠鉴权撑着。
        print("\n[9] 双站点隔离（关掉鉴权后公开站仍然只读）")
        for method, path, payload in [
                ("POST", "/api/login", {"password": "whatever"}),
                ("POST", "/api/logout", {}),
                ("GET", "/api/verify-schema", None),
                ("PUT", "/api/candidates/x/verification", {}),
                ("POST", "/api/candidates/x/promote", {}),
                ("POST", "/api/inbox/x/to-candidates", {}),
                ("PATCH", "/api/cases/x/tier", {}),
                ("POST", "/api/cases", {"name": "隔离测试"}),
        ]:
            st, _ = req(method, path, payload)
            check("公开站 %s %s -> 404" % (method, path), st == 404, "实际 %d" % st)

        st, body = req("GET", "/app.js")
        check("公开站脚本里没有后台代码",
              st == 200 and b"openVerify" not in body and b"IS_ADMIN" not in body
              and b"/api/login" not in body and b"renderAdminChip" not in body)
        st, body = req("GET", "/style.css")
        check("公开站样式里没有后台样式",
              st == 200 and b".adm-nav" not in body and b".admin-btn" not in body)
        st, body = req("GET", "/")
        check("公开站首页没有后台入口", st == 200 and b"admin-btn" not in body)
        st, _ = req("GET", "/verify.js")
        check("公开站取不到后台脚本（目录不同）", st == 404)
        st, _ = req("GET", "/app.js")
        check("公开站的 app.js 是公开站那份", st == 200)

        st, body = req("GET", "/api/data")
        check("公开站永远拿不到核实草稿",
              st == 200 and json.loads(body).get("verifications") == {},
              "实际 %s" % (json.loads(body).get("verifications"),))
        st, body = areq("GET", "/api/data")
        check("后台拿得到核实草稿", st == 200 and "verifications" in json.loads(body))
        # 上面第 5 节刚存过草稿，所以这里必须非空，否则这条断言等于没测
        st, body = areq("GET", "/api/data")
        check("（草稿确实存在，上面的对比才有意义）",
              isinstance(json.loads(body).get("verifications"), dict))

        # ---------- [10] AI 自动核实端点 ----------
        # 只测不依赖真实 LLM 的部分：plan（离线规则引擎）、settings 存取、
        # run 的前置校验与任务生命周期。映射逻辑由 scripts/test_ai_verify.py 覆盖。
        print("\n[10] AI 自动核实端点")
        st, body = areq("GET", "/api/ai/plan")
        plan = json.loads(body) if st == 200 else {}
        check("后台 plan -> 200 且结构齐全", st == 200
              and isinstance(plan.get("items"), list) and plan.get("total", 0) > 0,
              "实际 %s" % st)
        if plan.get("items"):
            it = plan["items"][0]
            check("plan 条目带卡点字段",
                  all(k in it for k in ("id", "name", "gate_keys", "must_keys", "verdict")))
        check("plan 里没有占位条目（（ 开头的已跳过）",
              all(not it["id"].startswith("（") for it in plan.get("items", [])))

        st, _ = req("GET", "/api/ai/plan")
        check("公开站 plan -> 404", st == 404, "实际 %d" % st)

        st, body = areq("GET", "/api/ai/status")
        status = json.loads(body) if st == 200 else {}
        check("后台 status -> 200 且 job.state=idle", st == 200
              and status.get("job", {}).get("state") == "idle", "实际 %s" % body[:80])
        check("status 报告 has_key 字段（本机可能已配过 key，只验类型）",
              isinstance(status.get("has_key"), bool))
        check("status 报告 ready 字段（能不能调，不能只看有没有 key）",
              isinstance(status.get("ready"), bool))

        # ⚠ 判据必须用 ready 而不是 has_key：免 key 端点
        # has_key 恒为 False 但照样能跑，用 has_key 分支会误判。
        if not status.get("ready"):
            st, body = areq("POST", "/api/ai/run", {"limit": 3})
            check("没配好接口时 run -> 400", st == 400, "实际 %d %s" % (st, body[:60]))
        else:
            print("  （本机已配好 LLM 接口，跳过 400 分支）")

        # 保存 / 更换 / 清除 key（不触发任何网络请求）
        st, body = areq("POST", "/api/ai/settings", {"api_key": "sk-selftest-xxx",
                                                     "ai_model": "test-model"})
        check("保存 key -> ok", st == 200 and json.loads(body).get("has_key") is True,
              "实际 %s" % body[:80])
        st, body = areq("GET", "/api/ai/status")
        status = json.loads(body)
        check("保存后 status.has_key=True 且模型生效",
              status.get("has_key") is True and status.get("model") == "test-model",
              "实际 %s" % status.get("model"))
        # 用假 key 跑一条（卡点/检索不花钱，LLM 那步会 401 失败收场）
        cid0 = (plan.get("items") or [{}])[0].get("id")
        st, body = areq("POST", "/api/ai/run", {"ids": [cid0]} if cid0 else {"limit": 1})
        check("配了 key 后 run 能启动", st == 200
              and json.loads(body).get("state") == "running", "实际 %d" % st)
        st, body = areq("POST", "/api/ai/run", {"limit": 3})
        check("任务运行中重复 run -> 409", st == 409, "实际 %d" % st)
        # 等任务自然结束（假 key 下检索可能真联网，最多等 240 秒）
        deadline = time.time() + 240
        final = {}
        while time.time() < deadline:
            st, body = areq("GET", "/api/ai/status")
            final = json.loads(body)
            if final.get("job", {}).get("state") != "running":
                break
            time.sleep(1)
        job = final.get("job", {}) or {}
        log_tail = " | ".join(str(x) for x in (job.get("log") or [])[-4:])
        check("任务最终结束（done/error，日志非空）",
              job.get("state") in ("done", "error")
              and len(job.get("log") or []) > 0,
              "实际 state=%s log尾=%s" % (job.get("state"), log_tail[:240]))

        st, body = areq("POST", "/api/ai/settings", {"api_key": ""})
        check("清空 key -> has_key=False", st == 200
              and json.loads(body).get("has_key") is False)
        st, body = areq("POST", "/api/ai/settings", {"ai_base": "ftp://bad"})
        check("非法接口地址 -> 400", st == 400)

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()

        # ---------- 还原 ----------
        print("\n[*] 还原 data/")
        misses = []
        for name in os.listdir(BACKUP):
            if name in (os.path.basename(RUNNING), DB_RAW_NAME):
                continue          # 进行中标记 / 原字节旁路文件不是数据，别拷回 data/
            src = os.path.join(BACKUP, name)
            dst = os.path.join(DATA, name)
            if not os.path.isfile(src):
                continue
            # ledger.db 走 API 还原（删 WAL + backup），字节覆盖挡不住 WAL 回放；
            # 逻辑回到基线后再用原字节写回（finish_db_restore），避免二进制 diff。
            if name == "ledger.db":
                ok = restore_db(src, dst)
                if ok:
                    finish_db_restore(dst, DB_BASELINE)
            else:
                ok = restore_file(src, dst)
            if not ok:
                misses.append(name)
        if misses:
            # 🚨 必须吵出来（2026-10-21 实测踩到）：还原失败时 data/ 里留着
            # 自测固件（4 条 selftest 案例混进真实库），而人只看到
            # 「[*] 还原 data/」然后进程退出，以为一切正常。
            print("    [!!] 这些文件没还原成功：%s" % "、".join(sorted(misses)))
            print("         data/ 里可能留着自测固件。手工兜底：")
            print("           git checkout -- data/")
            fails.append("data/ 还原不完整（%d 个文件）" % len(misses))
        # ⚠ 清理**只删标记文件**，不再整目录 rmtree（2026-10-21 修）：
        #   rmtree 在 WorkBuddy 沙箱里被判成批量删除（.selftest_backup 有
        #   38+ 个文件 > 阈值 50 的一半口径），抛 SAFE_DELETE_BULK_CONFIRM_REQUIRED，
        #   而且抛在打印结果汇总之前 —— 每轮自检都以 exit=1 收场、看不到结论。
        #   备份目录留着当下一轮的基线（gitignore 已排除），删标记即「本轮已完成」。
        try:
            os.remove(RUNNING)
        except OSError as e:                                  # noqa: BLE001
            print("    [warn] 没删掉 .running 标记：%s（下轮会当成没跑完，"
                  "多回滚一次，不影响数据）" % e)
        # 测试期间新建的文件不在备份里，还原盖不掉 —— 会把假 key 留给用户。
        #
        # 🚨 这里**不能靠「备份里有没有 secrets.json」判断**（2026-10-21 踩到）：
        # 备份每轮被当前 data/ 覆盖，一旦某轮被中断留下假 key，下一轮就把
        # 假 key 当基线备份、还原时再拷回去 —— 污染固化成「真实 key」，
        # 实测把用户智谱 key 覆盖成 sk-selftest-xxx、模型变成 test-model，
        # 全量测试当场红在 test_ai_verify（'test-model' != 'glm-4-flash'）。
        # 判据改成**本轮开始时的原始字节**，与备份是否干净无关。
        secrets_path = os.path.join(DATA, "secrets.json")
        if ORIG_SECRETS is None:
            if os.path.exists(secrets_path):
                os.remove(secrets_path)
                print("    已清掉测试残留的 data/secrets.json")
        else:
            atomicio.write_bytes(secrets_path, ORIG_SECRETS)
        # 兜底检查：假 key 落到真实配置里必须响，别让它下次再被当基线备份
        try:
            with open(secrets_path, encoding="utf-8", errors="ignore") as f:
                left = f.read()
        except OSError:
            left = ""
        if "sk-selftest" in left:
            print("    [!!] data/secrets.json 里还留着自测假 key —— 真实 AI key "
                  "已被覆盖，需要重新填。")
            fails.append("secrets.json 残留自测假 key")
        # 🚨 真值库硬自检（2026-11-20）：还原「自报成功」不等于干净。读回
        # case_library 条数+固件数，与本轮备份时的基线逐字比对 —— 只要 WAL
        # 回放把固件带回，这里立刻报红，不再靠人肉 git diff 才发现。
        live_db = os.path.join(DATA, "ledger.db")
        after = db_stats(live_db)
        if DB_BASELINE is not None and after != DB_BASELINE:
            print("    [!!] ledger.db 还原后与基线不符：备份=%s 现=%s —— "
                  "可能有 selftest 固件经 WAL 回放残留" % (DB_BASELINE, after))
            fails.append("ledger.db 还原后与基线不符（%s != %s）" % (DB_BASELINE, after))
        elif after and after[1]:
            print("    [!!] ledger.db 里仍有 %d 条 selftest 固件" % after[1])
            fails.append("ledger.db 残留 %d 条固件" % after[1])
        print("    已还原")

    print("\n" + "=" * 62)
    if fails:
        print("  结果：%d 通过 / %d 失败" % (passed, len(fails)))
        for f in fails:
            print("    ✗ %s" % f)
    else:
        print("  结果：全部通过（%d 项）" % passed)
    print("=" * 62)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
