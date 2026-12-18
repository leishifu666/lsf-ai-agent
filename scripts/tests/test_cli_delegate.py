#!/usr/bin/env python3
"""Offline unit tests for scripts/cli_delegate.py (no real external CLI/network calls)."""
from __future__ import annotations

import io
import json
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import cli_delegate as cd  # noqa: E402


def make_fake_cli(directory: Path, name: str, script_body: str) -> Path:
    """Create a cross-platform fake executable runnable via subprocess."""
    if os.name == "nt":
        py_path = directory / f"_{name}_impl.py"
        py_path.write_text(script_body, encoding="utf-8")
        cmd_path = directory / f"{name}.cmd"
        cmd_path.write_text(f'@echo off\r\n"{sys.executable}" "{py_path}" %*\r\n', encoding="utf-8")
        return cmd_path
    path = directory / name
    path.write_text(f"#!{sys.executable}\n{script_body}", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def run_cli(argv: list[str], env_patch: dict[str, str] | None = None) -> tuple[int, str, str]:
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    saved: dict[str, str | None] = {}
    if env_patch:
        for k, v in env_patch.items():
            saved[k] = os.environ.get(k)
            os.environ[k] = v
    try:
        with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
            code = cd.main(argv)
    finally:
        for k, old in saved.items():
            if old is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old
    return code, stdout_buf.getvalue(), stderr_buf.getvalue()


FAKE_CODEX = r"""
import json, sys
args = sys.argv[1:]
if "--version" in args:
    print("codex-cli 0.999.0-test")
    sys.exit(0)
stdin_text = sys.stdin.read()
sid = "thread-resumed-1" if "resume" in args else "thread-new-1"
print(json.dumps({"type": "thread.started", "thread_id": sid}))
print(json.dumps({
    "type": "item.completed",
    "item": {"type": "agent_message", "text": f"CODEX_OK args={args} prompt_len={len(stdin_text)}"}
}))
"""

FAKE_AGY = r"""
import json, sys
args = sys.argv[1:]
if "--version" in args:
    print("1.99.0-test")
    sys.exit(0)
if args == ["models"]:
    print("gemini-4-neon-high\tGemini 4 Neon (High)")
    print("gemini-4-hydrogen-high\tGemini 4 Hydrogen (High)")
    sys.exit(0)
sid = "conv-resumed-1" if "--conversation" in args else "conv-new-1"
print(json.dumps({
    "status": "SUCCESS",
    "conversation_id": sid,
    "response": f"AGY_OK args={args}"
}))
"""

FAKE_OPENCODE = r"""
import json, os, sys
args = sys.argv[1:]
if "--version" in args:
    print("1.99.0-test")
    sys.exit(0)
if args == ["models"]:
    print("openai/gpt-5  OpenAI GPT-5")
    print("anthropic/sonnet  Sonnet")
    sys.exit(0)
perm = os.environ.get("OPENCODE_PERMISSION", "")
sid = "ses-resumed-1" if "--session" in args else "ses-new-1"
print(json.dumps({"type": "text", "sessionID": sid, "part": {"text": f"OC_OK perm={perm}"}}))
"""


class CliDelegateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "state"
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        self.workspace = self.root / "repo"
        self.workspace.mkdir()
        self.sample_file = self.workspace / "app.py"
        self.sample_file.write_text("print('hi')\n", encoding="utf-8")
        self.sample_img = self.workspace / "shot.png"
        self.sample_img.write_bytes(b"\x89PNG\r\n\x1a\nfake")

        self.codex_bin = make_fake_cli(self.bin_dir, "codex", FAKE_CODEX)
        self.agy_bin = make_fake_cli(self.bin_dir, "agy", FAKE_AGY)
        self.oc_bin = make_fake_cli(self.bin_dir, "opencode", FAKE_OPENCODE)
        self.env = {
            "LSF_AI_AGENT_CODEX_BIN": str(self.codex_bin),
            "LSF_AI_AGENT_ANTIGRAVITY_BIN": str(self.agy_bin),
            "LSF_AI_AGENT_OPENCODE_BIN": str(self.oc_bin),
        }

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_claude_aliases_redirect_to_hark_web(self) -> None:
        for alias in ("claude", "cc", "claude-code", "opus", "hark", "克劳德"):
            code, out, _ = run_cli(
                [
                    "--home", str(self.home),
                    "run", "--runner", alias, "--workspace", str(self.workspace),
                    "--prompt", "test", "--json",
                ],
                self.env,
            )
            self.assertEqual(code, cd.EXIT_USE_HARK)
            data = json.loads(out)
            self.assertEqual(data["status"], "REDIRECT_WEB")
            self.assertEqual(data["provider"], "hark")
            self.assertEqual(data["model"], "Claude Opus 5.5")
            self.assertEqual(data["url"], "https://hark.com/projects/new")
            self.assertEqual(data["fallback_url"], "https://hark.com/chat")

        code_onboard, _, err = run_cli(
            ["--home", str(self.home), "onboard", "--enable", "codex,claude"],
            self.env,
        )
        self.assertEqual(code_onboard, cd.EXIT_USE_HARK)
        self.assertIn("Hark", err)

        code_role, _, err_role = run_cli(
            ["--home", str(self.home), "config", "--set-role", "review=claude"],
            self.env,
        )
        self.assertEqual(code_role, 1)
        self.assertIn("hark", err_role)

    def test_onboard_models_and_default_read_mode(self) -> None:
        code, out, _ = run_cli(
            ["--home", str(self.home), "onboard", "--enable", "codex,agy,oc", "--default-runner", "ask"],
            self.env,
        )
        self.assertEqual(code, 0)
        cfg = json.loads(out)
        self.assertTrue(cfg["onboarded"])
        self.assertEqual(cfg["enabled_runners"], ["codex", "antigravity", "opencode"])
        self.assertIsNone(cfg["default_runner"])

        # Models list for antigravity, opencode, and codex.
        code, out, _ = run_cli(["--home", str(self.home), "models", "--runner", "agy", "--json"], self.env)
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["status"], "OK")
        self.assertEqual([m["id"] for m in data["models"]], ["gemini-4-neon-high", "gemini-4-hydrogen-high"])

        code, out, _ = run_cli(["--home", str(self.home), "models", "--runner", "oc", "--json"], self.env)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["models"][0]["id"], "openai/gpt-5")

        code, out, _ = run_cli(["--home", str(self.home), "models", "--runner", "codex", "--json"], self.env)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["status"], "NO_MODEL_LIST_COMMAND")

        # Default mode without --role is read (safe default).
        code, out, _ = run_cli(
            [
                "--home", str(self.home), "run", "--runner", "codex",
                "--workspace", str(self.workspace), "--prompt", "check code", "--dry-run", "--json",
            ],
            self.env,
        )
        self.assertEqual(code, 0)
        dry = json.loads(out)
        self.assertEqual(dry["status"], "DRY_RUN")
        self.assertEqual(dry["mode"], "read")
        self.assertIn("--sandbox", dry["command"])
        self.assertIn("read-only", dry["command"])

    def test_codex_agy_opencode_run_resume_and_prompt_file(self) -> None:
        run_cli(["--home", str(self.home), "onboard", "--enable", "codex,antigravity,opencode"], self.env)
        pfile = self.root / "prompt.txt"
        pfile.write_text("请只读检查 app.py 逻辑", encoding="utf-8")

        # 1. Codex run with --prompt-file, --image, --search, --file
        code, out, _ = run_cli(
            [
                "--home", str(self.home), "run", "--runner", "gpt",
                "--model", "gpt-6.3-astra", "--effort", "max",
                "--workspace", str(self.workspace), "--file", "app.py",
                "--image", "shot.png", "--search",
                "--prompt-file", str(pfile), "--json",
            ],
            self.env,
        )
        self.assertEqual(code, 0)
        res = json.loads(out)
        self.assertEqual(res["status"], "completed")
        self.assertEqual(res["runner"], "codex")
        self.assertEqual(res["session_id"], "thread-new-1")
        self.assertIn("CODEX_OK", res["response"])
        self.assertTrue(Path(res["output_path"]).is_file())
        self.assertTrue(Path(res["result_path"]).is_file())

        # Codex resume in write mode
        code, out, _ = run_cli(
            [
                "--home", str(self.home), "run", "--runner", "codex",
                "--mode", "write", "--session", "thread-new-1",
                "--workspace", str(self.workspace), "--prompt", "apply fix", "--json",
            ],
            self.env,
        )
        self.assertEqual(code, 0)
        res2 = json.loads(out)
        self.assertEqual(res2["session_id"], "thread-resumed-1")
        self.assertIn("--dangerously-bypass-approvals-and-sandbox", res2["command"])

        # 2. Antigravity run + resume
        code, out, _ = run_cli(
            [
                "--home", str(self.home), "run", "--runner", "agy",
                "--model", "gemini-4-neon-high",
                "--workspace", str(self.workspace), "--prompt", "review arch", "--json",
            ],
            self.env,
        )
        self.assertEqual(code, 0)
        agy_res = json.loads(out)
        self.assertEqual(agy_res["status"], "completed")
        self.assertEqual(agy_res["session_id"], "conv-new-1")
        self.assertIn("--mode", agy_res["command"])
        self.assertIn("plan", agy_res["command"])

        # --image rejected for non-codex
        code, out, _ = run_cli(
            [
                "--home", str(self.home), "run", "--runner", "agy",
                "--image", "shot.png", "--workspace", str(self.workspace),
                "--prompt", "bad", "--json",
            ],
            self.env,
        )
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["status"], "ERROR")

        # 3. OpenCode read vs write permission env
        code, out, _ = run_cli(
            [
                "--home", str(self.home), "run", "--runner", "oc",
                "--model", "openai/gpt-5", "--effort", "high",
                "--workspace", str(self.workspace), "--prompt", "inspect", "--json",
            ],
            self.env,
        )
        self.assertEqual(code, 0)
        oc_res = json.loads(out)
        self.assertEqual(oc_res["status"], "completed")
        self.assertEqual(oc_res["session_id"], "ses-new-1")
        self.assertIn("--agent", oc_res["command"])
        self.assertIn("--variant", oc_res["command"])
        perm = json.loads(oc_res["environment_overrides"]["OPENCODE_PERMISSION"])
        self.assertEqual(perm["edit"], "deny")
        self.assertEqual(perm["bash"], "deny")
        self.assertEqual(perm["question"], "deny")

    def test_roles_host_hark_diagnose_and_warnings(self) -> None:
        run_cli(["--home", str(self.home), "onboard", "--enable", "codex,antigravity,opencode"], self.env)

        # Unconfigured role returns NEEDS_ROLE_CHOICE with host and hark candidates
        code, out, _ = run_cli(
            [
                "--home", str(self.home), "run", "--role", "review",
                "--workspace", str(self.workspace), "--prompt", "review diff", "--json",
            ],
            self.env,
        )
        self.assertEqual(code, cd.EXIT_NEEDS_ROLE_CHOICE)
        choice_payload = json.loads(out)
        self.assertEqual(choice_payload["status"], "NEEDS_ROLE_CHOICE")
        self.assertEqual(choice_payload["mode"], "read")
        self.assertIn("host", choice_payload["candidates"])
        self.assertIn("hark", choice_payload["candidates"])
        self.assertIn("opencode", choice_payload["candidates"])

        # Configure host, hark, diagnose (mixed CLI + hark), and same-target warning
        run_cli(["--home", str(self.home), "config", "--set-role", "review=host"], self.env)
        run_cli(["--home", str(self.home), "config", "--set-role", "critique=hark"], self.env)
        run_cli(["--home", str(self.home), "config", "--set-role", "diagnose=antigravity,hark"], self.env)
        code, warn_out, _ = run_cli(
            [
                "--home", str(self.home), "config",
                "--set-role", "implement=codex",
                "--set-role", "review=codex",
            ],
            self.env,
        )
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(warn_out).get("warnings"))

        # Restore review=host to test USE_HOST
        run_cli(["--home", str(self.home), "config", "--set-role", "review=host"], self.env)
        code, out, _ = run_cli(
            [
                "--home", str(self.home), "run", "--role", "review",
                "--workspace", str(self.workspace), "--prompt", "review diff", "--json",
            ],
            self.env,
        )
        self.assertEqual(code, cd.EXIT_USE_HOST)
        self.assertEqual(json.loads(out)["status"], "USE_HOST")

        # critique=hark returns USE_HARK
        code, out, _ = run_cli(
            [
                "--home", str(self.home), "run", "--role", "critique",
                "--workspace", str(self.workspace), "--prompt", "critique plan", "--json",
            ],
            self.env,
        )
        self.assertEqual(code, cd.EXIT_USE_HARK)
        hark_payload = json.loads(out)
        self.assertEqual(hark_payload["status"], "USE_HARK")
        self.assertEqual(hark_payload["provider"], "hark")
        self.assertEqual(hark_payload["model"], "Claude Opus 5.5")

        # diagnose slot 1 -> antigravity dry-run; slot 2 -> USE_HARK
        code1, out1, _ = run_cli(
            [
                "--home", str(self.home), "run", "--role", "diagnose", "--role-slot", "1",
                "--workspace", str(self.workspace), "--prompt", "root cause", "--dry-run", "--json",
            ],
            self.env,
        )
        self.assertEqual(code1, 0)
        d1 = json.loads(out1)
        self.assertEqual(d1["runner"], "antigravity")
        self.assertEqual(d1["mode"], "read")

        code2, out2, _ = run_cli(
            [
                "--home", str(self.home), "run", "--role", "diagnose", "--role-slot", "2",
                "--workspace", str(self.workspace), "--prompt", "root cause", "--json",
            ],
            self.env,
        )
        self.assertEqual(code2, cd.EXIT_USE_HARK)
        self.assertEqual(json.loads(out2)["status"], "USE_HARK")

        # implement role defaults to write and rejects conflicting --mode read
        code_imp, out_imp, _ = run_cli(
            [
                "--home", str(self.home), "run", "--role", "implement",
                "--workspace", str(self.workspace), "--prompt", "build", "--dry-run", "--json",
            ],
            self.env,
        )
        self.assertEqual(code_imp, 0)
        self.assertEqual(json.loads(out_imp)["mode"], "write")

        code_bad, out_bad, _ = run_cli(
            [
                "--home", str(self.home), "run", "--role", "implement", "--mode", "read",
                "--workspace", str(self.workspace), "--prompt", "build", "--json",
            ],
            self.env,
        )
        self.assertEqual(code_bad, 1)
        self.assertEqual(json.loads(out_bad)["status"], "ERROR")

    def test_role_model_specs_and_host_conditional_critique(self) -> None:
        run_cli(["--home", str(self.home), "onboard", "--enable", "codex,antigravity,opencode"], self.env)
        code, out, _ = run_cli(
            [
                "--home", str(self.home), "config",
                "--set-role", "implement=codex:gpt-6.3-astra@max",
                "--set-role", "review=codex:gpt-6.3-astra@max",
                "--set-role", "critique@codex=antigravity:gemini-4-neon-xhigh",
                "--set-role", "critique@antigravity=codex:gpt-6.3-astra@ultra",
                "--set-role", "diagnose=codex:gpt-6.3-astra@ultra,antigravity:gemini-4-neon-xhigh",
            ],
            self.env,
        )
        self.assertEqual(code, 0)
        cfg = json.loads(out)
        # review and critique@antigravity both target codex:gpt-6.3-astra (isolated read-only contexts)
        self.assertGreaterEqual(len(cfg.get("warnings", [])), 1)

        # critique from codex host -> antigravity gemini-4-neon-xhigh (read)
        c1, o1, _ = run_cli(
            [
                "--home", str(self.home), "run", "--role", "critique", "--host", "codex",
                "--workspace", str(self.workspace), "--prompt", "check plan", "--dry-run", "--json",
            ],
            self.env,
        )
        self.assertEqual(c1, 0)
        d1 = json.loads(o1)
        self.assertEqual(d1["runner"], "antigravity")
        self.assertEqual(d1["model"], "gemini-4-neon-xhigh")
        self.assertEqual(d1["model_source"], "role-config")
        self.assertEqual(d1["mode"], "read")
        self.assertEqual(d1["host"], "codex")

        # critique from antigravity host -> codex gpt-6.3-astra ultra (read)
        c2, o2, _ = run_cli(
            [
                "--home", str(self.home), "run", "--role", "critique", "--host", "antigravity",
                "--workspace", str(self.workspace), "--prompt", "check plan", "--dry-run", "--json",
            ],
            self.env,
        )
        self.assertEqual(c2, 0)
        d2 = json.loads(o2)
        self.assertEqual(d2["runner"], "codex")
        self.assertEqual(d2["model"], "gpt-6.3-astra")
        self.assertEqual(d2["effort"], "ultra")
        self.assertEqual(d2["effort_source"], "role-config")
        self.assertEqual(d2["mode"], "read")

        # diagnose slot 1 -> codex gpt-6.3-astra ultra; slot 2 -> antigravity gemini-4-neon-xhigh
        cs1, os1, _ = run_cli(
            [
                "--home", str(self.home), "run", "--role", "diagnose", "--role-slot", "1",
                "--workspace", str(self.workspace), "--prompt", "debug", "--dry-run", "--json",
            ],
            self.env,
        )
        self.assertEqual(cs1, 0)
        ds1 = json.loads(os1)
        self.assertEqual((ds1["runner"], ds1["model"], ds1["effort"], ds1["mode"]), ("codex", "gpt-6.3-astra", "ultra", "read"))

        cs2, os2, _ = run_cli(
            [
                "--home", str(self.home), "run", "--role", "diagnose", "--role-slot", "2",
                "--workspace", str(self.workspace), "--prompt", "debug", "--dry-run", "--json",
            ],
            self.env,
        )
        self.assertEqual(cs2, 0)
        ds2 = json.loads(os2)
        self.assertEqual((ds2["runner"], ds2["model"], ds2["mode"]), ("antigravity", "gemini-4-neon-xhigh", "read"))

        # explicit --model flag still overrides role-config
        co, oo, _ = run_cli(
            [
                "--home", str(self.home), "run", "--role", "implement", "--model", "gpt-6-luna",
                "--workspace", str(self.workspace), "--prompt", "code", "--dry-run", "--json",
            ],
            self.env,
        )
        self.assertEqual(co, 0)
        do = json.loads(oo)
        self.assertEqual(do["model"], "gpt-6-luna")
        self.assertEqual(do["model_source"], "flag")
        self.assertEqual(do["mode"], "write")


if __name__ == "__main__":
    unittest.main()
