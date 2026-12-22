"""一次性：把知乎 publbee 薄稿扩写成 2000+ 厚稿（走 gen_thick 全链路）。稳定名复用。"""
import sys, os
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import gen_thick as GT
import gen_platform_md as GM

cid, plat = "publbee", "zhihu"
c = GM.load_cases().get(cid)
if not c:
    print("未知 case:", cid); sys.exit(2)
thin = GM.render(plat, c)
md, info = GT.expand_with_llm(plat, c, thin)
print("INFO:", __import__("json").dumps(info, ensure_ascii=False))
if not md:
    print("扩写失败，未写盘"); sys.exit(1)
out = os.path.join(ROOT, "drafts", "newbatch", "zhihu", "publbee.md")
with open(out, "w", encoding="utf-8", newline="") as f:
    f.write(md)
print("写盘:", out, "正文", GM.body_char_count(md), "字")
