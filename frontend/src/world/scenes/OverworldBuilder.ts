import * as THREE from 'three'
import {
  buildAstralStarCompass,
  buildCeladonFloatingIsland,
  buildCeladonHorizonMountains,
  buildDriftingClouds,
} from '../biomes/celadonAstral'
import type { IslandSpec, PickableAnchor } from '../biomes/types'
import { attachOptionalGlbModel } from '../engine/ModelLoader'
import type { WorldEngine } from '../engine/WorldEngine'

export interface OverworldOptions {
  islands: IslandSpec[]
  astralMode: boolean
  highlightedIslandId?: string
  onEnterIsland: (island: IslandSpec) => void
}

export function mountOverworldScene(engine: WorldEngine, opts: OverworldOptions, keepCamera = false) {
  engine.clearContent()

  const group = new THREE.Group()
  const anchors: PickableAnchor[] = []
  const islandMeshes: { group: THREE.Group; baseY: number; phase: number }[] = []
  const pulseOrbs: { mesh: THREE.Mesh; curve: THREE.QuadraticBezierCurve3; speed: number; offset: number }[] = []

  // 1. Distant Song-dynasty celadon horizon mountains + drifting clouds (surface mode)
  group.add(buildCeladonHorizonMountains(62))
  const { group: cloudGroup, clouds } = buildDriftingClouds()
  group.add(cloudGroup)

  // 2. Ancient 28-Mansion Astral Compass & Starfield (astral meridian X-Ray mode)
  group.add(buildAstralStarCompass(16.5))

  const personal = opts.islands.find(i => i.id === 'personal')
  const personalPos = personal ? new THREE.Vector3(...personal.position) : new THREE.Vector3(0, 0, 0)
  const wiki = opts.islands.find(i => i.id === 'wiki')
  const wikiPos = wiki ? new THREE.Vector3(...wiki.position) : personalPos

  opts.islands.forEach((spec, idx) => {
    const islandGroup = new THREE.Group()
    islandGroup.position.set(...spec.position)

    const modelSlot = new THREE.Group()
    modelSlot.add(buildCeladonFloatingIsland(spec, 2.3 + idx * 3.1))
    islandGroup.add(modelSlot)
    void attachOptionalGlbModel(`island:${spec.id}`, modelSlot, spec.radius * 2.2)

    group.add(islandGroup)
    islandMeshes.push({ group: islandGroup, baseY: spec.position[1], phase: idx * 0.85 })

    const isHighlighted = opts.highlightedIslandId === spec.id
    const accent = isHighlighted
      ? '#fde047'
      : spec.kind === 'personal'
        ? '#10b981'
        : spec.kind === 'wiki'
          ? '#d97706'
          : spec.kind === 'skills'
            ? '#e11d48'
            : '#0d9488'

    anchors.push({
      id: spec.id,
      name: spec.name,
      subtitle: spec.subtitle,
      accent,
      labelTheme: opts.astralMode ? 'dark' : 'light',
      badgeCount: spec.badgeCount,
      status: spec.status,
      object: islandGroup,
      labelOffsetY: spec.kind === 'wiki' ? 3.05 : 2.5,
      onSelect: () => opts.onEnterIsland(spec),
    })

    // Meridian filaments connecting islands (subtle silk threads in day, bright golden/teal meridians in Astral mode)
    if (spec.id !== 'personal') {
      const start = personalPos.clone().add(new THREE.Vector3(0, 0.45, 0))
      const end = new THREE.Vector3(...spec.position).add(new THREE.Vector3(0, 0.45, 0))
      const mid = start.clone().lerp(end, 0.5)
      mid.y += 2.3
      const curve = new THREE.QuadraticBezierCurve3(start, mid, end)

      const meridianColor = isHighlighted ? '#fde047' : spec.kind === 'project' ? '#2dd4bf' : '#fbbf24'
      const tube = new THREE.Mesh(
        new THREE.TubeGeometry(curve, 30, isHighlighted ? 0.055 : 0.026, 6, false),
        new THREE.MeshBasicMaterial({
          color: meridianColor,
          transparent: true,
          opacity: isHighlighted ? 0.92 : 0.46,
        })
      )
      group.add(tube)

      // Extra cross-meridian from prosperous project islands to Wiki Library
      if (spec.kind === 'project' && (spec.knowledgeCount || 0) > 0 && wiki) {
        const wEnd = wikiPos.clone().add(new THREE.Vector3(0, 0.5, 0))
        const wMid = end.clone().lerp(wEnd, 0.5)
        wMid.y += 3.1
        const wCurve = new THREE.QuadraticBezierCurve3(end, wMid, wEnd)
        const wLine = new THREE.Line(
          new THREE.BufferGeometry().setFromPoints(wCurve.getPoints(26)),
          new THREE.LineBasicMaterial({ color: '#fbbf24', transparent: true, opacity: 0.35 })
        )
        wLine.name = 'astral-meridian-layer'
        group.add(wLine)
      }

      // Spirit-firefly / Astral messenger orb
      const orb = new THREE.Mesh(
        new THREE.SphereGeometry(isHighlighted ? 0.22 : 0.14, 10, 10),
        new THREE.MeshStandardMaterial({
          color: '#fffbeb',
          emissive: meridianColor,
          emissiveIntensity: 2.4,
        })
      )
      group.add(orb)
      pulseOrbs.push({
        mesh: orb,
        curve,
        speed: isHighlighted ? 0.28 : 0.12 + (idx % 3) * 0.035,
        offset: idx * 0.23,
      })
    }
  })

  engine.addContent(group)
  engine.registerAnchors(anchors)
  engine.setAstralMode(opts.astralMode)
  if (!keepCamera) {
    engine.flyTo([0, 15.2, 22.8], [0, 0.2, 0.5], 0.7)
  }

  engine.onTick((dt, elapsed) => {
    for (const c of clouds) {
      const a = c.angle + elapsed * c.speed
      c.sprite.position.set(Math.cos(a) * c.dist, c.y, Math.sin(a) * c.dist)
    }
    group.traverse(obj => {
      if (obj.name === 'animated-astral-compass') {
        obj.rotation.y += dt * 0.045
      }
    })
    for (const item of islandMeshes) {
      item.group.position.y = item.baseY + Math.sin(elapsed * 1.05 + item.phase) * 0.15
      item.group.traverse(child => {
        if (child.name === 'animated-crystal') child.rotation.y += dt * 1.3
        else if (child.name === 'animated-scan-ring') child.rotation.z += dt * 1.5
        else if (child.name === 'animated-water') {
          const mat = (child as THREE.Mesh).material as THREE.MeshPhysicalMaterial
          if (mat.normalMap) {
            mat.normalMap.offset.x += dt * 0.04
            mat.normalMap.offset.y += dt * 0.025
          }
        }
      })
    }
    for (const p of pulseOrbs) {
      const u = (elapsed * p.speed + p.offset) % 1
      p.curve.getPointAt(u, p.mesh.position)
    }
  })
}
