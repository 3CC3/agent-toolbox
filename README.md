# agent-toolbox

一个 **100% Local-First、零外部依赖** 的开源 AI Agent 个人动态工具库 Skill。

让你的 **Antigravity / Codex / Claude Code** 多 Agent 团队越用越懂你：
- **自动按项目切换知识域**：切到射频 EDA 项目只加载 `rf-eda + core`，切到音频项目只加载 `audio + core`，绝不串台浪费上下文。
- **Coordinator → Worker 按需分发**：派活前只把 Top-K 最相关的工具注入子 Agent 任务书，干活途中缺工具再定向补领。
- **两阶段后台轨迹挖矿（`miner.py --since 7d`）**：装完立刻零 Token 扫描本机历史对话与踩坑记录，自动提炼出带隔离沙盒测试的干净脚本。
- **静默孵化 + 任务末尾大白话 ROI 账单审批**：平时零打扰，只在任务收尾时用大白话 + 真实省下的 Token / 成功率 / 避坑次数账单向你汇报。

---

## 60 秒上手：装完立刻从过去 7 天记录里挖出你的第一批工具

```bash
# 1. 克隆开源仓库
git clone https://github.com/3CC3/agent-toolbox.git ~/Projects/agent-toolbox

# 2. 初始化你的个人工具库数据仓库（与引擎完全分离，默认 ~/Projects/personal-toolbox）
python3 ~/Projects/agent-toolbox/scripts/tb.py init
python3 ~/Projects/agent-toolbox/scripts/tb.py sync

# 3. 零 Token 扫描你过去 7 天的 Antigravity / Codex / Claude Code 历史轨迹
python3 ~/Projects/agent-toolbox/scripts/miner.py --since 7d --top 5
```

或者安装为 Skill 后，直接对你的 Agent 说一句：
> **“用 agent-toolbox 挖一下我最近 7 天的对话记录，看看有什么值得沉淀成工具的。”**

---

## 接入主流 AI 编程工具

### Antigravity
```bash
ln -s ~/Projects/agent-toolbox ~/.gemini/config/skills/agent-toolbox
```
可选：在 `~/.gemini/config/rules/agent-toolbox.md` 放入一行轻量触发规则，即可在复杂开发或多 Agent 协作时自动激活工具员。

### Claude Code / Codex
本仓库完全遵循标准 `SKILL.md` + `scripts/` 规范：
- **Claude Code**：软链接至 `~/.claude/skills/agent-toolbox`。
- **Codex CLI**：软链接至 `~/.codex/skills/agent-toolbox`。

---

## 核心设计原则

1. **引擎与个人数据彻底解耦**：
   - `agent-toolbox/` 只放开源引擎代码，**绝不存你的个人工具、日志或项目路径**。
   - `~/Projects/personal-toolbox/`（可通过环境变量 `AGENT_TOOLBOX_HOME` 自定义）是你的私有 Git 仓库，托管你沉淀下来的 `active/`、`staging/`、`archive/` 工具与真实统计。
2. **两阶段漏斗极度省 Token**：
   - Stage 1（`miner.py`）纯 Python 确定性初筛，自动过滤 `ls`/`cat`/`git status` 等噪音，只抓 **踩坑重试链（`retry_pitfall`）**、**跨会话重复脚本（`repeated_pattern`）** 和 **高耗 Token 机械批处理（`mechanical_batch`）**，并脱敏所有密钥。
   - Stage 2 由宿主 Agent 提炼成独立脚本并在隔离临时目录跑通 `--smoke-test` 后才进入 `staging/`。
3. **基于硬核 ROI 账单的生命周期治理**：
   - 试跑达标 → 建议转正（`promote`）
   - 长期冷门（默认 60 天未用）→ 建议归档（`archive`，退出默认索引省上下文，随时可 `unarchive` 复活）
   - 高失败率拖累 Agent → 建议删除/重构（`delete`）

---

## 隐私与安全承诺

- **100% 本地运行，零网络上传**：所有对话轨迹扫描、工具执行、Token 统计均在本地完成。
- **自动密钥脱敏**：`miner.py` 输出前自动将 `sk-...`、`AIza...`、`ghp_...`、`Bearer ...`、`password=...` 等敏感凭据替换为 `[REDACTED]`。
- **权限标签强制声明**：每个工具必须标记 `read-only` / `no-network` / `workspace-write`。

## 运行测试

```bash
python3 -m unittest discover -s ~/Projects/agent-toolbox/tests -v
```

## License

[MIT](./LICENSE) © 2026 3CC3
