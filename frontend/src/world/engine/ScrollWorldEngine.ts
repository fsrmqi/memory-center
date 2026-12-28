import type { ContinentBuildingSpec, IslandSpec, ProjectedLabel } from '../biomes/types'
import { buildContinentBuildings } from '../data/worldLayout'

export type SpriteKey =
  | 'island-personal'
  | 'island-wiki'
  | 'island-project'
  | 'island-skills'
  | 'island-system'
  | 'pavilion-tower'
  | 'pavilion-hall'
  | 'pavilion-observatory'
  | 'pavilion-workshop'
  | 'pavilion-stele'
  | 'pavilion-study'

export interface ScrollNode {
  id: string
  name: string
  subtitle: string
  spriteKey: SpriteKey
  wx: number
  wy: number
  /** Normalized (0..1) anchor inside continent backdrop image so buildings stay pixel-locked on any viewport. */
  uv?: [number, number]
  size: number
  depth: number
  accent: string
  badgeCount?: number
  status?: string
  prosperity?: number
  highlighted?: boolean
  onSelect: () => void
}

export interface HoverCardInfo {
  id: string
  name: string
  subtitle: string
  realmTag?: string
  x: number
  y: number
  accent: string
  badgeCount?: number
  traceCount?: number
  recentVisitor?: string
  status?: string
}

export interface ScrollLink {
  fromId: string
  toId: string
  color: string
  highlighted?: boolean
  astralOnly?: boolean
  activity?: number
}

export interface ScrollEngineCallbacks {
  onLabels(labels: ProjectedLabel[]): void
  onHover(info: HoverCardInfo | null): void
  onBackgroundClick(): void
}

const ART_BASE = '/admin/world-art/'
const ISLAND_KEYS: SpriteKey[] = [
  'island-personal',
  'island-wiki',
  'island-project',
  'island-skills',
  'island-system',
]
const PAVILION_KEYS: SpriteKey[] = [
  'pavilion-tower',
  'pavilion-hall',
  'pavilion-observatory',
  'pavilion-workshop',
  'pavilion-stele',
  'pavilion-study',
]
const CONTINENT_BACKDROPS = [
  'backdrop-continent',
  'backdrop-qianli',
  'backdrop-taoyuan',
  'backdrop-tiangong',
  'backdrop-qintian',
] as const

type BackdropKey = 'backdrop-honghuang' | 'backdrop-overworld' | typeof CONTINENT_BACKDROPS[number]

const REALM_TAGS: Record<IslandSpec['kind'], string> = {
  personal: '桃源书院',
  wiki: '千里江山',
  project: '清明上河',
  skills: '天工开物',
  system: '紫微钦天',
}

function continentBackdropFor(kind: IslandSpec['kind']): BackdropKey {
  switch (kind) {
    case 'wiki':
      return 'backdrop-qianli'
    case 'personal':
      return 'backdrop-taoyuan'
    case 'skills':
      return 'backdrop-tiangong'
    case 'system':
      return 'backdrop-qintian'
    default:
      return 'backdrop-continent'
  }
}

const MANSIONS_28 = [
  '角', '亢', '氐', '房', '心', '尾', '箕',
  '斗', '牛', '女', '虚', '危', '室', '壁',
  '奎', '娄', '胃', '昴', '毕', '觜', '参',
  '井', '鬼', '柳', '星', '张', '翼', '轸',
]

function resolveBuildingSprite(b: ContinentBuildingSpec, idx: number): SpriteKey {
  switch (b.id) {
    case 'b-today':
    case 'b-memory-terrace':
      return 'pavilion-study'
    case 'b-doc-search':
    case 'b-governance':
    case 'b-project-wiki':
      return 'pavilion-stele'
    case 'b-jobs':
      return 'pavilion-workshop'
    case 'b-project-traces':
    case 'b-traces':
      return 'pavilion-observatory'
    case 'b-skills-published':
    case 'b-candidates-forge':
    case 'b-candidates':
      return 'pavilion-workshop'
    case 'b-wiki-library':
    case 'b-models':
    case 'b-project-hub':
      return 'pavilion-tower'
    case 'b-records':
    case 'b-reviews':
    case 'b-wiki-sources':
    case 'b-credentials':
      return 'pavilion-hall'
    default:
      return (['pavilion-hall', 'pavilion-workshop', 'pavilion-tower', 'pavilion-stele'] as SpriteKey[])[idx % 4]
  }
}

export class ScrollWorldEngine {
  private container: HTMLElement
  private canvas: HTMLCanvasElement
  private ctx: CanvasRenderingContext2D
  private callbacks: ScrollEngineCallbacks

  private images = new Map<string, HTMLImageElement>()
  private mode: 'overworld' | 'continent' = 'overworld'
  private overworldBackdrop: BackdropKey = 'backdrop-honghuang'
  private prevBackdrop: BackdropKey | null = null
  private backdropFade = 0
  private continentBackdrop: BackdropKey = 'backdrop-continent'
  private nodes: ScrollNode[] = []
  private links: ScrollLink[] = []
  private traceCounts: Record<string, number> = {}
  private recentVisitors: Record<string, string> = {}
  private nodeRealmTags: Record<string, string> = {}

  private width = 1280
  private height = 760
  private dpr = 1

  // Spatial camera & smooth interpolation
  private camX = 0
  private camY = 0
  private targetCamX = 0
  private targetCamY = 0
  private zoom = 1
  private targetZoom = 1
  private mouseNX = 0
  private mouseNY = 0
  private smoothMouseX = 0
  private smoothMouseY = 0

  // Dual-state: 0 = 青绿山水, 1 = 星宿经脉
  private astralTarget = 0
  private astralMix = 0

  // Scene transition fade
  private sceneFade = 0

  private hoveredId: string | null = null
  private dragging = false
  private pointerDown = { x: 0, y: 0 }
  private lastDrag = { x: 0, y: 0 }

  private rafId = 0
  private lastTs = 0
  private elapsed = 0
  private paused = false
  private disposed = false
  private needsRender = true
  private reducedMotion = false
  private motionMedia: MediaQueryList | null = null
  private idleWarmupTimer: number | null = null
  private resizeObserver: ResizeObserver

  private stars = Array.from({ length: 150 }, (_, i) => ({
    x: ((Math.sin(i * 127.1) * 43758.5453) % 1 + 1) % 1,
    y: ((Math.sin(i * 311.7) * 19583.2137) % 1 + 1) % 1,
    r: 0.7 + (i % 4) * 0.45,
    phase: i * 0.73,
  }))

  private cranes = [
    { yFrac: 0.21, speed: 0.022, offset: 0.08, scale: 1.0, wingPhase: 0 },
    { yFrac: 0.25, speed: 0.020, offset: 0.12, scale: 0.82, wingPhase: 1.3 },
    { yFrac: 0.34, speed: 0.015, offset: 0.62, scale: 0.72, wingPhase: 2.6 },
  ]

  constructor(container: HTMLElement, callbacks: ScrollEngineCallbacks) {
    this.container = container
    this.callbacks = callbacks

    this.canvas = document.createElement('canvas')
    this.canvas.style.display = 'block'
    this.canvas.style.width = '100%'
    this.canvas.style.height = '100%'
    this.canvas.style.cursor = 'grab'
    container.appendChild(this.canvas)
    this.ctx = this.canvas.getContext('2d')!

    this.motionMedia = window.matchMedia?.('(prefers-reduced-motion: reduce)') || null
    this.reducedMotion = Boolean(this.motionMedia?.matches)
    this.motionMedia?.addEventListener('change', this.onMotionChange)

    this.preloadInitialAssets()
    this.resize()

    this.canvas.addEventListener('pointerdown', this.onPointerDown)
    window.addEventListener('pointermove', this.onPointerMove)
    window.addEventListener('pointerup', this.onPointerUp)
    this.canvas.addEventListener('wheel', this.onWheel, { passive: false })
    document.addEventListener('visibilitychange', this.onVisibility)

    this.resizeObserver = new ResizeObserver(() => this.resize())
    this.resizeObserver.observe(container)

    this.lastTs = performance.now()
    this.loop(this.lastTs)
  }

  private ensureImage(key: string): HTMLImageElement {
    const existing = this.images.get(key)
    if (existing) return existing
    const img = new Image()
    img.decoding = 'async'
    img.onload = () => { this.needsRender = true }
    img.src = `${ART_BASE}${key}.webp`
    this.images.set(key, img)
    return img
  }

  /** Tiered loading: immediately fetch only active overworld backdrop + 5 islands (~65% lighter first load). */
  private preloadInitialAssets() {
    this.ensureImage(this.overworldBackdrop)
    for (const key of ISLAND_KEYS) this.ensureImage(key)
    const warmRest = () => {
      if (this.disposed) return
      const alt = this.overworldBackdrop === 'backdrop-honghuang' ? 'backdrop-overworld' : 'backdrop-honghuang'
      this.ensureImage(alt)
      for (const k of CONTINENT_BACKDROPS) this.ensureImage(k)
      for (const k of PAVILION_KEYS) this.ensureImage(k)
    }
    const ric = (window as unknown as { requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number }).requestIdleCallback
    if (ric) ric(warmRest, { timeout: 2200 })
    else this.idleWarmupTimer = window.setTimeout(warmRest, 1200)
  }

  private onMotionChange = (e: MediaQueryListEvent) => {
    this.reducedMotion = e.matches
    this.needsRender = true
  }

  setAstralMode(astral: boolean) {
    this.astralTarget = astral ? 1 : 0
    if (this.reducedMotion) this.astralMix = this.astralTarget
    this.needsRender = true
  }

  setRealmScroll(realm: 'honghuang' | 'celadon') {
    const next: BackdropKey = realm === 'celadon' ? 'backdrop-overworld' : 'backdrop-honghuang'
    if (next === this.overworldBackdrop) return
    this.prevBackdrop = this.overworldBackdrop
    this.overworldBackdrop = next
    this.ensureImage(next)
    this.backdropFade = this.reducedMotion ? 0 : 1
    this.needsRender = true
  }

  resetCamera() {
    this.targetCamX = 0
    this.targetCamY = 0
    this.targetZoom = 1
    this.needsRender = true
  }

  setExternalHover(nodeId: string | null) {
    if (this.dragging) return
    const found = nodeId ? this.nodes.find(n => n.id === nodeId) || null : null
    const nextId = found?.id ?? null
    if (nextId !== this.hoveredId) {
      this.hoveredId = nextId
      this.needsRender = true
    }
    this.emitHoverInfo(found)
  }

  focusNode(nodeId: string, zoomLevel = 1.18) {
    const target = this.nodes.find(n => n.id === nodeId)
    if (!target) return
    this.targetCamX = Math.max(-420, Math.min(420, target.wx * 0.72))
    this.targetCamY = Math.max(-260, Math.min(260, target.wy * 0.72))
    this.targetZoom = Math.max(0.85, Math.min(1.5, zoomLevel))
    this.needsRender = true
  }

  mountOverworld(opts: {
    islands: IslandSpec[]
    astralMode: boolean
    realm?: 'honghuang' | 'celadon'
    highlightedIslandId?: string
    traceCounts?: Record<string, number>
    recentVisitors?: Record<string, string>
    onEnterIsland: (island: IslandSpec) => void
  }, keepCamera = false) {
    const switchingMode = this.mode !== 'overworld'
    this.mode = 'overworld'
    if (opts.realm) {
      const next: BackdropKey = opts.realm === 'celadon' ? 'backdrop-overworld' : 'backdrop-honghuang'
      if (next !== this.overworldBackdrop) {
        this.prevBackdrop = switchingMode ? null : this.overworldBackdrop
        this.overworldBackdrop = next
        this.backdropFade = this.reducedMotion || switchingMode ? 0 : 1
      }
    }
    this.ensureImage(this.overworldBackdrop)
    this.traceCounts = opts.traceCounts || {}
    this.recentVisitors = opts.recentVisitors || {}
    this.nodeRealmTags = {}
    this.astralTarget = opts.astralMode ? 1 : 0
    if (this.reducedMotion) this.astralMix = this.astralTarget
    if (!keepCamera) {
      this.targetCamX = 0
      this.targetCamY = 0
      this.targetZoom = 1
      if (switchingMode && !this.reducedMotion) {
        this.zoom = 0.86
        this.sceneFade = 1
      }
    }
    this.needsRender = true

    const nodes: ScrollNode[] = []
    const links: ScrollLink[] = []

    const projects = opts.islands.filter(i => i.kind === 'project')
    const pCount = projects.length

    opts.islands.forEach(spec => {
      let wx = 0
      let wy = 0
      let size = 210
      let depth = 1.0
      let spriteKey: SpriteKey = 'island-project'
      let accent = '#1e6b5c'

      if (spec.kind === 'personal') {
        wx = -18
        wy = pCount > 4 ? -12 : 12
        size = 248
        depth = 1.12
        spriteKey = 'island-personal'
        accent = '#15803d'
      } else if (spec.kind === 'wiki') {
        wx = -375
        wy = -60
        size = 228
        depth = 0.96
        spriteKey = 'island-wiki'
        accent = '#b45309'
      } else if (spec.kind === 'skills') {
        wx = 380
        wy = 12
        size = 218
        depth = 0.98
        spriteKey = 'island-skills'
        accent = '#be123c'
      } else if (spec.kind === 'system') {
        wx = 205
        wy = -132
        size = 196
        depth = 0.88
        spriteKey = 'island-system'
        accent = '#0f766e'
      } else {
        const idx = projects.indexOf(spec)
        if (pCount === 1) {
          wx = -230
          wy = 186
        } else if (pCount <= 4) {
          const spread = Math.min(720, (pCount - 1) * 235)
          wx = -spread / 2 + (idx / (pCount - 1)) * spread
          wy = 182 + (idx % 2 === 0 ? -12 : 16)
        } else {
          // Two balanced arched rows when there are 5+ projects so nothing overflows the Omnibar
          const firstRow = Math.ceil(pCount / 2)
          const row = idx < firstRow ? 0 : 1
          const rowCount = row === 0 ? firstRow : pCount - firstRow
          const col = row === 0 ? idx : idx - firstRow
          const spread = Math.min(820, Math.max(260, (rowCount - 1) * 205))
          wx = rowCount === 1 ? 0 : -spread / 2 + (col / (rowCount - 1)) * spread
          wy = row === 0 ? 148 + (col % 2 === 0 ? -10 : 10) : 258 + (col % 2 === 0 ? 8 : -8)
        }
        const prospBoost = (spec.prosperity ?? 1) * 10
        size = (pCount > 4 ? 148 : 178) + prospBoost
        depth = 1.04 + (idx % 2) * 0.08
        spriteKey = 'island-project'
        accent = '#0d9488'
      }

      const isHighlighted = opts.highlightedIslandId === spec.id
      this.nodeRealmTags[spec.id] = REALM_TAGS[spec.kind]
      nodes.push({
        id: spec.id,
        name: spec.name,
        subtitle: spec.subtitle,
        spriteKey,
        wx,
        wy,
        size,
        depth,
        accent: isHighlighted ? '#f59e0b' : accent,
        badgeCount: spec.badgeCount,
        status: spec.status,
        prosperity: spec.prosperity,
        highlighted: isHighlighted,
        onSelect: () => opts.onEnterIsland(spec),
      })

      if (spec.id !== 'personal') {
        const activity = this.traceCounts[spec.id] || 0
        links.push({
          fromId: 'personal',
          toId: spec.id,
          color: isHighlighted ? '#fde047' : activity > 0 ? '#f59e0b' : spec.kind === 'project' ? '#2dd4bf' : '#fbbf24',
          highlighted: isHighlighted,
          activity,
        })
        if (spec.kind === 'project' && (spec.knowledgeCount || 0) > 0) {
          links.push({
            fromId: spec.id,
            toId: 'wiki',
            color: '#fbbf24',
            astralOnly: true,
          })
        }
      }
    })

    this.nodes = nodes
    this.links = links
  }

  mountContinent(opts: {
    island: IslandSpec
    fallbackWorkspaceId: string
    astralMode: boolean
    onSelectBuilding: (b: ContinentBuildingSpec) => void
  }, keepCamera = false) {
    const switchingMode = this.mode !== 'continent'
    this.mode = 'continent'
    this.continentBackdrop = continentBackdropFor(opts.island.kind)
    this.ensureImage(this.continentBackdrop)
    for (const k of PAVILION_KEYS) this.ensureImage(k)
    this.nodeRealmTags = {}
    this.astralTarget = opts.astralMode ? 1 : 0
    if (this.reducedMotion) this.astralMix = this.astralTarget
    if (!keepCamera) {
      this.targetCamX = 0
      this.targetCamY = 0
      this.targetZoom = 1
      if (switchingMode && !this.reducedMotion) {
        this.zoom = 1.16
        this.sceneFade = 1
      }
    }
    this.needsRender = true

    const buildings = buildContinentBuildings(opts.island, opts.fallbackWorkspaceId)
    const uvMap: Record<IslandSpec['kind'], [number, number][]> = {
      wiki: [
        [0.295, 0.34], [0.708, 0.34], [0.238, 0.725], [0.762, 0.725],
        [0.39, 0.80], [0.61, 0.80], [0.46, 0.25], [0.56, 0.25],
      ],
      personal: [
        [0.285, 0.36], [0.715, 0.36], [0.262, 0.73], [0.738, 0.73],
        [0.40, 0.80], [0.60, 0.80], [0.46, 0.24], [0.55, 0.24],
      ],
      skills: [
        [0.298, 0.36], [0.695, 0.36], [0.278, 0.705], [0.712, 0.705],
        [0.40, 0.80], [0.60, 0.80], [0.46, 0.24], [0.55, 0.24],
      ],
      system: [
        [0.252, 0.255], [0.748, 0.255], [0.212, 0.745], [0.788, 0.745],
        [0.40, 0.80], [0.60, 0.80], [0.46, 0.22], [0.56, 0.22],
      ],
      project: [
        [0.225, 0.42], [0.728, 0.345], [0.242, 0.66], [0.738, 0.645],
        [0.38, 0.79], [0.62, 0.79], [0.46, 0.24], [0.56, 0.24],
        [0.14, 0.48], [0.86, 0.48], [0.50, 0.82],
      ],
    }
    const uvSlots = uvMap[opts.island.kind] || uvMap.project

    const nodes: ScrollNode[] = []
    const links: ScrollLink[] = []

    buildings.forEach((b, idx) => {
      const uv = uvSlots[idx % uvSlots.length]
      const spriteKey = resolveBuildingSprite(b, idx)
      const isLandmark = spriteKey === 'pavilion-tower' || spriteKey === 'pavilion-stele' || spriteKey === 'pavilion-observatory'
      nodes.push({
        id: b.id,
        name: b.name,
        subtitle: b.subtitle,
        spriteKey,
        wx: (uv[0] - 0.5) * 1120,
        wy: (uv[1] - 0.5) * 700,
        uv,
        size: (idx === 0 ? 188 : isLandmark ? 162 : 154) * (b.scale ? Math.min(1.12, Math.max(0.9, b.scale)) : 1),
        depth: 0.72,
        accent: b.accent || '#b45309',
        onSelect: () => opts.onSelectBuilding(b),
      })

      if (idx > 0) {
        links.push({
          fromId: buildings[0].id,
          toId: b.id,
          color: b.accent || '#fbbf24',
        })
        if (idx > 1) {
          links.push({
            fromId: buildings[idx - 1].id,
            toId: b.id,
            color: '#2dd4bf',
            astralOnly: true,
          })
        }
      }
    })

    this.nodes = nodes
    this.links = links
  }

  private resize() {
    if (this.disposed) return
    this.dpr = Math.min(window.devicePixelRatio || 1, 2)
    this.width = Math.max(1, this.container.clientWidth)
    this.height = Math.max(1, this.container.clientHeight)
    this.canvas.width = Math.floor(this.width * this.dpr)
    this.canvas.height = Math.floor(this.height * this.dpr)
    this.ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0)
  }

  private onVisibility = () => {
    this.paused = document.hidden
    if (!this.paused) this.lastTs = performance.now()
  }

  private getBackdropRect(): { ox: number; oy: number; dw: number; dh: number } {
    const bleed = 1.08 * (0.94 + this.zoom * 0.06)
    const imgAspect = 16 / 9
    const viewAspect = this.width / Math.max(1, this.height)
    let dw = this.width * bleed
    let dh = this.height * bleed
    if (viewAspect > imgAspect) dh = dw / imgAspect
    else dw = dh * imgAspect

    const parallaxScale = this.mode === 'overworld' ? 0.22 : 0.72
    const ox = (this.width - dw) * 0.5 - this.camX * parallaxScale + this.smoothMouseX * 10
    const oy = (this.height - dh) * 0.5 - this.camY * parallaxScale + this.smoothMouseY * 7
    return { ox, oy, dw, dh }
  }

  private nodeScreenPos(n: ScrollNode, bobY = 0): { x: number; y: number; scale: number } {
    if (this.mode === 'continent' && n.uv) {
      const rect = this.getBackdropRect()
      const scale = Math.max(0.58, Math.min(1.42, rect.dw / 1380))
      return {
        x: rect.ox + n.uv[0] * rect.dw,
        y: rect.oy + n.uv[1] * rect.dh,
        scale,
      }
    }
    return this.worldToScreen(n.wx, n.wy, n.depth, bobY)
  }

  private worldToScreen(wx: number, wy: number, depth = 1, bobY = 0): { x: number; y: number; scale: number } {
    const baseScale = Math.min(this.width / 1120, this.height / 700)
    const s = Math.max(0.58, Math.min(1.38, baseScale)) * this.zoom
    const parallaxX = this.smoothMouseX * 18 * depth
    const parallaxY = this.smoothMouseY * 12 * depth
    return {
      x: this.width * 0.5 + (wx - this.camX) * s + parallaxX,
      y: this.height * 0.5 + (wy - this.camY) * s + parallaxY + bobY * s,
      scale: s,
    }
  }

  private pickNode(clientX: number, clientY: number): ScrollNode | null {
    const rect = this.canvas.getBoundingClientRect()
    const mx = clientX - rect.left
    const my = clientY - rect.top
    const sorted = [...this.nodes].sort((a, b) => b.wy - a.wy)
    for (const n of sorted) {
      const bob = this.mode === 'overworld' ? Math.sin(this.elapsed * 1.15 + n.wx * 0.02) * 7 : 0
      const p = this.nodeScreenPos(n, bob)
      const r = n.size * p.scale * 0.43
      if (Math.hypot(mx - p.x, my - p.y) <= r) return n
    }
    return null
  }

  private emitHoverInfo(node: ScrollNode | null) {
    if (!node) {
      this.callbacks.onHover(null)
      return
    }
    const bob = this.mode === 'overworld' ? Math.sin(this.elapsed * 1.15 + node.wx * 0.02) * 7 : 0
    const p = this.nodeScreenPos(node, bob)
    const clampedX = Math.max(146, Math.min(Math.max(146, this.width - 146), p.x))
    const belowY = p.y + node.size * p.scale * 0.42
    const clampedY = belowY > this.height - 138 ? Math.max(72, p.y - node.size * p.scale * 0.52 - 76) : belowY
    this.callbacks.onHover({
      id: node.id,
      name: node.name,
      subtitle: node.subtitle,
      realmTag: this.nodeRealmTags[node.id],
      x: clampedX,
      y: clampedY,
      accent: node.accent,
      badgeCount: node.badgeCount,
      traceCount: this.traceCounts[node.id] || 0,
      recentVisitor: this.recentVisitors[node.id] || undefined,
      status: node.status,
    })
  }

  private onPointerDown = (e: PointerEvent) => {
    this.dragging = true
    this.pointerDown = { x: e.clientX, y: e.clientY }
    this.lastDrag = { x: e.clientX, y: e.clientY }
    this.canvas.style.cursor = 'grabbing'
  }

  private onPointerMove = (e: PointerEvent) => {
    const rect = this.canvas.getBoundingClientRect()
    this.mouseNX = ((e.clientX - rect.left) / Math.max(1, rect.width)) * 2 - 1
    this.mouseNY = ((e.clientY - rect.top) / Math.max(1, rect.height)) * 2 - 1

    if (this.dragging) {
      const dx = e.clientX - this.lastDrag.x
      const dy = e.clientY - this.lastDrag.y
      this.lastDrag = { x: e.clientX, y: e.clientY }
      const s = Math.max(0.6, Math.min(1.35, Math.min(this.width / 1120, this.height / 700))) * this.zoom
      this.targetCamX = Math.max(-420, Math.min(420, this.targetCamX - dx / s))
      this.targetCamY = Math.max(-260, Math.min(260, this.targetCamY - dy / s))
      if (this.hoveredId) {
        this.hoveredId = null
        this.callbacks.onHover(null)
      }
      return
    }

    if (e.target !== this.canvas) return
    const hit = this.pickNode(e.clientX, e.clientY)
    const nextId = hit?.id ?? null
    if (nextId !== this.hoveredId) {
      this.hoveredId = nextId
      this.canvas.style.cursor = nextId ? 'pointer' : 'grab'
      this.emitHoverInfo(hit)
    }
  }

  private onPointerUp = (e: PointerEvent) => {
    if (!this.dragging) return
    this.dragging = false
    const dist = Math.hypot(e.clientX - this.pointerDown.x, e.clientY - this.pointerDown.y)
    if (dist < 6 && e.target === this.canvas) {
      const hit = this.pickNode(e.clientX, e.clientY)
      if (hit) hit.onSelect()
      else this.callbacks.onBackgroundClick()
    }
    this.canvas.style.cursor = this.hoveredId ? 'pointer' : 'grab'
  }

  private onWheel = (e: WheelEvent) => {
    e.preventDefault()
    const factor = e.deltaY > 0 ? 0.92 : 1.09
    this.targetZoom = Math.max(0.68, Math.min(1.85, this.targetZoom * factor))
  }

  private drawBackdrop() {
    const ctx = this.ctx
    const key = this.mode === 'overworld' ? this.overworldBackdrop : this.continentBackdrop
    const img = this.ensureImage(key)
    const prevImg = this.mode === 'overworld' && this.prevBackdrop && this.backdropFade > 0.01
      ? this.ensureImage(this.prevBackdrop)
      : null

    ctx.fillStyle = this.astralMix > 0.5 ? '#060c17' : '#e6dcc5'
    ctx.fillRect(0, 0, this.width, this.height)

    const { ox, oy, dw, dh } = this.getBackdropRect()
    const baseAlpha = 1 - this.astralMix * 0.84

    if (prevImg && prevImg.complete && prevImg.naturalWidth > 0) {
      ctx.save()
      ctx.globalAlpha = baseAlpha
      ctx.drawImage(prevImg, ox, oy, dw, dh)
      ctx.restore()
    }

    if (img && img.complete && img.naturalWidth > 0) {
      ctx.save()
      ctx.globalAlpha = baseAlpha * (prevImg ? 1 - this.backdropFade : 1)
      ctx.drawImage(img, ox, oy, dw, dh)
      ctx.restore()
    }

    if (this.astralMix > 0.01) {
      ctx.save()
      const nightGrad = ctx.createRadialGradient(
        this.width * 0.5, this.height * 0.5, 40,
        this.width * 0.5, this.height * 0.5, Math.max(this.width, this.height) * 0.75
      )
      nightGrad.addColorStop(0, `rgba(11, 27, 43, ${this.astralMix * 0.84})`)
      nightGrad.addColorStop(1, `rgba(4, 9, 18, ${this.astralMix * 0.94})`)
      ctx.fillStyle = nightGrad
      ctx.fillRect(0, 0, this.width, this.height)

      for (const st of this.stars) {
        const twinkle = 0.45 + 0.55 * Math.sin(this.elapsed * 2.1 + st.phase)
        ctx.fillStyle = `rgba(253, 230, 138, ${this.astralMix * twinkle * 0.85})`
        ctx.beginPath()
        ctx.arc(st.x * this.width, st.y * this.height, st.r, 0, Math.PI * 2)
        ctx.fill()
      }

      const center = this.worldToScreen(0, 10, 0.5)
      const R = Math.min(this.width, this.height) * 0.42 * Math.sqrt(this.zoom)
      ctx.translate(center.x, center.y)
      ctx.rotate(this.elapsed * 0.025)
      ctx.globalAlpha = this.astralMix * 0.78

      for (const mult of [0.46, 0.78, 1.0, 1.07]) {
        ctx.beginPath()
        ctx.arc(0, 0, R * mult, 0, Math.PI * 2)
        ctx.strokeStyle = mult === 1.0 ? 'rgba(251, 191, 36, 0.55)' : 'rgba(45, 212, 191, 0.26)'
        ctx.lineWidth = mult === 1.0 ? 1.4 : 0.9
        ctx.stroke()
      }

      ctx.font = '500 11px "STKaiti", "KaiTi", "PingFang SC", serif'
      ctx.textAlign = 'center'
      ctx.textBaseline = 'middle'
      for (let i = 0; i < 28; i++) {
        const ang = (i / 28) * Math.PI * 2
        const cos = Math.cos(ang)
        const sin = Math.sin(ang)
        ctx.beginPath()
        ctx.moveTo(cos * R * 0.96, sin * R * 0.96)
        ctx.lineTo(cos * R * 1.0, sin * R * 1.0)
        ctx.strokeStyle = i % 7 === 0 ? '#fde047' : 'rgba(94, 234, 212, 0.5)'
        ctx.stroke()

        ctx.save()
        ctx.translate(cos * R * 1.035, sin * R * 1.035)
        ctx.rotate(ang + Math.PI / 2)
        ctx.fillStyle = i % 7 === 0 ? '#fde68a' : 'rgba(153, 246, 228, 0.75)'
        ctx.fillText(MANSIONS_28[i], 0, 0)
        ctx.restore()
      }
      ctx.restore()
    }
  }

  private drawDriftingMist() {
    if (this.astralMix > 0.85) return
    const ctx = this.ctx
    const alpha = (1 - this.astralMix) * (this.mode === 'overworld' ? 0.22 : 0.12)
    ctx.save()
    for (let i = 0; i < 5; i++) {
      const mx = ((i * 340 + this.elapsed * (11 + i * 3)) % (this.width + 520)) - 260
      const my = this.height * (0.24 + i * 0.15) + this.smoothMouseY * (6 + i * 2)
      const grad = ctx.createRadialGradient(mx, my, 10, mx, my, 210)
      grad.addColorStop(0, `rgba(250, 244, 228, ${alpha})`)
      grad.addColorStop(1, 'rgba(250, 244, 228, 0)')
      ctx.fillStyle = grad
      ctx.beginPath()
      ctx.ellipse(mx, my, 210, 58, 0, 0, Math.PI * 2)
      ctx.fill()
    }
    // Delicate ink-outlined white cranes gliding through primordial clouds
    if (this.mode === 'overworld') {
      const craneAlpha = (1 - this.astralMix) * 0.72
      for (const c of this.cranes) {
        const u = (this.elapsed * c.speed + c.offset) % 1.24
        const cx = -120 + u * (this.width + 200)
        const cy = this.height * c.yFrac + Math.sin(this.elapsed * 1.2 + c.wingPhase) * 9 + this.smoothMouseY * 5
        const flap = Math.sin(this.elapsed * 3.6 + c.wingPhase) * 5.5 * c.scale
        const s = c.scale
        ctx.save()
        ctx.translate(cx, cy)
        ctx.globalAlpha = craneAlpha
        ctx.strokeStyle = '#334640'
        ctx.lineWidth = 1.4 * s
        ctx.lineCap = 'round'
        ctx.beginPath()
        ctx.moveTo(-12 * s, -flap)
        ctx.quadraticCurveTo(-4 * s, -4 * s, 0, 0)
        ctx.quadraticCurveTo(5 * s, -5 * s, 11 * s, -flap * 0.85)
        ctx.stroke()
        // Tiny warm crimson crown accent
        ctx.fillStyle = '#9e2a25'
        ctx.beginPath()
        ctx.arc(2.5 * s, -0.5 * s, 1.1 * s, 0, Math.PI * 2)
        ctx.fill()
        ctx.restore()
      }
    }
    ctx.restore()
  }

  private drawMeridianLinks(posMap: Map<string, { x: number; y: number; scale: number }>) {
    const ctx = this.ctx
    this.links.forEach((link, idx) => {
      if (link.astralOnly && this.astralMix < 0.08) return
      const p1 = posMap.get(link.fromId)
      const p2 = posMap.get(link.toId)
      if (!p1 || !p2) return

      const mx = (p1.x + p2.x) * 0.5
      const my = (p1.y + p2.y) * 0.5 - (36 + (idx % 3) * 14) * p1.scale
      const activity = link.activity || 0
      const baseAlpha = link.astralOnly
        ? this.astralMix * 0.72
        : link.highlighted
          ? 0.92
          : Math.min(0.88, 0.26 + this.astralMix * 0.58 + (activity > 0 ? 0.22 : 0))

      ctx.save()
      ctx.beginPath()
      ctx.moveTo(p1.x, p1.y)
      ctx.quadraticCurveTo(mx, my, p2.x, p2.y)
      ctx.strokeStyle = link.color
      ctx.globalAlpha = baseAlpha
      ctx.lineWidth = link.highlighted ? 2.8 : 1.3 + this.astralMix * 1.1 + Math.min(1.4, activity * 0.3)
      if (!link.highlighted && activity === 0 && this.astralMix < 0.3) ctx.setLineDash([5, 5])
      ctx.shadowColor = link.color
      ctx.shadowBlur = this.astralMix * 14 + (link.highlighted || activity > 0 ? 12 : 0)
      ctx.stroke()
      ctx.setLineDash([])

      const speed = link.highlighted ? 0.32 : activity > 0 ? Math.min(0.42, 0.2 + activity * 0.04) : 0.14 + (idx % 3) * 0.04
      const orbCount = activity >= 3 ? 2 : 1
      for (let o = 0; o < orbCount; o++) {
        const u = (this.elapsed * speed + idx * 0.23 + o * 0.5) % 1
        const iu = 1 - u
        const px = iu * iu * p1.x + 2 * iu * u * mx + u * u * p2.x
        const py = iu * iu * p1.y + 2 * iu * u * my + u * u * p2.y

        ctx.globalAlpha = link.astralOnly ? this.astralMix : 0.85 + this.astralMix * 0.15
        ctx.beginPath()
        ctx.arc(px, py, link.highlighted ? 5 : 3.2 + (activity > 0 ? 1 : 0) + this.astralMix * 1.2, 0, Math.PI * 2)
        ctx.fillStyle = link.color
        ctx.shadowColor = link.color
        ctx.shadowBlur = 14
        ctx.fill()

        ctx.beginPath()
        ctx.arc(px, py, 1.6, 0, Math.PI * 2)
        ctx.fillStyle = '#fffbeb'
        ctx.fill()
      }
      ctx.restore()
    })
  }

  private drawNodesAndCollectLabels(posMap: Map<string, { x: number; y: number; scale: number }>): ProjectedLabel[] {
    const ctx = this.ctx
    const sorted = [...this.nodes].sort((a, b) => a.wy - b.wy)
    const labels: ProjectedLabel[] = []

    for (const n of sorted) {
      const p = posMap.get(n.id)!
      const isHovered = this.hoveredId === n.id
      const hoverScale = isHovered ? 1.06 : 1.0
      const drawSize = n.size * p.scale * hoverScale
      const img = this.images.get(n.spriteKey)

      ctx.save()

      const auraRadius = drawSize * 0.46
      const aura = ctx.createRadialGradient(p.x, p.y + drawSize * 0.08, 4, p.x, p.y + drawSize * 0.08, auraRadius)
      if (this.astralMix > 0.35 || n.highlighted) {
        aura.addColorStop(0, n.highlighted ? 'rgba(251, 191, 36, 0.45)' : 'rgba(45, 212, 191, 0.32)')
        aura.addColorStop(1, 'rgba(45, 212, 191, 0)')
      } else {
        aura.addColorStop(0, isHovered ? 'rgba(217, 119, 6, 0.24)' : 'rgba(38, 62, 54, 0.16)')
        aura.addColorStop(1, 'rgba(38, 62, 54, 0)')
      }
      ctx.fillStyle = aura
      ctx.beginPath()
      ctx.ellipse(p.x, p.y + drawSize * 0.1, auraRadius, auraRadius * 0.55, 0, 0, Math.PI * 2)
      ctx.fill()

      if (n.status === 'running') {
        ctx.save()
        ctx.translate(p.x, p.y)
        ctx.scale(1, 0.52)
        ctx.rotate(this.elapsed * 1.3)
        ctx.beginPath()
        ctx.arc(0, 0, drawSize * 0.48, 0, Math.PI * 1.65)
        ctx.strokeStyle = '#fbbf24'
        ctx.lineWidth = 2.4
        ctx.shadowColor = '#f59e0b'
        ctx.shadowBlur = 12
        ctx.stroke()
        ctx.restore()
      }

      if (img && img.complete && img.naturalWidth > 0) {
        const aspect = img.naturalWidth / img.naturalHeight
        const dw = aspect >= 1 ? drawSize : drawSize * aspect
        const dh = aspect >= 1 ? drawSize / aspect : drawSize
        ctx.globalAlpha = 1 - this.astralMix * 0.44
        if (isHovered || n.highlighted) {
          ctx.shadowColor = n.highlighted ? '#fbbf24' : 'rgba(251, 191, 36, 0.45)'
          ctx.shadowBlur = 18
        }
        ctx.drawImage(img, p.x - dw * 0.5, p.y - dh * 0.5, dw, dh)
      }

      if (this.astralMix > 0.04) {
        ctx.globalAlpha = this.astralMix
        const starR = (n.id === 'personal' ? 9 : 6.5) * p.scale
        ctx.beginPath()
        ctx.arc(p.x, p.y - drawSize * 0.04, starR * 2.1, 0, Math.PI * 2)
        ctx.strokeStyle = 'rgba(45, 212, 191, 0.65)'
        ctx.lineWidth = 1.2
        ctx.stroke()

        ctx.beginPath()
        ctx.arc(p.x, p.y - drawSize * 0.04, starR, 0, Math.PI * 2)
        ctx.fillStyle = '#fde047'
        ctx.shadowColor = '#fbbf24'
        ctx.shadowBlur = 20
        ctx.fill()

        ctx.beginPath()
        ctx.arc(p.x, p.y - drawSize * 0.04, starR * 0.45, 0, Math.PI * 2)
        ctx.fillStyle = '#ffffff'
        ctx.fill()
      }

      ctx.restore()

      const estHalfW = Math.min(138, 26 + n.name.length * 7.2)
      const minX = Math.min(this.width * 0.5, estHalfW + 12)
      const maxX = Math.max(this.width * 0.5, this.width - estHalfW - 12)
      const minY = 96
      const maxY = Math.max(minY, this.height - (this.mode === 'overworld' ? 84 : 20))
      labels.push({
        id: n.id,
        name: n.name,
        subtitle: n.subtitle,
        x: Math.max(minX, Math.min(maxX, p.x)),
        y: Math.max(minY, Math.min(maxY, p.y - drawSize * 0.45)),
        visible: p.x > -80 && p.x < this.width + 80 && p.y > -80 && p.y < this.height + 80,
        accent: n.accent,
        labelTheme: this.astralMix > 0.5 ? 'dark' : 'light',
        badgeCount: n.badgeCount,
        status: n.status,
        hovered: isHovered,
      })
    }

    return labels
  }

  private loop = (ts: number) => {
    if (this.disposed) return
    this.rafId = requestAnimationFrame(this.loop)
    if (this.paused) return

    const dt = Math.min(0.05, Math.max(0.001, (ts - this.lastTs) / 1000))
    this.lastTs = ts

    const k = this.reducedMotion ? 1 : Math.min(1, dt * 8.5)
    const camMoved =
      Math.abs(this.targetCamX - this.camX) > 0.1 ||
      Math.abs(this.targetCamY - this.camY) > 0.1 ||
      Math.abs(this.targetZoom - this.zoom) > 0.001 ||
      Math.abs(this.astralTarget - this.astralMix) > 0.005 ||
      this.backdropFade > 0.01 ||
      this.sceneFade > 0.01

    if (this.reducedMotion && !this.needsRender && !camMoved) return
    this.needsRender = false

    if (!this.reducedMotion) this.elapsed += dt
    this.camX += (this.targetCamX - this.camX) * k
    this.camY += (this.targetCamY - this.camY) * k
    this.zoom += (this.targetZoom - this.zoom) * k
    this.smoothMouseX += (this.mouseNX - this.smoothMouseX) * (this.reducedMotion ? 1 : Math.min(1, dt * 5))
    this.smoothMouseY += (this.mouseNY - this.smoothMouseY) * (this.reducedMotion ? 1 : Math.min(1, dt * 5))
    this.astralMix += (this.astralTarget - this.astralMix) * (this.reducedMotion ? 1 : Math.min(1, dt * 6.5))
    if (this.backdropFade > 0.008) this.backdropFade = Math.max(0, this.backdropFade - dt * 2.1)
    else { this.backdropFade = 0; this.prevBackdrop = null }
    if (this.sceneFade > 0.005) this.sceneFade *= Math.pow(0.04, dt)
    else this.sceneFade = 0

    const posMap = new Map<string, { x: number; y: number; scale: number }>()
    for (const n of this.nodes) {
      const bob = this.mode === 'overworld' && !this.reducedMotion ? Math.sin(this.elapsed * 1.15 + n.wx * 0.02) * 7 : 0
      posMap.set(n.id, this.nodeScreenPos(n, bob))
    }

    this.drawBackdrop()
    if (this.astralMix > 0.45) {
      const labels = this.drawNodesAndCollectLabels(posMap)
      this.drawMeridianLinks(posMap)
      this.callbacks.onLabels(labels)
    } else {
      this.drawMeridianLinks(posMap)
      const labels = this.drawNodesAndCollectLabels(posMap)
      this.drawDriftingMist()
      this.callbacks.onLabels(labels)
    }

    if (this.sceneFade > 0.01) {
      this.ctx.fillStyle = this.astralMix > 0.5
        ? `rgba(6, 12, 23, ${this.sceneFade * 0.65})`
        : `rgba(238, 230, 210, ${this.sceneFade * 0.65})`
      this.ctx.fillRect(0, 0, this.width, this.height)
    }
  }

  dispose() {
    this.disposed = true
    cancelAnimationFrame(this.rafId)
    if (this.idleWarmupTimer !== null) clearTimeout(this.idleWarmupTimer)
    this.motionMedia?.removeEventListener('change', this.onMotionChange)
    this.resizeObserver.disconnect()
    this.canvas.removeEventListener('pointerdown', this.onPointerDown)
    window.removeEventListener('pointermove', this.onPointerMove)
    window.removeEventListener('pointerup', this.onPointerUp)
    this.canvas.removeEventListener('wheel', this.onWheel)
    document.removeEventListener('visibilitychange', this.onVisibility)
    this.canvas.remove()
  }
}
