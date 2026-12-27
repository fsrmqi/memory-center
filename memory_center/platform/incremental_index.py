"""内容哈希驱动的服务事实增量；旧代际只读，新代际独立可变数据库。"""
import hashlib
import json
import os
import shutil
import sqlite3
from pathlib import Path

from memory_center.core.foundation.catalog import CatalogError

SCHEMA = 1
# Preserve the existing b17 signature across UI and service releases.
# Bump when parser output, ownership or persisted graph semantics change.
FACTS_VERSION = '6.0.0b17'


def _service_config_hash(root, service):
    material = {'root': str(root), 'service': service, 'schema': SCHEMA, 'engine': FACTS_VERSION}
    return hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()


def source_manifest(root, workspace, digests, owned):
    # 支持多服务重叠归属：同一物理文件可能同时属于父服务与子服务，
    # 'services' 保存全部归属集合（排序），'service' 保留首个（最具体）归属以兼容旧读者。
    all_owners: dict[str, set[str]] = {}
    primary_owner: dict[str, str] = {}
    for key, paths in owned.items():
        for p in paths:
            p_str = str(p)
            all_owners.setdefault(p_str, set()).add(key)
            primary_owner.setdefault(p_str, key)
    entries = {}
    for path, digest in digests.items():
        rel = Path(path).relative_to(root).as_posix()
        svc_list = sorted(all_owners.get(path, ()))
        entries[rel] = {
            'hash': digest,
            'service': primary_owner.get(path, ''),
            'services': svc_list,
        }
    service_configs = {
        svc['service_id']: _service_config_hash(root, svc)
        for svc in workspace['services']
    }
    config = {'root': str(root), 'services': workspace['services'], 'schema': SCHEMA, 'engine': FACTS_VERSION}
    return {
        'schema': SCHEMA,
        'engine': FACTS_VERSION,
        'root': str(root),
        'config': hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest(),
        'service_configs': service_configs,
        'files': entries,
    }


def _row_owners(row):
    """提取清单文件条目的完整归属服务集合，兼容旧清单单字段 'service'。"""
    if not isinstance(row, dict):
        return set()
    multi = row.get('services')
    if isinstance(multi, list) and multi:
        return {str(s) for s in multi}
    single = row.get('service', '')
    return {str(single)}


def plan_incremental(previous, current, services):
    if not previous or previous.get('schema') != SCHEMA:
        return {'mode': 'full', 'reason': '基线缺失或配置／分析器版本变化', 'changed_services': list(services), 'reused_services': [],
                'added_files': len(current['files']), 'modified_files': 0, 'deleted_files': 0, 'changed_paths': list(current['files'])}
    old, new = previous['files'], current['files']
    added, removed = set(new) - set(old), set(old) - set(new)
    changed = {p for p in set(old) & set(new) if old[p] != new[p]}
    paths = sorted(added | removed | changed)
    if previous.get('config') != current['config']:
        prev_sc = previous.get('service_configs')
        curr_sc = current.get('service_configs')
        can_narrow = (
            isinstance(prev_sc, dict)
            and isinstance(curr_sc, dict)
            and previous.get('engine') == current.get('engine')
            and previous.get('root') == current.get('root')
            and not (set(prev_sc) - set(curr_sc))
        )
        if can_narrow:
            owners = {svc for p in paths for row in (old.get(p), new.get(p)) if isinstance(row, dict) for svc in _row_owners(row)}
            config_changed = {
                sid for sid in curr_sc
                if sid in services and prev_sc.get(sid) != curr_sc.get(sid)
            }
            affected = set(services) if '' in owners else (owners | config_changed)
            affected = {sid for sid in affected if sid in services}
            if affected or paths:
                return {'mode': 'incremental', 'reason': '服务级配置与内容哈希比较',
                        'changed_services': sorted(affected), 'reused_services': sorted(set(services) - affected),
                        'added_files': len(added), 'modified_files': len(changed), 'deleted_files': len(removed),
                        'changed_paths': paths}
            return {'mode': 'unchanged', 'reason': '服务级配置与内容哈希比较',
                    'changed_services': [], 'reused_services': sorted(services),
                    'added_files': 0, 'modified_files': 0, 'deleted_files': 0,
                    'changed_paths': []}
        # Legacy manifest without per-service hashes, root/engine change, or service removal:
        # fall back to full rebuild while reporting actual file deltas.
        return {'mode': 'full', 'reason': '配置或分析器版本变化',
                'changed_services': list(services), 'reused_services': [],
                'added_files': len(added), 'modified_files': len(changed), 'deleted_files': len(removed),
                'changed_paths': list(new)}
    owners = {svc for p in paths for row in (old.get(p), new.get(p)) if row for svc in _row_owners(row)}
    # 根级共享配置或资料不属于某个服务时保守重算所有服务。
    affected = set(services) if '' in owners else owners
    return {'mode': 'unchanged' if not paths else 'incremental', 'reason': '内容哈希比较',
            'changed_services': sorted(affected), 'reused_services': sorted(set(services) - affected),
            'added_files': len(added), 'modified_files': len(changed), 'deleted_files': len(removed), 'changed_paths': paths}


_CONFIG_OR_BUILD_NAMES = frozenset({
    'application.yml', 'application.yaml', 'bootstrap.yml', 'bootstrap.yaml',
    'pom.xml', 'build.gradle', 'build.gradle.kts', 'settings.gradle', 'settings.gradle.kts',
})
_REVERSE_DEP_EDGE_TYPES = (
    'CALLS_METHOD', 'CALLS', 'INJECTS_BEAN', 'READS_FIELD',
    'CALLS_SERVICE', 'DISPATCHES_TO', 'IMPLEMENTS_FEIGN', 'IMPORTS',
    'HANDLES_ENDPOINT', 'ROUTES_TO',
)


def _norm_rel(path: str) -> str:
    value = str(path).replace('\\', '/').strip('/')
    while value.startswith('./'):
        value = value[2:]
    return value


def compute_narrow_graph_paths(
    graph_db: Path,
    changed_paths: list[str],
    *,
    max_changed_files: int = 100,
    max_affected_files: int = 500,
) -> list[str] | None:
    """基于基线 graph.db 的反向依赖索引计算最小受影响文件集合。

    返回 ``None`` 表示改动涉及配置/构建文件或影响面超过阈值，调用方须安全回退全量关系重算。
    """
    from contextlib import closing

    if not changed_paths or len(changed_paths) > max_changed_files:
        return None
    normalized = sorted({_norm_rel(p) for p in changed_paths if p})
    if not normalized:
        return None
    for rel in normalized:
        name = rel.rsplit('/', 1)[-1].lower()
        if name in _CONFIG_OR_BUILD_NAMES or name.startswith(('application-', 'bootstrap-')):
            return None
    if not graph_db.is_file() or graph_db.is_symlink():
        return None
    # 同时兼容无 ./ 前缀与历史 ./ 前缀的 nodes.file_path。
    lookup_paths = sorted(set(normalized) | {f'./{p}' for p in normalized})
    try:
        with closing(sqlite3.connect(f'file:{graph_db}?mode=ro', uri=True)) as conn:
            marks = ','.join('?' for _ in lookup_paths)
            target_node_ids = [
                row[0] for row in conn.execute(
                    f'SELECT id FROM nodes WHERE file_path IN ({marks})', lookup_paths
                ).fetchall()
            ]
            caller_files: set[str] = set()
            if target_node_ids:
                type_marks = ','.join('?' for _ in _REVERSE_DEP_EDGE_TYPES)
                for offset in range(0, len(target_node_ids), 500):
                    batch = target_node_ids[offset:offset + 500]
                    id_marks = ','.join('?' for _ in batch)
                    rows = conn.execute(
                        f'''SELECT DISTINCT n.file_path
                            FROM edges e
                            JOIN nodes n ON n.id = e.source_id
                            WHERE e.target_id IN ({id_marks})
                              AND e.type IN ({type_marks})
                              AND n.file_path != ''
                            UNION
                            SELECT DISTINCT n.file_path
                            FROM edges e
                            JOIN nodes n ON n.id = e.target_id
                            WHERE e.source_id IN ({id_marks})
                              AND e.type = 'DISPATCHES_TO'
                              AND n.file_path != '' ''',
                        (*batch, *_REVERSE_DEP_EDGE_TYPES, *batch),
                    ).fetchall()
                    for row in rows:
                        caller_files.add(_norm_rel(row[0]))
                        if len(caller_files) + len(normalized) > max_affected_files:
                            return None
            affected = sorted(set(normalized) | caller_files)
            return affected if len(affected) <= max_affected_files else None
    except sqlite3.Error:
        return None


def seed_facts(previous_dir, directory):
    """复制可变事实库；仅 immutable 分片使用硬链接，绝不硬链接可变 graph.db。"""
    source_db = previous_dir / 'graph' / 'graph.db'
    if not source_db.is_file() or source_db.is_symlink():
        raise ValueError('事实库基线不可用')
    for name in ('index', 'graph'):
        source = previous_dir / name
        if source.is_symlink():
            raise ValueError('事实基线目录含符号链接')
        for path in source.rglob('*'):
            if path.is_symlink():
                raise ValueError('事实基线含符号链接')
            relative = path.relative_to(previous_dir)
            dest = directory / relative
            if path.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
            elif path.is_file() and not (path.name.endswith(('.lock', '-wal', '-shm')) or relative == Path('graph/graph.db')):
                if relative.parts[:2] == ('index', 'generations'):
                    # 统一图模式下不再复制内层分片代际，避免 6+ GiB 历史分片跨代际堆叠。
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, dest)
    target_db = directory / 'graph' / 'graph.db'
    target_db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(f'file:{source_db}?mode=ro', uri=True) as source, sqlite3.connect(target_db) as target:
        source.backup(target)
        if target.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise ValueError('事实库基线校验失败')


def load_baseline(store, workspace_id, directory, current, services):
    with store.generation_lock(workspace_id):
        try:
            index = store.get('index', workspace_id)
            previous_dir = Path(index['workspace_file']).parent
            expected = store.db.data_dir / 'workspaces' / workspace_id / 'generations'
            if previous_dir.parent != expected or previous_dir.is_symlink():
                raise ValueError('基线路径不匹配')
            manifest_file = previous_dir / 'source-manifest.json'
            if manifest_file.is_symlink():
                raise ValueError('基线清单含符号链接')
            previous = json.loads(manifest_file.read_text())
            if not isinstance(previous, dict) or not isinstance(previous.get('files'), dict):
                raise ValueError('基线清单无效')
            for path, row in previous['files'].items():
                relative = Path(path)
                if relative.is_absolute() or '..' in relative.parts or not isinstance(row, dict) or not isinstance(row.get('hash'), str) or row.get('service') not in ['', *services]:
                    raise ValueError('基线文件无效')
                multi = row.get('services')
                if multi is not None and (not isinstance(multi, list) or any(svc not in services for svc in multi)):
                    raise ValueError('基线多服务归属无效')
            plan = plan_incremental(previous, current, services)
            if plan['mode'] != 'full':
                seed_facts(previous_dir, directory)
                plan['baseline_generation'] = index['generation']
            return plan, previous
        except (CatalogError, OSError, ValueError, KeyError, TypeError, sqlite3.Error):
            # 损坏或旧基线回退全量，不让部分复制数据混进新发布。
            for name in ('index', 'graph'):
                if (directory / name).exists():
                    shutil.rmtree(directory / name)
            return plan_incremental(None, current, services), None
