import * as THREE from 'three'
import {
  buildAstralStarCompass,
  buildCeladonBuilding,
  buildCeladonContinentTerrain,
  buildCeladonHorizonMountains,
} from '../biomes/celadonAstral'
import type { ContinentBuildingSpec, IslandSpec, PickableAnchor } from '../biomes/types'
import { buildContinentBuildings } from '../data/worldLayout'
import { attachOptionalGlbModel } from '../engine/ModelLoader'
import type { WorldEngine } from '../engine/WorldEngine'

export interface ContinentOptions {
  island: IslandSpec
  fallbackWorkspaceId: string
  astralMode: boolean
  onSelectBuilding: (building: ContinentBuildingSpec) => void
}

export function mountContinentScene(engine: WorldEngine, opts: ContinentOptions, keepCamera = false) {
  engine.clearContent()

  const group = new THREE.Group()
  group.add(buildCeladonHorizonMountains(60))
  group.add(buildAstralStarCompass(13.5))
  group.add(buildCeladonContinentTerrain(opts.island))

  const buildings = buildContinentBuildings(opts.island, opts.fallbackWorkspaceId)
  const anchors: PickableAnchor[] = []
  const pulseOrbs: { mesh: THREE.Mesh; curve: THREE.QuadraticBezierCurve3; speed: number; offset: number }[] = []

  const hubPos = buildings[0] ? new THREE.Vector3(...buildings[0].position) : new THREE.Vector3(0, 0, 0)

  buildings.forEach((b, idx) => {
    const holder = new THREE.Group()
    holder.position.set(...b.position)

    const modelSlot = new THREE.Group()
    modelSlot.add(buildCeladonBuilding(b))
    holder.add(modelSlot)
    void attachOptionalGlbModel(`building:${b.id}`, modelSlot, 2.8 * (b.scale ?? 1))

    group.add(holder)

    anchors.push({
      id: b.id,
      name: b.name,
      subtitle: b.subtitle,
      accent: b.accent || '#d97706',
      labelTheme: opts.astralMode ? 'dark' : 'light',
      object: holder,
      labelOffsetY: (b.scale ?? 1) * (b.role === 'library' ? 3.7 : 3.1),
      onSelect: () => opts.onSelectBuilding(b),
    })

    // Service / knowledge meridian links across the continent
    if (idx > 0) {
      const start = hubPos.clone().add(new THREE.Vector3(0, 0.55, 0))
      const end = new THREE.Vector3(...b.position).add(new THREE.Vector3(0, 0.55, 0))
      const mid = start.clone().lerp(end, 0.5)
      mid.y += 1.5
      const curve = new THREE.QuadraticBezierCurve3(start, mid, end)
      const color = b.accent || '#fbbf24'

      const tube = new THREE.Mesh(
        new THREE.TubeGeometry(curve, 24, 0.024, 6, false),
        new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.45 })
      )
      group.add(tube)

      // Neighbor-to-neighbor service ring meridian in Astral mode
      if (idx > 1) {
        const prev = new THREE.Vector3(...buildings[idx - 1].position).add(new THREE.Vector3(0, 0.55, 0))
        const ringMid = prev.clone().lerp(end, 0.5)
        ringMid.y += 0.9
        const ringCurve = new THREE.QuadraticBezierCurve3(prev, ringMid, end)
        const ringLine = new THREE.Line(
          new THREE.BufferGeometry().setFromPoints(ringCurve.getPoints(20)),
          new THREE.LineBasicMaterial({ color: '#2dd4bf', transparent: true, opacity: 0.55 })
        )
        ringLine.name = 'astral-meridian-layer'
        group.add(ringLine)
      }

      const orb = new THREE.Mesh(
        new THREE.SphereGeometry(0.13, 8, 8),
        new THREE.MeshStandardMaterial({ color: '#fffbeb', emissive: color, emissiveIntensity: 2.2 })
      )
      group.add(orb)
      pulseOrbs.push({
        mesh: orb,
        curve,
        speed: 0.18 + (idx % 3) * 0.05,
        offset: idx * 0.27,
      })
    }
  })

  engine.addContent(group)
  engine.registerAnchors(anchors)
  engine.setAstralMode(opts.astralMode)
  if (!keepCamera) {
    engine.flyTo([0, 11.8, 16.2], [0, 0.6, 0.4], 0.65)
  }

  engine.onTick((dt, elapsed) => {
    group.traverse(child => {
      if (child.name === 'animated-astral-compass') {
        child.rotation.y += dt * 0.05
      } else if (child.name === 'animated-crystal') {
        child.rotation.y += dt * 1.4
      } else if (child.name === 'animated-scan-ring') {
        child.rotation.z += dt * 1.3
      } else if (child.name === 'animated-boat') {
        const u = (elapsed * 0.065) % 1
        const x = -9.2 + u * 18.4
        child.position.x = x
        child.position.z = -0.15 * x + Math.sin(x * 0.26) * 0.65
      } else if (child.name === 'animated-water') {
        const mat = (child as THREE.Mesh).material as THREE.MeshPhysicalMaterial
        if (mat.normalMap) {
          mat.normalMap.offset.x += dt * 0.055
          mat.normalMap.offset.y += dt * 0.03
        }
      }
    })
    for (const p of pulseOrbs) {
      const u = (elapsed * p.speed + p.offset) % 1
      p.curve.getPointAt(u, p.mesh.position)
    }
  })
}
