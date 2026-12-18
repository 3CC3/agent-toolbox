[English](./README.md) | **简体中文**

# agent-toolbox

**别再让 AI 编程助手每周重写一遍相同的辅助脚本、在同一个报错上反复重试烧 Token 了。**

`agent-toolbox` 是一个 **100% 本地运行、零第三方依赖的 Python CLI + Agent Skill**，适配 **Antigravity、Codex 和 Claude Code**——**单 Agent 日常开发**和**多 Agent 团队协作**都能直接用。

它用纯本地脚本（消耗 0 个大模型 Token）扫描你近 7 天的本机对话日志，捞出**反复重试烧 Token 的坑**和**跨项目重复写过的临时脚本**；让宿主 Agent 把它们整理成独立脚本并在 `/tmp` 沙盒跑通测试；平时只往上下文里注入**当前项目用得上的 2~5 个工具**；最后在任务收尾时用大白话给你列一份带着真实数据的保留/归档/删除清单。

---

## 10 秒看懂它能干嘛

克隆之后立刻跑一条只读扫描命令（`miner.py --since 7d --top 5`），第 0 天就能直接看到你本机的真实诊断输出（如下为通用开发场景示例）：

```markdown
## Trace Mining Report (since 7d, sources: antigravity, codex, claude)
Scanned 42 logs (1280 events, parse failures: 0).

### 1. [retry_pitfall] `docker compose build --no-cache api` (domain: `core`)
- Occurrences: 4 | Retries wasted: 3 | Real tokens burned: 28400 | Est. save/reuse: ~28400
- Projects: /workspace/api-service
- Snippet: `docker compose build --no-cache api`
- Pitfall error: `failed to solve: cache mount id ... already in use`

### 2. [repeated_pattern] `python -c [imports:json,pathlib|calls:loads,rglob]` (domain: `python`)
- Occurrences: 5 | Retries wasted: 0 | Real tokens burned: 14200 | Est. save/reuse: ~2840
- Projects: /workspace/data-pipeline, /workspace/ml-eval
- Snippet: `python3 -c 'import json, pathlib; ...'`
```

**挖出来之后怎么变成你的常驻工具：**
1. **第一步（`miner.py`，零 Token）：** 从本地日志自动挑出三类高价值信号——连续报错后才跑通的坑（`retry_pitfall`）、跨会话重复命令（`repeated_pattern`）、以及高耗 Token 的批量文件读取（`mechanical_batch`）。
2. **第二步（宿主 Agent + `tb.py stage`）：** 让 Agent 把这些片段整理成干净脚本，并在隔离的 `/tmp` 目录跑通 `--smoke-test`；测试不通过会自动丢弃，绝不写进工具库。
3. **任务结束按数据审批（`tb.py inbox --lang zh`）：** 工具通过 `tb.py run` 运行时会自动记下成功/失败次数和节省的 Token，攒够数据才向你汇报：

```markdown
### 工具库待审批清单（回复：保留 / 归档 / 删除 / 暂缓）

- **[prop-promote-docker-clean-build]** 【建议保留】`docker-clean-build`（归入 `core`）：自动清理锁定的 BuildKit 缓存并重建镜像。数据：累计节省约 2.8 万 Token，运行 3 次成功 3 次，避开 3 次重复试错，沙盒自检通过。建议转正，以后无需让 Agent 现场重写。
- **[prop-archive-old-csv-export]** 【建议归档】`old-csv-export`（移出 `python` 默认索引）：已 65 天未使用（历史使用 4 次，节省约 6.2k Token）。移入归档区后不再占用上下文，源码保留且随时可恢复。
- **[prop-delete-flaky-log-grep]** 【建议删除/重写】`flaky-log-grep`（当前在 `core`）：最近 4 次调用失败 3 次（成功率 25.0%），平均每次失败多耗费 1.0 轮重试，建议清理或重写。
```

---

## 适合谁用？

**适合你的情况：**
- 你经常在不同类型的项目间切换（比如 Python 后端、Web 前端、Rust、音频处理、硬件/仿真），不想让 50 个无关工具塞满上下文、干扰模型判断。
- 你想知道过去一周哪些报错重试白白烧掉了几万 Token，并把已经踩明白的解法沉淀成带测试的本地脚本。
- 无论单人写代码还是开多 Agent 协作，你都希望每次任务只加载最匹配的 2~5 个工具。

**不需要装的情况：**
- 你平时只用 AI 做纯问答聊天，很少让它读代码、跑命令或改项目。

---

## 60 秒现场验证（无需 API Key，无需 `pip install`）

不用空等一周，复制下面 3 行命令，立刻零 Token 扫一遍**你自己电脑上过去 7 天的真实日志**（纯 Python 3 标准库，只读扫描，敏感凭据自动打码）：

```bash
# 1. 克隆仓库
git clone https://github.com/3CC3/agent-toolbox.git ~/Projects/agent-toolbox

# 2. 初始化独立的个人数据仓库（默认位于 ~/Projects/personal-toolbox，与开源代码分离）
python3 ~/Projects/agent-toolbox/scripts/tb.py init
python3 ~/Projects/agent-toolbox/scripts/tb.py sync

# 3. 零 Token 扫描过去 7 天的 Antigravity / Codex / Claude Code 本地日志
python3 ~/Projects/agent-toolbox/scripts/miner.py --since 7d --top 5
```

> **`tb.py sync` 会扫描哪些内容：** 自动把 `~/.gemini/config/skills`、`~/.claude/skills`、`~/.codex/skills` 中已有的全局 Skill，以及 `~/.gemini/` 下的 MCP 工具定义统一编入 `registry.json`，**不会移动或修改任何原文件**。

---

## 一行命令接入你的 AI 编程工具

选你常用的工具建一条软链接，宿主 Agent 即可自动识别 `SKILL.md`：

- **Antigravity：**
  ```bash
  ln -s ~/Projects/agent-toolbox ~/.gemini/config/skills/agent-toolbox
  ```
- **Claude Code：**
  ```bash
  ln -s ~/Projects/agent-toolbox ~/.claude/skills/agent-toolbox
  ```
- **Codex CLI：**
  ```bash
  ln -s ~/Projects/agent-toolbox ~/.codex/skills/agent-toolbox
  ```

接好后对你的 Agent 说一句即可：
> **“用 agent-toolbox 挖一下我最近 7 天的对话日志，把能复用的脚本整理出来并跑通冒烟测试。”**

---

## 工作机制（4 条简单规则）

1. **按项目特征自动分域，不串台：**
   `tb.py detect <项目目录>` 根据文件后缀与项目标识（`pyproject.toml`、`package.json`、`Cargo.toml`、`.s2p`、`.wav` 等）自动匹配或新建领域，只启用 `core` + 当前项目领域。写 Python 项目时不会加载前端或音频工具。
2. **按需切片注入（`tb.py query --format brief`）：**
   单 Agent 干活前或主 Agent 派发子 Agent 时，只按任务描述检索并注入 Top-K（默认 2~5 个）匹配工具，归档工具与其他领域的工具不会进入上下文。
3. **严格的沙盒准入门禁（`tb.py stage`）：**
   所有候选脚本都会在新建的 `/tmp` 临时目录执行 `--smoke-test`；测试失败会自动清理退出，不会污染 `staging/` 与 `registry.json`（除非显式传入 `--allow-failing`）。
4. **隐私与代码彻底隔离：**
   开源仓库只包含通用引擎；你沉淀的脚本、`telemetry/usage.jsonl` 调用统计和 `proposals/pending.json` 全部保存在本地 `~/Projects/personal-toolbox`（可通过 `AGENT_TOOLBOX_HOME` 修改）。`miner.py` 输出前会自动将 `sk-...`、`AIza...`、`ghp_...`、`Bearer ...`、`password=...` 替换为 `[REDACTED]`。

---

## 常用命令

```bash
# 查看待审批的保留 / 归档 / 删除清单（中文输出加 --lang zh，默认英文）
python3 ~/Projects/agent-toolbox/scripts/tb.py inbox --lang zh

# 同意（approve）、拒绝（reject）或暂缓 14 天（snooze）某条提案
python3 ~/Projects/agent-toolbox/scripts/tb.py decide <proposal_id> --action approve

# 随时把已归档的工具恢复回活跃列表
python3 ~/Projects/agent-toolbox/scripts/tb.py unarchive <tool_id>

# 运行内置单元测试
python3 -m unittest discover -s ~/Projects/agent-toolbox/tests -v
```

## License

[MIT](./LICENSE) © 2026 3CC3
