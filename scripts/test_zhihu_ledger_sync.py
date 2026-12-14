#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""zhihu_ledger_sync.fetch_published 分页回归锁（不联网，FakeApi 注入）。

锁 2026-12-14 踩的坑：服务端把每页硬限在 20 条（请求 limit=50 也只返 20），
旧代码按 `offset = page * limit` 推进，第一页 20 条后跳到 offset=50 越界拿空页，
37 条已发表只读回前 20 条 → 定时体检误报 `LIST_TRUNCATED`（17 条老稿「不可核验」）。
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import zhihu_ledger_sync as Z                                    # noqa: E402


def _raw_articles(n):
    """构造 n 条已发表（按 created 倒序，id 递减）。"""
    return [{"id": 2100000000000000000 + i, "title": "稿件 %d" % i,
             "created": 1765670400 + i} for i in range(n)]


class FakeApi(object):
    """模拟知乎 /api/v4 真实分页：每页硬限 20，带 paging.is_end / totals。"""

    PAGE_CAP = 20

    def __init__(self, articles, me_status=200, list_status=200,
                 duplicate_page=False, drop_is_end=False):
        self.articles = list(articles)
        self.me_status = me_status
        self.list_status = list_status
        self.duplicate_page = duplicate_page   # 服务端卡住重复返同一批
        self.drop_is_end = drop_is_end
        self.calls = []

    def __call__(self, method, path, host=None):
        self.calls.append(path)
        if path == "/api/v4/me":
            if self.me_status != 200:
                return self.me_status, {"error": "expired"}
            return 200, {"url_token": "99357-65"}
        if "/articles?" not in path:
            return 404, {}
        if self.list_status != 200:
            return self.list_status, {"error": "boom"}
        q = dict(kv.split("=", 1) for kv in path.split("?", 1)[1].split("&"))
        limit = int(q.get("limit", 20))
        offset = int(q.get("offset", 0))
        eff = min(limit, self.PAGE_CAP)
        page_no = offset // eff
        total = len(self.articles)
        if self.duplicate_page:
            items = self.articles[:eff] if offset == 0 else self.articles[:eff]
        else:
            items = self.articles[offset:offset + eff]
        paging = {"totals": total,
                  "is_start": offset == 0,
                  "is_end": (offset + eff >= total)}
        if self.drop_is_end:
            paging.pop("is_end")
        if not items:
            paging["is_end"] = True
        return 200, {"data": items, "paging": paging}


class TestFetchPublishedPagination(unittest.TestCase):
    def setUp(self):
        self._orig = Z.ZC.call_json

    def tearDown(self):
        Z.ZC.call_json = self._orig

    def _run(self, api, **kw):
        Z.ZC.call_json = api
        return Z.fetch_published(**kw)

    def test_all_pages_beyond_first_twenty(self):
        """37 条：请求 limit=50 服务端只返 20 → 必须按实际条数推进拿到全部 37 条。"""
        arts = _raw_articles(37)
        api = FakeApi(arts)
        tok, out = self._run(api)
        self.assertEqual(tok, "99357-65")
        self.assertEqual(len(out), 37)
        self.assertEqual(set(out), {str(a["id"]) for a in arts})
        # 只发了 2 次列表请求（offset=0 → 20），没有跳到 offset=50 拿空页
        list_calls = [c for c in api.calls if "/articles?" in c]
        self.assertEqual(len(list_calls), 2, list_calls)
        self.assertIn("offset=0", list_calls[0])
        self.assertIn("offset=20", list_calls[1])
        self.assertNotIn("offset=50", " ".join(list_calls))

    def test_exact_page_boundary_stops(self):
        """正好 20 条：is_end 为真即停，不多打一次空页。"""
        api = FakeApi(_raw_articles(20))
        _tok, out = self._run(api)
        self.assertEqual(len(out), 20)
        list_calls = [c for c in api.calls if "/articles?" in c]
        self.assertEqual(len(list_calls), 1)

    def test_is_end_flag_terminates(self):
        """is_end 缺失时靠 totals 兜底；拿空页也必须停。"""
        api = FakeApi(_raw_articles(37), drop_is_end=True)
        _tok, out = self._run(api)
        self.assertEqual(len(out), 37)
        list_calls = [c for c in api.calls if "/articles?" in c]
        self.assertEqual(len(list_calls), 2)

    def test_duplicate_ids_do_not_loop(self):
        """服务端重复返同一批（added=0）必须停，不死循环。"""
        api = FakeApi(_raw_articles(37), duplicate_page=True)
        _tok, out = self._run(api, max_pages=5)
        self.assertEqual(len(out), 20)
        list_calls = [c for c in api.calls if "/articles?" in c]
        self.assertEqual(len(list_calls), 2)

    def test_item_shape(self):
        """字段映射：title / published_ts / created / url。"""
        api = FakeApi([{"id": 2115720757552719450,
                        "title": "0 A.D.：把经典RTS重做成跨平台开源引擎",
                        "created": 1765671138}])
        _tok, out = self._run(api)
        rec = out["2115720757552719450"]
        self.assertEqual(rec["title"], "0 A.D.：把经典RTS重做成跨平台开源引擎")
        self.assertEqual(rec["url"], "https://zhuanlan.zhihu.com/p/2115720757552719450")
        self.assertEqual(rec["published_ts"], Z._ts(1765671138))
        self.assertEqual(rec["created"], 1765671138)

    def test_me_failure_raises(self):
        api = FakeApi(_raw_articles(3), me_status=401)
        with self.assertRaises(SystemExit):
            self._run(api)

    def test_list_failure_raises(self):
        api = FakeApi(_raw_articles(3), list_status=500)
        with self.assertRaises(SystemExit):
            self._run(api)


if __name__ == "__main__":
    unittest.main()
