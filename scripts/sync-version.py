#!/usr/bin/env python3
"""Single-source-of-truth version synchronizer / 版本号单真源同步脚本.

Usage:
  python3 scripts/sync-version.py --check
  python3 scripts/sync-version.py --version 6.0.0b40
  python3 scripts/sync-version.py             # syncs all targets from pyproject.toml
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

DOC_TARGETS = [
    'README.md',
    'docs/ARCHITECTURE.md',
    'docs/DOCUMENT_STATUS.md',
    'docs/MCP_GUIDE.md',
    'docs/REFERENCE.md',
    'docs/USER_GUIDE.md',
    'docs/V5_CATALOG_GUIDE.md',
    'docs/V5_KNOWLEDGE_STORAGE_REFERENCE.md',
    'docs/V5_PLATFORM_GUIDE.md',
    'docs/V5_SERVICE_GUIDE.md',
]


def pep440_to_semver(version: str) -> str:
    match = re.fullmatch(r'(\d+\.\d+\.\d+)b(\d+)', version)
    if match:
        return f'{match.group(1)}-beta.{match.group(2)}'
    match = re.fullmatch(r'(\d+\.\d+\.\d+)a(\d+)', version)
    if match:
        return f'{match.group(1)}-alpha.{match.group(2)}'
    match = re.fullmatch(r'(\d+\.\d+\.\d+)rc(\d+)', version)
    if match:
        return f'{match.group(1)}-rc.{match.group(2)}'
    return version


def read_pyproject_version() -> str:
    text = (REPO_ROOT / 'pyproject.toml').read_text(encoding='utf-8')
    match = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    if not match:
        raise RuntimeError('Could not locate version in pyproject.toml')
    return match.group(1)


def sync_file(path: Path, transform, *, check: bool) -> bool:
    original = path.read_text(encoding='utf-8')
    updated = transform(original)
    if updated == original:
        return True
    if check:
        print(f'OUT OF SYNC: {path.relative_to(REPO_ROOT)}')
        return False
    path.write_text(updated, encoding='utf-8')
    print(f'UPDATED: {path.relative_to(REPO_ROOT)}')
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description='Synchronize Memory Center version across repo files.')
    parser.add_argument('--version', help='Target PEP 440 version (e.g. 6.0.0b40). Defaults to pyproject.toml.')
    parser.add_argument('--check', action='store_true', help='Fail if any target file is out of sync.')
    args = parser.parse_args()

    current = read_pyproject_version()
    target = args.version or current
    semver = pep440_to_semver(target)
    ok = True

    if args.version and not args.check:
        ok &= sync_file(
            REPO_ROOT / 'pyproject.toml',
            lambda s: re.sub(r'(?m)^version\s*=\s*"[^"]+"', f'version = "{target}"', s, count=1),
            check=False,
        )

    ok &= sync_file(
        REPO_ROOT / 'memory_center/__init__.py',
        lambda s: re.sub(r'(?m)^__version__\s*=\s*"[^"]+"', f'__version__ = "{target}"', s, count=1),
        check=args.check,
    )
    ok &= sync_file(
        REPO_ROOT / 'compose.yaml',
        lambda s: re.sub(r'(?m)^(\s*image:\s*memory-center:)[^\s]+', rf'\g<1>{target}', s, count=1),
        check=args.check,
    )

    for rel in ('frontend/package.json', 'frontend/package-lock.json'):
        def _update_pkg(s: str, ver: str = semver, is_lock: bool = rel.endswith('lock.json')) -> str:
            data = json.loads(s)
            data['version'] = ver
            if is_lock and isinstance(data.get('packages'), dict) and '' in data['packages']:
                data['packages']['']['version'] = ver
            return json.dumps(data, indent=2, ensure_ascii=False) + '\n'
        ok &= sync_file(REPO_ROOT / rel, _update_pkg, check=args.check)

    if current != target:
        for rel in DOC_TARGETS:
            p = REPO_ROOT / rel
            if p.is_file():
                ok &= sync_file(p, lambda s: s.replace(current, target), check=args.check)
    elif args.check:
        for rel in DOC_TARGETS:
            p = REPO_ROOT / rel
            if p.is_file():
                text = p.read_text(encoding='utf-8')
                if target not in text:
                    print(f'OUT OF SYNC (missing {target}): {rel}')
                    ok = False

    if not ok:
        return 1
    print(f'Version synchronized at {target} ({semver}).')
    return 0


if __name__ == '__main__':
    sys.exit(main())
