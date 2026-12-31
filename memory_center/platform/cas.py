"""内容寻址缓存键原语 / Content-addressable cache key primitive (Bazel/Salsa style).

Combines source content digest, parser implementation version, and normalized
configuration digest into one deterministic key so incremental reuse can never
mix outputs across parser upgrades or config changes.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any


def digest_mapping(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, default=str)
    return hashlib.sha256(encoded.encode('utf-8')).hexdigest()


def cas_key(content_sha256: str, parser_version: str, config: Any = None, *, namespace: str = 'parse') -> str:
    """Return a deterministic SHA-256 cache key for derived indexing artifacts."""
    cfg_digest = digest_mapping(config or {})
    material = f'cas:v1|{namespace}|{parser_version}|{cfg_digest}|{content_sha256}'
    return hashlib.sha256(material.encode('utf-8')).hexdigest()
