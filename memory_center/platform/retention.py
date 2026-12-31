"""统一数据生命周期与保留策略注册表 / First-class retention policy registry.

Each long-lived storage surface registers its retention contract here so no table
can silently grow without bound.
"""
from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


def _env_nonneg_int(name: str, default: int) -> int:
    raw = os.environ.get(name, '').strip()
    if not raw:
        return default
    try:
        return max(0, int(raw))
    except ValueError:
        return default


@dataclass(frozen=True)
class RetentionPolicy:
    name: str
    table: str
    description: str
    days_env: str = ''
    max_rows_env: str = ''
    default_days: int = 0
    default_max_rows: int = 0
    rebuildable: bool = False
    delete_mode: str = 'ttl'
    pruner: Callable[[], dict] | None = None

    @property
    def days(self) -> int:
        return _env_nonneg_int(self.days_env, self.default_days) if self.days_env else self.default_days

    @property
    def max_rows(self) -> int:
        return _env_nonneg_int(self.max_rows_env, self.default_max_rows) if self.max_rows_env else self.default_max_rows

    def to_dict(self) -> dict:
        return {
            'name': self.name,
            'table': self.table,
            'description': self.description,
            'retention_days': self.days,
            'max_records': self.max_rows,
            'rebuildable': self.rebuildable,
            'delete_mode': self.delete_mode,
        }


class RetentionRegistry:
    def __init__(self, store=None, call_traces=None):
        self.store = store
        self.call_traces = call_traces
        self._policies: dict[str, RetentionPolicy] = {}
        self._register_defaults()

    def register(self, policy: RetentionPolicy) -> None:
        self._policies[policy.name] = policy

    def _register_defaults(self) -> None:
        self.register(RetentionPolicy(
            name='mcp_calls',
            table='mcp_calls',
            description='MCP 调用轨迹元数据（自动裁剪非运行中记录）',
            days_env='MEMORY_CENTER_TRACE_RETENTION_DAYS',
            max_rows_env='MEMORY_CENTER_TRACE_MAX_RECORDS',
            default_days=30,
            default_max_rows=10000,
            rebuildable=False,
            delete_mode='ttl+cap',
            pruner=self._prune_traces,
        ))
        self.register(RetentionPolicy(
            name='jobs_history',
            table='records(kind=job)',
            description='已结束的后台任务记录（保留最近 90 天或 2000 条）',
            days_env='MEMORY_CENTER_JOB_RETENTION_DAYS',
            max_rows_env='MEMORY_CENTER_JOB_MAX_RECORDS',
            default_days=90,
            default_max_rows=2000,
            rebuildable=False,
            delete_mode='ttl+cap',
            pruner=self._prune_terminal_jobs,
        ))
        self.register(RetentionPolicy(
            name='audit_log',
            table='records(kind=audit)',
            description='安全与管理审计日志（保留最近 90 天或 20000 条）',
            days_env='MEMORY_CENTER_AUDIT_RETENTION_DAYS',
            max_rows_env='MEMORY_CENTER_AUDIT_MAX_RECORDS',
            default_days=90,
            default_max_rows=20000,
            rebuildable=False,
            delete_mode='ttl+cap',
            pruner=self._prune_audit,
        ))
        self.register(RetentionPolicy(
            name='chunk_indexes',
            table='chunks / chunk_fts',
            description='可由源码与权威知识重建的检索投影（随代际切换自动清理）',
            default_days=0,
            default_max_rows=0,
            rebuildable=True,
            delete_mode='generation_swap',
        ))

    def _prune_traces(self) -> dict:
        if not self.call_traces:
            return {'removed': 0}
        return self.call_traces.prune()

    def _prune_terminal_jobs(self) -> dict:
        if not self.store:
            return {'removed': 0}
        policy = self._policies['jobs_history']
        removed = 0
        status_expr = "(payload::jsonb->>'status')" if self.store.db.url else "json_extract(payload,'$.status')"
        terminal = "('succeeded','failed','cancelled','interrupted')"
        with self.store.db.connection(True) as db:
            if policy.days > 0:
                cutoff = (datetime.now(timezone.utc) - timedelta(days=policy.days)).isoformat()
                cur = db.execute(
                    f"DELETE FROM records WHERE kind='job' AND {status_expr} IN {terminal} AND updated_at<?",
                    (cutoff,),
                )
                removed += max(0, cur.rowcount or 0)
            if policy.max_rows > 0:
                row = db.execute(
                    "SELECT updated_at,id FROM records WHERE kind='job' ORDER BY updated_at DESC,id DESC LIMIT 1 OFFSET ?",
                    (policy.max_rows - 1,),
                ).fetchone()
                if row:
                    cur = db.execute(
                        f"DELETE FROM records WHERE kind='job' AND {status_expr} IN {terminal} "
                        "AND (updated_at<? OR (updated_at=? AND id<?))",
                        (row[0], row[0], row[1]),
                    )
                    removed += max(0, cur.rowcount or 0)
        return {'removed': removed, 'retention_days': policy.days, 'max_records': policy.max_rows}

    def _prune_audit(self) -> dict:
        if not self.store:
            return {'removed': 0}
        policy = self._policies['audit_log']
        removed = 0
        with self.store.db.connection(True) as db:
            if policy.days > 0:
                cutoff = (datetime.now(timezone.utc) - timedelta(days=policy.days)).isoformat()
                cur = db.execute("DELETE FROM records WHERE kind='audit' AND updated_at<?", (cutoff,))
                removed += max(0, cur.rowcount or 0)
            if policy.max_rows > 0:
                row = db.execute(
                    "SELECT updated_at,id FROM records WHERE kind='audit' ORDER BY updated_at DESC,id DESC LIMIT 1 OFFSET ?",
                    (policy.max_rows - 1,),
                ).fetchone()
                if row:
                    cur = db.execute(
                        "DELETE FROM records WHERE kind='audit' AND (updated_at<? OR (updated_at=? AND id<?))",
                        (row[0], row[0], row[1]),
                    )
                    removed += max(0, cur.rowcount or 0)
        return {'removed': removed, 'retention_days': policy.days, 'max_records': policy.max_rows}

    def summary(self) -> dict:
        return {
            'policies': [p.to_dict() for p in self._policies.values()],
        }

    def prune_all(self) -> dict:
        results = {}
        total_removed = 0
        for name, policy in self._policies.items():
            if not policy.pruner:
                continue
            try:
                res = policy.pruner()
            except Exception as exc:  # pragma: no cover - defensive per-policy isolation
                results[name] = {'error': type(exc).__name__, 'removed': 0}
                continue
            results[name] = res
            total_removed += int(res.get('removed', 0) or 0)
        return {'total_removed': total_removed, 'results': results}
