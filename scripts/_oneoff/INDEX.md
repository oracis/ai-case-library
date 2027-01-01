# scripts/_oneoff/ 索引与事故对应表

> 生成口径（2026-12-31，见 CHANGELOG #415）：本目录 164 个带日期的一次性脚本已全部改为稳定语义名（红线 #28 存量治理）。
> 日期只保留在「事故日期」列；工作日志（.workbuddy/memory/YYYY-MM-DD.md）是历史记录，其中出现的旧带日期名按「旧名」列反查新名。
> 新增一次性脚本：稳定语义名 + 同类覆盖式复用，禁止再带日期（红线 #28）；同类事故改既有脚本，不开新文件。

| 稳定名 | 旧名（带日期） | 事故日期 | CHANGELOG #N | 用途 |
|---|---|---|---|---|
| `align_caliber.py` | `align_caliber_20261112.py` | 2026-11-12 | -- | 人工裁定：晋升前对齐口径错位 + 补齐 3 条必勾。 |
| `align_manifest_db.py` | `align_manifest_db_20261130.py` | 2026-11-30 | -- | 对齐 `publish_manifest.json` 与 SQLite `platform_posts` 的历史… |
| `align_polifly_caliber_headline.py` | `align_polifly_caliber_headline_20261130.py` | 2026-11-30 | #290 | 把 polifly 的 caliber/headline 与新版 metric_note 对齐（承接 #272）。 |
| `apply_fit_scores.py` | `apply_fit_scores_20261106.py` | 2026-11-06 | -- | ⛔ 已封存，禁止运行（PRD #186）—— 历史一次性脚本，仅留作复现留档。 |
| `apply_published_at_batch.py` | `apply_published_at_batch_20261112.py` | 2026-11-12 | -- | 把 tmp/_published_truth_report_20261112.json 里 82 条有远端真值证据的 |
| `apply_refresh_plan.py` | `apply_refresh_plan_20261112.py` | 2026-11-12 | -- | 第 2、3 项第三步：把替换计划写入台账，并做全量断言回读。 |
| `audit_repro43_caliber.py` | `audit_repro43_caliber_20261130.py` | 2026-11-30 | #264 | 只读扫描《43 个可复制的 AI 产品》的金额口径（2026-11-30）。 |
| `backfill_interrupted_ledger.py` | `backfill_20261116.py` | 2026-11-16 | -- | 2026-11-16 全平台发布一轮里被中断丢写的台账（六家）。 |
| `backfill_batch_url.py` | `backfill_batch_url_20261130.py` | 2026-11-30 | #290 | 批量把公众号主台账缺的 url 补进三表（默认干跑）。 |
| `backfill_bili2_cooldock.py` | `backfill_bili2_cooldock_20261204.py` | 2026-12-04 | #298 | B站二号 cooldock 补账：把「其实已发」的真值写进三本账（默认干跑）。 |
| `backfill_bili_lancer.py` | `backfill_bili_lancer_20261201.py` | 2026-12-01 | #278 | B站 Lancer.app 假失败真发后的补账（2026-12-01）。 |
| `backfill_bili_lancer_public_url.py` | `backfill_bili_lancer_public_url_20261201.py` | 2026-12-01 | #279 | 补 B站 lancer-app 公开页 URL 到 db + manifest（2026-12-01）。 |
| `backfill_campfire_caliber.py` | `backfill_campfire_caliber_20261130.py` | 2026-11-30 | #264 | 把 campfire 的 $500K 从 MRR 改成 ARR（2026-11-30 回源纠正）。 |
| `backfill_csdn_trustmrr.py` | `backfill_csdn_trustmrr_20261120.py` | 2026-11-20 | -- | 补 CSDN `trustmrr` 新稿的 article id（发布回包 article_id=None）。 |
| `backfill_title_cover.py` | `backfill_title_cover_20261130.py` | 2026-11-30 | -- | 补登 wx- 假 id 认回的真 case 到 wechat_title_overrides / cover_r… |
| `backfill_trustmrr_url.py` | `backfill_trustmrr_url_20261130.py` | 2026-11-30 | #290 | 把 trustmrr 两篇同稿的第二篇 URL 补进主台账（默认干跑）。 |
| `backfill_wx_freedoom.py` | `backfill_wx_freedoom_20261128.py` | 2026-11-28 | -- | 公众号 Freedoom 已发侧漏登补账（2026-11-28）。 |
| `backfill_wx_orphans.py` | `backfill_wx_orphans_20261130.py` | 2026-11-30 | #290 | 补登 4 条公众号线上孤儿到主台账（默认干跑）。 |
| `bili2_ai_publish_uizze.py` | `bili2_ai_publish_uizze_20261201.py` | 2026-12-01 | #284 | B站二号 AI case 发布（uizze 2026-12-01）——复用 9224 启动，回读按已发表列表。 |
| `bili2_cover_fix.py` | `bili2_cover_fix_20261201.py` | 2026-12-01 | #285 | 给 B站**已发布**专栏换封面（走 edit/opus，不是草稿箱那套 cover_one）。 |
| `bili2_drop_last_para.py` | `bili2_drop_last_para_20261201.py` | 2026-12-01 | #286 | B站二号已发布专栏：删掉正文末尾指定那一段（其余段原样回传）。 |
| `build_article_evidence.py` | `build_article_evidence_20261128.py` | 2026-11-28 | -- | 一次性：把 11-23 公众号文章拆出的 3 条候选固化为可回源证据块。 |
| `build_drafts_render.py` | `build_drafts_20261213.py` | 2026-12-13 | -- | 全平台补稿：把已验证的 2000+ 厚稿渲染到今日各平台产物路径。 |
| `build_drafts_game.py` | `build_drafts_20261214.py` | 2026-12-14 | #329 | 全平台补稿：把今日 10 入口的游戏稿补到闸绿。 |
| `check_yun_status.py` | `check_yun_status_20261125.py` | 2026-11-25 | -- | 两朵云「审核中 / 已驳回 / 已发布」登录态复查（只读 DOM，不点任何按钮）。 |
| `chk_ali_published_tab.py` | `chk_ali_20261219.py` | 2026-12-19 | #356 | （无 docstring） |
| `chk_tc_published_tab.py` | `chk_tc_20261219.py` | 2026-12-19 | #356 | （无 docstring） |
| `clean_commit_sideeffects.py` | `clean_commit_sideeffects_20261123.py` | 2026-11-23 | -- | 提交前清理本轮 publish_one.py 的两处写盘副作用（11-23）。 |
| `clean_drafts_watermark.py` | `clean_drafts_watermark_20261128.py` | 2026-11-28 | -- | 批量清 `drafts/**.md` 的 `> 平台：… ｜ 状态：…` 管线水印行（2026-11-28）。 |
| `clean_openttd_tone_note.py` | `clean_openttd_tone_note_20261214.py` | 2026-12-14 | -- | 清掉公众号已发表稿 ext-ep-007-openttd(2247485179) 正文/摘要里可见的调性注释。 |
| `clean_wechat_file_notes.py` | `clean_wechat_file_notes_20261130.py` | 2026-11-30 | -- | 清掉 `platform_posts(platform='wechat')` 里 `note='file='` … |
| `cnblogs_cover_fix.py` | `cnblogs_cover_fix_20261201.py` | 2026-12-01 | #285 | 给已发布的博客园文章补「真封面」——走 MetaWeblog 官方 XML-RPC，零 CDP。 |
| `csdn_cover_fix.py` | `csdn_cover_fix_20261201.py` | 2026-12-01 | #285 | 给 CSDN **已发布**文章重设封面（saveArticle 带 cover_images，不新建文章）。 |
| `diag_bili2_cooldock.py` | `diag_bili2_cooldock_20261204.py` | 2026-12-04 | -- | 只读诊断：B站二号 cooldock 悬空稿（草稿 380886 → 47030 已失效、列表无命中）。 |
| `diag_bili2_mausbot.py` | `diag_bili2_mausbot_20261202.py` | 2026-12-02 | -- | 只读诊断：B站二号 mausbot 悬空稿 aid=380628 到底在哪。 |
| `expand_zhihu_ep015.py` | `expand_zhihu_ep015_20261219.py` | 2026-12-19 | #356 | 知乎 ext-ep-015-openrct2 薄稿扩写：451 字 -> 2000+ 厚稿。 |
| `fix_wechat_standalone_dangling.py` | `fix_20261112_ledger.py` | 2026-11-12 | -- | 定点补正（一次性，可复核）。 |
| `fix_aliyun_body_notfound.py` | `fix_aliyun_body_notfound_20261219.py` | 2026-12-19 | #356 | 修复阿里云已发布文章 1802095（20-0）正文首行坏图 —— v2（带抓 toast / 网络响应）。 |
| `fix_aliyun_cover_swap.py` | `fix_aliyun_cover_20261219.py` | 2026-12-19 | #356 | 阿里云已发布文章 1802095（20-0）换封面：旧首图误用公众号模板（「拆解海外 · 第 1 篇」）。 |
| `fix_aliyun_published_at.py` | `fix_aliyun_published_at_20261125.py` | 2026-11-25 | #340 | 修正 published_at 请用 scripts/fix_published_at.py |
| `fix_bankconv_sceneai_caliber.py` | `fix_bankconv_sceneai_caliber_20261201.py` | 2026-12-01 | #292 | 一次性：对齐 bankconv / sceneai 晋升后案例的 headline / one_liner 与核… |
| `fix_bili1_voice_body.py` | `fix_bili1_voice_body_20261208.py` | 2026-12-08 | -- | 一次性：把 B站一号 FIFO 队首 ai-voice-calls 草稿（aid=344832）正文 |
| `fix_caliber_align.py` | `fix_caliber_align_20261120.py` | 2026-11-20 | -- | 一次性修复（2026-11-20，PRD #210）：本轮入库 2 条非订阅制案例的口径对齐。 |
| `fix_coral_ledger.py` | `fix_coral_ledger_20261111.py` | 2026-11-11 | -- | 同步公众号 2247485052 改标题/摘要后的本地三处镜像（PRD #135）。 |
| `fix_coral_title.py` | `fix_coral_title_20261111.py` | 2026-11-11 | -- | 把公众号已发表 Coral（appmsgid 2247485052）标题/摘要里的「——」改成「，」。 |
| `fix_crossassign.py` | `fix_crossassign_20261113.py` | 2026-11-13 | -- | 收尾第五批：修刷新脚本在「订阅数 / 客单价 / MRR 同句」时的交叉写错。 |
| `fix_draft_caliber.py` | `fix_draft_caliber_20261201.py` | 2026-12-01 | #292 | 一次性：修正 2026-12-01 入库 10 条草稿的两处口径问题。 |
| `fix_health_two_tc.py` | `fix_health_two_tc_20261214.py` | 2026-12-14 | #329 | 体检两项收尾（用户「ext-top-arcade-78 和 autoreels-ai 也一起修了」）。 |
| `fix_history_alerts.py` | `fix_history_alerts_20261123.py` | 2026-11-23 | -- | 一次性：修复 2026-11-23 全平台发布后的历史告警。 |
| `fix_juejin_manifest_text.py` | `fix_juejin_manifest_text_20261214.py` | 2026-12-14 | #329 | 文本级精确改 publish_manifest.json 里 6 条 juejin state（最小 diff）。 |
| `fix_mirror_bili_draft_ids.py` | `fix_ledger_20261205.py` | 2026-12-05 | -- | 用户裁定：补头条/B站发布镜像 + 清 B站 5 条残留草稿 ID。 |
| `fix_ledger_round2.py` | `fix_ledger_round2_20261111.py` | 2026-11-11 | #340 | 回填 remote_id 请用 scripts/backfill_remote_id.py |
| `fix_ledger_round.py` | `fix_ledger_round_20261111.py` | 2026-11-11 | #340 | 修正 published_at 请用 scripts/fix_published_at.py |
| `fix_nethack_draft_cover.py` | `fix_nethack_draft_cover_20261214.py` | 2026-12-14 | #329 | 给 B站草稿「游戏厅：NetHack」(article_id=349471) 补封面。 |
| `fix_one_liner_caliber2.py` | `fix_one_liner_caliber2_20261112.py` | 2026-11-12 | -- | 第二批：历史 13 条 one_liner 与门面口径冲突，并按证据纠正 6 条 caliber。 |
| `fix_one_liner_caliber.py` | `fix_one_liner_caliber_20261112.py` | 2026-11-12 | -- | 补修：18 条 last_30d 案例的 one_liner 仍写 MRR + 2 条过期快照补时点。 |
| `fix_openttd_style.py` | `fix_openttd_style_20261214.py` | 2026-12-14 | #329 | 修复公众号已发表稿 ext-ep-007-openttd(2247485179) 的样式污染（2026-12-1… |
| `fix_picoo_char_body.py` | `fix_picoo_char_body_20261219.py` | 2026-12-19 | #355 | 一次性：给公众号已发表稿 picoo（2247485167）正文补回丢掉的后半句（真提交）。 |
| `fix_picoo_metrics.py` | `fix_picoo_metrics_20261208.py` | 2026-12-08 | #335 | 回源订正 picoo 的 metric_note 矛盾字段。 |
| `fix_picoo_published_body.py` | `fix_picoo_published_body_20261219.py` | 2026-12-19 | #355 | ⛔ 已作废的路线（2026-12-19 实测）：给公众号已发表稿 picoo（2247485167）补回后半句。 |
| `fix_polifly_summary_caliber.py` | `fix_polifly_summary_caliber_20261201.py` | 2026-12-01 | #292 | 一次性：把 polifly 的 summary 素材卡近 30 天收入从表格行改回台账裁定的 snapshot 行。 |
| `fix_repro31_score.py` | `fix_repro31_score_20261130.py` | 2026-11-30 | #261 | 修复 31 条历史版的两份 HTML：四维分母 /16 -> /20（2026-11-30）。 |
| `fix_subs_tail.py` | `fix_subs_tail_20261113.py` | 2026-11-13 | -- | 收尾第六批：`china_fit.note` / `solo_fit.delivery_note` 里的订阅数与… |
| `fix_tc_dup_ledger.py` | `fix_tc_dup_ledger_20261214.py` | 2026-12-14 | #329 | 腾讯云重复稿 2777761 删除后：db + manifest 台账降级 deleted。 |
| `fix_tc_easymix_state_rejected.py` | `fix_tc_easymix_state_rejected_20261126.py` | 2026-11-26 | -- | 修 easymix 腾讯云台账的非法状态（2026-11-26）。 |
| `fix_tc_incident.py` | `fix_tc_incident_20261111.py` | 2026-11-11 | -- | 11-11 腾讯云误发事故：按公开页真实内容认账，清掉假 published 行。 |
| `fix_tc_sleek_draft.py` | `fix_tc_sleek_draft_20261130.py` | 2026-11-30 | -- | 清掉腾讯云 sleek-design 台账里串号的 draft_id。 |
| `fix_text_metrics.py` | `fix_text_metrics_20261112.py` | 2026-11-12 | -- | 第三批：正文金额/订阅数对齐「实测快照」（PRD #152）。 |
| `fix_two_stale_cases.py` | `fix_two_stale_cases_20261112.py` | 2026-11-12 | -- | 第 1 项：claw-mart / webclaw 两条台账门面数字滞后，回源 2026-11-12 一手快照整… |
| `fix_wechat_harper_body.py` | `fix_wechat_harper_body_20261208.py` | 2026-12-08 | -- | 一次性：把 harperai 平台草稿正文按台账裁定修正（2026-12-08）。 |
| `fix_wechat_ledger_betting_tips.py` | `fix_wechat_ledger_betting_tips_20261125.py` | 2026-11-25 | -- | 修 `data/wechat_published.json` 里 betting-tips 的台账漂移（单键手术）。 |
| `fix_wechat_vectosolve_body.py` | `fix_wechat_vectosolve_body_20261210.py` | 2026-12-10 | -- | 一次性：把 VectoSolve 平台草稿正文按干净本地稿整篇替换（2026-12-10）。 |
| `fix_wx_orphan_published_at.py` | `fix_wx_orphan_published_at_20261130.py` | 2026-11-30 | #337 | 把 4 条新补公众号孤儿的 published_at 校正为公开页真时点（默认干跑）。 |
| `fix_xhs_backfill_11.py` | `fix_xhs_backfill_11_20261216.py` | 2026-12-16 | #340 | 回填 remote_id 请用 scripts/backfill_remote_id.py |
| `fix_xhs_chatsell.py` | `fix_xhs_chatsell_20261130.py` | 2026-11-30 | -- | 补账：小红书 2026-11-30 FIFO 发出 chatsell-co（脚本未对上 case id）。 |
| `fix_xhs_duplicate.py` | `fix_xhs_duplicate_20261125.py` | 2026-11-25 | -- | 清小红书重复稿后的台账收尾（2026-11-25）。 |
| `fix_xhs_staticrun.py` | `fix_xhs_staticrun_20261128.py` | 2026-11-28 | -- | 小红书 static-run 发布后台账规整（2026-11-28）。 |
| `fix_xhs_vectosolve.py` | `fix_xhs_vectosolve_20261215.py` | 2026-12-15 | #340 | 回填 remote_id 请用 scripts/backfill_remote_id.py |
| `fix_zhihu_ledger_status.py` | `fix_zhihu_ledger_status_20261130.py` | 2026-11-30 | -- | 知乎草稿台账：把与 db / 线上不一致的 status 纠回真值（2 行）。 |
| `gen_case_covers.py` | `gen_case_covers_20261201.py` | 2026-12-01 | #336 | gen_case_covers.py — 给 12-01 发出去的 4 篇出 case 专属封面 |
| `gen_cover_20-0.py` | `gen_cover_20-0_20261219.py` | 2026-12-19 | #356 | 给 20-0 生成护栏认的封面 out/articles/20-0-cover.png。 |
| `game_thick_mother.py` | `gen_thick_20261211.py` | 2026-12-11 | -- | 全平台发布：薄稿重写厚（信息增量式，非灌水）。 |
| `install_hooks_2skills.py` | `install_hooks_2skills_20261128.py` | 2026-11-28 | -- | 11-28 给两个自有 SSH skill 仓补装五文件钩子方案。 |
| `install_hooks_4repos.py` | `install_hooks_4repos_20261128.py` | 2026-11-28 | -- | 11-28 给 4 个 SSH 会话仓统一装 pre/post-commit + 安装脚本 + README 说明。 |
| `make_repro43.py` | `make_repro43_20261130.py` | 2026-11-30 | #264 | 按当前库重跑《43 个可复制的 AI 产品》HTML 母版（2026-11-30）。 |
| `mark_aliyun_published.py` | `mark_aliyun_published_20261125.py` | 2026-11-25 | -- | 阿里云 6 条 auditing 真相回填（2026-11-25）。 |
| `mark_tc_easymix_rejected2.py` | `mark_tc_easymix_rejected2_20261125.py` | 2026-11-25 | #337 | easymix 腾讯云三次提交（2793275）被驳回 → 台账改判 draft（2026-11-25）。 |
| `mark_tc_easymix_rejected4.py` | `mark_tc_easymix_rejected4_20261126.py` | 2026-11-26 | -- | easymix 第四次驳回止损：台账记账 + 不再重试（2026-11-26）。 |
| `mark_tc_rejected2.py` | `mark_tc_rejected2_20261219.py` | 2026-12-19 | #356 | 腾讯云 genius-ai / sandra-ai 驳回改稿重提后第二次驳回：止损记账（2026-12-19）。 |
| `mark_tc_rejected.py` | `mark_tc_rejected_20261125.py` | 2026-11-25 | -- | 腾讯云三条挂 auditing 的行 → 按登录态真值改判（2026-11-25）。 |
| `mark_xhs_deleted.py` | `mark_xhs_deleted_20261125.py` | 2026-11-25 | -- | 把 ai-prank-call 的 manifest 小红书条目改成 deleted（2026-11-25 用户… |
| `migrate_tmp_to_oneoff.py` | `migrate_tmp_to_oneoff_20261111.py` | 2026-11-11 | -- | 把 docs/ 引用到的 tmp/*.py 迁入已跟踪的 scripts/_oneoff/。 |
| `prd_slim_migrate_logs.py` | `prd_slim_20261126.py` | 2026-11-26 | -- | PRD 瘦身：§6/§6.1 日志迁 CHANGELOG.md，PRD 留指针并刷新过时项。 |
| `prep_publish_ai_backfill.py` | `prep_publish_20261216.py` | 2026-12-16 | #329 | 全平台发布：非 FIFO 入口补厚稿并摆位到产物路径。 |
| `prep_publish_ai_fallback.py` | `prep_publish_20261219.py` | 2026-12-19 | #356 | 全平台备稿：非 FIFO 入口补厚稿并摆位到产物路径。 |
| `probe_bili2_cooldock_truth.py` | `probe_bili2_cooldock_truth_20261204.py` | 2026-12-04 | -- | 只读取真值：cooldock 在 B站二号的真实 aid / 标题 / 发布时间 / 正文字数。 |
| `probe_coral_title.py` | `probe_coral_title_20261111.py` | 2026-11-11 | -- | 只读：回读公众号已发表 Coral 的标题 + 修改页上限/剩余次数。 |
| `probe_picoo_char_modify.py` | `probe_picoo_char_modify_20261219.py` | 2026-12-19 | #355 | 只读探查（不 submit、不消耗修改次数）：picoo 已发表正文逐字修改机制。 |
| `probe_picoo_modify.py` | `probe_picoo_modify_20261219.py` | 2026-12-19 | #355 | 只读：探查 picoo 已发表文章（2247485167）修改页的真实正文 / 摘要 / 剩余修改额度。 |
| `probe_picoo_modify_mech.py` | `probe_picoo_modify_mech_20261219.py` | 2026-12-19 | #355 | 只读探查：picoo 修改页（2247485167）正文修改到底怎么提交。 |
| `probe_tc_draft.py` | `probe_tc_20261220_draft.py` | 2026-12-20 | #358 | 12-20 探测：草稿 366149（genius-ai）/ 365844（sandra-ai）现状 + art… |
| `probe_tc_edit2815819.py` | `probe_tc_20261220_edit2815819.py` | 2026-12-20 | #358 | 12-20 探测：write-new/2815819?draftId=366149 是否回填；以及现有 tab … |
| `probe_tc_status2.py` | `probe_tc_20261220_status2.py` | 2026-12-20 | #358 | 12-20 重提后回读：两篇 articleList 现状 + 匿名公开页 + 下载线上封面图核对新封面。 |
| `probe_tc_drafts.py` | `probe_tc_drafts_20261111.py` | 2026-11-11 | -- | 只读回读腾讯云草稿箱清单（不写平台侧）。2026-11-11 腾讯云事故复核用。 |
| `probe_tc_easymix.py` | `probe_tc_easymix_20261126.py` | 2026-11-26 | -- | 只读探查：腾讯云 easymix 重发前的两个硬闸证据（2026-11-26）。 |
| `promote_wagiff.py` | `promote_wagiff_20261128.py` | 2026-11-28 | -- | Wagiff 已发侧定点补账（2026-11-28）。 |
| `prune_orphans.py` | `prune_orphans_20261113.py` | 2026-11-13 | -- | 一次性：清理 OSS 上「远端有、本地 public 没有」的孤儿对象（2026-11-13）。 |
| `readback_picoo_published.py` | `readback_picoo_published_20261219.py` | 2026-12-19 | #355 | 只读：独立回读 picoo（2247485167）修改后的线上正文。 |
| `rebind_today.py` | `rebind_today_20261125.py` | 2026-11-25 | -- | 补回 2026-11-25 被工作区重置洗掉的发布台账（单条 UPDATE/INSERT + manifest … |
| `rebuild_toutiao_uizze.py` | `rebuild_toutiao_uizze_20261219.py` | 2026-12-19 | #356 | 把 drafts/deep/uizze.md（2426字厚稿）重建为头条 article.html。 |
| `rebuild_vectosolve.py` | `rebuild_vectosolve_20261210.py` | 2026-12-10 | -- | 公众号 VectoSolve 删了重建编排脚本（依 PLATFORM_NOTES 799-808 + CHANG… |
| `recheck_timeout.py` | `recheck_timeout_20261201.py` | 2026-12-01 | #293 | 只读复核：对 12-01 逐字节验收里 14 个 curl rc=28（连接超时）的对象逐个串行复取。 |
| `record_cnblogs_manifest.py` | `record_cnblogs_manifest_20261125.py` | 2026-11-25 | -- | 给 publish_manifest.json 补一条 cnblogs 记录（单键合并，不整本重刷）。 |
| `refresh_snapshot_drift.py` | `refresh_snapshot_drift_20261130.py` | 2026-11-30 | #290 | 把 storeradar / studizy / bridgly 的采集快照刷新为页面现值（用户裁定 #275）。 |
| `regen_cover_tc.py` | `regen_cover_tc_20261220.py` | 2026-12-20 | #358 | 腾讯云两篇驳回稿（genius-ai / sandra-ai）换封面：重出 16:9 中性工程封面。 |
| `remove_timepoint_vectosolve.py` | `remove_timepoint_vectosolve_20261210.py` | 2026-12-10 | -- | 改公众号已发布文章 VectoSolve（appmsgid 2247485097）正文：删掉「数据时点：...」… |
| `repair_campfire_metrics_doublejson.py` | `repair_campfire_metrics_doublejson_20261130.py` | 2026-11-30 | #315 | 修复 2026-11-30 campfire 回源写盘中整行 JSON 字段被双重编码的回归。 |
| `resolve_eol_writers.py` | `resolve_eol_writers_20261201.py` | 2026-12-01 | -- | 对 EOL 写点做「一级数据流」回解：把裸变量还原成它被赋值的表达式。 |
| `resolve_number_adjudication.py` | `resolve_number_adjudication_20261207.py` | 2026-12-07 | #323 | 数字裁定落地：把 ai-math-solver 遗留薄稿产物里的旧队列快照数字， |
| `resubmit_tc_rejected.py` | `resubmit_tc_rejected_20261219.py` | 2026-12-19 | #413 | 腾讯云驳回稿改稿重提：在**原文章编辑页** write-new/<articleId> 换正文/标题再「确认发… |
| `resync_page_values.py` | `resync_page_values_20261201.py` | 2026-12-01 | #290 | 把 storeradar / studizy / bridgly 从 S3 裁定值回退到当前页面值（用户裁定 2… |
| `retone_storeradar_draft.py` | `retone_storeradar_draft_20261201.py` | 2026-12-01 | #276 | 把 storeradar 正文草稿的门面从 MRR 改为 last_30d（用户裁定 2026-12-01）。 |
| `retry_drafts.py` | `retry_drafts_20261214.py` | 2026-12-14 | #329 | 12-14 补稿补救：xhs/zhihu/wechat 三篇 LLM 扩写失败，注入薄稿数字白名单重试。 |
| `revert_orki_vsub_caliber.py` | `revert_orki_vsub_caliber_20261130.py` | 2026-11-30 | #290 | 按 S3 二次裁定回退 orki / vsub 的 MRR 口径（承接 #272/#273）。 |
| `rewrite_csdn_3dplotter.py` | `rewrite_csdn_3dplotter_20261219.py` | 2026-12-19 | #357 | CSDN 3dplotter 改稿：LLM 按纯工程调性重写，过 csdn_rules 闸才落盘。 |
| `rewrite_polifly_metric_note.py` | `rewrite_polifly_metric_note_20261130.py` | 2026-11-30 | #272 | 按 S3 二次复核结论改写 polifly 的 metrics.metric_note（单条、单字段）。 |
| `rewrite_tc_rejected.py` | `rewrite_tc_rejected_20261219.py` | 2026-12-19 | #356 | 腾讯云两篇驳回稿去广告化改稿：genius-ai / sandra-ai。 |
| `rewrite_wx_ai_math.py` | `rewrite_wx_ai_math_20261201.py` | 2026-12-01 | #283 | 公众号 100001068 原位改稿：把 635 字模板薄稿换成本地 2752 字深度稿。 |
| `scan_consistency.py` | `scan_consistency_20261113.py` | 2026-11-13 | -- | 一致性复扫：把「金额在前」与「订阅数 / 客单价」几种语序一起查。 |
| `scan_eol_writers.py` | `scan_eol_writers_20261201.py` | 2026-12-01 | -- | 扫描「会写出 CRLF 的写入点」——AST 级，不靠正则猜。 |
| `scrub_deep_redline.py` | `scrub_deep_20261211.py` | 2026-12-11 | -- | 发布：把深度稿里的红线段落清掉（#30 出处行 / #35 时点口径段 / 版权段 / 来源注释）。 |
| `scrub_stock_wording.py` | `scrub_stock_wording_20261105.py` | 2026-11-05 | -- | ：把 tmp/draft_text.json 里 129 条存量草稿的违禁措辞清干净。 |
| `sync_aliyun_manifest.py` | `sync_aliyun_manifest_20261125.py` | 2026-11-25 | -- | 把阿里云 6 条的真值从 db 同步进 publish_manifest.json（单键合并）。 |
| `sync_tc_easymix_manifest.py` | `sync_tc_easymix_manifest_20261125.py` | 2026-11-25 | -- | manifest 里 easymix.tencentcloud 镜像改成 db 真值（draft / 无 rem… |
| `tc_cover_fix.py` | `tc_cover_fix_20261201.py` | 2026-12-01 | -- | 给腾讯云**已发布**文章重设封面（创作中心编辑页 write-new/<articleId>）。 |
| `tc_delete_dup_gojiberry.py` | `tc_delete_dup_gojiberry_20261214.py` | 2026-12-14 | #329 | 删除腾讯云重复稿 2777761（gojiberryai 旧稿，11-06 首投），forever:0 进回收站。 |
| `tc_delete_easymix_2794871.py` | `tc_delete_easymix_2794871_20261126.py` | 2026-11-26 | -- | 删腾讯云 easymix 第四次驳回稿 2794871、清幂等闸（2026-11-26）。 |
| `tc_delete_easymix_scroll.py` | `tc_delete_easymix_scroll_20261126.py` | 2026-11-26 | -- | 删 2793275：先滚视口再点删除（2026-11-26）。 |
| `tc_new_draft.py` | `tc_new_draft_20261125.py` | 2026-11-25 | -- | 在腾讯云**新建**一份草稿（write-new 从零填标题+正文+存草稿），拿到 draftId。 |
| `tt_check_berace.py` | `tt_check_berace_20261220.py` | 2026-12-20 | #363 | 回读头条已发表列表：确认 berace（BERACE：赛事预测产品的工程账）是否命中 + 是否出现「无标题」 |
| `tt_check_list.py` | `tt_check_list_20261220.py` | 2026-12-20 | #363 | 回读头条已发表列表：按关键词核对今日稿，并查「无标题」残留。 |
| `tt_mark_berace.py` | `tt_mark_berace_20261220.py` | 2026-12-20 | #363 | berace 发表成功补账：已发表列表按标题命中「BERACE：赛事预测产品的工程账」 |
| `tt_mark_mausbot.py` | `tt_mark_mausbot_20261220.py` | 2026-12-20 | #363 | mausbot 发表成功补账：已发表列表按标题命中「MausBot：把电脑上的重复操作交给机器人」 |
| `tt_publish_existing_betting.py` | `tt_publish_existing_betting_20261220.py` | 2026-12-20 | #364 | Betting Tips：草稿箱里的旧稿（10-25 建）原地更新标题+厚稿正文+封面并正式发表。 |
| `unify_category_mobile_apps.py` | `unify_category_mobile_apps_20261130.py` | 2026-11-30 | #269 | 把全库 category='移动应用' 统一成英文 'Mobile Apps'（2026-11-30）。 |
| `update_0ad_published_body.py` | `update_0ad_published_body_20261210.py` | 2026-12-10 | -- | 改头条已发布文章 0 A.D.（gid=7717510913762378259）的正文：674 字薄稿→2073… |
| `update_csdn_3dplotter.py` | `update_csdn_3dplotter_20261220.py` | 2026-12-20 | #360 | CSDN 3dplotter（172746981）原地更新：把带壳稿换回已剥壳的纯工程稿。 |
| `update_mindustry_bili_body.py` | `update_mindustry_bili_body_20261214.py` | 2026-12-14 | #329 | 把 B站一号已发布稿 ext-ep-008-mindustry(aid 54366835) 的正文整篇换成厚稿。 |
| `update_nethack_bili_body.py` | `update_nethack_bili_body_20261211.py` | 2026-12-11 | #328 | 把 B站一号已发布稿 ext-ep-006-nethack(aid 54330424) 的正文整篇换成厚稿。 |
| `update_static_run_bili_body.py` | `update_static_run_bili_body_20261210.py` | 2026-12-10 | -- | 把 B站一号已发布稿 static-run(aid 54313042) 的正文整篇换成厚稿。 |
| `verify_bili2_uizze.py` | `verify_bili2_uizze_20261201.py` | 2026-12-01 | #284 | 独立回读 B站二号 uizze（2026-12-01）：同一条命令内起 9224 + 拉已发表列表。 |
| `verify_bili_startclaw.py` | `verify_bili_startclaw_20261203.py` | 2026-12-03 | -- | 独立只读双回读：B站 StartClaw 已发表列表按标题命中 + 登录态 article/view 正文回读。 |
| `verify_deploy_bytes_retry.py` | `verify_deploy_bytes_retry_20261201.py` | 2026-12-01 | #293 | 只读复核：沿用 verify_deploy_bytes 的 ETag+字节判据，给传输错误加重试。 |
| `verify_number_adjudication.py` | `verify_number_adjudication_20261207.py` | 2026-12-07 | #323 | 数字裁定落地后的独立回读验证（只读，不写盘）。 |
| `verify_objects.py` | `verify_objects_20261107.py` | 2026-11-07 | -- | 独立部署回读：匿名 GET 全部线上对象，逐对象比对 ETag 与字节。 |
| `verify_tc_aesty_draft.py` | `verify_tc_aesty_draft_20261201.py` | 2026-12-01 | #284 | 独立回读腾讯云草稿 355125（aesty 2026-12-01）——打开草稿编辑页读正文。 |
| `verify_tc_easymix_publish.py` | `verify_tc_easymix_publish_20261126.py` | 2026-11-26 | -- | 只读回读：腾讯云 easymix 真发后，创作中心是否有新文章（2026-11-26）。 |
| `verify_wechat_divine.py` | `verify_wechat_divine_20261203.py` | 2026-12-03 | -- | 独立只读双回读：公众号 Divine Widgets 已发表列表命中 + 公开页正文。 |
| `verify_xhs_publish.py` | `verify_xhs_publish_20261201.py` | 2026-12-01 | #278 | 只读复核小红书已发表列表：标题命中 + 草稿箱已移出。 |
| `watch_aliyun_editable.py` | `watch_aliyun_editable_20261219.py` | 2026-12-19 | #356 | 只读巡检：阿里云 1802095 是否已过审核、可编辑（发布按钮可用）。 |
| `wechat_delete_published.py` | `wechat_delete_published_20261125.py` | 2026-11-25 | -- | 删除公众号「已发表」文章（按标题命中，只删一条）。 |
| `wechat_risk_check.py` | `wechat_risk_check_20261125.py` | 2026-11-25 | -- | 公众号风控只读核查：打开后台，读标题/正文/告警条，截图存证。 |
| `wx_published_id_backfill.py` | `wx_published_id_backfill_20261130.py` | 2026-11-30 | -- | 公众号已发台账：把「远程 id 还挂在草稿镜像上」的 12 条按线上真值回填。 |
| `xhs_publish_medvi.py` | `xhs_publish_medvi_20261213.py` | 2026-12-13 | -- | 一次性补发：小红书 medvi（不在 cases.json，走覆盖表+注入 case 通道）。 |
| `ab_models_benchmark.py` | `_ab_models_1220.py` | 2026-12-20 | #364 | 真实任务 A/B：现有主模型 vs 端砚新模型，三生产链路同源提示词（只读，结果落 tmp）。 |
| `ab_deai_verify_extra.py` | `_ab2_1220.py` | 2026-12-20 | #366 | 补充 A/B：①带明显 AI 套话的固定输入测去 AI 味；②补测 deepseek/qwen 核验链路（只读）。 |
| `ab_verify_raw_dump.py` | `_ab3_verify_1220.py` | 2026-12-20 | #366 | 核验链路细看：逐模型保存并打印原始 JSON 关键字段（只读，不写项目数据）。 |
| `ab_pages_cache.py` | `_ab_pages_1220.py` | 2026-12-20 | #364 | 缓存 A/B 核验任务用的网页原文（只读，不写项目数据）。 |
| `backfill_wx_nethack.py` | `backfill_wx_nethack_1203.py` | 2026-12-03 | -- | 单条补账：公众号草稿 100000255 换稿 NetHack 后真发表成功（divine-widgets 行三处字段一致）。 |
| `backfill_xhs_fastwrite.py` | `backfill_xhs_fastwrite_1203.py` | 2026-12-03 | -- | 单条补账：小红书 fastwrite-io 发表成功但脚本没对上案例 id（db+JSON+manifest 单条改）。 |
| `clean_tt_openra_dupes.py` | `clean_tt_openra_dupes_1203.py` | 2026-12-03 | -- | 只读清单→删 3 条头条草稿（2 旧 OpenRA + 1 探针稿），删后逐条 API 核对（用户裁定）。 |
| `fix_tt_openra_footer.py` | `fix_tt_openra_footer_1203.py` | 2026-12-03 | -- | 原位修复已发表 OpenRA 正文混入的 AI case 页脚（gid 不变、不重发）。 |
| `probe_wx_divine_menu.py` | `probe_wx_divine_menu_1203.py` | 2026-12-03 | -- | 只读探测：公众号已发表列表 Divine Widgets 的 more 菜单入口（dump 文本+截图）。 |
| `probe_xhs_fifo.py` | `probe_xhs_fifo_1203.py` | 2026-12-03 | -- | 只读探针：小红书 send-draft 实际会挑哪篇（不打开编辑器、不发布）。 |
| `probe_xhs_notes.py` | `probe_xhs_notes_1203.py` | 2026-12-03 | -- | 只读：小红书笔记管理已发布列表是否含 fastwrite.io（轻量）。 |
| `swap_wx_divine_to_nethack.py` | `swap_wx_divine_to_nethack_1203.py` | 2026-12-03 | -- | 公众号草稿 100000255 内容换 NetHack（swap/send/all 三档，编号不断档）。 |
| `toutiao_login_and_publish.py` | `toutiao_login_and_publish_1203.py` | 2026-12-03 | -- | 一体化：同进程有头 Chrome 等头条登录→直接 cmd_publish（防 login 退出收 Chrome）。 |
| `verify_wx_nethack.py` | `verify_wx_nethack_1203.py` | 2026-12-03 | -- | 独立双回读：公众号 NetHack 真发表判据（列表命中且非「发表失败」等三重）。 |
| `verify_xhs_fastwrite_public.py` | `verify_xhs_fastwrite_public_1203.py` | 2026-12-03 | -- | 小红书 fastwrite 公开页双回读 + note_id 单条回填（列表+公开页都命中才回填）。 |

## 附：根 scripts 下同步改名

| 稳定名 | 旧名 |
|---|---|
| `test_rewrite_csdn_3dplotter.py` | `test_rewrite_csdn_3dplotter_20261219.py` |

## 治理工具（新建，无旧名）

| 稳定名 | 旧名 | 事故日期 | CHANGELOG #N | 用途 |
|---|---|---|---|---|
| `gen_oneoff_index.py` | --（新建，无旧名） | -- | #416 | 维护 scripts/_oneoff/INDEX.md（#415 存量命名治理对应表）。 |
