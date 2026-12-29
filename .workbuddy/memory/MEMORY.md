# ai-case-library — 红线判据（精简版）

案例库 → 公众号「万物解释者」。动手前查 `docs/PRD.md`、`docs/CHANGELOG.md`（引用写 #N）；全文与命令名见 `.workbuddy/memory/PLAYBOOK-*.md` 与 `MEMORY-compact-20261201.md`。本文件只留判据。

## ① 环境与端点
1. `/c/…` `/d/…` 仅 Bash 有效；传 Windows Python 必须 `C:/` `D:/`，否则 `isfile` 静默 False。
2. DETACHED 随命令回收，起浏览器与测试须同一条命令；扫码必开窗（`headless=False`）。
3. 主端点关 thinking、换端点必验正文；secret 不擅自轮换，核验走免密脚本。
4. 「读」函数不许写盘；调 `get_*` 先确认无副作用。行尾走 atomicio 或 `newline=""`（pre-commit 已有两闸）。

## ② 选稿与补稿
5. FIFO：箱非空先发最久未发；`state=draft` 无论有无 remote_id 都不算已发。按八平台排期，掘金停发；少换登录环境、少反复登 CDP，「首页无提示」≠ 恢复。**已发判据三源并集（2026-12-28）**：公众号已发 = db `platform_posts` ∪ `wechat_published.json` ∪ `wechat_standalone.json`；`publish_slot._rows_wechat`、`publish_guard.check_dupe`（wechat）、`_published_pairs` 同一口径三本都读——只读 db 会漏 standalone-only 的已发（12-25 ep-010 扫码补账只写 standalone ⇒ 12-28 档期 `--new` 重发了一篇）。**停发**：掘金早已停发；思否（segmentfault）2026-12-28 用户明确「思否已经停了，不要再发了」⇒ 单一源 `publish_slot.RETIRED_PLATFORMS`（`scheduled_platforms` 永不选；`publish_one` run/main、`longtail_publish`、`segmentfault_cdp_publish`、`sync_longtail` 全硬拒，无绕过开关；平台登记保留在 13 项里，恢复须用户明确解除并改该单一源）。**发前必跑（2026-12-29 用户要求）**：每次全平台发布前先只读跑 `publish_slot.py --draft-gaps`，确认当日无「无稿轮空」缺口，有缺口先补稿再发。用法：`python -X utf8 scripts/publish_slot.py --draft-gaps`（可加 `--day YYYY-MM-DD` 预演某天、`--platform <名>` 限定单平台；`scripts/ledger_health.py --draft-gaps` 调同一 `outstanding_no_draft()` 判据）。判据三条件同时成立才报缺口：① `decide()` 给出 kind 且 `need_new_draft=True`（源耗尽须新写，非冻结/达上限）；② 当日该平台台账无真发记录（补稿重发后自动消失）；③ 不在 `data/no_draft_waivers.json` 当日豁免名单。输出：零缺口 `✓ 日期 无「无稿轮空」缺口`、rc=0；有缺口逐平台列原因、rc=1（红线 #6）。处置：按 #2/#7 自己补厚稿再发、不许轮空；确要停发须用户明确否决并写入 `data/no_draft_waivers.json`（`{日期: [平台]}`）；`--allow-same-kind` 是显式改发另一类的合法出口，不算轮空。
6. **内容禁区（高于 FIFO 与闸全绿）**：宗教相关一律不发；用户明确否决/被拒的稿不得重发或改稿再发。
7. **无稿就补，不许甩回用户**：有旧稿在旧稿上改（不另起新稿），没有就新写、不轮空。「无稿/空产物闸红」是触发补稿/改稿再发的信号，默认自己写厚稿并走官方通道改正文；禁止先问「发不发/补不补」。写稿属内部动作，不受「发布先确认」覆盖。需用户点头的只有：发布/覆盖/批量改文案、内容禁区、改已发布、批量改台账、git 提交、数字裁定（删完全重复草稿按 #21 直接做）。

## ③ 写稿与数字
8. 先厚后薄：新 case 直接 2000+ 深度稿，其他形态裁剪；不许先薄后灌水凑字。薄稿不直接发（600 字稿被驳回、同标题 2000+ 可过审）。
9. 改写归模型、事实裁定归代码，不让模型做除法。标题＝产品说明，禁金额、禁破折号、禁期号；已发表只许小改，整句重写只能删了重建。
10. 收入是快照不是现值，一律回源；「累计数」≠「当期数」；ARR 是折算值；徽标是站点级声明，抓到官网≠官方，不许上调核实等级；`verified_at` 是快照日，不让 now 覆盖。
11. 稿件禁写「出处：…官方官网（快照日）」类显式来源行——来源只放 HTML 注释，正文出现易判「营销导流」。正文禁自家域名。

## ④ 生成链路（单一源）
12. `scripts/gen_platform_md.py` 落盘前 `guard_thickness()` 验 `MIN_THICK_CHARS=2000`（`body_char_count()` 剥标题/注释/Markdown/空白），不足拒写且退出码非零，`--overwrite` 同样拦。默认 render 薄稿 → `gen_thick.expand_with_llm()`（`ai_verify.llm()`，免 key 主端点 + 降级）按 `TONE` 平台调性扩写到 2000+；再 `de_ai.de_ai()` 去 AI 味（去套话/表单式前缀/排比/空洞收尾），确定性守卫锁死数字（不编新数、保留率≥80%）、meta_scrub、厚度、`platform_tone.tone_issues()` 调性（只拦新增禁忌），任一不过自动回退原文。`--no-llm` 保留纯离线路径。
13. 确定性守卫不交给模型自觉：数字必须来自 case 素材（`draft_case_text.extract_numbers`）；来源元叙述走 `meta_scrub` 碰见就改掉；措辞走 `SCRUB_RULES` 洗强断言后复检红线。
14. 调性体检注释 `<!-- 调性体检：… -->` 由 `gen_platform_md.ensure_tone_comments(platform,case,txt)` 幂等写在**标题旁 + 文末各一份**；所有成稿路径统一调用（`gen_thick`、`gen_platform_md.main`、`gen_case_drafts.write_one`、`make_article`、`gen_anti_articles`）。注释不计厚度、不污染正文。
15. `scripts/meta_scrub.py`：`scan()` 判「快照时点/不是现值/是快照/支付网关(API)直读/verification=」，放行 HTML 注释与概念讲解；`scrub()` 确定性改写而非拒发，保留全部数字。接入 `gen_thick` 与 `publish_one.run_gates()` 开头 `_scrub_pack_before_publish()`（写回 md/html/note.json）；已发布 `out/` 不动。批量清存量草稿 `python -X utf8 scripts/meta_scrub.py --apply` 只扫 `drafts/`。不变量：scrub 后 scan 归零。
16. 平台形态单一源 `scripts/platform_shape_guard.py`：小红书＝短笔记 ≤1000 字、标题 ≤20，禁 2000+ 厚稿规则/扩写/`patch_thick_pack.py`；AI case 与游戏稿统一 5 张 2160×2880 浅米色卡（品牌头「拆解海外」、AUTOFIT/GROW_JS），封面嵌该期游戏专属真画面；`guard_xhs_pack` 验非纯色与尺寸一致，禁通用截图覆盖；`reap_editors.is_xhs_editor_url` 覆盖全部 `/publish/publish*` 与 `/publish/update*`；已发布笔记不支持原地换图，修图只能删旧重发+双回读+回填台账。B站二号游戏线须过 `guard_b2_game_ready()`（标题表有条目且 ≤30 字、游戏仓 `article-free.md` 与 `meta.json(title_alt)` 存在、`topics.json` 含 slug），缺任一项直接 block 不许改选绕过；只发免费变体，9224 端口与 `chrome-bili2-profile` 成对，aid 须用匿名空间 API `mid=409825959` 独立回读回填。

## ⑤ 发布与回读
17. 禁 `gen_platform_md --overwrite`（洗掉人工长稿），确需批量重建单独确认；`publish_one` 默认干跑。阿里云跳文章页只算已提交、改已发布重进审核、滑块人工拖；腾讯云功能罗列式判「广告」，easymix 不再发。B站二号额度独立，free 变体须核「它是什么」「零成本到什么程度」两节齐全且 ≥500 字。
18. **发布成功 = 已发表列表按标题命中 + 公开页回读正文**，缺一不可（阿里云另查无横幅）；200 / `articleId` / `rc=0` 都不算证据。**头条附加判据（12-28 demopolish 复盘）**：文章列表接口同时吐审核中稿（`itemStatus=10/visibilityLevel=0`），只有 `itemStatus=20` 才算已发表，命中 `10` 不得记 published（`fetch_published_articles`/`published_index`/对账已过滤，`publish_api_one` 未命中 20 记 auditing+pgc_id）；9223 必须**有头**（`_launch_9223.py` 默认有头，`publish_one`/`grab_anti_token` 实测 UA 无头直接拒，headless 下头条写操作全不落库且不报错）；`auditing` 行不写 `published_at`（`mark_auditing` 显式 None、`manifest_audit` 查 db+manifest 两侧），否则会被按日统计算成已发。
19. 篇数：`全部(N)` 含回收站与撤回稿不算已发；`published_at` 只属 published 行（以 JSON 为准）；补台账不算；`today_count` 只交叉校验。报 failed 先查列表别重发，没跑通不许写「已修好」；被平台拒如实记阻塞，不删旧建新绕路。
20. 删完全重复草稿可直接做：删前只读清单、删后接口+UI 双回读；测试稿（标题含「自检」「测试」）一并清。
21. **公众号正文只经 `_set_body`（官方 API）写**；取正文用 `read_draft_body()`，**永不**读 `#js_editor` 整个容器的 innerHTML（会把工具栏写进正文）——判据 `publish_guard.editor_ui_residue`、提交闸 `check_wechat_regress.py`；`/s/` 短链只能从接口原样复制。群发后公众号 id 会变脸，真 id 另记字段、发完必回填。

## ⑥ 台账与提交历史
22. 真值以 db 为准，`cases.json` 是镜像但为超集（db 为子集、表外字段静默丢弃）⇒ **禁止从 db 重建整本写回**，子集视图只许对账；审 diff 看值被清空/键被删。清空字段不能靠 upsert，只能一条 UPDATE；manifest 整本重刷，单条改就改 JSON + 一条 SQL；审计说明别写 `platform_posts.note`。整份重写台账不许与晋升/发布并发，晋升完立刻提交；永不 checkout 回滚台账。
23. **git 提交后自动推、不用再确认也不用手动跑**：`core.hooksPath=.githooks`，`post-commit` 自动推当前分支并同步 main/data、跑 `rewrite_ledger.py`，提交后独立 `git ls-remote origin` 回读；仅离线/amend 等非快进场景用 `AI_SKIP_AUTOPUSH=1`。同步即全检走 `scripts/git_sync_auto.py`（仅纯快进才同步，分叉/工作区脏则跳过不强推）。
24. **CHANGELOG 编号连续、一条提交一个号**（历史从 #260 起编，不等于 `git rev-list --count HEAD`）；补记/整理不开新号，写成该条下 `### 补记`。内容一次成型再定号，别反复 amend + 强推。`scripts/rewrite_ledger.py` 从 reflog 抓脱离 main 的 sha 追加进 `docs/rewrite-ledger.md`，禁用 replace_all 逐条替换旧 sha。改写历史三步：`git reset --soft` → `AI_SKIP_AUTOPUSH=1 git commit --amend` → `git push --force-with-lease`；改完 `git diff <旧 sha> HEAD` 对树 + `rewrite_ledger.py --check` rc=0 + 回读远端编号序列。

## ⑦ 标题、封面与线上纠错
25. 单一源 `scripts/ext_ep_title.py`：游戏厅 `ext-ep-*` 标题读 `data/toutiao_titles.json` 并过 `strip_episode_no()`，禁期号与过简标题；`publish_one._gate_title`、`publish_guard.TITLE_EPISODE`、各同步/发布路径全接单一源，禁从游戏仓 h1 直取标题。
26. 封面必须是案例专属、禁通用几何占位图：`publish_guard.is_placeholder_cover()` = sha256 黑名单 + 通用 IDAT 熵判据 `is_generic_placeholder_cover()`，接入 `check_cover`；游戏稿用 ImageGen 生专属画面再 `_oneoff/scale_preview.py` 缩到 1920 宽 <5MB，禁标准库画几何图。上传防竞态：头条等线上 URL 再点选，CSDN `csdn_set_cover.py` 排除旧 csdnimg URL 按 naturalWidth 取新图，走官方 `save_article(..., cover_type="1", via="browser")` 并回读 og:image。
27. 已发布线上错标题/首行**原地改、不删旧建新**：头条 `_oneoff/toutiao_published_recover.py --retitle`、阿里云 `aliyun_retitle.py --aid`、博客园 `cnblogs_publish.py edit --post-id`、CSDN `_oneoff/csdn_retitle.py`；改完线上标题 + 公开页双回读并回填台账。新期次先在案例库过总闸再同步游戏仓，禁绕过 `publish_guard` 直发。

## ⑧ 一次性脚本命名
28. `scripts/_oneoff/` 新脚本用稳定语义名、同类覆盖式复用，禁带日期（日期只进 git 时间/CHANGELOG #N/工作日志）；`tmp/` 只放临时文件。删前只读清单确认未被引用，删后 git 可追踪恢复。
