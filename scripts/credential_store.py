"""Store this skill's API keys in the current user's Windows credential vault."""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import getpass
import json
import os
import sys

PROVIDERS = {
    "t8star": {
        "env": "T8STAR_API_KEY",
        "target": "LSF-Gemini-Agent:T8Star",
        "comment": "LSF Gemini via ai.t8star.org",
        "user": "T8Star API",
        "label": "T8Star",
    },
    "openai": {
        "env": "OPENAI_API_KEY",
        "target": "LSF-AI-Agent:OpenAI",
        "comment": "LSF AI Agent OpenAI / Codex Image API",
        "user": "OpenAI API",
        "label": "OpenAI",
    },
}

TARGET = PROVIDERS["t8star"]["target"]


class CredentialError(Exception):
    pass


class CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


def provider_spec(provider: str = "t8star") -> dict[str, str]:
    if provider not in PROVIDERS:
        raise CredentialError("未知凭据提供方；支持 t8star 或 openai")
    return PROVIDERS[provider]


def vault(provider: str = "t8star"):
    spec = provider_spec(provider)
    if os.name != "nt":
        raise CredentialError(f"此凭据入口仅支持 Windows；其他平台使用进程环境变量 {spec['env']}")
    lib = ctypes.WinDLL("advapi32", use_last_error=True)
    lib.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIALW), wintypes.DWORD]
    lib.CredWriteW.restype = wintypes.BOOL
    lib.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                            ctypes.POINTER(ctypes.POINTER(CREDENTIALW))]
    lib.CredReadW.restype = wintypes.BOOL
    lib.CredFree.argtypes = [ctypes.c_void_p]
    lib.CredFree.restype = None
    return lib


def save_key(value: str, provider: str = "t8star") -> None:
    spec = provider_spec(provider)
    value = value.strip()
    if not value or len(value.encode("utf-8")) > 2560 or any(c.isspace() for c in value):
        raise CredentialError("密钥为空或格式无效")
    encoded = value.encode("utf-8")
    blob = (ctypes.c_ubyte * len(encoded)).from_buffer_copy(encoded)
    cred = CREDENTIALW(
        Type=1,
        TargetName=spec["target"],
        Comment=spec["comment"],
        CredentialBlobSize=len(encoded),
        CredentialBlob=blob,
        Persist=2,
        UserName=spec["user"],
    )
    try:
        if not vault(provider).CredWriteW(ctypes.byref(cred), 0):
            raise CredentialError("Windows 凭据管理器保存失败")
    finally:
        ctypes.memset(blob, 0, len(encoded))


def read_key(provider: str = "t8star") -> str:
    spec = provider_spec(provider)
    explicit = os.environ.get(spec["env"], "").strip()
    if explicit:
        return explicit
    pointer = ctypes.POINTER(CREDENTIALW)()
    lib = vault(provider)
    if not lib.CredReadW(spec["target"], 1, 0, ctypes.byref(pointer)):
        hint = "--provider openai --set" if provider != "t8star" else "--set"
        raise CredentialError(f"尚未设置 {spec['label']} 密钥；运行 credential_store.py {hint} 安全输入，或设置环境变量 {spec['env']}")
    try:
        cred = pointer.contents
        value = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize).decode("utf-8")
        if not value.strip():
            raise CredentialError("保存的密钥为空")
        return value
    finally:
        lib.CredFree(pointer)


def has_key(provider: str = "t8star") -> tuple[bool, str | None]:
    spec = provider_spec(provider)
    if os.environ.get(spec["env"], "").strip():
        return True, f"env:{spec['env']}"
    try:
        read_key(provider)
        return True, f"windows_credential_manager:{spec['target']}"
    except CredentialError:
        return False, None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=sorted(PROVIDERS), default="t8star")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--set", action="store_true", help="隐藏输入并写入 Windows 凭据管理器")
    mode.add_argument("--status", action="store_true", help="仅检查凭据是否可读")
    try:
        args = parser.parse_args(argv)
        spec = provider_spec(args.provider)
        if args.set:
            save_key(getpass.getpass(f"{spec['label']} API key (hidden): "), args.provider)
        # Confirm readable without printing the key, prefix, length or fingerprint.
        read_key(args.provider)
        _, source = has_key(args.provider)
        print(json.dumps({
            "ok": True,
            "provider": args.provider,
            "credential_store": "Windows Credential Manager",
            "target": spec["target"],
            "env_var": spec["env"],
            "source": source,
            "key_present": True,
        }, ensure_ascii=False))
        return 0
    except (CredentialError, UnicodeError, EOFError, SystemExit) as exc:
        if isinstance(exc, SystemExit):
            return int(exc.code) if isinstance(exc.code, int) else 1
        print(json.dumps({"ok": False, "error": "凭据操作失败；密钥未回显"}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
