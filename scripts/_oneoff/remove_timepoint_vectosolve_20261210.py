# -*- coding: utf-8 -*-
"""改公众号已发布文章 VectoSolve（appmsgid 2247485097）正文：删掉「数据时点：...」说明段。
2026-12-10 用户明确这段不需要。

路径：复用 wechat_set_digest 的 Vue 修改机制（pageData.content → request(true) preview
→ submit），只是字段从 digest 换成 content。删除的 90 字 < 120 字修改上限。
⚠ 提交可能弹管理员扫码；改完重新进审核。

用法（9222 headed 同命令内）：
  python scripts/_oneoff/remove_timepoint_vectosolve_20261210.py --dry
  python scripts/_oneoff/remove_timepoint_vectosolve_20261210.py --yes
"""
import argparse
import json
import os
import re
import sys
import time

ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)

import wechat_publish as wp  # noqa: E402
import wechat_sync as ws  # noqa: E402
from wechat_set_digest import modify_url  # noqa: E402

APPMSGID = "2247485097"
# 要删的说明段（正文里的完整 <p>）
SEG = ("数据时点：以下数字为 2026-11-24 支付网关快照，是快照不是现值。"
       "口径：月度经常性收入（MRR）为支付网关直读；近 30 天收入含一次性与经常性，与 MRR 不是同一口径。")

FIND_VM_JS = r"""(function(){
  var all=document.querySelectorAll('body *'), stack=[];
  for(var i=0;i<all.length;i++) if(all[i].__vue__) stack.push(all[i].__vue__);
  var seen=[];
  while(stack.length){
    var vm=stack.pop(); if(!vm||seen.indexOf(vm)>=0) continue; seen.push(vm);
    if(vm.pageData && typeof vm.pageData.content==='string' &&
       vm.pageData.content.length>500 && typeof vm.request==='function'){
      window.__content_vm = vm;
      return JSON.stringify({found:true, content_len:vm.pageData.content.length,
        max:vm.maxModifyTextCount, count:vm.currModifyContentCount,
        has_submit:typeof vm.submit==='function'});
    }
    var ch=vm.$children||[];
    for(var j=0;j<ch.length;j++) stack.push(ch[j]);
    if(vm.$parent) stack.push(vm.$parent);
  }
  return JSON.stringify({found:false});
})()"""

SET_JS = r"""(function(html){
  var vm=window.__content_vm; if(!vm) return 'NO_VM';
  window.__content_orig = vm.pageData.content;
  vm.pageData.content = html;
  return 'SET len=' + html.length;
})(%s)"""

PREVIEW_JS = r"""(function(){
  var vm=window.__content_vm; if(!vm) return 'NO_VM';
  window.__preview_result=null;
  try{
    vm.request(true, function(resp){
      window.__preview_result={ok:true,resp:JSON.parse(JSON.stringify(resp||{}))};
    }, function(e){ window.__preview_result={ok:false,err:String(e)}; });
    return 'CALLED';
  }catch(e){ return 'THROW '+e.name+':'+String(e.message).slice(0,200); }
})()"""

SUBMIT_JS = r"""(function(){
  var vm=window.__content_vm; if(!vm) return 'NO_VM';
  window.__submit_called=true;
  try{ vm.submit(); return 'SUBMIT_CALLED'; }
  catch(e){ return 'THROW '+e.name+':'+String(e.message).slice(0,200); }
})()"""

RESTORE_JS = r"""(function(){
  var vm=window.__content_vm; if(!vm) return 'NO_VM';
  if(window.__content_orig) vm.pageData.content=window.__content_orig;
  return 'RESTORED';
})()"""


def jload(raw):
    try:
        return json.loads(raw) if raw and str(raw).startswith("{") else {"raw": str(raw)[:200]}
    except ValueError:
        return {"raw": str(raw)[:200]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--wait", type=int, default=180)
    a = ap.parse_args()
    if not (a.dry or a.yes):
        raise SystemExit("需 --dry 或 --yes")

    cdp = wp.CDP(9222)
    tid, tok = wp._connect_mp(cdp)
    if not tok:
        raise SystemExit("NO_TOKEN")
    cdp.send("Page.navigate", {"url": modify_url(APPMSGID, tok)})
    time.sleep(8)

    vm = jload(cdp.eval(FIND_VM_JS, refresh_context=True))
    print("[Vue]", json.dumps(vm, ensure_ascii=False), flush=True)
    if not vm.get("found"):
        raise SystemExit("✗ 找不到持有 pageData.content 的组件")
    if not vm.get("has_submit"):
        raise SystemExit("✗ 组件无 submit 方法")

    # 读当前 content，确认段在、算删除字数
    content = cdp.eval("(function(){return window.__content_vm.pageData.content;})()", refresh_context=True)
    if not content or SEG not in content:
        raise SystemExit("✗ 正文里找不到说明段（可能已删或结构不同）")
    # 正文是 HTML 实体编码（&lt;p&gt;...&lt;/p&gt;），段外包 <span leaf="">，
    # 真尖括号正则匹配不到。改为：用 SEG 定位，向前回溯 &lt;p 起点、向后到 &lt;/p&gt; 终点，整块删除。
    i = content.find(SEG)
    if i < 0:
        raise SystemExit("✗ 正文里找不到说明段 SEG（可能已删）")
    start = content.rfind("&lt;p", 0, i)
    end = content.find("&lt;/p&gt;", i)
    if start < 0 or end < 0 or (i - start) > 500:
        raise SystemExit("✗ 说明段边界定位失败 start=%s end=%s" % (start, end))
    end += len("&lt;/p&gt;")
    block = content[start:end]
    if SEG not in block:
        raise SystemExit("✗ 删除块不含说明段")
    new_content = content[:start] + content[end:]
    removed_text = len(SEG)  # 平台按纯文本增删字数计，不是 HTML 长度
    print("[seg] 删除纯文本 %d 字（上限 %s），HTML 块 %d 字符" % (removed_text, vm.get("max"), len(block)), flush=True)
    assert SEG not in new_content, "删除后正文仍含说明段"
    if removed_text > int(vm.get("max") or 120):
        raise SystemExit("✗ 删除字数超上限")

    print("[写入编辑态]", cdp.eval(SET_JS % json.dumps(new_content, ensure_ascii=False), refresh_context=True), flush=True)
    time.sleep(1)
    check = cdp.eval("(function(){var v=window.__content_vm;return JSON.stringify({has_seg:v.pageData.content.indexOf(%s)>=0,len:v.pageData.content.length});})()" % json.dumps(SEG, ensure_ascii=False), refresh_context=True)
    print("[check]", check, flush=True)

    print("[preview]", cdp.eval(PREVIEW_JS, refresh_context=True), flush=True)
    for _ in range(15):
        time.sleep(1)
        r = jload(cdp.eval("JSON.stringify(window.__preview_result||{})", refresh_context=True))
        if r:
            print("[preview 响应]", json.dumps(r, ensure_ascii=False)[:500], flush=True)
            break
    if a.dry:
        print("[dry] 恢复：", cdp.eval(RESTORE_JS, refresh_context=True), flush=True)
        return 0

    print("\n⚠ 提交修改，若弹管理员扫码请立即扫（最多等 %d 秒）" % a.wait, flush=True)
    print("[submit]", cdp.eval(SUBMIT_JS, refresh_context=True), flush=True)
    deadline = time.time() + a.wait
    warned = False
    while time.time() < deadline:
        time.sleep(3)
        rows, ok = ws.fetch_published_remote(cdp, tok)
        row = next((r for r in rows if str(r.get("appmsg_id")) == APPMSGID), None)
        st = jload(cdp.eval("""(function(){var bt=document.body.innerText||'';
          return JSON.stringify({qr:/扫码|二维码|管理员验证|安全验证/.test(bt),tail:bt.slice(-160)});})()""", refresh_context=True))
        if st.get("qr") and not warned:
            print("  ⚠ 页面出现扫码提示，请用微信扫一次", flush=True)
            warned = True
        # 提交成功后 remain_modify_count 递减、页面会跳转；用正文是否变化判定
        if not st.get("qr") and "修改成功" in st.get("tail", ""):
            print("[OK] 页面显示修改成功", flush=True)
            break
    print("[done] 请独立回读已发表正文确认说明段已删、remain_modify_count 递减", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
