#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发布清单：状态机 + 幂等 + 断点续传。

**为什么必须自己写这一层。** 参考的 CSDN 那套多平台发布示例把结果记在内存
数组里，`pending` 也算成功、没有重试、进程一挂全丢 —— 批量发 37 条时必然
中途断，而「到底哪几条发出去了」只能靠人肉翻草稿箱。本项目此前正是这个
状态：头条 37 条记录、草稿箱只有 35 条，kibu / pieter-levels 去哪了说不清。

所以这里的清单是**落盘**的，每条每平台一个状态，规则：

| 状态 | 含义 | 默认是否跳过 |
|---|---|---|
| `pending` | 还没发 | 否 |
| `building` | 正在生成平台稿 | 否（视为未完成，会重试） |
| `draft_saved` | 远端草稿箱已确认有它 | 是 |
| `published` | 已公开发布 | 是 |
| `failed` | 上次失败，带 attempt/error | 是（要 --retry 才重试） |
| `blocked` | 平台拦/封，改一版仍不过 | 是（终止态，需人工 reset 才重试） |

`blocked` 是 **2026-10-28 用户定的规则**落点：某平台把稿子拦下来，按
改进意见改一版仍然无效时，就该**顺延发下一篇补上**、并把被拦的稿从该
平台草稿箱剔除。它不能复用 `failed` —— `failed` 会被 `--retry` 自动重
捡，被拦的稿重捡一次还是被拦，只会把队列拖死。处置流程见
`multiplatform/blocked.py`。

写盘用「临时文件 + os.replace」原子替换：批量跑到第 20 条被 Ctrl-C 时，
前 19 条的状态不会因为半个 JSON 而全丢。
"""

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
MANIFEST = os.path.join(ROOT, "data", "publish_manifest.json")

if os.path.join(ROOT, "scripts") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
import db  # noqa: E402  SQLite 统一台账：Manifest.load/save 切到 platform_posts 表

STATES = ("pending", "building", "draft_saved", "published", "failed",
          "blocked", "deleted")
# `deleted`：平台侧文章已被删（不可恢复），台账置此态，**不自动重发**。
# 2026-11-03 归位：以前它是 JSON 里的合法值却不在状态机里，`is_done` 认不出，
# 差点把 magicslides 的今日头条稿重新发一遍。
DONE_STATES = ("draft_saved", "published", "deleted")
# 终态里「不会再自动进队列」的那些：failed 要 --retry 才回队，blocked 同理
# 但必须人工 reset —— 见模块头注释。
TERMINAL_STATES = ("published", "blocked", "deleted")


def _now():
    return time.strftime("%Y-%m-%d %H:%M")


# ---- publish_manifest.json 的唯一序列化口径 ---------------------------------
# 🚨 2026-11-30 事故「整本重刷」：11-26 之前全仓写 indent=1 + 无尾换行，
#   11-26 一个 one-off 脚本按 indent=2 + 尾换行重写了整本；而 `save()` /
#   `bilibili_publish` / `pub_reconcile` 仍在写 indent=1 ⇒ **每次单条状态
#   变更都把 4900 行文件整体重排**（实测一次 `set()` = 9836 行 diff），真实
#   改动被格式噪音淹没，评审时看不出改了什么、也不敢看。
#   现在口径只认这一处：磁盘现状 = indent=2 + sort_keys + 尾 `\n`。
#   ⛔ 别处不要自己 json.dumps(manifest)——加字段时容易顺手写出第三种格式。
MANIFEST_INDENT = 2
MANIFEST_SORT_KEYS = True
MANIFEST_TRAILING_NL = True


def dump_manifest_text(obj):
    """按唯一口径序列化 manifest（写盘前必经此函数）。"""
    text = json.dumps(obj, ensure_ascii=False, indent=MANIFEST_INDENT,
                      sort_keys=MANIFEST_SORT_KEYS)
    if MANIFEST_TRAILING_NL and not text.endswith("\n"):
        text += "\n"
    return text


def save_manifest_obj(obj, path=MANIFEST):
    """原子写 manifest：临时文件 + `os.replace`，格式走 `dump_manifest_text`。

    🚨 2026-12-19（并行发布）：临时文件名带 pid。原来固定写 `path + ".tmp"`，
    两个进程同时发布时各自往**同一个** tmp 写、再各自 `os.replace` ⇒ 可能把
    半截内容换上台账。带 pid 后互不干扰，`os.replace` 仍是原子的。
    """
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = "%s.tmp.%d" % (path, os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(dump_manifest_text(obj))
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise


def load_manifest_json(path=MANIFEST):
    """只读磁盘快照（**不**叠 db）。缺文件/坏文件当空，不连累调用方。"""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def patch_manifest_one(cid, plat, fields, path=MANIFEST):
    """单条 patch：读磁盘 → 只改 (cid, plat) → 统一口径写回。

    给「发完一篇只补自己那条账」的场景用（B站 `_mark_manifest_published`）。
    刻意**不叠 db 投影**：`_load_manifest()` 那种「JSON 底座 + db 覆盖」再整本
    dump 的写法，会把该平台所有历史漂移一起写回（2026-11-30 事故）。

    `fields` 里值为 `None` 表示删除该键。

    🚨 2026-12-19（并行发布）：整个「读-改-写」现在持有跨进程文件锁
    （`atomicio.file_lock`）。并行跑多个平台时，两个进程同时 patch 会各自
    读到自己那份快照再整本写回 —— 后写者静默吃掉先写者那条（红线 #22/#24
    的并发版）。锁粒度 = 整个 manifest，patch 都是毫秒级，串行化代价可忽略。
    """
    import atomicio
    with atomicio.file_lock(path + ".lock"):
        disk = load_manifest_json(path)
        node = dict((disk.get(cid) or {}).get(plat) or {})
        for k, v in (fields or {}).items():
            if v is None:
                node.pop(k, None)
            else:
                node[k] = v
        disk.setdefault(cid, {})[plat] = node
        save_manifest_obj(disk, path)
    return node


def _later_at(a, b):
    """两个 `YYYY-MM-DD HH:MM[:SS]` 取较晚者；相同时保留 `a`（可能带备注）。

    `at` 是**状态时点**，语义上单调不减。拿 db 的 `updated_at` 无脑覆盖
    JSON 时，历史导入的旧行会把真时点往回拨（2026-11-30 事故：11 条 at 回退）。
    """
    a = (a or "").strip()
    b = (b or "").strip()
    if not b:
        return a
    if not a:
        return b
    return b if b[:16] > a[:16] else a


# `platform_posts` 里的 state 是各平台脚本的原生叫法（draft / auditing /
# 审核中 …），Manifest 的状态机只有 STATES 那几个值。进出 db 时做一次映射，
# 免得两套词汇混在一张表里：
#   draft / auditing / 审核中  → draft_saved（草稿已进箱、或已送审 ⇒ 不会再发）
_DB_TO_MANIFEST = {
    "draft": "draft_saved",
    "draft_saved": "draft_saved",
    "auditing": "draft_saved",
    "审核中": "draft_saved",
    "published": "published",
    "pending": "pending",
    "building": "building",
    "failed": "failed",
    "blocked": "blocked",
    "deleted": "deleted",
}
# 反向：Manifest 写回 db 时用平台原生词汇（draft_saved → draft）
_MANIFEST_TO_DB = {
    "pending": "pending",
    "building": "building",
    "draft_saved": "draft",
    "published": "published",
    "failed": "failed",
    "blocked": "blocked",
    "deleted": "deleted",
}


def _norm_state(raw):
    """db 里的 state → Manifest 状态机取值。未知值原样返回（不静默吞）。"""
    s = (raw or "").strip()
    return _DB_TO_MANIFEST.get(s, s or "pending")


class Manifest:
    """{cid: {platform: {state, at, title, error, attempt}}}"""

    def __init__(self, path=MANIFEST):
        self.path = path
        self.data = {}
        # 本进程改过的 (cid, plat)；`("*", cid)` 表示整条 case 被删。
        # 只有它们会被写回快照（见 `save`）。
        self._dirty = set()
        self.load()

    def load(self):
        if self.path == MANIFEST:
            # 🚨 2026-11-06 事故：这里原来**只**从 db 投影出 4~5 个字段
            #   （state/at/title/attempt/error），`save()` 又把整本 dump 回 JSON
            #   ⇒ 一次 `mark_*` 就把 `remote_id`/`url`/`draft_id`/`published_ts`
            #   全洗掉（实测 9 条 remote_id、8 条 note/published_ts 消失，
            #   diff 549 行）。现在改成：**JSON 底座 + db 覆盖**，
            #   只覆盖状态类字段，其余原样保留。
            base = self._load_json()
            conn = db.get_conn()
            try:
                cur = conn.execute("SELECT * FROM platform_posts ORDER BY updated_at DESC")
                rows = cur.fetchall()
                if rows:
                    cols = set(rows[0].keys())
                    for r in rows:
                        cid = r["case_id"]
                        plat = r["platform"]
                        rec = dict((base.get(cid) or {}).get(plat) or {})
                        rec.update({
                            "state": _norm_state(r["state"]),
                            # ⚠ at 必须单调不减（见 `_later_at`）：这里原来直接
                            #   用 db 的 updated_at 覆盖，历史导入的旧行会让 JSON
                            #   里的真时点回退，再被 `save()` 整本落盘固化。
                            "at": _later_at(rec.get("at"),
                                            r["updated_at"] or r["published_at"]),
                            "title": r["title"] or rec.get("title", ""),
                            "attempt": r["attempt"] or 0,
                        })
                        # db 有值就带上（JSON 里没有这些字段时尤其重要）
                        for k in ("remote_id", "url", "draft_id"):
                            if k in cols and r[k]:
                                rec[k] = r[k]
                        # db.note 是多用途备注：公众号用它存 `file=<产物路径>`，
                        # 对账脚本用它写中文说明。只有真正的失败说明才该落进
                        # manifest 的 `error`；`file=` 是文件名字段，不是错误
                        # （2026-11-30：74 条 wechat 的空文件名拼出字面量
                        #  `"file="`，整本写回把 `"error": "file="` 灌进 JSON）。
                        _note = (r["note"] or "").strip() if "note" in cols else ""
                        if _note and not _note.startswith("file="):
                            rec["error"] = _note
                        base.setdefault(cid, {})[plat] = rec
                    self.data = base
                    return self
            except Exception:  # noqa: BLE001
                pass
            finally:
                db.close_conn()
        self.data = self._load_json()
        return self

    def _load_json(self):
        """JSON 底座（缺失/坏文件一律当空，不让它连累调用方）。"""
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def save(self):
        """JSON 快照落盘（原子替换）。

        ⚠ 2026-11-03 起真值在 SQLite（`platform_posts` 表）：`set()` / `remove()`
        会直接把**单条**记录写进 db，这里的 `save()` 只负责维护
        `publish_manifest.json` 快照，供仍直接读 JSON 的旧脚本兼容。
        不做「整份 dump 回 db」——那是 O(全表) 写，每 `set()` 一次就全表重刷，
        433 条案例撑不住。

        🚨 2026-11-30「整本重刷」的二次根因：即使格式对齐了，这里原来仍是
        `json.dump(self.data)`，而 `self.data` 是「JSON 底座 + db **全表**
        覆盖」。db 与 JSON 只要有一点历史漂移（实测 237 条：真发时点、补登的
        url/draft_id、对账备注），**任意一次 `set()`** 就把这几百条无关记录
        一起写进 JSON（895 行 diff）—— 评审时根本看不出「这次真改了什么」，
        也不得不把别人的改动绑进同一次提交。

        现在改为**只写 dirty**：从磁盘重新读一份底座（顺带保住别的进程刚写的
        内容），只应用本进程 `set`/`remove` 过的记录，其余一个字节都不动。
        db 与 JSON 的漂移要同步时，走 `pub_reconcile` / `import_to_db` 这类
        有明确审计意图的入口，不靠某次顺手的 `set()` 夹带。

        🚨 2026-12-19（并行发布）：「读磁盘 → 应用 dirty → 写回」整段持有跨进程
        文件锁。与 `patch_manifest_one` 同一把锁（`path + ".lock"`），并行发布时
        两个进程不会互相吃掉对方刚写的那条。
        """
        if not self._dirty:
            return
        import atomicio
        with atomicio.file_lock(self.path + ".lock"):
            disk = self._load_json()
            for key in self._dirty:
                if key[0] == "*":                       # 整条 case 被 remove
                    cid = key[1]
                    if cid in self.data:
                        disk[cid] = self.data[cid]
                    else:
                        disk.pop(cid, None)
                    continue
                cid, plat = key
                rec = (self.data.get(cid) or {}).get(plat)
                if rec is None:                         # 单平台被 remove
                    node = disk.get(cid) or {}
                    node.pop(plat, None)
                    if node:
                        disk[cid] = node
                    else:
                        disk.pop(cid, None)
                else:
                    disk.setdefault(cid, {})[plat] = dict(rec)
            save_manifest_obj(disk, self.path)
        self._dirty.clear()

    # ---- SQLite 单条落盘（真值） -------------------------------------------
    def _db_write(self, cid, plat, rec):
        """把单条 (cid, plat) 记录写进 `platform_posts`。仅对默认清单生效。

        `path` 被换成临时文件（测试注入）时不碰真库。
        """
        if self.path != MANIFEST:
            return
        conn = db.get_conn()
        try:
            try:
                st = rec.get("state") or "pending"
                db.upsert_post(conn, cid, plat, {
                    "state": _MANIFEST_TO_DB.get(st, st),
                    "remote_id": rec.get("remote_id") or "",
                    "url": rec.get("url") or "",
                    "title": rec.get("title") or "",
                    "draft_id": rec.get("draft_id") or "",
                    "attempt": int(rec.get("attempt") or 0),
                    # 🚨 published_at 是**远端发表时点**，不是「最后一次操作
                    #   时间」。原来无条件写 `at` ⇒ 每次改标题/对账都把真实
                    #   发表日改成当天。现在只在转为 published 时落一次，
                    #   其余状态传空串（`upsert_post` 会保留旧值）。
                    "published_at": (rec.get("at") or "")
                    if st == "published" else "",
                    "updated_at": rec.get("at") or "",
                    "note": rec.get("error") or rec.get("note") or "",
                })
                conn.commit()
            except Exception as e:                     # noqa: BLE001
                # db 写失败不能吞掉发布流程：JSON 快照已经落了，至少还能续跑
                sys.stderr.write("⚠ manifest 写 db 失败(%s/%s)：%s\n"
                                 % (cid, plat, e))
        finally:
            db.close_conn()

    def _db_remove(self, cid, plat=None):
        if self.path != MANIFEST:
            return
        conn = db.get_conn()
        try:
            if plat:
                conn.execute(
                    "DELETE FROM platform_posts WHERE case_id=? AND platform=?",
                    (cid, plat))
            else:
                conn.execute("DELETE FROM platform_posts WHERE case_id=?",
                             (cid,))
            conn.commit()
        except Exception as e:                         # noqa: BLE001
            sys.stderr.write("⚠ manifest 删 db 失败(%s/%s)：%s\n"
                             % (cid, plat or "*", e))
        finally:
            db.close_conn()

    # ---- 读 ---------------------------------------------------------------
    def get(self, cid, plat):
        return (self.data.get(cid) or {}).get(plat) or {}

    def state(self, cid, plat):
        return self.get(cid, plat).get("state", "pending")

    def is_done(self, cid, plat):
        return self.state(cid, plat) in DONE_STATES

    def is_published(self, cid, plat):
        return self.state(cid, plat) == "published"

    def is_blocked(self, cid, plat):
        return self.state(cid, plat) == "blocked"

    def blocked_reason(self, cid, plat):
        return self.get(cid, plat).get("error", "")

    def attempts(self, cid, plat):
        return int(self.get(cid, plat).get("attempt", 0) or 0)

    def title_of(self, cid, plat):
        return self.get(cid, plat).get("title", "")

    def error_of(self, cid, plat):
        return self.get(cid, plat).get("error", "")

    # ---- 写 ---------------------------------------------------------------
    def set(self, cid, plat, state, title="", error="", bump=False):
        if state not in STATES:
            raise ValueError("未知状态：%s" % state)
        rec = self.data.setdefault(cid, {})
        old = rec.get(plat) or {}
        # 🚨 2026-11-06 事故：这里原来是**整条重建**成 4 个键，`remote_id`/`url`/
        #   `draft_id`/`published_ts` 当场丢，而 `save()` 又是整本落盘 ⇒ 一次
        #   `mark_published` 就把全库 9 条 remote_id 洗掉（HEAD 有、工作区没有）。
        #   现在以旧记录为底，只覆盖状态类字段。
        rec[plat] = dict(old)
        rec[plat].update({
            "state": state,
            "at": _now(),
            "title": title or old.get("title", ""),
            "attempt": (int(old.get("attempt", 0) or 0) + 1)
            if bump else int(old.get("attempt", 0) or 0),
        })
        if error:
            rec[plat]["error"] = error[:300]
        elif state not in ("failed", "blocked"):
            rec[plat].pop("error", None)
        self._dirty.add((cid, plat))
        self.save()
        self._db_write(cid, plat, rec[plat])
        return rec[plat]

    def mark_pending(self, cid, plat, title=""):
        return self.set(cid, plat, "pending", title)

    def mark_building(self, cid, plat, title="", bump=False):
        return self.set(cid, plat, "building", title, bump=bump)

    def mark_draft(self, cid, plat, title=""):
        return self.set(cid, plat, "draft_saved", title)

    def mark_published(self, cid, plat, title=""):
        return self.set(cid, plat, "published", title)

    def mark_failed(self, cid, plat, error="", title=""):
        return self.set(cid, plat, "failed", title, error=error, bump=True)

    def mark_blocked(self, cid, plat, reason="", title=""):
        """被平台拦/封（改一版仍不过）→ 终止态，不再进队列。

        `reason` 必须写清平台给的原话，否则几个月后没人说得清这条为什么
        停在 blocked。
        """
        return self.set(cid, plat, "blocked", title, error=reason, bump=True)

    def remove(self, cid, plat=None):
        """--reset 用：清掉一条（或一条的全部平台）记录，强制重发。"""
        if plat:
            (self.data.get(cid) or {}).pop(plat, None)
            if not self.data.get(cid):
                self.data.pop(cid, None)
            self._dirty.add((cid, plat))
        else:
            self.data.pop(cid, None)
            self._dirty.add(("*", cid))
        self.save()
        self._db_remove(cid, plat)

    # ---- 统计 -------------------------------------------------------------
    def cids(self):
        return sorted(self.data)

    def summary(self, plats):
        out = {}
        for p in plats:
            cnt = {s: 0 for s in STATES}
            for cid in self.data:
                cnt[self.state(cid, p)] = cnt.get(self.state(cid, p), 0) + 1
            out[p] = cnt
        return out


# ---- 旧状态文件导入 -------------------------------------------------------
def import_legacy(plat, ids, as_state="draft_saved", path=None):
    """把 data/*.json 里已有的记录灌进清单，让幂等对存量生效。

    没有这一步，清单是空的 → 所有 37 条都会被当成没发过 → 一次 `--all`
    就会把整个库重新灌一遍草稿箱。

    `path` 供测试注入临时文件；默认写真清单。
    """
    m = Manifest(path) if path else Manifest()
    added = 0
    for cid in sorted(ids or ()):
        if m.is_done(cid, plat):
            continue
        m.set(cid, plat, as_state, title=m.title_of(cid, plat))
        added += 1
    return added
