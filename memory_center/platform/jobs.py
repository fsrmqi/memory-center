"""持久任务目录与有界子进程；取消不发布 generation。"""
import asyncio
import hashlib
import multiprocessing
import os
import shutil
import signal
import stat
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import yaml

from memory_center.core.foundation.catalog import CatalogError
from memory_center.core.indexing.language_registry import get_language_spec_for_extension
from memory_center.platform.database import Database, PostgresCatalog
from memory_center.platform.diagnostics import failure_receipt
from memory_center.platform.embedding_cache import (
    EmbeddingCache,
)
from memory_center.platform.embedding_cache import (
    configured_budget_bytes as configured_embedding_budget_bytes,
)
from memory_center.platform.embeddings import (
    Embedder,
    EmbeddingCancelled,
)
from memory_center.platform.embeddings import (
    configured_concurrency as configured_embedding_concurrency,
)
from memory_center.platform.knowledge import Knowledge
from memory_center.platform.parse_cache import (
    JAVA_NAMESPACE,
    STRUCTURAL_NAMESPACE,
    ParseCache,
    configured_budget_bytes,
    enforce_budget,
)
from memory_center.platform.store import PlatformStore, identity, now
from memory_center.platform.wiki_sources import WikiSources
from memory_center.platform.work_pool import (
    DEFAULT_AUTO_MAX_FILE_WORKERS,
    WorkPool,
    cpu_budget,
    memory_worker_cap,
    share_budget,
)

_SKIP = {'.git', '.memory-center', '.project-ai', '.claude', '.codex', '.idea', 'node_modules', 'target',
         'build', 'dist', '__pycache__', '.venv', 'venv', 'vendor'}
_EXTENSIONS = {'.java', '.py', '.go', '.ts', '.tsx', '.js', '.jsx', '.vue', '.kt', '.rs', '.c', '.h',
               '.cpp', '.cs', '.mjs', '.cjs', '.pyi', '.md', '.txt', '.yaml', '.yml', '.json', '.toml', '.xml', '.properties', '.sql'}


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
    def from_env(cls, env=None) -> 'IndexLimits':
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
        return (f'文件 {files}/{self.max_files}，累计 {total_bytes // (1024 ** 2)} MiB/'
                f'{self.max_total_bytes // (1024 ** 2)} MiB')


def scan_source_files_with_stats(root, limits: IndexLimits, progress=None, *, on_directory=None):
    """扫描已登记源码范围并复用 ``os.scandir`` 获得的 stat 结果，避免后续哈希阶段重复 stat。"""
    files, file_stats, total, oversized = [], {}, 0, ''
    for path, st in source_files_with_stats(root, on_directory=on_directory):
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
    """扫描已登记源码范围，超过软上限且未显式批准时失败。

    ``source_files`` 本身保持无限制，便于被其它调用方直接复用；预算只在此处施加。
    """
    files, _stats = scan_source_files_with_stats(root, limits, progress, on_directory=on_directory)
    return files


def _apply_memory_limit(limit_bytes: int) -> None:
    """尽力为索引子进程设置地址空间上限；平台不支持时不阻塞索引。"""
    if limit_bytes <= 0:
        return
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (limit_bytes, limit_bytes))
    except (ImportError, AttributeError, ValueError, OSError):
        pass


_IGNORED_DIST_DIRS = frozenset({'dist', 'dist-stage', 'dist-prod', 'dist-dev', 'dist-test', 'dist-build', 'dist-ssr'})
_GENERATED_ARTIFACT_SUFFIXES = (
    '.min.js', '.min.mjs', '.min.cjs', '.min.css', '.bundle.js', '.js.map', '.css.map',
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


def split_text(text, metadata, workspace_id=''):
    lines = text.splitlines()
    chunks = []
    seen_ids = set()
    buffer, start, size, fenced = [], 1, 0, False

    def append_chunk(content, first, last, **position):
        if content.strip():
            if workspace_id:
                col = position.get('column', 0)
                end_col = position.get('end_column', 0)
                key = f"{workspace_id}\x00{metadata['source_id']}\x00{first}\x00{last}\x00{col}\x00{end_col}\x00{content}"
                chunk_id = 'chunk_' + hashlib.sha256(key.encode('utf-8')).hexdigest()[:32]
                if chunk_id in seen_ids:
                    occ = 1
                    while f"{chunk_id}_{occ}" in seen_ids:
                        occ += 1
                    chunk_id = f"{chunk_id}_{occ}"
                seen_ids.add(chunk_id)
            else:
                chunk_id = identity('chunk')
            chunks.append({'id': chunk_id, 'source_id': metadata['source_id'],
                           'content': content, 'metadata': dict(metadata, line=first, end_line=last, **position)})

    for number, line in enumerate(lines, 1):
        if line.lstrip().startswith('```'):
            fenced = not fenced
        if buffer and (size > 1800 and not fenced or size + len(line) > 6000):
            append_chunk('\n'.join(buffer), start, number - 1)
            buffer, size, start = [], 0, number
        if len(line) > 6000:
            for offset in range(0, len(line), 1800):
                piece = line[offset:offset + 1800]
                append_chunk(piece, number, number, column=offset + 1, end_column=offset + len(piece))
            buffer, size, start = [], 0, number + 1
            continue
        buffer.append(line)
        size += len(line) + 1
    if buffer:
        append_chunk('\n'.join(buffer), start, len(lines))
    return chunks


class IndexMeasurements:
    """Wall time and process counters. The worker is normally one process per job."""

    def __init__(self):
        self.last = time.perf_counter()
        self.timings = {}
        self.start_io = self.io()

    @staticmethod
    def io():
        try:
            return {k: int(v) for k, v in (line.split(':') for line in Path('/proc/self/io').read_text().splitlines())
                    if k in {'read_bytes', 'write_bytes'}}
        except (ValueError, OSError):
            return {}

    def mark(self, name):
        stamp = time.perf_counter()
        self.timings[name] = round((stamp - self.last) * 1000, 2)
        self.last = stamp

    def result(self):
        import sys
        result = {'phase_ms': self.timings, 'worker_io': {
            key: value - self.start_io[key] for key, value in self.io().items() if key in self.start_io}}
        try:
            import resource
            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            result['worker_peak_bytes'] = rss if sys.platform == 'darwin' else rss * 1024
        except (ImportError, OSError):
            pass
        return result


class JobProgress:
    """按真实完成量报告当前阶段；未知总量不伪造百分比。"""
    def __init__(self, store, job_id):
        self.store, self.job_id = store, job_id
        self.last, self.phase, self.started = 0, '', time.monotonic()

    def __call__(self, phase, completed=0, total=None, unit='files', detail=''):
        stamp = time.monotonic()
        if phase == self.phase and stamp - self.last < 1 and completed != total:
            return
        job = self.store.get('job', self.job_id)
        if job['status'] != 'running':
            raise CatalogError('JOB_CANCELLED', '任务已取消')
        events = list(job.get('events', []))
        if job.get('phase') != phase:
            events.append({'phase': phase, 'started_at': now(), 'elapsed_seconds': round(stamp - self.started)})
        self.store.update('job', self.job_id, {
            'events': events[-100:],
            'phase': phase, 'completed': completed, 'total': total, 'unit': unit, 'detail': detail,
            'progress_scope': 'phase', 'progress': int(100 * completed / total) if total else 0,
            'elapsed_seconds': round(stamp - self.started), 'heartbeat_at': now(),
        })
        self.last, self.phase = stamp, phase


def _service_paths(config, files, *, single):
    """Cache all owners per directory for this scan, including equal roots."""
    scopes = {}
    for service in config.services:
        scopes.setdefault(config.resolve_service_path(service).parts, []).append(service.name)
    owned = {service.name: [] for service in config.services}
    parents = {(): ()}
    for path in files:
        parts = path.parts
        parent = parts[:-1]
        missing = []
        while parent not in parents:
            missing.append(parent)
            parent = parent[:-1]
        for directory in reversed(missing):
            parents[directory] = tuple(scopes.get(directory, ())) + parents[directory[:-1]]
        owners = tuple(scopes.get(parts, ())) + parents[parts[:-1]]
        for name in owners[:1] if single else owners:
            owned[name].append(str(path))
    return owned


def assign_services(config, files):
    return _service_paths(config, files, single=True)


def assign_all_services(config, files):
    return _service_paths(config, files, single=False)


def stop_process(process, force=False):
    """索引子进程拥有独立进程组时，同时终止它的解析 worker。"""
    pid = getattr(process, 'pid', None)
    if os.name == 'posix' and pid:
        try:
            if os.getpgid(pid) == pid:
                os.killpg(pid, signal.SIGKILL if force else signal.SIGTERM)
                return
        except ProcessLookupError:
            return
        except OSError:
            pass
    process.kill() if force else process.terminate()


StatFingerprint = tuple[int, int, int, int, int, str]  # (dev, ino, mtime_ns, ctime_ns, size, sha256)
FORCE_CONTENT_HASH_ENV = 'MEMORY_CENTER_FORCE_CONTENT_HASH'


def _stat_tuple(st) -> tuple[int, int, int, int, int]:
    return (int(st.st_dev), int(st.st_ino), int(st.st_mtime_ns), int(st.st_ctime_ns), int(st.st_size))


def _load_stat_cache(path: Path) -> dict[str, StatFingerprint]:
    """读取工作区级 stat-cache（path -> (dev, ino, mtime_ns, ctime_ns, size, sha256)）；旧格式或损坏安全降级为空。"""
    import json
    if not path.is_file() or path.is_symlink():
        return {}
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(raw, dict):
            return {}
        out: dict[str, StatFingerprint] = {}
        for key, value in raw.items():
            if (isinstance(key, str) and isinstance(value, list) and len(value) == 6
                    and all(isinstance(v, int) for v in value[:5]) and isinstance(value[5], str)):
                out[key] = (value[0], value[1], value[2], value[3], value[4], value[5])
        return out
    except (OSError, ValueError, TypeError):
        return {}


def _save_stat_cache(path: Path, cache: dict[str, StatFingerprint]) -> None:
    """原子落盘 stat-cache，写入失败不影响索引结果。"""
    import json
    import tempfile
    tmp = ''
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({k: list(v) for k, v in cache.items()}, ensure_ascii=False)
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=str(path.parent),
                                         prefix='.tmp-stat-', suffix='.json', delete=False) as handle:
            handle.write(payload)
            tmp = handle.name
        os.replace(tmp, path)
    except OSError:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


_RACY_WINDOW_NS = 2_000_000_000  # 2 秒 racy-git 防护窗口


def _digest_with_stat_cache(
    files,
    stat_cache: dict[str, StatFingerprint],
    *,
    now_ns: int | None = None,
    force_content: bool = False,
    prefetched_stats: dict[str, os.stat_result] | None = None,
) -> tuple[dict[str, str], dict[str, StatFingerprint]]:
    """按 (dev, ino, mtime_ns, ctime_ns, size) 复用内容哈希；命中且不在 racy 窗口内时零文件读取。

    - ``st_ctime_ns`` 由内核维护，无法被普通 ``os.utime``/保留时间戳拷贝绕过，防止等长改写漏检。
    - ``prefetched_stats`` 直接复用 ``os.scandir`` 采集的 stat，消除重复 ``stat()`` 系统调用。
    - 读取前后双次 ``stat()`` 核对，避免把旧内容缓存到新元数据下。
    - ``force_content=True`` 或设置 ``MEMORY_CENTER_FORCE_CONTENT_HASH=1`` 时跳过缓存全量哈希。
    """
    bypass = force_content or str(os.environ.get(FORCE_CONTENT_HASH_ENV, '') or '').strip() == '1'
    stamp = time.time_ns() if now_ns is None else now_ns
    digests: dict[str, str] = {}
    updated: dict[str, StatFingerprint] = {}
    for path in files:
        key = str(path)
        st_before = prefetched_stats.get(key) if prefetched_stats is not None else None
        if st_before is None:
            try:
                st_before = path.lstat()
                if not stat.S_ISREG(st_before.st_mode):
                    continue
            except OSError:
                continue
        fp_before = _stat_tuple(st_before)
        cached = None if bypass else stat_cache.get(key)
        is_racy = (
            abs(stamp - st_before.st_mtime_ns) < _RACY_WINDOW_NS
            or abs(stamp - st_before.st_ctime_ns) < _RACY_WINDOW_NS
        )
        if cached is not None and not is_racy and cached[:5] == fp_before:
            digest = cached[5]
            digests[key] = digest
            updated[key] = cached
            continue
        try:
            text = path.read_text(encoding='utf-8', errors='replace')
            st_after = path.stat()
        except OSError:
            continue
        digest = hashlib.sha256(text.encode()).hexdigest()
        digests[key] = digest
        if _stat_tuple(st_after) == fp_before:
            updated[key] = (*fp_before, digest)
    return digests, updated


def _recheck_source(root, limits, cache, expected):
    # Entries visited early in the walk may have changed before it finishes.
    # Re-stat after enumeration, retaining cached hashes for stable files.
    files = scan_source_files(root, limits)
    digests, updated = _digest_with_stat_cache(files, cache)
    if len(files) != len(digests) or digests != expected:
        raise CatalogError('SOURCE_CHANGED', '源码在索引期间发生变化，未发布索引；请手动重试')
    return updated


def _active_index_healthy(active_index, workspace_id, data_dir: Path, database_url: str, store: PlatformStore) -> bool:
    """快速复用前对当前生效索引做轻量完整性检查；任何产物缺失/损坏都回退重建。"""
    import sqlite3
    try:
        ws_file_raw = active_index.get('workspace_file', '')
        if not ws_file_raw:
            return False
        ws_file = Path(ws_file_raw)
        if ws_file.is_symlink() or not ws_file.is_file():
            return False
        gen_dir = ws_file.parent
        expected_parent = (data_dir / 'workspaces' / workspace_id / 'generations').resolve()
        if gen_dir.is_symlink() or gen_dir.resolve().parent != expected_parent:
            return False
        graph_db = gen_dir / 'graph' / 'graph.db'
        if graph_db.is_symlink() or not graph_db.is_file():
            return False
        code_graph_db = gen_dir / 'code-graph.db'
        if code_graph_db.is_file() and not code_graph_db.is_symlink():
            with sqlite3.connect(f'file:{code_graph_db}?mode=ro', uri=True) as cg_conn:
                cg_conn.execute('SELECT 1 FROM cg_symbols LIMIT 1').fetchone()
        elif not (gen_dir / 'code-graph.json').is_file():
            return False
        with sqlite3.connect(f'file:{graph_db}?mode=ro', uri=True) as conn:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if not {'nodes', 'index_mirror'}.issubset(tables):
                return False
            conn.execute('SELECT 1 FROM nodes LIMIT 1').fetchone()
            conn.execute('SELECT id,source_id,target_id,type,confidence,metadata_json FROM edges LIMIT 1').fetchone()
        generation = active_index.get('generation', '')
        if not generation or gen_dir.name != generation:
            return False
        with store.db.connection() as conn:
            expected = int(active_index['chunk_count'])
            actual = conn.execute(
                'SELECT count(*) FROM chunks WHERE workspace_id=? AND generation=?',
                (workspace_id, active_index.get('chunk_generation', generation)),
            ).fetchone()[0]
            if actual != expected:
                return False
            if not database_url:
                if active_index.get('term_backend') != 'fts5':
                    return False
                # Delta publication retains the FTS generation of unchanged
                # chunks. Scope by workspace, not by the latest job id.
                indexed = conn.execute(
                    'SELECT count(*) FROM chunk_fts WHERE workspace_id=?', (workspace_id,)
                ).fetchone()[0]
                if indexed != expected:
                    return False
        return True
    except Exception:
        return False


def _knowledge_chunks(knowledge, workspace_id):
    chunks = []
    for kind, item in knowledge.active(workspace_id):
        chunks.extend(split_text(item['content'], {'kind': kind, 'source_id': item['id'],
                      'source_revision': item['revision'], 'title': item['title'], 'owner': item.get('owner', ''),
                      **({k: item[k] for k in ['wiki_source_id', 'relative_path', 'hash', 'source_name']} |
                         {'path': item['source_name'] + '/' + item['relative_path']} if item.get('wiki_source_id') else {})},
                      workspace_id=workspace_id))
    return chunks


def _publish_knowledge_change(store, workspace, job_id, index, chunks, wiki_sig, knowledge_sig,
                              mode, profile, settings, summary):
    import json

    from memory_center.platform.knowledge_tasks import replace_knowledge_rows
    from memory_center.platform.project_embedding import embedding_settings

    wid = workspace['workspace_id']
    with store.generation_lock(wid), store.db.connection(True) as conn:
        def snapshot(kind, key):
            row = conn.execute('SELECT payload FROM records WHERE kind=? AND id=?', (kind, key)).fetchone()
            if not row:
                raise CatalogError('REVISION_CONFLICT', '发布基线已不存在')
            return json.loads(row[0])

        job = snapshot('job', job_id)
        if job['status'] != 'running':
            return
        current = snapshot('index', wid)
        if current != index or embedding_settings(store, wid)['revision'] != settings['revision']:
            raise CatalogError('REVISION_CONFLICT', '索引或向量设置已变化，未发布知识刷新')
        replace_knowledge_rows(store, conn, wid, current, chunks, wiki_sig, knowledge_sig, mode, profile, settings)
        job.update(summary, status='succeeded', finished_at=now(), progress=100, revision=job['revision'] + 1)
        store._put(conn, 'job', job)


class JavaFacts:
    """Share one job's Java extraction with the service graph, even without disk caching.

    Keep only small in-process payloads. Child workers use the content-addressed
    backing cache and never pickle the parent buffer into every work item.
    """

    def __init__(self, backing):
        self.backing = backing
        self.local = {}
        self.remaining = 4 << 20
        self.reused = 0

    def __getstate__(self):
        return dict(backing=self.backing, local={}, remaining=0, reused=0)

    def get(self, *key):
        import json
        if key in self.local:
            self.reused += 1
            return json.loads(self.local[key])
        return self.backing.get(*key) if self.backing else None

    def put(self, *key, value):
        import json
        if self.remaining > 0 and key not in self.local:
            data = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()
            cost = len(data) + 256 + sum(len(part) for part in key)
            if cost <= self.remaining:
                self.local[key] = data
                self.remaining -= cost
        return self.backing.put(*key, value=value) if self.backing else key in self.local


def _timing_budget(measurements, plan):
    changes = sum(plan.get(key, 0) for key in ('added_files', 'modified_files', 'deleted_files'))
    elapsed = round(sum(measurements['phase_ms'].values()), 2)
    measurements['measured_ms'] = elapsed
    if plan.get('fast_path') or plan['mode'] == 'incremental':
        target = 2000 if plan.get('fast_path') else 5000 if changes <= 1 else 10000 if changes <= 10 else 30000
        measurements.update(target_ms=target, over_budget=elapsed > target)
    return measurements


def run_index(data_dir, database_url, workspace, job_id, limits=None, file_workers=0):
    """子进程内装配旧事实引擎；派生 YAML 位于新服务 generation，绝不读源码旧配置。

    ``file_workers`` 是父进程按并发项目数切分后的文件级 worker 数
    （0 表示项目内串行）。池在本进程生命周期内常驻，只服务本次索引。
    """
    from memory_center.core.foundation.models import ServiceConfig, WorkspaceConfig
    from memory_center.core.indexing.reindex import reindex_workspace
    from memory_center.core.storage.catalog import CatalogStore
    from memory_center.core.storage.workspace import WorkspaceStore

    if os.name == 'posix' and multiprocessing.current_process().name != 'MainProcess':
        os.setsid()
    limits = limits or IndexLimits.from_env()

    data_dir = Path(data_dir)
    db = Database(data_dir, database_url)
    store, knowledge = PlatformStore(db), Knowledge(PlatformStore(db), data_dir)
    catalog = PostgresCatalog(data_dir, database_url) if database_url else CatalogStore(data_dir)
    report = JobProgress(store, job_id)
    pool = WorkPool(file_workers, kind='parse')
    phases = IndexMeasurements()
    # 解析缓存落在**工作区级**目录，不在 generation 内：generation 会被 prune 清理，
    # 而缓存必须跨代际存活，「只改了几个文件的再次索引」才能跳过其余文件的解析。
    cache_root = data_dir / 'workspaces' / workspace['workspace_id'] / 'parse-cache'
    stat_cache_file = data_dir / 'workspaces' / workspace['workspace_id'] / 'stat-cache.json'
    stat_cache = _load_stat_cache(stat_cache_file)
    new_stat_cache: dict[str, StatFingerprint] = {}
    # 向量缓存同样放在工作区目录下、跨代际存活：热跑时块内容不变，命中的块直接复用
    # 上一代算出的向量，一次模型请求都不发。
    embedding_cache_root = data_dir / 'workspaces' / workspace['workspace_id'] / 'embedding-cache'
    directory = None
    try:
        root = Path(workspace['root'])
        if root.resolve() != root or not root.is_dir():
            raise CatalogError('ROOT_CHANGED', '源码目录已移动，请暂停后重新登记路径')
        chunks = []
        source_digests: dict[str, str] = {}
        _apply_memory_limit(limits.memory_limit_bytes)
        # 默认完整扫描；仅当超过软上限且未显式批准时才拒绝，且不发布任何索引。
        report('scanning')
        files, file_stats = scan_source_files_with_stats(root, limits, report)
        import json

        phases.mark('scan')
        services = [ServiceConfig(name=s['service_id'], path=s['path'], type=s['type']) for s in workspace['services']]
        config = WorkspaceConfig(workspace=workspace['workspace_id'], root=str(root), services=services)
        from memory_center.platform.incremental_index import plan_incremental, source_manifest
        from memory_center.platform.project_embedding import effective_embedding_mode, embedding_settings

        wid = workspace['workspace_id']
        owned_by_service = assign_all_services(config, files)
        try:
            active_index = store.get('index', wid)
        except CatalogError:
            active_index = None
        planned = None
        if (active_index and active_index.get('config_version') == workspace['config_version']
                and _active_index_healthy(active_index, wid, data_dir, database_url, store)):
            prev_dir = Path(active_index['workspace_file']).parent
            prev_file = prev_dir / 'source-manifest.json'
            if prev_file.is_file() and not prev_file.is_symlink():
                try:
                    previous = json.loads(prev_file.read_text(encoding='utf-8'))
                    fast_digests, fast_stat = _digest_with_stat_cache(files, stat_cache, prefetched_stats=file_stats)
                    curr_manifest = source_manifest(root, workspace, fast_digests, owned_by_service)
                    planned = plan_incremental(previous, curr_manifest, [s.name for s in services])
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    planned = None
        phases.mark('plan')
        if planned and planned['mode'] == 'unchanged':
            wiki_sig = WikiSources(store).signature(wid)
            knowledge_sig = knowledge.signature(wid)
            model_rows = store.list('model', limit=1)
            embedder = Embedder(model_rows[0] if model_rows else {})
            settings = embedding_settings(store, wid)
            mode = effective_embedding_mode(settings, embedder.enabled)
            profile = embedder.profile if mode != 'off' else ''
            if (mode == active_index.get('embedding_mode', 'off')
                    and settings['revision'] == active_index.get('embedding_settings_revision', 0)
                    and profile == active_index.get('embedding_profile', '')):
                refresh = (not knowledge_sig or knowledge_sig != active_index.get('knowledge_signature')
                           or wiki_sig != active_index.get('wiki_signature'))
                if refresh:
                    report('knowledge', 0, None, 'items')
                    chunks = _knowledge_chunks(knowledge, wid)
                    vectors = (embedder.embed_many([c['content'] for c in chunks],
                               should_stop=lambda: store.get('job', job_id)['status'] != 'running')
                               if mode != 'off' else [[] for _ in chunks])
                    for chunk, vector in zip(chunks, vectors, strict=True):
                        chunk.update(profile=profile, embedding=vector)
                fast_stat = _recheck_source(root, limits, fast_stat, fast_digests)
                current_ws = catalog.get(wid)
                if current_ws['status'] != 'active' or current_ws['config_version'] != workspace['config_version']:
                    raise CatalogError('WORKSPACE_CHANGED', '项目配置已改变，未发布索引')
                if knowledge_sig != knowledge.signature(wid) or wiki_sig != WikiSources(store).signature(wid):
                    raise CatalogError('WIKI_CHANGED', '知识或 Wiki 来源已变化，等待下一轮索引')
                _save_stat_cache(stat_cache_file, fast_stat)
                incremental = {k: v for k, v in planned.items() if k != 'changed_paths'}
                incremental.update(baseline_generation=active_index['generation'], graph_mode='unchanged',
                                   fast_path=not refresh, knowledge_only=refresh)
                summary = dict(phase='publishing', incremental=incremental, wiki_signature=wiki_sig,
                               knowledge_signature=knowledge_sig, embedding_mode=mode,
                               embedding_settings_revision=settings['revision'], embedding_profile=profile,
                               detail='已更新知识，复用代码索引' if refresh else '源码、知识与配置均无变化，已零拷贝复用当前生效索引')
                phases.mark('knowledge' if refresh else 'recheck')
                summary['measurements'] = _timing_budget(phases.result(), incremental)
                if refresh:
                    _publish_knowledge_change(store, workspace, job_id, active_index, chunks, wiki_sig,
                                              knowledge_sig, mode, profile, settings, summary)
                else:
                    store.finish_running_job(job_id, summary)
                return
        # 缓存预算按**可解析源码规模**自适应：载荷约为源码的 6 倍，固定 512 MiB 会让
        # 大工作区每轮都淘汰刚写下的条目。显式设置 MEMORY_CENTER_PARSE_CACHE_MB 时
        # （含 0 关闭）以它为准，故这里只在未设置 env 时受益。
        parseable_bytes = 0
        for path in files:
            if get_language_spec_for_extension(path.suffix) is None:
                continue
            try:
                fingerprint = fast_stat.get(str(path)) if planned else None
                parseable_bytes += fingerprint[4] if fingerprint else path.stat().st_size
            except OSError:
                continue
        cache_budget = configured_budget_bytes(source_bytes=parseable_bytes)
        structural_cache = ParseCache(cache_root, STRUCTURAL_NAMESPACE) if cache_budget else None
        java_cache = JavaFacts(ParseCache(cache_root, JAVA_NAMESPACE) if cache_budget else None)
        # Keep unchanged code and knowledge rows in their SQLite snapshot.
        # Only an identical, healthy baseline with embeddings off is eligible.
        delta_paths = ()
        if (not database_url and planned and planned['mode'] == 'incremental'
                and len(fast_digests) == len(files)
                and 0 < len(planned['changed_paths']) <= 100
                and previous.get('config') == curr_manifest.get('config')
                and active_index.get('embedding_mode') == 'off'
                and active_index.get('embedding_settings_revision') == embedding_settings(store, wid)['revision']
                and active_index.get('knowledge_signature')
                and active_index['knowledge_signature'] == knowledge.signature(wid)
                and active_index.get('wiki_signature') == WikiSources(store).signature(wid)):
            delta_paths = planned['changed_paths']
            source_digests = fast_digests.copy()
            new_stat_cache = fast_stat.copy()
        # Deleted sources still participate in the publishing transaction, never in reads.
        chunk_files = [root / rel for rel in delta_paths if rel in curr_manifest['files']] if delta_paths else files
        report('chunking', 0, len(chunk_files))
        for number, path in enumerate(chunk_files, 1):
            try:
                st_before = path.stat()
                text = path.read_text(encoding='utf-8', errors='replace')
                st_after = path.stat()
            except OSError:
                raise CatalogError('SOURCE_CHANGED', '源码文件已变化或不可读，未发布索引') from None
            relative = path.relative_to(root).as_posix()
            # 内容 sha256 在这里算一次就够：解析阶段（通用结构 + Java 专用）直接复用，
            # 同一份源码不再被「切块」与「解析」各读一遍、各算一次哈希。
            digest = hashlib.sha256(text.encode()).hexdigest()
            source_digests[str(path)] = digest
            if _stat_tuple(st_before) == _stat_tuple(st_after):
                new_stat_cache[str(path)] = (*_stat_tuple(st_before), digest)
            chunks.extend(split_text(text, {'kind': 'code', 'source_id': 'code:' + relative,
                                           'path': relative, 'hash': digest},
                                     workspace_id=workspace['workspace_id']))
            report('chunking', number, len(chunk_files))
        directory = data_dir / 'workspaces' / workspace['workspace_id'] / 'generations' / job_id
        directory.mkdir(parents=True, exist_ok=True)
        import json

        from memory_center.platform.code_graph import publish_code_graph
        svc_by_name = {s.name: s for s in services}
        java_targets: dict[str, tuple[str, str]] = {}
        # A topology change needs global resolution, including previously unresolved references.
        topology = bool(delta_paths and (planned['added_files'] or planned['deleted_files']))
        pending_java = {str(path) for path in chunk_files} if delta_paths and not topology else None
        for svc_name, svc_paths in owned_by_service.items():
            svc_obj = svc_by_name.get(svc_name)
            if svc_obj is None:
                continue
            for p_str in svc_paths:
                if pending_java is not None and p_str not in pending_java:
                    continue
                if p_str not in java_targets and p_str.lower().endswith('.java'):
                    java_targets[p_str] = (svc_name, config.service_logical_file_path(svc_obj, Path(p_str)))
        phases.mark('chunks_and_owners')
        report('parsing', 0, None)
        delta_source = None
        changes = ()
        if (planned and planned['mode'] == 'incremental' and not planned['added_files']
                and not planned['deleted_files'] and source_digests == fast_digests):
            delta_source = prev_dir / 'code-graph.db'
            changes = planned['changed_paths']
        coverage, code_mode, code_files = publish_code_graph(
            directory, root, files, report, pool, structural_cache, source_digests,
            java_cache, java_targets, delta_source, changes,
        )
        store.update('job', job_id, {'code_coverage': coverage})
        phases.mark('code_graph')
        workspace_file = directory / 'workspace.yaml'
        workspace_file.write_text(yaml.safe_dump({'workspace': config.workspace, 'root': config.root,
                                   'services': [{'name': s.name, 'path': s.path, 'type': s.type} for s in services]}), encoding='utf-8')
        from memory_center.platform.incremental_index import (
            _row_owners,
            compute_narrow_graph_paths,
            java_facts_equal,
            load_baseline,
            record_verified_graph,
            reference_seeds,
            refresh_file_metadata,
        )
        manifest = source_manifest(root, workspace, source_digests, owned_by_service)
        incremental, previous_manifest = load_baseline(store, workspace['workspace_id'], directory, manifest,
                                                       [s.name for s in services])
        phases.mark('baseline')
        affected = incremental['changed_services']
        affected_set = set(affected)
        narrow_rel_paths = None
        stable_facts = False
        if (
            incremental['mode'] == 'incremental'
            and previous_manifest
            and previous_manifest.get('service_configs') == manifest.get('service_configs')
            # A former unresolved reference has no reliable reverse edge.
            # Additions, deletions and moves require global relation resolution.
            and not incremental['added_files'] and not incremental['deleted_files']
            and incremental.get('changed_paths')
        ):
            changes = incremental['changed_paths']
            stable_facts = java_facts_equal(changes, previous_manifest, manifest, java_targets, java_cache)
            if stable_facts:
                narrow_rel_paths = changes
            else:
                baseline_db = directory.parent / incremental['baseline_generation'] / 'code-graph.db'
                seeds = reference_seeds(baseline_db, directory / 'code-graph.db', changes)
                if seeds:
                    narrow_rel_paths = compute_narrow_graph_paths(directory / 'graph' / 'graph.db', seeds)
        inc_summary = {k: v for k, v in incremental.items() if k != 'changed_paths'}
        inc_summary.update(code_graph_mode=code_mode, code_graph_files=code_files)
        if narrow_rel_paths is not None:
            inc_summary['graph_mode'] = 'narrow'
            inc_summary['facts_unchanged'] = stable_facts
            inc_summary['narrow_affected_files'] = len(narrow_rel_paths)
        else:
            inc_summary['graph_mode'] = 'unchanged' if incremental['mode'] == 'unchanged' else 'full'
        metadata_only = stable_facts and refresh_file_metadata(workspace_file, changes, manifest)
        if metadata_only:
            record_verified_graph(directory)
        inc_summary.update(metadata_only=metadata_only, chunk_files=len(chunk_files), chunk_delta=bool(delta_paths))
        if incremental['mode'] == 'incremental':
            inc_summary['sample_paths'] = incremental['changed_paths'][:12]
        if delta_paths:
            from collections import Counter
            old, new = previous['files'], curr_manifest['files']
            removed = Counter(old[k]['hash'] for k in delta_paths if k not in new)
            added = Counter(new[k]['hash'] for k in delta_paths if k not in old)
            inc_summary.update(moved_candidates=sum((added & removed).values()),
                               replaced_sources=len(delta_paths), global_resolution=topology)
        store.update('job', job_id, {'incremental': inc_summary})
        report('services', 0, None, 'services', f'复用 {len(incremental["reused_services"])} 个服务，分析 {len(affected)} 个服务')
        if incremental['mode'] != 'unchanged' and not metadata_only:
            if narrow_rel_paths is not None:
                # 真增量：只重解析并局部重建变更文件 + 反向依赖调用方，同时保留所有重叠父子服务归属。
                narrow_owners = set(affected_set)
                for rel in narrow_rel_paths:
                    for src_manifest in (manifest, previous_manifest):
                        row = (src_manifest or {}).get('files', {}).get(rel)
                        if isinstance(row, dict):
                            narrow_owners.update(_row_owners(row) - {''})
                target_projects = sorted(narrow_owners) or affected
                paths = [str(root / rel) for rel in narrow_rel_paths]
                use_resolve_all = False
                use_path_only = True
            else:
                # 一次合并变化服务，跨文件关系全量重算一次；不再为每个服务反复重建全图。
                target_projects = affected
                paths = [p for key in affected for p in owned_by_service[key]]
                if previous_manifest:
                    paths.extend(
                        str(root / p)
                        for p, row in previous_manifest['files'].items()
                        if _row_owners(row) & affected_set
                    )
                use_resolve_all = True
                use_path_only = False
            def service_progress(stage, _percent, message):
                report('services', 0, None, 'services', f'{stage} · {message} · 变化服务 {len(target_projects)}')
            reindex_counts = reindex_workspace(
                config, WorkspaceStore(workspace_file), projects=target_projects,
                paths=sorted(set(paths)) or [str(directory / 'empty-scope')], parallel=False,
                pool=pool, cache=java_cache, source_digests=source_digests,
                materialize_assertions=False, materialize_ir=False, materialize_semantic=False,
                progress=service_progress, resolve_all_relations=use_resolve_all,
                write_service_shards=False, keep_inner_generations=1,
                materialize_bm25=False, compact_edges=True, graph_path_only=use_path_only, file_metadata_only=stable_facts,
            )
            if isinstance(reindex_counts, dict) and reindex_counts.get('service_metrics'):
                sm = dict(reindex_counts['service_metrics'])
                sm['java_in_process_hits'] = java_cache.reused
                outer_timing = reindex_counts.get('timing_ms') or {}
                if isinstance(outer_timing, dict):
                    merged_timing = dict(sm.get('timing_ms') or {})
                    for k in ('generation_publish', 'total', 'generation_inherit', 'generation_service_payloads', 'generation_graph_shards', 'generation_shared_shards'):
                        if k in outer_timing:
                            merged_timing[k] = outer_timing[k]
                    sm['timing_ms'] = merged_timing
                store.update('job', job_id, {'service_metrics': sm})
            # 仅对未发布的临时代际 graph.db 检查空闲页；清理冗余表或压缩后回收空间给操作系统。
            staging_graph = directory / 'graph' / 'graph.db'
            if staging_graph.is_file() and not staging_graph.is_symlink():
                try:
                    import sqlite3 as _sqlite3
                    from contextlib import closing as _closing
                    with _closing(_sqlite3.connect(str(staging_graph), isolation_level=None)) as _gc:
                        pc = int(_gc.execute('PRAGMA page_count').fetchone()[0] or 0)
                        fc = int(_gc.execute('PRAGMA freelist_count').fetchone()[0] or 0)
                        if pc > 0 and (fc / pc) > 0.20:
                            _gc.execute('VACUUM')
                except Exception:
                    pass
        report('services', len(services), len(services), 'services', '服务事实已就绪，跨文件关系已核对')
        (directory / 'source-manifest.json').write_text(json.dumps(manifest, ensure_ascii=False), encoding='utf-8')
        phases.mark('service_graph')
        report('knowledge', 0, None, 'items')
        wiki_signature = WikiSources(store).signature(workspace['workspace_id'])
        knowledge_signature = knowledge.signature(workspace['workspace_id'])
        store.update('job', job_id, {'wiki_signature': wiki_signature,
                                     'knowledge_signature': knowledge_signature})
        if not delta_paths:
            chunks.extend(_knowledge_chunks(knowledge, workspace['workspace_id']))
        settings = store.list('model', limit=1)
        embedder = Embedder(settings[0] if settings else {})
        project_settings = embedding_settings(store, workspace['workspace_id'])
        embedding_mode = effective_embedding_mode(project_settings, embedder.enabled)
        store.update('job', job_id, {'embedding_mode': embedding_mode,
                                    'embedding_settings_revision': project_settings['revision'],
                                    'embedding_profile': embedder.profile if embedding_mode != 'off' else ''})
        selected = [chunk for chunk in chunks if embedding_mode == 'all' or
                    (embedding_mode == 'knowledge' and chunk['metadata']['kind'] != 'code')]
        # 向量缓存与解析缓存同级（工作区目录、跨代际存活）；预算 0 表示关闭，
        # 此时既不读也不写，退回「每轮全部重新向量化」。
        embedding_budget = configured_embedding_budget_bytes() if selected else 0
        embedding_cache = EmbeddingCache(embedding_cache_root) if embedding_budget else None
        if selected:
            report('embedding', 0, len(selected), 'chunks')
        completed = 0

        def embedding_progress(count):
            nonlocal completed
            completed += count
            report('embedding', completed, len(selected), 'chunks')

        # 缓存命中与新算的向量在 Embedder 内合并，返回顺序与 chunks 严格一致，
        # 因此这里可以直接 zip。取消在此就地停下（不发布任何索引）；模型故障仍以
        # CatalogError 上抛，由外层把 job 记成失败并保留上一代索引。
        try:
            vectors = embedder.embed_many([chunk['content'] for chunk in selected],
                                          cache=embedding_cache,
                                          concurrency=configured_embedding_concurrency(),
                                          should_stop=lambda: store.get('job', job_id)['status'] != 'running',
                                          on_batch=embedding_progress) if selected else []
        except EmbeddingCancelled:
            return
        store.update('job', job_id, {'model_metrics': dict(embedder.metrics)})
        if embedding_cache is not None:
            # 一轮的上万次 put 在这里合并成几百次分片写；新建文件是毫秒级固定开销，
            # 合并落盘是把热缓存的写入代价从「分钟」压到「秒」的关键（见 embedding_cache）。
            embedding_cache.flush()
        for chunk, vector in zip(selected, vectors, strict=True):
            chunk.update(profile=embedder.profile, embedding=vector)
        fresh_stat = _recheck_source(root, limits, new_stat_cache, source_digests)
        current = catalog.get(workspace['workspace_id'])
        if current['status'] != 'active' or current['config_version'] != workspace['config_version']:
            raise CatalogError('WORKSPACE_CHANGED', '项目配置已改变，未发布索引')
        if wiki_signature != WikiSources(store).signature(workspace['workspace_id']):
            raise CatalogError('WIKI_CHANGED', 'Wiki 来源已变化，等待下一轮自动索引')
        if knowledge_signature != knowledge.signature(workspace['workspace_id']):
            raise CatalogError('WIKI_CHANGED', '知识或 Wiki 来源已变化，等待下一轮自动索引')
        phases.mark('knowledge_and_validation')
        report('publishing', 0, None, 'chunks')
        post_publish_ms = {}
        t_pub = time.monotonic()
        if delta_paths:
            store.publish_code_changes(active_index, job_id, chunks, str(workspace_file), delta_paths)
        else:
            store.publish(workspace['workspace_id'], job_id, chunks, str(workspace_file), workspace['config_version'])
        post_publish_ms['publish'] = round((time.monotonic() - t_pub) * 1000, 1)
        t_stat = time.monotonic()
        _save_stat_cache(stat_cache_file, fresh_stat)
        post_publish_ms['stat_cache_save'] = round((time.monotonic() - t_stat) * 1000, 1)
        # 只读性能预算与空间健康护栏：仅记录告警，不中断已成功发布的索引。
        t_budget = time.monotonic()
        budget_warnings = []
        try:
            from memory_center.platform.health_budget import evaluate_job_budget, inspect_database_budget
            finished_job = store.get('job', job_id)
            budget_warnings = evaluate_job_budget(finished_job)
            db_health = inspect_database_budget(db)
            budget_warnings.extend(db_health.get('warnings', []))
        except Exception:
            pass
        post_publish_ms['health_budget'] = round((time.monotonic() - t_budget) * 1000, 1)
        # 只在发布成功后维护缓存：失败或取消的索引不应改动跨代际的缓存目录。
        phases.mark('publish')
        tail_updates = {'post_publish_ms': post_publish_ms, 'measurements': _timing_budget(phases.result(), inc_summary)}
        if budget_warnings:
            tail_updates['budget_warnings'] = budget_warnings
        if cache_budget:
            t_pc = time.monotonic()
            tail_updates['parse_cache'] = {'budget_bytes': cache_budget, **enforce_budget(cache_root, cache_budget)}
            post_publish_ms['parse_cache_enforce'] = round((time.monotonic() - t_pc) * 1000, 1)
        if embedding_budget:
            t_ec = time.monotonic()
            tail_updates['embedding_cache'] = {'budget_bytes': embedding_budget, **enforce_budget(embedding_cache_root, embedding_budget)}
            post_publish_ms['embedding_cache_enforce'] = round((time.monotonic() - t_ec) * 1000, 1)
        post_publish_ms['total'] = round((time.monotonic() - t_pub) * 1000, 1)
        from memory_center.platform.storage_maintenance import retire_history
        try:
            retirement = retire_history(store, wid, job_id)
            if retirement is not None:
                tail_updates['retention'] = retirement
        except Exception:
            # A maintenance failure must never roll back a published generation.
            tail_updates['retention'] = {'error': '历史索引清理未完成，请检查存储治理'}
        store.update('job', job_id, tail_updates)
    except Exception as exc:
        current = store.get('job', job_id)
        if current['status'] == 'running':
            store.update('job', job_id, {'status': 'failed',
                         **failure_receipt(exc, phase=current.get('phase', ''), subject=job_id),
                         'finished_at': now()})
        # 不打印底层连接串、文档或模型响应。
    finally:
        pool.close()
        if directory is not None:
            try:
                final_job = store.get('job', job_id)
                if final_job.get('status') in {'cancelled', 'failed', 'interrupted'}:
                    with store.generation_lock(workspace['workspace_id']):
                        try:
                            active = store.get('index', workspace['workspace_id'])['generation']
                        except CatalogError:
                            active = None
                        if active != job_id:
                            Jobs.drop_generation(directory.parent, job_id)
            except Exception:
                pass


class Jobs:
    def __init__(self, store, catalog, data_dir, database_url=''):
        self.store, self.catalog = store, catalog
        self.data_dir, self.database_url = data_dir, database_url
        self.processes, self.started = {}, {}
        self.allocations = {}
        self.limits = IndexLimits.from_env()
        self.lifecycle_lock = threading.RLock()
        self.stopping = False
        self.task = None
        self.wiki_task = None
        from memory_center.platform.project_sync import ProjectSync
        self.source_sync = ProjectSync(self)

    def settings(self):
        current = self.store.list('job_settings', limit=1)
        if current:
            return current[0]
        budget = cpu_budget()
        return {'max_projects': max(1, min(4, budget - 1)), 'max_queued': 0,
                'max_file_workers': 0, 'automatic': True}

    def file_workers_for(self, concurrent_jobs):
        """本项目可用的文件级 worker 数；0 表示项目内串行。

        按**实际并发项目数**（而非静态最大并发槽位）动态切分全局 CPU 预算：
        项目进程本身占 1 核，故 ``fair = share_budget(budget, active) - 1``。
        ``max_file_workers`` 为 0（默认）时受 ``DEFAULT_AUTO_MAX_FILE_WORKERS`` 与
        内存压力上限共同约束；显式配置正数时作为单项目上限，同样不突破 CPU 与内存预算。
        """
        configured = int(self.settings().get('max_file_workers') or 0)
        active = max(1, int(concurrent_jobs))
        fair = max(0, share_budget(cpu_budget(), active) - 1)
        limit = min(configured, fair) if configured > 0 else min(DEFAULT_AUTO_MAX_FILE_WORKERS, fair)
        limits = getattr(self, 'limits', None)
        mem_cap = memory_worker_cap(limit_bytes=getattr(limits, 'memory_limit_bytes', 0))
        if mem_cap is not None:
            limit = min(limit, mem_cap)
        return max(0, limit)

    def configure(self, value):
        with self.lifecycle_lock:
            current = self.store.list('job_settings', limit=1)
            result = (self.store.update('job_settings', current[0]['id'], value, current[0]['revision']) if current else
                      self.store.create('job_settings', value))
            self.store.audit('admin', 'jobs.configure')
            return result

    def pending(self):
        """只查询待处理任务，历史任务数量不会挤掉排队任务。"""
        import json
        field = "payload::jsonb->>'status'" if self.store.db.url else "json_extract(payload,'$.status')"
        with self.store.db.connection() as connection:
            rows = connection.execute(f"SELECT payload FROM records WHERE kind='job' AND {field} IN ('queued','running') ORDER BY updated_at,id").fetchall()
        return [json.loads(r[0]) for r in rows]

    def enqueue(self, workspace_id, owner, *, automatic=False, trigger="manual"):
        workspace = self.catalog.get(workspace_id)
        if workspace['status'] != 'active':
            raise CatalogError('WORKSPACE_PAUSED', '项目已暂停')
        from filelock import FileLock
        with FileLock(str(self.data_dir / 'jobs.lock'), timeout=5):
            pending = self.pending()
            existing = next((job for job in pending if job['workspace_id'] == workspace_id), None)
            if existing:
                return existing
            # Persist the last attempt independently of removable job history.
            # Manual retries replace it; automatic polls never revive a failed,
            # cancelled, interrupted or deleted attempt (including after restart).
            state_id = 'wiki_index_attempt_' + workspace_id
            try:
                attempt = self.store.get('wiki_index_attempt', state_id)
            except CatalogError:
                attempt = None
            if automatic:
                if attempt:
                    try:
                        last = self.store.get('job', attempt['job_id'])
                    except CatalogError:
                        return None
                else:
                    import json
                    created = ("payload::jsonb->>'created_at'" if self.store.db.url
                               else "json_extract(payload,'$.created_at')")
                    with self.store.db.connection() as connection:
                        row = connection.execute(
                            f"SELECT payload FROM records WHERE kind='job' AND workspace_id=? "
                            f"ORDER BY {created} DESC,id DESC LIMIT 1", (workspace_id,)).fetchone()
                    last = json.loads(row[0]) if row else None
                    if last:
                        attempt = self.store.create('wiki_index_attempt',
                            {'id': state_id, 'workspace_id': workspace_id, 'job_id': last['id']})
                if last and last['status'] != 'succeeded':
                    return None
            maximum = self.settings()['max_queued']
            if maximum and sum(j['status'] == 'queued' for j in pending) >= maximum:
                raise CatalogError('QUEUE_FULL', '后台队列达到已配置上限，请等待现有任务完成')
            job = self.store.create('job', {'workspace_id': workspace_id, 'owner': owner, 'status': 'queued',
                                            'progress': 0, 'phase': 'queued', 'progress_scope': 'phase',
                                            'completed': 0, 'total': None, 'config_version': workspace['config_version'],
                                            'trigger': 'wiki_sync' if automatic and trigger=='manual' else trigger})
            if attempt:
                self.store.update('wiki_index_attempt', state_id, {'job_id': job['id']})
            else:
                self.store.create('wiki_index_attempt',
                    {'id': state_id, 'workspace_id': workspace_id, 'job_id': job['id']})
            return job

    def cancel(self, job_id):
        job = self.store.get('job', job_id)
        if job['status'] in {'queued', 'running'}:
            return self.store.update('job', job_id, {'status': 'cancelled', 'finished_at': now()})
        return job

    @staticmethod
    def directory_bytes(root):
        """统计目录内普通文件字节数；跳过符号链接，避免顺着链接统计越界内容。"""
        total = 0
        for parent, _dirs, files in os.walk(root, followlinks=False):
            for name in files:
                path = Path(parent) / name
                if path.is_symlink():
                    continue
                try:
                    total += path.stat().st_size
                except OSError:
                    continue
        return total

    @staticmethod
    def drop_generation(generations, name):
        """删除 generations 内单个代号目录；仅接受非符号链接、解析后仍在其内的目录。

        返回 ``(释放字节数, 是否真正删除)``。删除前先解析真实路径并校验归属，防止
        拼接出的名称或目录内的符号链接把删除操作引向 generations 目录之外的路径。
        """
        try:
            base = generations.resolve()
        except OSError:
            return 0, False
        target = generations / name
        if target.is_symlink() or not target.is_dir():
            return 0, False
        try:
            resolved = target.resolve()
        except OSError:
            return 0, False
        if resolved == base or not resolved.is_relative_to(base):
            return 0, False
        freed = Jobs.directory_bytes(target)
        shutil.rmtree(target)
        return freed, True

    def _cleanup_unpublished_generation(self, workspace_id, job_id):
        """自动回收取消、失败或中断任务的未发布临时代际；绝不触碰当前生效代际。"""
        try:
            with self.store.generation_lock(workspace_id):
                try:
                    active = self.store.get('index', workspace_id)['generation']
                except CatalogError:
                    active = None
                if active == job_id:
                    return 0, False
                generations = self.data_dir / 'workspaces' / workspace_id / 'generations'
                freed, removed = self.drop_generation(generations, job_id)
                if removed:
                    try:
                        self.store.audit('system', 'job.cleanup_generation', workspace_id, job_id)
                    except Exception:
                        pass
                return freed, removed
        except Exception:
            return 0, False

    def remove(self, job_id):
        """等待取消进程退出后，保护当前代际并删除终态任务。"""
        with self.lifecycle_lock:
            job = self.store.get('job', job_id)
            if job['status'] in {'queued', 'running'}:
                raise CatalogError('JOB_STATE', '请先取消任务再删除')
            process = self.processes.get(job_id)
            if process is not None:
                if process.is_alive():
                    stop_process(process)
                process.join(timeout=5)
                if process.is_alive():
                    raise CatalogError('JOB_BUSY', '任务进程尚未退出，请稍后重试')
                self.processes.pop(job_id, None)
                self.started.pop(job_id, None)
                process.close()
            workspace_id = job['workspace_id']
            with self.store.generation_lock(workspace_id):
                try:
                    active = self.store.get('index', workspace_id)['generation']
                except CatalogError:
                    active = None
                if active == job_id:
                    raise CatalogError('JOB_ACTIVE', '该任务是当前生效索引，请先重新索引后再删除')
                generations = self.data_dir / 'workspaces' / workspace_id / 'generations'
                freed, removed = self.drop_generation(generations, job_id)
                self.store.delete('job', job_id)
                self.store.audit('admin', 'job.remove', workspace_id, job_id)
                return {'id': job_id, 'deleted': True, 'removed_generation': removed, 'freed_bytes': freed}

    def prune(self, workspace_id=None):
        """清理非活跃 generation 目录：保留活跃索引与排队/运行中任务的代际，删除其余垃圾。

        ``workspace_id`` 为空时对所有已登记项目执行；返回删除数量、释放字节、保留的
        代号与处理的项目数。活跃 generation 的目录被 ``index.workspace_file`` 引用，
        删除会破坏查询；``queued``/``running`` 任务的目录正被子进程写入，删除会损坏
        在途索引，因此二者都始终保留。
        """
        with self.lifecycle_lock:
            workspace_ids = ([item['workspace_id'] for item in self.catalog.list(1000)['items']]
                             if workspace_id is None else [workspace_id])
            removed, freed, kept, workspaces = 0, 0, [], 0
            for wid in workspace_ids:
                with self.store.generation_lock(wid):
                    generations = self.data_dir / 'workspaces' / wid / 'generations'
                    if generations.is_symlink() or not generations.is_dir():
                        continue
                    try:
                        active = self.store.get('index', wid)['generation']
                    except CatalogError:
                        active = None
                    # 除活跃索引外，还必须保留排队/运行中任务的代际目录：索引子进程正在其中写入，
                    # 删除会损坏在途索引，随后成功发布还会指向一个已不存在的 generation。
                    protected = {job['id'] for job in self.store.list('job', workspace_id=wid, limit=1000)
                                 if job['status'] in {'queued', 'running'}}
                    protected.update(self.processes)
                    if active:
                        protected.add(active)
                    workspaces += 1
                    for entry in sorted(generations.iterdir()):
                        if entry.name in protected:
                            kept.append(entry.name)
                            continue
                        count, deleted = self.drop_generation(generations, entry.name)
                        if deleted:
                            removed += 1
                            freed += count
            self.store.audit('admin', 'job.prune', workspace_id or '')
            return {'removed': removed, 'freed_bytes': freed, 'kept': kept, 'workspaces': workspaces}

    async def start(self):
        for job in self.pending():
            if job['status'] == 'running':
                self.store.update('job', job['id'], {'status': 'interrupted', 'finished_at': now()})
                self._cleanup_unpublished_generation(job['workspace_id'], job['id'])
        self.task = asyncio.create_task(self.loop())
        self.wiki_task = asyncio.create_task(self.wiki_loop())
        self.source_sync.task = asyncio.create_task(self.source_sync.loop())

    def sync_wikis(self):
        sources = WikiSources(self.store, self.catalog)
        for source in sources.sources():
            if source['status'] == 'active' and source['auto_sync']:
                try:
                    sources.sync(source['id'])
                except CatalogError:
                    pass  # 单来源失败记录在来源状态中，不中断其它来源。
        # 比较持久快照标识，避免同步与正在运行的索引重叠时丢失更新。
        associated = {w for s in sources.sources() if s['status'] == 'active' and s['auto_sync']
                      for w in s['workspace_ids']}
        for workspace_id in associated:
            try:
                index = self.store.get('index', workspace_id)
            except CatalogError:
                index = {}
            if index.get('wiki_signature') != sources.signature(workspace_id):
                try:
                    if index and getattr(self, 'knowledge_tasks', None):
                        self.knowledge_tasks.enqueue_refresh(workspace_id, automatic=True)
                    else:
                        self.enqueue(workspace_id, 'admin', automatic=True)
                except CatalogError:
                    pass

    async def wiki_loop(self):
        while not self.stopping:
            await asyncio.sleep(1)
            if self.stopping:
                break
            await asyncio.to_thread(self.sync_wikis)
            for _ in range(59):
                if self.stopping:
                    return
                await asyncio.sleep(1)

    async def loop(self):
        context = multiprocessing.get_context('spawn')
        while not self.stopping:
            with self.lifecycle_lock:
                for job_id, process in list(self.processes.items()):
                    job = self.store.get('job', job_id)
                    if job['status'] == 'cancelled':
                        if process.is_alive():
                            stop_process(process)
                    if (self.limits.timeout_seconds and process.is_alive()
                            and time.monotonic() - self.started.get(job_id, 0) > self.limits.timeout_seconds):
                        # 可选看门狗：默认关闭（timeout_seconds=0），开启后超时有序失败并保留上一代索引。
                        stop_process(process)
                        self.store.update('job', job_id, {'status': 'failed',
                            **failure_receipt(CatalogError('INDEX_TIMEOUT', f'索引超过 {self.limits.timeout_seconds} 秒未完成，已终止；上一代索引仍可读取。'), phase=job.get('phase', ''), subject=job_id),
                            'finished_at': now()})
                    if not process.is_alive():
                        process.join(timeout=.1)
                        latest = self.store.get('job', job_id)
                        if latest['status'] == 'running':
                            latest = self.store.update('job', job_id, {'status': 'failed', **failure_receipt(CatalogError('WORKER_EXITED', '索引进程提前退出，请检查资源后手动重试'), phase=job.get('phase', ''), subject=job_id), 'finished_at': now()})
                        self.processes.pop(job_id)
                        self.started.pop(job_id)
                        self.allocations.pop(job_id, None)
                        process.close()
                        if latest['status'] in {'cancelled', 'failed', 'interrupted'}:
                            self._cleanup_unpublished_generation(latest['workspace_id'], job_id)
                pending = self.pending()
                slots = min(self.settings()['max_projects'], cpu_budget())
                queued_jobs = [item for item in pending if item['status'] == 'queued']
                queued_remaining = len(queued_jobs)
                for job in queued_jobs:
                    if len(self.processes) >= slots:
                        break
                    # 统一准入预算：已运行项目主进程 + 已分配文件 worker 占满 CPU 预算时暂缓启动新项目。
                    used_budget = len(self.processes) + sum(self.allocations.values())
                    if used_budget >= cpu_budget():
                        break
                    try:
                        workspace = self.catalog.get(job['workspace_id'])
                        if workspace['status'] != 'active' or workspace['config_version'] != job['config_version']:
                            raise CatalogError('WORKSPACE_CHANGED', '项目配置已改变')
                        self.store.update('job', job['id'], {'status': 'running', 'started_at': now()})
                        # 按当前实际在跑 + 待启动项目数动态切分 CPU，并扣除已分配的文件 worker，
                        # 既避免空闲核浪费，也不突破全局 CPU 预算。
                        demand = min(slots, max(1, len(self.processes) + queued_remaining))
                        available = max(0, cpu_budget() - used_budget - 1)
                        workers = min(self.file_workers_for(demand), available)
                        workers = workers if workers > 1 else 0
                        process = context.Process(target=run_index, args=(
                            self.data_dir, self.database_url, workspace, job['id'], self.limits, workers))
                        process.start()
                        self.processes[job['id']], self.started[job['id']] = process, time.monotonic()
                        self.allocations[job['id']] = workers
                        queued_remaining -= 1
                    except Exception as exc:
                        queued_remaining -= 1
                        self.store.update('job', job['id'], {'status': 'failed', **failure_receipt(exc, phase='scheduling', subject=job['id']), 'finished_at': now()})
            await asyncio.sleep(.3)

    async def close(self):
        self.stopping = True
        self.source_sync.closing = True
        if self.source_sync.task:
            await asyncio.gather(self.source_sync.task, return_exceptions=True)
        if self.wiki_task:
            await asyncio.gather(self.wiki_task, return_exceptions=True)
        if self.task:
            # DB 故障可能结束调度任务；关闭时仍需收割全部子进程。
            await asyncio.gather(self.task, return_exceptions=True)
        for job_id, process in self.processes.items():
            if process.is_alive():
                stop_process(process)
            await asyncio.to_thread(process.join, 3)
            if process.is_alive():
                stop_process(process, force=True)
                await asyncio.to_thread(process.join, 1)
            process.close()
            try:
                job = self.store.get('job', job_id)
                if job['status'] == 'running':
                    self.store.update('job', job_id, {'status': 'interrupted', 'finished_at': now()})
                    self._cleanup_unpublished_generation(job['workspace_id'], job_id)
            except Exception:
                # 下次启动会把残留 running 状态恢复为 interrupted。
                pass
        self.processes.clear()
