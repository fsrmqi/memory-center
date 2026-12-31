"""源码扫描与资源预算限制 / Source scanning and index budget limits.

Extracted from ``platform/jobs.py`` so directory traversal and budget policies can
be tested, reasoned about, and reused independently from job orchestration.
"""
from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path

from memory_center.core.foundation.catalog import CatalogError

_SKIP = {
    '.git', '.memory-center', '.project-ai', '.claude', '.codex', '.idea', 'node_modules', 'target',
    'build', 'dist', '__pycache__', '.venv', 'venv', 'vendor',
}
_EXTENSIONS = {
    '.java', '.py', '.go', '.ts', '.tsx', '.js', '.jsx', '.vue', '.kt', '.rs', '.c', '.h',
    '.cpp', '.cs', '.mjs', '.cjs', '.pyi', '.md', '.txt', '.yaml', '.yml', '.json', '.toml',
    '.xml', '.properties', '.sql',
}
_IGNORED_DIST_DIRS = frozenset({
    'dist', 'dist-stage', 'dist-prod', 'dist-dev', 'dist-test', 'dist-build', 'dist-ssr',
})
_GENERATED_ARTIFACT_SUFFIXES = (
    '.min.js', '.min.mjs', '.min.cjs', '.min.css', '.bundle.js', '.js.map', '.css.map',
)


@dataclass(frozen=True)
class IndexLimits:
    """索引资源软上限。

    默认所有限制为 0（关闭）；显式设置正数后，超过配置上限的任务以
    ``INDEX_BUDGET_EXCEEDED`` 有序失败并给出批准方式，而不是静默截断索引范围。
    设置 ``MEMORY_CENTER_ALLOW_LARGE_INDEX=1`` 表示已确认机器资源充足，完整索引。
    ``memory_limit_bytes`` 与 ``timeout_seconds`` 默认 0，表示不施加额外约束。
    """

    max_files: int = 0
    max_total_bytes: int = 0
    max_file_bytes: int = 0
    allow_large: bool = False
    memory_limit_bytes: int = 0
    timeout_seconds: int = 0

    @classmethod
    def from_env(cls, env=None) -> IndexLimits:
        source = os.environ if env is None else env

        def integer(name: str, default: int) -> int:
            raw = str(source.get(name, '') or '').strip()
            try:
                value = int(raw)
            except ValueError:
                return default
            return value if value > 0 else default

        return cls(
            max_files=integer('MEMORY_CENTER_INDEX_MAX_FILES', 0),
            max_total_bytes=integer('MEMORY_CENTER_INDEX_MAX_TOTAL_MB', 0) * 1024 ** 2,
            max_file_bytes=integer('MEMORY_CENTER_INDEX_MAX_FILE_MB', 0) * 1024 ** 2,
            allow_large=str(source.get('MEMORY_CENTER_ALLOW_LARGE_INDEX', '') or '').strip() == '1',
            memory_limit_bytes=integer('MEMORY_CENTER_INDEX_MEMORY_LIMIT_MB', 0) * 1024 ** 2,
            timeout_seconds=integer('MEMORY_CENTER_INDEX_TIMEOUT_SECONDS', 0),
        )

    def describe(self, files: int, total_bytes: int) -> str:
        return (
            f'文件 {files}/{self.max_files}，累计 {total_bytes // (1024 ** 2)} MiB/'
            f'{self.max_total_bytes // (1024 ** 2)} MiB'
        )


def is_ignored_dir_name(name: str) -> bool:
    return name in _SKIP or name in _IGNORED_DIST_DIRS or name.startswith('.')


def is_generated_artifact_name(name: str) -> bool:
    lower = name.lower()
    return lower.endswith(_GENERATED_ARTIFACT_SUFFIXES)


def source_files_with_stats(root, *, on_directory=None):
    """使用 ``os.scandir`` 迭代源码文件及其 ``stat_result``，跳过符号链接且避免逐目录重复 resolve。"""
    root_path = Path(root)
    stack = [str(root_path)]
    while stack:
        current = stack.pop()
        if on_directory is not None:
            on_directory(current)
        try:
            if not stat.S_ISDIR(os.lstat(current).st_mode):
                raise CatalogError('SOURCE_CHANGED', '源码目录在扫描期间发生变化')
            with os.scandir(current) as it:
                entries = list(it)
        except OSError as exc:
            raise CatalogError('SOURCE_CHANGED', '无法完整扫描源码目录，保留当前索引') from exc
        subdirs = []
        file_entries = []
        for entry in entries:
            name = entry.name
            if name.startswith('.'):
                continue
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if not is_ignored_dir_name(name):
                        subdirs.append((name, entry.path))
                    continue
            except OSError as exc:
                raise CatalogError('SOURCE_CHANGED', '文件状态不可用，保留当前索引') from exc
            if is_generated_artifact_name(name):
                continue
            dot = name.rfind('.')
            if dot == -1 or name[dot:].lower() not in _EXTENSIONS:
                continue
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError as exc:
                raise CatalogError('SOURCE_CHANGED', '文件状态不可用，保留当前索引') from exc
            if not stat.S_ISREG(st.st_mode):
                continue
            file_entries.append((name, Path(entry.path), st))
        subdirs.sort(key=lambda item: item[0], reverse=True)
        for _name, sub_path in subdirs:
            stack.append(sub_path)
        file_entries.sort(key=lambda item: item[0])
        for _name, path, st in file_entries:
            yield path, st


def source_files(root, *, on_directory=None):
    for path, _st in source_files_with_stats(root, on_directory=on_directory):
        yield path


def scan_source_files_with_stats(root, limits: IndexLimits, progress=None, *, on_directory=None, iter_files=None):
    """扫描已登记源码范围并复用 ``os.scandir`` 获得的 stat 结果，避免后续哈希阶段重复 stat。"""
    files, file_stats, total, oversized = [], {}, 0, ''
    walker = source_files_with_stats if iter_files is None else iter_files
    for path, st in walker(root, on_directory=on_directory):
        size = st.st_size
        files.append(path)
        file_stats[str(path)] = st
        total += size
        if progress:
            progress('scanning', len(files), None, 'files')
        if not oversized and limits.max_file_bytes and size > limits.max_file_bytes:
            oversized = path.relative_to(root).as_posix()
        if limits.allow_large:
            continue
        if (oversized or (limits.max_files and len(files) > limits.max_files)
                or (limits.max_total_bytes and total > limits.max_total_bytes)):
            detail = limits.describe(len(files), total)
            if oversized:
                detail += f'，单文件超过 {limits.max_file_bytes // (1024 ** 2)} MiB：{oversized}'
            raise CatalogError(
                'INDEX_BUDGET_EXCEEDED',
                f'源码规模超过索引软上限（{detail}）。确认机器资源充足后设置 '
                'MEMORY_CENTER_ALLOW_LARGE_INDEX=1 重新索引；未发布任何索引，上一代索引仍可读取。',
            )
    return files, file_stats


def scan_source_files(root, limits: IndexLimits, progress=None, *, on_directory=None):
    """扫描已登记源码范围，超过软上限且未显式批准时失败。"""
    files, _stats = scan_source_files_with_stats(root, limits, progress, on_directory=on_directory)
    return files
