# Agent Toolbox Reference Protocol

## 1. Permission Tags

Every local tool staged in `tools/{staging,active,archive}/` must declare one explicit permission level:

| Tag | Meaning | Typical Examples |
| :--- | :--- | :--- |
| `read-only` | Only reads files/stdin and prints to stdout; makes no disk writes or network calls. | S-parameter parsers, log analyzers, AST extractors, ROI estimators |
| `no-network` | May write outputs inside the current workspace or specified output path; zero network access. | Batch format converters, test report generators, plot builders |
| `workspace-write` | Modifies project files or invokes external/networked tools. | Automated patchers, external API wrappers |

## 2. End-of-Task Proposal Format (大白话 + 硬核 ROI 账单)

When presenting pending proposals from `tb.py audit` / `tb.py inbox` at the end of a task, keep each item to 2–3 lines combining plain-language reasoning and concrete numbers:

### Keep / Promote (`staging` -> `active`)
> - **[prop-promote-s2p-kfactor-check]** **【建议保留】** `s2p-kfactor-check`（归入 `rf-eda`）：自动计算 Touchstone 文件的稳定因子 K 和增益，不用每次重新推导公式。
>   - **硬核账单**：累计省下约 **4.2 万 Token**，在 **3 次**仿真后处理里一次跑通，**4 个**边界单测全部 PASS。

### Archive (`active` -> `archive`)
> - **[prop-archive-old-wav-tagger]** **【建议归档】** `old-wav-tagger`（移出 `audio` 默认索引）：已经 **90 天**没用过（历史用过 2 次、省下约 6k Token）。移入归档区后不再占日常上下文，以后需要随时用 `tb.py unarchive` 一键找回。

### Delete / Refactor (`failures >= 50%`)
> - **[prop-delete-quick-pdf-crop]** **【建议删除/重构】** `quick-pdf-crop`（当前在 `core`）：最近 **5 次**调用失败了 **4 次**（成功率 20%），平均每次失败让 Agent 多绕 **12 轮**弯路，继续留着反而拖慢进度、浪费 Token。

## 3. Worker Brief Injection Template

When Coordinator delegates work to a subagent, paste the output of `tb.py query --format brief`:

```markdown
## Assigned Toolbox Slice (domains: core, rf-eda)

- **`s2p-kfactor-check`** (script | read-only, pass 3/3): Parse .s2p files and compute Rollett stability factor K.
  - Invoke: `python3 /path/to/tb.py run s2p-kfactor-check --`

> Rule: Use the assigned tools above first instead of rewriting equivalent logic. If a critical tool is missing mid-task, request a refill from the Coordinator.
```

## 4. Two-Stage Trace Mining Budget

- **Stage 1 (`miner.py`)**: Pure local Python, **0 LLM tokens**. Reads `~/.gemini/antigravity/brain`, `~/.codex/sessions`, and `~/.claude/projects`, scrubs secrets (`sk-...`, `AIza...`, `ghp_...`, `Bearer ...`, `password=...`), and emits at most `<4KB` JSON/Markdown summary.
- **Stage 2 (Host Agent)**: Synthesizes standalone Python/Bash script + isolated smoke test (`tb.py stage --smoke-test ...`). Any script that fails its smoke test in `/tmp` is rejected before ever reaching the user's inbox.
