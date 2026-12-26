import type { Workspace } from '../../api'
import type { ContinentBuildingSpec, IslandSpec } from '../biomes/types'

export function projectIslandId(workspaceId: string): string {
  return `project:${workspaceId}`
}

export function buildOverworldIslands(
  workspaces: Workspace[],
  runningWorkspaceIds: Set<string> = new Set(),
  vitalityMap: Record<string, { wikiCount: number; memoryCount: number; pendingCount: number }> = {}
): IslandSpec[] {
  const totalWiki = Object.values(vitalityMap).reduce((acc, v) => acc + (v.wikiCount || 0) + (v.memoryCount || 0), 0)
  const totalPending = Object.values(vitalityMap).reduce((acc, v) => acc + (v.pendingCount || 0), 0)

  const islands: IslandSpec[] = [
    {
      id: 'personal',
      kind: 'personal',
      name: '今天 · 书斋',
      subtitle: '随手记 · 待办 · 待拍板信笺',
      defaultBiome: 'qingming-scroll',
      position: [0, 0.4, 0],
      radius: 2.45,
      status: 'ready',
      badgeCount: totalPending || undefined,
      prosperity: 3,
    },
    {
      id: 'wiki',
      kind: 'wiki',
      name: '藏书阁 · 知识库',
      subtitle: totalWiki ? `已沉淀 ${totalWiki} 篇知识与记忆` : 'Wiki · 长期记忆 · 外部目录',
      defaultBiome: 'qingming-scroll',
      position: [-7.2, 0.9, -4.6],
      radius: 2.15,
      status: 'ready',
      knowledgeCount: totalWiki,
      prosperity: totalWiki > 20 ? 3 : totalWiki > 3 ? 2 : 1,
    },
    {
      id: 'skills',
      kind: 'skills',
      name: '百工坊 · Skill',
      subtitle: '经验孵化 · Skill 管理',
      defaultBiome: 'qingming-scroll',
      position: [7.2, 0.7, -4.6],
      radius: 2.0,
      status: 'ready',
      prosperity: 2,
    },
    {
      id: 'system',
      kind: 'system',
      name: '钦天监 · 连接与星轨',
      subtitle: '连接 Agent · 模型 · 任务进度',
      defaultBiome: 'qingming-scroll',
      position: [0, -0.2, -8.8],
      radius: 1.9,
      status: runningWorkspaceIds.size > 0 ? 'running' : 'ready',
      badgeCount: runningWorkspaceIds.size || undefined,
      prosperity: 2,
    },
  ]

  // Place registered workspaces along the southern crescent / outer ring
  const list = workspaces.slice(0, 12)
  const count = list.length
  if (count === 0) {
    islands.push({
      id: 'project:__empty__',
      kind: 'project',
      name: '新项目洲岛（待接入）',
      subtitle: '点击接入第一个源码项目',
      defaultBiome: 'qingming-scroll',
      position: [0, 0.2, 7.6],
      radius: 1.75,
      status: 'not_indexed',
      serviceCount: 0,
      prosperity: 0,
      services: [],
    })
    return islands
  }

  list.forEach((ws, idx) => {
    const ring = idx < 5 ? 0 : 1
    const inRingIdx = ring === 0 ? idx : idx - 5
    const inRingCount = ring === 0 ? Math.min(count, 5) : count - 5
    const spread = Math.min(Math.PI * 0.92, 0.55 + inRingCount * 0.36)
    const angle =
      inRingCount === 1
        ? Math.PI / 2
        : Math.PI / 2 - spread / 2 + (inRingIdx / (inRingCount - 1)) * spread
    const dist = ring === 0 ? 8.2 : 13.4
    const x = Math.cos(angle) * dist
    const z = Math.sin(angle) * dist
    const isRunning = runningWorkspaceIds.has(ws.workspace_id)
    const status = isRunning
      ? 'running'
      : ws.status === 'paused'
        ? 'paused'
        : ws.index_status === 'stale'
          ? 'stale'
          : ws.index_status === 'not_indexed'
            ? 'not_indexed'
            : 'ready'

    const svcCount = ws.services?.length || 0
    const vit = vitalityMap[ws.workspace_id]
    const kCount = (vit?.wikiCount || 0) + (vit?.memoryCount || 0)
    const score = svcCount + kCount * 0.4 + (status === 'ready' ? 1 : 0)
    const prosperity = status === 'not_indexed' ? 0 : score >= 8 ? 3 : score >= 3 ? 2 : 1

    islands.push({
      id: projectIslandId(ws.workspace_id),
      kind: 'project',
      name: ws.name || ws.workspace_id,
      subtitle: `${svcCount} 服务${kCount ? ` · ${kCount} 记忆` : ''} · ${status === 'running' ? '准备中' : status === 'stale' ? '可更新' : status === 'paused' ? '已暂停' : status === 'not_indexed' ? '初生荒岛' : '生机盎然'}`,
      defaultBiome: 'qingming-scroll',
      workspaceId: ws.workspace_id,
      position: [Number(x.toFixed(2)), (idx % 3) * 0.35 - 0.15, Number(z.toFixed(2))],
      radius: Math.min(2.45, 1.55 + svcCount * 0.09 + Math.min(0.4, kCount * 0.02)),
      status,
      badgeCount: vit?.pendingCount || undefined,
      serviceCount: svcCount,
      knowledgeCount: kCount,
      prosperity,
      services: ws.services || [],
    })
  })

  return islands
}

export function buildContinentBuildings(
  island: IslandSpec,
  fallbackWorkspaceId = ''
): ContinentBuildingSpec[] {
  const ws = island.workspaceId || fallbackWorkspaceId

  if (island.kind === 'personal') {
    return [
      {
        id: 'b-today',
        name: '今天',
        subtitle: '待办与焦点',
        role: 'hub',
        position: [0, 0, -0.6],
        scale: 1.15,
        accent: '#34d399',
        drawer: { section: 'personal', personalView: 'today', title: '今天', subtitle: '个人空间 · 今日概览', workspace: ws },
      },
      {
        id: 'b-records',
        name: '个人记录',
        subtitle: '灵感 · 笔记',
        role: 'library',
        position: [-4.8, 0, 2.2],
        accent: '#38bdf8',
        drawer: { section: 'personal', personalView: 'records', title: '个人记录', subtitle: '个人空间 · 长期记录', workspace: ws },
      },
      {
        id: 'b-reviews',
        name: '日周回顾',
        subtitle: '周期复盘与总结',
        role: 'garden',
        position: [4.8, 0, 2.2],
        accent: '#f59e0b',
        drawer: { section: 'personal', personalView: 'reviews', title: '日周回顾', subtitle: '个人空间 · 周期复盘', workspace: ws },
      },
      {
        id: 'b-candidates',
        name: '知识审核与复用',
        subtitle: '待确认候选',
        role: 'workshop',
        position: [0, 0, 5.2],
        accent: '#fb7185',
        drawer: { section: 'personal', personalView: 'candidates', title: '知识审核与复用', subtitle: '个人空间 · 候选流转', workspace: ws },
      },
    ]
  }

  if (island.kind === 'wiki') {
    return [
      {
        id: 'b-wiki-library',
        name: 'Wiki 知识库',
        subtitle: '藏书阁 · 团队与项目页面',
        role: 'library',
        position: [-3.8, 0, -3.6],
        scale: 1.2,
        accent: '#b91c1c',
        drawer: { section: 'wiki', title: 'Wiki', subtitle: '项目知识页面', workspace: ws },
      },
      {
        id: 'b-memory-terrace',
        name: '长期记忆',
        subtitle: '已确认与待确认事实',
        role: 'hub',
        position: [4.0, 0, -3.2],
        scale: 1.05,
        accent: '#0f766e',
        drawer: { section: 'memory', title: '长期记忆', subtitle: '项目记忆', workspace: ws },
      },
      {
        id: 'b-wiki-sources',
        name: '外部目录',
        subtitle: '接入外部只读 Wiki',
        role: 'portal',
        position: [-4.2, 0, 3.8],
        accent: '#d97706',
        drawer: { section: 'wiki-sources', title: 'Wiki 目录', subtitle: '外部只读知识源', workspace: ws },
      },
      {
        id: 'b-doc-search',
        name: '查知识',
        subtitle: '统一搜索资料与代码',
        role: 'beacon',
        position: [4.2, 0, 3.8],
        accent: '#15803d',
        drawer: { section: 'document', title: '查知识', subtitle: '统一检索入口', workspace: ws },
      },
    ]
  }

  if (island.kind === 'skills') {
    return [
      {
        id: 'b-skills-published',
        name: 'Skill 管理',
        subtitle: '可用 · 候选 · 已发布',
        role: 'hub',
        position: [-3.8, 0, -2.2],
        scale: 1.15,
        accent: '#fb7185',
        drawer: { section: 'skills', title: 'Skill 管理', subtitle: '管理可复用能力', workspace: ws },
      },
      {
        id: 'b-governance',
        name: '知识治理',
        subtitle: '晋升 · 归档 · 结构分析',
        role: 'beacon',
        position: [3.8, 0, -2.2],
        scale: 1.1,
        accent: '#fbbf24',
        drawer: { section: 'governance', title: '知识治理', subtitle: '受管知识维护', workspace: ws },
      },
      {
        id: 'b-candidates-forge',
        name: '知识审核与复用',
        subtitle: '从经验孵化新 Skill',
        role: 'workshop',
        position: [0, 0, 4.2],
        accent: '#f97316',
        drawer: { section: 'personal', personalView: 'candidates', title: '知识审核与复用', subtitle: '候选孵化', workspace: ws },
      },
    ]
  }

  if (island.kind === 'system') {
    return [
      {
        id: 'b-jobs',
        name: '后台任务',
        subtitle: '索引与整理进度',
        role: 'tower',
        position: [-4.4, 0, -2.5],
        accent: '#fbbf24',
        drawer: { section: 'jobs', title: '后台任务', subtitle: '索引与校验进度', workspace: ws },
      },
      {
        id: 'b-traces',
        name: '调用监控',
        subtitle: '实时 Agent 访问记录',
        role: 'beacon',
        position: [4.4, 0, -2.5],
        accent: '#22d3ee',
        drawer: { section: 'traces', title: '调用监控', subtitle: '实时调用轨迹', workspace: ws },
      },
      {
        id: 'b-models',
        name: '模型设置',
        subtitle: '向量与对话模型',
        role: 'hub',
        position: [-3.6, 0, 3.8],
        accent: '#a78bfa',
        drawer: { section: 'models', title: '模型设置', subtitle: '模型连接配置', workspace: ws },
      },
      {
        id: 'b-credentials',
        name: '连接 Agent',
        subtitle: '接入 Codex / Claude / Cursor / Gemini',
        role: 'portal',
        position: [3.6, 0, 3.8],
        accent: '#34d399',
        drawer: { section: 'credentials', title: '连接 Agent', subtitle: '一键复制接入配置', workspace: ws },
      },
    ]
  }

  // Project Continent: central hub + dynamic service towers + knowledge/handoff stations
  const buildings: ContinentBuildingSpec[] = [
    {
      id: 'b-project-hub',
      name: `${island.name} · 指挥中枢`,
      subtitle: '项目概览 · 交接单 · 存储治理',
      role: 'hub',
      position: [0, 0, 0],
      scale: 1.2,
      accent: '#38bdf8',
      drawer: { section: 'projects', title: island.name, subtitle: '项目概览与交接', workspace: ws },
    },
    {
      id: 'b-project-wiki',
      name: '项目知识库',
      subtitle: '查知识 · 长期记忆',
      role: 'library',
      position: [-5.6, 0, 4.2],
      scale: 0.92,
      accent: '#a78bfa',
      drawer: { section: 'memory', title: `${island.name} · 长期记忆`, subtitle: '项目记忆与事实', workspace: ws },
    },
    {
      id: 'b-project-traces',
      name: '调用监控塔',
      subtitle: '实时 Agent 轨迹',
      role: 'beacon',
      position: [5.6, 0, 4.2],
      scale: 0.92,
      accent: '#fbbf24',
      drawer: { section: 'traces', title: `${island.name} · 调用监控`, subtitle: 'MCP 调用链路', workspace: ws },
    },
  ]

  const services = (island.services || []).slice(0, 8)
  services.forEach((svc, idx) => {
    const angle = -Math.PI * 0.85 + (services.length === 1 ? Math.PI * 0.35 : (idx / (services.length - 1)) * Math.PI * 0.7)
    const radius = 5.8
    buildings.push({
      id: `b-svc-${svc.service_id || idx}`,
      name: svc.name || svc.service_id,
      subtitle: `Service · ${svc.type || 'code'}`,
      role: 'tower',
      position: [Number((Math.cos(angle) * radius).toFixed(2)), 0, Number((Math.sin(angle) * radius).toFixed(2))],
      scale: 0.88,
      accent: idx % 2 === 0 ? '#38bdf8' : '#34d399',
      drawer: {
        section: 'document',
        title: `${svc.name} · 查知识`,
        subtitle: `项目 ${island.name} · ${svc.path || ''}`,
        workspace: ws,
      },
    })
  })

  return buildings
}
