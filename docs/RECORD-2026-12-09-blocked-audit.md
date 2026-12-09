# 2026-12-09 旧 blocked 分支排查记录

生成时间：2026-12-09 14:49（GMT+8）
仓库：`D:/ai-case-library`（remote `git@github.com:oracis/ai-case-library.git`）
关联：`#326` 把「无稿补稿再发」编译成代码闸；本轮为其后的**残留核查 + 清理**。判据口径以 `docs/PRD.md` / `docs/CHANGELOG.md` / 红线 #6 为准。

## 一、结论摘要

- **活跃代码里没有漏改的静默 blocked 分支**：`publish_slot.decide()` 现在只在**冻结**（668 行）和**配额满**（672 行）两种情况下返回 `kind=None`，且都只写 `reason`、不写 `blocked`。所有「无稿」出口已改走 `need_draft` / `need_new_draft`。
- **运行时核验**：十平台 `decide()` 产出带 `blocked` 字段的为 0；6 个当日已达上限的平台走的是 `kind=None + reason`（正确硬闸）。
- **仅 3 处旧语义残留**（已清理，随 `#326` 从属提交 `c14809c` 入库）：`publish_slot.py` 两处注释 + 一段不可达的旧 `out["blocked"]` 兜底。
- **二次全仓扫描**（含 `data/*.json`、`docs/`、`_oneoff/`、`server.py`）：其余所有 `blocked` 命中均为无关概念——平台审核终止态、内容闸结果字段、历史审计文本、英文语料等，无误判、无需改动。
- 工作区干净，`#326` 从属清理已推送，远端回读一致。

## 二、背景与缘起

用户连续追问「为什么无稿还是不发，这条规则为什么总被遗忘/破坏」。根因：红线 #6（无稿→补稿再发）只写在 `MEMORY.md` 靠「记得」执行，12-06/12-07/12-09 三次静默轮空；对照红线 #30、#11 因编译进代码闸而从未被破坏。

`#326` 先落地两处：
1. `publish_slot.decide()` 的真无稿分支由 `blocked + kind=None` 改为显式 `need_new_draft=True`；`publish_one` 遇它返回专用退出码 **4**（2 是 argparse 参数错误），打印硬提示：须新写再发或用户明确否决。
2. 汇总闸 `outstanding_no_draft()`：当日「该发却因无稿轮空、又没补稿重发」判红；`publish_slot --draft-gaps` / `ledger_health --draft-gaps` 输出 rc≠0；用户否决写 `data/no_draft_waivers.json` 才豁免。

本轮要回答的是：**改完之后，还有没有地方仍在用旧的 `blocked` 语义或静默轮空路径。**

## 三、第一轮排查（scripts 目录）

### 3.1 `blocked` 引用逐类判定

| 类别 | 代表位置 | 判定 |
|---|---|---|
| 真硬闸（正确，不能动） | `publish_slot.py:668/672`、`bili2_fifo_once.py:108`、`publish_one.py:987/991/1051` 的 `if not kind` | 拦的是冻结/配额满。现在 `decide()` 只有这两种情况返回 `kind=None`，FIFO 入口按红线 #5「箱里有稿照发」，本就不负责新写，无稿时 `kind` 非空不会被拦 |
| 无关概念（不能动） | `multiplatform/state.py`、`blocked.py`、`publish_guard.py`、`publish_multi.py` 等 60+ 处 | 「平台审核拦截稿件」的终止态，与档期无稿是两回事 |
| 旧语义残留（已清理） | `publish_slot.py:13`、`:723`、`:776-781` | 注释写「默认 blocked / 默认不发」与新行为矛盾；776-781 是两个旧 `out["blocked"]` 赋值，已不可达 |

### 3.2 死代码不可达的证明

穷举 5 种无稿场景（mock `records` / `game_pool` / `ai_pool` / `game_missing_pack`）：

| 场景 | kind | blocked | need_new_draft | fallback |
|---|---|---|---|---|
| AI 池空 | game | None | True | False |
| 游戏池空 + 缺产物 | game | None | None（走 need_draft 补产物） | False |
| 游戏池空 + 源耗尽 + 另一类有稿（禁回退） | game | None | True | False |
| 游戏池空 + 源耗尽 + 另一类有稿（显式回退） | ai | None | None | True |
| 游戏池空 + 两类全空 | game | None | True | False |

全部 `blocked=None`——上游 726/731 两个分支已把 `not pool` 的情况全 return，776-781 永远走不到。

### 3.3 清理动作（`publish_slot.py`，+10/−9）

- 13 行注释：`默认不发（blocked）` → `不自动回退另一类（会连发同类）`。
- 723 行注释：`才算真无稿：默认 blocked` → `须新写一篇（need_new_draft，2026-12-09 裁定，不轮空）`。
- 776-781：两个旧 `out["blocked"]` 兜底**就地改为 `need_new_draft`**（没有直接删除防御代码——万一将来逻辑变动落到那里，也不会退回静默轮空）。

**验证**：82 个相关测试全绿；运行时十平台 `blocked` 产出为 0；语法、行尾闸正常；`git diff` 仅此一文件。

## 四、第二轮全仓扫描（扩大范围）

范围扩到 `data/*.json`、`docs/`、`_oneoff/`、`server.py` 及所有非 scripts 脚本，对所有 `blocked` 命中逐一判定：

| 类别 | 位置 | 实际含义 |
|---|---|---|
| 平台审核终止态 | `toutiao_publish.py:688`（`_OCCUPIED_STATES`）、`ledger.py`、`db.py`、`publish_guard.py`、`multiplatform/state.py`（15 处）等 | `published/auditing/blocked` 是「已占用」态；平台拦下的稿子，与档期无关 |
| 内容闸/交接闸结果字段 | `verify_rules.py:874`、`handoff_contract.py:54`、`fifo_content_gate` 测试 | 正文闸门不过的 label 列表 |
| 编译/发布流程状态 | `promote_ready`、`publish_multi`、`multiplatform/blocked.py`、`chrome_cdp_launch` | 预检不过 / 平台封号终止态 / Chrome 被拦 |
| 数据字段（历史审计链） | `publish_manifest.json:2651` | 11-09 腾讯云对账 error 文本「state blocked→draft」，历史事实记录，不动。**注**：manifest 中不存在 `blocked` 键，命中在超长 error 字符串里 |
| 英文语料 | `inbox_archive.json:8267/39540` | 抓取的英文正文 "I'm blocked" / "blocked crawlers" |
| 其它 | `server.py:549`（china_fit blocker）、`repair_manifest_fields.py:85`（state 白名单）、`juejin_retired/README` | 无关 |
| 测试桩 | `test_publish_one.py:285` | mock `decide` 返回 `blocked`，刻意构造的「FIFO 箱里有稿仍走」旧硬闸 fixture，非生产逻辑 |

**一处措辞遗留但语义正确**：`gen_case_drafts.py:494` 注释「AI 无稿现在输出 need_draft=True（不再 blocked 或回退游戏）」——这是陈述「已经不 blocked 了」的历史对照说明；同理 `test_publish_slot.py:36` 的注释。都不是残留可执行文件，无需改。

## 五、提交落账

- `#326` 从属提交 `c14809c`：`publish_slot.py` + `docs/CHANGELOG.md`（+14/−9），在 #326 下追加 `### 从属 #326：旧 blocked 残留清理`（不新开号）。
- 五道闸全过（tmp 下 11 个历史 html WARN 不拦；行尾/写入源/公众号回归 OK；B站回归按依赖闭包判定跳过）。
- post-commit 自动推送；远端 `ls-remote` = 本地 HEAD `c14809c3bd6a223e6399c2e3b03676dd10243873`，`status ## main...origin/main`。
- 编号复核：67 条、最大 326、#326 唯一、从属小节 1 处。

## 六、判据沉淀（供后续快速核查）

1. **档期无稿的正确形态**：`need_draft=True`（从库补现成稿）/ `need_new_draft=True`（须新写一篇）；`kind` 保持轮到的类；退出码 4 表示 NEED_NEW_DRAFT。
2. **`blocked` 字段不应出现在 `decide()` 产出里**：核查命令 `python -X utf8 -c "import sys;sys.path.insert(0,'scripts');import publish_slot as S;print([r for r in S.report() if r.get('blocked')])"` 应输出 `[]`。
3. **`kind=None` 只允许两种情况**：冻结、`today_count >= quota`；其余一律不该是 None。
4. **看到 `blocked` 先判领域**：档期选稿（红线 #6 管辖）vs 平台审核/内容闸/预检（无关），不要混为一谈、不要「顺手」把后者也改掉。
