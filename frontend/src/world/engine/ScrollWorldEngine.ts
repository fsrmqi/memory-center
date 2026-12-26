import type { ContinentBuildingSpec, IslandSpec, ProjectedLabel } from '../biomes/types'
import { buildContinentBuildings } from '../data/worldLayout'

export interface ScrollNode {
  id: string
  name: string
  subtitle: string
  spriteKey:
    | 'island-personal'
    | 'island-wiki'
    | 'island-project'
    | 'island-skills'
    | 'island-system'
    | 'pavilion-tower'
    | 'pavilion-hall'
  wx: number
  wy: number
  size: number
  depth: number
  accent: string
  badgeCount?: number
  status?: string
  prosperity?: number
  highlighted?: boolean
  onSelect: () => void
}

export interface ScrollLink {
  fromId: string
  toId: string
  color: string
  highlighted?: boolean
  astralOnly?: boolean
}

export interface ScrollEngineCallbacks {
  onLabels(labels: ProjectedLabel[]): void
  onHover(id: string | null): void
  onBackgroundClick(): void
}

const ART_BASE = '/admin/world-art/'
const ASSET_KEYS = [
  'backdrop-overworld',
  'backdrop-continent',
  'island-personal',
  'island-wiki',
  'island-project',
  'island-skills',
  'island-system',
  'pavilion-tower',
  'pavilion-hall',
] as const

const MANSIONS_28 = [
  '角', '亢', '氐', '房', '心', '尾', '箕',
  '斗', '牛', '女', '虚', '危', '室', '壁',
  '奎', '娄', '胃', '昴', '毕', '觜', '参',
  '井', '鬼', '柳', '星', '张', '翼', '轸',
]

export class ScrollWorldEngine {
  private container: HTMLElement
  private canvas: HTMLCanvasElement
  private ctx: CanvasRenderingContext2D
  private callbacks: ScrollEngineCallbacks

  private images = new Map<string, HTMLImageElement>()
  private mode: 'overworld' | 'continent' = 'overworld'
  private nodes: ScrollNode[] = []
  private links: ScrollLink[] = []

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
  private resizeObserver: ResizeObserver

  private stars = Array.from({ length: 150 }, (_, i) => ({
    x: ((Math.sin(i * 127.1) * 43758.5453) % 1 + 1) % 1,
    y: ((Math.sin(i * 311.7) * 19583.2137) % 1 + 1) % 1,
    r: 0.7 + (i % 4) * 0.45,
    phase: i * 0.73,
  }))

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

    this.preloadAssets()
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

  private preloadAssets() {
    for (const key of ASSET_KEYS) {
      const img = new Image()
      img.decoding = 'async'
      img.src = `${ART_BASE}${key}.webp`
      this.images.set(key, img)
    }
  }

  setAstralMode(astral: boolean) {
    this.astralTarget = astral ? 1 : 0
  }

  resetCamera() {
    this.targetCamX = 0
    this.targetCamY = 0
    this.targetZoom = 1
  }

  mountOverworld(opts: {
    islands: IslandSpec[]
    astralMode: boolean
    highlightedIslandId?: string
    onEnterIsland: (island: IslandSpec) => void
  }, keepCamera = false) {
    const switchingMode = this.mode !== 'overworld'
    this.mode = 'overworld'
    this.astralTarget = opts.astralMode ? 1 : 0
    if (!keepCamera) {
      this.targetCamX = 0
      this.targetCamY = 0
      this.targetZoom = 1
      if (switchingMode) {
        this.zoom = 0.86
        this.sceneFade = 1
      }
    }

    const nodes: ScrollNode[] = []
    const links: ScrollLink[] = []

    const projects = opts.islands.filter(i => i.kind === 'project')
    const pCount = projects.length

    opts.islands.forEach(spec => {
      let wx = 0
      let wy = 0
      let size = 210
      let depth = 1.0
      let spriteKey: ScrollNode['spriteKey'] = 'island-project'
      let accent = '#1e6b5c'

      if (spec.kind === 'personal') {
        wx = -25
        wy = 12
        size = 252
        depth = 1.12
        spriteKey = 'island-personal'
        accent = '#15803d'
      } else if (spec.kind === 'wiki') {
        wx = -370
        wy = -55
        size = 232
        depth = 0.96
        spriteKey = 'island-wiki'
        accent = '#b45309'
      } else if (spec.kind === 'skills') {
        wx = 375
        wy = 22
        size = 220
        depth = 0.98
        spriteKey = 'island-skills'
        accent = '#be123c'
      } else if (spec.kind === 'system') {
        wx = 205
        wy = -132
        size = 198
        depth = 0.88
        spriteKey = 'island-system'
        accent = '#0f766e'
      } else {
        const idx = projects.indexOf(spec)
        const spread = Math.min(680, Math.max(280, (pCount - 1) * 250))
        wx = pCount === 1 ? -230 : -spread / 2 + (idx / (pCount - 1)) * spread
        const arcOffset = pCount === 1 ? 0 : (idx % 2 === 0 ? -12 : 18)
        wy = 186 + arcOffset
        const prospBoost = (spec.prosperity ?? 1) * 12
        size = 182 + prospBoost
        depth = 1.05 + (idx % 2) * 0.08
        spriteKey = 'island-project'
        accent = '#0d9488'
      }

      const isHighlighted = opts.highlightedIslandId === spec.id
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
        links.push({
          fromId: 'personal',
          toId: spec.id,
          color: isHighlighted ? '#fde047' : spec.kind === 'project' ? '#2dd4bf' : '#fbbf24',
          highlighted: isHighlighted,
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
    this.astralTarget = opts.astralMode ? 1 : 0
    if (!keepCamera) {
      this.targetCamX = 0
      this.targetCamY = 0
      this.targetZoom = 1
      if (switchingMode) {
        this.zoom = 1.16
        this.sceneFade = 1
      }
    }

    const buildings = buildContinentBuildings(opts.island, opts.fallbackWorkspaceId)
    // Natural stone courtyard terrace anchors aligned with `backdrop-continent.webp` (left & right banks of Rainbow Bridge)
    const terraceSlots: [number, number][] = [
      [-185, -88],  // Hub overlooking north-west stone terrace
      [215, -75],   // North-east grand terrace
      [-265, 58],   // West lower terrace
      [245, 72],    // East lower terrace
      [-115, 168],  // South-west riverbank
      [135, 168],   // South-east riverbank
      [-45, -185],  // Upper mountain courtyard
      [85, -175],   // Upper east courtyard
      [-355, -35],  // Outer west courtyard
      [355, -15],   // Outer east courtyard
      [0, 210],     // South pavilion
    ]

    const nodes: ScrollNode[] = []
    const links: ScrollLink[] = []

    buildings.forEach((b, idx) => {
      const slot = terraceSlots[idx % terraceSlots.length]
      const isTower = b.role === 'hub' || b.role === 'library' || b.role === 'tower' || b.role === 'beacon'
      nodes.push({
        id: b.id,
        name: b.name,
        subtitle: b.subtitle,
        spriteKey: isTower ? 'pavilion-tower' : 'pavilion-hall',
        wx: slot[0],
        wy: slot[1],
        size: (idx === 0 ? 186 : isTower ? 156 : 148) * (b.scale ? Math.min(1.12, Math.max(0.88, b.scale)) : 1),
        depth: 1.0 + (slot[1] / 600) * 0.15,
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
    // Sort front-to-back by screen Y
    const sorted = [...this.nodes].sort((a, b) => b.wy - a.wy)
    for (const n of sorted) {
      const bob = this.mode === 'overworld' ? Math.sin(this.elapsed * 1.15 + n.wx * 0.02) * 7 : 0
      const p = this.worldToScreen(n.wx, n.wy, n.depth, bob)
      const r = (n.size * p.scale) * 0.43
      if (Math.hypot(mx - p.x, my - p.y) <= r) return n
    }
    return null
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
      return
    }

    if (e.target !== this.canvas) return
    const hit = this.pickNode(e.clientX, e.clientY)
    const nextId = hit?.id ?? null
    if (nextId !== this.hoveredId) {
      this.hoveredId = nextId
      this.canvas.style.cursor = nextId ? 'pointer' : 'grab'
      this.callbacks.onHover(nextId)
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
    const key = this.mode === 'overworld' ? 'backdrop-overworld' : 'backdrop-continent'
    const img = this.images.get(key)

    // Base silk or ink fill
    ctx.fillStyle = this.astralMix > 0.5 ? '#060c17' : '#e6dcc5'
    ctx.fillRect(0, 0, this.width, this.height)

    if (img && img.complete && img.naturalWidth > 0) {
      const bleed = 1.12 * (0.94 + this.zoom * 0.06)
      const imgAspect = img.naturalWidth / img.naturalHeight
      const viewAspect = this.width / this.height
      let dw = this.width * bleed
      let dh = this.height * bleed
      if (viewAspect > imgAspect) dh = dw / imgAspect
      else dw = dh * imgAspect

      const parallaxScale = this.mode === 'overworld' ? 0.22 : 0.72
      const ox = (this.width - dw) * 0.5 - this.camX * parallaxScale + this.smoothMouseX * 10
      const oy = (this.height - dh) * 0.5 - this.camY * parallaxScale + this.smoothMouseY * 7

      ctx.save()
      ctx.globalAlpha = 1 - this.astralMix * 0.84
      ctx.drawImage(img, ox, oy, dw, dh)
      ctx.restore()
    }

    // Astral Night Sky + Twinkling Starfield + 28-Mansion Compass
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

      // Stars
      for (const st of this.stars) {
        const twinkle = 0.45 + 0.55 * Math.sin(this.elapsed * 2.1 + st.phase)
        ctx.fillStyle = `rgba(253, 230, 138, ${this.astralMix * twinkle * 0.85})`
        ctx.beginPath()
        ctx.arc(st.x * this.width, st.y * this.height, st.r, 0, Math.PI * 2)
        ctx.fill()
      }

      // Rotating 28-Mansion Ancient Chinese Astral Compass (二十八宿罗经星盘)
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
    const alpha = (1 - this.astralMix) * (this.mode === 'overworld' ? 0.24 : 0.14)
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
      const baseAlpha = link.astralOnly
        ? this.astralMix * 0.72
        : link.highlighted
          ? 0.92
          : 0.26 + this.astralMix * 0.58

      ctx.save()
      ctx.beginPath()
      ctx.moveTo(p1.x, p1.y)
      ctx.quadraticCurveTo(mx, my, p2.x, p2.y)
      ctx.strokeStyle = link.color
      ctx.globalAlpha = baseAlpha
      ctx.lineWidth = link.highlighted ? 2.8 : 1.3 + this.astralMix * 1.1
      if (!link.highlighted && this.astralMix < 0.3) {
        ctx.setLineDash([5, 5])
      }
      ctx.shadowColor = link.color
      ctx.shadowBlur = this.astralMix * 14 + (link.highlighted ? 12 : 0)
      ctx.stroke()
      ctx.setLineDash([])

      // Travelling spirit-firefly / astral comet messenger
      const speed = link.highlighted ? 0.32 : 0.14 + (idx % 3) * 0.04
      const u = (this.elapsed * speed + idx * 0.23) % 1
      const iu = 1 - u
      const px = iu * iu * p1.x + 2 * iu * u * mx + u * u * p2.x
      const py = iu * iu * p1.y + 2 * iu * u * my + u * u * p2.y

      ctx.globalAlpha = link.astralOnly ? this.astralMix : 0.85 + this.astralMix * 0.15
      ctx.beginPath()
      ctx.arc(px, py, link.highlighted ? 5 : 3.2 + this.astralMix * 1.2, 0, Math.PI * 2)
      ctx.fillStyle = link.color
      ctx.shadowColor = link.color
      ctx.shadowBlur = 14
      ctx.fill()

      ctx.beginPath()
      ctx.arc(px, py, 1.6, 0, Math.PI * 2)
      ctx.fillStyle = '#fffbeb'
      ctx.fill()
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

      // Soft warm shadow / jade aura beneath island or pavilion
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

      // Running index job -> spinning golden astral ring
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

      // Draw the fine-art cutout Song-dynasty gongbi sprite!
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

      // Astral Star-Mansion Core glowing inside the translucent pavilion/island in 星宿经脉 mode!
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

      labels.push({
        id: n.id,
        name: n.name,
        subtitle: n.subtitle,
        x: p.x,
        y: p.y - drawSize * 0.45,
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
    this.elapsed += dt

    // Smooth springs
    const k = Math.min(1, dt * 8.5)
    this.camX += (this.targetCamX - this.camX) * k
    this.camY += (this.targetCamY - this.camY) * k
    this.zoom += (this.targetZoom - this.zoom) * k
    this.smoothMouseX += (this.mouseNX - this.smoothMouseX) * Math.min(1, dt * 5)
    this.smoothMouseY += (this.mouseNY - this.smoothMouseY) * Math.min(1, dt * 5)
    this.astralMix += (this.astralTarget - this.astralMix) * Math.min(1, dt * 6.5)
    if (this.sceneFade > 0.005) this.sceneFade *= Math.pow(0.04, dt)
    else this.sceneFade = 0

    // Compute screen positions for all nodes
    const posMap = new Map<string, { x: number; y: number; scale: number }>()
    for (const n of this.nodes) {
      const bob = this.mode === 'overworld' ? Math.sin(this.elapsed * 1.15 + n.wx * 0.02) * 7 : 0
      posMap.set(n.id, this.worldToScreen(n.wx, n.wy, n.depth, bob))
    }

    this.drawBackdrop()
    if (this.astralMix > 0.45) {
      // In Astral mode, draw nodes first then bright meridian beams on top so X-Ray connections shine through!
      const labels = this.drawNodesAndCollectLabels(posMap)
      this.drawMeridianLinks(posMap)
      this.callbacks.onLabels(labels)
    } else {
      this.drawMeridianLinks(posMap)
      const labels = this.drawNodesAndCollectLabels(posMap)
      this.drawDriftingMist()
      this.callbacks.onLabels(labels)
    }

    // Gentle silk cloud veil fade during Overworld <-> Continent transitions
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
    this.resizeObserver.disconnect()
    this.canvas.removeEventListener('pointerdown', this.onPointerDown)
    window.removeEventListener('pointermove', this.onPointerMove)
    window.removeEventListener('pointerup', this.onPointerUp)
    this.canvas.removeEventListener('wheel', this.onWheel)
    document.removeEventListener('visibilitychange', this.onVisibility)
    this.canvas.remove()
  }
}
