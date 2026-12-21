# 废弃稿重发流程（A 层稿重发 SOP）

> 适用：台账 `platform_posts.state='rejected'` 的稿子，用户要求「重新发布」时怎么走。
> 本文件由 2026-12-21 A 层三条重发实操沉淀；决策链见 `docs/CHANGELOG.md` #381（补稿产物）/ #382（清指针 + B站草稿账同步），判据见 `docs/AUDIT_RECHECK.md`。
> **核心区分**：「推进 published」＝ 确认已公开发表（需公开页证据）；「重发」＝ 走一遍补稿→发表→回读→落账。两者不可混——无证据的稿不能凭空改 state，只能走重发。

## 1. 先判口径：用户到底要什么（别急着改台账）

用户说「把废弃的也发出去」时，先分清三种诉求，处理方式完全不同：

| 诉求 | 判据 | 动作 |
|---|---|---|
| **推进 published** | 用户手上有公开页证据（我的匿名判据看不到） | 需用户明确授权 + 给出证据，才改 state（红线 #18/#20） |
| **重发**（本流程） | 用户要「补稿→再发表一遍」 | 走本文 §2–§6，不预设已发 |
| **维持废弃** | 只是想看看现状 | 只读核验，台账不动 |

A 层三条走的是**重发**。`rejected` 态不在 `PUBLISHED_STATES`，dedupe 闸不因废弃态拦；但有非空 `remote_id` 的（如 viktor 350233）发表时需 `--force` 绕过 dedupe。

## 2. 第一步：只读核验（不写盘）

重发前先确认三条「到底发没发出去」，用各平台匿名/登录态判据（见 `docs/AUDIT_RECHECK.md` §2）：

- 两朵云：`yun_state.judge()` 匿名页（200 + 标题命中 + 无横幅）
- 头条：`toutiao_reconcile.pull_published()` 登录态已发列表，按标题唯一命中（需 9223 CDP）
- B站二号：匿名空间列表 `mid=409825959`，按标题命中、**不按 aid**

**三条都没命中 ⇒ 确认没发出去，可以走重发。** 若某条其实已公开，改走「推进 published」口径，不要重发。

## 3. 第二步：补稿（先厚后薄，不灌水、不另起新稿）

红线 #7/#34：新稿 2000+ 深度稿，禁止先薄后硬加字；有旧稿在旧稿上改，不另起新稿。

### 3.1 先找现成厚稿，别急着重生成

优先复用已有的 `drafts/deep/<case>.md` 或 `drafts/newbatch/<platform>/<case>.md`（常已是 2000+ 字干净稿）。本轮 3dplotter 原内容包仅 1151 字薄稿且带打分表，但 `drafts/deep/3dplotter.md` 有 2840 字干净工程稿 ⇒ 直接复用，比 LLM 重生成更稳。

### 3.2 薄稿的两类典型硬伤（头条为例）

| 硬伤 | 检出 | 修法 |
|---|---|---|
| 打分表（「中国移植分 71.3/100」「结论：可以开干」） | `tt_compliance --scan` 报 BLOCK（诱导投资/给读者打可行性分） | 换干净母版，不要在薄稿上修 |
| 来源元叙述（「支付网关 API 直读」） | `meta_scrub.scan()` 命中 | `meta_scrub.scrub()` 确定性改写（碰见就改掉，数字全保留） |
| 显式出处行 | 正文含「出处：…官网（快照日）」 | 删除；红线 #30 禁在正文出现 |

### 3.3 补稿标准动作（3dplotter 实例）

```
# 1) 备份
cp out/articles/<case>.md tmp/<case>.md.bak_pre_repub

# 2) 洗厚稿 → 覆盖 build 源（out/articles/<case>.md 是头条 build 的正文源）
python -X utf8 -c "
import sys,re; sys.path.insert(0,'scripts')
import meta_scrub as M
new,hits=M.scrub(open('drafts/deep/<case>.md',encoding='utf-8').read())
assert not M.scan(new)
new=re.sub(r'<!--\s*核对用来源[^\n]*-->','',new).strip()+chr(10)
open('out/articles/<case>.md','w',encoding='utf-8',newline='').write(new)
"

# 3) 重建内容包
python -X utf8 scripts/toutiao_publish.py build --case <case>

# 4) 干跑验闸（全绿才发表）
python -X utf8 scripts/publish_one.py --platform toutiao --case <case>
```

验收：字数 ≥ 2000、`publish_one` 干跑全绿（dedupe/draft/link/tt/title/template/preflight/cover 全过）、meta_scrub scan 归零、行尾 LF 无 BOM 尾换行。

## 4. 第三步：发表（各平台通道 + 关键约束）

| 平台 | 发表命令 | 关键约束 |
|---|---|---|
| 头条 | `publish_one --platform toutiao --case <id> --yes` | 登录态在 9223（`chrome-debug-profile`）；额度 3/天 |
| B站二号 | `bilibili_publish.py publish-ai --case <id> --new` 建草稿 → `send-draft` 发表 | **额度 1 篇/天（lv0~lv3 硬上限）**；旧 aid 会重分配，按标题不按 aid |
| B站一号 | 同脚本，`build` + `publish` + `send-draft` | FIFO 会卡老格式草稿，显式 `--case` |
| 其余平台 | 走 `publish_one.py` 标准通道 | 见项目 SOP |

### 4.1 🚨 浏览器与发表必须同一条命令

Chrome 随受管命令回收（红线 #2）：发表前若审核态复核要连 9223，必须**同命令内起浏览器 + 发表**，否则复核连不上端口报错。发表命令自带 `--no-recheck-audit` 可跳过复核（复核只告警不挡发布，但端口报错会很吵）。

### 4.2 B站二号额度是平台硬限

本账号 lv0~lv3 档 **1 篇/天**；当天已发过就得等次日 00:00 重置。额度满时 `send-draft` 发布按钮灰，脚本可能报错——**别原地重跑**，先查 `publish_slot.decide('bilibili2')` 的 `today_count`。草稿可以先建（建草稿不受额度限），发表等额度。

### 4.3 `send-draft --case` 的认亲 bug

`send-draft --case <id>` 按 case 名匹配草稿标题，标题不含 case 名时会认亲失败（如 viktor 草稿标题《Viktor：住进 Slack 的 AI 同事》认不出 `viktor`）。草稿确实在箱里时，用 `bili_draft_api.list_drafts()` 按标题确认，再走 FIFO 或修认亲，别误判成「草稿没建成」。

## 5. 第四步：回读与落账

### 5.1 发表成功的唯一判据

**已发表列表按标题命中 + 公开页正文回读，缺一不可**（红线 #18）。`200`/`articleId`/`rc=0`/「点了发布按钮」都不算证据。

头条提交后常见「已发表列表与草稿箱都没见到」⇒ 多半进审核队列：台账记 `auditing`（`published_at` 用提交时点，不写 now），**不算已发、挡住重发**，过审后按 `docs/AUDIT_RECHECK.md` 自动复核推进。此时按红线不重发。

### 5.2 删旧死稿（完全重复草稿可直接删）

红线 #21：删前只读清单、删后接口 + UI 双回读。

```
# 删前：确认两条完全重复（同标题/同正文/同封面）
bili_draft_api.view_draft(cdp, old_aid) / view_draft(cdp, new_aid)

# 删：`delete_draft` 是 POST + article_id + csrf（不像阿里云 GET 即删）
bili_draft_api.delete_draft(cdp, old_aid)

# 双回读：接口 list_drafts 条数-1 + view_draft(old) 报 47030；UI 草稿箱页无该 aid
```

### 5.3 清失效指针（台账）

删旧稿后台账 `remote_id`/`draft_id` 仍指向已删稿 ⇒ 清空。红线 #22/#23：

- **一条 UPDATE**（清空不靠 upsert）：`update platform_posts set remote_id=NULL, draft_id=NULL where case_id=? and platform=? and state=?`
- `state` 保持 `rejected`（稿子尚未发表，不改成 published）
- manifest 无对应平台行时不补建（db 真值、manifest 镜像子集）
- 双回读：单行回读 + 字段级 diff 对备份（行数不变、仅目标行目标字段变）

## 6. 本轮三条处置记录（2026-12-21）

| 稿 | 补稿 | 发表 | 台账现状 |
|---|---|---|---|
| 3dplotter / 头条 | deep 工程稿重建 3029 字，过闸 | 已提交，列表未命中 | `auditing`（等审核） |
| ext-top-engine-tools-67 / 头条 | 原 2688 字已厚 | 已提交，列表未命中 | `auditing`（等审核） |
| viktor / B站二号 | 原 3264 字已厚 | 草稿 350472 已建，**未发**（额度满） | `rejected`，指针已清空 |

- 旧死稿 350233 已删（双回读通过）；新草稿 350472 在箱、待次日额度发。
- 产物提交：`#381`（3dplotter 补稿）、`#382`（清指针 + B站草稿账同步 350233→350472）。

## 7. 红线速查

1. **无证据不推进 published**（#18/#20）——用户口头确认 + 证据才改 state。
2. **先厚后薄**（#7/#34）——不灌水、不另起新稿、2000+ 字闸。
3. **来源不进正文**（#30/#35）——显式出处行删，元叙述 scrub，碰见就改。
4. **发布先确认**（#14）——补稿是内部动作，发布/推远端才需用户点头。
5. **成功 = 列表命中 + 公开页回读**（#18）——点了发布不算。
6. **改已发布需确认、删重复稿只读清单 + 双回读**（#21）。
7. **db 真值、清空单条 UPDATE**（#22/#23）——不整本重刷 manifest。
8. **B站按标题不按 aid、额度 1/天、浏览器与发表同命令**（#12 + 本文 §4）。

## 8. 相关文件

- `docs/AUDIT_RECHECK.md` — 审核态复核判据（auditing → published）
- `docs/CHANGELOG.md` #381/#382 — 本轮决策与提交
- `scripts/publish_one.py` — 发布主流程
- `scripts/meta_scrub.py` — 来源元叙述闸（scan/scrub）
- `scripts/toutiao_publish.py` — 头条 build/publish
- `scripts/bilibili_publish.py` / `scripts/bili_draft_api.py` — B站二号建稿/发表/删稿
