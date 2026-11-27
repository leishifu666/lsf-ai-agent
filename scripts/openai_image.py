#!/usr/bin/env python3
"""Programmatic OpenAI / Codex Image API client for LSF AI Agent.

Defaults to the fast GPT Image 2.6 model (`gpt-image-2.6-flare`) at 2K resolution.
Uses Python stdlib for HTTPS requests (with Pillow for actual pixel/Alpha verification)
and never performs automatic paid retries.
"""
from __future__ import annotations

import argparse
import base64
import datetime
import email.utils
import getpass
import io
import json
import math
import os
from pathlib import Path
import re
import socket
import sys
import time
import urllib.error
from urllib.parse import urlsplit
import urllib.request
import uuid

from credential_store import CredentialError, has_key, provider_spec, read_key, save_key

BASE_URL = "https://api.openai.com/v1"
CREDENTIAL_PROVIDER = "openai"
DEFAULT_OUTPUT_DIR_ENV = "LSF_IMAGE_OUTPUT_DIR"
DEFAULT_INITIAL_BUDGET_USD = 100.0
BILLING_DASHBOARD_URL = "https://platform.openai.com/settings/organization/billing/overview"

# OpenAI published standard token rates (USD per 1M tokens) for gpt-image-2.6 (verified 2026-11).
PRICING_USD_PER_1M = {
    "text_input": 5.0,
    "cached_text_input": 1.25,
    "image_input": 8.0,
    "cached_image_input": 2.0,
    "image_output": 30.0,
}

MODELS = (
    "gpt-image-2.6-flare",
    "gpt-image-2.6-sunburst",
)
DEFAULT_MODEL = "gpt-image-2.6-flare"
PRECISION_MODEL = "gpt-image-2.6-sunburst"

RESOLUTIONS = ("1K", "2K", "4K")
DEFAULT_RESOLUTION = "2K"
DEFAULT_ASPECT_RATIO = "1:1"
SCENES = ("normal", "simple")
DEFAULT_SCENE = "normal"
SCENE_DEFAULTS: dict[str, dict[str, str]] = {
    "normal": {"quality": "high", "complexity": "high"},
    "simple": {"quality": "medium", "complexity": "medium"},
}
QUALITIES = ("auto", "low", "medium", "high", "xhigh", "max")
DEFAULT_QUALITY = SCENE_DEFAULTS[DEFAULT_SCENE]["quality"]
COMPLEXITIES = ("low", "medium", "high")
DEFAULT_COMPLEXITY = SCENE_DEFAULTS[DEFAULT_SCENE]["complexity"]
OUTPUT_FORMATS = ("png", "jpeg", "webp", "gif", "svg")
DEFAULT_OUTPUT_FORMAT = "png"
BACKGROUNDS = ("auto", "opaque", "transparent")
DEFAULT_BACKGROUND = "auto"
MODERATIONS = ("auto", "low")
DEFAULT_MODERATION = "auto"

# Every preset obeys OpenAI GPT Image 2.6 constraints:
# - width and height divisible by 16
# - max edge <= 3840
# - 655,360 <= width * height <= 8,294,400 (3840 * 2160)
# - aspect ratio between 1:3 and 3:1
SIZE_PRESETS: dict[str, dict[str, str]] = {
    "1K": {
        "1:1": "1024x1024",
        "16:9": "1344x768",
        "9:16": "768x1344",
        "4:3": "1152x864",
        "3:4": "864x1152",
        "3:2": "1536x1024",
        "2:3": "1024x1536",
        "5:4": "1120x896",
        "4:5": "896x1120",
        "21:9": "1680x720",
    },
    "2K": {
        "1:1": "2048x2048",
        "16:9": "2048x1152",
        "9:16": "1152x2048",
        "4:3": "2048x1536",
        "3:4": "1536x2048",
        "3:2": "2064x1376",
        "2:3": "1376x2064",
        "5:4": "2080x1664",
        "4:5": "1664x2080",
        "21:9": "2352x1008",
    },
    "4K": {
        "1:1": "2880x2880",
        "16:9": "3840x2160",
        "9:16": "2160x3840",
        "4:3": "3264x2448",
        "3:4": "2448x3264",
        "3:2": "3504x2336",
        "2:3": "2336x3504",
        "5:4": "3200x2560",
        "4:5": "2560x3200",
        "21:9": "3696x1584",
    },
}
ASPECT_RATIOS = tuple(SIZE_PRESETS["2K"].keys())

MIN_PIXELS = 655_360
MAX_PIXELS = 3840 * 2160  # 8,294,400
MAX_EDGE = 3840
EXPERIMENTAL_EDGE_THRESHOLD = 2560
EXPERIMENTAL_PIXEL_THRESHOLD = 2560 * 1440  # 3,686,400
MAX_IMAGE_BYTES = 50 * 1024 * 1024
MAX_REFERENCE_IMAGES = 16
MAX_RESPONSE_BYTES = 120 * 1024 * 1024
MAX_PROMPT_BYTES = 128 * 1024

SENSITIVE_FILENAMES = {
    "密钥.txt", "oauth_creds.json", "google_accounts.json",
    "credentials.json", "api_key", "api_key.txt", "auth.json",
}
SENSITIVE_SUFFIXES = {".pem", ".key", ".p12", ".pfx"}


class ImageApiError(Exception):
    def __init__(self, message: str, *, status: str = "failed", http_status: int | None = None,
                 retry_after: float | None = None):
        super().__init__(message)
        self.status = status
        self.http_status = http_status
        self.retry_after = retry_after


def emit(value: dict) -> None:
    print(json.dumps(value, ensure_ascii=False), flush=True)


def windows_proxy() -> str | None:
    if os.name != "nt":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
            if not winreg.QueryValueEx(key, "ProxyEnable")[0]:
                return None
            return str(winreg.QueryValueEx(key, "ProxyServer")[0])
    except OSError:
        return None


def proxy_settings() -> dict[str, str]:
    proxies = urllib.request.getproxies_environment()
    if any(proxies.get(name) for name in ("http", "https", "all")):
        if proxies.get("all"):
            proxies.setdefault("https", proxies["all"])
        return proxies
    configured = windows_proxy()
    if not configured:
        return proxies
    entries = dict(item.split("=", 1) for item in configured.split(";") if "=" in item)
    for scheme in ("http", "https"):
        value = entries.get(scheme) if entries else configured
        if not value:
            continue
        proxy = value.strip() if "://" in value else "http://" + value.strip()
        parsed = urlsplit(proxy)
        try:
            if parsed.scheme not in ("http", "https") or not parsed.hostname or not parsed.port:
                continue
        except ValueError:
            continue
        proxies[scheme] = proxy
    return proxies


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward Authorization headers to a redirected destination.
        return None


def parse_size(size: str) -> tuple[int, int] | None:
    if size == "auto":
        return None
    match = re.fullmatch(r"([1-9][0-9]{2,3})x([1-9][0-9]{2,3})", size)
    if not match:
        raise ImageApiError("size 必须是 WIDTHxHEIGHT 像素格式（如 2048x1152）或 auto")
    width, height = int(match.group(1)), int(match.group(2))
    if width % 16 != 0 or height % 16 != 0:
        raise ImageApiError("OpenAI GPT Image 尺寸宽高必须均为 16 的倍数")
    if width > MAX_EDGE or height > MAX_EDGE:
        raise ImageApiError(f"单边像素不能超过 {MAX_EDGE}")
    pixels = width * height
    if pixels < MIN_PIXELS or pixels > MAX_PIXELS:
        raise ImageApiError(f"总像素必须在 {MIN_PIXELS}～{MAX_PIXELS} 之间（最高 4K / 3840x2160）")
    ratio = width / height
    if ratio < (1 / 3) - 1e-9 or ratio > 3 + 1e-9:
        raise ImageApiError("自定义尺寸宽高比必须在 1:3 到 3:1 之间")
    return width, height


def resolve_size(resolution: str = DEFAULT_RESOLUTION, aspect_ratio: str = DEFAULT_ASPECT_RATIO,
                 size: str | None = None) -> dict:
    if size is not None:
        dims = parse_size(size)
        return {
            "size": size,
            "width": dims[0] if dims else None,
            "height": dims[1] if dims else None,
            "resolution": "custom" if dims else "auto",
            "aspect_ratio": None,
            "experimental_resolution": bool(dims and max(dims) > EXPERIMENTAL_EDGE_THRESHOLD),
        }
    if resolution not in RESOLUTIONS:
        raise ImageApiError(f"不支持的分辨率档位：{resolution}；可选 {', '.join(RESOLUTIONS)}")
    if aspect_ratio not in SIZE_PRESETS[resolution]:
        raise ImageApiError(f"不支持的比例：{aspect_ratio}；可选 {', '.join(ASPECT_RATIOS)}，或使用 --size WIDTHxHEIGHT")
    resolved = SIZE_PRESETS[resolution][aspect_ratio]
    width, height = parse_size(resolved)
    return {
        "size": resolved,
        "width": width,
        "height": height,
        "resolution": resolution,
        "aspect_ratio": aspect_ratio,
        "experimental_resolution": max(width, height) > EXPERIMENTAL_EDGE_THRESHOLD,
    }


def validate_options(
    *,
    model: str = DEFAULT_MODEL,
    resolution: str = DEFAULT_RESOLUTION,
    aspect_ratio: str = DEFAULT_ASPECT_RATIO,
    size: str | None = None,
    scene: str = DEFAULT_SCENE,
    quality: str | None = None,
    complexity: str | None = None,
    output_format: str = DEFAULT_OUTPUT_FORMAT,
    output_compression: int | None = None,
    background: str = DEFAULT_BACKGROUND,
    moderation: str = DEFAULT_MODERATION,
    n: int = 1,
    has_images: bool = False,
    has_mask: bool = False,
) -> dict:
    if model not in MODELS:
        raise ImageApiError(f"仅支持 GPT Image 2.6 系列模型：{', '.join(MODELS)}；收到：{model}")
    if scene not in SCENES:
        raise ImageApiError(f"不支持的画面档位：{scene}；可选 {', '.join(SCENES)}")
    resolved_quality = quality if quality is not None else SCENE_DEFAULTS[scene]["quality"]
    if resolved_quality not in QUALITIES:
        raise ImageApiError(f"不支持的质量档位：{resolved_quality}；可选 {', '.join(QUALITIES)}")
    if complexity is None:
        complexity = SCENE_DEFAULTS[scene]["complexity"]
    if complexity not in COMPLEXITIES:
        raise ImageApiError(f"不支持的 complexity：{complexity}；可选 {', '.join(COMPLEXITIES)}")
    if output_format not in OUTPUT_FORMATS:
        raise ImageApiError(f"不支持的输出格式：{output_format}；可选 {', '.join(OUTPUT_FORMATS)}")
    if background not in BACKGROUNDS:
        raise ImageApiError(f"不支持的 background：{background}；可选 {', '.join(BACKGROUNDS)}")
    if background == "transparent" and output_format not in ("png", "webp"):
        raise ImageApiError("background=transparent 要求 output_format 为 png 或 webp")
    if moderation not in MODERATIONS:
        raise ImageApiError(f"不支持的 moderation：{moderation}；可选 {', '.join(MODERATIONS)}")
    if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= 10:
        raise ImageApiError("n 必须是 1～10 的整数")
    if output_format in ("gif", "svg") and n != 1:
        raise ImageApiError("gif 和 svg 输出固定要求 n=1")
    if output_compression is not None:
        if output_format not in ("jpeg", "webp"):
            raise ImageApiError("output_compression 仅在 output_format 为 jpeg 或 webp 时可用")
        if isinstance(output_compression, bool) or not isinstance(output_compression, int) or not 0 <= output_compression <= 100:
            raise ImageApiError("output_compression 必须是 0～100 的整数")
    if has_mask and not has_images:
        raise ImageApiError("--mask 必须配合至少一张 --image 参考图使用")
    size_info = resolve_size(resolution=resolution, aspect_ratio=aspect_ratio, size=size)
    return {
        "model": model,
        "scene": scene,
        "size": size_info["size"],
        "requested_width": size_info["width"],
        "requested_height": size_info["height"],
        "resolution": size_info["resolution"],
        "aspect_ratio": size_info["aspect_ratio"],
        "experimental_resolution": size_info["experimental_resolution"],
        "quality": resolved_quality,
        "complexity": complexity,
        "output_format": output_format,
        "output_compression": output_compression,
        "background": background,
        "moderation": moderation,
        "n": n,
    }


def check_secret_text(value: str, key: str = "") -> None:
    if not key:
        try:
            key = read_key(CREDENTIAL_PROVIDER)
        except CredentialError:
            key = ""
    if key and key in value:
        raise ImageApiError("提示词包含当前 OpenAI API 密钥；已阻止发送")


def check_safe_input_path(path: Path) -> Path:
    resolved = path.resolve(strict=True)
    if not resolved.is_file():
        raise ImageApiError(f"输入路径不是文件：{path}")
    name = resolved.name.lower()
    if name.startswith(".env") or name in SENSITIVE_FILENAMES or resolved.suffix.lower() in SENSITIVE_SUFFIXES:
        raise ImageApiError("拒绝读取敏感配置或凭据文件")
    return resolved


def inspect_raster_bytes(data: bytes) -> dict:
    from PIL import Image
    with Image.open(io.BytesIO(data)) as image:
        image.load()
        fmt, width, height, mode = image.format, image.width, image.height, image.mode
        has_alpha = "A" in image.getbands() or "transparency" in image.info
        histogram = image.convert("RGBA").getchannel("A").histogram() if has_alpha else None
        nonzero = [i for i, count in enumerate(histogram or []) if count]
        return {
            "format": fmt,
            "width": width,
            "height": height,
            "color_mode": mode,
            "has_alpha_channel": has_alpha,
            "alpha_range": [min(nonzero), max(nonzero)] if nonzero else None,
            "transparent_pixels": histogram[0] if histogram else 0,
            "semi_transparent_pixels": sum(histogram[1:255]) if histogram else 0,
        }


def load_reference_image(path: Path, *, mask: bool = False) -> tuple[str, str, bytes, dict]:
    resolved = check_safe_input_path(path)
    data = resolved.read_bytes()
    if len(data) > MAX_IMAGE_BYTES:
        raise ImageApiError("单张参考图或遮罩超过 50 MB 上限")
    try:
        details = inspect_raster_bytes(data)
    except Exception as exc:
        raise ImageApiError(f"无法解析参考图：{resolved.name}") from exc
    mime = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}.get(details["format"])
    if not mime:
        raise ImageApiError("参考图仅支持真实 PNG、JPEG 或 WebP 格式")
    if mask and mime != "image/png":
        raise ImageApiError("遮罩 --mask 必须是带透明通道的 PNG 图片")
    return resolved.name, mime, data, details


def build_multipart(fields: dict[str, object], images: list[tuple[str, str, bytes]],
                    mask: tuple[str, str, bytes] | None = None,
                    image_field: str = "image[]") -> tuple[bytes, str]:
    boundary = "lsf-openai-" + uuid.uuid4().hex
    chunks: list[bytes] = []
    for name, value in fields.items():
        if value is None:
            continue
        if not re.fullmatch(r"[A-Za-z0-9_]+", name):
            raise ImageApiError("非法表单参数名")
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        chunks.extend([
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"),
            text.encode("utf-8"),
            b"\r\n",
        ])
    for idx, (filename, mime, data) in enumerate(images):
        ext = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}[mime]
        safe_name = f"reference-{idx}.{ext}"
        chunks.extend([
            f'--{boundary}\r\nContent-Disposition: form-data; name="{image_field}"; filename="{safe_name}"\r\nContent-Type: {mime}\r\n\r\n'.encode("utf-8"),
            data,
            b"\r\n",
        ])
    if mask is not None:
        _, mime, data = mask
        chunks.extend([
            f'--{boundary}\r\nContent-Disposition: form-data; name="mask"; filename="mask.png"\r\nContent-Type: {mime}\r\n\r\n'.encode("utf-8"),
            data,
            b"\r\n",
        ])
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def parse_retry_after(header_value: str) -> float | None:
    if not header_value:
        return None
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", header_value.strip()):
        return float(header_value.strip())
    try:
        dt = email.utils.parsedate_to_datetime(header_value)
        if dt.tzinfo is not None:
            return max(0.0, (dt - datetime.datetime.now(datetime.timezone.utc)).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return None
    return None


def classify_http_error(code: int, body: object = None, retry_after: float | None = None) -> ImageApiError:
    error = body.get("error", {}) if isinstance(body, dict) else {}
    error = error if isinstance(error, dict) else {}
    err_code = str(error.get("code", "") or "")
    err_type = str(error.get("type", "") or "")
    err_param = str(error.get("param", "") or "")
    text = f"{err_code} {err_type} {error.get('message', '')}".lower()
    if code == 401:
        return ImageApiError("OpenAI API 密钥无效或已失效；请检查 OPENAI_API_KEY 或 Windows 凭据管理器", http_status=code)
    if code == 403:
        if "organization" in text or "verif" in text:
            return ImageApiError("OpenAI 拒绝访问（HTTP 403）：请检查账号组织验证（Organization Verification）与模型权限", http_status=code)
        return ImageApiError("OpenAI 拒绝访问（HTTP 403）：请检查密钥权限、组织或地区代理", http_status=code)
    if code == 429:
        if "insufficient_quota" in text or "quota" in text or "billing" in text:
            return ImageApiError("OpenAI API 额度或余额不足（HTTP 429）；不自动重试，请检查 $100 额度余额", http_status=code, retry_after=retry_after)
        return ImageApiError("OpenAI API 触发速率限制（HTTP 429）；不自动重试", http_status=code, retry_after=retry_after)
    if 300 <= code < 400:
        return ImageApiError(f"OpenAI 接口返回重定向（HTTP {code}）；已阻止转发凭据", http_status=code)
    if code == 400:
        if "content_policy" in text or "moderation" in text or "safety" in text:
            return ImageApiError("请求触发 OpenAI 内容安全审核（HTTP 400）；不自动重试", http_status=code)
        detail = f"（code={err_code or err_type or 'bad_request'}" + (f", param={err_param}" if err_param else "") + "）"
        return ImageApiError(f"OpenAI 拒绝请求参数（HTTP 400）{detail}；请核对模型、尺寸与参数组合", http_status=code)
    if code == 404:
        return ImageApiError("OpenAI 未找到该模型或接口（HTTP 404）；请用 doctor 核对账号可见型号", http_status=code)
    status = "unknown" if code >= 500 else "failed"
    return ImageApiError(f"OpenAI API 未完成请求（HTTP {code}）；结果未知，不自动重试以免重复计费", status=status, http_status=code)


def decode_b64_image(value: object) -> bytes:
    if not isinstance(value, str) or not value.strip():
        raise ImageApiError("OpenAI 返回的 b64_json 字段为空或格式无效")
    if value.startswith("data:"):
        if not re.match(r"^data:image/[^;,]+;base64,", value):
            raise ImageApiError("不支持的 data URI 图片格式")
        value = value.split(",", 1)[1]
    try:
        return base64.b64decode(value, validate=True)
    except (ValueError, base64.binascii.Error) as exc:
        raise ImageApiError("OpenAI 返回了无效的 base64 图片数据") from exc


def safe_usage(raw_usage: object) -> dict:
    if not isinstance(raw_usage, dict):
        return {}
    result: dict[str, object] = {}
    for key in ("input_tokens", "output_tokens", "total_tokens"):
        if isinstance(raw_usage.get(key), int) and not isinstance(raw_usage.get(key), bool):
            result[key] = raw_usage[key]
    for detail_key in ("input_tokens_details", "output_tokens_details"):
        details = raw_usage.get(detail_key)
        if isinstance(details, dict):
            clean: dict[str, object] = {}
            for k, v in details.items():
                if isinstance(v, int) and not isinstance(v, bool):
                    clean[k] = v
                elif isinstance(v, dict):
                    nested = {nk: nv for nk, nv in v.items() if isinstance(nv, int) and not isinstance(nv, bool)}
                    if nested:
                        clean[k] = nested
            if clean:
                result[detail_key] = clean
    return result


def default_ledger_path() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else (Path.home() / ".cache")
    return root / "lsf-ai-agent" / "openai_image_ledger.json"


def calculate_cost(usage: dict) -> dict:
    input_tokens = usage.get("input_tokens")
    output_tokens = usage.get("output_tokens")
    if not isinstance(input_tokens, int) and not isinstance(output_tokens, int):
        return {
            "cost_available": False,
            "this_call_usd": None,
            "breakdown_usd": {},
            "pricing_basis": "openai_published_token_rates_2026_11",
        }
    total_in = input_tokens if isinstance(input_tokens, int) else 0
    total_out = output_tokens if isinstance(output_tokens, int) else 0
    details = usage.get("input_tokens_details") if isinstance(usage.get("input_tokens_details"), dict) else {}
    text_in = details.get("text_tokens") if isinstance(details.get("text_tokens"), int) else None
    image_in = details.get("image_tokens") if isinstance(details.get("image_tokens"), int) else None
    cached_details = details.get("cached_tokens_details") if isinstance(details.get("cached_tokens_details"), dict) else {}
    cached_text = cached_details.get("text_tokens") if isinstance(cached_details.get("text_tokens"), int) else 0
    cached_image = cached_details.get("image_tokens") if isinstance(cached_details.get("image_tokens"), int) else 0
    if cached_text == 0 and cached_image == 0 and isinstance(details.get("cached_tokens"), int):
        flat_cached = max(0, details["cached_tokens"])
        if text_in is not None:
            cached_text = min(flat_cached, text_in)
            cached_image = min(flat_cached - cached_text, image_in or 0)
        else:
            cached_text = min(flat_cached, total_in)

    if text_in is None and image_in is None:
        uncached_text = max(0, total_in - cached_text)
        uncached_image = 0
        extra_text = 0
    else:
        t_val = max(0, text_in or 0)
        i_val = max(0, image_in or 0)
        cached_text = min(max(0, cached_text), t_val)
        cached_image = min(max(0, cached_image), i_val)
        uncached_text = t_val - cached_text
        uncached_image = i_val - cached_image
        extra_text = max(0, total_in - t_val - i_val)

    text_in_usd = ((uncached_text + extra_text) * PRICING_USD_PER_1M["text_input"]
                   + cached_text * PRICING_USD_PER_1M["cached_text_input"]) / 1_000_000
    image_in_usd = (uncached_image * PRICING_USD_PER_1M["image_input"]
                    + cached_image * PRICING_USD_PER_1M["cached_image_input"]) / 1_000_000
    image_out_usd = (max(0, total_out) * PRICING_USD_PER_1M["image_output"]) / 1_000_000
    total_usd = round(text_in_usd + image_in_usd + image_out_usd, 6)
    return {
        "cost_available": True,
        "this_call_usd": total_usd,
        "breakdown_usd": {
            "text_input": round(text_in_usd, 6),
            "image_input": round(image_in_usd, 6),
            "image_output": round(image_out_usd, 6),
        },
        "pricing_basis": "openai_published_token_rates_2026_11",
    }


def load_ledger(ledger_path: Path | None = None) -> dict:
    path = ledger_path or default_ledger_path()
    now_iso = datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict) and isinstance(data.get("calibrated_balance_usd"), (int, float)):
                data.setdefault("spent_since_calibration_usd", 0.0)
                data.setdefault("call_count", 0)
                data.setdefault("calibrated_at", now_iso)
                data.setdefault("history", [])
                return data
        except (ValueError, OSError):
            pass
    return {
        "currency": "USD",
        "calibrated_balance_usd": DEFAULT_INITIAL_BUDGET_USD,
        "spent_since_calibration_usd": 0.0,
        "call_count": 0,
        "calibrated_at": now_iso,
        "history": [],
    }


def save_ledger(ledger: dict, ledger_path: Path | None = None) -> Path:
    path = ledger_path or default_ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


def set_budget(balance_usd: float, ledger_path: Path | None = None) -> dict:
    if not math.isfinite(balance_usd) or balance_usd < 0:
        raise ImageApiError("余额必须是非负有限数字")
    now_iso = datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")
    existing = load_ledger(ledger_path)
    ledger = {
        "currency": "USD",
        "calibrated_balance_usd": round(float(balance_usd), 6),
        "spent_since_calibration_usd": 0.0,
        "call_count": 0,
        "calibrated_at": now_iso,
        "history": existing.get("history", [])[-50:],
    }
    path = save_ledger(ledger, ledger_path)
    return budget_summary(ledger, path)


def budget_summary(ledger: dict, path: Path) -> dict:
    calibrated = float(ledger["calibrated_balance_usd"])
    spent = round(float(ledger["spent_since_calibration_usd"]), 6)
    remaining = round(max(0.0, calibrated - spent), 6)
    return {
        "ok": True,
        "provider": "openai_image",
        "currency": "USD",
        "calibrated_balance_usd": round(calibrated, 4),
        "spent_since_calibration_usd": round(spent, 4),
        "remaining_estimated_usd": round(remaining, 4),
        "call_count": int(ledger.get("call_count", 0)),
        "calibrated_at": ledger.get("calibrated_at"),
        "ledger_file": str(path),
        "balance_source": "local_ledger_estimate",
        "billing_dashboard_url": BILLING_DASHBOARD_URL,
        "note": "OpenAI 不对 sk-proj 项目 Key 提供实时余额查询 API；此余额为本地记账估算，如与其他工具共用额度可随时用 budget --set <当前余额> 校准。",
    }


def record_billing(
    *,
    usage: dict,
    model: str,
    mode: str,
    size: str,
    quality: str,
    n: int,
    ledger_path: Path | None = None,
) -> dict:
    cost_info = calculate_cost(usage)
    path = ledger_path or default_ledger_path()
    ledger = load_ledger(path)
    this_call = cost_info["this_call_usd"]
    if this_call is not None:
        ledger["spent_since_calibration_usd"] = round(float(ledger["spent_since_calibration_usd"]) + this_call, 6)
        ledger["call_count"] = int(ledger.get("call_count", 0)) + 1
        history = list(ledger.get("history", []))
        history.append({
            "at": datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds"),
            "model": model,
            "mode": mode,
            "size": size,
            "quality": quality,
            "n": n,
            "usage": usage,
            "cost_usd": this_call,
        })
        ledger["history"] = history[-200:]
        save_ledger(ledger, path)
    calibrated = float(ledger["calibrated_balance_usd"])
    spent = round(float(ledger["spent_since_calibration_usd"]), 6)
    remaining = round(max(0.0, calibrated - spent), 6)
    in_tok = usage.get("input_tokens")
    out_tok = usage.get("output_tokens")
    if this_call is not None:
        tok_part = f"（输入 {in_tok:,} / 输出 {out_tok:,} tokens）" if isinstance(in_tok, int) and isinstance(out_tok, int) else ""
        footer = (
            f"本次估算扣费：约 ${this_call:.4f}{tok_part}｜"
            f"账户本地估算余额：约 ${remaining:.4f} / ${calibrated:.2f}"
            "（OpenAI 项目 Key 无实时余额查询接口，以 platform.openai.com 账单为准，可用 budget --set 校准）"
        )
    else:
        footer = (
            f"本次扣费：接口未返回 usage token，暂无法自动计算｜"
            f"账户本地估算余额：约 ${remaining:.4f} / ${calibrated:.2f}"
            "（请以 platform.openai.com 账单为准）"
        )
    return {
        "currency": "USD",
        "cost_available": cost_info["cost_available"],
        "this_call_usd": round(this_call, 6) if this_call is not None else None,
        "breakdown_usd": cost_info["breakdown_usd"],
        "pricing_basis": cost_info["pricing_basis"],
        "calibrated_balance_usd": round(calibrated, 4),
        "spent_since_calibration_usd": round(spent, 4),
        "remaining_estimated_usd": round(remaining, 4),
        "balance_source": "local_ledger_estimate",
        "ledger_file": str(path),
        "billing_dashboard_url": BILLING_DASHBOARD_URL,
        "footer": footer,
    }


def default_output_dir() -> Path:
    configured = os.environ.get(DEFAULT_OUTPUT_DIR_ENV, "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path.cwd()


def resolve_output_paths(
    *,
    output: Path | None,
    output_dir: Path | None,
    model: str,
    ext: str,
    count: int,
    overwrite: bool,
    create_dir: bool = True,
) -> list[Path]:
    ext = ext.lstrip(".").lower()
    if ext == "jpeg":
        ext = "jpg"
    if output is not None:
        if output.exists() and output.is_dir():
            base_dir = output
            output = None
        else:
            if create_dir:
                output.parent.mkdir(parents=True, exist_ok=True)
            if count == 1:
                paths = [output]
            else:
                stem = output.stem
                suffix = output.suffix or f".{ext}"
                paths = [output.parent / f"{stem}_{i}{suffix}" for i in range(1, count + 1)]
            if not overwrite:
                for path in paths:
                    if path.exists():
                        raise ImageApiError(f"输出文件已存在：{path}；请换文件名或加 --overwrite")
            return paths
    base_dir = output_dir if output_dir is not None else default_output_dir()
    if create_dir:
        base_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    token = uuid.uuid4().hex[:6]
    paths = [
        base_dir / (f"{model}_{stamp}_{token}.{ext}" if count == 1 else f"{model}_{stamp}_{token}_{i}.{ext}")
        for i in range(1, count + 1)
    ]
    return paths


def inspect_saved_output(data: bytes, expected_format: str, requested_width: int | None,
                         requested_height: int | None) -> dict:
    if expected_format == "svg":
        text = data.decode("utf-8", errors="replace").lstrip()
        if "<svg" not in text[:1024].lower():
            raise ImageApiError("返回内容不是有效 SVG")
        return {
            "format": "SVG",
            "bytes": len(data),
            "width": None,
            "height": None,
            "size_matched": None,
        }
    details = inspect_raster_bytes(data)
    size_matched = None
    if requested_width is not None and requested_height is not None:
        size_matched = (details["width"] == requested_width and details["height"] == requested_height)
    return {
        **details,
        "bytes": len(data),
        "size_matched": size_matched,
    }


def build_request_fields(prompt: str, options: dict) -> dict[str, object]:
    fields: dict[str, object] = {
        "model": options["model"],
        "prompt": prompt,
        "n": options["n"],
        "size": options["size"],
        "quality": options["quality"],
        "output_format": options["output_format"],
        "background": options["background"],
        "moderation": options["moderation"],
    }
    if options["complexity"] is not None:
        fields["complexity"] = options["complexity"]
    if options["output_compression"] is not None:
        fields["output_compression"] = options["output_compression"]
    return fields


class OpenAIImageClient:
    def __init__(self, key: str | None = None):
        try:
            self._key = key if key is not None else read_key(CREDENTIAL_PROVIDER)
        except CredentialError as exc:
            raise ImageApiError(str(exc)) from exc
        if not self._key or "\r" in self._key or "\n" in self._key:
            raise ImageApiError("OpenAI API 密钥无效")
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler(proxy_settings()),
            NoRedirect(),
        )

    def _open_bytes(self, url: str, *, body: bytes | None = None, headers: dict[str, str] | None = None,
                    timeout: float = 180.0, send_auth: bool = False) -> bytes:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ImageApiError("只允许通过 HTTPS 访问 OpenAI API 或下载资源")
        req_headers = dict(headers or {})
        if send_auth:
            if parsed.hostname != "api.openai.com":
                raise ImageApiError("凭据仅允许发送到 api.openai.com")
            req_headers["Authorization"] = "Bearer " + self._key
        req = urllib.request.Request(
            url,
            data=body,
            headers=req_headers,
            method="POST" if body is not None else "GET",
        )
        try:
            with self.opener.open(req, timeout=timeout) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise ImageApiError("API 响应超过大小限制；不自动重试")
                return raw
        except urllib.error.HTTPError as exc:
            retry_after = parse_retry_after(exc.headers.get("Retry-After", "")) if exc.headers else None
            try:
                err_body = json.loads(exc.read(65536))
            except (ValueError, UnicodeError, OSError):
                err_body = None
            finally:
                exc.close()
            raise classify_http_error(exc.code, err_body, retry_after=retry_after) from None
        except (TimeoutError, socket.timeout):
            raise ImageApiError("本轮 API 请求超时；服务端可能仍在执行或计费，不自动重试", status="unknown") from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise ImageApiError("本轮 API 连接超时；不自动重试", status="unknown") from None
            raise ImageApiError("无法连接 OpenAI HTTPS API；请检查网络或代理设置", status="unknown") from None
        except OSError:
            raise ImageApiError("API 连接中断；结果未知，不自动重试", status="unknown") from None

    def request_json(self, path: str, *, body: bytes | None = None, content_type: str | None = None,
                     timeout: float = 180.0) -> dict:
        if path not in ("/models", "/images/generations", "/images/edits"):
            raise ImageApiError("仅允许访问已核对的 OpenAI 模型与图片接口")
        headers = {"Accept": "application/json"}
        if content_type:
            headers["Content-Type"] = content_type
        raw = self._open_bytes(BASE_URL + path, body=body, headers=headers, timeout=timeout, send_auth=True)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeError) as exc:
            raise ImageApiError("API 响应不是合法 UTF-8 JSON；结果未知，不自动重试", status="unknown") from exc
        if not isinstance(data, dict):
            raise ImageApiError("API 返回无效 JSON 结构；结果未知", status="unknown")
        if "error" in data:
            raise classify_http_error(200, data)
        return data

    def doctor(self, timeout: float = 30.0) -> dict:
        payload = self.request_json("/models", timeout=timeout)
        items = payload.get("data")
        if not isinstance(items, list):
            raise ImageApiError("模型列表响应格式无效")
        visible = {item["id"] for item in items if isinstance(item, dict) and isinstance(item.get("id"), str)}
        supported_status = {model: (model in visible) for model in MODELS}
        if not supported_status[DEFAULT_MODEL]:
            raise ImageApiError(f"当前账号模型列表中未看到默认模型 {DEFAULT_MODEL}；请确认组织权限与 API 额度")
        _, source = has_key(CREDENTIAL_PROVIDER)
        return {
            "ok": True,
            "provider": "openai_image",
            "base_url": BASE_URL,
            "credential_source": source,
            "default_model": DEFAULT_MODEL,
            "models_visible": supported_status,
            "check": "model_list_only",
            "generation_verified": False,
        }

    def generate(
        self,
        *,
        prompt: str,
        options: dict,
        image_paths: list[Path],
        mask_path: Path | None,
        output: Path | None,
        output_dir: Path | None,
        overwrite: bool,
        timeout: float,
        ledger_path: Path | None = None,
    ) -> dict:
        if not isinstance(prompt, str) or not prompt.strip():
            raise ImageApiError("提示词不能为空")
        if len(prompt.encode("utf-8")) > MAX_PROMPT_BYTES:
            raise ImageApiError("提示词超过长度上限")
        check_secret_text(prompt, self._key)
        if len(image_paths) > MAX_REFERENCE_IMAGES:
            raise ImageApiError(f"参考图最多支持 {MAX_REFERENCE_IMAGES} 张")

        loaded_images = [load_reference_image(p, mask=False) for p in image_paths]
        loaded_mask = load_reference_image(mask_path, mask=True) if mask_path else None
        fields = build_request_fields(prompt, options)
        output_paths = resolve_output_paths(
            output=output,
            output_dir=output_dir,
            model=options["model"],
            ext=options["output_format"],
            count=options["n"],
            overwrite=overwrite,
        )

        started = time.monotonic()
        if loaded_images:
            path = "/images/edits"
            multipart_images = [(name, mime, data) for name, mime, data, _ in loaded_images]
            multipart_mask = (loaded_mask[0], loaded_mask[1], loaded_mask[2]) if loaded_mask else None
            body, content_type = build_multipart(fields, multipart_images, multipart_mask)
        else:
            path = "/images/generations"
            body = json.dumps(fields, ensure_ascii=False).encode("utf-8")
            content_type = "application/json"

        response = self.request_json(path, body=body, content_type=content_type, timeout=timeout)
        items = response.get("data")
        if not isinstance(items, list) or len(items) != options["n"]:
            raise ImageApiError("OpenAI 返回的图片数量与请求不符；不自动重试")

        saved_files: list[dict] = []
        all_sizes_matched = True
        for item, target_path in zip(items, output_paths):
            if not isinstance(item, dict):
                raise ImageApiError("OpenAI 返回的图片条目格式无效")
            if item.get("b64_json"):
                image_bytes = decode_b64_image(item["b64_json"])
            elif item.get("url"):
                # Never attach Authorization when downloading an output image URL.
                image_bytes = self._open_bytes(str(item["url"]), timeout=timeout, send_auth=False)
            else:
                raise ImageApiError("OpenAI 未返回 b64_json 或 url 图片数据")
            if len(image_bytes) > MAX_RESPONSE_BYTES:
                raise ImageApiError("解码后的图片超过大小限制")
            inspection = inspect_saved_output(
                image_bytes,
                expected_format=options["output_format"],
                requested_width=options["requested_width"],
                requested_height=options["requested_height"],
            )
            if inspection.get("size_matched") is False:
                all_sizes_matched = False
            target_path.write_bytes(image_bytes)
            saved_files.append({
                "path": str(target_path.resolve()),
                **inspection,
            })

        cleaned_usage = safe_usage(response.get("usage"))
        billing = record_billing(
            usage=cleaned_usage,
            model=options["model"],
            mode="edit" if loaded_images else "generate",
            size=options["size"],
            quality=options["quality"],
            n=options["n"],
            ledger_path=ledger_path,
        )
        return {
            "ok": True,
            "provider": "openai_image",
            "endpoint": BASE_URL + path,
            "mode": "edit" if loaded_images else "generate",
            "model": options["model"],
            "requested": {
                "scene": options["scene"],
                "size": options["size"],
                "resolution": options["resolution"],
                "aspect_ratio": options["aspect_ratio"],
                "quality": options["quality"],
                "complexity": options["complexity"],
                "output_format": options["output_format"],
                "output_compression": options["output_compression"],
                "background": options["background"],
                "moderation": options["moderation"],
                "n": options["n"],
                "experimental_resolution": options["experimental_resolution"],
            },
            "reference_image_count": len(loaded_images),
            "mask_used": loaded_mask is not None,
            "all_sizes_matched": all_sizes_matched,
            "images": saved_files,
            "usage": cleaned_usage,
            "billing": billing,
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }

    def close(self) -> None:
        self._key = ""


def defaults_summary() -> dict:
    present, source = has_key(CREDENTIAL_PROVIDER)
    spec = provider_spec(CREDENTIAL_PROVIDER)
    return {
        "ok": True,
        "provider": "openai_image",
        "base_url": BASE_URL,
        "default_model": DEFAULT_MODEL,
        "precision_model": PRECISION_MODEL,
        "supported_models": list(MODELS),
        "default_resolution": DEFAULT_RESOLUTION,
        "default_aspect_ratio": DEFAULT_ASPECT_RATIO,
        "default_size": SIZE_PRESETS[DEFAULT_RESOLUTION][DEFAULT_ASPECT_RATIO],
        "default_scene": DEFAULT_SCENE,
        "scene_presets": SCENE_DEFAULTS,
        "default_quality": DEFAULT_QUALITY,
        "default_complexity": DEFAULT_COMPLEXITY,
        "default_output_format": DEFAULT_OUTPUT_FORMAT,
        "default_background": DEFAULT_BACKGROUND,
        "default_moderation": DEFAULT_MODERATION,
        "default_output_dir": str(default_output_dir()),
        "size_presets": SIZE_PRESETS,
        "credential_env": spec["env"],
        "credential_target": spec["target"],
        "key_present": present,
        "credential_source": source,
    }


def read_prompt_input(prompt: str | None, prompt_file: Path | None) -> str:
    if prompt is not None and prompt_file is not None:
        raise ImageApiError("--prompt 与 --prompt-file 不能同时指定")
    if prompt_file is not None:
        resolved = check_safe_input_path(prompt_file)
        return resolved.read_text(encoding="utf-8-sig")
    if prompt is not None:
        return prompt
    if sys.stdin.isatty():
        raise ImageApiError("请通过 --prompt、--prompt-file 或 stdin 提供提示词")
    return sys.stdin.read()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("defaults", help="显示默认生图配置、2K 尺寸表与凭据状态")
    sub.add_parser("route", help="defaults 的别名")

    auth = sub.add_parser("auth", help="设置或检查 OpenAI API 密钥（Windows 凭据管理器 / OPENAI_API_KEY）")
    auth_mode = auth.add_mutually_exclusive_group(required=True)
    auth_mode.add_argument("--set", action="store_true")
    auth_mode.add_argument("--status", action="store_true")

    doc = sub.add_parser("doctor", help="核对代理、凭据与 /v1/models 可见性（不产生生图费用）")
    doc.add_argument("--timeout", type=float, default=30.0)

    budget = sub.add_parser("budget", help="查看或校准本地 $100 额度账本（OpenAI 项目 Key 无实时余额查询接口）")
    budget_mode = budget.add_mutually_exclusive_group(required=True)
    budget_mode.add_argument("--status", action="store_true", help="查看当前本地估算余额与累计消耗")
    budget_mode.add_argument("--set", type=float, metavar="USD", help="按 platform.openai.com 实际余额校准本地账本（美元）")
    budget.add_argument("--ledger-file", type=Path, default=None, help="自定义账本 JSON 路径")

    gen = sub.add_parser("generate", help="调用 OpenAI / Codex 生图或改图接口（默认 gpt-image-2.6-flare + 2K）")
    gen.add_argument("--prompt", type=str, help="生图或改图提示词")
    gen.add_argument("--prompt-file", type=Path, help="UTF-8 提示词文件路径")
    gen.add_argument("--image", dest="images", action="append", default=[], type=Path,
                     help="参考图路径（可重复，最多 16 张；提供时自动走 /images/edits）")
    gen.add_argument("--mask", type=Path, help="局部重绘透明 PNG 遮罩路径（需配合 --image）")
    gen.add_argument("--model", choices=MODELS, default=DEFAULT_MODEL,
                     help=f"默认 {DEFAULT_MODEL}（快速模型）；精细构图可选 {PRECISION_MODEL}")
    gen.add_argument("--resolution", choices=RESOLUTIONS, default=DEFAULT_RESOLUTION,
                     help=f"分辨率档位，默认 {DEFAULT_RESOLUTION}")
    gen.add_argument("--aspect-ratio", choices=ASPECT_RATIOS, default=DEFAULT_ASPECT_RATIO,
                     help=f"比例预设，默认 {DEFAULT_ASPECT_RATIO}")
    gen.add_argument("--size", type=str, default=None,
                     help="显式像素尺寸 WIDTHxHEIGHT（须为 16 的倍数）或 auto；指定时覆盖 --resolution 与 --aspect-ratio")
    gen.add_argument("--scene", choices=SCENES, default=DEFAULT_SCENE,
                     help="画面档位：normal（默认一般画面：quality=high, complexity=high）；simple（简单画面：quality=medium, complexity=medium）")
    gen.add_argument("--quality", choices=QUALITIES, default=None,
                     help="显式覆盖渲染质量；未传时由 --scene 决定（一般 high，简单画面 medium）")
    gen.add_argument("--complexity", choices=COMPLEXITIES, default=None,
                     help="显式覆盖 2.6 构图规划复杂度；未传时 2.6 由 --scene 决定（一般 high，简单画面 medium）")
    gen.add_argument("--output-format", choices=OUTPUT_FORMATS, default=DEFAULT_OUTPUT_FORMAT,
                     help=f"输出格式，默认 {DEFAULT_OUTPUT_FORMAT}")
    gen.add_argument("--output-compression", type=int, default=None,
                     help="仅 jpeg/webp 可用（0~100）")
    gen.add_argument("--background", choices=BACKGROUNDS, default=DEFAULT_BACKGROUND,
                     help=f"背景模式，默认 {DEFAULT_BACKGROUND}")
    gen.add_argument("--moderation", choices=MODERATIONS, default=DEFAULT_MODERATION,
                     help=f"审核宽松度，默认 {DEFAULT_MODERATION}")
    gen.add_argument("--n", type=int, default=1, help="单次生成张数（1~10，默认 1）")
    gen.add_argument("--output", type=Path, default=None, help="指定输出文件路径或目录")
    gen.add_argument("--output-dir", type=Path, default=None, help="输出目录（默认当前目录，或由环境变量 LSF_IMAGE_OUTPUT_DIR 指定）")
    gen.add_argument("--overwrite", action="store_true", help="允许覆盖同名输出文件")
    gen.add_argument("--timeout", type=float, default=180.0, help="单次请求超时秒数（默认 180）")
    gen.add_argument("--ledger-file", type=Path, default=None, help="自定义本地费用账本路径")
    gen.add_argument("--dry-run", action="store_true", help="仅做本地参数校验并预览请求，不发起网络调用、不扣费")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    client: OpenAIImageClient | None = None
    try:
        args = parser.parse_args(argv)
        if args.command in ("defaults", "route"):
            emit(defaults_summary())
            return 0
        if args.command == "auth":
            spec = provider_spec(CREDENTIAL_PROVIDER)
            if args.set:
                save_key(getpass.getpass("OpenAI API key (hidden): "), CREDENTIAL_PROVIDER)
            read_key(CREDENTIAL_PROVIDER)
            _, source = has_key(CREDENTIAL_PROVIDER)
            emit({
                "ok": True,
                "provider": CREDENTIAL_PROVIDER,
                "credential_store": "Windows Credential Manager",
                "target": spec["target"],
                "env_var": spec["env"],
                "source": source,
                "key_present": True,
            })
            return 0
        if args.command == "budget":
            if args.set is not None:
                emit(set_budget(args.set, args.ledger_file))
            else:
                path = args.ledger_file or default_ledger_path()
                emit(budget_summary(load_ledger(path), path))
            return 0
        if not math.isfinite(args.timeout) or args.timeout <= 0:
            raise ImageApiError("超时必须是有限正数")
        if args.command == "doctor":
            client = OpenAIImageClient()
            emit(client.doctor(timeout=args.timeout))
            return 0
        if args.command == "generate":
            prompt = read_prompt_input(args.prompt, args.prompt_file)
            if not prompt.strip():
                raise ImageApiError("提示词不能为空")
            if len(prompt.encode("utf-8")) > MAX_PROMPT_BYTES:
                raise ImageApiError("提示词超过长度上限")
            options = validate_options(
                model=args.model,
                resolution=args.resolution,
                aspect_ratio=args.aspect_ratio,
                size=args.size,
                scene=args.scene,
                quality=args.quality,
                complexity=args.complexity,
                output_format=args.output_format,
                output_compression=args.output_compression,
                background=args.background,
                moderation=args.moderation,
                n=args.n,
                has_images=bool(args.images),
                has_mask=args.mask is not None,
            )
            if args.dry_run:
                check_secret_text(prompt)
                if len(args.images) > MAX_REFERENCE_IMAGES:
                    raise ImageApiError(f"参考图最多支持 {MAX_REFERENCE_IMAGES} 张")
                ref_info = [
                    {"file": str(p), "width": details["width"], "height": details["height"], "format": details["format"]}
                    for p in args.images
                    for _, _, _, details in [load_reference_image(p, mask=False)]
                ]
                mask_info = None
                if args.mask is not None:
                    _, _, _, details = load_reference_image(args.mask, mask=True)
                    mask_info = {"file": str(args.mask), "width": details["width"], "height": details["height"], "format": details["format"]}
                output_paths = resolve_output_paths(
                    output=args.output,
                    output_dir=args.output_dir,
                    model=options["model"],
                    ext=options["output_format"],
                    count=options["n"],
                    overwrite=args.overwrite,
                    create_dir=False,
                )
                present, source = has_key(CREDENTIAL_PROVIDER)
                endpoint_path = "/images/edits" if args.images else "/images/generations"
                emit({
                    "ok": True,
                    "dry_run": True,
                    "provider": "openai_image",
                    "endpoint": BASE_URL + endpoint_path,
                    "mode": "edit" if args.images else "generate",
                    "key_present": present,
                    "credential_source": source,
                    "payload_preview": build_request_fields(prompt, options),
                    "reference_images": ref_info,
                    "mask": mask_info,
                    "planned_outputs": [str(p) for p in output_paths],
                    "experimental_resolution": options["experimental_resolution"],
                })
                return 0
            client = OpenAIImageClient()
            result = client.generate(
                prompt=prompt,
                options=options,
                image_paths=args.images,
                mask_path=args.mask,
                output=args.output,
                output_dir=args.output_dir,
                overwrite=args.overwrite,
                timeout=args.timeout,
                ledger_path=args.ledger_file,
            )
            emit(result)
            return 0
        return 1
    except (ImageApiError, CredentialError, OSError, ValueError) as exc:
        if isinstance(exc, ImageApiError):
            payload = {"ok": False, "status": exc.status, "error": str(exc)}
            if exc.http_status is not None:
                payload["http_status"] = exc.http_status
            if exc.retry_after is not None:
                payload["retry_after_seconds"] = round(exc.retry_after, 3)
        elif isinstance(exc, CredentialError):
            payload = {"ok": False, "status": "failed", "error": str(exc)}
        else:
            payload = {"ok": False, "status": "failed", "error": "输入或文件路径无效；请检查编码、格式与权限"}
        emit(payload)
        return 1
    except KeyboardInterrupt:
        emit({"ok": False, "status": "unknown", "error": "本轮已取消；服务端可能仍在执行或计费，不自动重试"})
        return 130
    finally:
        if client:
            client.close()


if __name__ == "__main__":
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    raise SystemExit(main())
