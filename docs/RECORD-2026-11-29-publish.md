# 2026-11-29 全平台发布轮次记录

生成时间：2026-11-29 11:27（GMT+8）
仓库：`D:/ai-case-library`（remote `git@github.com:oracis/ai-case-library.git`）
范围：用户「全平台发布 / 继续完成未完成的任务」起的这一轮，含随后点名的博客园、CSDN、阿里云、腾讯云新写稿发表。本文只记录**实测结果与平台侧证据**，判据口径以 `docs/PRD.md` / `docs/CHANGELOG.md` 为准。

## 一、结论摘要

- **本轮真发成功 7 台**：知乎、小红书、公众号、博客园、CSDN、腾讯云、B站二号（补发 AI case）。
- **审核中 1 台**：阿里云（已提交、公开页 404，落 `auditing`，不算真发完成）。
- **本轮未发 1 台**：B站一号（今日额度已被 10:00 的另一篇用掉，已核实并补账）。
- **硬闸不发 1 台**：头条（禁言冻结至 2026-12-03）；掘金已停发。
- 新写深度稿 5 篇（博客园/CSDN/阿里云/腾讯云各 1 篇 + Boothie 平台草稿就地改稿），均按「先厚后薄、数字带时点口径」。
- 5 笔提交已推送：`52e8349`、`7f3750b`、`784f760`、`c9eee5a`、`effdc5c`（远端 main = 本地 HEAD，工作区干净）。
- 🗣 **用户 11-29 新增档期规则**：「轮到发布、若没草稿就新写再发（不轮空）」，已写入项目 MEMORY.md；据此 B站二号游戏稿发完后回退 AI case 补发。

## 二、发表结果明细

### 1. 知乎 ✅ 已发表
- case：`ext-ep-005-supertux`，发表积压最久的一篇（草稿积压 8 篇）。
- 文章 id `2103461580339931063`｜https://zhuanlan.zhihu.com/p/2103461580339931063
- 时点：2026-11-29 09:58。
- 证据：`zhihu_creator.py articles` 已发表列表命中《SuperTux，Linux 吉祥物当主角》+ 草稿箱已移出（匿名公开页被反爬挡，不作回读）。
- 台账：`zhihu_drafts.json` → published，url 手工补回。

### 2. 小红书 ✅ 已发表
- case：`roster-for-slack`，FIFO 发《Roster：Slack团队自动排班》。
- note_id `6b0b8c2c0000000018029aae`（台账无 url 字段，未硬拼公开页链接）
- 时点：2026-11-29 10:51。
- 证据：创作中心已发表列表命中首条 + URL 已变；`xhs_webapi.posted_notes` 回读拿到真 note_id。
- 台账补正：脚本报「没对上案例 id、未记账」⇒ 手工 `data/xhs_published.json` 追加 + db 单行 UPDATE；`check_dupe('xhs',...)` 验拦。

### 3. 公众号 ✅ 已发表
- case：`roster-for-slack`，FIFO 发《Roster for Slack：为 Slack 团队提供持续排班，提升生产力。》。
- 草稿 appmsgid `100001046` → 群发后 `2247485071`（按标题认亲）。
- 时点：2026-11-29 10:45；发布模式不推送、不占群发额度。
- 证据：已发表列表 68→69 条、首条命中；用户完成登录+管理员两次扫码。
- 台账：`wechat_published.json` key=`roster-for-slack` 原位改（status/published_at/appmsgid，保留审计字段）+ db 单行；dedupe 验拦。
- ⚠ `--go` 脚本发表后卡在收尾轮询（打印「待发表 1 条」后 10 分钟未退），停掉任务后用独立回读确认发表成功——没有重发。

### 4. 博客园 ✅ 已发表（新写稿）
- case：`marc-lou-portfolio`｜《Marc Lou 的产品矩阵：用组合结构对冲单品衰退的工程账》。
- post_id `23817338`｜https://www.cnblogs.com/thing-explainer/p/23817338
- 时点：2026-11-29 11:06。
- 稿：`drafts/newbatch/cnblogs/marc-lou-portfolio.md`，2968 字符，8 节工程/成本拆解。
- 证据：`cnblogs_publish.py list --n 5` 按标题命中 + 公开页 3895 字、5 关键词全命中。

### 5. CSDN ✅ 已发表（新写稿）
- case：`marc-lou-portfolio`｜《用产品矩阵对冲单品衰退：一个独立开发者的分发与收钱结构设计》。
- article id `171598583`｜https://blog.csdn.net/sinat_32396037/article/details/171598583
- 时点：2026-11-29 11:09。
- 稿：`drafts/newbatch/csdn/marc-lou-portfolio.md`，2431 字符。
- 证据：已发表列表命中（postTime 11:09:35）+ 公开页 9439 字、5 关键词全命中；封面随请求一次提交。
- 台账补正：脚本 `article_id=None` ⇒ 从已发表列表回读真 id，db remote_id + json article_id 补齐；dedupe 验拦。

### 6. 腾讯云 ✅ 已发表（新写稿）
- case：`search1api`｜《Agent 联网的搜索、爬取、摄取三层：按量计费基础设施的工程取舍》。
- article id `2796699`｜https://cloud.tencent.com/developer/article/2796699
- 时点：2026-11-29 11:23。
- 稿：`drafts/newbatch/tencentcloud/search1api.md`，2964 字符，技术向（工程现象切入、不做产品功能清单）。
- 证据：独立公开页回读 HTTP 200、8028 字、6 关键词全命中、无审核横幅；已发表列表命中 `2796699 / published`；封面落库 qcloudimg。

### 7. 阿里云 ⏳ 审核中（不算真发完成）
- case：`nitra`｜《Nitra：用金融通道切入诊所后台的合规工程账》。
- article id `1791469`｜https://developer.aliyun.com/article/1791469
- 提交时点：2026-11-29 11:17；用户拖过滑块。
- 稿：`drafts/newbatch/aliyun/nitra.md`，2330 字符，云/受监管行业工程视角。
- 状态：平台显示「内容审核中」，匿名公开页 404、0 字节、标题未命中 ⇒ 按三态落 `state=auditing / published_at=NULL`，仍占当日额度、dedupe 会拦重发。
- **待办**：过审后跑 `python scripts/yun_state.py 1791469 'Nitra：用金融通道切入诊所后台的合规工程账' --platform aliyun`，公开页 200 + 标题命中再补 `published`。

### 8. B站一号 ⛔ 本轮未发（额度已被占用）
- 档期原定发游戏稿，FIFO 最久稿《Boothie》(aid=343826) 带内部核验注记被形态闸拦。
- 用户裁定就地改稿 → 用完整母版覆盖平台草稿（455 字缺口 → 2000 字深度稿），接口+编辑页双回读通过。
- 重发时 FIFO 改选《AEO Engine》，报「已达到当日投稿上限」。独立核实：公开页 `read/cv54137336` 显示 **White Glove 今日 10:00 已发表**（非本轮所发），额度已被用掉。
- 处置：对账脚本判 `white-glove-content` 为 PROMOTE（台账 draft→线上 published），已补账并把 published_at 由草稿旧时点 10-14 修正为真值 10:00；dedupe 验拦。

### 9. B站二号 ✅ 已发表（补发 AI case）
- 核实：游戏仓 ep-001～015 共 15 篇在二号**全部已发完**（最后一篇 11-24），今天轮到「游戏」确实无稿。
- 用户 11-29 裁定「轮到发布、没草稿就新写再发」⇒ 用 `--allow-same-kind` 回退发 AI case。
- case：`aeo-checker`｜《AEO Checker：为营销人员提供网站SEO AEO检查》。
- 草稿 aid `380288` → 发表真 id `54138367`（aid 重分配，按标题认亲）。
- 证据：脚本报「点了发布但列表没命中」= **假失败**（toast 已提交成功、列表接口延迟）⇒ 独立扩大到 3 页按标题命中 `54138367`；匿名 viewinfo API 返回标题命中 + 封面 URL 一致（`i0.hdslb.com/...c6d45f70...`）。**没有重发**。
- 台账补正：db 原无该行 ⇒ 新建 published 行（显式带 published_at=11:35，不靠 upsert 的 now）；dedupe 验拦。

### 10. 未发 / 硬闸平台
| 平台 | 状态 | 原因 |
|---|---|---|
| 头条 | 冻结不发 | 11-02 起禁言 30 天，至 2026-12-03；铁闸 |
| 掘金 | 停发 | 已停发，不在平台表 |

## 三、补稿与关键处置

- **新写深度稿口径**：按「先厚后薄」，直接写 2000+ 字，不从薄稿硬加。数字带时点+口径，不编；标题产品说明式、九平台禁金额、禁破折号。
- **博客园/CSDN/腾讯云/B站二号档期**：今天均「轮到游戏、无稿可发」，用脚本正规开关 `--allow-same-kind` 显式回退另一类（不改稿、不越其它闸）。B站二号走 `publish_one --platform bilibili2 --case <cid>`，脚本自动注入 `BILI2_ENV`（9224 + chrome-bili2-profile），漏传会发到一号。
- **CSDN 金额密度闸**：初版 12 处金额命中（上限 3）被 block ⇒ 粉丝数改「数十万」、数字节改成只讲「四种口径方法论」不列金额，命中降 0，`csdn_rules.py` 全绿。
- **腾讯云 genre / 黑话闸**：标题纯工程切口过 genre；正文「候选集」命中内部黑话 ⇒ 改「备选链接集」。
- **Boothie 草稿改稿**：`clean_bili1_draft_notes.py` 对该稿有「缺母版 455 字拒绝自动改」闸、且取不到目标 ⇒ 另写 `rewrite_bili1_boothie_full.py` 用完整母版覆盖，只保留标题/封面/原创字段，双回读缺 0/多 0。
- **两朵云草稿**：`yun_draft_cdp.py --dry` 只「不落账」、**仍会真建草稿**。阿里云因此误建第二份，写 `_oneoff/yun_delete_nitra_dup.py` 删掉（保留已落账的 1737898）；腾讯云只建一次。

## 四、台账与提交

- 5 笔提交均已推送，`git status -sb` 为 `main...origin/main`、无 ahead/behind：
  - `52e8349` 知乎/小红书/公众号发表 + B站额度核实与补账 + Boothie 改稿
  - `7f3750b` 博客园/CSDN 新写稿发表
  - `784f760` 阿里云新写稿发表（审核中）
  - `c9eee5a` 腾讯云新写稿发表
  - `effdc5c` 本记录文档初版（B站二号补发后的更新随下一笔提交）
- 台账改动：bili / xhs / wechat / zhihu / cnblogs / csdn / cover_readback / longtail_sync / yun_finalize 等 JSON + `data/ledger.db`（db 不入 git）。
- 备份：`tmp/ledger_backup_1129_*.db`、`tmp/*_backup_1129.json`。
- 每笔提交前均过 `check_tmp_leaks.py --staged-ok` 与 `git diff --cached --check`；审 diff 确认无整键删除/值清空。
- 当日流水：`.workbuddy/memory/2026-11-29.md`（gitignored，不入库）。

## 五、待办

1. **阿里云过审复核**（唯一未完成项）：见第 7 节命令；公开页 200 后补 `published`。
2. **头条**：2026-12-03 解冻前只读、不重试写端点。
3. **腾讯云 easymix**：用户 11-26 裁定不再发，保持排除；本轮未触碰。
