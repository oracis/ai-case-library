#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""yun_draft_cdp 建草稿回归测试（2026-12-05 新建）。

钉死一个当天反复踩到的坑：**重复草稿**。
当天 easymix / 3dplotter 各有 2 条同 md5 草稿，根因是「存为草稿」第一次
点击其实已异步落库，但埋点回读 sleep 9s 太早没抓到 ⇒ 脚本补点第二次
⇒ 草稿箱两条同名。发布前只能人工回读删重，浪费整轮。

修复：补点前必须用 listDraft 接口多轮回读，确认草稿箱真的没有同标题稿，
才允许补点。本测试静态断言这一逻辑存在且在补点动作之前，不依赖浏览器。
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))


def _src():
    with open(os.path.join(HERE, "yun_draft_cdp.py"), encoding="utf-8") as f:
        return f.read()


class DraftNoDuplicate(unittest.TestCase):
    def test_recheck_before_reclick(self):
        src = _src()
        # 补点前必须有一段「复核草稿箱」逻辑，且用 _aliyun_find_draft（listDraft）
        self.assertIn("补点前用草稿箱接口复核", src,
                      "补点前没有复核草稿箱的提示")
        i_recheck = src.find("补点前用草稿箱接口复核")
        i_reclick = src.find("确无草稿，补点一次")
        self.assertGreater(i_recheck, 0, "找不到补点前复核逻辑")
        self.assertGreater(i_reclick, i_recheck,
                           "复核逻辑必须出现在补点动作之前")
        seg = src[i_recheck:i_reclick]
        self.assertIn("_aliyun_find_draft", seg,
                      "复核必须走草稿箱接口回读，不能只看埋点")
        self.assertIn("range(1, 5)", seg,
                      "复核必须多轮，不能只回读一次")

    def test_recheck_uses_draft_box_not_just_harvest(self):
        # 复核段里不能出现「_harvest_id 成功就补点」这种绕开复核的写法
        src = _src()
        i_recheck = src.find("补点前用草稿箱接口复核")
        i_reclick = src.find("确无草稿，补点一次")
        seg = src[i_recheck:i_reclick]
        self.assertNotIn("break", seg[:seg.find("if confirmed:") + 20]
                         if "if confirmed:" in seg else seg,
                         "发现草稿后不应继续走到补点")


if __name__ == "__main__":
    unittest.main()
