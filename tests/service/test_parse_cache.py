"""解析缓存：内容寻址、键隔离、坏缓存降级、预算淘汰与冷热产物等价。

对应改动：``platform/parse_cache.py``（新增）、``platform/code_graph.py``（通用结构
解析接入）、``core/indexing/reindex.py``（Java 专用解析接入）、``platform/jobs.py``
（工作区级缓存目录装配）。

核心不变量：**缓存只影响速度，不影响产物**。因此最重要的断言是
「冷跑产物 == 热跑产物」，而不是缓存命中率。
"""
import hashlib
import os
from pathlib import Path

import pytest

from memory_center.core.foundation.models import JavaSymbol, to_dict
from memory_center.core.indexing.language_registry import get_language_spec_for_extension
from memory_center.core.indexing.parse_result import CallSite, StructuralParseResult, SymbolSpan
from memory_center.core.indexing.reindex import _decode_java_result, _parse_java_file
from memory_center.platform import code_graph as code_graph_module
from memory_center.platform.code_graph import build_code_graph
from memory_center.platform.parse_cache import (
    CACHE_SCHEMA,
    JAVA_NAMESPACE,
    MAX_BUDGET_BYTES,
    STRUCTURAL_NAMESPACE,
    ParseCache,
    cache_key,
    configured_budget_bytes,
    decode_structural,
    encode_structural,
    enforce_budget,
)
from memory_center.platform.work_pool import WorkPool

SOURCES = {
    'pkg/helpers.py': 'def assist():\n    return 1\n',
    'pkg/main.py': 'from .helpers import assist as aid\ndef python_entry():\n    return aid()\n',
    'web/helpers.ts': 'export const assist = () => 1;',
    'web/main.ts': 'import {assist as aid} from "./helpers"; export const ts_entry = () => aid();',
    'Entry.java': 'package demo; class Entry { void java_entry() { helper(); } void helper() {} }',
}

JAVA_SOURCE = """package demo.order;

@FeignClient(name = "user-service")
public interface UserClient {
    String find(Long id);
}
"""


@pytest.fixture(autouse=True)
def _fresh_child_parsers():
    """``_CHILD_PARSERS`` 是跨用例的模块级缓存，用例改动解析器后必须清掉。"""
    code_graph_module._CHILD_PARSERS.clear()
    yield
    code_graph_module._CHILD_PARSERS.clear()


def write_tree(root, sources=SOURCES):
    paths = []
    for relative, text in sources.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        paths.append(path)
    return paths


def parseable(paths):
    return [path for path in paths if get_language_spec_for_extension(path.suffix) is not None]


def cache_files(root):
    return sorted(path for path in root.rglob('*.json') if not path.name.startswith('.tmp-'))


# ── 缓存本体 ────────────────────────────────────────────────────────────────


def test_round_trip_and_miss(tmp_path):
    cache = ParseCache(tmp_path)
    assert cache.get('python', 'nope') is None
    assert cache.snapshot()['misses'] == 1
    assert cache.put('python', 'digest', value={'k': [1, 2]}) is True
    assert cache.get('python', 'digest') == {'k': [1, 2]}
    assert cache.snapshot()['hits'] == 1
    assert len(cache_files(tmp_path)) == 1


def test_key_isolates_namespace_language_and_identity():
    assert cache_key(STRUCTURAL_NAMESPACE, 'java', 'h') != cache_key(JAVA_NAMESPACE, 'java', 'h')
    assert cache_key(STRUCTURAL_NAMESPACE, 'java', 'h') != cache_key(STRUCTURAL_NAMESPACE, 'go', 'h')
    assert cache_key(STRUCTURAL_NAMESPACE, 'java', 'h') != cache_key(STRUCTURAL_NAMESPACE, 'java', 'h2')
    # Java 产物带 project/file，故文件身份必须进键。
    assert cache_key(JAVA_NAMESPACE, 'p1', 'a.java', 'h') != cache_key(JAVA_NAMESPACE, 'p2', 'a.java', 'h')


def test_namespaces_do_not_collide_on_disk(tmp_path):
    structural, java = ParseCache(tmp_path, STRUCTURAL_NAMESPACE), ParseCache(tmp_path, JAVA_NAMESPACE)
    structural.put('java', 'same', value={'kind': 'structural'})
    java.put('java', 'same', value={'kind': 'java'})
    assert structural.get('java', 'same') == {'kind': 'structural'}
    assert java.get('java', 'same') == {'kind': 'java'}


def test_corrupt_entry_degrades_to_miss_and_is_refilled(tmp_path):
    cache = ParseCache(tmp_path)
    cache.put('python', 'digest', value={'ok': True})
    target = cache_files(tmp_path)[0]
    target.write_text('{"schema": 1, "value": ', encoding='utf-8')
    assert cache.get('python', 'digest') is None
    assert cache.snapshot()['corrupt'] == 1
    assert cache.put('python', 'digest', value={'ok': True}) is True
    assert cache.get('python', 'digest') == {'ok': True}


def test_schema_mismatch_degrades_to_miss(tmp_path):
    cache = ParseCache(tmp_path)
    cache.put('python', 'digest', value={'ok': True})
    target = cache_files(tmp_path)[0]
    target.write_text(f'{{"schema": {CACHE_SCHEMA + 1}, "value": {{"ok": true}}}}', encoding='utf-8')
    assert cache.get('python', 'digest') is None
    assert cache.snapshot()['corrupt'] == 1


def test_unserializable_payload_is_skipped_not_raised(tmp_path):
    cache = ParseCache(tmp_path)
    assert cache.put('python', 'digest', value={'bad': {1, 2}}) is False
    assert cache.snapshot()['skipped'] == 1
    assert cache.snapshot()['writes'] == 0
    assert cache_files(tmp_path) == []


def test_read_only_directory_is_skipped_not_raised(tmp_path):
    cache = ParseCache(tmp_path / 'missing-but-unwritable')
    cache.root.mkdir(parents=True)
    cache.root.chmod(0o500)
    try:
        assert cache.put('python', 'digest', value={'ok': True}) is False
        assert cache.snapshot()['skipped'] == 1
    finally:
        cache.root.chmod(0o700)


def test_configured_budget_defaults_and_switch():
    assert configured_budget_bytes({}) == 512 * 1024 * 1024
    assert configured_budget_bytes({'MEMORY_CENTER_PARSE_CACHE_MB': '0'}) == 0
    assert configured_budget_bytes({'MEMORY_CENTER_PARSE_CACHE_MB': '8'}) == 8 * 1024 * 1024
    assert configured_budget_bytes({'MEMORY_CENTER_PARSE_CACHE_MB': 'junk'}) == 512 * 1024 * 1024


def test_enforce_budget_evicts_oldest_first(tmp_path):
    cache = ParseCache(tmp_path)
    for index in range(4):
        cache.put('python', f'digest-{index}', value={'blob': 'x' * 512})
    files = cache_files(tmp_path)
    assert len(files) == 4
    for index, path in enumerate(files):
        os.utime(path, (1_000 + index, 1_000 + index))
    size = sum(path.stat().st_size for path in files)
    outcome = enforce_budget(tmp_path, size - 1)
    assert outcome['evicted'] == 1
    assert outcome['kept'] == 3
    assert outcome['remaining_bytes'] <= size - 1
    assert not files[0].exists()
    assert all(path.exists() for path in files[1:])


def test_enforce_budget_is_noop_within_budget(tmp_path):
    cache = ParseCache(tmp_path)
    cache.put('python', 'digest', value={'ok': True})
    outcome = enforce_budget(tmp_path, 10 * 1024 * 1024)
    assert outcome['evicted'] == 0
    assert outcome['kept'] == 1
    assert outcome['freed_bytes'] == 0
    # 预算为 0 表示关闭缓存，不做任何清理。
    assert enforce_budget(tmp_path, 0)['evicted'] == 0


def test_hit_refreshes_timestamp_so_stale_entries_evict_first(tmp_path):
    """淘汰必须按「最近使用」而非「最近解析」：长期未变的条目要留下来。"""
    cache = ParseCache(tmp_path)
    cache.put('python', 'stale', value={'blob': 'y' * 512})
    cache.put('python', 'live', value={'blob': 'x' * 512})
    stale_path, live_path = cache.path_for('python', 'stale'), cache.path_for('python', 'live')
    os.utime(stale_path, (1_000, 1_000))

    assert cache.get('python', 'live') == {'blob': 'x' * 512}
    assert live_path.stat().st_mtime > stale_path.stat().st_mtime

    size = stale_path.stat().st_size + live_path.stat().st_size
    outcome = enforce_budget(tmp_path, size - 1)
    assert outcome['evicted'] == 1
    assert not stale_path.exists()
    assert live_path.exists()


# ── 结构结果编解码 ──────────────────────────────────────────────────────────


def test_structural_codec_round_trips_every_field():
    original = StructuralParseResult(
        language='python', module='pkg',
        imports=['a', 'b'],
        classes=[SymbolSpan(name='C', qualified_name='pkg.C', line=1, end_line=9,
                            parent_qualified_name='', kind='class')],
        functions=[SymbolSpan(name='f', qualified_name='pkg.C.f', line=3, end_line=5,
                              parent_qualified_name='pkg.C', kind='method')],
        calls=[CallSite(caller_qualified_name='pkg.C.f', callee_text='self.g()', line=4, receiver_text='self')],
        constants={'K': 'v'},
        raw={'parse_status': 'parsed', 'syntax_errors': False, 'local_bindings': {'pkg.C.f': ['x']}},
    )
    assert decode_structural(encode_structural(original)) == original


# ── 通用结构解析：冷热等价与失效 ─────────────────────────────────────────────


def test_build_code_graph_warm_cache_equals_cold(tmp_path):
    paths = write_tree(tmp_path)
    cache = ParseCache(tmp_path / 'cache')
    cold = build_code_graph(tmp_path, paths, None, None, cache)
    assert cold['symbols']
    assert cache.snapshot()['hits'] == 0
    assert cache.snapshot()['writes'] == len(parseable(paths))

    warm = build_code_graph(tmp_path, paths, None, None, cache)
    assert warm == cold
    assert cache.snapshot()['hits'] == len(parseable(paths))


def test_build_code_graph_cache_matches_uncached_reference(tmp_path):
    paths = write_tree(tmp_path)
    reference = build_code_graph(tmp_path, paths, None)
    cache = ParseCache(tmp_path / 'cache')
    warm = build_code_graph(tmp_path, paths, None, None, cache)
    build_code_graph(tmp_path, paths, None, None, cache)
    assert warm == reference
    assert build_code_graph(tmp_path, paths, None, None, cache) == reference


def test_build_code_graph_pooled_with_cache_equals_serial(tmp_path):
    paths = write_tree(tmp_path)
    cache = ParseCache(tmp_path / 'cache')
    reference = build_code_graph(tmp_path, paths, None)
    with WorkPool(2, min_items=1) as pool:
        cold = build_code_graph(tmp_path, paths, None, pool, cache)
    assert cold == reference
    with WorkPool(2, min_items=1) as pool:
        warm = build_code_graph(tmp_path, paths, None, pool, cache)
    assert warm == reference


def test_content_change_invalidates_only_that_file(tmp_path):
    paths = write_tree(tmp_path)
    cache = ParseCache(tmp_path / 'cache')
    cold = build_code_graph(tmp_path, paths, None, None, cache)
    before_hits = cache.snapshot()['hits']

    (tmp_path / 'pkg' / 'helpers.py').write_text('def assist():\n    return 2\n', encoding='utf-8')
    changed = build_code_graph(tmp_path, paths, None, None, cache)
    assert changed != cold
    symbol = next(item for item in changed['symbols'] if item['path'] == 'pkg/helpers.py')
    reference = next(item for item in cold['symbols'] if item['path'] == 'pkg/helpers.py')
    assert symbol['hash'] != reference['hash']
    # 只有一个文件变了：其余文件仍然命中，只有它重新解析。
    assert cache.snapshot()['hits'] - before_hits == len(parseable(paths)) - 1


def test_unchanged_file_keeps_stable_hash_across_runs(tmp_path):
    """缓存命中时覆盖台账的 hash 仍取自当前文件内容，不会变成缓存摘要。"""
    paths = write_tree(tmp_path)
    cache = ParseCache(tmp_path / 'cache')
    cold = build_code_graph(tmp_path, paths, None, None, cache)
    warm = build_code_graph(tmp_path, paths, None, None, cache)
    assert warm['coverage'] == cold['coverage']


def test_unavailable_parser_is_not_cached(tmp_path, monkeypatch):
    """解析器不可用时不得落缓存，否则「缺绑定」会被固化成持久结果。"""

    class _Unavailable:
        def __init__(self, language_name):
            self.language_name = language_name

        @property
        def available(self):
            return False

        def parse(self, source, file_path=''):
            return StructuralParseResult(language=self.language_name)

    monkeypatch.setattr(code_graph_module, 'TreeSitterStructuralParser', _Unavailable)
    paths = write_tree(tmp_path)
    cache = ParseCache(tmp_path / 'cache')
    graph = build_code_graph(tmp_path, paths, None, None, cache)
    assert all(value['status'] == 'unavailable' for value in graph['coverage'].values())
    assert cache.snapshot()['writes'] == 0
    assert cache_files(tmp_path / 'cache') == []


# ── Java 专用解析：冷热等价与身份隔离 ───────────────────────────────────────


def test_java_parse_warm_cache_equals_cold(tmp_path):
    path = tmp_path / 'UserClient.java'
    path.write_text(JAVA_SOURCE, encoding='utf-8')
    cache = ParseCache(tmp_path / 'cache', JAVA_NAMESPACE)

    cold = _parse_java_file('order-service', 'UserClient.java', path, cache)
    assert cold['symbol']
    warm = _parse_java_file('order-service', 'UserClient.java', path, cache)
    assert warm == cold
    assert cache.snapshot()['hits'] == 1


def test_java_parse_without_cache_equals_with_cache(tmp_path):
    path = tmp_path / 'Entry.java'
    path.write_text('package demo; class Entry { void helper() {} }\n', encoding='utf-8')
    reference = _parse_java_file('svc', 'Entry.java', path, None)
    cache = ParseCache(tmp_path / 'cache', JAVA_NAMESPACE)
    assert _parse_java_file('svc', 'Entry.java', path, cache) == reference
    assert _parse_java_file('svc', 'Entry.java', path, cache) == reference


def test_java_pending_feign_is_rebuilt_from_cached_symbol():
    symbol = JavaSymbol(project='order', file='UserClient.java', package='demo.order',
                        interfaces=['UserClient'], annotations=['FeignClient'])
    payload = {'symbol': to_dict(symbol), 'apis': [], 'mq': [], 'feign': True}
    path = Path('UserClient.java')
    result = _decode_java_result(payload, 'order', 'UserClient.java', path)
    assert result['symbol'] == to_dict(symbol)
    # 延迟 Feign 解析需要的四元组必须与未命中路径逐值一致：存路径，不再内嵌源码文本。
    assert result['pending_feign'] == ('order', 'UserClient.java', path, symbol)


def test_java_payload_without_symbol_returns_empty_shape():
    result = _decode_java_result({'symbol': None, 'apis': [], 'mq': [], 'feign': False}, 'p', 'f.java', Path('f.java'))
    assert result == {'symbol': None, 'apis': [], 'pending_feign': None, 'mq': []}


def test_java_cache_identity_separates_projects(tmp_path):
    """同一份源码分属两个项目时不得互相顶掉——产物里的 project/file 必须正确。"""
    path = tmp_path / 'Shared.java'
    path.write_text('package demo; class Shared { void run() {} }\n', encoding='utf-8')
    cache = ParseCache(tmp_path / 'cache', JAVA_NAMESPACE)
    first = _parse_java_file('alpha', 'alpha/Shared.java', path, cache)
    second = _parse_java_file('beta', 'beta/Shared.java', path, cache)
    assert first['symbol']['project'] == 'alpha'
    assert second['symbol']['project'] == 'beta'
    assert second['symbol']['file'] == 'beta/Shared.java'
    assert cache.snapshot()['hits'] == 0


# ── 单遍读取：digest 跨阶段传递 ──────────────────────────────────────────────


def test_parse_file_unit_hit_with_supplied_digest_does_not_read_source(tmp_path):
    """提供 digest 且命中缓存时不得碰文件系统——这是「重复读取已消除」的可执行证据。"""
    path = tmp_path / 'sample.py'
    path.write_text('def sample():\n    return 1\n', encoding='utf-8')
    cache = ParseCache(tmp_path / 'cache')
    digest = hashlib.sha256(path.read_text(encoding='utf-8').encode()).hexdigest()

    first = code_graph_module.parse_file_unit(('sample.py', str(path), digest, cache))
    assert first[2] == 'parsed'
    path.unlink()  # 源文件消失：命中路径若仍去读文件就会失败
    second = code_graph_module.parse_file_unit(('sample.py', str(path), digest, cache))
    assert second == first
    assert cache.snapshot()['hits'] == 1


def test_parse_file_unit_miss_with_supplied_digest_reads_and_parses(tmp_path):
    """未命中时仍会读取并解析，且回传的 hash 就是调用方给的 digest。"""
    path = tmp_path / 'x.py'
    path.write_text('def x():\n    return 1\n', encoding='utf-8')
    cache = ParseCache(tmp_path / 'cache')
    digest = hashlib.sha256(path.read_text(encoding='utf-8').encode()).hexdigest()

    relative, language, status, out_digest, result = code_graph_module.parse_file_unit(
        ('x.py', str(path), digest, cache))
    assert (relative, language, status, out_digest) == ('x.py', 'python', 'parsed', digest)
    assert result is not None
    assert cache.snapshot()['misses'] == 1


def test_foreign_digest_never_reuses_another_entry(tmp_path):
    """外部 digest 就是缓存键：与内容不符时不得读到别的条目。"""
    path = tmp_path / 'y.py'
    path.write_text('def y():\n    return 1\n', encoding='utf-8')
    cache = ParseCache(tmp_path / 'cache')
    real = hashlib.sha256(path.read_text(encoding='utf-8').encode()).hexdigest()
    code_graph_module.parse_file_unit(('y.py', str(path), real, cache))

    stale = hashlib.sha256(b'other content').hexdigest()
    outcome = code_graph_module.parse_file_unit(('y.py', str(path), stale, cache))
    assert outcome[3] == stale          # 用外部 digest，不被真实内容改写
    assert outcome[4] is not None       # 重新解析，而不是复用旧条目


def test_build_code_graph_uses_supplied_digests(tmp_path):
    """传入 digests 时产物与自读自算完全一致，且 coverage 的 hash 取自外部 digest。"""
    paths = write_tree(tmp_path)
    digests = {str(path): hashlib.sha256(path.read_text(encoding='utf-8').encode()).hexdigest()
               for path in paths}
    cache = ParseCache(tmp_path / 'cache')
    pooled = build_code_graph(tmp_path, paths, None, None, cache, digests)
    reference = build_code_graph(tmp_path, paths, None)
    assert pooled == reference
    for symbol in pooled['symbols']:
        assert symbol['hash'] == digests[str(tmp_path / symbol['path'])]


# ── 自适应预算 ──────────────────────────────────────────────────────────────


def test_configured_budget_adapts_to_source_size():
    """未设置 env 时预算随可解析源码规模增长；下限保持 512 MiB，上限 4 GiB。"""
    assert configured_budget_bytes({}, source_bytes=0) == 512 * 1024 * 1024
    assert configured_budget_bytes({}, source_bytes=10 * 1024 * 1024) == 512 * 1024 * 1024
    # 175 MiB 源码 ≈ 1050 MiB 预算，足以容纳实测约 840 MiB 的载荷，不再必然淘汰。
    big = configured_budget_bytes({}, source_bytes=175 * 1024 * 1024)
    assert big == 175 * 1024 * 1024 * 6
    assert big > 840 * 1024 * 1024
    assert configured_budget_bytes({}, source_bytes=100 * 1024 ** 3) == MAX_BUDGET_BYTES
    # 显式 env 仍然优先：0 关闭、正数固定。
    assert configured_budget_bytes({'MEMORY_CENTER_PARSE_CACHE_MB': '0'}, source_bytes=175 * 1024 * 1024) == 0
    explicit = configured_budget_bytes({'MEMORY_CENTER_PARSE_CACHE_MB': '64'}, source_bytes=175 * 1024 * 1024)
    assert explicit == 64 * 1024 ** 2


# ── Java 专用解析：外部 digest 命中不读盘 ────────────────────────────────────


def test_java_parse_hit_with_supplied_digest_does_not_read_source(tmp_path):
    path = tmp_path / 'UserClient.java'
    path.write_text(JAVA_SOURCE, encoding='utf-8')
    cache = ParseCache(tmp_path / 'cache', JAVA_NAMESPACE)
    digest = hashlib.sha256(JAVA_SOURCE.encode()).hexdigest()

    cold = _parse_java_file('order-service', 'UserClient.java', path, cache, digest)
    assert cold['symbol']
    path.unlink()  # 命中路径不得再读源码
    warm = _parse_java_file('order-service', 'UserClient.java', path, cache, digest)
    assert warm == cold
    assert cache.snapshot()['hits'] == 1


# ── 重叠服务单次解析、归属投影与热缓存跳过工作池 ────────────────────────────


def test_overlapping_services_parse_java_once_and_preserve_multi_service_records(tmp_path, monkeypatch):
    """父子服务目录重叠时，同一物理 Java 文件只解析一次，但两边服务索引记录完整保留。"""
    from memory_center.core.foundation.models import ServiceConfig, WorkspaceConfig
    from memory_center.core.indexing import reindex as reindex_module
    from memory_center.core.storage.workspace import WorkspaceStore

    root = tmp_path / 'repo'
    child_java = root / 'parent-svc' / 'child-svc' / 'src' / 'OrderController.java'
    child_java.parent.mkdir(parents=True)
    source_text = """package demo.order;

@RestController
@RequestMapping("/orders")
public class OrderController {
    @GetMapping("/list")
    public String list() { return "ok"; }
}
"""
    child_java.write_text(source_text, encoding='utf-8')
    digest = hashlib.sha256(source_text.encode('utf-8')).hexdigest()

    services = [
        ServiceConfig(name='parent-svc', path='parent-svc', type='spring-boot-service'),
        ServiceConfig(name='child-svc', path='parent-svc/child-svc', type='spring-boot-service'),
    ]
    config = WorkspaceConfig(workspace='overlap-demo', root=str(root), services=services)
    ws_file = tmp_path / 'workspace.yaml'
    ws_file.write_text('workspace: overlap-demo\n', encoding='utf-8')
    store = WorkspaceStore(ws_file)
    cache = ParseCache(tmp_path / 'cache', JAVA_NAMESPACE)

    parse_calls = []
    original_parse = reindex_module._parse_java_file

    def counting_parse(*args, **kwargs):
        parse_calls.append((args[0], args[1]))
        return original_parse(*args, **kwargs)

    monkeypatch.setattr(reindex_module, '_parse_java_file', counting_parse)

    # 1. 冷跑：两个服务都收录了同一个物理文件，但只解析一次。
    reindex_module.reindex_workspace(
        config,
        store,
        paths=[str(child_java)],
        parallel=False,
        cache=cache,
        source_digests={str(child_java): digest},
        materialize_assertions=False,
    )
    assert len(parse_calls) == 1

    symbols = store.read_json_prefer_backend('java-symbol-index.json', [])
    apis = store.read_json_prefer_backend('api-index.json', [])
    assert sorted(row['project'] for row in symbols) == ['child-svc', 'parent-svc']
    assert sorted(row['project'] for row in apis) == ['child-svc', 'parent-svc']
    assert all(row['classes'] == ['OrderController'] for row in symbols)
    assert all(row['path'] == '/orders/list' for row in apis)

    # 2. 热跑：优先本进程命中缓存，既不重新解析也不向工作池提交任务。
    parse_calls.clear()
    with WorkPool(2, min_items=1) as pool:
        reindex_module.reindex_workspace(
            config,
            store,
            paths=[str(child_java)],
            parallel=False,
            pool=pool,
            cache=cache,
            source_digests={str(child_java): digest},
            materialize_assertions=False,
        )
        assert pool.snapshot()['submitted'] == 0
    assert parse_calls == []


def test_build_code_graph_warm_cache_skips_pool_dispatch(tmp_path):
    """通用代码图在热缓存 + 提供 digest 时优先本进程命中，不再向工作池派发。"""
    paths = write_tree(tmp_path)
    digests = {str(p): hashlib.sha256(p.read_text(encoding='utf-8').encode()).hexdigest() for p in paths}
    cache = ParseCache(tmp_path / 'cache')
    cold = build_code_graph(tmp_path, paths, None, None, cache, digests)
    with WorkPool(2, min_items=1) as pool:
        warm = build_code_graph(tmp_path, paths, None, pool, cache, digests)
        assert pool.snapshot()['submitted'] == 0
    assert warm == cold


def test_scoped_service_paths_matches_walk_scoped_project(tmp_path):
    """预归类路径筛选与逐服务 _walk_scoped_project 结果完全一致（含重叠父子服务）。"""
    from memory_center.core.foundation.models import ServiceConfig, WorkspaceConfig
    from memory_center.core.indexing.reindex import _build_scoped_service_paths, _walk_scoped_project

    root = tmp_path / 'repo'
    f1 = root / 'parent' / 'Top.java'
    f2 = root / 'parent' / 'child' / 'Sub.java'
    f1.parent.mkdir(parents=True)
    f2.parent.mkdir(parents=True)
    f1.write_text('class Top {}', encoding='utf-8')
    f2.write_text('class Sub {}', encoding='utf-8')
    missing = root / 'parent' / 'child' / 'Deleted.java'

    services = [
        ServiceConfig(name='parent', path='parent', type='spring-boot-service'),
        ServiceConfig(name='child', path='parent/child', type='spring-boot-service'),
    ]
    config = WorkspaceConfig(workspace='scope-demo', root=str(root), services=services)
    filters = [str(f1), str(f2), str(missing), 'parent/child/Sub.java']

    fast = _build_scoped_service_paths(config, services, filters)
    for svc in services:
        expected = list(_walk_scoped_project(config, svc, config.resolve_service_path(svc), filters))
        assert fast[svc.name] == expected


def test_reindex_emits_service_metrics_and_graph_heartbeats(tmp_path):
    """验证 reindex_workspace 返回 Java 去重/缓存命中指标，并上报构图子阶段进度。"""
    from memory_center.core.foundation.models import ServiceConfig, WorkspaceConfig
    from memory_center.core.indexing.reindex import reindex_workspace
    from memory_center.core.storage.workspace import WorkspaceStore

    root = tmp_path / 'repo'
    java_file = root / 'parent' / 'child' / 'App.java'
    java_file.parent.mkdir(parents=True)
    text = 'package demo; public class App { public void ok() {} }\n'
    java_file.write_text(text, encoding='utf-8')
    digest = hashlib.sha256(text.encode('utf-8')).hexdigest()

    services = [
        ServiceConfig(name='parent', path='parent', type='spring-boot-service'),
        ServiceConfig(name='child', path='parent/child', type='spring-boot-service'),
    ]
    config = WorkspaceConfig(workspace='metrics-demo', root=str(root), services=services)
    ws_file = tmp_path / 'workspace.yaml'
    ws_file.write_text('workspace: metrics-demo\n', encoding='utf-8')
    store = WorkspaceStore(ws_file)
    cache = ParseCache(tmp_path / 'cache', JAVA_NAMESPACE)

    events = []
    cold = reindex_workspace(
        config, store, paths=[str(java_file)], parallel=False,
        cache=cache, source_digests={str(java_file): digest},
        materialize_assertions=False,
        progress=lambda stage, pct, msg: events.append((stage, pct, msg)),
    )
    sm = cold['service_metrics']
    assert sm['total_java_records'] == 2
    assert sm['unique_java_files'] == 1
    assert sm['java_cache_hits'] == 0
    assert sm['java_cache_misses'] == 1
    assert sm['dedup_ratio'] == 0.5
    assert any(stage == 'graph' and '写入图谱' in msg for stage, _pct, msg in events)

    warm = reindex_workspace(
        config, store, paths=[str(java_file)], parallel=False,
        cache=cache, source_digests={str(java_file): digest},
        materialize_assertions=False, materialize_ir=False, materialize_semantic=False,
    )
    assert warm['service_metrics']['java_cache_hits'] == 1
    assert warm['service_metrics']['java_cache_hit_rate'] == 1.0
    assert warm['semantic_backend'] == 'disabled'
    assert store.read_json_prefer_backend('java-ir-index.json', None) is not None or warm['semantic_docs'] == 0


def test_parse_cache_zlib_compression_and_legacy_json_compatibility(tmp_path):
    """新写入采用 MCZ1+zlib 透明压缩，同时无缝兼容读取旧版明文 JSON 缓存。"""
    import json

    cache = ParseCache(tmp_path)
    large_value = {'symbols': ['OrderController_' + str(i) for i in range(200)]}
    assert cache.put('java', 'compressed-key', value=large_value) is True
    raw = cache.path_for('java', 'compressed-key').read_bytes()
    assert raw.startswith(b'MCZ1')
    plain_bytes = json.dumps({'schema': CACHE_SCHEMA, 'value': large_value}, ensure_ascii=False).encode('utf-8')
    assert len(raw) < len(plain_bytes) * 0.5
    assert cache.get('java', 'compressed-key') == large_value

    # 旧版明文 JSON 仍可直接命中，升级零失效。
    legacy_target = cache.path_for('java', 'legacy-key')
    legacy_target.parent.mkdir(parents=True, exist_ok=True)
    legacy_target.write_text(json.dumps({'schema': CACHE_SCHEMA, 'value': {'legacy': True}}), encoding='utf-8')
    assert cache.get('java', 'legacy-key') == {'legacy': True}


def test_health_budget_warnings_and_fresh_db_auto_vacuum(tmp_path):
    """验证性能预算告警规则与新建 platform.db 默认启用 INCREMENTAL auto_vacuum。"""
    from memory_center.platform.database import Database
    from memory_center.platform.health_budget import evaluate_job_budget, inspect_database_budget

    warnings = evaluate_job_budget({
        'events': [
            {'phase': 'relations', 'elapsed_seconds': 10},
            {'phase': 'services', 'elapsed_seconds': 120},
        ],
        'service_metrics': {
            'unique_java_files': 500,
            'java_cache_hit_rate': 0.2,
            'timing_ms': {'pipeline_total': 400_000},
        },
    })
    codes = {w['code'] for w in warnings}
    assert {'RELATIONS_OVER_BUDGET', 'SERVICES_PIPELINE_OVER_BUDGET', 'PARSE_CACHE_HIT_RATE_LOW'} <= codes

    db = Database(tmp_path)
    db.initialize()
    health = inspect_database_budget(db)
    assert health['auto_vacuum'] == 'INCREMENTAL'
    assert health['legacy_chunk_terms_rows'] == 0
    assert health['warnings'] == []


def test_delta_publish_reuses_unchanged_chunks_and_fts_rows(tmp_path):
    """验证确定性 chunk_id + 增量 publish() 仅重写变更分块且保持 FTS5 检索一致。"""
    from types import SimpleNamespace

    from memory_center.platform.database import Database
    from memory_center.platform.jobs import split_text
    from memory_center.platform.knowledge import Knowledge
    from memory_center.platform.retrieval import Retrieval, initialize_terms
    from memory_center.platform.store import PlatformStore

    db = Database(tmp_path)
    db.initialize()
    initialize_terms(db)
    store = PlatformStore(db)
    knowledge = Knowledge(store, tmp_path)
    retrieval = Retrieval(store, knowledge)
    ws_id = 'ws_delta_test'
    workspace = {'workspace_id': ws_id, 'config_version': 1}
    actor = SimpleNamespace(id='admin')

    c1 = split_text('class OrderAlpha { void processOrder() {} }',
                    {'kind': 'code', 'source_id': 'code:OrderAlpha.java', 'path': 'OrderAlpha.java', 'hash': 'h1'},
                    workspace_id=ws_id)
    c2 = split_text('class PaymentBeta { void payNow() {} }',
                    {'kind': 'code', 'source_id': 'code:PaymentBeta.java', 'path': 'PaymentBeta.java', 'hash': 'h2'},
                    workspace_id=ws_id)
    # 确定性 ID：同内容同路径同工作区必须稳定一致；跨工作区必须隔离。
    c1_again = split_text('class OrderAlpha { void processOrder() {} }',
                          {'kind': 'code', 'source_id': 'code:OrderAlpha.java', 'path': 'OrderAlpha.java', 'hash': 'h1'},
                          workspace_id=ws_id)
    c1_other_ws = split_text('class OrderAlpha { void processOrder() {} }',
                             {'kind': 'code', 'source_id': 'code:OrderAlpha.java', 'path': 'OrderAlpha.java', 'hash': 'h1'},
                             workspace_id='ws_other')
    assert c1[0]['id'] == c1_again[0]['id']
    assert c1[0]['id'] != c1_other_ws[0]['id']

    job1 = store.create('job', {'id': 'job_1', 'workspace_id': ws_id, 'status': 'running', 'progress': 0})
    store.publish(ws_id, job1['id'], c1 + c2, str(tmp_path / 'ws.yaml'), 1)
    with db.connection() as conn:
        fts_rowid_before = conn.execute(
            'SELECT rowid FROM chunk_fts WHERE chunk_id=?', (c1[0]['id'],)
        ).fetchone()[0]

    # 第二代际：c1 不变，c2 修改，再做增量 publish。
    c2_mod = split_text('class PaymentBeta { void refundNow() {} }',
                        {'kind': 'code', 'source_id': 'code:PaymentBeta.java', 'path': 'PaymentBeta.java', 'hash': 'h3'},
                        workspace_id=ws_id)
    job2 = store.create('job', {'id': 'job_2', 'workspace_id': ws_id, 'status': 'running', 'progress': 0})
    store.publish(ws_id, job2['id'], c1 + c2_mod, str(tmp_path / 'ws.yaml'), 1)

    with db.connection() as conn:
        fts_rowid_after = conn.execute(
            'SELECT rowid FROM chunk_fts WHERE chunk_id=?', (c1[0]['id'],)
        ).fetchone()[0]
        assert fts_rowid_after == fts_rowid_before  # 未变分块 FTS5 行未删除重建
        gens = {r[0] for r in conn.execute('SELECT generation FROM chunks WHERE workspace_id=?', (ws_id,)).fetchall()}
        assert gens == {'job_2'}
        assert conn.execute('SELECT COUNT(*) FROM chunk_fts WHERE workspace_id=?', (ws_id,)).fetchone()[0] == 2

    res_keep = retrieval.search(workspace, actor, 'processOrder', mode='keyword', limit=5)
    assert res_keep['state'] == 'FOUND' and res_keep['items'][0]['generation'] == 'job_2'
    res_new = retrieval.search(workspace, actor, 'refundNow', mode='keyword', limit=5)
    assert res_new['state'] == 'FOUND'
    res_old = retrieval.search(workspace, actor, 'payNow', mode='keyword', limit=5)
    assert res_old['state'] == 'NOT_FOUND'


def test_database_connection_reuse_and_nested_transaction_safety(tmp_path):
    """验证线程局部连接复用、嵌套事务不报错及文件替换后自动重连。"""
    from memory_center.platform.database import Database

    db = Database(tmp_path)
    db.initialize()
    with db.connection() as c1:
        id1 = id(c1)
    with db.connection() as c2:
        assert id(c2) == id1  # 同一线程复用空闲连接
    # 嵌套事务安全（pop/return 机制不触发 cannot start transaction within transaction）。
    with db.connection(True) as outer:
        with db.connection() as inner:
            assert outer is not inner
            assert inner.execute('SELECT 1').fetchone()[0] == 1
    db.close_thread_connection()


def test_code_graph_clone_and_tree_sitter_canonical_key():
    """验证快速克隆隔离性与元组规范键去重等价性。"""
    from memory_center.core.indexing.tree_sitter_parser import _merge_unique_dicts
    from memory_center.platform.code_graph import _clone_json_value

    src = {'a': [1, {'b': 'x'}]}
    cloned = _clone_json_value(src)
    cloned['a'][1]['b'] = 'mutated'
    assert src['a'][1]['b'] == 'x'

    d1 = [{'name': 'f', 'meta': {'k': 1, 'z': 2}}]
    d2 = [{'meta': {'z': 2, 'k': 1}, 'name': 'f'}, {'name': 'g', 'meta': {'k': 3}}]
    merged = _merge_unique_dicts(d1, d2)
    assert len(merged) == 2
    assert {item['name'] for item in merged} == {'f', 'g'}


def test_code_graph_sqlite_tolerates_duplicate_symbol_ids(tmp_path):
    """真实大项目的压缩 JS 等文件可能产生重复 symbol id，写入 SQLite 不得报 UNIQUE 错误。"""
    from memory_center.platform.code_graph import query_code_graph, write_code_graph_sqlite

    dup_sym = {
        'id': 'symbol_dup_1', 'type': 'Function', 'name': 'e', 'qualified_name': 'e',
        'parent': '', 'path': 'public/v2.js', 'line': 1, 'end_line': 1,
        'language': 'javascript', 'module': '', 'hash': 'h1',
    }
    graph = {'symbols': [dup_sym, dict(dup_sym, end_line=2)], 'edges': [], 'unresolved': [], 'files': [], 'coverage': {}}
    db_path = write_code_graph_sqlite(tmp_path, graph)
    assert db_path.is_file()
    res = query_code_graph(tmp_path / 'workspace.yaml', 'e', 'symbol', limit=5)
    assert res['state'] == 'FOUND'
    assert len(res['symbols']) == 1
    assert res['symbols'][0]['end_line'] == 2


def test_generated_artifacts_excluded_and_external_calls_classified(tmp_path):
    """验证 dist-* 与压缩 JS/CSS 被排除，正常源码保留，且 coverage_summary 区分外部库调用估算。"""
    from memory_center.core.indexing.reindex import walk_project
    from memory_center.platform.code_graph import coverage_summary
    from memory_center.platform.jobs import source_files

    (tmp_path / 'src').mkdir()
    (tmp_path / 'dist-stage' / 'assets').mkdir(parents=True)
    keep_java = tmp_path / 'src' / 'OrderService.java'
    keep_js = tmp_path / 'src' / 'app.js'
    skip_min = tmp_path / 'src' / 'echarts.min.js'
    skip_dist = tmp_path / 'dist-stage' / 'assets' / 'vendor.js'
    skip_bundle = tmp_path / 'src' / 'main.bundle.js'
    for p in (keep_java, keep_js, skip_min, skip_dist, skip_bundle):
        p.write_text('// sample\n', encoding='utf-8')

    found_platform = {p.relative_to(tmp_path).as_posix() for p in source_files(tmp_path)}
    assert found_platform == {'src/OrderService.java', 'src/app.js'}
    found_core = {p.relative_to(tmp_path).as_posix() for p in walk_project(tmp_path)}
    assert found_core == {'src/OrderService.java', 'src/app.js'}

    cov = coverage_summary({
        'symbols': [],
        'edges': [],
        'coverage': {'src/OrderService.java': {'status': 'parsed', 'language': 'java'}},
        'unresolved': [
            {'reason': 'unresolved', 'callee': 'isNotEmpty'},
            {'reason': 'unresolved', 'callee': 'info'},
            {'reason': 'unresolved', 'callee': 'myInternalHelper'},
            {'reason': 'ambiguous', 'callee': 'get'},
        ],
    })
    assert cov['unresolved_calls'] == 4
    assert cov['estimated_external_calls'] == 2
    assert cov['estimated_internal_unresolved'] == 2


def test_b30_dist_lock_kept_instr_exact_and_single_pass_java_ast(tmp_path):
    """验证 dist-lock 不误排、code-graph 模糊匹配字面化、单次 Java AST 共享解析与单独解析逐值一致。"""
    from memory_center.core.indexing.reindex import _parse_java_file
    from memory_center.platform.code_graph import (
        coverage_summary,
        parse_file_unit,
        query_code_graph,
        write_code_graph_sqlite,
    )
    from memory_center.platform.jobs import source_files

    (tmp_path / 'dist-lock').mkdir()
    (tmp_path / 'dist-stage').mkdir()
    good = tmp_path / 'dist-lock' / 'LockService.java'
    good.write_text('package demo; public class LockService { public void get_user() {} }\n', encoding='utf-8')
    (tmp_path / 'dist-stage' / 'vendor.js').write_text('// built\n', encoding='utf-8')
    found = {p.relative_to(tmp_path).as_posix() for p in source_files(tmp_path)}
    assert found == {'dist-lock/LockService.java'}

    # 单次 Java AST 共享解析写入 java_cache，结果须与普通 _parse_java_file 逐值一致。
    s_cache = ParseCache(tmp_path / 'cache', 'structural')
    j_cache = ParseCache(tmp_path / 'cache', 'java')
    ref_cache = ParseCache(tmp_path / 'ref_cache', 'java')
    digest = hashlib.sha256(good.read_text(encoding='utf-8').encode()).hexdigest()
    parse_file_unit(('dist-lock/LockService.java', str(good), digest, s_cache, j_cache, ('svc', 'LockService.java')))
    assert j_cache.snapshot()['writes'] == 1
    ref_res = _parse_java_file('svc', 'LockService.java', good, ref_cache, digest)
    shared_res = _parse_java_file('svc', 'LockService.java', good, j_cache, digest)
    assert j_cache.snapshot()['hits'] == 1
    assert shared_res['symbol'] == ref_res['symbol']

    # symbol 模糊匹配不得将 _ 视为 LIKE 通配符。
    graph = {
        'symbols': [
            {'id': 's1', 'type': 'Function', 'name': 'get_user', 'qualified_name': 'LockService.get_user',
             'parent': 'LockService', 'path': 'dist-lock/LockService.java', 'line': 1, 'end_line': 1,
             'language': 'java', 'module': '', 'hash': digest},
            {'id': 's2', 'type': 'Function', 'name': 'getXuser', 'qualified_name': 'LockService.getXuser',
             'parent': 'LockService', 'path': 'dist-lock/LockService.java', 'line': 2, 'end_line': 2,
             'language': 'java', 'module': '', 'hash': digest},
        ],
        'edges': [],
        'unresolved': [{'path': 'dist-lock/LockService.java', 'caller': 'LockService', 'callee': 'logger.info', 'line': 1, 'reason': 'unresolved'}],
        'coverage': {'dist-lock/LockService.java': {'status': 'parsed', 'language': 'java'}},
    }
    cov = coverage_summary(graph)
    assert cov['estimated_external_calls'] == 1
    write_code_graph_sqlite(tmp_path, graph)
    res = query_code_graph(tmp_path / 'workspace.yaml', 'get_user', 'symbol', limit=10)
    assert [s['name'] for s in res['symbols']] == ['get_user']
