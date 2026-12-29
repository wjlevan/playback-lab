"""Deterministic JSON, digest and schema-version helpers."""

import hashlib
import json
import re
from pathlib import Path

from runner.errors import ValidationError

COMPARATOR_VERSION = "0.1.0"
SCHEMA_VERSION = "1.0"
SUPPORTED_MAJOR = 1
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
VERSION_RE = re.compile(r"^(\d+)\.(\d+)$")


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def pretty_json(obj):
    return json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def sha256_bytes(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def check_schema_version(value, where):
    if not isinstance(value, str):
        raise ValidationError(f"{where}: schema_version must be a string")
    match = VERSION_RE.fullmatch(value)
    if not match:
        raise ValidationError(f"{where}: invalid schema_version {value!r}")
    major = int(match.group(1))
    if major != SUPPORTED_MAJOR:
        raise ValidationError(
            f"{where}: unsupported schema_version {value!r} "
            f"(supported major {SUPPORTED_MAJOR})"
        )


def require(condition, message):
    if not condition:
        raise ValidationError(message)


def require_str(value, where):
    if not isinstance(value, str) or not value:
        raise ValidationError(f"{where}: expected a non-empty string")
    return value


def require_int(value, where, minimum=None):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{where}: expected an integer")
    if minimum is not None and value < minimum:
        raise ValidationError(f"{where}: expected integer >= {minimum}")
    return value


def require_digest(value, where):
    if not isinstance(value, str) or not DIGEST_RE.fullmatch(value):
        raise ValidationError(f"{where}: expected digest 'sha256:<64 lowercase hex>'")
    return value


def load_json_file(path, where):
    path = Path(path)
    if not path.is_file():
        raise ValidationError(f"{where}: broken reference; file not found")
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValidationError(f"{where}: cannot read file: {exc}") from exc
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"{where}: invalid JSON: {exc}") from exc
    if not isinstance(obj, dict):
        raise ValidationError(f"{where}: expected a JSON object")
    return obj


def resolve_inside(base, relative, where):
    base = Path(base).resolve()
    if not isinstance(relative, str) or not relative or "\x00" in relative:
        raise ValidationError(f"{where}: expected a non-empty relative path")
    rel_path = Path(relative)
    if rel_path.is_absolute():
        raise ValidationError(f"{where}: path must be relative, not absolute")
    target = (base / rel_path).resolve()
    try:
        target.relative_to(base)
    except ValueError as exc:
        raise ValidationError(f"{where}: path escapes the pair directory") from exc
    if not target.is_file():
        raise ValidationError(f"{where}: broken reference; file not found")
    return target
