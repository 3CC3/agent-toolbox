#!/usr/bin/env python3
"""Core CLI engine for agent-toolbox: registry, domain detection, scoped dispatch,
telemetry, smoke-tested staging, ROI audit, and lifecycle governance.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any


DEFAULT_HOME_REL = os.path.join("Projects", "personal-toolbox")

DOMAIN_RULES: list[tuple[str, dict[str, Any]]] = [
    (
        "rf-eda",
        {
            "extensions": {".s1p", ".s2p", ".s3p", ".s4p", ".ads", ".scs", ".cir", ".sp", ".gds", ".dxf", ".snp"},
            "keywords": {"rf", "eda", "rfic", "ads", "smith", "touchstone", "sparam", "lna", "pa", "vco", "pll", "netlist", "layout", "em"},
        },
    ),
    (
        "rf-research",
        {
            "extensions": {".tex", ".bib"},
            "keywords": {"amplifier", "doherty", "paper", "arxiv", "research", "experiment", "thesis", "matlab"},
        },
    ),
    (
        "audio",
        {
            "extensions": {".wav", ".flac", ".mp3", ".ogg", ".aac", ".m4a", ".opus"},
            "keywords": {"audio", "music", "player", "dsp", "ffmpeg", "alsa", "pulseaudio", "pipewire", "pcm"},
        },
    ),
    (
        "web-app",
        {
            "markers": {"package.json", "tsconfig.json", "next.config.js", "next.config.mjs", "vite.config.ts"},
            "keywords": {"frontend", "react", "vue", "svelte", "nextjs", "web", "ui", "css"},
        },
    ),
    (
        "rust",
        {
            "markers": {"Cargo.toml"},
            "keywords": {"rust", "cargo", "crate"},
        },
    ),
    (
        "python",
        {
            "markers": {"pyproject.toml", "setup.py", "requirements.txt"},
            "keywords": {"python", "pytest", "fastapi", "pytorch", "numpy"},
        },
    ),
]


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso(ts: str | None) -> dt.datetime | None:
    """Parse an ISO-8601 timestamp safely."""
    if not ts:
        return None
    try:
        return dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def resolve_home(home_arg: str | None = None) -> Path:
    """Resolve personal toolbox home from CLI flag, env var, or default ~/Projects/personal-toolbox."""
    raw = home_arg or os.environ.get("AGENT_TOOLBOX_HOME")
    if raw:
        return Path(os.path.expanduser(raw)).resolve()
    return (Path.home() / DEFAULT_HOME_REL).resolve()


def tokenize(text: str) -> list[str]:
    """Tokenize English/code identifiers and CJK characters into lowercase search terms."""
    if not text:
        return []
    latin = re.findall(r"[a-z0-9][a-z0-9_+-]*", text.lower())
    cjk_seqs = re.findall(r"[\u4e00-\u9fff]+", text)
    cjk_tokens: list[str] = []
    for seq in cjk_seqs:
        cjk_tokens.extend(list(seq))
        if len(seq) >= 2:
            cjk_tokens.extend(seq[i : i + 2] for i in range(len(seq) - 1))
    split_parts: list[str] = []
    for tok in latin:
        split_parts.append(tok)
        if "-" in tok or "_" in tok:
            split_parts.extend(p for p in re.split(r"[-_]+", tok) if p)
    return split_parts + cjk_tokens


def load_json(path: Path, default: Any) -> Any:
    """Load JSON file or return default when missing or empty."""
    if not path.exists():
        return default
    raw = path.read_text(encoding="utf-8", errors="replace").strip()
    if not raw:
        return default
    return json.loads(raw)


def save_json(path: Path, data: Any) -> None:
    """Atomically write pretty-printed JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def default_registry() -> dict[str, Any]:
    """Return initial empty registry schema."""
    return {
        "version": 1,
        "updated_at": utc_now_iso(),
        "domains": {
            "core": {
                "description": "Cross-project universal engineering, review, and automation tools.",
                "created_at": utc_now_iso(),
                "auto_created": False,
            }
        },
        "projects": {},
        "tools": {},
    }


def ensure_initialized(home: Path) -> dict[str, Any]:
    """Ensure toolbox directory structure exists and return loaded registry."""
    if not (home / "registry.json").exists():
        init_toolbox(home)
    return load_json(home / "registry.json", default_registry())


def init_toolbox(home: Path) -> dict[str, Any]:
    """Initialize toolbox directory structure, starter files, and git repository."""
    for rel in (
        "tools/active",
        "tools/staging",
        "tools/archive",
        "telemetry",
        "proposals",
    ):
        (home / rel).mkdir(parents=True, exist_ok=True)

    reg_path = home / "registry.json"
    if not reg_path.exists():
        save_json(reg_path, default_registry())

    usage_path = home / "telemetry" / "usage.jsonl"
    if not usage_path.exists():
        usage_path.write_text("", encoding="utf-8")

    pending_path = home / "proposals" / "pending.json"
    if not pending_path.exists():
        save_json(pending_path, {"version": 1, "proposals": []})

    gitignore = home / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text("*.tmp\n__pycache__/\n*.pyc\n.DS_Store\n", encoding="utf-8")

    if not (home / ".git").exists():
        subprocess.run(
            ["git", "init"],
            cwd=str(home),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )

    return load_json(reg_path, default_registry())


def parse_frontmatter(md_text: str) -> dict[str, str]:
    """Extract simple YAML frontmatter key/values (handles folded >- or | scalars)."""
    lines = md_text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}

    result: dict[str, str] = {}
    current_key: str | None = None
    block_lines: list[str] = []

    def flush() -> None:
        nonlocal current_key, block_lines
        if current_key is not None:
            result[current_key] = " ".join(s.strip() for s in block_lines if s.strip()).strip()
        current_key = None
        block_lines = []

    for line in lines[1:end_idx]:
        if not line.strip():
            continue
        if not line.startswith((" ", "\t")) and ":" in line:
            flush()
            k, v = line.split(":", 1)
            key = k.strip()
            val = v.strip()
            if val in (">-", ">", "|-", "|"):
                current_key = key
                block_lines = []
            else:
                result[key] = val.strip("\"'")
        elif current_key is not None:
            block_lines.append(line.strip())
    flush()
    return result


def infer_domain_for_skill(skill_id: str, description: str) -> str:
    """Assign a sensible domain for referenced global skills."""
    text = f"{skill_id} {description}".lower()
    if any(k in text for k in ("rfic", "eda", "analog ic", "touchstone", "rf-paper")):
        return "rf-research" if "paper" in text else "rf-eda"
    if any(k in text for k in ("audio", "music")):
        return "audio"
    return "core"


def scan_local_tools(home: Path) -> dict[str, dict[str, Any]]:
    """Scan tools/{active,staging,archive}/*/*/tool.json into a dict keyed by tool id."""
    found: dict[str, dict[str, Any]] = {}
    for stage in ("active", "staging", "archive"):
        stage_dir = home / "tools" / stage
        if not stage_dir.exists():
            continue
        for domain_dir in sorted(stage_dir.iterdir()):
            if not domain_dir.is_dir():
                continue
            for tool_dir in sorted(domain_dir.iterdir()):
                meta_path = tool_dir / "tool.json"
                if not tool_dir.is_dir() or not meta_path.exists():
                    continue
                try:
                    meta = load_json(meta_path, {})
                except json.JSONDecodeError:
                    continue
                tid = meta.get("id") or tool_dir.name
                meta["id"] = tid
                meta["stage"] = stage
                meta["domain"] = meta.get("domain") or domain_dir.name
                meta["path"] = str(tool_dir)
                found[tid] = meta
    return found


def scan_global_skills() -> dict[str, dict[str, Any]]:
    """Discover global skills under ~/.gemini/config/skills, ~/.claude/skills, and ~/.codex/skills."""
    skill_roots = [
        Path.home() / ".gemini" / "config" / "skills",
        Path.home() / ".claude" / "skills",
        Path.home() / ".codex" / "skills",
    ]
    refs: dict[str, dict[str, Any]] = {}
    for skills_root in skill_roots:
        if not skills_root.exists():
            continue
        for entry in sorted(skills_root.iterdir()):
            if entry.name == "agent-toolbox":
                continue
            skill_md = entry / "SKILL.md"
            if not skill_md.exists():
                continue
            try:
                fm = parse_frontmatter(skill_md.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            name = fm.get("name") or entry.name
            desc = fm.get("description") or f"Global skill {name}"
            tid = f"skill:{name}"
            if tid in refs:
                continue
            refs[tid] = {
                "id": tid,
                "name": name,
                "kind": "skill_ref",
                "stage": "active",
                "domain": infer_domain_for_skill(name, desc),
                "summary": desc,
                "permissions": "managed-by-host",
                "invocation": f"Read and follow {skill_md}",
                "path": str(skill_md),
                "tags": tokenize(f"{name} {desc}")[:16],
            }
    return refs


def scan_mcp_tools() -> dict[str, dict[str, Any]]:
    """Discover MCP tools from ~/.gemini/antigravity/mcp and ~/.gemini/config/mcp_config.json."""
    refs: dict[str, dict[str, Any]] = {}

    mcp_dir = Path.home() / ".gemini" / "antigravity" / "mcp"
    if mcp_dir.exists():
        for server_dir in sorted(mcp_dir.iterdir()):
            if not server_dir.is_dir():
                continue
            for schema_file in sorted(server_dir.glob("*.json")):
                try:
                    data = load_json(schema_file, {})
                except (json.JSONDecodeError, OSError):
                    continue
                if not isinstance(data, dict) or not data.get("name"):
                    continue
                tname = data["name"]
                desc = data.get("description") or f"MCP tool {tname} on {server_dir.name}"
                tid = f"mcp:{server_dir.name}/{tname}"
                refs[tid] = {
                    "id": tid,
                    "name": f"{server_dir.name}.{tname}",
                    "kind": "mcp_ref",
                    "stage": "active",
                    "domain": "core",
                    "summary": desc,
                    "permissions": "mcp-external",
                    "invocation": f"call_mcp_tool(ServerName='{server_dir.name}', ToolName='{tname}')",
                    "path": str(schema_file),
                    "tags": tokenize(f"{server_dir.name} {tname} {desc}")[:16],
                }

    cfg_file = Path.home() / ".gemini" / "config" / "mcp_config.json"
    if cfg_file.exists():
        try:
            cfg = load_json(cfg_file, {})
        except (json.JSONDecodeError, OSError):
            cfg = {}
        servers = cfg.get("mcpServers") if isinstance(cfg, dict) else None
        if isinstance(servers, dict):
            for srv_name, srv_cfg in servers.items():
                tid = f"mcp-server:{srv_name}"
                if any(k.startswith(f"mcp:{srv_name}/") for k in refs):
                    continue
                cmd = srv_cfg.get("command", "") if isinstance(srv_cfg, dict) else ""
                refs[tid] = {
                    "id": tid,
                    "name": srv_name,
                    "kind": "mcp_ref",
                    "stage": "active",
                    "domain": "core",
                    "summary": f"Configured MCP server '{srv_name}' ({cmd})".strip(),
                    "permissions": "mcp-external",
                    "invocation": f"Inspect MCP server '{srv_name}' in {cfg_file}",
                    "path": str(cfg_file),
                    "tags": tokenize(f"mcp {srv_name} {cmd}")[:12],
                }

    return refs


def default_stats() -> dict[str, Any]:
    """Return baseline ROI & telemetry statistics for a tool."""
    return {
        "uses": 0,
        "successes": 0,
        "failures": 0,
        "tokens_saved": 0,
        "est_tokens_saved_per_use": 0,
        "retries_avoided": 0,
        "extra_turns_wasted": 0,
        "smoke_test_passed": None,
        "smoke_test_count": 0,
        "last_used_at": None,
        "created_at": utc_now_iso(),
    }


def sync_registry(home: Path) -> dict[str, Any]:
    """Synchronize local scripts, global skill refs, and MCP refs into registry.json."""
    reg = ensure_initialized(home)
    tools = reg.setdefault("tools", {})
    domains = reg.setdefault("domains", {})

    discovered: dict[str, dict[str, Any]] = {}
    discovered.update(scan_local_tools(home))
    discovered.update(scan_global_skills())
    discovered.update(scan_mcp_tools())

    for tid, meta in discovered.items():
        existing = tools.get(tid, {})
        stats = default_stats()
        stats.update(existing.get("stats", {}))
        for k in ("est_tokens_saved_per_use", "retries_avoided", "smoke_test_passed", "smoke_test_count"):
            if meta.get(k) is not None and not existing.get("stats", {}).get(k):
                stats[k] = meta[k]

        domain = existing.get("domain") if meta.get("kind") in ("skill_ref", "mcp_ref") and existing else meta.get("domain", "core")
        if domain not in domains:
            domains[domain] = {
                "description": f"Auto-registered domain for {domain}",
                "created_at": utc_now_iso(),
                "auto_created": True,
            }

        merged = {
            "id": tid,
            "name": meta.get("name", tid),
            "kind": meta.get("kind", "script"),
            "stage": meta.get("stage", "active"),
            "domain": domain,
            "summary": meta.get("summary", ""),
            "permissions": meta.get("permissions", "read-only"),
            "invocation": meta.get("invocation", ""),
            "entrypoint": meta.get("entrypoint", ""),
            "path": meta.get("path", ""),
            "smoke_test": meta.get("smoke_test", ""),
            "origin": meta.get("origin", existing.get("origin", "")),
            "tags": meta.get("tags", existing.get("tags", [])),
            "stats": stats,
        }
        tools[tid] = merged

    # Prune references that no longer exist on disk
    stale_ids = [tid for tid in tools if tid not in discovered]
    for tid in stale_ids:
        del tools[tid]

    reg["updated_at"] = utc_now_iso()
    save_json(home / "registry.json", reg)
    return reg


def detect_project_domains(home: Path, project_dir: Path) -> dict[str, Any]:
    """Detect or auto-create project knowledge domain(s) from directory contents."""
    reg = ensure_initialized(home)
    proj_key = str(project_dir.resolve())
    projects = reg.setdefault("projects", {})
    domains = reg.setdefault("domains", {})

    exts: Counter[str] = Counter()
    markers: set[str] = set()
    sample_names: list[str] = [project_dir.name.lower()]
    if project_dir.exists():
        count = 0
        for root, dirs, files in os.walk(project_dir):
            dirs[:] = [d for d in dirs if d not in {".git", "node_modules", "__pycache__", ".venv", "venv", "target", "dist", "build"}]
            for fn in files:
                markers.add(fn)
                ext = Path(fn).suffix.lower()
                if ext:
                    exts[ext] += 1
                if count < 80:
                    sample_names.append(fn.lower())
                count += 1
            if count >= 400:
                break

    combined_text = " ".join(sample_names)
    for cand_pkg in ("package.json", "pyproject.toml"):
        pkg_path = project_dir / cand_pkg
        if pkg_path.exists():
            try:
                combined_text += " " + pkg_path.read_text(encoding="utf-8", errors="replace")[:4000].lower()
            except OSError:
                pass

    scores: Counter[str] = Counter()
    for dom, rule in DOMAIN_RULES:
        for ext in rule.get("extensions", ()):
            if exts[ext] > 0:
                scores[dom] += min(exts[ext], 10) * 3
        for m in rule.get("markers", ()):
            if m in markers:
                scores[dom] += 8
        for kw in rule.get("keywords", ()):
            if re.search(rf"\b{re.escape(kw)}\b", combined_text):
                scores[dom] += 4

    if scores:
        chosen = [dom for dom, _ in scores.most_common(2) if scores[dom] >= 4]
    else:
        slug = re.sub(r"[^a-z0-9]+", "-", project_dir.name.lower()).strip("-") or "general"
        chosen = [slug]

    active_domains = ["core"]
    for dom in chosen:
        if dom not in active_domains:
            active_domains.append(dom)
        if dom not in domains:
            domains[dom] = {
                "description": f"Auto-detected domain from project {project_dir.name}",
                "created_at": utc_now_iso(),
                "auto_created": True,
            }

    projects[proj_key] = {
        "domains": active_domains,
        "detected_at": utc_now_iso(),
    }
    reg["updated_at"] = utc_now_iso()
    save_json(home / "registry.json", reg)

    return {
        "project": proj_key,
        "active_domains": active_domains,
        "scores": dict(scores),
    }


def query_tools(
    home: Path,
    task: str,
    project: str | None = None,
    explicit_domains: list[str] | None = None,
    top_k: int = 5,
    include_staging: bool = False,
) -> dict[str, Any]:
    """Scope tools to core + active project domains and rank Top-K using BM25-style lexical + reliability score."""
    reg = ensure_initialized(home)
    if not reg.get("tools"):
        reg = sync_registry(home)

    allowed_domains = {"core"}
    if explicit_domains:
        allowed_domains.update(explicit_domains)
    elif project:
        proj_path = Path(project).resolve()
        cached = reg.get("projects", {}).get(str(proj_path))
        if cached and cached.get("domains"):
            allowed_domains.update(cached["domains"])
        else:
            det = detect_project_domains(home, proj_path)
            allowed_domains.update(det["active_domains"])
            reg = load_json(home / "registry.json", reg)

    allowed_stages = {"active"}
    if include_staging:
        allowed_stages.add("staging")

    candidates = [
        t
        for t in reg.get("tools", {}).values()
        if t.get("stage") in allowed_stages and t.get("domain", "core") in allowed_domains
    ]

    q_tokens = tokenize(task)
    if not candidates or not q_tokens:
        return {
            "active_domains": sorted(allowed_domains),
            "matches": candidates[:top_k],
        }

    docs: list[list[str]] = []
    df: Counter[str] = Counter()
    for t in candidates:
        doc_text = " ".join(
            [
                t.get("id", ""),
                t.get("name", ""),
                t.get("domain", ""),
                t.get("summary", ""),
                " ".join(t.get("tags", [])),
            ]
        )
        toks = tokenize(doc_text)
        docs.append(toks)
        for u in set(toks):
            df[u] += 1

    avgdl = sum(len(d) for d in docs) / max(len(docs), 1)
    n_docs = len(docs)
    k1 = 1.2
    b = 0.75

    scored: list[tuple[float, dict[str, Any]]] = []
    for t, doc in zip(candidates, docs):
        tf = Counter(doc)
        dl = max(len(doc), 1)
        bm25 = 0.0
        for qt in q_tokens:
            if tf[qt] == 0:
                continue
            idf = math.log(1 + (n_docs - df[qt] + 0.5) / (df[qt] + 0.5))
            num = tf[qt] * (k1 + 1)
            den = tf[qt] + k1 * (1 - b + b * (dl / avgdl))
            bm25 += idf * (num / den)

        # Boost non-core domain match slightly when query mentions domain concepts
        if t.get("domain") != "core" and bm25 > 0:
            bm25 *= 1.15

        stats = t.get("stats", {})
        uses = stats.get("uses", 0)
        failures = stats.get("failures", 0)
        reliability = 1.0
        if uses > 0:
            pass_rate = stats.get("successes", 0) / uses
            reliability = 0.7 + 0.4 * pass_rate
            if failures >= 3 and pass_rate < 0.5:
                reliability *= 0.6

        final_score = bm25 * reliability
        if final_score > 0:
            item = dict(t)
            item["_score"] = round(final_score, 4)
            scored.append((final_score, item))

    scored.sort(key=lambda pair: -pair[0])
    return {
        "active_domains": sorted(allowed_domains),
        "matches": [item for _, item in scored[:top_k]],
    }


def format_brief(result: dict[str, Any]) -> str:
    """Format scoped query matches into a concise Markdown block for Worker Briefs."""
    lines = [
        f"## Assigned Toolbox Slice (domains: {', '.join(result['active_domains'])})",
        "",
    ]
    matches = result.get("matches", [])
    if not matches:
        lines.append("- No specialized tools matched; proceed with standard tools.")
    else:
        for t in matches:
            stats = t.get("stats", {})
            uses = stats.get("uses", 0)
            rate_str = f", pass {stats.get('successes', 0)}/{uses}" if uses else ""
            lines.append(
                f"- **`{t['id']}`** ({t.get('kind', 'script')} | {t.get('permissions', 'read-only')}{rate_str}): "
                f"{t.get('summary', '').strip()}"
            )
            lines.append(f"  - Invoke: `{t.get('invocation') or t.get('path')}`")
    lines.append("")
    lines.append("> Rule: Use the assigned tools above first instead of rewriting equivalent logic. If a critical tool is missing mid-task, request a refill from the Coordinator.")
    return "\n".join(lines)


def run_smoke_test(tool_dir: Path, smoke_cmd: str) -> tuple[bool, str]:
    """Run a smoke test inside an isolated temporary directory with PYTHONPATH/TOOL_DIR set."""
    with tempfile.TemporaryDirectory(prefix="tb-smoke-") as tmpdir:
        env = os.environ.copy()
        env["TOOL_DIR"] = str(tool_dir)
        env["TOOL_ENTRYPOINT"] = str(next((p for p in tool_dir.iterdir() if p.name != "tool.json"), tool_dir))
        try:
            proc = subprocess.run(
                smoke_cmd,
                shell=True,
                cwd=tmpdir,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
        except subprocess.TimeoutExpired:
            return False, "Smoke test timed out after 30s"
        output = (proc.stdout + "\n" + proc.stderr).strip()
        return proc.returncode == 0, output[:500]


def stage_tool(
    home: Path,
    tool_id: str,
    name: str,
    domain: str,
    summary: str,
    file_path: Path,
    permissions: str = "read-only",
    smoke_test: str | None = None,
    origin: str = "",
    est_tokens_saved: int = 0,
    occurrences: int = 1,
    retries_avoided: int = 0,
    allow_failing: bool = False,
) -> dict[str, Any]:
    """Copy a script into tools/staging/<domain>/<id>/, run optional smoke test, and register if passing."""
    ensure_initialized(home)
    if not file_path.exists():
        raise FileNotFoundError(f"Source file not found: {file_path}")

    dest_dir = home / "tools" / "staging" / domain / tool_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_file = dest_dir / file_path.name
    shutil.copy2(file_path, dest_file)
    if dest_file.suffix in {".py", ".sh"}:
        os.chmod(dest_file, 0o755)

    runner = "python3 " if dest_file.suffix == ".py" else ("bash " if dest_file.suffix == ".sh" else "")
    invocation = f"python3 {Path(__file__).resolve()} run {tool_id} --"

    smoke_passed: bool | None = None
    smoke_output = ""
    if smoke_test:
        smoke_passed, smoke_output = run_smoke_test(dest_dir, smoke_test)

    meta = {
        "id": tool_id,
        "name": name,
        "kind": "script",
        "domain": domain,
        "summary": summary,
        "permissions": permissions,
        "entrypoint": dest_file.name,
        "direct_exec": f"{runner}{dest_file}".strip(),
        "invocation": invocation,
        "smoke_test": smoke_test or "",
        "smoke_test_passed": smoke_passed,
        "smoke_test_count": 1 if smoke_passed else 0,
        "smoke_test_output": smoke_output,
        "origin": origin,
        "est_tokens_saved_per_use": est_tokens_saved,
        "occurrences": occurrences,
        "retries_avoided": retries_avoided,
        "tags": tokenize(f"{tool_id} {name} {domain} {summary}")[:20],
        "staged": True,
    }
    if smoke_test and smoke_passed is False and not allow_failing:
        shutil.rmtree(dest_dir, ignore_errors=True)
        try:
            if dest_dir.parent.exists() and not any(dest_dir.parent.iterdir()):
                dest_dir.parent.rmdir()
        except OSError:
            pass
        meta["staged"] = False
        return meta

    save_json(dest_dir / "tool.json", meta)
    sync_registry(home)
    return meta


def append_telemetry(
    home: Path,
    tool_id: str,
    ok: bool,
    project: str | None = None,
    est_tokens_saved: int = 0,
    extra_turns: int = 0,
    duration_ms: int = 0,
    note: str = "",
) -> dict[str, Any]:
    """Append a telemetry event to telemetry/usage.jsonl and update registry stats."""
    reg = ensure_initialized(home)
    tools = reg.setdefault("tools", {})
    if tool_id not in tools:
        raise KeyError(f"Unknown tool id: {tool_id}")

    tool = tools[tool_id]
    stats = tool.setdefault("stats", default_stats())
    now = utc_now_iso()

    saved = est_tokens_saved if est_tokens_saved > 0 else (stats.get("est_tokens_saved_per_use", 0) if ok else 0)
    stats["uses"] = stats.get("uses", 0) + 1
    if ok:
        stats["successes"] = stats.get("successes", 0) + 1
        stats["tokens_saved"] = stats.get("tokens_saved", 0) + saved
    else:
        stats["failures"] = stats.get("failures", 0) + 1
        stats["extra_turns_wasted"] = stats.get("extra_turns_wasted", 0) + max(extra_turns, 1)
    stats["last_used_at"] = now

    event = {
        "ts": now,
        "tool_id": tool_id,
        "ok": ok,
        "project": str(Path(project).resolve()) if project else "",
        "tokens_saved": saved if ok else 0,
        "extra_turns_wasted": 0 if ok else max(extra_turns, 0),
        "duration_ms": duration_ms,
        "note": note,
    }
    usage_path = home / "telemetry" / "usage.jsonl"
    with usage_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")

    reg["updated_at"] = now
    save_json(home / "registry.json", reg)
    return event


def run_registered_tool(
    home: Path,
    tool_id: str,
    args: list[str],
    project: str | None = None,
    est_tokens_saved: int = 0,
) -> int:
    """Execute a local registered script tool, stream output, and record telemetry."""
    reg = ensure_initialized(home)
    tool = reg.get("tools", {}).get(tool_id)
    if not tool:
        print(f"Error: tool '{tool_id}' not found in registry.", file=sys.stderr)
        return 2

    tool_dir = Path(tool.get("path", ""))
    entry = tool.get("entrypoint")
    if not tool_dir.exists() or not entry:
        print(f"Error: tool '{tool_id}' has no executable entrypoint ({tool.get('invocation')}).", file=sys.stderr)
        return 2

    script_path = tool_dir / entry
    if script_path.suffix == ".py":
        cmd = [sys.executable, str(script_path), *args]
    elif script_path.suffix == ".sh":
        cmd = ["bash", str(script_path), *args]
    else:
        cmd = [str(script_path), *args]

    start = dt.datetime.now(dt.timezone.utc)
    proc = subprocess.run(cmd, check=False)
    elapsed_ms = int((dt.datetime.now(dt.timezone.utc) - start).total_seconds() * 1000)

    append_telemetry(
        home,
        tool_id=tool_id,
        ok=(proc.returncode == 0),
        project=project,
        est_tokens_saved=est_tokens_saved,
        extra_turns=1 if proc.returncode != 0 else 0,
        duration_ms=elapsed_ms,
        note=f"exit={proc.returncode}",
    )
    return proc.returncode


def format_tokens_zh(n: int) -> str:
    """Human-readable token counter in Chinese (e.g. 42,000 -> 4.2 万)."""
    if n >= 10000:
        return f"{n / 10000:.1f} 万"
    if n >= 1000:
        return f"{n / 1000:.1f}k"
    return str(n)


def format_tokens_en(n: int) -> str:
    """Human-readable token counter in English (e.g. 42,000 -> 42.0k)."""
    if n >= 1000:
        return f"{n / 1000:.1f}k"
    return str(n)


def build_proposal_summary_zh(action: str, tool: dict[str, Any], roi: dict[str, Any], stale_days: int) -> str:
    """Generate a plain-language Chinese recommendation backed by concrete usage metrics."""
    tid = tool["id"]
    domain = tool.get("domain", "core")
    uses = roi["uses"]
    succ = roi["successes"]
    fail = roi["failures"]
    saved = roi["tokens_saved"]
    smoke_cnt = roi["smoke_tests_passed"]
    retries = roi["retries_avoided"]

    if action == "promote":
        parts = []
        if saved > 0:
            parts.append(f"累计节省约 {format_tokens_zh(saved)} Token")
        if uses > 0:
            parts.append(f"运行 {uses} 次成功 {succ} 次")
        if retries > 0:
            parts.append(f"避开 {retries} 次重复试错")
        if smoke_cnt > 0:
            parts.append("沙盒自检通过")
        evidence = "，".join(parts) if parts else "已在候补区通过验证"
        return (
            f"【建议保留】`{tid}`（归入 `{domain}`）：{tool.get('summary', '').strip()}。"
            f"数据：{evidence}。建议转正，以后无需让 Agent 现场重写。"
        )
    if action == "archive":
        days = roi.get("days_unused", stale_days)
        return (
            f"【建议归档】`{tid}`（移出 `{domain}` 默认索引）：已 {days} 天未使用"
            f"（历史使用 {uses} 次，节省约 {format_tokens_zh(saved)} Token）。"
            f"移入归档区后不再占用上下文，源码保留且随时可恢复。"
        )
    avg_turns = roi["avg_extra_turns_wasted"]
    return (
        f"【建议删除/重写】`{tid}`（当前在 `{domain}`）：最近 {uses} 次调用失败 {fail} 次"
        f"（成功率 {roi['pass_rate']}%），平均每次失败多耗费 {avg_turns} 轮重试，建议清理或重写。"
    )


def build_proposal_summary_en(action: str, tool: dict[str, Any], roi: dict[str, Any], stale_days: int) -> str:
    """Generate a plain-language English recommendation backed by concrete usage metrics."""
    tid = tool["id"]
    domain = tool.get("domain", "core")
    uses = roi["uses"]
    succ = roi["successes"]
    fail = roi["failures"]
    saved = roi["tokens_saved"]
    smoke_cnt = roi["smoke_tests_passed"]
    retries = roi["retries_avoided"]

    if action == "promote":
        parts = []
        if saved > 0:
            parts.append(f"saved ~{format_tokens_en(saved)} tokens")
        if uses > 0:
            parts.append(f"passed {succ}/{uses} runs")
        if retries > 0:
            parts.append(f"avoided {retries} retry loops")
        if smoke_cnt > 0:
            parts.append("smoke test PASS")
        evidence = ", ".join(parts) if parts else "verified in staging"
        return (
            f"[Keep] `{tid}` (domain: `{domain}`): {tool.get('summary', '').strip()}. "
            f"Metrics: {evidence}."
        )
    if action == "archive":
        days = roi.get("days_unused", stale_days)
        return (
            f"[Archive] `{tid}` (remove from `{domain}` default index): unused for {days} days "
            f"({uses} prior runs, ~{format_tokens_en(saved)} tokens saved). "
            f"Code stays on disk; restore anytime with `tb.py unarchive`."
        )
    avg_turns = roi["avg_extra_turns_wasted"]
    return (
        f"[Delete/Rewrite] `{tid}` (domain: `{domain}`): failed {fail}/{uses} recent runs "
        f"({roi['pass_rate']}% pass rate, avg {avg_turns} wasted retry turns per failure)."
    )


def audit_toolbox(
    home: Path,
    stale_days: int = 60,
    min_stage_uses: int = 2,
    fail_rate_threshold: float = 0.5,
) -> list[dict[str, Any]]:
    """Evaluate active & staging tools for promote / archive / delete proposals with ROI bills."""
    reg = sync_registry(home)
    pending_path = home / "proposals" / "pending.json"
    pending_data = load_json(pending_path, {"version": 1, "proposals": []})
    existing_by_key: dict[str, dict[str, Any]] = {
        f"{p['action']}:{p['tool_id']}": p for p in pending_data.get("proposals", [])
    }

    now = dt.datetime.now(dt.timezone.utc)
    new_proposals: list[dict[str, Any]] = []

    for tid, tool in reg.get("tools", {}).items():
        if tool.get("kind") in ("skill_ref", "mcp_ref"):
            # Only audit local executable tools for filesystem promote/archive/delete
            continue
        stage = tool.get("stage")
        stats = tool.get("stats", {})
        uses = stats.get("uses", 0)
        succ = stats.get("successes", 0)
        fail = stats.get("failures", 0)
        saved = stats.get("tokens_saved", 0)
        extra_turns = stats.get("extra_turns_wasted", 0)
        smoke_passed = stats.get("smoke_test_passed")
        smoke_cnt = stats.get("smoke_test_count", 0)
        retries_avoided = stats.get("retries_avoided", 0)
        pass_rate = round((succ / uses) * 100, 1) if uses > 0 else (100.0 if smoke_passed else 0.0)
        avg_turns = round(extra_turns / fail, 1) if fail > 0 else 0.0

        last_dt = parse_iso(stats.get("last_used_at")) or parse_iso(stats.get("created_at")) or now
        days_unused = max(0, (now - last_dt).days)

        action: str | None = None
        if uses >= 3 and (fail / uses) >= fail_rate_threshold:
            action = "delete"
        elif stage == "staging" and (
            (uses >= min_stage_uses and succ >= 1 and (fail / max(uses, 1)) < fail_rate_threshold)
            or (smoke_passed is True and retries_avoided >= 1)
            or (smoke_passed is True and saved >= 3000)
        ):
            action = "promote"
        elif stage == "active" and days_unused >= stale_days:
            action = "archive"

        if not action:
            continue

        key = f"{action}:{tid}"
        prev = existing_by_key.get(key)
        if prev:
            snooze_dt = parse_iso(prev.get("snoozed_until"))
            if prev.get("status") == "snoozed" and snooze_dt and snooze_dt > now:
                continue
            if prev.get("status") == "rejected":
                continue

        # Estimate projected savings if staged from miner before direct runs
        effective_saved = saved if saved > 0 else stats.get("est_tokens_saved_per_use", 0) * max(uses, 1)
        roi = {
            "uses": uses,
            "successes": succ,
            "failures": fail,
            "pass_rate": pass_rate,
            "tokens_saved": effective_saved,
            "smoke_tests_passed": smoke_cnt,
            "retries_avoided": retries_avoided,
            "avg_extra_turns_wasted": avg_turns,
            "days_unused": days_unused,
        }
        pid = prev["id"] if prev else f"prop-{action}-{tid}"
        proposal = {
            "id": pid,
            "action": action,
            "tool_id": tid,
            "domain": tool.get("domain", "core"),
            "status": "pending",
            "created_at": prev.get("created_at", utc_now_iso()) if prev else utc_now_iso(),
            "updated_at": utc_now_iso(),
            "roi": roi,
            "summary_en": build_proposal_summary_en(action, tool, roi, stale_days),
            "summary_zh": build_proposal_summary_zh(action, tool, roi, stale_days),
        }
        existing_by_key[key] = proposal
        new_proposals.append(proposal)

    pending_data["proposals"] = list(existing_by_key.values())
    save_json(pending_path, pending_data)
    return [p for p in pending_data["proposals"] if p.get("status") == "pending"]


def resolve_lang(lang: str | None = None) -> str:
    """Resolve output language ('en' or 'zh') from flag or AGENT_TOOLBOX_LANG env var."""
    val = (lang or os.environ.get("AGENT_TOOLBOX_LANG") or "en").strip().lower()
    return "zh" if val.startswith("zh") else "en"


def format_inbox(home: Path, lang: str | None = None) -> str:
    """Format pending proposals into an end-of-task plain-language savings summary."""
    chosen = resolve_lang(lang)
    pending_data = load_json(home / "proposals" / "pending.json", {"proposals": []})
    pending = [p for p in pending_data.get("proposals", []) if p.get("status") == "pending"]
    if not pending:
        return "当前没有待审批的工具提案。" if chosen == "zh" else "No pending toolbox proposals."
    header = (
        "### 工具库待审批清单（回复：保留 / 归档 / 删除 / 暂缓）"
        if chosen == "zh"
        else "### Toolbox Proposals (reply: approve / reject / snooze)"
    )
    lines = [header, ""]
    key = "summary_zh" if chosen == "zh" else "summary_en"
    fallback = "summary_en" if chosen == "zh" else "summary_zh"
    for p in pending:
        text = p.get(key) or p.get(fallback) or ""
        lines.append(f"- **[{p['id']}]** {text}")
    return "\n".join(lines)


def move_tool_stage(home: Path, tool_id: str, target_stage: str) -> Path:
    """Move a local tool directory between staging, active, and archive."""
    reg = ensure_initialized(home)
    tool = reg.get("tools", {}).get(tool_id)
    if not tool:
        raise KeyError(f"Tool '{tool_id}' not found")
    src = Path(tool["path"])
    domain = tool.get("domain", "core")
    dst = home / "tools" / target_stage / domain / tool_id
    if src == dst:
        return dst
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        shutil.rmtree(dst)
    shutil.move(str(src), str(dst))
    # Clean empty domain dir
    try:
        if src.parent.exists() and not any(src.parent.iterdir()):
            src.parent.rmdir()
    except OSError:
        pass
    sync_registry(home)
    return dst


def git_auto_commit(home: Path, message: str) -> None:
    """Best-effort local git commit after lifecycle decisions."""
    if not (home / ".git").exists():
        return
    subprocess.run(["git", "add", "-A"], cwd=str(home), capture_output=True, check=False)
    subprocess.run(
        ["git", "-c", "user.name=agent-toolbox", "-c", "user.email=toolbox@local", "commit", "-m", message],
        cwd=str(home),
        capture_output=True,
        check=False,
    )


def decide_proposal(home: Path, proposal_id: str, action: str, snooze_days: int = 14) -> dict[str, Any]:
    """Apply user decision (approve / reject / snooze) to a pending proposal."""
    pending_path = home / "proposals" / "pending.json"
    pending_data = load_json(pending_path, {"version": 1, "proposals": []})
    target = None
    for p in pending_data.get("proposals", []):
        if p.get("id") == proposal_id:
            target = p
            break
    if not target:
        raise KeyError(f"Proposal '{proposal_id}' not found")

    tid = target["tool_id"]
    p_action = target["action"]

    if action == "approve":
        if p_action == "promote":
            move_tool_stage(home, tid, "active")
        elif p_action == "archive":
            move_tool_stage(home, tid, "archive")
        elif p_action == "delete":
            reg = ensure_initialized(home)
            tool = reg.get("tools", {}).get(tid)
            if tool and tool.get("path"):
                tpath = Path(tool["path"])
                if tpath.exists() and str(home) in str(tpath):
                    shutil.rmtree(tpath)
            sync_registry(home)
        target["status"] = "approved"
        target["decided_at"] = utc_now_iso()
        save_json(pending_path, pending_data)
        git_auto_commit(home, f"toolbox: approve {p_action} {tid}")
    elif action == "reject":
        target["status"] = "rejected"
        target["decided_at"] = utc_now_iso()
        save_json(pending_path, pending_data)
    elif action == "snooze":
        until = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=snooze_days)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        target["status"] = "snoozed"
        target["snoozed_until"] = until
        save_json(pending_path, pending_data)
    else:
        raise ValueError(f"Unsupported decision action: {action}")

    return target


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="agent-toolbox CLI engine")
    parser.add_argument("--home", help="Override AGENT_TOOLBOX_HOME")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Initialize personal toolbox repository")
    p_init.add_argument("--home", dest="init_home", help="Target toolbox directory")

    sub.add_parser("sync", help="Sync local scripts, global skills, and MCP refs into registry")

    p_det = sub.add_parser("detect", help="Detect or auto-create knowledge domains for a project")
    p_det.add_argument("project_dir", help="Project directory path")
    p_det.add_argument("--format", choices=["json", "text"], default="json")

    p_q = sub.add_parser("query", help="Retrieve Top-K scoped tools for a task")
    p_q.add_argument("--task", required=True, help="Task description")
    p_q.add_argument("--project", help="Project directory for automatic domain scoping")
    p_q.add_argument("--domain", action="append", help="Explicit domain(s) to include")
    p_q.add_argument("--top", type=int, default=5, help="Maximum tools to return")
    p_q.add_argument("--include-staging", action="store_true", help="Include staging tools")
    p_q.add_argument("--format", choices=["brief", "json"], default="brief")

    p_st = sub.add_parser("stage", help="Stage a candidate script with optional isolated smoke test")
    p_st.add_argument("--id", required=True)
    p_st.add_argument("--name", required=True)
    p_st.add_argument("--domain", required=True)
    p_st.add_argument("--summary", required=True)
    p_st.add_argument("--file", required=True)
    p_st.add_argument("--permissions", default="read-only", choices=["read-only", "no-network", "workspace-write"])
    p_st.add_argument("--smoke-test", default="")
    p_st.add_argument("--origin", default="")
    p_st.add_argument("--est-tokens-saved", type=int, default=0)
    p_st.add_argument("--occurrences", type=int, default=1)
    p_st.add_argument("--retries-avoided", type=int, default=0)
    p_st.add_argument("--allow-failing", action="store_true", help="Keep staged even if smoke test fails")

    p_run = sub.add_parser("run", help="Run a registered local tool and record telemetry")
    p_run.add_argument("tool_id")
    p_run.add_argument("--project", default="")
    p_run.add_argument("--est-tokens-saved", type=int, default=0)
    p_run.add_argument("tool_args", nargs=argparse.REMAINDER)

    p_log = sub.add_parser("log", help="Log external tool/skill/MCP usage telemetry")
    p_log.add_argument("tool_id")
    grp = p_log.add_mutually_exclusive_group(required=True)
    grp.add_argument("--ok", action="store_true")
    grp.add_argument("--fail", action="store_true")
    p_log.add_argument("--project", default="")
    p_log.add_argument("--est-tokens-saved", type=int, default=0)
    p_log.add_argument("--extra-turns", type=int, default=0)
    p_log.add_argument("--note", default="")

    p_aud = sub.add_parser("audit", help="Compute promote/archive/delete proposals with ROI bills")
    p_aud.add_argument("--stale-days", type=int, default=60)
    p_aud.add_argument("--min-stage-uses", type=int, default=2)
    p_aud.add_argument("--fail-rate", type=float, default=0.5)
    p_aud.add_argument("--format", choices=["json", "markdown"], default="json")
    p_aud.add_argument("--lang", choices=["en", "zh"], default=None, help="Output language for markdown")

    p_inb = sub.add_parser("inbox", help="Show pending approval proposals")
    p_inb.add_argument("--format", choices=["markdown", "json"], default="markdown")
    p_inb.add_argument("--lang", choices=["en", "zh"], default=None, help="Output language for markdown")

    p_dec = sub.add_parser("decide", help="Approve, reject, or snooze a proposal")
    p_dec.add_argument("proposal_id")
    p_dec.add_argument("--action", required=True, choices=["approve", "reject", "snooze"])
    p_dec.add_argument("--snooze-days", type=int, default=14)

    p_un = sub.add_parser("unarchive", help="Restore an archived tool back to active")
    p_un.add_argument("tool_id")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    home = resolve_home(getattr(args, "init_home", None) or args.home)

    if args.cmd == "init":
        reg = init_toolbox(home)
        print(json.dumps({"home": str(home), "domains": list(reg["domains"].keys()), "tools": len(reg["tools"])}, ensure_ascii=False))
        return 0

    if args.cmd == "sync":
        reg = sync_registry(home)
        print(json.dumps({"home": str(home), "domains": list(reg["domains"].keys()), "tools": len(reg["tools"])}, ensure_ascii=False))
        return 0

    if args.cmd == "detect":
        res = detect_project_domains(home, Path(args.project_dir))
        if args.format == "text":
            print(",".join(res["active_domains"]))
        else:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "query":
        res = query_tools(
            home,
            task=args.task,
            project=args.project,
            explicit_domains=args.domain,
            top_k=args.top,
            include_staging=args.include_staging,
        )
        if args.format == "json":
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(format_brief(res))
        return 0

    if args.cmd == "stage":
        meta = stage_tool(
            home,
            tool_id=args.id,
            name=args.name,
            domain=args.domain,
            summary=args.summary,
            file_path=Path(args.file),
            permissions=args.permissions,
            smoke_test=args.smoke_test or None,
            origin=args.origin,
            est_tokens_saved=args.est_tokens_saved,
            occurrences=args.occurrences,
            retries_avoided=args.retries_avoided,
            allow_failing=args.allow_failing,
        )
        print(json.dumps(meta, ensure_ascii=False, indent=2))
        if not meta.get("staged", True):
            print(f"Smoke test failed for '{args.id}': {meta.get('smoke_test_output', '')}", file=sys.stderr)
            return 1
        return 0

    if args.cmd == "run":
        t_args = list(args.tool_args)
        if t_args and t_args[0] == "--":
            t_args = t_args[1:]
        return run_registered_tool(
            home,
            tool_id=args.tool_id,
            args=t_args,
            project=args.project or None,
            est_tokens_saved=args.est_tokens_saved,
        )

    if args.cmd == "log":
        ev = append_telemetry(
            home,
            tool_id=args.tool_id,
            ok=args.ok,
            project=args.project or None,
            est_tokens_saved=args.est_tokens_saved,
            extra_turns=args.extra_turns,
            note=args.note,
        )
        print(json.dumps(ev, ensure_ascii=False))
        return 0

    if args.cmd == "audit":
        pending = audit_toolbox(
            home,
            stale_days=args.stale_days,
            min_stage_uses=args.min_stage_uses,
            fail_rate_threshold=args.fail_rate,
        )
        if args.format == "markdown":
            print(format_inbox(home, lang=args.lang))
        else:
            print(json.dumps(pending, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "inbox":
        if args.format == "json":
            pending_data = load_json(home / "proposals" / "pending.json", {"proposals": []})
            pending = [p for p in pending_data.get("proposals", []) if p.get("status") == "pending"]
            print(json.dumps(pending, ensure_ascii=False, indent=2))
        else:
            print(format_inbox(home, lang=args.lang))
        return 0

    if args.cmd == "decide":
        res = decide_proposal(home, args.proposal_id, args.action, snooze_days=args.snooze_days)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "unarchive":
        dst = move_tool_stage(home, args.tool_id, "active")
        git_auto_commit(home, f"toolbox: unarchive {args.tool_id}")
        print(json.dumps({"tool_id": args.tool_id, "stage": "active", "path": str(dst)}, ensure_ascii=False))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
