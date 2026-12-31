"""统一 MCP 调用切面、失败记录、隔离与计量统计。"""
import asyncio,json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from memory_center.core.foundation.catalog import CatalogError
from memory_center.platform.call_traces import CallTraces,observe_mcp_call,span
from tests.service.test_platform import service,mcp_connect,credential  # noqa: F401


def call(client,headers,name,args):
    return client.post('/mcp',headers=headers,json={'jsonrpc':'2.0','id':17,'method':'tools/call','params':{'name':name,'arguments':args}}).json()


def test_success_failure_identity_redaction_and_stats(service):
    client,headers,platform,spaces=service
    cred=credential(client,headers,[spaces[0]['workspace_id']]);mcp=mcp_connect(client,cred['token'])
    success=call(client,mcp,'mc_workspaces',{})
    assert 'error' not in success
    secret='secret-input-do-not-store'
    failed=call(client,mcp,'mc_lookup',{'workspace_id':spaces[0]['workspace_id'],'query':secret,'limit':100})
    assert failed['result']['isError']
    rows=client.get('/api/v1/call-traces',headers=headers).json()['items']
    assert len(rows)==2 and {r['status'] for r in rows}=={'succeeded','failed'}
    assert all(r['client']=='test' and r['actor']==cred['id'] and r['caller']['identity_assurance']=='credential' for r in rows)
    assert secret not in json.dumps(rows) and cred['token'] not in json.dumps(rows)
    bad=next(r for r in rows if r['status']=='failed');assert bad['error_code']=='QUERY_INVALID'
    detail=client.get('/api/v1/call-traces/'+bad['id'],headers=headers).json()
    assert [s['name'] for s in detail['spans']]==['authorize','tool.execute']
    assert detail['spans'][-1]['status']=='failed' and detail['duration_ms']>=0 and detail['finished_at']
    stats=client.get('/api/v1/call-traces/statistics',headers=headers).json()
    assert stats['total']==2 and stats['failed']==1 and stats['success_rate']==.5
    assert platform.call_traces.list_page(actor=cred['id'])['total']==2
    assert client.get('/api/v1/call-traces').status_code==401
    assert client.get('/api/v1/call-traces',headers={'Authorization':'Bearer '+cred['token']}).status_code==401
    assert client.get('/api/v1/call-traces?start=bad',headers=headers).status_code==422


def test_permissions_and_transport_failures_are_distinct(service):
    client,headers,platform,spaces=service
    cred=credential(client,headers,[spaces[0]['workspace_id']],False);mcp=mcp_connect(client,cred['token'])
    assert call(client,mcp,'mc_memory_write',{'workspace_id':spaces[0]['workspace_id'],'content':'private'})['result']['isError']
    client.post('/mcp',headers={'Authorization':'Bearer invalid-secret'},json={})
    rows=platform.call_traces.list_page()['items'];assert len(rows)==2
    assert all(r['status']=='rejected' for r in rows)
    assert {r['kind'] for r in rows}=={'tool','transport'}
    assert 'private' not in json.dumps(rows) and 'invalid-secret' not in json.dumps(rows)


def test_paging_time_filters_and_restart_interruption(service):
    _,_,platform,spaces=service
    traces=platform.call_traces
    for i in range(23):
        value=traces.begin('fixture',{}, {'actor':'tester','client':'fixture'})
        traces.finish(value,'succeeded',i/1000)
    assert traces.list_page(3,10)['total']==23 and len(traces.list_page(3,10)['items'])==3
    assert traces.list_page(tool='other')['total']==0
    assert traces.statistics(tool='fixture')['avg_ms']==11
    value=traces.begin('unfinished',{}, {'actor':'tester','client':'fixture'})
    reloaded=CallTraces(platform.store)
    assert reloaded.detail(value['id'])['status']=='interrupted'
    assert reloaded.detail(value['id'])['error_code']=='SERVICE_RESTARTED'


def test_job_links_and_parallel_records(service):
    _,_,platform,spaces=service
    job=platform.store.create('job',{'workspace_id':spaces[0]['workspace_id'],'status':'failed','error':'fixture'})
    traces=platform.call_traces
    value=traces.begin('mc_index',{'workspace_id':spaces[0]['workspace_id']},{'actor':'admin','client':'fixture'})
    traces.finish(value,'succeeded',.01,result=([],job))
    assert traces.detail(value['id'])['linked_job']['status']=='failed'
    platform.store.delete('job',job['id'])
    assert traces.detail(value['id'])['linked_job_missing']
    def write(i):
        record=traces.begin('parallel',{}, {'actor':str(i),'client':'fixture'})
        traces.finish(record,'succeeded',.01)
    with ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(write,range(20)))
    assert traces.statistics(tool='parallel')['total']==20


def test_aspect_cancellation_and_record_failure_do_not_change_result(service,monkeypatch):
    _,_,platform,_=service
    class Fake:
        def __init__(self):self.platform=platform
        def caller_metadata(self):return {'actor':'admin','client':'fixture'}
        @observe_mcp_call
        async def call_tool(self,name,arguments):
            with span('tool.execute'):
                if name=='cancel':raise asyncio.CancelledError()
                return {'items':[1]}
    fake=Fake()
    with pytest.raises(asyncio.CancelledError):asyncio.run(fake.call_tool('cancel',{}))
    assert platform.call_traces.list_page()['items'][0]['status']=='cancelled'
    monkeypatch.setattr(platform.call_traces,'_put',lambda *args:(_ for _ in ()).throw(OSError('secret-error')))
    assert asyncio.run(fake.call_tool('ok',{}))=={'items':[1]}
    assert platform.call_traces.dropped==2


def test_session_result_id_does_not_overwrite_trace_id(service):
    _,_,platform,_=service
    traces=platform.call_traces
    record=traces.begin('mc_start',{'intent':'demo'},{'actor':'admin','client':'fixture'})
    original_id=record['id']
    traces.finish(record,'succeeded',0.02,result=([],{'id':'session_abc123','workspace_id':'ws_demo'}))
    assert record['id']==original_id
    assert record['session_id']=='session_abc123'
    assert record['workspace_id']=='ws_demo'
    rows=traces.list_page()['items']
    assert len(rows)==1 and rows[0]['id']==original_id and rows[0]['status']=='succeeded'
    reloaded=CallTraces(platform.store)
    assert reloaded.list_page()['items'][0]['status']=='succeeded'


def test_retention_prunes_by_age_and_count_without_dropping_running(service):
    from datetime import datetime,timedelta,timezone
    _,_,platform,_=service
    traces=CallTraces(platform.store,retention_days=30,max_records=5)
    old_ts=(datetime.now(timezone.utc)-timedelta(days=45)).isoformat()
    old=traces.begin('old_tool',{},{'actor':'admin','client':'fixture'})
    old['started_at']=old_ts
    traces.finish(old,'succeeded',0.01)
    active=traces.begin('active_tool',{},{'actor':'admin','client':'fixture'})
    active['started_at']=old_ts
    traces.checkpoint(active)
    result=traces.prune()
    assert result['removed']==1
    ids={r['id'] for r in traces.list_page(page_size=20)['items']}
    assert old['id'] not in ids and active['id'] in ids
    for i in range(6):
        rec=traces.begin(f't{i}',{},{'actor':'admin','client':'fixture'})
        traces.finish(rec,'succeeded',0.01)
    traces.prune()
    remaining=traces.list_page(page_size=20)['items']
    assert len(remaining)==6  # 5 newest terminal + 1 running
    assert active['id'] in {r['id'] for r in remaining}
    stats=traces.statistics()
    assert stats['retention']=={'days':30,'max_records':5}


def test_transport_error_codes_distinguish_http_status(service):
    client,_,platform,_=service
    client.post('/mcp',headers={'Accept':'text/plain'},json={})
    rows=platform.call_traces.list_page()['items']
    assert rows and rows[0]['tool']=='mcp.transport'
    assert rows[0]['http_status']>=400
    assert rows[0]['error_code'] in {'BAD_REQUEST','UNAUTHORIZED','REQUEST_REJECTED','SESSION_OR_PATH_NOT_FOUND','UNSUPPORTED_ACCEPT','MCP_HTTP_ERROR'}


def test_caller_auto_resolution_from_headers_session_and_ua(service,monkeypatch):
    from memory_center.platform.call_traces import infer_client_from_headers,parse_user_agent
    from memory_center.service.proxy import detect_proxy_client

    assert parse_user_agent('Cursor/0.45.0 Electron/31')=='cursor'
    assert parse_user_agent('python-httpx/0.28.1')=='python-httpx'
    assert infer_client_from_headers({'x-memory-center-client':'codex','user-agent':'python-httpx/0.28'},'cursor')==('codex','header')
    assert infer_client_from_headers({'user-agent':'python-httpx/0.28'},'cursor')==('cursor','session_history')
    assert infer_client_from_headers({'user-agent':'ClaudeCode/1.2'})==('claude','user_agent')
    assert infer_client_from_headers({})==('unknown','unavailable')

    _,_,platform,_=service
    rec=platform.call_traces.begin('mc_workspaces',{},{'actor':'admin','client':'codex','transport_session_hash':'sid123'})
    platform.call_traces.finish(rec,'succeeded',0.01)
    assert platform.call_traces.resolve_session_client('sid123')=='codex'
    reloaded=CallTraces(platform.store)
    assert reloaded.resolve_session_client('sid123')=='codex'

    monkeypatch.setenv('MEMORY_CENTER_CLIENT','antigravity')
    assert detect_proxy_client()=='antigravity'
