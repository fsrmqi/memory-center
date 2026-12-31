# Module Boundary & Retirement Audit / 模块边界与瘦身审计

> 基准版本 / Baseline: **6.0.0b40**。本文件记录 5.0/6.0 独立服务层与 4.x 遗留代码之间的实测依赖边界，指导按阶段安全收口。

## 实测体量 / Measured Footprint

| 分层 | Python 行数 | 说明 |
|---|---:|---|
| `memory_center/platform/` + `memory_center/service/` | **~17,500** | 当前在线服务（控制面、授权、任务、知识、检索、SSE、Retention、SCIP、统一 MCP、管理 API） |
| `memory_center/core/` + `memory_center/application/` | **~71,980** | 4.x 引擎遗产；在线服务仅直接引用 **17 个模块** |

## 在线服务实际引用的 17 个 `core/` / `application/` 模块

1. `core.foundation.catalog`（高频，34 次）— 错误码与目录校验原语
2. `core.foundation.models`
3. `core.foundation.continuation`
4. `core.storage.catalog`
5. `core.storage.workspace`
6. `core.storage.graph`
7. `core.indexing.language_registry`
8. `core.indexing.parse_result`
9. `core.indexing.structural_parser`
10. `core.indexing.tree_sitter_parser`
11. `core.indexing.reindex`
12. `core.orchestrator.query`
13. `core.orchestrator.impact`
14. `core.knowledge.wiki_errors`
15. `core.contracting.static`
16. `core.profiles`
17. `application.workspaces`

## 收口原则 / Staged Retirement Plan

1. **禁止盲删**：`tests/domain/`、`tests/regression/` 仍覆盖部分 4.x 算法回归；物理移除前必须先完成对等测试迁入。
2. **先抽原语再归档**：优先将 `core.foundation.*`、`core.indexing.*` 与 `core.storage.graph` 中被复用的最小接口收敛为稳定内核，再按模块迁移或归档未引用文件（如 `core/tasks/delivery.py`、`core/orchestrator/group.py` 等）。
3. **新模块遵循单职责**：
   - `platform/retention.py`：统一数据保留策略注册表（`mcp_calls` / `jobs_history` / `audit_log` / `chunk_indexes`）
   - `platform/events.py`：进程内有界 SSE 事件总线（`/api/v1/events`）
   - `platform/cas.py`：内容寻址缓存键原语（`content_sha256 + parser_version + config_digest`）
   - `platform/scip_import.py`：可选 SCIP 编译器事实导入通道
   - `platform/jobs_scan.py`：从 `jobs.py` 拆出的纯源码扫描与预算限制模块
