# -*- coding: utf-8 -*-
"""生成 5 张自包含 SVG（viktor 认亲排查），嵌入 docs/BILI_CASE_MATCH_DIAGNOSIS.md。"""
import os
from pathlib import Path

ROOT = Path(__file__).parent.parent.parent
OUT = ROOT / "docs" / "diagrams"
os.makedirs(OUT, exist_ok=True)

STYLE = """<style>
svg{font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
.th{font-size:14px;font-weight:500;fill:#1f2328}
.ts{font-size:12px;font-weight:400;fill:#57606a}
.box{fill:#f6f8fa;stroke:#d0d7de;stroke-width:.5}
.blue rect{fill:#ddf4ff;stroke:#0969da;stroke-width:.7}
.blue .th{fill:#0550ae}
.blue .ts{fill:#0a5aab}
.green rect{fill:#dafbe1;stroke:#1a7f37;stroke-width:.7}
.green .th{fill:#116329}
.green .ts{fill:#1a7f37}
.arr{stroke:#8c959f;stroke-width:1.2;fill:none;marker-end:url(#arrowhead)}
</style>"""

DEFS = """<defs><marker id="arrowhead" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M2 1L8 5L2 9" fill="none" stroke="#8c959f" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></marker></defs>"""

def wrap(title, desc, vb, body):
    return ('<svg width="100%" viewBox="' + vb + '" xmlns="http://www.w3.org/2000/svg" role="img">\n'
            '<title>' + title + '</title><desc>' + desc + '</desc>\n'
            + STYLE + '\n' + DEFS + '\n' + body + '\n</svg>\n')

def vnode(cls, x, y, w, h, title, sub=None):
    cy = y + h/2
    if sub:
        return ('<g class="%s"><rect x="%s" y="%s" width="%s" height="%s" rx="8"/>'
                '<text class="th" x="%s" y="%s" text-anchor="middle" dominant-baseline="central">%s</text>'
                '<text class="ts" x="%s" y="%s" text-anchor="middle" dominant-baseline="central">%s</text></g>'
                % (cls, x, y, w, h, x+w/2, y+19, title, x+w/2, y+37, sub))
    return ('<g class="%s"><rect x="%s" y="%s" width="%s" height="%s" rx="8"/>'
            '<text class="th" x="%s" y="%s" text-anchor="middle" dominant-baseline="central">%s</text></g>'
            % (cls, x, y, w, h, x+w/2, cy, title))

def varrow(x, y1, y2):
    return '<line class="arr" x1="%s" y1="%s" x2="%s" y2="%s"/>' % (x, y1, x, y2)

# ---------- 图1：6 步排查法 ----------
steps = [
    ("验证认亲函数", "两级匹配都命中"),
    ("查剔重链", "pool 里 350472 消失"),
    ("确认账号归属", "一号 9223 vs 二号 9224"),
    ("确认 aid 性质", "草稿 aid 会被消费重分配"),
    ("核验公开页", "cv 页 200 + API 含标题"),
    ("只读核验再动手", "厘清事实再改代码"),
]
b = []
ys = [40 + 66*i for i in range(6)]
for i, (t, s) in enumerate(steps):
    b.append(vnode("green" if i == 5 else "blue", 180, ys[i], 320, 52, t, s))
    if i < 5:
        b.append(varrow(340, ys[i]+52, ys[i+1]))
fig1 = wrap("6 步排查法", "认亲失败时的通用排查顺序：前五步查清事实，最后一步再动手。",
            "0 0 680 %d" % (ys[-1]+52+20), "\n".join(b))

# ---------- 图2：真实排查轨迹 ----------
trace = [
    ("报错：认亲失败", "草稿箱里没有属于 viktor 的草稿"),
    ("验证认亲函数", "两级匹配都命中——排除 bug"),
    ("查剔重链", "350472 从 26 → 24 消失"),
    ("查账号", "一号有稿被剔 / 二号无此稿"),
    ("查草稿来源", "350472 是 10-05 旧 aid"),
    ("核验公开页", "cv53298456 HTTP 200 + 标题命中"),
    ("结论：不是 bug", "viktor 10-05 已发，什么都不做"),
]
b = []
ys = [40 + 66*i for i in range(7)]
for i, (t, s) in enumerate(trace):
    b.append(vnode("green" if i == 6 else "blue", 150, ys[i], 380, 52, t, s))
    if i < 6:
        b.append(varrow(340, ys[i]+52, ys[i+1]))
fig2 = wrap("viktor 真实排查轨迹", "本次排查的七步实测路径，每步带实测数据，最终落在“不是 bug”。",
            "0 0 680 %d" % (ys[-1]+52+20), "\n".join(b))

# ---------- 图3：决策流程图 ----------
b = []
judge = ["两级匹配命中？", "剔重后 pool 里有？", "属于当前账号？", "公开页已发？"]
exits = ["否 → 修认亲函数", "否 → 不动（本次落点）", "否 → 切账号", "是 → 重复登记，不动"]
ys = [40 + 70*i for i in range(4)]
for i in range(4):
    b.append(vnode("blue", 50, ys[i], 290, 52, judge[i]))
    b.append('<line class="arr" x1="340" y1="%s" x2="400" y2="%s"/>' % (ys[i]+26, ys[i]+26))
    b.append(vnode("green" if i == 1 else "box", 400, ys[i]+4, 230, 44, exits[i]))
b.append(vnode("green", 190, 330, 300, 44, "本次路径：命中 → 被剔 → 不动", None))
fig3 = wrap("认亲失败决策流程图", "四个判断节点分叉到五种处置；绿色高亮 viktor 本次实际落点。",
            "0 0 680 394", "\n".join(b))

# ---------- 图4：证据收敛图（由 widget 版转自包含）----------
ev_body = """<line class="arr" x1="107.5" y1="96" x2="340" y2="170"/><line class="arr" x1="262.5" y1="96" x2="340" y2="170"/><line class="arr" x1="417.5" y1="96" x2="340" y2="170"/><line class="arr" x1="572.5" y1="96" x2="340" y2="170"/><line class="arr" x1="340" y1="226" x2="340" y2="290"/>
<g class="blue"><rect x="40" y="40" width="135" height="56" rx="8"/><text class="th" x="107.5" y="59" text-anchor="middle" dominant-baseline="central">认亲函数正常</text><text class="ts" x="107.5" y="77" text-anchor="middle" dominant-baseline="central">两级匹配都命中</text></g>
<g class="blue"><rect x="195" y="40" width="135" height="56" rx="8"/><text class="th" x="262.5" y="59" text-anchor="middle" dominant-baseline="central">剔重链剔除</text><text class="ts" x="262.5" y="77" text-anchor="middle" dominant-baseline="central">350472 出 pool</text></g>
<g class="blue"><rect x="350" y="40" width="135" height="56" rx="8"/><text class="th" x="417.5" y="59" text-anchor="middle" dominant-baseline="central">账号归属清</text><text class="ts" x="417.5" y="77" text-anchor="middle" dominant-baseline="central">一号发·二号无稿</text></g>
<g class="blue"><rect x="505" y="40" width="135" height="56" rx="8"/><text class="th" x="572.5" y="59" text-anchor="middle" dominant-baseline="central">公开页已发</text><text class="ts" x="572.5" y="77" text-anchor="middle" dominant-baseline="central">cv53298456 200</text></g>
<g class="green"><rect x="210" y="170" width="260" height="56" rx="8"/><text class="th" x="340" y="189" text-anchor="middle" dominant-baseline="central">结论：不是 bug</text><text class="ts" x="340" y="207" text-anchor="middle" dominant-baseline="central">剔重保护 + 前提误判</text></g>
<g class="green"><rect x="190" y="290" width="300" height="56" rx="8"/><text class="th" x="340" y="309" text-anchor="middle" dominant-baseline="central">处置：保持现状</text><text class="ts" x="340" y="327" text-anchor="middle" dominant-baseline="central">不动代码 · 不动台账 · 不发稿</text></g>"""
fig4 = wrap("排查结论证据收敛图", "四路证据汇聚成“不是 bug”的判定，再落到“保持现状”的处置。",
            "0 0 680 366", ev_body)

# ---------- 图5：四图总览（由 widget 版转自包含）----------
ov_body = """<text class="th" x="112.5" y="52" text-anchor="middle" fill="#1f2328">① 6 步排查法</text><text class="th" x="269.5" y="52" text-anchor="middle" fill="#1f2328">② 真实排查轨迹</text><text class="th" x="426.5" y="52" text-anchor="middle" fill="#1f2328">③ 决策流程图</text><text class="th" x="583.5" y="52" text-anchor="middle" fill="#1f2328">④ 证据收敛图</text>
<line class="arr" x1="112.5" y1="108" x2="112.5" y2="118"/><line class="arr" x1="112.5" y1="150" x2="112.5" y2="160"/><line class="arr" x1="112.5" y1="192" x2="112.5" y2="202"/><line class="arr" x1="112.5" y1="234" x2="112.5" y2="244"/><line class="arr" x1="112.5" y1="276" x2="112.5" y2="286"/>
<line class="arr" x1="269.5" y1="108" x2="269.5" y2="118"/><line class="arr" x1="269.5" y1="150" x2="269.5" y2="160"/><line class="arr" x1="269.5" y1="192" x2="269.5" y2="202"/><line class="arr" x1="269.5" y1="234" x2="269.5" y2="244"/><line class="arr" x1="269.5" y1="276" x2="269.5" y2="286"/><line class="arr" x1="269.5" y1="318" x2="269.5" y2="328"/>
<g class="blue"><rect x="40" y="76" width="145" height="32" rx="6"/><text class="th" x="112.5" y="93" text-anchor="middle" dominant-baseline="central">验认亲函数</text></g>
<g class="blue"><rect x="40" y="118" width="145" height="32" rx="6"/><text class="th" x="112.5" y="135" text-anchor="middle" dominant-baseline="central">查剔重链</text></g>
<g class="blue"><rect x="40" y="160" width="145" height="32" rx="6"/><text class="th" x="112.5" y="177" text-anchor="middle" dominant-baseline="central">查账号归属</text></g>
<g class="blue"><rect x="40" y="202" width="145" height="32" rx="6"/><text class="th" x="112.5" y="219" text-anchor="middle" dominant-baseline="central">查草稿来源</text></g>
<g class="blue"><rect x="40" y="244" width="145" height="32" rx="6"/><text class="th" x="112.5" y="261" text-anchor="middle" dominant-baseline="central">验公开页</text></g>
<g class="blue"><rect x="40" y="286" width="145" height="32" rx="6"/><text class="th" x="112.5" y="303" text-anchor="middle" dominant-baseline="central">只读再动手</text></g>
<g class="blue"><rect x="197" y="76" width="145" height="32" rx="6"/><text class="th" x="269.5" y="93" text-anchor="middle" dominant-baseline="central">报错</text></g>
<g class="blue"><rect x="197" y="118" width="145" height="32" rx="6"/><text class="th" x="269.5" y="135" text-anchor="middle" dominant-baseline="central">两级都命中</text></g>
<g class="blue"><rect x="197" y="160" width="145" height="32" rx="6"/><text class="th" x="269.5" y="177" text-anchor="middle" dominant-baseline="central">剔重掉 350472</text></g>
<g class="blue"><rect x="197" y="202" width="145" height="32" rx="6"/><text class="th" x="269.5" y="219" text-anchor="middle" dominant-baseline="central">一号/二号</text></g>
<g class="blue"><rect x="197" y="244" width="145" height="32" rx="6"/><text class="th" x="269.5" y="261" text-anchor="middle" dominant-baseline="central">旧 aid 10-05</text></g>
<g class="blue"><rect x="197" y="286" width="145" height="32" rx="6"/><text class="th" x="269.5" y="303" text-anchor="middle" dominant-baseline="central">公开页 200</text></g>
<g class="blue"><rect x="197" y="328" width="145" height="32" rx="6"/><text class="th" x="269.5" y="345" text-anchor="middle" dominant-baseline="central">不是 bug</text></g>
<g class="blue"><rect x="354" y="76" width="145" height="32" rx="6"/><text class="th" x="426.5" y="93" text-anchor="middle" dominant-baseline="central">两级匹配？</text></g>
<text class="ts" x="426.5" y="118" text-anchor="middle">否→修函数</text>
<g class="blue"><rect x="354" y="130" width="145" height="32" rx="6"/><text class="th" x="426.5" y="147" text-anchor="middle" dominant-baseline="central">剔重后 pool？</text></g>
<text class="ts" x="426.5" y="172" text-anchor="middle">否→不动</text>
<g class="blue"><rect x="354" y="184" width="145" height="32" rx="6"/><text class="th" x="426.5" y="201" text-anchor="middle" dominant-baseline="central">当前账号？</text></g>
<text class="ts" x="426.5" y="226" text-anchor="middle">否→切账号</text>
<g class="blue"><rect x="354" y="238" width="145" height="32" rx="6"/><text class="th" x="426.5" y="255" text-anchor="middle" dominant-baseline="central">公开页已发？</text></g>
<text class="ts" x="426.5" y="280" text-anchor="middle">是→重复登记不动</text>
<g class="green"><rect x="511" y="76" width="145" height="28" rx="6"/><text class="ts" x="583.5" y="91" text-anchor="middle" dominant-baseline="central">函数正常</text></g>
<g class="green"><rect x="511" y="110" width="145" height="28" rx="6"/><text class="ts" x="583.5" y="125" text-anchor="middle" dominant-baseline="central">剔重剔除</text></g>
<g class="green"><rect x="511" y="144" width="145" height="28" rx="6"/><text class="ts" x="583.5" y="159" text-anchor="middle" dominant-baseline="central">账号归属清</text></g>
<g class="green"><rect x="511" y="178" width="145" height="28" rx="6"/><text class="ts" x="583.5" y="193" text-anchor="middle" dominant-baseline="central">公开页已发</text></g>
<line class="arr" x1="583.5" y1="206" x2="583.5" y2="230"/>
<g class="green"><rect x="511" y="230" width="145" height="36" rx="6"/><text class="th" x="583.5" y="249" text-anchor="middle" dominant-baseline="central">结论：不是 bug</text></g>
<line class="arr" x1="583.5" y1="266" x2="583.5" y2="282"/>
<g class="green"><rect x="511" y="282" width="145" height="36" rx="6"/><text class="th" x="583.5" y="301" text-anchor="middle" dominant-baseline="central">处置：保持现状</text></g>"""
fig5 = wrap("排查四图总览", "四栏并排：6 步排查法、真实排查轨迹、决策流程图、证据收敛图；前三栏为过程视角，第四栏为结论视角。",
            "0 0 680 400", ov_body)

files = {
    "bili-case-match-overview.svg": fig5,
    "bili-case-match-method.svg": fig1,
    "bili-case-match-trace.svg": fig2,
    "bili-case-match-decision.svg": fig3,
    "bili-case-match-evidence.svg": fig4,
}
for name, content in files.items():
    p = os.path.join(OUT, name)
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(content)
    print("wrote", p, len(content), "chars")
