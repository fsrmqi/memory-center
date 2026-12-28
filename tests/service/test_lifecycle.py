from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from memory_center.platform.storage_maintenance import StorageMaintenance
from tests.service import test_platform
from tests.service.test_incremental_index import build
from tests.service.test_project_embedding import settings

service = test_platform.service


def test_memory_evidence_repeated_index_and_opt_in_retention(service):
    _, _, platform, spaces = service
    space = spaces[0]
    wid = space['workspace_id']
    settings(platform, wid, 'off')
    _, first = build(platform, space)
    knowledge = platform.knowledge
    text = 'check `Entry.java` for lifecycleprobe'
    with ThreadPoolExecutor(3) as pool:
        replies = list(pool.map(lambda _: knowledge.memory('admin', wid, text, True), range(3)))
    assert len({r['id'] for r in replies}) == 1
    assert replies[0]['code_evidence']['Entry.java']
    assert knowledge.memory('other', wid, text, True)['id'] != replies[0]['id']
    assert knowledge.memory('admin', wid, text)['id'] != replies[0]['id']
    expired = knowledge.memory('admin', wid, 'past', True, expires_at='2000-01-01T00:00:00Z')
    path = Path(space['root']) / 'Entry.java'
    path.write_text(path.read_text() + ' // changed')
    _, second = build(platform, space)
    assert first.exists()
    rows = {r['id']: r for r in knowledge.list_page(wid, 'memory')['items']}
    assert rows[expired['id']]['review_reason'] == 'expired'
    assert rows[replies[0]['id']]['review_reason'] == 'source_changed'
    result = platform.lookup(platform.administrator(), wid, 'lifecycleprobe', 'keyword')
    assert result['items'][0]['freshness'] == 'STALE'
    policy = StorageMaintenance(platform)
    policy.configure(wid, 0, policy.settings(wid)['revision'], automatic=True)
    unknown = second.parent / 'unknown'
    unknown.mkdir()
    path.write_text(path.read_text() + ' // changed again')
    job, third = build(platform, space)
    assert job['retention']['removed'] == 2
    assert not first.exists() and not second.exists()
    assert third.exists() and unknown.exists()
    assert build(platform, space)[1] == third
