"""性能预算与空间健康护栏 / Performance budget and storage health guardrails.

用于把人工排障经验沉淀为自动可观测信号：在索引完成时检查阶段耗时、缓存命中率、
数据库空闲页比例以及是否残留旧 ``chunk_terms`` 行，仅输出只读告警而不中断业务。
"""
from __future__ import annotations

from typing import Any

# 默认预算阈值（单位：秒 / 比例）
RELATIONS_BUDGET_SECONDS = 60.0
SERVICES_PIPELINE_BUDGET_SECONDS = 300.0
PUBLISHING_BUDGET_SECONDS = 60.0
FREELIST_RATIO_BUDGET = 0.30
MIN_JAVA_FILES_FOR_HIT_RATE = 100
JAVA_CACHE_HIT_RATE_BUDGET = 0.50


def evaluate_job_budget(job: dict[str, Any]) -> list[dict[str, Any]]:
    """根据任务 events 与 service_metrics 返回超预算告警列表（只读）。"""
    warnings: list[dict[str, Any]] = []
    events = job.get('events') or []
    phase_starts: dict[str, float] = {}
    for ev in events:
        if isinstance(ev, dict) and ev.get('phase'):
            phase_starts[str(ev['phase'])] = float(ev.get('elapsed_seconds') or 0)
    if 'relations' in phase_starts and 'services' in phase_starts:
        rel_s = phase_starts['services'] - phase_starts['relations']
        if rel_s > RELATIONS_BUDGET_SECONDS:
            warnings.append({
                'code': 'RELATIONS_OVER_BUDGET',
                'actual': round(rel_s, 1),
                'budget': RELATIONS_BUDGET_SECONDS,
                'message': f'relations 阶段耗时 {rel_s:.1f}s 超过预算 {RELATIONS_BUDGET_SECONDS:.0f}s',
            })
    sm = job.get('service_metrics') or {}
    timing = sm.get('timing_ms') or {}
    pipeline_s = float(timing.get('pipeline_total') or 0) / 1000.0
    if pipeline_s > SERVICES_PIPELINE_BUDGET_SECONDS:
        warnings.append({
            'code': 'SERVICES_PIPELINE_OVER_BUDGET',
            'actual': round(pipeline_s, 1),
            'budget': SERVICES_PIPELINE_BUDGET_SECONDS,
            'message': f'services 阶段耗时 {pipeline_s:.1f}s 超过预算 {SERVICES_PIPELINE_BUDGET_SECONDS:.0f}s',
        })
    unique_java = int(sm.get('unique_java_files') or 0)
    hit_rate = float(sm.get('java_cache_hit_rate') or 0.0)
    if unique_java >= MIN_JAVA_FILES_FOR_HIT_RATE and hit_rate < JAVA_CACHE_HIT_RATE_BUDGET:
        warnings.append({
            'code': 'PARSE_CACHE_HIT_RATE_LOW',
            'actual': round(hit_rate, 4),
            'budget': JAVA_CACHE_HIT_RATE_BUDGET,
            'message': f'Java 解析缓存命中率 {hit_rate:.1%} 低于预算 {JAVA_CACHE_HIT_RATE_BUDGET:.0%}',
        })
    return warnings


def inspect_database_budget(db: Any) -> dict[str, Any]:
    """只读检查 SQLite 控制面库空闲页比例、auto_vacuum 模式与遗留 chunk_terms 行数。"""
    if getattr(db, 'url', ''):
        return {'backend': 'postgres', 'warnings': []}
    warnings: list[dict[str, Any]] = []
    with db.connection() as conn:
        page_count = int(conn.execute('PRAGMA page_count').fetchone()[0] or 0)
        freelist_count = int(conn.execute('PRAGMA freelist_count').fetchone()[0] or 0)
        auto_vacuum_code = int(conn.execute('PRAGMA auto_vacuum').fetchone()[0] or 0)
        legacy_terms = 0
        has_legacy = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chunk_terms'"
        ).fetchone()
        if has_legacy:
            row = conn.execute('SELECT 1 FROM chunk_terms LIMIT 1').fetchone()
            legacy_terms = int(conn.execute('SELECT COUNT(*) FROM chunk_terms').fetchone()[0]) if row else 0
    freelist_ratio = round(freelist_count / page_count, 4) if page_count else 0.0
    auto_vacuum = {0: 'NONE', 1: 'FULL', 2: 'INCREMENTAL'}.get(auto_vacuum_code, str(auto_vacuum_code))
    if freelist_ratio > FREELIST_RATIO_BUDGET:
        warnings.append({
            'code': 'SQLITE_FREELIST_HIGH',
            'actual': freelist_ratio,
            'budget': FREELIST_RATIO_BUDGET,
            'message': f'platform.db 空闲页占比 {freelist_ratio:.1%}，建议执行 incremental_vacuum 或 VACUUM',
        })
    if legacy_terms > 0:
        warnings.append({
            'code': 'LEGACY_CHUNK_TERMS_PRESENT',
            'actual': legacy_terms,
            'budget': 0,
            'message': f'存在 {legacy_terms} 行遗留旧 chunk_terms，重跑对应项目索引可自动迁移至 FTS5',
        })
    return {
        'backend': 'sqlite',
        'page_count': page_count,
        'freelist_count': freelist_count,
        'freelist_ratio': freelist_ratio,
        'auto_vacuum': auto_vacuum,
        'legacy_chunk_terms_rows': legacy_terms,
        'warnings': warnings,
    }
