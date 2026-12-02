"""Strict JSON wire codec for the shared reference-execution contracts (A2.1).

Decoding rules (consolidated contract proposal, section 3):
  * UTF-8 without BOM; invalid UTF-8 is rejected;
  * duplicate object keys are rejected before any model validation;
  * floats, exponents, NaN and Infinity are rejected (no non-integer JSON numbers);
  * strings (including object keys) may not contain U+0000 or unpaired surrogates;
  * integers must lie within +/- (2**53 - 1) so every consumer can represent them exactly.
A wire record is never silently repaired: any violation raises ``WireError`` with a stable ``code``.

Canonical encoding is ``somnia-cjson-v1``, identical to ``somnia.export_verify.canonical_json``:
``json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)``, UTF-8, no trailing
newline. Equality of two documents is decided on these canonical bytes after strict decoding and typed
validation. The SHA-256 of canonical bytes is a *document commitment*; it is distinct from the D035 export digest
(which canonicalizes a SkillSetExport under its own rule) and must never be substituted for one.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

MAX_SAFE_INT = 2**53 - 1
CANONICALIZATION = "somnia-cjson-v1"

M = TypeVar("M", bound=BaseModel)


class WireError(ValueError):
    """A wire record violates the strict decoding rules. ``code`` is a stable, text-free reason."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def _reject_float(text: str) -> Any:
    raise WireError("non_integer_number", text[:32])


def _reject_constant(text: str) -> Any:
    raise WireError("non_finite_number", text)


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise WireError("duplicate_key", key[:64])
        out[key] = value
    return out


def _check_text(s: str) -> None:
    if "\x00" in s:
        raise WireError("nul_in_text")
    try:
        s.encode("utf-8")
    except UnicodeEncodeError as exc:  # unpaired surrogate from a \\ud8xx escape
        raise WireError("unpaired_surrogate") from exc


def _check_values(value: Any) -> None:
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, int):
        if not -MAX_SAFE_INT <= value <= MAX_SAFE_INT:
            raise WireError("integer_out_of_range")
        return
    if isinstance(value, str):
        _check_text(value)
        return
    if isinstance(value, list):
        for item in value:
            _check_values(item)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            _check_text(key)
            _check_values(item)
        return
    raise WireError("unsupported_type", type(value).__name__)


def loads_strict(data: bytes) -> Any:
    """Decode wire bytes into plain JSON values under the strict rules above."""
    if not isinstance(data, (bytes, bytearray)):
        raise WireError("not_bytes")
    if data[:3] == b"\xef\xbb\xbf":
        raise WireError("byte_order_mark")
    try:
        text = bytes(data).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise WireError("invalid_utf8") from exc
    try:
        value = json.loads(text, object_pairs_hook=_pairs, parse_float=_reject_float,
                           parse_constant=_reject_constant)
    except WireError:
        raise
    except (ValueError, RecursionError) as exc:
        raise WireError("malformed_json") from exc
    _check_values(value)
    return value


def canonical_bytes(value: Any) -> bytes:
    """somnia-cjson-v1 bytes of plain JSON values (floats are refused, never formatted)."""
    _check_values(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def document_digest(value: Any) -> str:
    return sha256_hex(canonical_bytes(value))


def model_bytes(model: BaseModel) -> bytes:
    """Canonical bytes of a typed contract model (every field present, nulls explicit)."""
    return canonical_bytes(model.model_dump(mode="json"))


def model_digest(model: BaseModel) -> str:
    return sha256_hex(model_bytes(model))


def parse_model(cls: type[M], data: bytes) -> M:
    """Strictly decode ``data`` and validate it as ``cls``. Raises WireError (code ``invalid_document`` for a
    model violation) -- never returns a repaired record."""
    loads_strict(data)  # duplicate keys, floats, NUL, surrogates, range: before any model validation
    try:
        return cls.model_validate_json(bytes(data), strict=True)
    except ValidationError as exc:
        raise WireError("invalid_document", str(exc.errors(include_url=False, include_input=False))[:2000]) from exc
