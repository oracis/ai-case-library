# 2026-11-29 Git 分支/worktree 排查与同步过程记录

生成时间：2026-11-29 11:53（GMT+8）
仓库：`D:/ai-case-library`（remote `git@github.com:oracis/ai-case-library.git`，SSH）
范围：从「确认提交已推远端、会不会 pull 拉旧」到「清理 worktree 残留并复查无遗漏」。本文只记录**实测命令与响应**，不代替 `docs/CHANGELOG.md` 的条目口径。

## 一、结论摘要

- 本轮开始前所有改动已逐笔提交并由 post-commit 钩子自动推送；本地 HEAD = `origin/main` = 远端 `main` = `972759b976d16035f97a315c46ed278b7db10bcd`，`git status -sb` 为 `## main...origin/main`（0 ahead / 0 behind）。**pull main 不会拉旧**（是空操作）。
- 远端实况只有 2 个分支：`main`、`data`；`origin/HEAD -> origin/main`。无遗漏分支。
- `data` 分支从本地 `8c161bc`（9-24）落后远端 36 个提交、本地独有提交 0，判定为纯快进，已 `git branch -f data origin/data` 同步到 `c2ec76cd1efdbe8c30efe37f0ee437702b924207`，三处 SHA 一致、0/0。
- 清理了 1 个陈旧 worktree 残留 `workbuddy/main-45cc29aa`（prunable，指向已被 main 包含的 `05b1267`）：`git worktree prune` + `git branch -d`，删除未丢任何提交。复查确认无别的残留。
- 用户定下长期规则「**同步即全检**」并写入用户级 `~/.workbuddy/.../MEMORY.md`：以后同步一次跑完 fetch → 诊断分叉 → 纯快进才同步（分叉则停下） → 三处 SHA 回读，不再分步手动查。

## 二、逐项过程与证据

### 1. 提交与推送状态核实（用户「提交，推远端」）

- `git status -sb` → `## main...origin/main`；`git diff --stat` 与 `git diff --cached --stat` 均无输出：工作区干净、无待提交内容。
- `git log --oneline -3` → `972759b`（补记 B站二号补发）、`effdc5c`（11-29 发布记录）、`c9eee5a`（腾讯云 search1api）。
- `git rev-parse HEAD` = `972759b976d16035f97a315c46ed278b7db10bcd`；`git ls-remote .../refs/heads/main` 同 SHA。**结论：本轮改动已在过程中逐笔提交并自动推送，无需再提交或推送。**

### 2. 会不会 pull 拉旧 / 远程分支盘点（用户「再查一次有没有远程分支」）

- `git ls-remote --heads` → 仅 `refs/heads/data`（`c2ec76c…`）、`refs/heads/main`（`972759b…`）。
- `git ls-remote --symref HEAD` → `ref: refs/heads/main HEAD`。
- `git branch -r` → `origin/HEAD -> origin/main`、`origin/data`、`origin/main`。
- `git branch -vv` → `main` 跟踪 `origin/main`；另有本地 `data` 与 worktree 分支 `workbuddy/main-45cc29aa`。
- 三处 SHA（本地 HEAD / `refs/remotes/origin/main` / `ls-remote` 远端实况）同为 `972759b…`；`git rev-list --left-right --count main...origin/main` → `0 0`。**pull main 是空操作，不会拉旧。**
- 附带发现：本地 `refs/remotes/origin/data` = `b0bfb66…`，而远端 data 实况 = `c2ec76c…`，tracking 过期（与 main 无关）。

### 3. data 分支同步到最新（用户「data 分支怎么同步到最新」）

- `git fetch origin data` → `b0bfb66..c2ec76c data -> origin/data`。
- 诊断：`git rev-list --left-right --count data...origin/data` → `0 36`（本地落后 36）；`git log origin/data..data` 无输出（本地独有提交 0）；`git merge-base --is-ancestor data origin/data` 退出码 0（可快进）。
- `git branch -f data origin/data`（当前在 main 上，直接移动指针，不动工作区）。提示 `branch 'data' set up to track 'origin/data'`。
- 回读：本地 `data` / `origin/data` / `ls-remote` 远端 data 三处同为 `c2ec76cd1efd…`，`data...origin/data` → `0 0`。工作区仍 `## main...origin/main`。**纯快进到本地无新提交，不需 push。**

### 4. 「同步即全检」规则落库 + 手动演练（用户「以后每次同步都跑一遍」/「先手动跑一遍看效果」）

- 写入用户级 `MEMORY.md` 的新节「同步即全检（2026-11-29 用户明确要求）」：① `git fetch origin <branch>`；② `rev-list --left-right --count` + 本地独有提交 + `merge-base --is-ancestor` 诊断；③ 纯快进才自动同步（别分支用 `git branch -f <b> origin/<b>`、本分支用 `git merge --ff-only`），分叉则停下交用户裁定；④ 三处 SHA 回读 + 0/0 再报告。同步若只是快进（本地无新提交）不需 push；remote 一律 SSH。与「提交即推」互补。
- 手动一遍：`git fetch origin main data` → 无新提交；main/data 各三处 SHA 一致、0/0、独有 0、可快进 0，判定均「✅ 已完全同步」。工作区未受影响。演示了「已同步」的幂等效果。
- 用户「同步一下」再跑：`git fetch origin` 无更新，两分支仍 0/0，结论一致。

### 5. 全检确认无遗漏分支（用户「跑一遍全检，确认没有漏掉的分支」）

- `git fetch origin --prune` → 无输出（无失效 tracking 可清）。
- 动态枚举远端分支（不硬编码）：`git ls-remote --heads | sed 's#.*refs/heads/##'` → `data main`；本地 tracking `git branch -r | grep -v HEAD` → `origin/data`、`origin/main`，一一对应、无缺失无多余。
- 逐分支全检：main、data 各本地/tracking/远端三 SHA 一致、0/0 → ✅ 已同步。
- `git for-each-ref refs/heads/` → `data`、`main`、`workbuddy/main-45cc29aa`（多出的后者为 worktree 残留，远端本就没有）。

### 6. 清理 worktree 残留（用户「workbuddy/main-45cc29aa 清理」/「再查一遍有没有别的 worktree 残留」）

- 清理前诊断：`git worktree list --porcelain` 显示该 worktree `prunable gitdir file points to non-existent location`，目录 `C:/Users/DELL/WorkBuddy/Worktrees/ai-case-library/main-45cc29aa` 已不存在；分支指向 `05b12671b73f…`，`git merge-base --is-ancestor workbuddy/main-45cc29aa main` 退出码 0（已被 main 包含），相对 main 独有提交 0 → 删除安全。
- `git worktree prune` → worktree 列表只剩主仓 `D:/ai-case-library [main]`；`git branch -d workbuddy/main-45cc29aa` → `Deleted branch workbuddy/main-45cc29aa (was 05b1267).`
- 回读：本地分支只剩 `data`、`main`；worktree 只剩主仓；远端分支 `data`、`main` 未受影响；工作区 `## main...origin/main`。
- 复查六角度：`git worktree list --porcelain` 只主仓；`git rev-parse --git-common-dir` = `.git`，其下 `worktrees/` 目录**不存在**；`git config --get-regexp '^worktree\.'` 无输出；`git worktree prune --dry-run -v` 无输出（无可清理残留）；本地分支 data/main；状态干净。（另试 `git worktree repair --dry-run` 报 unknown option，是本仓 git 版本不支持该参数，非残留问题。）

## 三、过程中未改动 / 无需动作

- 本轮全程只做 git 元数据与分支指针操作（fetch / branch -f / worktree prune / branch -d），**未改任何代码、数据或台账文件**，工作区始终干净。
- 无 push 动作：所有同步都是把本地快进到远端已有提交，远端本就是最新。
- `data` 分支的 36 个落后提交均为远端采集提交（新增素材），快进即全部吸收，无冲突。
