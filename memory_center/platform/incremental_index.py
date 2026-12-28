"""内容哈希驱动的服务事实增量；旧代际只读，新代际独立可变数据库。"""
import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from memory_center.core.foundation.catalog import CatalogError

SCHEMA = 1
# Older partial graphs can lack incoming edges. Rebuild those facts once.
# Bump when parser output, ownership or persisted graph semantics change.
FACTS_VERSION = '6.0.0b31'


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


def _norm_rel(path: str) -> str:
    value = str(path).replace('\\', '/').strip('/')
    while value.startswith('./'):
        value = value[2:]
    return value


def java_facts_equal(paths, previous, current, targets, cache):
    """Only exact, position-inclusive Java facts may stop propagation."""
    if not cache or not paths or len(paths) > 100:
        return False
    for path in paths:
        target = targets.get(str(Path(current['root']) / path))
        if not target or not path.endswith('.java'):
            return False
        old = cache.get(*target, previous['files'][path]['hash'])
        new = cache.get(*target, current['files'][path]['hash'])
        # Feign targets depend on workspace constants beyond a single cache entry.
        if not old or old != new or not old.get('symbol') or old.get('feign'):
            return False
    return True


def reference_seeds(previous_db, current_db, changed, budget=100):
    """Include former misses and newly resolved callers, or fail closed."""
    if not changed or len(changed) > budget:
        return None
    seeds = set(changed)
    marks = ','.join('?' for _ in changed)
    try:
        with closing(sqlite3.connect(current_db.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            db.execute('ATTACH DATABASE ? AS old', (previous_db.resolve().as_uri() + '?mode=ro',))
            # A newly introduced declaration may bind an old unresolved call.
            # A newly ambiguous call may have lost its previous successful target.
            for schema in ('main', 'old'):
                other = 'old' if schema == 'main' else 'main'
                names = f'SELECT name FROM {schema}.cg_symbols WHERE path IN ({marks})'
                rows = db.execute(f"""
                    SELECT path FROM {other}.cg_pending WHERE name IN ({names})
                    UNION SELECT e.path FROM {schema}.cg_edges e
                      JOIN {schema}.cg_symbols s ON e.target=s.id WHERE s.path IN ({marks})
                    LIMIT ?""", (*changed, *changed, budget + 1))
                for (path,) in rows:
                    seeds.add(path)
                    if len(seeds) > budget:
                        return None
        return sorted(seeds)
    except sqlite3.Error:
        # Older indexes without the pending-name index are not trusted here.
        return None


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
    # Scope replacement removes *all* incident edges. Include every incoming
    # owner transitively, even across edge types, plus dispatched implementations.
    # Bound each frontier to stay below the SQLite bind limit on older builds.
    affected = set(normalized)
    pending = set(affected)
    if len(affected) > max_affected_files:
        return None
    try:
        with closing(sqlite3.connect(graph_db.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
            while pending:
                batch = [pending.pop() for _ in range(min(200, len(pending)))]
                paths = batch + [f'./{path}' for path in batch]
                marks = ','.join('?' for _ in paths)
                rows = conn.execute(
                    f"""SELECT DISTINCT owner.file_path
                        FROM nodes changed
                        JOIN edges e ON e.target_id = changed.id
                        JOIN nodes owner ON owner.id = e.source_id
                        WHERE changed.file_path IN ({marks})
                        UNION
                        SELECT child.file_path
                        FROM nodes changed
                        JOIN edges e ON e.source_id = changed.id
                        JOIN nodes child ON child.id = e.target_id
                        WHERE changed.file_path IN ({marks}) AND e.type = 'DISPATCHES_TO'""",
                    (*paths, *paths),
                )
                for (raw_path,) in rows:
                    path = _norm_rel(raw_path or '')
                    if not path or path in affected:
                        continue
                    affected.add(path)
                    if len(affected) > max_affected_files:
                        return None
                    pending.add(path)
            return sorted(affected)
    except sqlite3.Error:
        return None


def _clone_snapshot(source, target):
    """Clone extents only when a SQLite read snapshot has no pending WAL pages."""
    try:
        import fcntl
        with closing(sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            db.execute('BEGIN')
            db.execute('SELECT 1 FROM sqlite_master LIMIT 1').fetchone()
            wal = Path(str(source) + '-wal')
            if wal.exists() and wal.stat().st_size:
                return False
            with source.open('rb') as src, target.open('xb') as dest:
                # Linux FICLONE is atomic, never a hard link. Unsupported filesystems
                # (including cross-device mounts) use the online backup API below.
                fcntl.ioctl(dest, 0x40049409, src.fileno())
            return True
    except (ImportError, OSError, sqlite3.Error):
        return False


def _graph_identity(path):
    stat = path.stat()
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]


def _verified_graph(directory, path):
    receipt = directory / 'verified-graph.json'
    try:
        if not receipt.is_symlink() and receipt.is_file():
            identity = _graph_identity(path)
            if json.loads(receipt.read_text()) == identity:
                return identity
    except (ValueError, OSError):
        pass
    return None


def record_verified_graph(directory):
    """Only after a checked snapshot and a successful metadata-only transaction."""
    path = directory / 'graph' / 'graph.db'
    wal = path.with_name('graph.db-wal')
    if not wal.exists() or not wal.stat().st_size:
        receipt = directory / 'verified-graph.json'
        tmp = directory / '.tmp-verified-graph.json'
        tmp.write_text(json.dumps(_graph_identity(path)))
        tmp.replace(receipt)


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
                if relative.parts[:2] == ('index', 'generations') and not (
                        len(relative.parts) == 4 and path.name in {'contracts.json', 'manifest.json', 'topology.json'}):
                    # 统一图模式下不再复制内层分片代际，避免 6+ GiB 历史分片跨代际堆叠。
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, dest)
    target_db = directory / 'graph' / 'graph.db'
    target_db.parent.mkdir(parents=True, exist_ok=True)
    source_wal = source_db.with_name('graph.db-wal')
    try:
        pending_wal = source_wal.exists() and source_wal.stat().st_size > 0
    except OSError:
        pending_wal = True
    verified = None if pending_wal else _verified_graph(previous_dir, source_db)
    cloned = False if pending_wal else _clone_snapshot(source_db, target_db)
    with closing(sqlite3.connect(target_db)) as target:
        if not cloned:
            with closing(sqlite3.connect(source_db.resolve().as_uri() + '?mode=ro', uri=True)) as source:
                source.backup(target)
        try:
            still_no_wal = not source_wal.exists() or source_wal.stat().st_size == 0
        except OSError:
            still_no_wal = False
        # FICLONE is atomic. Only carry validation forward for the exact
        # same source inode, with no pending WAL and a complete target.
        trusted = (cloned and still_no_wal and verified and verified == _graph_identity(source_db)
                   and target_db.stat().st_size == verified[2])
        if not trusted and target.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise ValueError('事实库基线校验失败')
    return 'reflink' if cloned else 'backup'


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
                plan["snapshot"] = seed_facts(previous_dir, directory)
                plan['baseline_generation'] = index['generation']
            return plan, previous
        except (CatalogError, OSError, ValueError, KeyError, TypeError, sqlite3.Error):
            # 损坏或旧基线回退全量，不让部分复制数据混进新发布。
            for name in ('index', 'graph'):
                if (directory / name).exists():
                    shutil.rmtree(directory / name)
            return plan_incremental(None, current, services), None


def refresh_file_metadata(workspace_file, changes, manifest):
    """Reuse a service graph only after position-inclusive Java facts matched.

    The outer staging generation is private. Keep its existing service graph
    version, including unchanged diagnostics and contracts. Refresh every owner
    in the file mirror and preserve the File node's original primary owner.
    """
    from memory_center.core.contracting.static import diff_contract_snapshots
    from memory_center.core.storage.graph import GraphNode, node_id
    from memory_center.core.storage.workspace import WorkspaceStore

    workspace = WorkspaceStore(workspace_file)
    graph = workspace.memory_backend()
    try:
        files = workspace.read_json_prefer_backend('file-index.json', None)
        if not isinstance(files, list) or not files:
            return False
        changed = {str(Path(manifest['root']) / rel): rel for rel in changes}
        owners = {path: set() for path in changed}
        updates = {}
        for item in files:
            path = item.get('abs_path')
            if path not in changed:
                continue
            owners[path].add(item['project'])
            try:
                stat = Path(path).stat()
            except OSError:
                raise CatalogError('SOURCE_CHANGED', '源码文件已变化，未发布索引') from None
            item.update(source_size=stat.st_size, source_mtime_ns=stat.st_mtime_ns)
            key = node_id('File', item['path'])
            if key not in updates:
                row = graph.connect().execute("SELECT project FROM nodes WHERE id=? AND type='File'", (key,)).fetchone()
                if not row:
                    return False
                updates[key] = (row[0], None)
            if updates[key][0] == item['project']:
                updates[key] = (item['project'], GraphNode(key, 'File', Path(path).name, item['project'],
                                                           item['path'], metadata=item))
        if not updates or any(owners[p] != set(manifest['files'][rel]['services']) for p, rel in changed.items()):
            return False
        nodes = [node for _, node in updates.values()]
        if not all(nodes):
            return False
        graph.bulk_write(nodes, ())
        graph._upsert_search_rows(nodes)
        workspace.write_json('file-index.json', files)
        snapshot = workspace.read_json_prefer_backend('contract-snapshot.json', {})
        workspace.write_json('contract-diff.json', diff_contract_snapshots(snapshot, snapshot))
        return True
    finally:
        graph.close()
