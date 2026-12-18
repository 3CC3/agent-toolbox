**English** | [简体中文](./README.zh-CN.md)

# agent-toolbox

**Stop paying your AI agents to rewrite the same helper scripts and hit the same errors every week.**

`agent-toolbox` is a **100% local, zero-dependency Python CLI + Agent Skill** for **Antigravity, Codex, and Claude Code** — built for both **solo coding sessions** and **multi-agent teams**.

It scans your existing local agent logs (0 LLM tokens) to find where your agents burned tokens retrying the same broken commands or repeating the same ad-hoc scripts. Your coding agent turns those patterns into standalone scripts, verifies them with an isolated `/tmp` smoke test, injects **only the 2–5 tools relevant to the current project**, and gives you a plain-English savings summary before keeping, archiving, or deleting anything.

---

## See What It Finds in 10 Seconds

Run one read-only scan right after cloning (`miner.py --since 7d --top 5`). Here is what the actual Day-0 terminal output looks like:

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

**How those findings turn into permanent time-savers:**
1. **Stage 1 (`miner.py`, 0 LLM tokens):** Flags wasted retry loops (`retry_pitfall`), cross-session scripts (`repeated_pattern`), and heavy file-read bursts (`mechanical_batch`).
2. **Stage 2 (Your Agent + `tb.py stage`):** Writes a clean script and verifies it with `--smoke-test` inside an isolated `/tmp` sandbox. If the smoke test fails, staging aborts automatically.
3. **End-of-task audit (`tb.py inbox`):** As tools run via `tb.py run`, real pass/fail counts and token estimates accumulate. Only when you check `inbox` (or at task completion) do you see a short report:

```markdown
### Toolbox Proposals (reply: approve / reject / snooze)

- **[prop-promote-docker-clean-build]** [Keep] `docker-clean-build` (domain: `core`): Clean rebuild helper that avoids stale BuildKit cache locks. Metrics: saved ~28.4k tokens, passed 3/3 runs, avoided 3 retry loops, smoke test PASS.
- **[prop-archive-old-csv-export]** [Archive] `old-csv-export` (remove from `python` default index): unused for 65 days (4 prior runs, ~6.2k tokens saved). Code stays on disk; restore anytime with `tb.py unarchive`.
- **[prop-delete-flaky-log-grep]** [Delete/Rewrite] `flaky-log-grep` (domain: `core`): failed 3/4 recent runs (25.0% pass rate, avg 1.0 wasted retry turns per failure).
```

---

## Is This For You?

**Useful if:**
- You jump across different codebases (e.g., Python APIs, web frontends, Rust, audio, EDA) and don't want 50 unrelated tools polluting your agent's context window.
- You want a concrete audit of which commands burned tokens in retries this week, and a clean way to turn them into tested local scripts.
- You run solo sessions or multi-agent teams and want each task/Worker to load only the 2–5 tools it actually needs.

**Skip this if:**
- You mostly ask one-off chat questions and rarely run coding agents against real repositories.

---

## Try It in 60 Seconds (0 API Keys, 0 `pip install`)

Run these 3 commands right now on **your own** last 7 days of local logs (Python 3 stdlib only, read-only scan, secrets auto-redacted):

```bash
# 1. Clone the repo
git clone https://github.com/3CC3/agent-toolbox.git ~/Projects/agent-toolbox

# 2. Initialize your separate personal toolbox data repo (default: ~/Projects/personal-toolbox)
python3 ~/Projects/agent-toolbox/scripts/tb.py init
python3 ~/Projects/agent-toolbox/scripts/tb.py sync

# 3. Scan your last 7 days of Antigravity / Codex / Claude Code logs (0 LLM tokens)
python3 ~/Projects/agent-toolbox/scripts/miner.py --since 7d --top 5
```

> **What `tb.py sync` indexes:** It discovers existing global skills in `~/.gemini/config/skills`, `~/.claude/skills`, and `~/.codex/skills` (plus Antigravity MCP schemas under `~/.gemini/`) into `registry.json` without moving or modifying any original files.

---

## Hook It Into Your Agent (1 Command)

Symlink the directory so your coding agent loads `SKILL.md` natively:

- **Antigravity:**
  ```bash
  ln -s ~/Projects/agent-toolbox ~/.gemini/config/skills/agent-toolbox
  ```
- **Claude Code:**
  ```bash
  ln -s ~/Projects/agent-toolbox ~/.claude/skills/agent-toolbox
  ```
- **Codex CLI:**
  ```bash
  ln -s ~/Projects/agent-toolbox ~/.codex/skills/agent-toolbox
  ```

Then tell your agent:
> **"Use agent-toolbox to mine my last 7 days of logs and stage any reusable scripts with smoke tests."**

---

## How It Works (4 Plain Rules)

1. **Auto-sorted by project directory:**
   `tb.py detect <project_dir>` inspects file extensions and markers (`pyproject.toml`, `package.json`, `Cargo.toml`, `.s2p`, `.wav`, etc.) and binds the project to `core` + its matching domain. Web tools never leak into Python/Rust repos.
2. **Scoped dispatch (`tb.py query --format brief`):**
   Solo agents or multi-agent Coordinators query `core` + the active project domain and inject only the top 2–5 matching tools (`--top 5`). Archived and unrelated-domain tools stay out of context.
3. **Strict smoke-test gate (`tb.py stage`):**
   Every candidate runs its `--smoke-test` inside a fresh `/tmp` directory before registration. Failing scripts are automatically removed and never enter `staging/` or `registry.json` (unless `--allow-failing` is passed explicitly).
4. **Strict separation & privacy:**
   Engine code lives here; your scripts, `telemetry/usage.jsonl`, and `proposals/pending.json` live separately in `~/Projects/personal-toolbox` (override via `AGENT_TOOLBOX_HOME`). `miner.py` scrubs `sk-...`, `AIza...`, `ghp_...`, `Bearer ...`, and `password=...` as `[REDACTED]` before printing.

---

## Everyday Commands

```bash
# View pending keep/archive/delete proposals (use --lang zh for Chinese)
python3 ~/Projects/agent-toolbox/scripts/tb.py inbox

# Approve, reject, or snooze (14 days) a proposal
python3 ~/Projects/agent-toolbox/scripts/tb.py decide <proposal_id> --action approve

# Restore an archived tool back to active
python3 ~/Projects/agent-toolbox/scripts/tb.py unarchive <tool_id>

# Run the built-in unit tests
python3 -m unittest discover -s ~/Projects/agent-toolbox/tests -v
```

## License

[MIT](./LICENSE) © 2026 3CC3
