"""服务 generation 的通用代码事实；稳定文件身份、导入绑定、保守调用解析。"""
import hashlib
import json
import posixpath
import sqlite3
import threading
import zlib
from collections import OrderedDict, defaultdict
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from typing import Any

from memory_center.core.indexing.language_registry import get_language_spec_for_extension
from memory_center.core.indexing.structural_parser import TreeSitterStructuralParser
from memory_center.platform.code_delta import InvalidBaseline, resolver_context, resolver_rows, write_delta
from memory_center.platform.module_resolution import alias_stems
from memory_center.platform.parse_cache import decode_structural, encode_structural

# 子进程内按语言缓存解析器；tree-sitter 解析器构造相对昂贵，
# 每个文件重建会让池化收益被构造开销吃掉。
_CHILD_PARSERS: dict[str, TreeSitterStructuralParser] = {}
_CHILD_JAVA_PARSER: Any = None


def _structural_cache_hit(cache, parser, language_name, digest):
    """按内容键取结构性解析结果；无缓存、解析器不可用或键为空时返回 ``None``。"""
    if cache is None or not parser.available or not digest:
        return None
    cached = cache.get(language_name, digest)
    return decode_structural(cached) if cached is not None else None


def parse_file_unit(item):
    """解析单个文件——工作池任务，故必须是模块级函数（spawn 按引用 pickle）。

    兼容 4 元组 ``(relative, abspath, digest, cache)`` 与 P3c 6 元组
    ``(relative, abspath, digest, cache, java_cache, java_target)``；
    冷未命中的 Java 文件仅调用一次 tree-sitter C 解析并同时产出结构图与 Java 服务事实缓存。
    """
    global _CHILD_JAVA_PARSER
    if len(item) == 6:
        relative, abspath, digest, cache, java_cache, java_target = item
    else:
        relative, abspath, digest, cache = item
        java_cache, java_target = None, None
    spec = get_language_spec_for_extension(Path(abspath).suffix)
    if spec is None:
        return relative, '', 'unsupported', '', None
    try:
        parser = _CHILD_PARSERS.get(spec.name)
        if parser is None:
            parser = TreeSitterStructuralParser(spec.name)
            _CHILD_PARSERS[spec.name] = parser
        hit = _structural_cache_hit(cache, parser, spec.name, digest)
        if hit is not None:
            return relative, spec.name, hit.raw.get('parse_status', 'unavailable'), digest, hit
        text = Path(abspath).read_text(encoding='utf-8', errors='replace')
        if not digest:
            digest = hashlib.sha256(text.encode()).hexdigest()
            hit = _structural_cache_hit(cache, parser, spec.name, digest)
            if hit is not None:
                return relative, spec.name, hit.raw.get('parse_status', 'unavailable'), digest, hit
        # P3c 单次 AST 解析：冷 Java 文件共享同一棵 tree-sitter AST 给 structural 与 Java 解析器。
        if (
            spec.name == 'java'
            and parser.available
            and java_cache is not None
            and java_target is not None
            and getattr(parser, '_parser', None) is not None
        ):
            from memory_center.core.indexing.structural_parser import walk_structural_from_tree

            source_bytes = text.encode('utf-8')
            with parser._parse_lock:
                tree = parser._parser.parse(source_bytes)
            result = walk_structural_from_tree('java', tree.root_node, text, source_bytes)
            status = result.raw.get('parse_status', 'unavailable')
            if cache is not None:
                cache.put(spec.name, digest, value=encode_structural(result))
            java_project, java_rel = java_target
            if java_cache.get(java_project, java_rel, digest) is None:
                try:
                    from memory_center.core.indexing.reindex import parse_java_artifacts_from_text
                    from memory_center.core.indexing.tree_sitter_parser import TreeSitterJavaParser

                    if _CHILD_JAVA_PARSER is None:
                        _CHILD_JAVA_PARSER = TreeSitterJavaParser()
                    artifacts = parse_java_artifacts_from_text(
                        java_project, java_rel, text,
                        java_root=tree.root_node, java_parser=_CHILD_JAVA_PARSER,
                    )
                    java_cache.put(
                        java_project, java_rel, digest,
                        value={'symbol': artifacts['symbol_payload'], 'apis': artifacts['apis'],
                               'mq': artifacts['mq'], 'feign': artifacts['feign']},
                    )
                except Exception:
                    pass
            return relative, spec.name, status, digest, result
        result = parser.parse(text, relative)
        status = result.raw.get('parse_status', 'unavailable') if parser.available else 'unavailable'
        if cache is not None and parser.available:
            cache.put(spec.name, digest, value=encode_structural(result))
        return relative, spec.name, status, digest, result
    except Exception as exc:
        return relative, spec.name, f'failed:{type(exc).__name__}', '', None


def build_code_graph(root, files, progress=None, pool=None, cache=None, digests=None,
                     java_cache=None, java_targets=None, *, persist_context=False, baseline=None):
    """构建通用代码图；传入 ``java_cache`` 与 ``java_targets`` 时启用 P3c 单次 Java AST 解析。"""
    units, symbols, coverage = {}, [], {}
    digests = digests or {}
    java_targets = java_targets or {}
    parse_files = [p for p in files if get_language_spec_for_extension(p.suffix) is not None]
    if java_cache is not None and java_targets:
        units_input = [
            (p.relative_to(root).as_posix(), str(p), digests.get(str(p), ''), cache,
             java_cache, java_targets.get(str(p)))
            for p in parse_files
        ]
    else:
        units_input = [(p.relative_to(root).as_posix(), str(p), digests.get(str(p), ''), cache) for p in parse_files]
    if pool is not None and pool.parallel:
        if cache is not None:
            # 优先在本进程命中已有解析缓存，只把未命中项派发给工作池，
            # 避免热缓存场景承担无谓的进程启动与 IPC 序列化开销。
            outcomes: list[Any] = [None] * len(units_input)
            miss_indices: list[int] = []
            miss_inputs: list[Any] = []
            for idx, item in enumerate(units_input):
                relative, abspath, digest, item_cache = item[0], item[1], item[2], item[3]
                if digest:
                    spec = get_language_spec_for_extension(Path(abspath).suffix)
                    if spec is not None:
                        parser = _CHILD_PARSERS.get(spec.name)
                        if parser is None:
                            parser = TreeSitterStructuralParser(spec.name)
                            _CHILD_PARSERS[spec.name] = parser
                        hit = _structural_cache_hit(item_cache, parser, spec.name, digest)
                        if hit is not None:
                            outcomes[idx] = (relative, spec.name, hit.raw.get('parse_status', 'unavailable'), digest, hit)
                            continue
                miss_indices.append(idx)
                miss_inputs.append(item)
            if miss_inputs:
                miss_outcomes = pool.map(parse_file_unit, miss_inputs)
                for idx, outcome in zip(miss_indices, miss_outcomes, strict=True):
                    outcomes[idx] = outcome
        else:
            outcomes = pool.map(parse_file_unit, units_input)
    else:
        outcomes = [parse_file_unit(item) for item in units_input]
    for number, (relative, language, status, digest, result) in enumerate(outcomes, 1):
        coverage[relative] = {'language': language, 'status': status, 'hash': digest}
        if result is not None:
            units[relative] = result
            for kind, declarations in [('Class', result.classes), ('Function', result.functions)]:
                for declaration in declarations:
                    key = f'{relative}:{kind}:{declaration.qualified_name}:{declaration.line}'
                    symbols.append({'id': 'symbol_' + hashlib.sha256(key.encode()).hexdigest(), 'type': kind,
                                    'name': declaration.name, 'qualified_name': declaration.qualified_name,
                                    'parent': declaration.qualified_name.rpartition('.')[0] if result.language == 'go' and declaration.kind == 'method' else declaration.parent_qualified_name, 'path': relative,
                                    'line': declaration.line, 'end_line': declaration.end_line,
                                    'language': language, 'module': result.module or '', 'hash': digest})
        if progress:
            progress('parsing', number, len(parse_files), 'files')
    context = list(resolver_rows(units, symbols, coverage)) if persist_context else []
    changed_units = list(units.items())
    changed_symbols = len(symbols)
    incomplete = set()
    if baseline:
        if not all(row['status'] == 'parsed' for row in coverage.values()):
            raise InvalidBaseline
        db, manifest = baseline
        other_units, other_symbols, incomplete = resolver_context(db, coverage, manifest, context, _symbol_row_to_dict, units)
        units.update(other_units)
        symbols.extend(other_symbols)

    by_name, by_qualified, by_language_name = defaultdict(list), defaultdict(list), defaultdict(list)
    classes_by_path_name, classes_by_path_qname = defaultdict(list), defaultdict(list)
    classes_by_lang_qname, classes_by_lang_name = defaultdict(list), defaultdict(list)
    methods_by_lang_name_receiver = defaultdict(list)
    for symbol in symbols:
        if symbol['type'] == 'Function':
            by_name[(symbol['path'], symbol['name'])].append(symbol)
            by_qualified[(symbol['path'], symbol['qualified_name'])].append(symbol)
            by_language_name[(symbol['language'], symbol['name'])].append(symbol)
            if symbol['language'] == 'java':
                simple_parent = symbol['parent'].rsplit('.', 1)[-1]
                methods_by_lang_name_receiver[('java', symbol['name'], simple_parent)].append(symbol)
        elif symbol['type'] == 'Class':
            classes_by_path_name[(symbol['path'], symbol['name'])].append(symbol)
            classes_by_path_qname[(symbol['path'], symbol['qualified_name'])].append(symbol)
            classes_by_lang_qname[(symbol['language'], symbol['qualified_name'])].append(symbol)
            classes_by_lang_name[(symbol['language'], symbol['name'])].append(symbol)
    imports_by_path = {path: set(result.imports) for path, result in units.items()}

    def functions(path, name):
        candidates = by_name[(path, name)] + by_qualified[(path, name)]
        return list({s['id']: s for s in candidates}.values())

    @lru_cache(maxsize=10000)
    def module_files(path, module, language):
        if language in {'typescript', 'tsx', 'javascript', 'vue'}:
            bases = ([posixpath.normpath(posixpath.join(posixpath.dirname(path), module))]
                     if module.startswith('.') else alias_stems(root, path, module))
            stems = [candidate for base in bases for candidate in
                     [base, *[base + ext for ext in ['.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '.vue']],
                      *[base + '/index' + ext for ext in ['.ts', '.tsx', '.js', '.jsx']]]]
            # 多个候选文件也是歧义，不选择第一个。
            return [p for p in stems if p in units]
        if language == 'python':
            if module.startswith('.'):
                dots = len(module) - len(module.lstrip('.'))
                base = posixpath.dirname(path)
                for _ in range(dots - 1):
                    base = posixpath.dirname(base)
                module = module[dots:]
            else:
                base = ''
            stem = posixpath.join(base, module.replace('.', '/'))
            return [p for p in [stem + '.py', stem + '/__init__.py'] if p in units]
        if language == 'go':
            # 由 go.mod 的模块身份定位本项目包；外部依赖保留未解析。
            directory = (Path(root) / path).parent
            while directory.is_relative_to(root):
                module_file = directory / 'go.mod'
                if module_file.is_file():
                    import re
                    match = re.search(r'^module\s+(\S+)', module_file.read_text(encoding='utf-8'), re.M)
                    if match and (module == match[1] or module.startswith(match[1] + '/')):
                        base = posixpath.normpath(posixpath.join(directory.relative_to(root).as_posix(), module[len(match[1]):].lstrip('/')))
                        if base == '.':
                            base = ''
                        return [p for p, r in units.items() if r.language == 'go' and posixpath.dirname(p) == base]
                if directory == root:
                    break
                directory = directory.parent
        return []

    def exported_targets(path, name, seen=frozenset()):
        key = (path, name)
        if key in seen or len(seen) >= 32:
            return []
        result = units[path]
        actual = result.raw.get('exports', {}).get(name, '')
        targets = functions(path, actual) if actual else []
        if actual and not targets:
            for binding in result.raw.get('import_bindings', []):
                if binding['local'] == actual and binding['symbol'] != '*':
                    for destination in module_files(path, binding['module'], result.language):
                        targets.extend(exported_targets(destination, binding['symbol'], seen | {key}))
        for forward in result.raw.get('reexports', []):
            if forward['exported'] not in {name, '*'} or (name == 'default' and forward['exported'] == '*'):
                continue
            symbol = name if forward['symbol'] == '*' else forward['symbol']
            for target in module_files(path, forward['module'], result.language):
                targets.extend(exported_targets(target, symbol, seen | {key}))
        return list({s['id']: s for s in targets}.values())

    def inherited_methods(path, owner, name, seen=frozenset()):
        key = (path, owner)
        if key in seen or len(seen) >= 16:
            return []
        result = units[path]
        result_imports = imports_by_path[path]
        owner_package = owner.rpartition('.')[0]
        targets = []
        for base in result.raw.get('inheritance', {}).get(owner, []):
            # 使用预索引字典替代对全量 symbols 的线性扫描，消除大项目 O(N²) 瓶颈；
            # 按 symbol id 去重，保持与原有匹配条件完全一致。
            seen_ids: set[str] = set()
            classes = []
            for bucket in (
                classes_by_path_name[(path, base)],
                classes_by_path_qname[(path, base)],
                classes_by_lang_qname[(result.language, base)] if result.language == 'java' else (),
                classes_by_lang_name[(result.language, base)] if result.language == 'java' else (),
            ):
                for s in bucket:
                    sid = s['id']
                    if sid in seen_ids or s['language'] != result.language:
                        continue
                    if (s['path'] == path and (s['name'] == base or s['qualified_name'] == base)) or (
                        result.language == 'java' and s['qualified_name'] == base
                    ) or (
                        result.language == 'java' and s['name'] == base and (
                            s['qualified_name'] in result_imports or s['qualified_name'].rpartition('.')[0] == owner_package
                        )
                    ):
                        seen_ids.add(sid)
                        classes.append(s)
            if result.language == 'python' and not classes:
                for binding in result.raw.get('import_bindings', []):
                    if binding['local'] != base:
                        continue
                    for mod_path in module_files(path, binding['module'], 'python'):
                        for s in classes_by_path_name[(mod_path, binding['symbol'])]:
                            if s['id'] not in seen_ids:
                                seen_ids.add(s['id'])
                                classes.append(s)
            if len(classes) != 1:
                continue
            parent = classes[0]
            direct = functions(parent['path'], parent['qualified_name'] + '.' + name)
            targets.extend(direct or inherited_methods(parent['path'], parent['qualified_name'], name, seen | {key}))
        return list({s['id']: s for s in targets}.values())

    edges, unresolved = [], []
    if progress:
        progress('relations', 0, len(changed_units), 'files')
    for number, (path, result) in enumerate(changed_units, 1):
        for call in result.calls:
            callers = by_qualified[(path, call.caller_qualified_name)]
            text = call.callee_text
            receiver = call.receiver_text
            if receiver and text.startswith(receiver + '.'):
                name = text[len(receiver) + 1:]
            elif receiver:
                name = text
            elif '.' in text:
                receiver, name = text.rsplit('.', 1)
            else:
                name = text
            candidates, reason = [], 'unresolved'
            if len(callers) == 1:
                caller = callers[0]
                owner = caller['parent']
                bound_receiver = result.raw.get('receivers', {}).get(call.caller_qualified_name)
                if receiver in {'self', 'cls', 'this', bound_receiver} and receiver:
                    candidates = functions(path, owner + '.' + name)
                    reason = 'same_owner'
                    if not candidates:
                        candidates = inherited_methods(path, owner, name)
                        reason = 'inherited_method'
                elif not receiver:
                    scope = call.caller_qualified_name
                    while True:
                        # 嵌套函数、递归、同级声明；不走同名类成员的全局回退。
                        candidates = functions(path, scope + '.' + name)
                        if candidates or not scope:
                            break
                        scope = scope.rpartition('.')[0]
                    if not candidates:
                        candidates = [s for s in functions(path, name) if not s['parent'] or
                                      (result.language == 'go' and s['parent'] == result.module)]
                    reason = 'lexical_scope'
                    if not candidates and result.language == 'java':
                        candidates = inherited_methods(path, owner, name)
                        reason = 'inherited_method'
                    if result.language == 'go' and not candidates:
                        candidates = [s for s in by_language_name[('go', name)] if s['parent'] == result.module and
                                      posixpath.dirname(s['path']) == posixpath.dirname(path)]
                        reason = 'same_package'
                key = receiver or name
                binding_scopes = call.caller_qualified_name.split('.')
                shadowed = any(key in result.raw.get('local_bindings', {}).get('.'.join(binding_scopes[:i]), [])
                               for i in range(1, len(binding_scopes) + 1))
                if shadowed and reason not in {'same_owner', 'inherited_method'}:
                    candidates = [c for c in candidates if c['qualified_name'].startswith(call.caller_qualified_name + '.')]
                if not candidates and not shadowed:
                    bindings = [b for b in result.raw.get('import_bindings', []) if b['local'] == key]
                    if len(bindings) == 1:
                        binding = bindings[0]
                        target_name = name if binding['namespace'] else binding['symbol']
                        target_paths = module_files(path, binding['module'], result.language)
                        for target_path in target_paths:
                            actual_name = target_name
                            if result.language in {'typescript', 'tsx', 'javascript', 'vue'}:
                                candidates.extend(exported_targets(target_path, target_name))
                                continue
                            if result.language == 'go' and not target_name[:1].isupper():
                                continue
                            if actual_name:
                                candidates.extend(c for c in functions(target_path, actual_name)
                                                  if not c['parent'] or (c['language'] == 'go' and c['parent'] == c['module']))
                        reason = 'explicit_import'
                if not candidates and not shadowed and result.language == 'java' and receiver:
                    imported = imports_by_path[path]
                    own_package = caller['qualified_name'].rsplit('.', 2)[0] if '.' in owner else ''
                    candidates = [s for s in methods_by_lang_name_receiver[('java', name, receiver)]
                                  if s['parent'] in imported or s['parent'].rpartition('.')[0] == own_package]
                    reason = 'qualified_type'
            if coverage[path]['status'] != 'parsed':
                candidates = []
            candidates = [c for c in candidates if c['path'] not in incomplete and
                          (c['path'] not in coverage or coverage[c['path']]['status'] == 'parsed')]
            if len(callers) == len(candidates) == 1:
                edges.append({'source': callers[0]['id'], 'target': candidates[0]['id'], 'line': call.line,
                              'path': path, 'type': 'CALLS', 'resolution': reason, 'evidence_level': 'INFERRED' if reason in {'qualified_type', 'inherited_method'} else 'EXTRACTED'})
            else:
                unresolved.append({'caller': call.caller_qualified_name, 'callee': text, 'path': path,
                                   'line': call.line, 'reason': 'ambiguous' if len(candidates) > 1 or len(callers) > 1 else 'unresolved'})
        if progress:
            progress('relations', number, len(changed_units), 'files')
    del symbols[changed_symbols:]
    graph = {'schema': 1, 'symbols': symbols, 'edges': edges, 'unresolved': unresolved, 'coverage': coverage}
    if persist_context:
        graph['context'] = context
    return graph


_LIKELY_EXTERNAL_CALLEES = frozenset({
    # JDK collections / strings / streams / objects / exceptions
    'get', 'put', 'add', 'addAll', 'remove', 'contains', 'containsKey', 'containsValue',
    'size', 'isEmpty', 'clear', 'equals', 'hashCode', 'toString', 'clone',
    'length', 'substring', 'trim', 'strip', 'split', 'replace', 'replaceAll',
    'startsWith', 'endsWith', 'toLowerCase', 'toUpperCase', 'format', 'valueOf',
    'stream', 'filter', 'map', 'flatMap', 'collect', 'forEach', 'findFirst', 'orElse',
    'orElseThrow', 'isPresent', 'of', 'ofNullable', 'empty', 'asList', 'sort',
    'printStackTrace', 'getMessage', 'getCause', 'append', 'close', 'read', 'write',
    # Logging / common Java utility libraries (SLF4J, Commons, Hutool, FastJSON/Jackson)
    'info', 'debug', 'warn', 'error', 'trace', 'isNotEmpty', 'isBlank', 'isNotBlank',
    'isNull', 'nonNull', 'requireNonNull', 'copyProperties', 'toJSONString', 'parseObject',
    'parseArray', 'now', 'parse', 'today', 'toInt', 'toStr', 'formatDate', 'parseDate',
    # Test frameworks (JUnit / Mockito)
    'assertEquals', 'assertNotNull', 'assertNull', 'assertTrue', 'assertFalse',
    'assertThrows', 'when', 'thenReturn', 'thenThrow', 'verify', 'any', 'eq', 'mock',
})


def coverage_summary(graph):
    from collections import Counter

    statuses = Counter(value['status'] for value in graph['coverage'].values())
    languages = Counter(value['language'] for value in graph['coverage'].values())
    incomplete = sum(count for status, count in statuses.items() if status != 'parsed')
    unresolved_items = graph['unresolved']
    external_est = sum(
        1 for item in unresolved_items
        if item.get('reason') == 'unresolved' and item.get('callee', '').rsplit('.', 1)[-1] in _LIKELY_EXTERNAL_CALLEES
    )
    unique_symbol_count = len({s['id'] for s in graph['symbols'] if 'id' in s})
    return {'languages': dict(languages), 'statuses': dict(statuses), 'files': len(graph['coverage']),
            'complete': incomplete == 0, 'incomplete_files': incomplete,
            'symbol_count': unique_symbol_count, 'resolved_calls': len(graph['edges']),
            'unresolved_calls': len(unresolved_items),
            'estimated_external_calls': external_est,
            'estimated_internal_unresolved': max(0, len(unresolved_items) - external_est)}


def claim_boundary(graph, scope_unresolved=(), *, require_no_unresolved=False):
    """判断空结果能否作为否定结论，返回 (是否允许, 原因)。

    只有在覆盖完整、且相关范围内没有未解析调用时，才允许断言“不存在”。动态分派、
    继承/接口分派、匿名回调、外部依赖与跨语言调用都不会进入代码图，因此默认不放行，
    否则调用方会把“未解析”误读成“无调用方”并据此删除代码。
    """
    incomplete = sorted(path for path, value in graph['coverage'].items() if value['status'] != 'parsed')
    if incomplete:
        return False, f'{len(incomplete)} 个文件未完整解析（例如 {incomplete[0]}），覆盖不完整'
    if scope_unresolved:
        return False, f'锚点仍有 {len(scope_unresolved)} 个未解析调用（动态分派或外部依赖等）'
    if require_no_unresolved and graph['unresolved']:
        return False, f'索引范围内仍有 {len(graph["unresolved"])} 个未解析调用，可能隐藏调用方'
    return True, ''


def symbol_fresh(root, symbol):
    try:
        root = Path(root).resolve()
        path = root / symbol['path']
        if path.is_symlink() or not path.resolve().is_relative_to(root) or path.stat().st_size > 1024 * 1024:
            return False
        text = path.read_text(encoding='utf-8', errors='replace')
        return hashlib.sha256(text.encode()).hexdigest() == symbol['hash']
    except OSError:
        return False


_CG_CONN_LOCAL = threading.local()
_CG_CONN_MAX = 8
_CG_QUERY_CACHE_LOCK = threading.Lock()
_CG_QUERY_CACHE: OrderedDict[tuple, dict] = OrderedDict()
_CG_QUERY_CACHE_MAX = 256


def _db_file_signature(db_path: Path) -> tuple[int, int, int, int]:
    st = db_path.stat()
    return (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)


def _sqlite_ro_uri(db_path: Path) -> str:
    from urllib.parse import quote

    return f'file:{quote(str(db_path), safe="/:")}?mode=ro'


def _get_code_graph_conn(db_path: Path) -> sqlite3.Connection:
    """线程本地复用只读 code-graph.db 连接（带 256 MiB mmap 与 LRU 上限），按 inode/mtime 自动重开。"""
    cache: OrderedDict | None = getattr(_CG_CONN_LOCAL, 'conns', None)
    if cache is None:
        cache = OrderedDict()
        _CG_CONN_LOCAL.conns = cache
    key = str(db_path)
    sig = _db_file_signature(db_path)
    entry = cache.get(key)
    if entry is not None and entry[0] == sig:
        cache.move_to_end(key)
        return entry[1]
    if entry is not None:
        try:
            entry[1].close()
        except Exception:
            pass
        cache.pop(key, None)
    conn = sqlite3.connect(_sqlite_ro_uri(db_path), uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA query_only=ON')
    conn.execute('PRAGMA mmap_size=268435456')
    conn.execute('PRAGMA cache_size=-65536')
    cache[key] = (sig, conn)
    while len(cache) > _CG_CONN_MAX:
        _old_key, (_old_sig, old_conn) = cache.popitem(last=False)
        try:
            old_conn.close()
        except Exception:
            pass
    return conn


def _clear_code_graph_cache(gen_dir: Path | None = None) -> None:
    with _CG_QUERY_CACHE_LOCK:
        if gen_dir is None:
            _CG_QUERY_CACHE.clear()
        else:
            prefix = str(gen_dir)
            for k in [k for k in _CG_QUERY_CACHE if k[0] == prefix]:
                _CG_QUERY_CACHE.pop(k, None)


def write_code_graph_sqlite(directory: Path, graph: dict) -> Path:
    """把通用代码图写入只读索引 SQLite（code-graph.db），替代每查必反序列化 374 MB JSON。

    使用 Load-then-Index + 排序批量写入 + auto_vacuum=INCREMENTAL，无 WAL 开销。
    """
    db_path = directory / 'code-graph.db'
    tmp_path = directory / '.tmp-code-graph.db'
    if tmp_path.exists():
        tmp_path.unlink()
    cov = coverage_summary(graph)
    incomplete = sorted(path for path, value in graph['coverage'].items() if value['status'] != 'parsed')
    meta_rows = [
        ('schema', str(graph.get('schema', 1))),
        ('coverage_summary', json.dumps(cov, ensure_ascii=False)),
        ('incomplete_count', str(len(incomplete))),
        ('incomplete_sample', incomplete[0] if incomplete else ''),
        ('has_unresolved', '1' if graph.get('unresolved') else '0'),
    ]
    symbol_rows = sorted(
        (
            (
                s['id'], s['type'], s['name'], s['qualified_name'], s['parent'],
                s['path'], int(s['line']), int(s['end_line']), s['language'],
                s['module'], s['hash'], f"{s['path']}:{s['qualified_name']}",
            )
            for s in graph.get('symbols', ())
        ),
        key=lambda r: r[0],
    )
    edge_rows = [
        (
            e['source'], e['target'], int(e['line']), e['path'],
            e['type'], e['resolution'], e['evidence_level'],
        )
        for e in graph.get('edges', ())
    ]
    unresolved_rows = [
        (u['path'], u['caller'], u['callee'], int(u['line']), u['reason'])
        for u in graph.get('unresolved', ())
    ]
    conn = sqlite3.connect(str(tmp_path))
    try:
        conn.execute('PRAGMA auto_vacuum=INCREMENTAL')
        conn.execute('PRAGMA journal_mode=OFF')
        conn.execute('PRAGMA synchronous=OFF')
        conn.execute('PRAGMA temp_store=MEMORY')
        conn.execute('''CREATE TABLE cg_units(path TEXT PRIMARY KEY,language TEXT NOT NULL,
                        digest TEXT NOT NULL,status TEXT NOT NULL,declarations INTEGER NOT NULL,
                        surface BLOB NOT NULL,payload BLOB NOT NULL) WITHOUT ROWID''')
        conn.executemany('INSERT INTO cg_units VALUES(?,?,?,?,?,?,?)', graph.get('context', ()))
        conn.execute('CREATE TABLE cg_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        conn.execute(
            '''CREATE TABLE cg_symbols(
                id TEXT PRIMARY KEY, type TEXT NOT NULL, name TEXT NOT NULL,
                qualified_name TEXT NOT NULL, parent TEXT NOT NULL, path TEXT NOT NULL,
                line INTEGER NOT NULL, end_line INTEGER NOT NULL, language TEXT NOT NULL,
                module TEXT NOT NULL, hash TEXT NOT NULL, path_qualified TEXT NOT NULL
            )'''
        )
        conn.execute(
            '''CREATE TABLE cg_edges(
                source TEXT NOT NULL, target TEXT NOT NULL, line INTEGER NOT NULL,
                path TEXT NOT NULL, type TEXT NOT NULL, resolution TEXT NOT NULL,
                evidence_level TEXT NOT NULL
            )'''
        )
        conn.execute(
            '''CREATE TABLE cg_unresolved(
                path TEXT NOT NULL, caller TEXT NOT NULL, callee TEXT NOT NULL,
                line INTEGER NOT NULL, reason TEXT NOT NULL
            )'''
        )
        conn.executemany('INSERT OR REPLACE INTO cg_meta VALUES(?,?)', meta_rows)
        # 真实大项目可能存在同名重载/重复声明产生相同 symbol id，使用 INSERT OR REPLACE
        # 与 JSON 路径 by_id = {s['id']: s for s in symbols} 的后写覆盖语义保持一致。
        for offset in range(0, len(symbol_rows), 50_000):
            conn.executemany(
                'INSERT OR REPLACE INTO cg_symbols VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                symbol_rows[offset:offset + 50_000],
            )
        for offset in range(0, len(edge_rows), 50_000):
            conn.executemany(
                'INSERT INTO cg_edges VALUES(?,?,?,?,?,?,?)',
                edge_rows[offset:offset + 50_000],
            )
        for offset in range(0, len(unresolved_rows), 50_000):
            conn.executemany(
                'INSERT INTO cg_unresolved VALUES(?,?,?,?,?)',
                unresolved_rows[offset:offset + 50_000],
            )
        conn.execute('CREATE INDEX idx_cg_sym_name ON cg_symbols(name)')
        conn.execute('CREATE INDEX idx_cg_sym_qname ON cg_symbols(qualified_name)')
        conn.execute('CREATE INDEX idx_cg_sym_pq ON cg_symbols(path_qualified)')
        conn.execute('CREATE INDEX idx_cg_sym_path_parent ON cg_symbols(path, type, parent)')
        conn.execute('CREATE INDEX idx_cg_edge_path ON cg_edges(path)')
        conn.execute('CREATE INDEX idx_cg_edge_src ON cg_edges(source)')
        conn.execute('CREATE INDEX idx_cg_edge_tgt ON cg_edges(target)')
        conn.execute('CREATE INDEX idx_cg_unres_pc ON cg_unresolved(path, caller)')
        # Index candidate names even when the resolver has no target id.
        # Store each long project-relative path once, even for high fan-out files.
        paths = {path: i for i, path in enumerate(dict.fromkeys(r[0] for r in unresolved_rows), 1)}
        conn.execute('CREATE TABLE cg_pending_files(file_id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE)')
        conn.executemany('INSERT INTO cg_pending_files(path,file_id) VALUES(?,?)', paths.items())
        conn.execute('''CREATE TABLE cg_pending_refs(name TEXT NOT NULL, file_id INTEGER NOT NULL,
                        PRIMARY KEY(name,file_id)) WITHOUT ROWID''')
        conn.executemany('INSERT OR IGNORE INTO cg_pending_refs VALUES(?,?)',
                         ((callee.rsplit('.', 1)[-1], paths[path]) for path, _, callee, _, _ in unresolved_rows))
        conn.execute('''CREATE VIEW cg_pending AS SELECT r.name, f.path FROM cg_pending_refs r
                        JOIN cg_pending_files f ON r.file_id=f.file_id''')
        conn.commit()
    finally:
        conn.close()
    tmp_path.replace(db_path)
    _clear_code_graph_cache(directory)
    return db_path


def _symbol_row_to_dict(row: sqlite3.Row) -> dict:
    return {
        'id': row['id'], 'type': row['type'], 'name': row['name'],
        'qualified_name': row['qualified_name'], 'parent': row['parent'],
        'path': row['path'], 'line': row['line'], 'end_line': row['end_line'],
        'language': row['language'], 'module': row['module'], 'hash': row['hash'],
    }


def _claim_boundary_from_meta(meta: dict, scope_unresolved=(), *, require_no_unresolved=False):
    incomplete_count = int(meta.get('incomplete_count', '0') or 0)
    if incomplete_count:
        sample = meta.get('incomplete_sample', '')
        return False, f'{incomplete_count} 个文件未完整解析（例如 {sample}），覆盖不完整'
    if scope_unresolved:
        return False, f'锚点仍有 {len(scope_unresolved)} 个未解析调用（动态分派或外部依赖等）'
    if require_no_unresolved and meta.get('has_unresolved') == '1':
        return False, '索引范围内仍有未解析调用，可能隐藏调用方'
    return True, ''


def _query_code_graph_sqlite(db_path: Path, query: str, mode: str, limit: int) -> dict:
    conn = _get_code_graph_conn(db_path)
    meta = {r['key']: r['value'] for r in conn.execute('SELECT key, value FROM cg_meta').fetchall()}
    cov = json.loads(meta['coverage_summary'])
    exact_rows = conn.execute(
        '''SELECT * FROM cg_symbols
           WHERE id=? OR name=? OR qualified_name=? OR path_qualified=?''',
        (query, query, query, query),
    ).fetchall()
    if not exact_rows and mode == 'symbol':
        # 使用 instr() 做字面子串匹配，避免 _ / % 被 LIKE 误当成通配符。
        exact_rows = conn.execute(
            'SELECT * FROM cg_symbols WHERE instr(lower(qualified_name), ?) > 0 LIMIT ?',
            (query.lower(), limit + 1),
        ).fetchall()
    matches = [_symbol_row_to_dict(r) for r in exact_rows]
    allowed, reason = _claim_boundary_from_meta(meta, (), require_no_unresolved=False)
    result = {
        'state': 'FOUND' if matches else 'NOT_FOUND',
        'symbols': matches[:limit],
        'negative_claim_allowed': False,
        'negative_claim_reason': '',
        'truncated': len(matches) > limit,
        'coverage': cov,
    }
    if mode == 'symbol':
        result['negative_claim_allowed'] = (not matches) and allowed
        result['negative_claim_reason'] = '' if matches else reason
        return result
    if len(matches) != 1:
        result['state'] = 'AMBIGUOUS' if matches else 'NOT_FOUND'
        result['chain'] = []
        result['message'] = '请使用 path:qualified_name 或 symbol id 精确定位' if matches else '当前范围未找到锚点'
        result['negative_claim_allowed'] = (not matches) and allowed
        result['negative_claim_reason'] = '' if matches else reason
        return result
    anchor = matches[0]
    result['anchor'] = anchor
    upstream = mode in {'callers', 'analyze'}
    anchor_ids = [anchor['id']]
    if anchor['type'] == 'Class':
        child_rows = conn.execute(
            "SELECT id FROM cg_symbols WHERE path=? AND type='Function' AND parent=?",
            (anchor['path'], anchor['qualified_name']),
        ).fetchall()
        anchor_ids.extend(r['id'] for r in child_rows)
    marks = ','.join('?' for _ in anchor_ids)
    filter_col = 'target' if upstream else 'source'
    peer_col = 'source' if upstream else 'target'
    edge_rows = conn.execute(
        f'SELECT * FROM cg_edges WHERE {filter_col} IN ({marks}) LIMIT ?',
        (*anchor_ids, limit + 1),
    ).fetchall()
    result['truncated'] |= len(edge_rows) > limit
    links = edge_rows[:limit]
    peer_ids = list({r[peer_col] for r in links})
    by_id: dict[str, dict] = {}
    if peer_ids:
        pmarks = ','.join('?' for _ in peer_ids)
        for srow in conn.execute(f'SELECT * FROM cg_symbols WHERE id IN ({pmarks})', peer_ids).fetchall():
            by_id[srow['id']] = _symbol_row_to_dict(srow)
    chain = []
    for e in links:
        peer = by_id.get(e[peer_col])
        if peer is None:
            continue
        chain.append({
            'symbol': peer,
            'call': {
                'source': e['source'], 'target': e['target'], 'line': e['line'],
                'path': e['path'], 'type': e['type'], 'resolution': e['resolution'],
                'evidence_level': e['evidence_level'],
            },
        })
    result['chain'] = chain
    unres_rows = conn.execute(
        'SELECT caller, callee, path, line, reason FROM cg_unresolved WHERE path=? AND caller=? LIMIT ?',
        (anchor['path'], anchor['qualified_name'], limit),
    ).fetchall()
    result['unresolved_calls'] = [
        {'caller': r['caller'], 'callee': r['callee'], 'path': r['path'], 'line': r['line'], 'reason': r['reason']}
        for r in unres_rows
    ]
    result['state'] = 'FOUND' if chain else 'INSUFFICIENT_EVIDENCE'
    result['evidence_level'] = (
        ('INFERRED' if any(c['call']['evidence_level'] == 'INFERRED' for c in chain) else 'EXTRACTED')
        if chain else 'AMBIGUOUS'
    )
    allowed, reason = _claim_boundary_from_meta(meta, result['unresolved_calls'], require_no_unresolved=True)
    result['negative_claim_allowed'] = (not chain) and allowed
    result['negative_claim_reason'] = '' if chain else reason
    return result


def _clone_json_value(value):
    """快速深拷贝 JSON 结构（仅复制 dict/list），避免缓存命中/写入时反复 json.dumps/loads。"""
    if isinstance(value, dict):
        return {k: _clone_json_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clone_json_value(item) for item in value]
    return value


def query_code_graph(workspace_file, query, mode, limit=10):
    gen_dir = Path(workspace_file).parent
    db_path = gen_dir / 'code-graph.db'
    json_path = gen_dir / 'code-graph.json'
    active_path = db_path if (db_path.is_file() and not db_path.is_symlink()) else (json_path if json_path.is_file() else None)
    if active_path is None:
        return None  # 旧 generation 仅复用 Java 事实入口，需重新索引启用新图。
    try:
        file_sig = _db_file_signature(active_path)
    except OSError:
        return None
    cache_key = (str(gen_dir), file_sig, query, mode, limit)
    with _CG_QUERY_CACHE_LOCK:
        cached = _CG_QUERY_CACHE.get(cache_key)
        if cached is not None:
            _CG_QUERY_CACHE.move_to_end(cache_key)
            return _clone_json_value(cached)
    if active_path == db_path:
        result = _query_code_graph_sqlite(db_path, query, mode, limit)
    else:
        path = json_path
        graph = json.loads(path.read_text(encoding='utf-8'))
        symbols = graph['symbols']
        matches = [s for s in symbols if query in {s['id'], s['name'], s['qualified_name'], s['path'] + ':' + s['qualified_name']}]
        if not matches and mode == 'symbol':
            matches = [s for s in symbols if query.lower() in s['qualified_name'].lower()]
        # 锚点缺失时只能主张“符号不存在”，不受未解析调用影响，但仍要求覆盖完整。
        allowed, reason = claim_boundary(graph, (), require_no_unresolved=False)
        result = {'state': 'FOUND' if matches else 'NOT_FOUND', 'symbols': matches[:limit],
                  'negative_claim_allowed': False, 'negative_claim_reason': '',
                  'truncated': len(matches) > limit, 'coverage': coverage_summary(graph)}
        if mode == 'symbol':
            result['negative_claim_allowed'] = (not matches) and allowed
            result['negative_claim_reason'] = '' if matches else reason
        elif len(matches) != 1:
            result['state'] = 'AMBIGUOUS' if matches else 'NOT_FOUND'
            result['chain'] = []
            result['message'] = '请使用 path:qualified_name 或 symbol id 精确定位' if matches else '当前范围未找到锚点'
            result['negative_claim_allowed'] = (not matches) and allowed
            result['negative_claim_reason'] = '' if matches else reason
        else:
            anchor = matches[0]
            result['anchor'] = anchor
            by_id = {s['id']: s for s in symbols}
            upstream = mode in {'callers', 'analyze'}
            anchor_ids = {anchor['id']}
            if anchor['type'] == 'Class':
                anchor_ids.update(s['id'] for s in symbols if s['path'] == anchor['path'] and
                                  s['type'] == 'Function' and s['parent'] == anchor['qualified_name'])
            links = [e for e in graph['edges'] if e['target' if upstream else 'source'] in anchor_ids]
            result['chain'] = [{'symbol': by_id[e['source' if upstream else 'target']], 'call': e} for e in links[:limit]]
            result['unresolved_calls'] = [u for u in graph['unresolved'] if u['path'] == anchor['path'] and
                                          u['caller'] == anchor['qualified_name']][:limit]
            result['truncated'] |= len(links) > limit
            result['state'] = 'FOUND' if links else 'INSUFFICIENT_EVIDENCE'
            result['evidence_level'] = ('INFERRED' if any(e['evidence_level'] == 'INFERRED' for e in links) else 'EXTRACTED') if links else 'AMBIGUOUS'
            # 只有在没有任何直接调用方、且锚点与整个索引范围都没有未解析调用时，才允许否定结论。
            allowed, reason = claim_boundary(graph, result['unresolved_calls'], require_no_unresolved=True)
            result['negative_claim_allowed'] = (not links) and allowed
            result['negative_claim_reason'] = '' if links else reason
    with _CG_QUERY_CACHE_LOCK:
        _CG_QUERY_CACHE[cache_key] = _clone_json_value(result)
        _CG_QUERY_CACHE.move_to_end(cache_key)
        while len(_CG_QUERY_CACHE) > _CG_QUERY_CACHE_MAX:
            _CG_QUERY_CACHE.popitem(last=False)
    return result



def publish_code_graph(directory, root, files, progress, pool, cache, digests, java_cache, java_targets,
                       source=None, changes=()):
    options = dict(cache=cache, digests=digests, java_cache=java_cache, java_targets=java_targets,
                   persist_context=True)
    if source and source.is_file() and not source.is_symlink() and 0 < len(changes) <= 100:
        manifest = {path.relative_to(root).as_posix(): digests.get(str(path)) for path in files
                    if get_language_spec_for_extension(path.suffix) is not None}
        if all(manifest.get(path) for path in changes):
            source = source.resolve()
            try:
                with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as db:
                    db.row_factory = sqlite3.Row
                    graph = build_code_graph(root, [root / path for path in changes], progress,
                                             baseline=(db, manifest), **options)
                summary = write_delta(source, directory, graph, write_code_graph_sqlite, coverage_summary)
                return summary, 'files', len(changes)
            except (InvalidBaseline, sqlite3.Error, KeyError, ValueError, TypeError, AttributeError, zlib.error):
                # An incomplete baseline or old schema must never publish a partial result.
                (directory / '.tmp-delta.db').unlink(missing_ok=True)
    graph = build_code_graph(root, files, progress, pool, **options)
    write_code_graph_sqlite(directory, graph)
    return coverage_summary(graph), 'full', len(graph['coverage'])
