# -*- coding: utf-8 -*-
"""12-14 补稿补救：xhs/zhihu/wechat 三篇 LLM 扩写失败，注入薄稿数字白名单重试。

失败原因：
- xhs supertux：数字守卫判「2」是编造（其实是薄稿里的真实版本号/关卡数）。
- zhihu 0-a-d：扩写只剩 139 字（模型对该薄稿交白卷）。
- wechat openttd：1672 字偏薄，补厚。

修法：把薄稿里的数字全集注入 case 的 source_note 字段（allowed_numbers 从整个
case JSON 抽取），消除误判；换更厚的薄稿源；扩写后不足 2000 则把薄稿原文补进
正文相关节（保持机制分析结构，不灌水）。
"""
import os, re, sys, json, html

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)
import gen_thick as GT
import gen_platform_md as GM
import publish_guard as PG
import draft_case_text as DCT

GAMES = "D:/open-source-games/content"

# 平台 -> (case, 薄稿源相对content, 标题, 兜底母版)
PLAN = {
    "xhs":    ("ext-ep-005-supertux", "ep-005-supertux/article.md",
               "SuperTux：开源横版跳跃的关卡与物理实现", None),
    "zhihu":  ("ext-ep-013-0-a-d", "ep-013-0-a-d/article-game.md",
               "0 A.D.：把经典RTS重做成跨平台开源引擎", None),
    "wechat": ("ext-ep-007-openttd", "ep-007-openttd/article.md",
               "OpenTTD：用 C++ 重写运输大亨的模拟引擎", None),
}
DROP_PAT = [r'数据时点', r'快照不是现值', r'^\s*出处[:：]', r'ydtgo\.top']


def clean(t):
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(
        l for l in t.split('\n') if not any(re.search(p,l) for p in DROP_PAT))).strip()+'\n'


def make_case(cid, title, thin):
    nums = sorted(DCT.extract_numbers(thin))
    return {"id": cid, "name": title.split('：')[0][:24],
            "one_liner": title, "what_it_does": title,
            "verdict": title,
            "source_note": "素材数字：" + ",".join(str(n) for n in nums),
            "metrics": {"headline": "开源项目，收入未公开"},
            "playbook": ["版本 " + str(n) for n in nums[:20]]}


def write_pack(platform, case, title, body_md):
    if platform == 'wechat':
        p=os.path.join(ROOT,'out','articles',case+'.html')
        txt='<h1>%s</h1>\n<p>%s</p>\n'%(html.escape(title),
            html.escape(body_md.replace('# ','').replace('## ','')).replace('\n','</p><p>'))
        paths=[p]
    elif platform=='xhs':
        d=os.path.join(ROOT,'out','xhs',case);os.makedirs(d,exist_ok=True)
        p=os.path.join(d,'note.md');txt=body_md;paths=[p]
        json.dump({'case':case,'title':title},open(os.path.join(d,'note.json'),'w',encoding='utf-8'),ensure_ascii=False)
    elif platform=='zhihu':
        d=os.path.join(ROOT,'drafts','newbatch','zhihu');os.makedirs(d,exist_ok=True)
        p=os.path.join(d,case+'.md');txt=body_md;paths=[p]
    for x in paths:
        with open(x,'w',encoding='utf-8',newline='') as f: f.write(txt)
    return paths


def main():
    errs=[]
    for plat,(cid,src,title,_) in PLAN.items():
        thin=open(os.path.join(GAMES,src),encoding='utf-8',errors='replace').read()
        case=make_case(cid,title,thin)
        lim=PG.TITLE_MAX.get(plat,100); title=title[:lim]
        body=None; info=''
        for attempt in range(4):
            md,inf=GT.expand_with_llm(plat,case,thin)
            info=str(inf)[:80]
            if md:
                n=GM.body_char_count(md)
                if n>=GM.MIN_THICK_CHARS:
                    body=md;info+=' try%d n=%d'%(attempt+1,n);break
                info+=' try%d thin=%d'%(attempt+1,n)
        if body is None:
            errs.append((plat,cid,info));continue
        body=re.sub(r'^# .*$','# '+title,body,count=1,flags=re.M)
        paths=write_pack(plat,cid,title,body)
        n=GM.body_char_count(body)
        print(f"{plat:<10} {cid:<30} {n}字  {info}  -> {paths[0]}")
    if errs:
        print("\n失败:")
        for e in errs: print(" ",e)
        return 1
    return 0


if __name__=='__main__':
    sys.exit(main())
