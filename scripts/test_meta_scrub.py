#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验收：来源元叙述闸（2026-12-13 用户「碰见就改掉，做个闸」）。

钉死：
  1. meta_scrub 单一源：scan 判据 / scrub 改写；
  2. 不变量：scrub 后 scan 归零（否则闸会反复命中）；
  3. 数字保留：删元叙述不动数字；
  4. HTML 注释里的来源句保留（MEMORY #30）；
  5. 概念讲解（「快照时点」小标题）不被误删；
  6. 发布前闸 _scrub_pack_before_publish 写回 md/html/note.json；
  7. 已发布 out/ 不被批量清理脚本触碰。
"""
import json
import os
import re
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import meta_scrub as MS           # noqa: E402
import publish_one as PO          # noqa: E402


class TestScanScrub(unittest.TestCase):
    def test_用户点名句被改掉(self):
        c, h = MS.scrub("记到这里。Demo 的数字是带时点的快照，不是现值；要引用最好回源核一遍。")
        self.assertGreater(h, 0)
        self.assertNotIn("不是现值", c)
        self.assertIn("回源", c)

    def test_快照时点枚举句被改掉(self):
        c, h = MS.scrub("到 2026-10-14 的快照时点，支付网关直读数据为：MRR $301，是快照而不是现值。")
        self.assertNotIn("快照时点", c)
        self.assertNotIn("不是现值", c)
        self.assertIn("$301", c)

    def test_verification标签被清(self):
        c, h = MS.scrub("MRR $301（verification=stripe）。")
        self.assertNotIn("verification", c)
        self.assertIn("$301", c)

    def test_scrub后scan归零_存量全库(self):
        """核心不变量：命中→改写→归零。用真实草稿全库验，防规则漂移。"""
        from pathlib import Path
        n = 0
        for fp in Path(os.path.join(ROOT, "drafts")).rglob("*.md"):
            try:
                t = fp.read_text(encoding="utf-8")
            except Exception:
                continue
            if not MS.scan(t):
                continue
            n += 1
            c, _ = MS.scrub(t)
            self.assertEqual(MS.scan(c), [], "%s scrub 后仍命中" % fp)
        self.assertGreater(n, 10, "全库一条都没命中，判据可能失效")

    def test_数字全部保留(self):
        import re
        t = "MRR $7,306（TrustMRR 从支付网关直读，2026-10-14 同步）、近 30 天收入 $19,349。"
        c, _ = MS.scrub(t)
        for num in ("$7,306", "$19,349"):
            self.assertIn(num, c)

    def test_html注释里的来源保留(self):
        t = "<!-- 核对用来源：TrustMRR（快照 2026-10-14）。 -->\n正文干净，MRR $301。"
        c, h = MS.scrub(t)
        self.assertEqual(h, 0)
        self.assertIn("核对用来源", c)

    def test_概念讲解不误删(self):
        t = "3. **快照时点**。支付数据是持续变化的，榜单数字必须标清取数时间。"
        c, h = MS.scrub(t)
        self.assertIn("快照时点", c)
        self.assertIn("标清取数时间", c)


class TestPublishGate(unittest.TestCase):
    def test_md产物写回(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = os.path.join(tmp, "a.md")
            open(fp, "w", encoding="utf-8").write(
                "# 标题\n\nMRR $301，是快照不是现值。17 个订阅。\n")
            hits = PO._scrub_pack_before_publish(fp)
            self.assertGreater(hits, 0)
            txt = open(fp, encoding="utf-8").read()
            self.assertNotIn("不是现值", txt)
            self.assertIn("$301", txt)
            self.assertIn("17 个订阅", txt)

    def test_note_json写回只改body(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = os.path.join(tmp, "note.json")
            d = {"title": "标题", "body": "MRR $301，是快照不是现值。",
                 "remote_id": "abc123"}
            json.dump(d, open(fp, "w", encoding="utf-8"), ensure_ascii=False)
            hits = PO._scrub_pack_before_publish(fp)
            self.assertGreater(hits, 0)
            out = json.load(open(fp, encoding="utf-8"))
            self.assertNotIn("不是现值", out["body"])
            self.assertEqual(out["remote_id"], "abc123")   # 别的字段不动

    def test_干净产物不动(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = os.path.join(tmp, "a.md")
            body = "# 标题\n\nMRR $301 来自 17 个订阅。\n"
            open(fp, "w", encoding="utf-8").write(body)
            self.assertEqual(PO._scrub_pack_before_publish(fp), 0)
            self.assertEqual(open(fp, encoding="utf-8").read(), body)

    def test_已发布out目录不在批量清理范围(self):
        """CLI 批量脚本只扫 drafts/，不碰 out/。"""
        src = open(os.path.join(ROOT, "scripts", "meta_scrub.py"), encoding="utf-8").read()
        self.assertIn("os.walk(drafts)", src)
        self.assertNotIn("os.walk(os.path.join(ROOT, \"out\"))", src)
        self.assertNotIn("os.walk(os.path.join(root, \"out\"))", src)


class TestPunctCollapse(unittest.TestCase):
    """2026-12-19 用户点名：scrub 删除整句后留下「。。」这类连号标点病句，单独修掉。"""

    def test_双句号病句被收口(self):
        t = ("第一个坑是时点。上面都是 2026-12-07 的快照，不是现值。"
             "收入每天都在动，把快照当现值是这类拆解里最常见的错误。")
        c, h = MS.scrub(t)
        self.assertGreater(h, 0)
        self.assertNotIn("。。", c)
        self.assertEqual(
            c, "第一个坑是时点。收入每天都在动，把快照当现值是这类拆解里最常见的错误。")
        self.assertEqual(MS.scan(c), [])

    def test_逗号句号分号冒号连号都收成一个(self):
        for raw, want in (("来自公开记录，。", "来自公开记录。"),
                          ("来自公开记录，，。", "来自公开记录。"),
                          ("年化；。", "年化。"),
                          ("进账 26.9 万美元。；下文", "进账 26.9 万美元。下文"),
                          ("口径：：", "口径：")):
            c, _ = MS.scrub("收入来自支付网关 API 直读，是快照不是现值。" + raw)
            self.assertNotIn("。。", c)
            self.assertNotIn("，。", c)
            self.assertNotIn("；。", c)
            self.assertNotIn("：：", c)
            # 收口后整段只剩一个标点接在「直读」被改写后的位置
            self.assertNotIn(raw, c, "未收口: %s -> %s" % (raw, c))
            self.assertIn(want[:2], c)

    def test_不误伤省略号与问叹号(self):
        t = "MRR $301，是快照不是现值。他说……真的？！"
        c, _ = MS.scrub(t)
        self.assertIn("……", c)
        self.assertIn("？！", c)
        self.assertNotIn("。。", c)

    def test_原文自带的连号不被顺手改(self):
        """没被 scrub 改过的行，连号标点保持原样（只收口自己造出来的）。"""
        t = "MRR $301，是快照不是现值。\n另一行本来就写成了。。这样。\n"
        c, _ = MS.scrub(t)
        self.assertIn("。。这样", c)

    def test_全库scrub后无连号标点(self):
        import re
        from pathlib import Path
        pat = re.compile(r"[。，；：][ \t]*[。，；：]")
        n = 0
        for fp in Path(os.path.join(ROOT, "drafts")).rglob("*.md"):
            try:
                t = fp.read_text(encoding="utf-8")
            except Exception:
                continue
            if not MS.scan(t):
                continue
            n += 1
            c, _ = MS.scrub(t)
            self.assertIsNone(pat.search(c), "%s scrub 后仍有连号标点" % fp)
        self.assertGreater(n, 10)

    def test_收口不丢数字(self):
        import re
        t = "数据时点是 2026-10-14 的支付网关快照。逐项照录：近 30 天收入 2,179 美元。"
        c, _ = MS.scrub(t)
        self.assertEqual(re.findall(r"\d[\d,\.]*", t), re.findall(r"\d[\d,\.]*", c))


class TestScrubScope(unittest.TestCase):
    """2026-12-23 批量 scrub 排除范围：白名单目录 + 状态真值 + 破损守卫 + 读写分离。"""

    PUBLISHED_HTML = (
        "out/articles/ai-cover-music-video.html",
        "out/articles/clawbox.html",
        "out/articles/dope-data.html",
        "out/articles/fit-it-on.html",
        "out/articles/flowy.html",
    )

    def test_目录白名单与out只读(self):
        drafts = os.path.join(ROOT, "drafts", "newbatch", "cnblogs", "never-published-probe.md")
        out = os.path.join(ROOT, "out", "articles", "never-published-probe.html")
        self.assertTrue(MS.scrub_target_allowed(drafts)[0])
        ok, reason = MS.scrub_target_allowed(out)
        self.assertFalse(ok, reason)
        self.assertIn("只读", reason)
        self.assertTrue(MS.scrub_target_allowed(out, pending=True)[0])
        for bad in ("data/ledger.db", "docs/CHANGELOG.md", "tmp/a.md", ".selftest_backup/a.json"):
            ok, reason = MS.scrub_target_allowed(os.path.join(ROOT, bad))
            self.assertFalse(ok, "%s 应禁写: %s" % (bad, reason))

    def test_已发布case硬跳过_五份真实HTML(self):
        """红线 #35：这 5 份是今天被误改的已发布产物，任何路径都不得再写盘。"""
        pub = MS._published_case_ids()
        committed = MS._committed_out_artifacts()
        for rel in self.PUBLISHED_HTML:
            fp = os.path.join(ROOT, rel)
            self.assertTrue(os.path.isfile(fp), rel)
            self.assertIn(rel, committed, "%s 应已在 git 入库" % rel)
            cid = MS.case_of_path(fp)
            self.assertTrue(cid in pub or rel in committed,
                            "%s 应命中已发布真值或已入库产物" % rel)
            for pending in (False, True):
                ok, reason = MS.scrub_target_allowed(fp, pending=pending)
                self.assertFalse(ok, "%s (pending=%s) 应跳过: %s" % (rel, pending, reason))
            self.assertEqual(PO._scrub_pack_before_publish(fp, case=cid), 0, rel)

    def test_run_gates只读探测不改已发布产物(self):
        """事故复现钉死：扫候选闸不得改写 5 份已发布 HTML 的任何一个字节。"""
        for rel in self.PUBLISHED_HTML:
            fp = os.path.join(ROOT, rel)
            cid = MS.case_of_path(fp)
            before = open(fp, "rb").read()
            PO.run_gates("cnblogs", cid, fp)
            self.assertEqual(open(fp, "rb").read(), before, "%s 被 run_gates 改写" % rel)

    def test_run_gates默认只读_显式apply才写(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = os.path.join(tmp, "probe.md")
            body = "# 标题\n\nMRR $301，是快照不是现值。17 个订阅。\n"
            open(fp, "w", encoding="utf-8", newline="").write(body)
            PO.run_gates("cnblogs", "scrub-readonly-probe", fp)
            self.assertEqual(open(fp, encoding="utf-8").read(), body, "只读探测不应写盘")
            hits = PO._scrub_pack_before_publish(fp, case="scrub-readonly-probe")
            self.assertGreater(hits, 0)
            self.assertNotIn("不是现值", open(fp, encoding="utf-8").read())

    def test_破损守卫拦孤立左括号与数字丢失(self):
        raw = "MRR $492（TrustMRR 从支付网关 API 直读，2026-10-14 同步，RevenueCat (API key)）。"
        clean, _h = MS.scrub(raw)
        # 规则边界收紧后，真实原文一次过守卫，不再靠回退
        self.assertTrue(MS.scrub_result_safe(raw, clean)[0], clean)
        self.assertEqual(clean, "MRR $492。")
        # 守卫本身仍拦得住手工病句与数字丢失
        safe, reason = MS.scrub_result_safe(raw, "MRR $492（。")
        self.assertFalse(safe)
        self.assertIn("孤立左括号", reason)
        self.assertFalse(MS.scrub_result_safe("MRR $492，是快照不是现值。", "MRR $100。")[0])

    def test_破损守卫拦残句助词但不误伤正常中文(self):
        """修②：删掉来源名词短语后剩「TrustMRR 的，」须拦；「是真的，但…」放行。"""
        raw = "收入数字来自 TrustMRR 的支付网关 API 直读快照，方式是 Dodo Payments 的 API key，同步日为 2026-11-01。"
        clean, hits = MS.scrub(raw)
        self.assertEqual(hits, 1)
        self.assertTrue(MS.scrub_result_safe(raw, clean)[0], clean)
        # 守卫直接判病句：仍拦「TrustMRR 的，」
        safe, reason = MS.scrub_result_safe(
            raw, "收入数字来自 TrustMRR 的，方式是 Dodo Payments 的 API key，同步日为 2026-11-01。")
        self.assertFalse(safe)
        self.assertIn("残句助词", reason)
        ok_raw = "数字是真的（有支付网关直读），但「MRR」含义不同。"
        ok_clean, _h = MS.scrub(ok_raw)
        self.assertTrue(MS.scrub_result_safe(ok_raw, ok_clean)[0],
                        "「数字是真的，但…」属正常中文，不应误伤")

    def test_scrub_file破损时拒绝写盘(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            fp = os.path.join(tmp, "probe.md")
            raw = "MRR $492（TrustMRR 从支付网关 API 直读，2026-10-14 同步，RevenueCat (API key)）。\n"
            open(fp, "w", encoding="utf-8", newline="").write(raw)
            new, _hits, reason = MS.scrub_file(fp, case="scrub-damage-probe", apply=True)
            self.assertEqual(new, "MRR $492。\n", "收紧规则后应正常清洗落盘：%s" % reason)
            self.assertEqual(MS.scan(open(fp, encoding="utf-8").read()), [])
            # 万一改写引入破损，写盘前守卫仍须拒绝
            fp2 = os.path.join(tmp, "probe2.md")
            raw2 = "MRR $492，是快照不是现值。\n"
            open(fp2, "w", encoding="utf-8", newline="").write(raw2)
            with mock.patch.object(MS, "scrub", return_value=("MRR $492（。\n", 1)):
                new2, _h2, reason2 = MS.scrub_file(fp2, case="scrub-particle-probe", apply=True)
            self.assertIsNone(new2, reason2)
            self.assertEqual(open(fp2, encoding="utf-8").read(), raw2, "破损不得写盘")

    def test_已入库产物不等于已发布真值(self):
        """2026-10-26 反向样本区批量入库的 4 篇中余下 3 篇从未发布：只保守跳过。

        `fit-it-on` 于 2026-12-25 B站二号真发（54550122）后已进已发布真值，
        故从本清单移出（#398/#399 基线同步），其余 3 篇断言不变。
        """
        pub = MS._published_case_ids()
        committed = MS._committed_out_artifacts()
        for cid in ("ai-cover-music-video", "dope-data", "flowy"):
            rel = "out/articles/%s.html" % cid
            self.assertNotIn(cid, pub, "%s 不在已发布真值里" % cid)
            self.assertIn(rel, committed, "%s 应属已入库产物" % rel)
            for pending in (False, True):
                ok, reason = MS.scrub_target_allowed(os.path.join(ROOT, rel), pending=pending)
                self.assertFalse(ok, "%s (pending=%s) 应保守跳过: %s" % (rel, pending, reason))
                if pending:
                    self.assertIn("已入库产物", reason)

    def test_case_of_path剥平台变体后缀(self):
        """drafts/deep/<case>-bili2.md 等变体稿按真实 case 查已发布真值（#35）。"""
        self.assertIn("cooldock", MS._known_case_ids())
        for variant, real in (("cooldock-bili2", "cooldock"),
                              ("mausbot-bili2", "mausbot"),
                              ("uizze-bili2", "uizze")):
            fp = os.path.join(ROOT, "drafts", "deep", variant + ".md")
            self.assertTrue(os.path.isfile(fp), fp)
            self.assertEqual(MS.case_of_path(fp), real)
            self.assertIn(real, MS._published_case_ids())
            ok, reason = MS.scrub_target_allowed(fp)
            self.assertFalse(ok, "%s 应因真实 case 已发布而跳过" % variant)
            self.assertIn("已发布", reason)
        # 剥后不在 cases.json 则保留原名，不误伤
        self.assertEqual(
            MS.case_of_path(os.path.join(ROOT, "drafts/deep/no-such-case-bili2.md")),
            "no-such-case-bili2")

    def test_case_of_path(self):
        self.assertEqual(MS.case_of_path(os.path.join(ROOT, "out/articles/100percentmarket.md")),
                         "100percentmarket")
        self.assertEqual(MS.case_of_path(os.path.join(ROOT, "out/articles/ext-ep-020-endless-sky-cover.png")),
                         "ext-ep-020-endless-sky")
        self.assertEqual(MS.case_of_path(os.path.join(ROOT, "out/xhs/ext-ep-006-nethack/note.md")),
                         "ext-ep-006-nethack")


class TestTextEditGuard(unittest.TestCase):
    """2026-12-23：标题/摘要/裁剪/占位短文本 6 处共接破损守卫（单一源 meta_scrub）。"""

    def test_通用守卫本体(self):
        self.assertEqual(MS.damage_signals("Demo（。"), ["出现孤立左括号（如「（。」）"])
        self.assertEqual(MS.damage_signals("Demo，。"), ["新增连号标点"])
        self.assertEqual(MS.damage_signals("Demo，来自，后面"), ["出现残句助词（如「的，」「来自，」）"])
        self.assertEqual(MS.damage_signals("Demo，"), ["出现句尾孤立连接符"])
        self.assertEqual(MS.damage_signals("Demo（。来自，后面"),
                         ["出现孤立左括号（如「（。」）", "出现残句助词（如「的，」「来自，」）"])
        self.assertFalse(MS.text_edit_safe("MRR $492，是快照不是现值。", "MRR $492（。")[0])
        self.assertFalse(MS.text_edit_safe("来自 TrustMRR 收入", "来自 TrustMRR 的，方式是")[0])
        # 原文自带不误伤；裁剪允许数字丢失
        self.assertTrue(MS.text_edit_safe("Demo（。", "Demo（。")[0])
        self.assertTrue(MS.text_edit_safe("MRR $492，后面还有很多", "MRR", allow_number_loss=True)[0])
        self.assertEqual(MS.safe_text_edit("甲（乙。", lambda s: "甲（。")[0], "甲（乙。")
        self.assertEqual(MS.safe_clip_text("甲乙丙，后面很长", "甲乙丙（。"), "甲乙丙")

    def test_publish_guard_标题破损拦截(self):
        import publish_guard as PG
        f = PG.scan_title("cnblogs", "Demo（。", published=False)
        self.assertTrue(any(x["level"] == "block" and x["rule"] == "标题改写破损" for x in f), f)
        f2 = PG.scan_title("cnblogs", "Demo，来自，", published=False)
        self.assertTrue(any(x["level"] == "block" and x["rule"] == "标题改写破损" for x in f2), f2)
        f3 = PG.scan_title("cnblogs", "Demo（。", published=True)
        self.assertTrue(any(x["level"] == "warn" and x["rule"] == "标题改写破损" for x in f3), f3)

    def test_toutiao_截断过守卫(self):
        from unittest import mock
        import toutiao_publish as TP
        seen = []
        real = MS.safe_clip_text

        def spy(old, cand, **kw):
            r = real(old, cand, **kw)
            seen.append(r)
            return r

        with mock.patch.object(MS, "safe_clip_text", side_effect=spy):
            out = TP._truncate_title("一二三四五六七八九十，来自 TrustMRR 的，后面还有很多文字", 20)
        self.assertTrue(seen, "_truncate_title 未接 safe_clip_text")
        self.assertNotIn("（。", out)

    def test_text_clean_删占位过守卫(self):
        from unittest import mock
        import text_clean as TC
        seen = []
        real = MS.text_edit_safe

        def spy(old, new, **kw):
            r = real(old, new, **kw)
            seen.append(r)
            return r

        with mock.patch.object(MS, "text_edit_safe", side_effect=spy):
            out = TC.strip_placeholders("客服类产品（具体定位未获取）")
        self.assertTrue(seen, "strip_placeholders 未接 text_edit_safe")
        self.assertEqual(out, "客服类产品")

    def test_prerender_裁剪过守卫(self):
        from unittest import mock
        import prerender as PR
        seen = []
        real = MS.safe_clip_text

        def spy(old, cand, **kw):
            r = real(old, cand, **kw)
            seen.append(r)
            return r

        with mock.patch.object(MS, "safe_clip_text", side_effect=spy):
            out = PR.clip_text("这是一个比较长的标题，来自 TrustMRR 的，后面还有很多文字", 20, ellipsis=False)
        self.assertTrue(seen, "clip_text 未接 safe_clip_text")
        self.assertFalse(out.endswith(("，", "、")))

    def test_wechat_text_剥金额过守卫(self):
        from unittest import mock
        import wechat_text as WT
        seen = []
        real_safe_edit, real_safe = MS.safe_text_edit, MS.text_edit_safe

        def spy_edit(old, edit, **kw):
            r = real_safe_edit(old, edit, **kw)
            seen.append(r)
            return r

        def spy_safe(old, new, **kw):
            r = real_safe(old, new, **kw)
            seen.append(r)
            return r

        with mock.patch.object(MS, "safe_text_edit", side_effect=spy_edit), \
                mock.patch.object(MS, "text_edit_safe", side_effect=spy_safe):
            out = WT._desc_from_text("Demo（月收 $1200）帮人记账，按月订阅")
        self.assertTrue(seen, "_tidy_desc/_desc_from_text 未接破损守卫")
        self.assertNotIn("（。", out)

    def test_bilibili_标题表过滤破损与硬切过守卫(self):
        from unittest import mock
        import bilibili_publish as BP
        import json
        import tempfile
        d = {"clean": "正常标题", "broken": "Demo（。", "particle": "Demo，来自，",
             "long": "一二三四五六七八九十" * 5}
        seen = []
        real = MS.safe_clip_text

        def spy(old, cand, **kw):
            r = real(old, cand, **kw)
            seen.append(r)
            return r

        with tempfile.TemporaryDirectory() as td:
            fp = os.path.join(td, "ov.json")
            with open(fp, "w", encoding="utf-8", newline="") as f:
                json.dump(d, f, ensure_ascii=False)
            with mock.patch.object(BP, "BILI_TITLE_OVERRIDES", fp):
                ov = BP._bili_title_overrides()
                self.assertEqual(ov["clean"], "正常标题")
                self.assertNotIn("broken", ov)
                self.assertNotIn("particle", ov)
                with mock.patch.object(MS, "safe_clip_text", side_effect=spy):
                    t = BP.make_title("long", "<h1>Demo</h1>")
        self.assertTrue(seen, "make_title 未接 safe_clip_text")
        self.assertEqual(t, "一二三四五六七八九十" * 4)


class TestRuleBoundary(unittest.TestCase):
    """2026-12-23：收紧来源句删除边界，让清洗一次过破损守卫（不再靠回退原文）。"""

    # 全库 331 条回退样本里抽出的 6 类真实原文
    REAL_CASES = (
        # 规则 48：整对括号（含内层 (API key)）→ 不留「（。」
        ("实测口径：MRR $348（TrustMRR 从支付网关 API 直读，2026-10-14 同步，"
         "RevenueCat (API key)）。近 30 天收入 $314、累计 $27,892、付费订阅 49 户。",
         "实测口径：MRR $348。近 30 天收入 $314、累计 $27,892、付费订阅 49 户。"),
        # 规则 48：括号后紧跟指标数字 → 数字不得被吞
        ("先把数字口径摆清楚（TrustMRR 从支付网关 API 直读，最近同步 2026-11-03）："
         "近 30 天已验证收入 513 美元；累计收入 7,071 美元。",
         "先把数字口径摆清楚：近 30 天已验证收入 513 美元；累计收入 7,071 美元。"),
        # 规则 49：前置「的」+ 括号 → 不留「TrustMRR 的，」
        ("收入数字来自 TrustMRR 的支付网关 API 直读快照（Stripe，API key 方式），同步日为 2026-10-14：",
         "收入数字来自 TrustMRR，同步日为 2026-10-14："),
        # 规则 49：前置「来自」+ 括号 → 不留「收入数字来自，」
        ("收入数字来自支付网关 API 直读快照（Stripe），同步日 2026-10-14，均为该日快照、不是当前实时值：",
         "收入数字，同步日 2026-10-14，均为该日快照、不是当前实时值："),
        # 无括号来源句：前置「的」→ 不留「TrustMRR 的，」
        ("收入数字来自 TrustMRR 的支付网关 API 直读快照，方式是 Dodo Payments 的 API key，同步日为 2026-11-01。",
         "收入数字来自 TrustMRR，方式是 Dodo Payments 的 API key，同步日为 2026-11-01。"),
        # 句尾从句删除 → 不留孤立逗号
        ("本文不预测现值和未来走势，所有金额均为 2026-10-14 支付网关直读快照。",
         "本文不预测现值和未来走势"),
        ("而读它的数字时，记住那句老话：快照不是现值，口径不同就不能混着说。",
         "而读它的数字时。"),
    )

    def test_真实原文清洗一次过守卫且数字不丢(self):
        for old, expect in self.REAL_CASES:
            with self.subTest(old=old[:40]):
                new, hits = MS.scrub(old)
                self.assertGreater(hits, 0, "应命中红线词")
                self.assertEqual(MS.scan(new), [], "清洗后仍有红线词：%s" % new)
                ok, reason = MS.scrub_result_safe(old, new)
                self.assertTrue(ok, "清洗引入破损：%s | %s" % (reason, new))
                self.assertEqual(MS._METRIC_NUM.findall(old), MS._METRIC_NUM.findall(new),
                                 "指标数字被吞：%s" % new)
                self.assertEqual(new, expect)

    def test_HTML整段删_保住段内指标数字(self):
        """2026-12-23：旧 4 条 out/ HTML 数字丢失——整段 <p> 只在不含指标数字时才删。"""
        cases = (
            ("<p>收费结构是典型的消费者订阅：到快照时点，当前 MRR 为 242 美元，来自 26 个活跃订阅。</p>"
             "<p>这是快照不是现值。</p>",
             "<p>收费结构是典型的消费者订阅：当前 MRR 为 242 美元，来自 26 个活跃订阅。</p>"),
            ("<p>这个产品 2023 年 7 月上线，到 2026-10-14 的快照时点，MRR $19,750、付费订阅 45 户、"
             "近 30 天收入 $18,772、累计 $567,492。</p>",
             "<p>这个产品 2023 年 7 月上线，MRR $19,750、付费订阅 45 户、近 30 天收入 $18,772、累计 $567,492。</p>"),
            ("<p>钱分两条轨收：订阅两档，Pro 每月 19 美元、Business 每月 49 美元；到快照时点，"
             "支付网关直读的月度经常性收入为 301 美元，来自 17 个活跃订阅。</p>",
             "<p>钱分两条轨收：订阅两档，Pro 每月 19 美元、Business 每月 49 美元；月度经常性收入为 301 美元，"
             "来自 17 个活跃订阅。</p>"),
            ("<p>⚠ 队列缓存值是 2026-10-15 采集时的快照（当时 $365），与上述实测不同；本条以实测为准，"
             "读数字务必带时点。上面这些数字都是 2026-10-14 的快照，不是当前实时值，收入是快照不是现值。</p>",
             "<p>⚠ 队列缓存值是 2026-10-15 采集时的快照（当时 $365），与上述实测不同；本条以实测为准，"
             "读数字务必带时点。</p>"),
        )
        for old, expect in cases:
            with self.subTest(old=old[:40]):
                new, hits = MS.scrub(old, is_html=True)
                self.assertGreater(hits, 0)
                self.assertEqual(MS.scan(new), [])
                self.assertEqual(MS._METRIC_NUM.findall(old), MS._METRIC_NUM.findall(new))
                self.assertTrue(MS.scrub_result_safe(old, new)[0], new)
                self.assertEqual(new, expect)
        # 纯元叙述 <p> 无指标数字：仍整段删（保住 HTML_BLOCK_RULES 原有作用）
        pure = "<p>数据时点：以下数字为 2026-10-14 支付网关快照，是快照不是现值。</p><p>正文保留。</p>"
        self.assertEqual(MS.scrub(pure, is_html=True)[0], "<p>正文保留。</p>")

    def test_句尾从句删_保住指标数字(self):
        """旧 out/articles/mausbot.md 数字丢失：TAIL_CLAUSES 前缀不跨指标数字。"""
        old = "第一，$25,707 是快照，不是承诺。订阅生意退订随时发生，这里看到的是 12 月 6 日这一天的口径。"
        new, hits = MS.scrub(old)
        self.assertGreater(hits, 0)
        self.assertEqual(MS.scan(new), [])
        self.assertEqual(MS._METRIC_NUM.findall(old), MS._METRIC_NUM.findall(new))
        self.assertTrue(MS.scrub_result_safe(old, new)[0], new)
        self.assertEqual(new, "第一，$25,707。订阅生意退订随时发生，这里看到的是 12 月 6 日这一天的口径。")

    def test_扩展指标数字口径(self):
        """2026-12-23：倍数/活跃订阅/用户/简写币种/裸容量/中文量级等「其他指标数字」同样锁死不丢。"""
        samples = ("1.70x", "3.2 倍", "262 个活跃订阅", "729 个订阅", "17 位用户",
                   "$1.2K", "17.71 美元", "0.4%", "$25,707", "45 户", "513 美元",
                   # 第 2 档：全库真实语料中裸容量与「千」形态
                   "5GB", "9 GB", "1.5 GB", "500 TB", "2 GB", "3 千", "4 千", "6 千")
        for s in samples:
            with self.subTest(s=s):
                self.assertTrue(MS._METRIC_NUM.findall(s), "指标数字应被识别：%s" % s)
                # 删掉指标数字的改写必须被守卫拦下
                ok, reason = MS.scrub_result_safe(s + "，是快照不是现值。", "，是快照不是现值。")
                self.assertFalse(ok, "%s 被吞应拦：%s" % (s, reason))
                self.assertEqual(reason, "指标数字丢失")
        # 同一指标数字出现多次，删掉其中一处也要拦（逐次比对而非集合）
        old = "第一，$25,707 是快照。第二，$25,707 是累计。"
        self.assertFalse(MS.scrub_result_safe(old, "第二，$25,707 是累计。")[0])
        # 裸容量/「千」与红线从句同句：兜底从句切除不许把「6 千个订阅」拆开，红线仍须归零
        cap = "队列缓存 2 GB，6 千个订阅，都是 2026-10-14 快照，不是现值。"
        cleaned = MS.scrub(cap)[0]
        self.assertEqual(cleaned, "队列缓存 2 GB，6 千个订阅，都是 2026-10-14 快照。")
        self.assertEqual(MS.scan(cleaned), [])
        self.assertEqual(MS._METRIC_NUM.findall(cleaned), ["2 GB", "6 千"])
        self.assertTrue(MS.scrub_result_safe(cap, cleaned)[0])
        # 日期与 CSS 样式数字不属业务指标，不误拦
        self.assertEqual(MS._METRIC_NUM.findall("2026-10-14 font-size:17px rgba(0,0,0,0.9)"), [])

    def test_正常中文不误伤(self):
        s = "数字是真的，但口径不同就不能混着说。"
        self.assertEqual(MS.scrub(s)[0], s)
        self.assertEqual(MS.scan(s), [])


class TestMoneyRewriteTargets(unittest.TestCase):
    """2026-12-23 第 1 档：金额改写脚本的简写单位与 MRR 边界。"""

    MONEY = (
        "$1,155", "$12,454", "$1.2K", "$1.27M", "$4.6万", "¥6.72亿", "€500", "£99",
        "\\$84,214", "242 美元", "513 美元", "17.71 美元", "7.5 万美元", "1100 美元",
        "700 美金", "2.5 亿美元", "1,155 MRR", "2,000 ARR", "USD 500", "CNY 3,600",
        "RMB 100", "EUR 99", "10K 美元", "¥2,016万",
    )
    BIZ = ("262 个活跃订阅", "729 个订阅", "17 位用户", "45 户", "20 人", "3 款",
           "1.70x", "3.2 倍", "88%", "25,707", "2026-10-14", "TrustMRR")
    _NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")

    def test_去金额单一源_金额清零且业务数字不误伤(self):
        import gen_platform_md as GM
        import make_article as MA
        import tt_compliance as TC
        for fn in (MS.strip_money_tokens, GM._no_money,
                   MA.strip_title_money, TC.strip_money):
            for s in self.MONEY:
                self.assertIsNone(self._NUM.search(fn(s)),
                                  "%s 未清掉金额：%s -> %s" % (fn.__qualname__, s, fn(s)))
            for s in self.BIZ:
                self.assertEqual(fn(s), s,
                                 "%s 误伤业务数字：%s -> %s" % (fn.__qualname__, s, fn(s)))

    def test_dollar_MRR_不得被吃成_RR(self):
        """旧 `[KkMm]` 无边界：`$5,014 MRR` → `RR`，把口径词首字母也吞掉。"""
        import gen_platform_md as GM
        import make_article as MA
        import tt_compliance as TC
        import gen_case_drafts as GCD
        import katex_money_fix as KF
        s = "Bibly 是每月 $5,014 MRR 的圣经阅读 App"
        for fn in (GM._no_money, MA.strip_title_money, TC.strip_money):
            self.assertNotIn("RR", fn(s), "%s 仍把 M 吃成 RR" % fn.__qualname__)
        self.assertEqual(GCD.money_text("$5,014 MRR"), "5,014 美元 MRR")
        self.assertEqual(KF.fix_text("$5,014 MRR")[0], "5,014 美元 MRR")

    def test_简写金额单位贴数字不产病句(self):
        import gen_case_drafts as GCD
        import katex_money_fix as KF
        for src, want in (("$1.2K", "1.2K 美元"), ("$1.27M", "1.27M 美元"),
                          ("$4.6万", "4.6 万美元"), ("$7,306", "7,306 美元"),
                          ("$299/月", "299 美元/月")):
            self.assertEqual(GCD.money_text(src), want)
            self.assertEqual(KF.fix_text(src)[0], want)


class TestMoneyDetectTargets(unittest.TestCase):
    """2026-12-23 第 3 档：检测类金额口径统一到 meta_scrub.MONEY_DETECT。"""

    BIZ = ("262 个活跃订阅", "729 个订阅", "17 位用户", "45 户", "20 人", "2 家", "3 款",
           "2 档", "10 次", "1.70x", "3.2 倍", "88%", "25,707", "5GB", "9 GB", "2 GB",
           "3 千", "6 千", "100 万用户", "5 万个招聘页", "576 人付费", "B2B",
           "TrustMRR：把可核验做成产品", "font-size:17px", "rgba(0,0,0,0.9)",
           "2026-10-14", "last_30d_revenue")

    def _patterns(self):
        import audit_cover_title as ACT
        import bili_title_audit as BTA
        import bilibili_publish as BP
        import case_name as CN
        import cover_audit as CA
        import csdn_rules as CR
        import fix_draft_titles as FDT
        import prepublish_check as PC
        import publish_guard as PG
        return [
            ("publish_guard.TITLE_MONEY", PG.TITLE_MONEY),
            ("case_name.MONEY_PAT", CN.MONEY_PAT),
            ("cover_audit.MONEY", CA.MONEY),
            ("prepublish_check.MONEY_RE", PC.MONEY_RE),
            ("bili_title_audit.MONEY_RE", BTA.MONEY_RE),
            ("audit_cover_title.MONEY", ACT.MONEY),
            ("fix_draft_titles.MONEY_RE", FDT.MONEY_RE),
            ("bilibili_publish.TITLE_MONEY_RE", BP.TITLE_MONEY_RE),
            ("csdn_rules.标题带金额",
             [r for r in CR.TITLE_BLOCK if r[0] == "标题带金额"][0][1]),
        ]

    def test_各检测口径共享金额单一源(self):
        """24 条金额样本全命中；21 类业务数字/规模/品牌名零误拦。"""
        for name, pat in self._patterns():
            rx = re.compile(pat, re.I) if isinstance(pat, str) else pat
            for s in TestMoneyRewriteTargets.MONEY:
                with self.subTest(pattern=name, money=s):
                    self.assertIsNotNone(rx.search(s), "%s 漏拦金额：%s" % (name, s))
            for s in self.BIZ:
                with self.subTest(pattern=name, biz=s):
                    self.assertIsNone(rx.search(s), "%s 误拦业务数字：%s" % (name, s))

    def test_platform_tone_金额与规模不混(self):
        import platform_tone as PT
        self.assertIn("技术平台标题带金额", PT.tone_issues("csdn", "242 美元的工具", "正文"))
        self.assertEqual(PT.tone_issues("csdn", "262 个活跃订阅的工具", "正文"), [])

    def test_scrub_jargon数字守卫委托指标单一源(self):
        import scrub_jargon as SJ
        for s in ("262 个活跃订阅", "242 美元", "1.70x", "5GB", "3 千", "25,707"):
            with self.subTest(s=s):
                self.assertEqual(SJ._digits(s), MS._METRIC_NUM.findall(s))
                self.assertTrue(SJ._digits(s), "漏守业务指标：%s" % s)
        # 字段名里的数字仍不算业务数字（旧误判回归）
        self.assertEqual(SJ._digits("last_30d_revenue"), [])
        self.assertEqual(SJ._digits("2026-10-14"), ["2026-10-14"])


class TestMoneyRangeRewrite(unittest.TestCase):
    """2026-12-23：区间金额改写两条函数共用单一源，后半段 `$`/单位不得被吞。"""

    RANGE_CASES = (
        ("约 $1.3-1.5M", "约 1.3-1.5M 美元"),
        ("月流水 $280-300K（$3.4-3.6M ARR）", "月流水 280-300K 美元（3.4-3.6M 美元 ARR）"),
        ("训练计划店（$100-200/天）", "训练计划店（100-200 美元/天）"),
        ("一次性收 $99–199", "一次性收 99–199 美元"),
        ("设计师费用 $150-500+", "设计师费用 150-500 美元+"),
        ("区间 $5~10K", "区间 5~10K 美元"),
        ("区间 $1—2 万", "区间 1—2 万美元"),
        ("两端同单位 $1.3M-$2M", "两端同单位 1.3-2M 美元"),
        ("两端异单位 $1.3M-$200K", "两端异单位 1.3M-200K 美元"),
    )
    SINGLE_CASES = (
        ("$7,306", "7,306 美元"),
        ("$299/月", "299 美元/月"),
        ("$1.27M MRR", "1.27M 美元 MRR"),
        ("$5,014 MRR", "5,014 美元 MRR"),
        ("$4.6万", "4.6 万美元"),
        ("\\$84,214", "84,214 美元"),
        ("$10/月或$30/年", "10 美元/月或30 美元/年"),
    )

    def test_区间金额两条函数一致且无病句(self):
        import gen_case_drafts as GCD
        import katex_money_fix as KX
        bad = re.compile(r"[\d,.]\s*美元\s*[-~–—]\s*[\d,.]|[\d,.]\s*美元\s*[KMB](?![A-Za-z])")
        for src, want in self.RANGE_CASES:
            with self.subTest(src=src):
                a = GCD.money_text(src)
                b, n = KX.fix_text(src)
                self.assertEqual(a, want)
                self.assertEqual(b, want)
                self.assertGreaterEqual(n, 1)
                self.assertIsNone(bad.search(a))
                self.assertNotIn("$", a)

    def test_单值金额回归不破坏既有口径(self):
        import gen_case_drafts as GCD
        import katex_money_fix as KX
        for src, want in self.SINGLE_CASES:
            with self.subTest(src=src):
                self.assertEqual(GCD.money_text(src), want)
                self.assertEqual(KX.fix_text(src)[0], want)

    def test_scan_file_group1契约保持(self):
        m = MS.MONEY_REWRITE_RE.search("$280-300K")
        self.assertEqual(m.group(1), "280")
        m2 = MS.MONEY_REWRITE_RE.search("$7,306")
        self.assertEqual(m2.group(1), "7,306")
        self.assertEqual(MS.money_rewrite_rep(m), "280-300K 美元")

    def test_代码保护单一源(self):
        """SQL 占位符 `$1` 与围栏代码里的 `$` 在两条改写函数中都原样保留。"""
        import gen_case_drafts as GCD
        import katex_money_fix as KX
        src = ("派生逻辑：`SELECT DISTINCT lesson_id FROM progress_event WHERE user_id = $1`；"
               "区间 $1.3-1.5M；\n```sql\nSELECT * FROM t WHERE id = $2;\n```\n"
               "另有 $99–199。")
        want = ("派生逻辑：`SELECT DISTINCT lesson_id FROM progress_event WHERE user_id = $1`；"
                "区间 1.3-1.5M 美元；\n```sql\nSELECT * FROM t WHERE id = $2;\n```\n"
                "另有 99–199 美元。")
        self.assertEqual(GCD.money_text(src), want)
        self.assertEqual(KX.fix_text(src), (want, 2))
        body, keep = MS.protect_code(src)
        self.assertEqual(len(keep), 2)
        self.assertEqual(MS.restore_code(body, keep), src)
        # scan_file 同样跳过代码占位符（_gate_katex 契约）
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            fp = os.path.join(td, "probe.md")
            with open(fp, "w", encoding="utf-8", newline="") as f:
                f.write(src)
            self.assertEqual(KX.scan_file(fp), ["1.3", "99"])


class TestScrubCodeProtection(unittest.TestCase):
    """2026-12-23：正文 scrub 接代码保护单一源，但不把裸 <pre> 当代码。"""

    def test_代码内红线句原样保留且代码外照常清洗(self):
        src = ("实测口径：`pay_gateway_api_direct = True  # 支付网关 API 直读`；"
               "近 30 天收入 242 美元（数字是带时点的快照，不是现值）。\n"
               "```python\n# 数字是带时点的快照，不是现值\nx = verification_status\n```\n"
               "累计 7,071 美元（支付网关 API 直读）。")
        new, hits = MS.scrub(src)
        self.assertGreater(hits, 0)
        self.assertIn("# 支付网关 API 直读`", new)
        self.assertIn("# 数字是带时点的快照，不是现值\nx = verification_status", new)
        self.assertNotIn("数字是带时点的快照，不是现值）。", new)
        self.assertNotIn("累计 7,071 美元（支付网关 API 直读）", new)
        self.assertIn("242 美元", new)
        self.assertIn("7,071 美元", new)
        self.assertEqual(MS.scrub_result_safe(src, new), (True, ""))

    def test_html_code保护但裸pre不保护(self):
        src = ("<p>正文 242 美元（数字是带时点的快照，不是现值）</p>"
               "<code>数字是带时点的快照，不是现值</code>"
               "<pre>订阅制：收入由 TrustMRR 通过支付网关 API 直读，非截图自报。</pre>")
        new, hits = MS.scrub(src, is_html=True)
        self.assertGreater(hits, 0)
        self.assertIn("<p>正文 242 美元（数字以公开记录为准）</p>", new)
        self.assertIn("<code>数字是带时点的快照，不是现值</code>", new)
        self.assertIn("通过", new.split("<pre>")[1])
        self.assertNotIn("支付网关 API 直读", new)
        self.assertEqual(MS.scrub_result_safe(src, new), (True, ""))


class TestStripMoneyCodeProtection(unittest.TestCase):
    """2026-12-23 第 2 档：strip_money_tokens 接代码保护单一源。"""

    def test_代码内金额原样保留且代码外照常清除(self):
        src = ("SQL：`SELECT * FROM t WHERE price = $1 AND cost = $19.99`；"
               "定价 242 美元、262 个活跃订阅。\n"
               "```js\nconst arr = [$5,014, 99];\n```\n"
               "月流水 $36M 美元。")
        out = MS.strip_money_tokens(src)
        self.assertIn("price = $1 AND cost = $19.99`", out)
        self.assertIn("const arr = [$5,014, 99];", out)
        self.assertNotIn("242 美元", out)
        self.assertNotIn("$36M", out)
        self.assertIn("262 个活跃订阅", out)
        self.assertEqual(MS.damage_signals(out), [])

    def test_html_code保护与三条下游链路继承(self):
        import gen_platform_md as GM
        import make_article as MA
        import tt_compliance as TC
        html = "<p>定价 $36M 美元</p><code>price = $19.99</code>"
        self.assertIn("<code>price = $19.99</code>", MS.strip_money_tokens(html, html=True))
        self.assertNotIn("<code>price = $19.99</code>", MS.strip_money_tokens(html))
        src = "SQL：`SELECT * FROM t WHERE price = $1 AND cost = $19.99`；定价 242 美元、262 个活跃订阅"
        for fn in (GM._no_money, MA.strip_title_money, TC.strip_money):
            out = fn(src)
            self.assertIn("price = $1 AND cost = $19.99`", out, fn.__qualname__)
            self.assertNotIn("242 美元", out, fn.__qualname__)
            self.assertIn("262 个活跃订阅", out, fn.__qualname__)


class TestCodeSafeDetection(unittest.TestCase):
    """2026-12-23 第 3 档：SCAN_PAT / MONEY_DETECT 检测口径接代码保护单一源。"""

    def test_scan与MONEY_DETECT跳过代码但代码外照常命中(self):
        src = ("SQL：`SELECT * FROM t WHERE price = $1 AND cost = $19.99 "
               "# 支付网关 API 直读`；\n"
               "```python\n# 数字是带时点的快照，不是现值\narr = [$5,014]\n```\n"
               "正文 242 美元（支付网关 API 直读，不是现值）。")
        safe = MS.mask_code(src)
        self.assertNotIn("# 支付网关 API 直读", safe)
        self.assertNotIn("$5,014", safe)
        self.assertEqual(MS.scan(src), ["支付网关 API 直读", "不是现值"])
        hits = [m.group(0) for m in MS.MONEY_DETECT.finditer(safe)]
        self.assertEqual(hits, ["242 美元"])
        # 纯正文无代码时 mask_code 是恒等变换
        plain = "正文 242 美元（支付网关 API 直读）。"
        self.assertEqual(MS.mask_code(plain), plain)
        self.assertEqual(MS.scan(plain), ["支付网关 API 直读"])
        # HTML <code> 保护、裸 <pre> 不保护（与 scrub 一致）
        html = "<p>正文 $19.99（不是现值）</p><code>price = $1 # 支付网关 API 直读</code><pre>不是现值</pre>"
        self.assertEqual(MS.scan(html, html=True), ["不是现值"])
        self.assertEqual([m.group(0) for m in MS.MONEY_DETECT.finditer(MS.mask_code(html, html=True))],
                         ["$19.99"])

    def test_下游检测链路均不误判代码内金额(self):
        import case_name as CN
        import prepublish_check as PC
        import wechat_ai_titles as WAT
        import platform_tone as PT
        import publish_guard as PG
        import csdn_rules as CR
        import bili_title_audit as BTA
        import bili_title_push as BTP
        src = "SQL：`SELECT * FROM t WHERE price = $1 AND cost = $19.99`；正文 242 美元。"
        code_title = "查询 `price = $1 AND cost = $19.99` 的实现"
        self.assertEqual(CN.money_hits(src), ["242 美元"])
        self.assertTrue(PC.has_money(src))
        self.assertTrue(WAT.has_money(src))
        self.assertFalse(PC.has_money(code_title))
        self.assertFalse(WAT.has_money(code_title))
        self.assertFalse(BTP._strip_money(code_title))
        self.assertNotIn("含金额", BTA.judge(code_title))
        self.assertEqual(PT.tone_issues("csdn", code_title, ""), [])
        self.assertEqual(PG.scan_content("csdn", "标题 242 美元\n" + src), [])
        self.assertEqual(CR.scan(code_title, src)["block"], [])
        self.assertNotIn("\x00", str(CR.scan(code_title, src)))
        # 代码外金额仍照常拦
        self.assertIn("技术平台标题带金额", PT.tone_issues("csdn", "产品定价 242 美元", ""))
        self.assertTrue(BTP._strip_money("产品定价 242 美元"))
        self.assertTrue(BTA.judge("产品定价 242 美元"))


class TestChainCodeProtection(unittest.TestCase):
    """2026-12-23 第 1/2 档残余：同函数后续 re.sub 也沿用代码保护单一源。"""

    SRC = ("SQL：`SELECT * FROM t WHERE price = $1 AND cost = $19.99 "
           "-- MRR ARR 月收入`；\n```\n$5,014 MRR\n```\n"
           "正文 242 美元、MRR 约 $36M。")

    def test_四条改写链路全链路保住代码(self):
        import gen_platform_md as GM
        import make_article as MA
        import tt_compliance as TC
        for fn in (GM._plain_money, GM._no_money, MA.strip_title_money, TC.strip_money):
            out = fn(self.SRC)
            for keep in ("price = $1", "cost = $19.99", "-- MRR ARR 月收入", "$5,014 MRR"):
                self.assertIn(keep, out, "%s 吃掉了代码内的 %r" % (fn.__qualname__, keep))
            self.assertIn("正文", out)
        # _plain_money 是「转中文」而非删除：代码外 $36M → 3600 万美元
        self.assertIn("3600 万美元", GM._plain_money(self.SRC))
        for fn in (GM._no_money, MA.strip_title_money, TC.strip_money):
            out = fn(self.SRC)
            self.assertNotIn("242 美元", out, fn.__qualname__)
            self.assertNotIn("36M", out, fn.__qualname__)

    def test_csdn_rules密度检测跳过代码(self):
        import csdn_rules as CR
        code_only = "\n".join(["`月收入 定价 订阅 付费 转化率 客单价 收入 营收 变现 MRR $1`"] * 2)
        self.assertEqual(CR.scan("标题", code_only)["block"], [])
        self.assertTrue(any(x["rule"] == "商业化叙述过重"
                            for x in CR.scan("标题", code_only + "\n" + "月收入 定价 订阅 付费 转化率 客单价 收入" * 2)["block"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
