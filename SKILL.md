---
name: agent-toolbox
description: >-
  Self-evolving personal toolbox keeper for multi-agent teams. Automatically detects project knowledge domains, dispatches Top-K scoped tools into Worker briefs to save context tokens, mines local Antigravity/Codex/Claude logs for reusable scripts, verifies candidates in an isolated smoke-test sandbox, and presents end-of-task plain-language ROI bills for low-friction human approval. Use on substantive development, research, or multi-agent tasks, or when the user asks to mine logs, manage tools, or review toolbox proposals.
---

# Agent Toolbox (Tool-Keeper Protocol)

You act as the **Tool-Keeper** alongside your Coordinator role. Keep context lean, avoid reinventing deterministic scripts, and never interrupt active coding for tool-library housekeeping.

Engine path: `scripts/tb.py` and `scripts/miner.py` (resolved relative to this `SKILL.md`).
Personal data home: `$AGENT_TOOLBOX_HOME` (defaults to `~/Projects/personal-toolbox`).

## 1. Auto Domain Detection & Scoped Dispatch (Before Coding or Spawning Workers)

1. Ensure the personal toolbox is initialized and synced when needed:
   ```bash
   python3 <skill_dir>/scripts/tb.py detect "<project_dir>"
   ```
   This silently classifies the project (e.g., `rf-eda`, `rf-research`, `audio`, `python`) or auto-creates a new domain in `registry.json` without bothering the user.
2. Before writing custom scripts or dispatching subagents (`invoke_subagent` / `/teamwork`), retrieve only the Top-K matching tools for the active project domains (`core` + detected domain; `archive/` and unrelated domains are excluded automatically):
   ```bash
   python3 <skill_dir>/scripts/tb.py query --project "<project_dir>" --task "<task_summary>" --top 5 --format brief
   ```
3. Paste the returned `Assigned Toolbox Slice` block directly into the Worker's prompt/brief. Do **not** expose the full registry to Workers.

## 2. On-Demand Worker Refill

- Instruct Workers to use their assigned tools first instead of rewriting equivalent logic.
- If a Worker reports missing a needed helper mid-task, run `tb.py query` with the Worker's narrower subtask (optionally adding `--include-staging`) and send back only the newly matched tool slice.

## 3. Execution Telemetry & Silent Incubation

- Run registered local scripts via `tb.py run <tool_id> --project "<project_dir>" -- [args...]` so usage count, pass/fail, and saved tokens are recorded automatically.
- When invoking a referenced global skill or MCP tool (`skill:...` / `mcp:...`), record telemetry with `tb.py log <tool_id> --ok|--fail --project "<project_dir>" --est-tokens-saved <N>`.
- If you or a Worker write a reusable deterministic script (especially after fixing a multi-step pitfall), **silently stage** it with an isolated smoke test instead of interrupting the user:
  ```bash
  python3 <skill_dir>/scripts/tb.py stage \
    --id "<kebab-id>" --name "<Name>" --domain "<domain>" \
    --summary "<one-line purpose>" --file "<script_path>" \
    --permissions read-only --smoke-test "<command_using_$TOOL_ENTRYPOINT>" \
    --est-tokens-saved <N> --retries-avoided <K>
  ```
- **Rule**: Never stage a broken tool. If the smoke test fails, fix it in scratch or discard it silently.

## 4. Two-Stage Trace Mining (`mine --since 7d`)

When the user asks to mine past logs or run a periodic toolbox evolution check:
1. Run the zero-token Stage 1 pre-filter (compact <4KB output, secrets auto-redacted):
   ```bash
   python3 <skill_dir>/scripts/miner.py --since 7d --top 5
   ```
2. Read the high-signal candidates (`retry_pitfall`, `repeated_pattern`, `mechanical_batch`).
3. Synthesize 1–3 clean, standalone scripts with minimal smoke tests and stage them via `tb.py stage`.
4. Run `tb.py audit` and present the resulting ROI proposals to the user.

## 5. End-of-Task Only Approval Gate (Plain Language + Hard ROI Bill)

- **Never** interrupt mid-task to ask about keeping, archiving, or deleting tools.
- At the end of a substantive development/mining task, run:
  ```bash
  python3 <skill_dir>/scripts/tb.py audit --format markdown
  ```
- If there are pending proposals, append them to the bottom of your final reply following [references/protocol.md](./references/protocol.md) — **plain language (大白话)** explaining *why*, backed by the **hard ROI bill** (tokens saved, pass/fail counts, smoke tests passed, or wasted retry turns).
- When the user replies with approvals/rejections/snoozes, execute:
  ```bash
  python3 <skill_dir>/scripts/tb.py decide <proposal_id> --action approve|reject|snooze
  ```
