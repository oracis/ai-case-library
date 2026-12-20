# -*- coding: utf-8 -*-
"""rewrite_csdn_3dplotter_20261219 的回归锁（2026-12-20）。

守的是 2026-12-19 事故：LLM 不吐 Markdown 而吐 `{"thought":..., "content":...}`
JSON 外壳时，原版脚本把整段 JSON 当正文写进 drafts/newbatch/csdn/3dplotter.md
（5 行 7822 字节、字面量 \\n\\n 转义），还被当成合格稿发布成 CSDN 172746981。

钉死三件事：
  ① unwrap：JSON 壳必须拆出 content；只有 thought 没 content ⇒ 返回 ''（不许把壳当正文）
  ② is_shell：正文里出现 `"thought"` / `"content":` / 字面量 \\n\\n 一律判残留
  ③ 盘上真稿：drafts/newbatch/csdn/3dplotter.md 现在是无壳正文（回滚就红）

全离线：只读文本，不调模型、不写盘。
跑法：cd scripts && python -X utf8 -m unittest test_rewrite_csdn_3dplotter_20261219 -v
"""
import importlib.util
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

ONEOFF = os.path.join(HERE, "_oneoff", "rewrite_csdn_3dplotter_20261219.py")


def _load():
    spec = importlib.util.spec_from_file_location("rw_csdn_3dplotter", ONEOFF)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


RW = _load()
DRAFT = os.path.join(ROOT, "drafts", "newbatch", "csdn", "3dplotter.md")
TITLE = "# 把 3D 打印机改造成绘图仪：软件实现与兼容性工程拆解"


class UnwrapShell(unittest.TestCase):
    def test_json_shell_returns_content_unescaped(self):
        """事故原件形态：{"thought": ..., "content": "…\\n\\n…"} → 取出真正文（\\n 已还原）"""
        content = "把 3D 打印机改造成绘图仪的软件实现路径与兼容性工程\n\n" + "正文段落。" * 40
        raw = json.dumps({"thought": "The user wants a technical blog post (CSDN style)…",
                          "content": content}, ensure_ascii=False, indent=2)
        out = RW.unwrap(raw)
        self.assertEqual(out, content.strip())
        self.assertNotIn('"thought"', out)
        self.assertNotIn("\\n", out)          # 字面量转义必须已被还原成真换行
        self.assertIn("\n\n", out)

    def test_fenced_markdown_passes_through(self):
        raw = "```markdown\n# 标题\n\n正文\n```"
        self.assertEqual(RW.unwrap(raw), "# 标题\n\n正文")

    def test_shell_without_content_is_refused_not_returned_as_body(self):
        """只有 thought 没有 content ⇒ 返回空串，调用方按失败重试，绝不能把壳当正文。"""
        raw = json.dumps({"thought": "思考过程", "note": "x" * 300}, ensure_ascii=False)
        self.assertEqual(RW.unwrap(raw), "")

    def test_broken_json_returns_empty(self):
        self.assertEqual(RW.unwrap('{"thought": "截断了', ), "")

    def test_plain_text_untouched(self):
        s = "# 标题\n\n正常正文，没有壳。"
        self.assertEqual(RW.unwrap(s), s)


class ShellGuard(unittest.TestCase):
    def test_markers(self):
        self.assertTrue(RW.is_shell('{"thought": "x", "content": "y"}'))
        self.assertTrue(RW.is_shell("正文里混进了字面量 \\n\\n 转义"))
        self.assertFalse(RW.is_shell("正常中文正文。\n\n第二段"))

    def test_to_body_drops_bare_heading_line(self):
        """content 开头复述的裸标题行（27 字、无句读）要剥掉，标题统一用 TITLE。"""
        t = "把 3D 打印机改造成绘图仪的软件实现路径与兼容性工程\n\n在开源硬件社区中…"
        self.assertTrue(RW.to_body(t).startswith("在开源硬件社区中"))

    def test_to_body_keeps_normal_first_paragraph(self):
        t = "在开源硬件社区中，将现有的 FDM 3D 打印机重新定义为二维绘图仪。"
        self.assertEqual(RW.to_body(t), t)


class DraftOnDiskIsUnshelled(unittest.TestCase):
    def test_draft_has_no_shell_markers(self):
        with open(DRAFT, encoding="utf-8") as f:
            s = f.read()
        self.assertTrue(s.startswith(TITLE + "\n\n"), "首行必须是 # 标题 + 空行")
        for m in ('"thought"', '"content":', "\\n\\n", '{"'):
            self.assertNotIn(m, s, "草稿里仍有 LLM 外壳残留：%r" % m)
        self.assertGreaterEqual(len(s.split("\n")), 30, "剥壳后应是多段正文，不是一行 JSON")

    def test_draft_passes_rules_and_thickness(self):
        with open(DRAFT, encoding="utf-8") as f:
            text = f.read()
        title = TITLE[2:]
        body = text.split("\n", 1)[1].strip()
        ok, (n, block, shell) = RW.gate(title, body)
        self.assertEqual(block, [])
        self.assertFalse(shell)
        self.assertGreaterEqual(n, 2000)
        self.assertTrue(ok)


if __name__ == "__main__":
    unittest.main()
