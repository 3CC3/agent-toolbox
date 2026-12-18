import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import miner  # noqa: E402
import tb  # noqa: E402


class TestToolboxEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "personal-toolbox"
        self.proj = Path(self.tmp.name) / "sample-rf-proj"
        self.proj.mkdir(parents=True, exist_ok=True)
        (self.proj / "amp.s2p").write_text("# Hz S RI R 50\n1e9 0.1 0.0 0.8 0.0 0.1 0.0 0.2 0.0\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_init_detect_stage_query_run_audit_decide_unarchive(self) -> None:
        reg = tb.init_toolbox(self.home)
        self.assertIn("core", reg["domains"])
        self.assertTrue((self.home / ".git").exists())

        det = tb.detect_project_domains(self.home, self.proj)
        self.assertIn("rf-eda", det["active_domains"])
        self.assertIn("core", det["active_domains"])

        # Create a working script and an unrelated audio script
        script_rf = Path(self.tmp.name) / "kfactor.py"
        script_rf.write_text("import sys\nprint('K=1.25')\n", encoding="utf-8")

        script_audio = Path(self.tmp.name) / "wav_meta.py"
        script_audio.write_text("print('48000Hz')\n", encoding="utf-8")

        meta_rf = tb.stage_tool(
            self.home,
            tool_id="s2p-kfactor-check",
            name="S2P K-Factor Check",
            domain="rf-eda",
            summary="Compute Rollett stability factor K from Touchstone s2p files",
            file_path=script_rf,
            permissions="read-only",
            smoke_test='python3 "$TOOL_ENTRYPOINT" | grep -q "K=1.25"',
            est_tokens_saved=4000,
            retries_avoided=2,
        )
        self.assertTrue(meta_rf["smoke_test_passed"])

        # Failing smoke test must reject staging and clean up directory
        bad_script = Path(self.tmp.name) / "bad.py"
        bad_script.write_text("import sys\nsys.exit(1)\n", encoding="utf-8")
        meta_rejected = tb.stage_tool(
            self.home,
            tool_id="rejected-helper",
            name="Rejected Helper",
            domain="rf-eda",
            summary="Rejected tool for testing strict smoke test gate",
            file_path=bad_script,
            smoke_test='python3 "$TOOL_ENTRYPOINT"',
        )
        self.assertFalse(meta_rejected["smoke_test_passed"])
        self.assertFalse(meta_rejected["staged"])
        self.assertFalse((self.home / "tools" / "staging" / "rf-eda" / "rejected-helper").exists())
        self.assertNotIn("rejected-helper", tb.load_json(self.home / "registry.json", {})["tools"])

        # Stage a runtime-flaky script (no smoke test) to exercise delete proposal after 3 failures
        tb.stage_tool(
            self.home,
            tool_id="broken-helper",
            name="Broken Helper",
            domain="rf-eda",
            summary="Broken tool for testing failure audit",
            file_path=bad_script,
        )

        tb.stage_tool(
            self.home,
            tool_id="wav-tagger",
            name="WAV Tagger",
            domain="audio",
            summary="Inspect WAV sample rate and headers",
            file_path=script_audio,
            smoke_test='python3 "$TOOL_ENTRYPOINT" | grep -q "48000Hz"',
        )

        # Query scoped to rf-eda project should not leak audio domain tools
        q_staging = tb.query_tools(
            self.home,
            task="compute stability factor from s2p touchstone",
            project=str(self.proj),
            include_staging=True,
        )
        ids_found = [m["id"] for m in q_staging["matches"]]
        self.assertIn("s2p-kfactor-check", ids_found)
        self.assertNotIn("wav-tagger", ids_found)

        # Run staged tool twice cleanly and run broken tool 3 times
        rc = tb.run_registered_tool(self.home, "s2p-kfactor-check", [], project=str(self.proj), est_tokens_saved=5000)
        self.assertEqual(rc, 0)
        rc2 = tb.run_registered_tool(self.home, "s2p-kfactor-check", [], project=str(self.proj), est_tokens_saved=5000)
        self.assertEqual(rc2, 0)

        for _ in range(3):
            self.assertEqual(tb.run_registered_tool(self.home, "broken-helper", []), 1)

        # Audit should emit promote for s2p-kfactor-check and delete for broken-helper
        pending = tb.audit_toolbox(self.home, min_stage_uses=2)
        actions = {p["tool_id"]: p for p in pending}
        self.assertEqual(actions["s2p-kfactor-check"]["action"], "promote")
        self.assertIn("【建议保留】", actions["s2p-kfactor-check"]["summary_zh"])
        self.assertIn("[Keep]", actions["s2p-kfactor-check"]["summary_en"])
        self.assertEqual(actions["broken-helper"]["action"], "delete")
        self.assertEqual(actions["broken-helper"]["roi"]["failures"], 3)

        # Verify bilingual inbox formatting
        inbox_en = tb.format_inbox(self.home, lang="en")
        inbox_zh = tb.format_inbox(self.home, lang="zh")
        self.assertIn("### Toolbox Proposals", inbox_en)
        self.assertIn("[Keep]", inbox_en)
        self.assertIn("### 工具库待审批清单", inbox_zh)
        self.assertIn("【建议保留】", inbox_zh)

        # Approve promote -> moves to active
        tb.decide_proposal(self.home, actions["s2p-kfactor-check"]["id"], "approve")
        self.assertTrue((self.home / "tools" / "active" / "rf-eda" / "s2p-kfactor-check" / "tool.json").exists())

        # Approve delete -> removes broken-helper
        tb.decide_proposal(self.home, actions["broken-helper"]["id"], "approve")
        self.assertFalse((self.home / "tools" / "staging" / "rf-eda" / "broken-helper").exists())

        # Simulate stale active tool (90 days unused) -> archive -> unarchive
        reg = tb.load_json(self.home / "registry.json", {})
        old_ts = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=90)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        reg["tools"]["s2p-kfactor-check"]["stats"]["last_used_at"] = old_ts
        tb.save_json(self.home / "registry.json", reg)

        pending2 = tb.audit_toolbox(self.home, stale_days=60)
        arch_prop = next(p for p in pending2 if p["tool_id"] == "s2p-kfactor-check" and p["action"] == "archive")
        tb.decide_proposal(self.home, arch_prop["id"], "approve")
        self.assertTrue((self.home / "tools" / "archive" / "rf-eda" / "s2p-kfactor-check" / "tool.json").exists())

        # Archived tool must be excluded from query
        q_after_arch = tb.query_tools(self.home, task="stability factor s2p", project=str(self.proj))
        self.assertNotIn("s2p-kfactor-check", [m["id"] for m in q_after_arch["matches"]])

        # Unarchive restores it
        tb.move_tool_stage(self.home, "s2p-kfactor-check", "active")
        q_restored = tb.query_tools(self.home, task="stability factor s2p", project=str(self.proj))
        self.assertIn("s2p-kfactor-check", [m["id"] for m in q_restored["matches"]])


class TestTraceMiner(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.now_iso = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_antigravity_codex_claude_mining_and_redaction(self) -> None:
        # 1. Synthetic Antigravity transcript with retry_pitfall + secret
        ag_dir = self.root / "ag" / "conv-111" / ".system_generated" / "logs"
        ag_dir.mkdir(parents=True)
        ag_lines = [
            {
                "step_index": 0,
                "type": "PLANNER_RESPONSE",
                "created_at": self.now_iso,
                "input_tokens": 6000,
                "cache_read_tokens": 1000,
                "output_tokens": 400,
                "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python3 parse_s2p.py --token=sk-1234567890abcdef123456"}}
                ],
            },
            {"step_index": 1, "type": "GENERIC", "content": "Created At: 2026-12-18\nCommand exited with code 1.\nValueError: bad delimiter"},
            {
                "step_index": 2,
                "type": "PLANNER_RESPONSE",
                "created_at": self.now_iso,
                "input_tokens": 7000,
                "cache_read_tokens": 1000,
                "output_tokens": 500,
                "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python3 parse_s2p.py --mode legacy"}}
                ],
            },
            {"step_index": 3, "type": "GENERIC", "content": "Command exited with code 2.\nFileNotFoundError"},
            {
                "step_index": 4,
                "type": "PLANNER_RESPONSE",
                "created_at": self.now_iso,
                "input_tokens": 5000,
                "cache_read_tokens": 1000,
                "output_tokens": 300,
                "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python3 parse_s2p.py --format touchstone"}}
                ],
            },
            {"step_index": 5, "type": "GENERIC", "content": "Command exited with code 0.\nOK"},
        ]
        (ag_dir / "transcript.jsonl").write_text("\n".join(json.dumps(x) for x in ag_lines) + "\n", encoding="utf-8")

        # 2. Synthetic Codex sessions showing repeated_pattern across 2 sessions
        cx_dir = self.root / "codex" / "2026" / "12" / "18"
        cx_dir.mkdir(parents=True)
        for idx in (1, 2):
            cx_lines = [
                {"type": "session_meta", "payload": {"session_id": f"sess-{idx}", "cwd": "/tmp/rf-eda-proj", "timestamp": self.now_iso}},
                {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec", "call_id": f"c{idx}", "input": f"python3 -c 'import skrf; print({idx})'"}},
                {"type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": f"c{idx}", "output": "Wall time 1.0 seconds\nOutput:\n1\n"}},
                {"type": "token_usage_record", "payload": {"usage": {"input_tokens": 10000, "cached_input_tokens": 6000, "output_tokens": 300}}},
            ]
            (cx_dir / f"rollout-{idx}.jsonl").write_text("\n".join(json.dumps(x) for x in cx_lines) + "\n", encoding="utf-8")

        # 3. Synthetic Claude Code session with mechanical_batch (8 reads, 35k tokens)
        cl_dir = self.root / "claude" / "projA"
        cl_dir.mkdir(parents=True)
        cl_lines = []
        for i in range(8):
            cl_lines.append({
                "cwd": "/tmp/audio-proj",
                "message": {
                    "usage": {"input_tokens": 4500, "output_tokens": 100},
                    "content": [{"type": "tool_use", "id": f"u{i}", "name": "Read", "input": {"file_path": f"/tmp/audio-proj/f{i}.wav"}}],
                },
            })
        (cl_dir / "session.jsonl").write_text("\n".join(json.dumps(x) for x in cl_lines) + "\n", encoding="utf-8")

        res = miner.run_miner(
            since_spec="7d",
            sources=["antigravity", "codex", "claude"],
            top_k=10,
            antigravity_root=self.root / "ag",
            codex_root=self.root / "codex",
            claude_root=self.root / "claude",
        )
        self.assertEqual(res["files_scanned"], 4)
        types = {c["signal_type"] for c in res["candidates"]}
        self.assertIn("retry_pitfall", types)
        self.assertIn("repeated_pattern", types)
        self.assertIn("mechanical_batch", types)

        # Ensure secrets are scrubbed in report
        md = miner.format_markdown_report(res)
        self.assertNotIn("sk-1234567890abcdef123456", md)
        self.assertIn("[REDACTED]", md)

        # Verify multi-language domain inference in miner
        self.assertEqual(miner.infer_domain_from_context("python3 -c 'import json'", ["/workspace/data-pipeline"]), "python")
        self.assertEqual(miner.infer_domain_from_context("npm run build", ["/workspace/web/package.json"]), "web-app")
        self.assertEqual(miner.infer_domain_from_context("cargo test", ["/workspace/crate"]), "rust")
        self.assertEqual(miner.infer_domain_from_context("docker compose build --no-cache api", ["/workspace/api"]), "core")


if __name__ == "__main__":
    unittest.main()
