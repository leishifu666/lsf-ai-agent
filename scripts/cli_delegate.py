#!/usr/bin/env python3
"""Unified local CLI delegation engine for lsf-ai-agent (Codex / Antigravity / OpenCode).

Derived and trimmed from MIT-licensed oil-oil/oil-delegate, adapted for lsf-ai-agent:
- Supports local CLI runners: codex, antigravity (agy), opencode.
- Explicitly blocks local Claude Code CLI and redirects Claude/Opus/Hark requests to Hark web.
- Supports read/write modes, session resumption, isolated run artifacts, model listing,
  and engineering roles (review / critique / diagnose / implement) including host and hark targets.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

if sys.version_info < (3, 10):
    sys.stderr.write("[ERROR] lsf-ai-agent cli_delegate requires Python 3.10 or newer.\n")
    sys.exit(1)

SCHEMA_VERSION = 1
CONTRACT_VERSION = 1

SUPPORTED_RUNNERS = (
    "codex",
    "antigravity",
    "opencode",
)
RUNNER_LABELS = {
    "codex": "Codex CLI (codex/gpt)",
    "antigravity": "Antigravity CLI (agy/anti)",
    "opencode": "OpenCode CLI (opencode/oc)",
}
RUNNER_BINARIES = {
    "codex": ("codex",),
    "antigravity": ("agy",),
    "opencode": ("opencode",),
}
RUNNER_ALIASES = {
    "gpt": "codex",
    "codex-cli": "codex",
    "agy": "antigravity",
    "anti": "antigravity",
    "oc": "opencode",
}
WEB_REDIRECT_ALIASES = frozenset(
    {
        "claude",
        "cc",
        "claude-code",
        "claude_code",
        "claudecode",
        "opus",
        "claude-opus",
        "claude-opus-5.5",
        "hark",
        "克劳德",
    }
)
HARK_ROUTE_INFO = {
    "provider": "hark",
    "model": "Claude Opus 5.5",
    "url": "https://hark.com/projects/new",
    "fallback_url": "https://hark.com/chat",
    "reference": "references/hark.md",
}

RESUME_TEMPLATES = {
    "codex": ("{bin}", "resume", "{sid}"),
    "antigravity": ("{bin}", "--conversation", "{sid}"),
    "opencode": ("{bin}", "--session", "{sid}"),
}

EXIT_NEEDS_ONBOARDING = 10
EXIT_NEEDS_RUNNER_CHOICE = 11
EXIT_NEEDS_ROLE_CHOICE = 12
EXIT_USE_HOST = 13
EXIT_USE_HARK = 14

ROLE_MODES = {
    "review": "read",
    "critique": "read",
    "diagnose": "read",
    "implement": "write",
}
ROLE_DESCRIPTIONS = {
    "review": "independent code review",
    "critique": "independent critique of a plan before implementation",
    "diagnose": "two independent root-cause analyses of a stuck problem",
    "implement": "implementing an approved plan",
}
ROLE_SLOTS = {"diagnose": 2}
HOST_AGENT = "host"
HARK_AGENT = "hark"
SPECIAL_ROLE_TARGETS = (HOST_AGENT, HARK_AGENT)
HOST_ALIASES = {
    "codex": "codex",
    "codex-cli": "codex",
    "gpt": "codex",
    "antigravity": "antigravity",
    "agy": "antigravity",
    "anti": "antigravity",
    "claude": "claude-code",
    "claude-code": "claude-code",
    "cc": "claude-code",
    "opencode": "opencode",
    "oc": "opencode",
    "default": "default",
}

RUNNER_DOCS_URLS = {
    "codex": "https://learn.chatgpt.com/docs/codex/cli",
    "antigravity": "https://antigravity.google/docs/cli/headless/",
    "opencode": "https://opencode.ai/docs/cli/",
}
NATIVE_MODELS_COMMANDS: dict[str, tuple[str, ...]] = {
    "antigravity": ("models",),
    "opencode": ("models",),
}
NO_MODEL_LIST_HINTS = {
    "codex": (
        "Codex CLI has no non-interactive 'models' subcommand. Pass an exact model ID with --model "
        "(e.g. gpt-6.2-sol, gpt-6.2-astra, gpt-6-luna); check '/model' in interactive codex or the official docs."
    ),
}
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")
DEFAULT_RUN_TIMEOUT = 3600


class DelegateError(Exception):
    pass


class WebRedirectError(DelegateError):
    """Raised when a Claude/Opus/Hark target is passed to local CLI delegation."""

    def __init__(self, requested: str) -> None:
        self.requested = requested
        super().__init__(
            f"lsf-ai-agent 不调用本机 Claude Code CLI（收到 '{requested}'）。"
            f"凡点名 Claude / 克劳德 / Opus / Hark，一律走 Hark 网页入口"
            f"（{HARK_ROUTE_INFO['url']}，兜底 {HARK_ROUTE_INFO['fallback_url']}，"
            f"默认 {HARK_ROUTE_INFO['model']}），详见 {HARK_ROUTE_INFO['reference']}。"
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "status": "REDIRECT_WEB",
            "requested": self.requested,
            **HARK_ROUTE_INFO,
            "error": str(self),
        }


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def default_config() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "onboarded": False,
        "enabled_runners": [],
        "default_runner": None,
        "runner_paths": {},
        "runner_models": {},
        "runner_efforts": {},
        "roles": {},
    }


def resolve_state_dir(explicit: str | None = None) -> Path:
    value = explicit or os.environ.get("LSF_AI_AGENT_DELEGATE_HOME")
    if value:
        return Path(value).expanduser().resolve()
    return (Path.home() / ".lsf-ai-agent" / "cli-delegate").resolve()


def load_config(state_dir: Path) -> dict[str, Any]:
    path = state_dir / "config.json"
    if not path.exists():
        return default_config()
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DelegateError(f"Cannot read {path}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise DelegateError(f"Config must be a JSON object: {path}")
    merged = {**default_config(), **loaded}
    if not isinstance(merged.get("enabled_runners"), list):
        raise DelegateError("config.enabled_runners must be a list")
    if not isinstance(merged.get("runner_paths"), dict):
        raise DelegateError("config.runner_paths must be an object")
    if not isinstance(merged.get("runner_models"), dict):
        raise DelegateError("config.runner_models must be an object")
    if not isinstance(merged.get("runner_efforts"), dict):
        raise DelegateError("config.runner_efforts must be an object")
    if not isinstance(merged.get("roles"), dict):
        raise DelegateError("config.roles must be an object")
    return merged


def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        tmp_path.replace(path)
    finally:
        tmp_path.unlink(missing_ok=True)


def save_config(state_dir: Path, config: dict[str, Any]) -> None:
    atomic_write_json(state_dir / "config.json", config)


def is_web_redirect_name(value: str) -> bool:
    normalized = value.strip().lower()
    if normalized in WEB_REDIRECT_ALIASES:
        return True
    compact = normalized.replace(" ", "-")
    return compact in WEB_REDIRECT_ALIASES or "克劳德" in normalized


def canonical_runner(value: str) -> str:
    raw = value.strip()
    if is_web_redirect_name(raw):
        raise WebRedirectError(raw)
    runner = raw.lower()
    runner = RUNNER_ALIASES.get(runner, runner)
    if runner not in SUPPORTED_RUNNERS:
        raise DelegateError(
            f"Unsupported local CLI runner '{value}'. Choose from: {', '.join(SUPPORTED_RUNNERS)} "
            "(for Claude/Opus, use Hark web via references/hark.md)"
        )
    return runner


def parse_runner_list(raw: str) -> list[str]:
    result: list[str] = []
    for item in raw.replace(";", ",").replace(" ", ",").split(","):
        if not item.strip():
            continue
        runner = canonical_runner(item)
        if runner not in result:
            result.append(runner)
    return result


def is_executable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def chatgpt_codex_candidates() -> tuple[Path, ...]:
    rel = Path("ChatGPT.app/Contents/Resources/codex-cli/bin/codex")
    return (
        Path("/Applications") / rel,
        Path.home() / "Applications" / rel,
    )


def detect_binary(runner: str, config: dict[str, Any]) -> dict[str, Any]:
    env_keys = (
        f"LSF_AI_AGENT_{runner.upper()}_BIN",
        f"OIL_DELEGATE_{runner.upper()}_BIN",
    )
    env_hit = next(((k, os.environ[k]) for k in env_keys if os.environ.get(k)), None)
    configured = env_hit[1] if env_hit else config.get("runner_paths", {}).get(runner)
    source = "environment" if env_hit else "config"
    if configured:
        path = Path(configured).expanduser().resolve()
        return {
            "installed": is_executable(path),
            "path": str(path),
            "source": source,
            "error": None if is_executable(path) else f"{env_hit[0] if env_hit else 'configured path'} is not executable",
        }

    if runner == "codex" and sys.platform == "darwin":
        for candidate in chatgpt_codex_candidates():
            if is_executable(candidate):
                return {
                    "installed": True,
                    "path": str(candidate),
                    "source": "chatgpt-app",
                    "error": None,
                }

    for binary in RUNNER_BINARIES[runner]:
        found = shutil.which(binary)
        if found and is_executable(Path(found)):
            return {"installed": True, "path": found, "source": "PATH", "error": None}

    home = Path.home()
    fallback_dirs = [
        home / ".local" / "bin",
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
    ]
    if os.environ.get("LOCALAPPDATA"):
        fallback_dirs.append(Path(os.environ["LOCALAPPDATA"]) / "agy" / "wrapper")
    for directory in fallback_dirs:
        for binary in RUNNER_BINARIES[runner]:
            candidate = directory / binary
            if is_executable(candidate):
                return {
                    "installed": True,
                    "path": str(candidate.resolve()),
                    "source": "known-path",
                    "error": None,
                }
            if os.name == "nt" and directory.is_dir():
                win_found = shutil.which(binary, path=str(directory))
                if win_found and is_executable(Path(win_found)):
                    return {
                        "installed": True,
                        "path": str(Path(win_found).resolve()),
                        "source": "known-path",
                        "error": None,
                    }

    return {
        "installed": False,
        "path": None,
        "source": None,
        "error": f"Command not found: {' or '.join(RUNNER_BINARIES[runner])}",
    }


def probe_version(path: str) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            [path, "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"version": None, "probe_error": str(exc)}
    output = (proc.stdout or proc.stderr or "").strip()
    return {
        "version": output.splitlines()[0][:200] if output else None,
        "probe_error": None if proc.returncode == 0 else f"--version exited {proc.returncode}",
    }


def scan_runners(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    enabled = config.get("enabled_runners", [])
    default_runner = config.get("default_runner")
    result: dict[str, dict[str, Any]] = {}
    for runner in SUPPORTED_RUNNERS:
        info = {
            "runner": runner,
            "label": RUNNER_LABELS[runner],
            "aliases": sorted(
                alias for alias, target in RUNNER_ALIASES.items() if target == runner
            ),
            **detect_binary(runner, config),
            "enabled": runner in enabled,
            "is_default": runner == default_runner,
            "version": None,
            "probe_error": None,
        }
        if info["installed"]:
            info.update(probe_version(info["path"]))
        result[runner] = info
    return result


def onboarding_payload(state_dir: Path, config: dict[str, Any]) -> dict[str, Any]:
    detected = scan_runners(config)
    onboarded = bool(config.get("onboarded") and config.get("enabled_runners"))
    return {
        "status": "ONBOARDED" if onboarded else "NEEDS_ONBOARDING",
        "onboarded": onboarded,
        "state_dir": str(state_dir),
        "enabled_runners": config.get("enabled_runners", []),
        "default_runner": config.get("default_runner"),
        "runner_models": config.get("runner_models", {}),
        "runner_efforts": config.get("runner_efforts", {}),
        "roles": config.get("roles", {}),
        "installed_runners": [name for name, info in detected.items() if info["installed"]],
        "detected_runners": detected,
        "web_only_targets": {"hark": HARK_ROUTE_INFO},
        "next_step_hint": (
            "Onboarding complete; delegate with run."
            if onboarded
            else "Show detected CLI runners, ask which to enable and whether to set a default, then rerun onboard with --enable and --default-runner."
        ),
    }


def validate_installed(runners: list[str], config: dict[str, Any]) -> None:
    missing = [runner for runner in runners if not detect_binary(runner, config)["installed"]]
    if missing:
        raise DelegateError(
            f"Cannot enable missing or non-executable runners: {', '.join(missing)}. "
            "Install them or configure an executable path first."
        )


def apply_enabled_runners(config: dict[str, Any], raw: str) -> None:
    enabled = parse_runner_list(raw)
    validate_installed(enabled, config)
    config["enabled_runners"] = enabled
    config["onboarded"] = bool(enabled)
    if config.get("default_runner") not in enabled:
        config["default_runner"] = None
    cleaned_roles: dict[str, Any] = {}
    for role, value in config.get("roles", {}).items():
        if isinstance(value, dict) and "by_host" in value:
            by_host = {
                h: spec
                for h, spec in (value.get("by_host") or {}).items()
                if all(r in enabled for r in iter_spec_runners(spec))
            }
            default_spec = value.get("default")
            if default_spec is not None and not all(r in enabled for r in iter_spec_runners(default_spec)):
                default_spec = None
            if by_host or default_spec is not None:
                entry: dict[str, Any] = {"by_host": by_host}
                if default_spec is not None:
                    entry["default"] = default_spec
                cleaned_roles[role] = entry
        elif isinstance(value, list) and all(
            all(r in enabled for r in iter_spec_runners(spec)) for spec in value
        ):
            cleaned_roles[role] = value
    config["roles"] = cleaned_roles


def apply_default_runner(config: dict[str, Any], raw: str) -> None:
    value = raw.strip().lower()
    if value in ("ask", "none", "null", ""):
        config["default_runner"] = None
        return
    runner = canonical_runner(value)
    validate_installed([runner], config)
    enabled = list(config.get("enabled_runners", []))
    if runner not in enabled:
        enabled.append(runner)
    config["enabled_runners"] = enabled
    config["default_runner"] = runner
    config["onboarded"] = True


def canonical_role(value: str) -> str:
    role = value.strip().lower()
    if role not in ROLE_MODES:
        raise DelegateError(f"Unknown role '{value}'. Choose from: {', '.join(ROLE_MODES)}")
    return role


def canonical_host(value: str) -> str:
    cleaned = value.strip().lower()
    if not cleaned:
        raise DelegateError("Host name must not be empty")
    return HOST_ALIASES.get(cleaned, cleaned)


def detect_current_host(explicit: str | None = None) -> str | None:
    if explicit and explicit.strip():
        return canonical_host(explicit)
    env_host = os.environ.get("LSF_AI_AGENT_HOST")
    if env_host and env_host.strip():
        return canonical_host(env_host)
    if any(
        os.environ.get(k)
        for k in ("CODEX_THREAD_ID", "CODEX_SANDBOX", "CODEX_CLI_PATH", "CODEX_WINDOWS_REGISTERED_CORE")
    ):
        return "codex"
    if any(
        os.environ.get(k)
        for k in ("ANTIGRAVITY_CONVERSATION_ID", "ANTIGRAVITY_AGENT", "AGY_SESSION_ID", "AGY_ACCOUNT")
    ):
        return "antigravity"
    return None


def parse_role_spec(raw_token: str) -> str | dict[str, str]:
    """Parse '<target>' or '<runner>[:<model>][@<effort>]' into a stored role spec."""
    token = raw_token.strip()
    if not token:
        raise DelegateError("Role target must not be empty")
    effort: str | None = None
    model: str | None = None
    head = token
    if "@" in head:
        head, effort_raw = head.rsplit("@", 1)
        effort = effort_raw.strip()
        if not effort:
            raise DelegateError(f"Empty effort after '@' in role target '{raw_token}'")
    if ":" in head:
        runner_raw, model_raw = head.split(":", 1)
        model = model_raw.strip()
        if not model:
            raise DelegateError(f"Empty model after ':' in role target '{raw_token}'")
    else:
        runner_raw = head

    runner_clean = runner_raw.strip()
    lower = runner_clean.lower()
    if lower in SPECIAL_ROLE_TARGETS:
        if model or effort:
            raise DelegateError(f"Special role target '{lower}' does not take :model or @effort")
        return lower
    if is_web_redirect_name(runner_clean):
        raise DelegateError(
            f"角色目标不支持本机 Claude Code CLI（收到 '{raw_token}'）；若想用 Claude Opus 5.5，请将该角色设为 '{HARK_AGENT}'（走 Hark 网页）。"
        )
    runner = canonical_runner(runner_clean)
    if not model and not effort:
        return runner
    spec: dict[str, str] = {"runner": runner}
    if model:
        spec["model"] = model
    if effort:
        spec["effort"] = effort
    return spec


def unpack_role_spec(spec: Any) -> tuple[str, str | None, str | None]:
    if isinstance(spec, str):
        return spec, None, None
    if isinstance(spec, dict) and isinstance(spec.get("runner"), str):
        model = spec.get("model") if isinstance(spec.get("model"), str) else None
        effort = spec.get("effort") if isinstance(spec.get("effort"), str) else None
        return spec["runner"], model, effort
    raise DelegateError(f"Invalid stored role spec: {spec!r}")


def iter_spec_runners(spec: Any) -> list[str]:
    target, _, _ = unpack_role_spec(spec)
    return [] if target in SPECIAL_ROLE_TARGETS else [target]


def role_spec_identity(spec: Any) -> tuple[str, str | None, str | None]:
    return unpack_role_spec(spec)


def apply_role(config: dict[str, Any], assignment: str) -> list[str]:
    """Save ROLE[@host]=<spec|host|hark|ask>; spec supports runner[:model][@effort]. Returns warnings."""
    if "=" not in assignment:
        raise DelegateError(
            "--set-role expects ROLE[@host]=<runner[:model][@effort]|host|hark|ask>, e.g. review=codex:gpt-6.2-sol@xhigh"
        )
    role_raw, value_raw = assignment.split("=", 1)
    host_key: str | None = None
    if "@" in role_raw:
        role_part, host_part = role_raw.split("@", 1)
        role = canonical_role(role_part)
        host_key = canonical_host(host_part)
    else:
        role = canonical_role(role_raw)

    roles = dict(config.get("roles", {}))
    value = value_raw.strip().lower()
    if value in ("ask", "none", "null", ""):
        if host_key is None:
            roles.pop(role, None)
        else:
            existing = roles.get(role)
            if isinstance(existing, dict) and "by_host" in existing:
                updated = {
                    "by_host": dict(existing.get("by_host") or {}),
                    **({"default": existing["default"]} if "default" in existing else {}),
                }
                if host_key == "default":
                    updated.pop("default", None)
                else:
                    updated["by_host"].pop(host_key, None)
                if updated["by_host"] or "default" in updated:
                    roles[role] = updated
                else:
                    roles.pop(role, None)
        config["roles"] = roles
        return []

    slots = ROLE_SLOTS.get(role, 1)
    if host_key is not None:
        if slots != 1:
            raise DelegateError(f"Host-conditional routing (@{host_key}) is only supported for single-slot roles, not '{role}'")
        spec = parse_role_spec(value_raw)
        runners = iter_spec_runners(spec)
        validate_installed(runners, config)
        if runners:
            enabled = list(config.get("enabled_runners", []))
            enabled.extend(r for r in runners if r not in enabled)
            config["enabled_runners"] = enabled
            config["onboarded"] = True
        existing = roles.get(role)
        entry: dict[str, Any] = (
            {
                "by_host": dict(existing.get("by_host") or {}),
                **({"default": existing["default"]} if "default" in existing else {}),
            }
            if isinstance(existing, dict) and "by_host" in existing
            else {"by_host": {}}
        )
        if host_key == "default":
            entry["default"] = spec
        else:
            entry["by_host"][host_key] = spec
        roles[role] = entry
        config["roles"] = roles
        return role_warnings(roles)

    choices: list[str | dict[str, str]] = []
    for item in value_raw.replace(";", ",").split(","):
        if item.strip():
            choices.append(parse_role_spec(item))
    identities = [role_spec_identity(c) for c in choices]
    if len(choices) != slots or len(set(identities)) != slots:
        need = f"{slots} different choices" if slots > 1 else "exactly one choice"
        raise DelegateError(f"Role '{role}' needs {need}; got: {value_raw.strip()}")
    runners: list[str] = []
    for choice in choices:
        runners.extend(iter_spec_runners(choice))
    validate_installed(runners, config)
    if runners:
        enabled = list(config.get("enabled_runners", []))
        enabled.extend(runner for runner in runners if runner not in enabled)
        config["enabled_runners"] = enabled
        config["onboarded"] = True
    roles[role] = choices
    config["roles"] = roles
    return role_warnings(roles)


def role_warnings(roles: dict[str, Any]) -> list[str]:
    warnings: list[str] = []
    impl_raw = roles.get("implement")
    impl_spec = impl_raw[0] if isinstance(impl_raw, list) and impl_raw else None
    if impl_spec is None:
        return warnings
    impl_target, impl_model, _ = unpack_role_spec(impl_spec)
    if impl_target == HOST_AGENT:
        return warnings
    for role in ("review", "critique"):
        raw = roles.get(role)
        specs: list[Any] = []
        if isinstance(raw, list):
            specs = raw
        elif isinstance(raw, dict) and "by_host" in raw:
            specs = list((raw.get("by_host") or {}).values())
            if raw.get("default") is not None:
                specs.append(raw["default"])
        for spec in specs:
            target, model, _ = unpack_role_spec(spec)
            if target == impl_target and (model == impl_model or (model is None and impl_model is None)):
                label = f"{target}:{model}" if model else target
                warnings.append(
                    f"'{role}' uses the same target as 'implement' ({label}); "
                    "fresh read-only context isolates the session, or switch to a different model for cross-model review"
                )
                break
    return warnings


def resolve_role(args: argparse.Namespace, config: dict[str, Any]) -> tuple[int, dict[str, Any]] | None:
    """Fill args.runner, args.mode, and optional role_model/role_effort. Returns (exit_code, payload) when caller must act."""
    role = canonical_role(args.role)
    mode = ROLE_MODES[role]
    if args.mode and args.mode != mode:
        raise DelegateError(f"Role '{role}' always runs in {mode} mode; drop --mode {args.mode}")
    args.mode = mode
    slots = ROLE_SLOTS.get(role, 1)
    if not 1 <= args.role_slot <= slots:
        raise DelegateError(f"--role-slot for '{role}' must be between 1 and {slots}")
    args.resolved_role = role
    args.role_model = None
    args.role_effort = None
    args.resolved_host = detect_current_host(getattr(args, "host", None))

    if not args.runner:
        stored = config.get("roles", {}).get(role)
        spec: Any = None
        if isinstance(stored, dict) and "by_host" in stored:
            by_host = stored.get("by_host") or {}
            if args.resolved_host and args.resolved_host in by_host:
                spec = by_host[args.resolved_host]
            elif stored.get("default") is not None:
                spec = stored["default"]
            else:
                return EXIT_NEEDS_ROLE_CHOICE, {
                    "status": "NEEDS_ROLE_CHOICE",
                    "role": role,
                    "role_description": ROLE_DESCRIPTIONS[role],
                    "mode": mode,
                    "slots": slots,
                    "known_hosts": sorted(by_host),
                    "candidates": [HOST_AGENT, HARK_AGENT] + list(config.get("enabled_runners", [])),
                    "message": (
                        f"Role '{role}' routes by host ({', '.join(sorted(by_host))}), "
                        "but the current host was not detected. Pass --host <codex|antigravity> or set a default."
                    ),
                }
        elif isinstance(stored, list) and len(stored) == slots:
            spec = stored[args.role_slot - 1]
        else:
            onboarded = bool(config.get("onboarded") and config.get("enabled_runners"))
            pool = (
                config.get("enabled_runners", [])
                if onboarded
                else [r for r in SUPPORTED_RUNNERS if detect_binary(r, config)["installed"]]
            )
            candidates = [HOST_AGENT, HARK_AGENT] + list(pool)
            return EXIT_NEEDS_ROLE_CHOICE, {
                "status": "NEEDS_ROLE_CHOICE",
                "role": role,
                "role_description": ROLE_DESCRIPTIONS[role],
                "mode": mode,
                "slots": slots,
                "candidates": candidates,
                "message": (
                    "Ask the user once which target should handle this role "
                    f"({HOST_AGENT} = current host fresh subagent; {HARK_AGENT} = Hark web Claude Opus 5.5). "
                    f"Save with config --set-role {role}=<choice>, or pass --runner for this run only."
                ),
            }

        target, role_model, role_effort = unpack_role_spec(spec)
        if target == HOST_AGENT:
            return EXIT_USE_HOST, {
                "status": "USE_HOST",
                "role": role,
                "role_description": ROLE_DESCRIPTIONS[role],
                "mode": mode,
                "role_slot": args.role_slot,
                "host": args.resolved_host,
                "message": (
                    "The user prefers the host agent for this role: run it in a fresh subagent "
                    f"of the current agent ({mode} only) instead of an external CLI."
                ),
            }
        if target == HARK_AGENT:
            return EXIT_USE_HARK, {
                "status": "USE_HARK",
                "role": role,
                "role_description": ROLE_DESCRIPTIONS[role],
                "mode": mode,
                "role_slot": args.role_slot,
                "host": args.resolved_host,
                **HARK_ROUTE_INFO,
                "message": (
                    "The user prefers Hark web (Claude Opus 5.5) for this role: "
                    f"hand off through Ego Lite per {HARK_ROUTE_INFO['reference']} instead of calling a local CLI."
                ),
            }
        args.runner = target
        args.role_model = role_model
        args.role_effort = role_effort
    return None


def config_view_payload(state_dir: Path, config: dict[str, Any]) -> dict[str, Any]:
    onboarded = bool(config.get("onboarded") and config.get("enabled_runners"))
    return {
        "status": "ONBOARDED" if onboarded else "NEEDS_ONBOARDING",
        "onboarded": onboarded,
        "state_dir": str(state_dir),
        "enabled_runners": config.get("enabled_runners", []),
        "default_runner": config.get("default_runner"),
        "runner_paths": config.get("runner_paths", {}),
        "runner_models": config.get("runner_models", {}),
        "runner_efforts": config.get("runner_efforts", {}),
        "roles": config.get("roles", {}),
        "role_names": list(ROLE_MODES),
        "supported_cli_runners": list(SUPPORTED_RUNNERS),
        "web_only_targets": {"hark": HARK_ROUTE_INFO},
    }


def cmd_onboard(args: argparse.Namespace, state_dir: Path) -> int:
    config = load_config(state_dir)
    changed = args.enable is not None or args.default_runner is not None
    if args.scan and changed:
        raise DelegateError("--scan is read-only and cannot be combined with configuration changes")
    if args.enable is not None:
        apply_enabled_runners(config, args.enable)
    if args.default_runner is not None:
        apply_default_runner(config, args.default_runner)
    if changed:
        save_config(state_dir, config)
    print(json.dumps(onboarding_payload(state_dir, config), ensure_ascii=False, indent=2))
    return 0


def parse_bin_assignment(value: str) -> tuple[str, str]:
    if "=" not in value:
        raise DelegateError("--set-bin expects RUNNER=/path/to/executable")
    runner_raw, path = value.split("=", 1)
    runner = canonical_runner(runner_raw)
    if not path.strip():
        raise DelegateError("--set-bin requires a non-empty path")
    return runner, path.strip()


def apply_runner_setting(
    config: dict[str, Any],
    assignment: str,
    *,
    config_key: str,
    flag_name: str,
) -> None:
    if "=" not in assignment:
        raise DelegateError(f"{flag_name} expects RUNNER=<value|default>")
    runner_raw, raw_value = assignment.split("=", 1)
    runner = canonical_runner(runner_raw)
    value = raw_value.strip()
    if not value:
        raise DelegateError(f"{flag_name} requires a non-empty value, or 'default' to clear")
    stored = dict(config.get(config_key, {}))
    if value.lower() == "default":
        stored.pop(runner, None)
        config[config_key] = stored
        return
    stored[runner] = value
    config[config_key] = stored


def cmd_config(args: argparse.Namespace, state_dir: Path) -> int:
    config = load_config(state_dir)
    changed = any(
        (
            args.set_enabled_runners is not None,
            args.set_default_runner is not None,
            bool(args.set_bin),
            bool(args.clear_bin),
            bool(args.set_model),
            bool(args.set_effort),
            bool(args.set_role),
        )
    )

    for assignment in args.set_bin or []:
        runner, raw_path = parse_bin_assignment(assignment)
        path = Path(raw_path).expanduser().resolve()
        if not is_executable(path):
            raise DelegateError(f"Not executable: {path}")
        paths = dict(config.get("runner_paths", {}))
        paths[runner] = str(path)
        config["runner_paths"] = paths

    for runner_raw in args.clear_bin or []:
        runner = canonical_runner(runner_raw)
        paths = dict(config.get("runner_paths", {}))
        if runner in paths:
            del paths[runner]
            config["runner_paths"] = paths

    for assignment in args.set_model or []:
        apply_runner_setting(
            config,
            assignment,
            config_key="runner_models",
            flag_name="--set-model",
        )

    for assignment in args.set_effort or []:
        apply_runner_setting(
            config,
            assignment,
            config_key="runner_efforts",
            flag_name="--set-effort",
        )

    if args.set_enabled_runners is not None:
        apply_enabled_runners(config, args.set_enabled_runners)
    if args.set_default_runner is not None:
        apply_default_runner(config, args.set_default_runner)
    warnings: list[str] = []
    if args.set_role:
        for assignment in args.set_role:
            apply_role(config, assignment)
        warnings = role_warnings(config.get("roles", {}))

    if changed:
        save_config(state_dir, config)
        payload = onboarding_payload(state_dir, config)
    else:
        payload = config_view_payload(state_dir, config)
    if warnings:
        payload["warnings"] = warnings
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def resolve_runner_setting(
    runner: str,
    explicit: str | None,
    role_default: str | None,
    configured_map: dict[str, Any],
    flag_name: str,
) -> tuple[str | None, str]:
    if explicit is not None:
        value = explicit.strip()
        if not value:
            raise DelegateError(f"{flag_name} requires a non-empty value")
        return value, "flag"
    if isinstance(role_default, str) and role_default.strip():
        return role_default.strip(), "role-config"
    raw_cfg = configured_map.get(runner)
    value = raw_cfg.strip() if isinstance(raw_cfg, str) and raw_cfg.strip() else None
    return value, ("config" if value else "cli-default")


def parse_models_output(runner: str, stdout: str) -> tuple[list[dict[str, Any]], str | None, str | None]:
    models: list[dict[str, Any]] = []
    cli_default: str | None = None
    notes: list[str] = []

    for raw_line in stdout.splitlines():
        clean = ANSI_ESCAPE_RE.sub("", raw_line).strip()
        if not clean:
            continue
        lower = clean.lower()
        default_match = re.match(r"^default\s+model:\s*(\S+)\s*$", clean, re.IGNORECASE)
        if default_match:
            cli_default = default_match.group(1)
            continue
        if lower.startswith(("fetching ", "loading ")) or clean.endswith(":"):
            continue
        if lower.startswith(("no models available", "you are not authenticated", "not authenticated", "not logged in")):
            notes.append(clean)
            continue

        if "\t" in clean:
            mid, label = clean.split("\t", 1)
        else:
            parts = re.split(r"\s{2,}", clean, maxsplit=1)
            mid = parts[0]
            label = parts[1] if len(parts) > 1 else None
        mid = mid.strip()
        if mid and not any(ch.isspace() for ch in mid):
            models.append({"id": mid, "label": label.strip() if label and label.strip() else None})

    note = "; ".join(notes) if notes else None
    if not models and not note:
        note = f"CLI returned no models; verify authentication or check {RUNNER_DOCS_URLS[runner]}"
    return models, cli_default, note


def cmd_models(args: argparse.Namespace, state_dir: Path) -> int:
    config = load_config(state_dir)
    runner = canonical_runner(args.runner)
    configured_raw = (config.get("runner_models") or {}).get(runner)
    configured_model = configured_raw.strip() if isinstance(configured_raw, str) and configured_raw.strip() else None

    if runner not in NATIVE_MODELS_COMMANDS:
        payload: dict[str, Any] = {
            "status": "NO_MODEL_LIST_COMMAND",
            "runner": runner,
            "supports_model_flag": True,
            "list_supported": False,
            "configured_model": configured_model,
            "cli_default_model": None,
            "command": None,
            "models": [],
            "docs_url": RUNNER_DOCS_URLS[runner],
            "hint": NO_MODEL_LIST_HINTS[runner],
        }
    else:
        binary_info = detect_binary(runner, config)
        if not binary_info["installed"]:
            raise DelegateError(binary_info["error"] or f"Runner not installed: {runner}")
        command = [binary_info["path"], *NATIVE_MODELS_COMMANDS[runner]]
        try:
            proc = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DelegateError(f"Failed to list models for '{runner}': {exc}") from exc
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()[-1000:]
            suffix = f": {detail}" if detail else ""
            raise DelegateError(
                f"Model list command for '{runner}' exited with code {proc.returncode}{suffix}"
            )
        models, cli_default, note = parse_models_output(runner, proc.stdout or "")
        payload = {
            "status": "OK",
            "runner": runner,
            "supports_model_flag": True,
            "list_supported": True,
            "configured_model": configured_model,
            "cli_default_model": cli_default,
            "command": command,
            "models": models,
            "docs_url": RUNNER_DOCS_URLS[runner],
        }
        if note:
            payload["note"] = note

    if args.json:
        emit(payload)
        return 0

    print(f"status={payload['status']}")
    print(f"runner={runner}")
    print(f"supports_model_flag={str(payload['supports_model_flag']).lower()}")
    print(f"list_supported={str(payload['list_supported']).lower()}")
    print(f"configured_model={payload['configured_model'] or ''}")
    if payload.get("cli_default_model"):
        print(f"cli_default_model={payload['cli_default_model']}")
    print(f"docs_url={payload['docs_url']}")
    if payload.get("hint"):
        print(f"hint={payload['hint']}")
    if payload.get("note"):
        print(f"note={payload['note']}")
    for item in payload["models"]:
        suffix = f"\t{item['label']}" if item.get("label") else ""
        print(f"model={item['id']}{suffix}")
    return 0


def resolve_workspace(raw: str) -> Path:
    workspace = Path(raw).expanduser().resolve()
    if not workspace.is_dir():
        raise DelegateError(f"Workspace is not a directory: {workspace}")
    return workspace


def resolve_existing_files(items: list[str], workspace: Path, label: str) -> list[str]:
    resolved_files: list[str] = []
    for raw in items:
        path = Path(raw).expanduser()
        resolved = path.resolve() if path.is_absolute() else (workspace / path).resolve()
        if not resolved.is_file():
            raise DelegateError(f"{label} does not exist: {resolved}")
        resolved_files.append(str(resolved))
    return resolved_files


def load_prompt_text(args: argparse.Namespace) -> str:
    if args.prompt and args.prompt_file:
        raise DelegateError("Use either --prompt or --prompt-file, not both")
    if args.prompt_file:
        path = Path(args.prompt_file).expanduser().resolve()
        if not path.is_file():
            raise DelegateError(f"Prompt file does not exist: {path}")
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise DelegateError(f"Cannot read prompt file {path}: {exc}") from exc
    elif args.prompt is not None:
        text = args.prompt
    else:
        raise DelegateError("One of --prompt or --prompt-file is required")
    if not text.strip():
        raise DelegateError("Prompt must not be empty")
    return text


def compose_prompt(prompt: str, workspace: Path, mode: str, files: list[str]) -> str:
    resolved_files = resolve_existing_files(files, workspace, "Entry file")
    lines = [
        prompt.strip(),
        "",
        "[lsf-ai-agent cli-delegate context]",
        f"Workspace: {workspace}",
        f"Mode: {mode}",
    ]
    if resolved_files:
        lines.append("Entry files to inspect first: " + ", ".join(resolved_files))
    if mode == "read":
        lines.append("Read only: do not create, edit, delete, or otherwise modify files; avoid side-effecting commands.")
    else:
        lines.append("Keep all changes inside the workspace and within the requested scope.")
    lines.append(
        "Final report: summarize changes or findings, list files involved, give exact verification commands and results, and identify anything blocked or unverified."
    )
    return "\n".join(lines)


def build_invocation(
    runner: str,
    binary: str,
    workspace: Path,
    prompt: str,
    session_id: str | None,
    mode: str,
    *,
    model: str | None = None,
    effort: str | None = None,
    images: list[str] | None = None,
    web_search: bool = False,
) -> tuple[list[str], str | None, dict[str, str]]:
    env: dict[str, str] = {}
    stdin_input: str | None = None
    image_list = images or []
    if image_list and runner != "codex":
        raise DelegateError(f"--image is only supported for codex CLI, not '{runner}'")
    if web_search and runner != "codex":
        raise DelegateError(f"--search is only supported for codex CLI, not '{runner}'")

    if runner == "antigravity":
        cmd = [binary]
        if session_id:
            cmd.extend(["--conversation", session_id])
        if model:
            cmd.extend(["--model", model])
        if effort:
            cmd.extend(["--effort", effort])
        cmd.extend(["-p", prompt, "--output-format", "json"])
        cmd.extend(["--mode", "plan"] if mode == "read" else ["--dangerously-skip-permissions"])
        return cmd, stdin_input, env

    if runner == "codex":
        model_args = ["--model", model] if model else []
        effort_args = ["-c", f"model_reasoning_effort={json.dumps(effort)}"] if effort else []
        search_args = ["-c", 'web_search="live"'] if web_search else []
        image_args: list[str] = []
        for img in image_list:
            image_args.extend(["--image", img])
        if mode == "read":
            permission = ["-c", 'sandbox_mode="read-only"'] if session_id else ["--sandbox", "read-only"]
        else:
            permission = ["--dangerously-bypass-approvals-and-sandbox"]
        if session_id:
            cmd = [
                binary,
                "exec",
                "resume",
                "--json",
                "--skip-git-repo-check",
                *model_args,
                *effort_args,
                *search_args,
                *image_args,
                *permission,
                session_id,
                "-",
            ]
        else:
            cmd = [
                binary,
                "exec",
                "--cd",
                str(workspace),
                "--json",
                "--skip-git-repo-check",
                *model_args,
                *effort_args,
                *search_args,
                *image_args,
                *permission,
                "-",
            ]
        return cmd, prompt, env

    if runner == "opencode":
        cmd = [binary, "run", "--format", "json", "--dir", str(workspace)]
        if session_id:
            cmd.extend(["--session", session_id])
        if model:
            cmd.extend(["--model", model])
        if effort:
            cmd.extend(["--variant", effort])
        if mode == "read":
            cmd.extend(["--agent", "plan"])
        cmd.append(prompt)
        permission = {
            "*": "allow",
            "edit": "deny" if mode == "read" else "allow",
            "bash": "deny" if mode == "read" else "allow",
            "external_directory": "deny" if mode == "read" else "allow",
            "question": "deny",
        }
        env["OPENCODE_PERMISSION"] = json.dumps(permission, separators=(",", ":"))
        return cmd, stdin_input, env

    raise DelegateError(f"Unsupported runner: {runner}")


def resume_command(
    runner: str,
    binary: str,
    session_id: str | None,
    source: str | None = None,
) -> str | None:
    if not session_id:
        return None
    use_short = source != "chatgpt-app" and Path(binary).name in RUNNER_BINARIES[runner]
    name = Path(binary).name if use_short else binary
    return shlex.join(part.format(bin=name, sid=session_id) for part in RESUME_TEMPLATES[runner])


def emit(payload: dict[str, Any]) -> None:
    print(json.dumps({"contract_version": CONTRACT_VERSION, **payload}, ensure_ascii=False, indent=2))


def redact_command(command: list[str], prompt: str) -> list[str]:
    return ["<prompt>" if part == prompt else part for part in command]


def json_object(text: str) -> dict[str, Any] | None:
    stripped = text.strip()
    if not stripped:
        return None
    try:
        value = json.loads(stripped)
        if isinstance(value, dict):
            return value
    except json.JSONDecodeError:
        pass
    for line in reversed(stripped.splitlines()):
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


def json_events(text: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for line in text.splitlines():
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            events.append(value)
    return events


def nested_session_id(value: Any) -> str | None:
    if not isinstance(value, dict):
        return None
    for key in ("sessionID", "sessionId", "session_id", "conversation_id", "thread_id"):
        item = value.get(key)
        if isinstance(item, str) and item:
            return item
    for key in ("part", "session", "final", "result", "init"):
        nested = nested_session_id(value.get(key))
        if nested:
            return nested
    return None


def error_message(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("message", "error", "reason", "content"):
            found = error_message(value.get(key))
            if found:
                return found
        for key in ("data", "error"):
            found = error_message(value.get(key))
            if found:
                return found
    return str(value)


def parse_runner_output(
    runner: str,
    raw_out: str,
    raw_err: str,
    exit_code: int,
    previous_session: str | None,
) -> dict[str, Any]:
    session_id = previous_session
    response = ""
    error: str | None = None
    protocol_ok = True

    if runner == "antigravity":
        obj = json_object(raw_out)
        if not obj:
            protocol_ok = False
            error = "CLI did not return a JSON result"
        else:
            session_id = obj.get("conversation_id") or session_id
            response = str(obj.get("response") or "")
            if obj.get("status") != "SUCCESS":
                error = error_message(obj.get("error") or obj.get("status"))

    elif runner == "codex":
        messages: list[str] = []
        for event in json_events(raw_out):
            session_id = nested_session_id(event) or session_id
            event_type = event.get("type")
            if event_type == "item.completed":
                item = event.get("item") or {}
                if item.get("type") == "agent_message" and item.get("text"):
                    messages.append(str(item["text"]))
            elif event_type in ("turn.failed", "error"):
                error = error_message(event.get("error") or event.get("message")) or "Codex turn failed"
        response = messages[-1] if messages else ""
        protocol_ok = bool(session_id and (messages or error))

    elif runner == "opencode":
        chunks: list[str] = []
        for event in json_events(raw_out):
            session_id = nested_session_id(event) or session_id
            event_type = event.get("type")
            part = event.get("part") if isinstance(event.get("part"), dict) else {}
            if event_type == "text" and part.get("text"):
                chunks.append(str(part["text"]))
            elif event_type == "error":
                error = error_message(event.get("error") or event.get("message") or event)
        response = "".join(chunks)
        protocol_ok = bool(session_id and (chunks or error))

    status = (
        "completed"
        if exit_code == 0 and protocol_ok and not error and session_id and response.strip()
        else "failed"
    )
    if status == "failed":
        if not error:
            if not protocol_ok:
                error = "Runner returned an invalid or incomplete response"
            elif not session_id:
                error = "Runner did not return a session ID"
            elif not response.strip():
                error = "Runner returned an empty response"
            elif exit_code != 0:
                error = f"Runner exited with code {exit_code}"
            else:
                error = "Runner failed"
        stderr_detail = raw_err.strip()[-2000:]
        if stderr_detail and (not error or error not in stderr_detail):
            error = f"{error}\n{stderr_detail}" if error else stderr_detail
    return {
        "status": status,
        "session_id": session_id,
        "response": response,
        "error": error,
    }


def terminate_process(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
        proc.wait(timeout=3)
        return
    except (ProcessLookupError, subprocess.TimeoutExpired):
        pass
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except ProcessLookupError:
        pass


def execute_run(
    args: argparse.Namespace,
    state_dir: Path,
    config: dict[str, Any],
    *,
    require_enabled: bool = True,
) -> int:
    runner = canonical_runner(args.runner)
    if require_enabled and runner not in config.get("enabled_runners", []):
        raise DelegateError(f"Runner '{runner}' is not enabled; enable it with onboard or config")
    workspace = resolve_workspace(args.workspace)
    if args.timeout <= 0:
        raise DelegateError("--timeout must be greater than zero")
    model, model_source = resolve_runner_setting(
        runner,
        getattr(args, "model", None),
        getattr(args, "role_model", None),
        config.get("runner_models") or {},
        "--model",
    )
    effort, effort_source = resolve_runner_setting(
        runner,
        getattr(args, "effort", None),
        getattr(args, "role_effort", None),
        config.get("runner_efforts") or {},
        "--effort",
    )
    prompt_text = load_prompt_text(args)
    prompt = compose_prompt(prompt_text, workspace, args.mode, args.file or [])
    images = resolve_existing_files(args.image or [], workspace, "Image file")
    binary_info = detect_binary(runner, config)
    if not binary_info["installed"]:
        raise DelegateError(binary_info["error"] or f"Runner not installed: {runner}")
    command, stdin_input, env_updates = build_invocation(
        runner,
        binary_info["path"],
        workspace,
        prompt,
        args.session,
        args.mode,
        model=model,
        effort=effort,
        images=images,
        web_search=bool(getattr(args, "search", False)),
    )
    safe_command = redact_command(command, prompt)

    if args.dry_run:
        payload = {
            "status": "DRY_RUN",
            "runner": runner,
            "role": getattr(args, "resolved_role", None),
            "host": getattr(args, "resolved_host", None),
            "model": model,
            "model_source": model_source,
            "effort": effort,
            "effort_source": effort_source,
            "workspace": str(workspace),
            "mode": args.mode,
            "session_id": args.session,
            "images": images,
            "search": bool(getattr(args, "search", False)),
            "command": safe_command,
            "stdin": stdin_input is not None,
            "environment_overrides": env_updates,
        }
        emit(payload)
        return 0

    run_id = f"{dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:10]}"
    run_dir = state_dir / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    paths = {
        "prompt": run_dir / "prompt.txt",
        "stderr": run_dir / "stderr.log",
        "events": run_dir / "events.jsonl",
        "output": run_dir / "output.md",
        "result": run_dir / "result.json",
    }
    paths["prompt"].write_text(prompt, encoding="utf-8")
    started_at = now_iso()
    started = time.monotonic()
    raw_out = ""
    raw_err = ""
    exit_code = 1
    env = os.environ.copy()
    env.update(env_updates)
    if runner == "codex":
        codex_extra_path = Path(binary_info["path"]).parent.parent / "codex-path"
        if codex_extra_path.is_dir():
            current_path = env.get("PATH", "")
            env["PATH"] = f"{current_path}{os.pathsep}{codex_extra_path}" if current_path else str(codex_extra_path)

    popen_args: dict[str, Any] = {}
    if os.name == "posix":
        popen_args["start_new_session"] = True
    elif hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
        popen_args["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP

    try:
        proc = subprocess.Popen(
            command,
            cwd=str(workspace),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            **popen_args,
        )
        try:
            raw_out, raw_err = proc.communicate(input=stdin_input, timeout=args.timeout)
            exit_code = proc.returncode
        except subprocess.TimeoutExpired:
            terminate_process(proc)
            raw_out, raw_err = proc.communicate()
            exit_code = 124
            raw_err = f"{raw_err}\nTimeout expired after {args.timeout}s".strip()
    except OSError as exc:
        raw_err = str(exc)
        exit_code = 127

    raw_out = raw_out or ""
    raw_err = raw_err or ""
    paths["stderr"].write_text(raw_err, encoding="utf-8")
    paths["events"].write_text(raw_out, encoding="utf-8")
    parsed = parse_runner_output(runner, raw_out, raw_err, exit_code, args.session)
    elapsed = time.monotonic() - started
    finished_at = now_iso()

    markdown = f"## Summary ({runner})\n\n{parsed['response']}\n"
    if parsed["error"]:
        markdown += f"\n## Error\n\n```text\n{parsed['error']}\n```\n"
    paths["output"].write_text(markdown, encoding="utf-8")
    result = {
        **parsed,
        "exit_code": exit_code,
        "runner": runner,
        "role": getattr(args, "resolved_role", None),
        "host": getattr(args, "resolved_host", None),
        "model": model,
        "model_source": model_source,
        "effort": effort,
        "effort_source": effort_source,
        "workspace": str(workspace),
        "mode": args.mode,
        "resume_command": resume_command(
            runner,
            binary_info["path"],
            parsed["session_id"],
            source=binary_info.get("source"),
        ),
        "command": safe_command,
        "environment_overrides": env_updates,
        "output_path": str(paths["output"]),
        "result_path": str(paths["result"]),
        "events_path": str(paths["events"]),
        "raw_stdout_path": str(paths["events"]),
        "stderr_path": str(paths["stderr"]),
        "started_at": started_at,
        "finished_at": finished_at,
        "elapsed_seconds": round(elapsed, 3),
    }
    atomic_write_json(paths["result"], result)

    if parsed["status"] == "completed":
        return_code = 0
    else:
        return_code = exit_code if 0 < exit_code < 256 else 1
    if args.json:
        emit(result)
        return return_code
    print(f"status={parsed['status']}")
    print(f"session_id={parsed['session_id'] or ''}")
    print(f"runner={runner}")
    print(f"model={model or ''}")
    print(f"model_source={model_source}")
    print(f"effort={effort or ''}")
    print(f"effort_source={effort_source}")
    print(f"output_path={paths['output']}")
    print(f"result_path={paths['result']}")
    print(f"events_path={paths['events']}")
    print(f"elapsed={elapsed:.1f}s")
    return return_code


def cmd_run(args: argparse.Namespace, state_dir: Path) -> int:
    config = load_config(state_dir)
    if args.role:
        pending = resolve_role(args, config)
        if pending:
            exit_code, payload = pending
            emit(payload)
            return exit_code
    # Without a role, default to read-only to preserve lsf-ai-agent's safe boundary;
    # explicit --mode write or --role implement enables workspace edits.
    args.mode = args.mode or "read"
    if not (config.get("onboarded") and config.get("enabled_runners")):
        if args.runner:
            return execute_run(args, state_dir, config, require_enabled=False)
        payload = onboarding_payload(state_dir, config)
        payload["how_to_onboard"] = (
            "cli_delegate.py onboard --enable codex,antigravity,opencode --default-runner <runner|ask>"
        )
        emit(payload)
        return EXIT_NEEDS_ONBOARDING

    if not args.runner and not config.get("default_runner"):
        payload = {
            "status": "NEEDS_RUNNER_CHOICE",
            "enabled_runners": config.get("enabled_runners", []),
            "available_runners": {
                runner: detect_binary(runner, config)
                for runner in config.get("enabled_runners", [])
            },
            "message": "Choose a runner for this task or configure a default runner.",
        }
        emit(payload)
        return EXIT_NEEDS_RUNNER_CHOICE

    if not args.runner:
        args.runner = config["default_runner"]
    return execute_run(args, state_dir, config)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Delegate one task to a local CLI agent (codex / antigravity / opencode) for lsf-ai-agent"
    )
    parser.add_argument("--home", help="Override the lsf-ai-agent cli-delegate state directory")
    sub = parser.add_subparsers(dest="command", required=True)

    onboard = sub.add_parser("onboard", help="Scan and configure local CLI runners")
    onboard.add_argument("--scan", action="store_true", help="Read-only environment scan")
    onboard.add_argument("--enable", help="Comma-separated runner names or aliases (codex,antigravity,opencode)")
    onboard.add_argument("--default-runner", help="Default runner, or ask")

    config = sub.add_parser("config", help="Read or update runner configuration")
    config.add_argument("--set-enabled-runners")
    config.add_argument("--set-default-runner")
    config.add_argument("--set-bin", action="append", help="RUNNER=/path/to/executable")
    config.add_argument("--clear-bin", action="append", help="Runner whose configured path should be cleared")
    config.add_argument(
        "--set-model",
        action="append",
        help="RUNNER=<model|default>; save default model for a runner, or 'default' to clear",
    )
    config.add_argument(
        "--set-effort",
        action="append",
        help="RUNNER=<effort|default>; save default reasoning effort for a runner, or 'default' to clear",
    )
    config.add_argument(
        "--set-role",
        action="append",
        help="ROLE[@host]=<runner[:model][@effort]|host|hark|ask>; roles: review, critique, diagnose (two choices), implement",
    )

    models = sub.add_parser("models", help="List available model IDs for a local CLI runner")
    models.add_argument("--runner", required=True, help="Runner name or alias")
    models.add_argument(
        "--json",
        action="store_true",
        help="Print one JSON object instead of key=value lines",
    )

    run = sub.add_parser("run", help="Run or resume one delegated CLI task")
    run.add_argument("--prompt", help="Task prompt text")
    run.add_argument("--prompt-file", help="Path to UTF-8 text file containing the prompt")
    run.add_argument("--runner", help="codex / antigravity / opencode (or alias)")
    run.add_argument("--model", help="Model ID for this run; overrides saved runner default")
    run.add_argument("--effort", help="Reasoning effort or variant for this run; overrides saved runner default")
    run.add_argument("--workspace", default=os.getcwd())
    run.add_argument(
        "--mode",
        choices=("read", "write"),
        help="Defaults to read (or to the role's mode: write for implement, read for review/critique/diagnose)",
    )
    run.add_argument("--role", help="review, critique, diagnose or implement; picks the saved target and mode")
    run.add_argument("--role-slot", type=int, default=1, help="Which saved choice to use for diagnose (1 or 2)")
    run.add_argument("--host", help="Current host name (e.g. codex or antigravity) for host-conditional role routing")
    run.add_argument("--file", action="append", help="Relative or absolute entry file to inspect first")
    run.add_argument("--image", action="append", help="Image attachment (codex CLI only)")
    run.add_argument("--search", action="store_true", help="Enable live web search (codex CLI only)")
    run.add_argument("--session", help="Resume an existing session/conversation/thread ID on the same runner")
    run.add_argument("--timeout", type=int, default=DEFAULT_RUN_TIMEOUT)
    run.add_argument("--dry-run", action="store_true")
    run.add_argument(
        "--json",
        action="store_true",
        help="Print one JSON object (result, status payload or error) instead of key=value lines",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = build_parser()
    args = parser.parse_args(argv)
    state_dir = resolve_state_dir(args.home)
    try:
        if args.command == "onboard":
            return cmd_onboard(args, state_dir)
        if args.command == "config":
            return cmd_config(args, state_dir)
        if args.command == "models":
            return cmd_models(args, state_dir)
        if args.command == "run":
            return cmd_run(args, state_dir)
        raise DelegateError(f"Unknown command: {args.command}")
    except WebRedirectError as exc:
        if getattr(args, "json", False):
            emit(exc.to_payload())
        else:
            sys.stderr.write(f"[REDIRECT_WEB] {exc}\n")
        return EXIT_USE_HARK
    except DelegateError as exc:
        if getattr(args, "json", False):
            emit({"status": "ERROR", "error": str(exc)})
        else:
            sys.stderr.write(f"[ERROR] {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
