# -*- coding: utf-8 -*-
"""通过 Vue 事件总线 emit del-item:delete 触发公众号删除（绕开脆弱的菜单点击）。
handler: function(a){ e.delData = {appmsgid:a.msgid, idx:a.idx, i:a.i, type:a.type}; e.delQr=true; e.delItem=a.item }
emit 后弹 mp-qrcheck(typeid=65) 管理员二维码 → 用户扫码 + 手机点确认 → delDone/is_deleted=true。
脚本 emit 后停住截图，删除确认由用户完成。
"""
import base64
import json
import os
import sys
import time

ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
    os.environ.pop(_k, None)

import cdp_core  # noqa: E402

cdp = cdp_core.CDP(9222)
tg = [x for x in cdp.list_targets() if x.get("type") == "page"
      and "mp.weixin" in (x.get("url") or "")]
if not tg:
    raise SystemExit("✗ 没有 mp 页")
cdp.connect_target(tg[0]["id"])

JS = r"""(function(){
  var out={ok:false,reason:''};
  var seen=[],stack=[],bus=null,vmRec=null;
  document.querySelectorAll('body *').forEach(function(el){
    if(el.__vue__ && el.__vue__.$root) stack.push(el.__vue__.$root);
  });
  while(stack.length){
    var vm=stack.pop();
    if(!vm||seen.indexOf(vm)>=0) continue; seen.push(vm);
    var b=vm.$bus||vm.__bus||(vm.$root&&vm.$root.$bus);
    if(b && b._events && b._events['del-item:delete'] && !bus) bus=b;
    if((vm.$options&&vm.$options.name)==='mp-publish-record' && !vmRec) vmRec=vm;
    var ch=vm.$children||[]; for(var i=0;i<ch.length;i++) stack.push(ch[i]);
  }
  if(!bus) { out.reason='no-bus'; return JSON.stringify(out); }
  if(!vmRec) { out.reason='no-record-vm'; return JSON.stringify(out); }
  var it=(vmRec.$data||{}).newlist[0];
  var ai=it.appmsg_info && it.appmsg_info[0];
  if(!ai || String(ai.appmsgid)!=='2247485097') {
    out.reason='newlist[0] 不是 VectoSolve（appmsgid='+(ai&&ai.appmsgid)+'）';
    return JSON.stringify(out);
  }
  out.can_delete_status=ai.can_delete_status;
  out.is_deleted=ai.is_deleted;
  out.itemidx=ai.itemidx;
  out.i=ai.i;
  out.type=it.type;
  // 构造 handler 期望的 payload
  var payload={msgid:ai.appmsgid, idx:ai.itemidx, i:ai.i, type:it.type, item:it};
  out.payload={msgid:payload.msgid,idx:payload.idx,i:payload.i,type:payload.type};
  // emit
  bus.$emit('del-item:delete', payload);
  out.emitted=true;
  out.delQr_after=!!vmRec.$data.delQr;
  out.delData_after=JSON.stringify(vmRec.$data.delData||null).slice(0,300);
  out.ok=true;
  return JSON.stringify(out);
})()"""

r = cdp.eval(JS, refresh_context=True)
obj = json.loads(r)
print(json.dumps(obj, ensure_ascii=False, indent=2), flush=True)
time.sleep(4)
# 截图看是否弹出二维码
shot = cdp.send("Page.captureScreenshot", {"format": "png"})
p = os.path.join(ROOT, "tmp", "vectosolve_emit_del_%s.png" % time.strftime("%H%M%S"))
with open(p, "wb") as f:
    f.write(base64.b64decode(shot["result"]["data"]))
print("\n截图", os.path.relpath(p, ROOT))
print("【若弹出管理员二维码：请用微信扫码 + 手机点确认】", flush=True)
