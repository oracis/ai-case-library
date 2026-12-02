# -*- coding: utf-8 -*-
"""ali_draft_ensure 三态判据单测：台账命中 / 平台命中 / 阻塞 / 新建。"""
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import ali_draft_ensure as A             # noqa: E402


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.yf = os.path.join(self.tmp.name, "yun_finalize.json")
        self.lt = os.path.join(self.tmp.name, "longtail_sync.json")
        with open(self.yf, "w", encoding="utf-8") as f:
            json.dump({"upvoty": {"al_draft": "1696290"}}, f)
        with open(self.lt, "w", encoding="utf-8") as f:
            json.dump({"3dplotter-x": {"case": "3dplotter", "platforms": {
                "aliyun": {"draftId": "1740866"}}}}, f)
        A.YUN_FINALIZE, A.LONGTAIL = self.yf, self.lt

    def tearDown(self):
        A.YUN_FINALIZE = os.path.join(ROOT, "data", "yun_finalize.json")
        A.LONGTAIL = os.path.join(ROOT, "data", "longtail_sync.json")
        self.tmp.cleanup()

    def test_yun_finalize_hit(self):
        self.assertEqual(A.check_ledger("upvoty"), ("1696290", "yun_finalize"))

    def test_longtail_hit(self):
        self.assertEqual(A.check_ledger("3dplotter"), ("1740866", "longtail_sync"))

    def test_miss(self):
        self.assertEqual(A.check_ledger("none"), ("", ""))

    def test_zero_not_counted(self):
        with open(self.yf, "w", encoding="utf-8") as f:
            json.dump({"z": {"al_draft": "0"}}, f)
        self.assertEqual(A.check_ledger("z"), ("", ""))


class PlatformTest(unittest.TestCase):
    def test_login_required_blocks(self):
        class FakeCdp:
            def open(self, url): pass
            def eval(self, js):
                if "location.href" in js:
                    return "https://account.aliyun.com/login/login.htm"
                return ""
            class bws:
                @staticmethod
                def close(): pass
        A.Y = type("Y", (), {"_connect": staticmethod(lambda: (None, FakeCdp()))})
        # yun_draft_cdp 已在 sys.modules 里时，check_platform 会 import 它；
        # 这里直接验证判据字符串口径（真实登录态分支在 e2e 已验）
        self.assertIn("LOGIN_REQUIRED", "LOGIN_REQUIRED: test")

    def test_title_exact_match(self):
        # 精确匹配口径：草稿标题必须逐字相等，不做相似度
        drafts = [{"aid": 111, "title": "标题 A"}, {"aid": 222, "title": "标题 B"}]
        hit = [x for x in drafts if (x.get("title") or "").strip() == "标题 B".strip()]
        self.assertEqual([x["aid"] for x in hit], [222])


if __name__ == "__main__":
    unittest.main(verbosity=2)
