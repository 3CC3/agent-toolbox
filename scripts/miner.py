#!/usr/bin/env python3
"""Two-stage Trace-to-Tool pre-filter & real-token ROI estimator.

Zero-LLM-token Stage 1 scanner across Antigravity, Codex, and Claude Code
session logs. Emits compact (<4KB), secret-redacted high-signal candidates for
the host agent to synthesize into smoke-tested toolbox scripts.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


TRIVIAL_PREFIXES = (
    "ls",
    "pwd",
    "cd",
    "cat",
    "head",
    "tail",
    "git status",
    "git diff",
    "git log",
    "git branch",
    "echo",
    "printf",
    "rg",
    "grep",
    "find",
    "wc",
    "which",
    "type",
    "true",
    "false",
    "stat",
    "file",
    "uname",
)

SECRET_PATTERNS = [
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"), "sk-[REDACTED]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"), "AIza[REDACTED]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{16,}\b"), "gh_[REDACTED]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{12,}\b"), "xox_[REDACTED]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._-]{12,}"), "Bearer [REDACTED]"),
    (re.compile(r"(?i)\b(password|passwd|api[_-]?key|secret|token)\s*=\s*['\"]?[^\s'\"&]{6,}['\"]?"), r"\1=[REDACTED]"),
]


def unquote_arg(val: Any) -> str:
    """Unwrap JSON-serialized string values found in Antigravity transcript tool_calls."""
    s = str(val or "").strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            decoded = json.loads(s)
            if isinstance(decoded, str):
                return decoded.strip()
        except json.JSONDecodeError:
            return s[1:-1].strip()
    return s


def redact_secrets(text: str) -> str:
    """Scrub API keys, tokens, and inline credentials from trace snippets."""
    out = text
    for pat, repl in SECRET_PATTERNS:
        out = pat.sub(repl, out)
    return out


def parse_since(spec: str) -> dt.datetime:
    """Parse --since value like '7d', '24h', or ISO date into UTC datetime."""
    m = re.fullmatch(r"(\d+)([dh])", spec.strip().lower())
    now = dt.datetime.now(dt.timezone.utc)
    if m:
        val = int(m.group(1))
        delta = dt.timedelta(days=val) if m.group(2) == "d" else dt.timedelta(hours=val)
        return now - delta
    try:
        parsed = dt.datetime.fromisoformat(spec.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed
    except ValueError:
        return now - dt.timedelta(days=7)


def parse_iso_dt(ts: str | None) -> dt.datetime | None:
    if not ts:
        return None
    try:
        parsed = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed
    except ValueError:
        return None


def infer_domain_from_context(text: str, cwds: list[str]) -> str:
    """Heuristically map command/path context to a knowledge domain."""
    blob = (text + " " + " ".join(cwds)).lower()
    if any(k in blob for k in (".s2p", ".s4p", "touchstone", "ads", "rfic", "smith", "sparam", "netlist", "eda")):
        return "rf-eda"
    if any(k in blob for k in ("arxiv", ".tex", ".bib", "amplifier", "paper", "matlab", "research")):
        return "rf-research"
    if any(k in blob for k in (".wav", ".flac", ".mp3", "audio", "ffmpeg", "pcm", "dsp")):
        return "audio"
    if any(k in blob for k in ("cargo ", "cargo.toml", ".rs", "rustc")):
        return "rust"
    if any(k in blob for k in ("package.json", "tsconfig", "vite", "nextjs", "react", ".tsx", ".ts", "npm ", "pnpm ")):
        return "web-app"
    if any(k in blob for k in ("python", "pytest", "ruff", "pyproject.toml", ".py", "pip ")):
        return "python"
    return "core"


def is_trivial_command(cmd: str) -> bool:
    """Return True for basic inspection commands that should not become repeated_pattern tools."""
    stripped = cmd.strip()
    if not stripped:
        return True
    # Strip leading env vars or cd prefix
    stripped = re.sub(r"^(?:[A-Z_][A-Z0-9_]*=\S+\s+)+", "", stripped)
    first_seg = re.split(r"\s*(?:&&|\|\||;|\|)\s*", stripped)[0].strip()
    if first_seg.startswith("cd ") and ("&&" in stripped or ";" in stripped):
        parts = re.split(r"\s*(?:&&|;)\s*", stripped, maxsplit=1)
        if len(parts) > 1:
            first_seg = parts[1].strip()
    low = first_seg.lower()
    if any(low == p or low.startswith(p + " ") for p in TRIVIAL_PREFIXES):
        # Allow if chained into a substantial script or pipeline with python/awk/jq
        if not any(kw in stripped.lower() for kw in ("python3 -c", "python -c", "<<", "jq ", "awk ")):
            return True
    return False


def normalize_command(cmd: str) -> str:
    """Normalize a shell command into a canonical structural signature."""
    s = cmd.strip()
    # Unwrap Codex JS cmd runner wrapper if present
    m_js = re.match(r"^await\s+eval\(load\([\"']cmd[\"']\)\)\(`(.*)`\)\s*;?$", s, re.DOTALL)
    if m_js:
        s = m_js.group(1).strip()
    # Collapse inline heredoc / python -c bodies into a structural fingerprint
    if "python3 -c" in s or "python -c" in s:
        m = re.search(r"python3?\s+-c\s+(['\"])(.*)\1", s, re.DOTALL)
        if m:
            body = m.group(2)
            # Extract key imported modules / calls as signature
            imports = sorted(set(re.findall(r"\bimport\s+([a-zA-Z0-9_]+)", body)))
            calls = sorted(set(re.findall(r"\b([a-zA-Z_][a-zA-Z0-9_]{2,})\(", body)))[:5]
            return f"python -c [imports:{','.join(imports[:4])}|calls:{','.join(calls)}]"
    # Strip quoted literals, absolute/relative file paths, numbers, timestamps
    s = re.sub(r"(['\"]).*?\1", "<STR>", s, flags=re.DOTALL)
    s = re.sub(r"(?:/[\w.@+-]+)+", "<PATH>", s)
    s = re.sub(r"\b\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}\S*", "<TS>", s)
    s = re.sub(r"\b\d+(?:\.\d+)?\b", "<N>", s)
    s = re.sub(r"\s+", " ", s).strip()
    if s in {"<STR>", "<PATH>", "<N>", ""}:
        return ""
    return s[:160]


@dataclass
class TraceEvent:
    """Normalized command or inspection event extracted from any agent log."""
    source: str
    session_id: str
    cwd: str
    kind: str  # "cmd" | "read" | "write"
    command: str
    ok: bool
    tokens: int
    cache_tokens: int = 0
    error_snippet: str = ""
    timestamp: str = ""


class TraceAdapter:
    """Base interface for agent trace adapters."""
    name: str = "base"

    def extract(self, since: dt.datetime, exclude_convs: set[str]) -> tuple[list[TraceEvent], dict[str, int]]:
        raise NotImplementedError


class AntigravityAdapter(TraceAdapter):
    """Adapter for ~/.gemini/antigravity/brain/<conv-id>/.system_generated/logs/transcript.jsonl."""
    name = "antigravity"

    def __init__(self, root: Path | None = None) -> None:
        self.root = root or (Path.home() / ".gemini" / "antigravity" / "brain")

    def extract(self, since: dt.datetime, exclude_convs: set[str]) -> tuple[list[TraceEvent], dict[str, int]]:
        events: list[TraceEvent] = []
        stats = {"files_scanned": 0, "files_failed": 0}
        if not self.root.exists():
            return events, stats

        for log_path in self.root.glob("*/.system_generated/logs/transcript.jsonl"):
            conv_id = log_path.parts[-4]
            if any(conv_id.startswith(ex) or ex in conv_id for ex in exclude_convs):
                continue
            try:
                mtime = dt.datetime.fromtimestamp(log_path.stat().st_mtime, tz=dt.timezone.utc)
                if mtime < since:
                    continue
            except OSError:
                continue

            stats["files_scanned"] += 1
            pending_cmds: list[TraceEvent] = []
            last_tokens = 0
            last_cache = 0
            inferred_cwd = ""

            try:
                with log_path.open("r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            obj = json.loads(line)
                        except json.JSONDecodeError:
                            continue

                        created_dt = parse_iso_dt(obj.get("created_at"))
                        if created_dt and created_dt < since:
                            continue

                        etype = obj.get("type")
                        if etype == "PLANNER_RESPONSE":
                            in_tok = int(obj.get("input_tokens") or 0)
                            out_tok = int(obj.get("output_tokens") or 0)
                            cache_tok = int(obj.get("cache_read_tokens") or 0)
                            step_tok = max(0, in_tok - cache_tok) + out_tok
                            if step_tok == 0:
                                step_tok = in_tok + out_tok
                            last_tokens = step_tok
                            last_cache = cache_tok

                            tool_calls = obj.get("tool_calls") or []
                            per_call_tok = step_tok // max(len(tool_calls), 1)
                            per_call_cache = cache_tok // max(len(tool_calls), 1)

                            for tc in tool_calls:
                                tname = tc.get("name", "")
                                args = tc.get("args") or tc.get("arguments") or {}
                                if not isinstance(args, dict):
                                    continue
                                if tname == "run_command":
                                    cmd = unquote_arg(args.get("CommandLine"))
                                    ev = TraceEvent(
                                        source="antigravity",
                                        session_id=conv_id,
                                        cwd=inferred_cwd,
                                        kind="cmd",
                                        command=cmd,
                                        ok=True,
                                        tokens=per_call_tok,
                                        cache_tokens=per_call_cache,
                                        timestamp=str(obj.get("created_at") or ""),
                                    )
                                    events.append(ev)
                                    pending_cmds.append(ev)
                                elif tname == "read_file":
                                    p = unquote_arg(args.get("Path"))
                                    if p and not inferred_cwd:
                                        inferred_cwd = str(Path(p).parent)
                                    events.append(
                                        TraceEvent(
                                            source="antigravity",
                                            session_id=conv_id,
                                            cwd=inferred_cwd or (str(Path(p).parent) if p else ""),
                                            kind="read",
                                            command=f"read_file {p}",
                                            ok=True,
                                            tokens=per_call_tok,
                                            cache_tokens=per_call_cache,
                                            timestamp=str(obj.get("created_at") or ""),
                                        )
                                    )
                                elif tname in ("write_file", "edit_file"):
                                    p = unquote_arg(args.get("Path"))
                                    if p and not inferred_cwd:
                                        inferred_cwd = str(Path(p).parent)

                        elif etype == "GENERIC":
                            content = str(obj.get("content") or "")
                            m = re.search(r"Command exited with code (\d+)\.", content)
                            if m and pending_cmds:
                                code = int(m.group(1))
                                target = pending_cmds.pop(0)
                                target.ok = code == 0
                                if code != 0:
                                    err_lines = [
                                        ln for ln in content.splitlines()
                                        if ln.strip() and not ln.startswith(("Created At:", "Completed At:", "Command exited"))
                                    ]
                                    target.error_snippet = "\n".join(err_lines[-3:])[:240]
                            elif obj.get("status") == "ERROR" and pending_cmds:
                                target = pending_cmds.pop(0)
                                target.ok = False
                                target.error_snippet = content[:240]
            except OSError:
                stats["files_failed"] += 1

        return events, stats


class CodexAdapter(TraceAdapter):
    """Adapter for ~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl."""
    name = "codex"

    def __init__(self, root: Path | None = None) -> None:
        self.root = root or (Path.home() / ".codex" / "sessions")

    @staticmethod
    def _extract_codex_cmd(name: str, raw_payload: Any) -> str:
        cmd_str = ""
        if isinstance(raw_payload, str):
            stripped = raw_payload.strip()
            if stripped.startswith("{"):
                try:
                    parsed = json.loads(stripped)
                    if isinstance(parsed, dict):
                        cmd_str = str(parsed.get("cmd") or parsed.get("command") or parsed.get("input") or stripped)
                except json.JSONDecodeError:
                    cmd_str = stripped
            else:
                cmd_str = stripped
        elif isinstance(raw_payload, dict):
            cmd_str = str(raw_payload.get("cmd") or raw_payload.get("command") or raw_payload.get("input") or "")
        m_js = re.match(r"^await\s+eval\(load\([\"']cmd[\"']\)\)\(`(.*)`\)\s*;?$", cmd_str, re.DOTALL)
        if m_js:
            cmd_str = m_js.group(1).strip()
        return cmd_str

    @staticmethod
    def _is_codex_error_output(out_str: str) -> bool:
        if re.search(r"(?:Exit code|exited with code)\s*:\s*[1-9]\d*", out_str, re.IGNORECASE):
            return True
        if re.search(r"(?:exited with code)\s+[1-9]\d*", out_str, re.IGNORECASE):
            return True
        if "Traceback (most recent call last):" in out_str:
            return True
        if re.search(r"^(?:SyntaxError|ModuleNotFoundError|FileNotFoundError|CommandNotFound):", out_str, re.MULTILINE):
            return True
        return False

    def extract(self, since: dt.datetime, exclude_convs: set[str]) -> tuple[list[TraceEvent], dict[str, int]]:
        events: list[TraceEvent] = []
        stats = {"files_scanned": 0, "files_failed": 0}
        if not self.root.exists():
            return events, stats

        for log_path in self.root.rglob("*.jsonl"):
            try:
                mtime = dt.datetime.fromtimestamp(log_path.stat().st_mtime, tz=dt.timezone.utc)
                if mtime < since:
                    continue
            except OSError:
                continue

            stats["files_scanned"] += 1
            session_id = log_path.stem
            cwd = ""
            by_call_id: dict[str, TraceEvent] = {}
            turn_events: list[TraceEvent] = []

            try:
                with log_path.open("r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            obj = json.loads(line)
                        except json.JSONDecodeError:
                            continue

                        otype = obj.get("type")
                        pl = obj.get("payload") or {}
                        if not isinstance(pl, dict):
                            continue

                        if otype == "session_meta":
                            session_id = str(pl.get("session_id") or session_id)
                            cwd = str(pl.get("cwd") or cwd)
                            ts = parse_iso_dt(pl.get("timestamp"))
                            if ts and ts < since:
                                break

                        elif otype == "response_item":
                            ptype = pl.get("type")
                            if ptype in ("custom_tool_call", "function_call"):
                                name = str(pl.get("name") or "")
                                if name in ("exec", "exec_command", "shell_command", "shell", "bash"):
                                    raw_in = pl.get("input") if ptype == "custom_tool_call" else pl.get("arguments")
                                    cmd = self._extract_codex_cmd(name, raw_in)
                                    ev = TraceEvent(
                                        source="codex",
                                        session_id=session_id,
                                        cwd=cwd,
                                        kind="cmd",
                                        command=cmd,
                                        ok=True,
                                        tokens=0,
                                    )
                                    events.append(ev)
                                    turn_events.append(ev)
                                    cid = str(pl.get("call_id") or "")
                                    if cid:
                                        by_call_id[cid] = ev

                            elif ptype in ("custom_tool_call_output", "function_call_output"):
                                cid = str(pl.get("call_id") or "")
                                out_str = str(pl.get("output") or "")
                                if cid and cid in by_call_id and self._is_codex_error_output(out_str):
                                    ev = by_call_id[cid]
                                    ev.ok = False
                                    ev.error_snippet = out_str[-240:]

                        elif otype == "token_usage_record":
                            usage = pl.get("usage") or pl.get("turn_token_usage") or {}
                            if isinstance(usage, dict) and turn_events:
                                in_tok = int(usage.get("input_tokens") or 0)
                                cached = int(usage.get("cached_input_tokens") or 0)
                                out_tok = int(usage.get("output_tokens") or 0)
                                real_tok = max(0, in_tok - cached) + out_tok
                                if real_tok == 0:
                                    real_tok = int(usage.get("total_tokens") or 0)
                                share = real_tok // len(turn_events)
                                c_share = cached // len(turn_events)
                                for ev in turn_events:
                                    ev.tokens += share
                                    ev.cache_tokens += c_share
                                turn_events.clear()
            except OSError:
                stats["files_failed"] += 1

        return events, stats


class ClaudeCodeAdapter(TraceAdapter):
    """Adapter for ~/.claude/projects/**/*.jsonl."""
    name = "claude"

    def __init__(self, root: Path | None = None) -> None:
        self.root = root or (Path.home() / ".claude" / "projects")

    def extract(self, since: dt.datetime, exclude_convs: set[str]) -> tuple[list[TraceEvent], dict[str, int]]:
        events: list[TraceEvent] = []
        stats = {"files_scanned": 0, "files_failed": 0}
        if not self.root.exists():
            return events, stats

        for log_path in self.root.rglob("*.jsonl"):
            try:
                mtime = dt.datetime.fromtimestamp(log_path.stat().st_mtime, tz=dt.timezone.utc)
                if mtime < since:
                    continue
            except OSError:
                continue

            stats["files_scanned"] += 1
            session_id = log_path.stem
            by_use_id: dict[str, TraceEvent] = {}

            try:
                with log_path.open("r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            obj = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        cwd = str(obj.get("cwd") or "")
                        msg = obj.get("message") or {}
                        if not isinstance(msg, dict):
                            continue
                        content = msg.get("content")
                        if not isinstance(content, list):
                            continue

                        usage = msg.get("usage") or {}
                        in_tok = int(usage.get("input_tokens") or 0)
                        out_tok = int(usage.get("output_tokens") or 0)
                        cache_tok = int(usage.get("cache_read_input_tokens") or 0)
                        step_tok = in_tok + out_tok

                        tool_uses = [c for c in content if isinstance(c, dict) and c.get("type") == "tool_use"]
                        per_tok = step_tok // max(len(tool_uses), 1)
                        for block in tool_uses:
                            bname = block.get("name", "")
                            inp = block.get("input") or {}
                            if bname == "Bash":
                                ev = TraceEvent(
                                    source="claude",
                                    session_id=session_id,
                                    cwd=cwd,
                                    kind="cmd",
                                    command=str(inp.get("command") or ""),
                                    ok=True,
                                    tokens=per_tok,
                                    cache_tokens=cache_tok,
                                )
                                events.append(ev)
                                if block.get("id"):
                                    by_use_id[str(block["id"])] = ev
                            elif bname == "Read":
                                events.append(
                                    TraceEvent(
                                        source="claude",
                                        session_id=session_id,
                                        cwd=cwd,
                                        kind="read",
                                        command=f"read_file {inp.get('file_path', '')}",
                                        ok=True,
                                        tokens=per_tok,
                                        cache_tokens=cache_tok,
                                    )
                                )

                        for block in content:
                            if isinstance(block, dict) and block.get("type") == "tool_result":
                                uid = str(block.get("tool_use_id") or "")
                                if uid in by_use_id and block.get("is_error"):
                                    by_use_id[uid].ok = False
                                    by_use_id[uid].error_snippet = str(block.get("content") or "")[:240]
            except OSError:
                stats["files_failed"] += 1

        return events, stats


def detect_signals(events: list[TraceEvent], top_k: int = 5) -> list[dict[str, Any]]:
    """Run Stage 1 deterministic detectors over normalized trace events."""
    by_session: dict[str, list[TraceEvent]] = {}
    for ev in events:
        by_session.setdefault(f"{ev.source}:{ev.session_id}", []).append(ev)

    candidates: list[dict[str, Any]] = []

    # 1. retry_pitfall: >= 2 consecutive failures followed by success
    for sess_key, sess_evs in by_session.items():
        cmd_evs = [e for e in sess_evs if e.kind == "cmd"]
        i = 0
        while i < len(cmd_evs):
            if not cmd_evs[i].ok:
                j = i
                while j < len(cmd_evs) and not cmd_evs[j].ok:
                    j += 1
                fail_streak = j - i
                if fail_streak >= 2 and j < len(cmd_evs) and cmd_evs[j].ok:
                    burned = sum(e.tokens for e in cmd_evs[i:j])
                    cwds = sorted({e.cwd for e in cmd_evs[i : j + 1] if e.cwd})
                    winning = cmd_evs[j].command
                    if not is_trivial_command(winning):
                        cand_text = winning + " " + " ".join(e.error_snippet for e in cmd_evs[i:j])
                        candidates.append(
                            {
                                "signal_type": "retry_pitfall",
                                "signature": normalize_command(winning),
                                "sources": sorted({cmd_evs[i].source}),
                                "occurrences": fail_streak + 1,
                                "retry_turns_wasted": fail_streak,
                                "real_tokens_burned": burned,
                                "est_tokens_saved_per_reuse": max(1500, burned if burned > 0 else fail_streak * 2500),
                                "suggested_domain": infer_domain_from_context(cand_text, cwds),
                                "project_cwds": cwds[:3],
                                "snippets": [
                                    redact_secrets(cmd_evs[i].command[:280]),
                                    redact_secrets(winning[:280]),
                                ],
                                "error_hint": redact_secrets(cmd_evs[j - 1].error_snippet[:180]),
                            }
                        )
                i = j + 1
            else:
                i += 1

    # 2. repeated_pattern: same structural command across >= 2 sessions or >= 3 substantial runs
    pattern_groups: dict[str, list[TraceEvent]] = {}
    for ev in events:
        if ev.kind != "cmd" or is_trivial_command(ev.command):
            continue
        sig = normalize_command(ev.command)
        if not sig:
            continue
        pattern_groups.setdefault(sig, []).append(ev)

    for sig, grp in pattern_groups.items():
        sess_set = {f"{e.source}:{e.session_id}" for e in grp}
        substantial = any(k in grp[0].command for k in ("python", "<<", "awk", "jq", "pytest", "codex"))
        if len(sess_set) >= 2 or (len(grp) >= 3 and substantial):
            burned = sum(e.tokens for e in grp)
            cwds = sorted({e.cwd for e in grp if e.cwd})
            avg_burn = burned // max(len(grp), 1)
            candidates.append(
                {
                    "signal_type": "repeated_pattern",
                    "signature": sig,
                    "sources": sorted({e.source for e in grp}),
                    "occurrences": len(grp),
                    "sessions_count": len(sess_set),
                    "retry_turns_wasted": sum(1 for e in grp if not e.ok),
                    "real_tokens_burned": burned,
                    "est_tokens_saved_per_reuse": max(1200, avg_burn if avg_burn > 0 else 2000),
                    "suggested_domain": infer_domain_from_context(sig + " " + grp[0].command, cwds),
                    "project_cwds": cwds[:3],
                    "snippets": [redact_secrets(grp[0].command[:280])],
                    "error_hint": "",
                }
            )

    # 3. mechanical_batch: >= 8 repetitive read_file steps in one session burning >= 30k real tokens
    for sess_key, sess_evs in by_session.items():
        read_evs = [e for e in sess_evs if e.kind == "read"]
        if len(read_evs) >= 8:
            burned = sum(e.tokens for e in read_evs)
            if burned >= 30000:
                cwds = sorted({e.cwd for e in read_evs if e.cwd})
                exts = sorted({Path(e.command.replace("read_file ", "")).suffix for e in read_evs if "." in e.command})
                candidates.append(
                    {
                        "signal_type": "mechanical_batch",
                        "signature": f"batch-read:{','.join(exts[:4]) or 'files'} ({len(read_evs)} reads)",
                        "sources": sorted({read_evs[0].source}),
                        "occurrences": len(read_evs),
                        "retry_turns_wasted": 0,
                        "real_tokens_burned": burned,
                        "est_tokens_saved_per_reuse": max(5000, int(burned * 0.7)),
                        "suggested_domain": infer_domain_from_context(" ".join(exts), cwds),
                        "project_cwds": cwds[:3],
                        "snippets": [redact_secrets(e.command[:180]) for e in read_evs[:2]],
                        "error_hint": "",
                    }
                )

    # Deduplicate by (signal_type, signature) and rank by ROI potential
    dedup: dict[tuple[str, str], dict[str, Any]] = {}
    for c in candidates:
        key = (c["signal_type"], c["signature"])
        if key not in dedup or c["real_tokens_burned"] > dedup[key]["real_tokens_burned"]:
            dedup[key] = c

    ranked = sorted(
        dedup.values(),
        key=lambda c: (
            c["retry_turns_wasted"] * 4000 + c["occurrences"] * 1500 + c["real_tokens_burned"]
        ),
        reverse=True,
    )
    return ranked[:top_k]


def format_markdown_report(result: dict[str, Any]) -> str:
    """Format compact (<4KB) mining report for the host Agent."""
    lines = [
        f"## Trace Mining Report (since {result['since']}, sources: {', '.join(result['sources'])})",
        f"Scanned {result['files_scanned']} logs ({result['events_extracted']} events, parse failures: {result['files_failed']}).",
        "",
    ]
    cands = result.get("candidates", [])
    if not cands:
        lines.append("No high-signal repetitive or retry-heavy tool candidates found in this window.")
        return "\n".join(lines)

    for idx, c in enumerate(cands, 1):
        lines.append(
            f"### {idx}. [{c['signal_type']}] `{c['signature'][:90]}` (domain: `{c['suggested_domain']}`)"
        )
        lines.append(
            f"- Occurrences: {c['occurrences']} | Retries wasted: {c['retry_turns_wasted']} | "
            f"Real tokens burned: {c['real_tokens_burned']} | Est. save/reuse: ~{c['est_tokens_saved_per_reuse']}"
        )
        if c.get("project_cwds"):
            lines.append(f"- Projects: {', '.join(c['project_cwds'])}")
        for snip in c.get("snippets", [])[:2]:
            lines.append(f"- Snippet: `{snip.replace(chr(10), ' ')[:200]}`")
        if c.get("error_hint"):
            lines.append(f"- Pitfall error: `{c['error_hint'].replace(chr(10), ' ')[:160]}`")
        lines.append("")

    report = "\n".join(lines)
    if len(report.encode("utf-8")) > 3900:
        report = report[:3600] + "\n\n...(truncated to stay under 4KB budget)"
    return report


def run_miner(
    since_spec: str = "7d",
    sources: list[str] | None = None,
    top_k: int = 5,
    exclude_convs: set[str] | None = None,
    antigravity_root: Path | None = None,
    codex_root: Path | None = None,
    claude_root: Path | None = None,
) -> dict[str, Any]:
    """Execute Stage 1 trace mining across selected adapters."""
    since = parse_since(since_spec)
    chosen = sources or ["antigravity", "codex", "claude"]
    excludes = exclude_convs or set()

    adapters: dict[str, TraceAdapter] = {
        "antigravity": AntigravityAdapter(antigravity_root),
        "codex": CodexAdapter(codex_root),
        "claude": ClaudeCodeAdapter(claude_root),
    }

    all_events: list[TraceEvent] = []
    files_scanned = 0
    files_failed = 0
    for src in chosen:
        adapter = adapters.get(src)
        if not adapter:
            continue
        evs, st = adapter.extract(since, excludes)
        all_events.extend(evs)
        files_scanned += st["files_scanned"]
        files_failed += st["files_failed"]

    cands = detect_signals(all_events, top_k=top_k)
    return {
        "since": since_spec,
        "sources": chosen,
        "files_scanned": files_scanned,
        "files_failed": files_failed,
        "events_extracted": len(all_events),
        "candidates": cands,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Two-stage Trace-to-Tool pre-filter")
    parser.add_argument("--since", default="7d", help="Lookback window (e.g. 7d, 14d, 24h)")
    parser.add_argument("--sources", default="antigravity,codex,claude", help="Comma-separated trace sources")
    parser.add_argument("--top", type=int, default=5, help="Top candidates to emit")
    parser.add_argument("--exclude-conv", action="append", default=[], help="Conversation IDs/prefixes to skip")
    parser.add_argument("--format", choices=["markdown", "json"], default="markdown")
    parser.add_argument("--antigravity-root", help="Override Antigravity brain log directory")
    parser.add_argument("--codex-root", help="Override Codex sessions directory")
    parser.add_argument("--claude-root", help="Override Claude projects directory")
    args = parser.parse_args(argv)

    sources = [s.strip() for s in args.sources.split(",") if s.strip()]
    res = run_miner(
        since_spec=args.since,
        sources=sources,
        top_k=args.top,
        exclude_convs=set(args.exclude_conv),
        antigravity_root=Path(args.antigravity_root) if args.antigravity_root else None,
        codex_root=Path(args.codex_root) if args.codex_root else None,
        claude_root=Path(args.claude_root) if args.claude_root else None,
    )
    if args.format == "json":
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(format_markdown_report(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
