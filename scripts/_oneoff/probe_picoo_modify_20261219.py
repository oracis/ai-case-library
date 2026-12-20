# -*- coding: utf-8 -*-
"""只读：探查 picoo 已发表文章（2247485167）修改页的真实正文 / 摘要 / 剩余修改额度。

不写任何东西（不 set、不 preview、不 submit）。needs 9222 headed + 登录态。
用法（起浏览器与本脚本须同一条命令内）：
    NO_PROXY='*' CHROME_HEADED=1 python -X utf8 \
        scripts/_oneoff/probe_picoo_modify_20261219.py
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
           "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)

import wechat_publish as wp           # noqa: E402
import wechat_set_digest as WSD       # noqa: E402

APPMSGID = "2247485167"               # 群发 appmsgid（published_appmsgid）
NEEDLE = "本文都不知道"

FIND_VUE = r"""(function(){
  var all=document.querySelectorAll('body *');
  for(var i=0;i<all.length;i++){
    var vm=all[i].__vue__;
    if(vm && vm.pageData && typeof vm.pageData.content==='string'
       && typeof vm.pageData.digest==='string' && typeof vm.request==='function'){
      window.__mv = vm;
      return JSON.stringify({found:true,
        content_len:vm.pageData.content.length,
        digest_len:vm.pageData.digest.length,
        digest:vm.pageData.digest,
        title:vm.pageData.title,
        max_text:vm.maxModifyTextCount||(vm.$data&&vm.$data.maxModifyTextCount),
        max_title:vm.maxModifyTitleCount||(vm.$data&&vm.$data.maxModifyTitleCount),
        max_digest:vm.maxDigestTextCount||(vm.$data&&vm.$data.maxDigestTextCount),
        url:location.href});
    }
  }
  return JSON.stringify({found:false, url:location.href,
    body_head:(document.body.innerText||'').slice(0,200)});
})()"""


def jload(raw):
    try:
        return json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return {}


def main():
    wp._autostart_chrome_if_needed(port=9222)
    cdp = wp.CDP(9222)
    tid, tok = wp._connect_mp(cdp)
    if not tok:
        raise SystemExit("NO_TOKEN（需人工扫码登录）")
    print("[token] ok", flush=True)

    row = WSD.remote_row(cdp, tok, APPMSGID)
    print("[已发表列表 row]", json.dumps(
        {k: row.get(k) for k in ("appmsgid", "title", "digest", "remain_modify_count",
                                 "modify_status", "appmsg_modified", "can_modify",
                                 "modify_wording", "content_url", "link")}
        if row else None, ensure_ascii=False)[:1200], flush=True)

    url = WSD.modify_url(APPMSGID, tok)
    t = cdp.new_target(url)["id"]
    cdp.connect_target(t)
    time.sleep(9)
    info = jload(cdp.eval(FIND_VUE, refresh_context=True))
    print("[vm]", json.dumps(info, ensure_ascii=False)[:900], flush=True)
    if not info.get("found"):
        raise SystemExit("✗ 未找到修改页 Vue 实例（掉登录或空壳页）")

    raw = cdp.eval("(function(){return window.__mv.pageData.content;})()",
                   refresh_context=True)
    if not isinstance(raw, str):
        raise SystemExit("✗ 读不到 pageData.content")
    with open(os.path.join(ROOT, "tmp", "picoo_published_content.raw"), "w",
              encoding="utf-8", newline="") as f:
        f.write(raw)
    print("[content] 长度 %d，已存 tmp/picoo_published_content.raw" % len(raw), flush=True)

    import html as H
    import re
    plain = H.unescape(H.unescape(raw))
    plain_txt = re.sub(r"<[^>]+>", "", plain)
    i = plain_txt.find(NEEDLE)
    print("[命中] %r in 正文: %s" % (NEEDLE, i >= 0), flush=True)
    if i >= 0:
        print("[上下文] %r" % plain_txt[max(0, i - 60):i + 80], flush=True)
    print("[连号标点]", re.findall(r"[。，；：][ \t]*[。，；：]", plain_txt)[:10], flush=True)
    print("[digest]", repr(info.get("digest"))[:300], flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
