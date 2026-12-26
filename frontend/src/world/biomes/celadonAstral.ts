import * as THREE from 'three'
import type { ContinentBuildingSpec, IslandSpec } from './types'
import {
  fbm2,
  getCliffRockTextures,
  getGrassTextures,
  getRoofTileTextures,
  getSoftCloudTexture,
  getWaterNormalTexture,
  getWoodPlankTextures,
} from '../engine/ProceduralTextures'
import type { SkyPreset } from '../engine/WorldEngine'

/** 表态：北宋千里江山 · 青绿晨晖 */
export const CELADON_DAY_SKY: SkyPreset = {
  elevation: 19,
  azimuth: 148,
  turbidity: 8.2,
  rayleigh: 1.55,
  mieCoefficient: 0.0055,
  mieDirectionalG: 0.84,
  exposure: 0.98,
  fogColor: '#ddd4be',
  fogDensity: 0.0095,
  ambientColor: '#fff6e3',
  ambientIntensity: 0.56,
  sunColor: '#ffe3ad',
  sunIntensity: 2.25,
  bloomStrength: 0.24,
  bloomThreshold: 0.88,
}

/** 里态：宣墨夜空 · 二十八宿星脉透视 */
export const ASTRAL_NIGHT_SKY: SkyPreset = {
  elevation: -3.5,
  azimuth: 160,
  turbidity: 6.0,
  rayleigh: 2.4,
  mieCoefficient: 0.003,
  mieDirectionalG: 0.86,
  exposure: 0.88,
  fogColor: '#070e18',
  fogDensity: 0.011,
  ambientColor: '#6ee7b7',
  ambientIntensity: 0.34,
  sunColor: '#38bdf8',
  sunIntensity: 0.55,
  bloomStrength: 0.55,
  bloomThreshold: 0.58,
}

/**
 * Distant ink-wash celadon mountain ring (千里江山青绿远山环) surrounding the horizon.
 */
export function buildCeladonHorizonMountains(radius = 58): THREE.Group {
  const g = new THREE.Group()
  g.name = 'celadon-surface-only'

  const layers = [
    { r: radius, h: 16, color: '#3b6e68', opacity: 0.42, seed: 1.1 },
    { r: radius * 0.86, h: 11.5, color: '#2b5853', opacity: 0.32, seed: 3.7 },
  ]
  layers.forEach(layer => {
    const segs = 96
    const geo = new THREE.CylinderGeometry(layer.r, layer.r, layer.h, segs, 1, true)
    const pos = geo.attributes.position
    for (let i = 0; i < pos.count; i++) {
      const x = pos.getX(i)
      const y = pos.getY(i)
      const z = pos.getZ(i)
      if (y > 0) {
        const ang = Math.atan2(z, x)
        const peak = fbm2(Math.cos(ang) * 2.5 + layer.seed, Math.sin(ang) * 2.5, 4)
        pos.setY(i, -layer.h * 0.35 + peak * layer.h * 1.15)
      } else {
        pos.setY(i, -layer.h * 0.6)
      }
    }
    geo.computeVertexNormals()
    const mesh = new THREE.Mesh(
      geo,
      new THREE.MeshBasicMaterial({
        color: layer.color,
        transparent: true,
        opacity: layer.opacity,
        side: THREE.BackSide,
        depthWrite: false,
      })
    )
    mesh.position.y = -1
    g.add(mesh)
  })
  return g
}

/**
 * Astral Sky Dome & Rotating Ancient Chinese 28-Constellation Star Compass (星宿罗盘).
 * Visible and luminous in Astral Meridian (星脉透视) mode.
 */
export function buildAstralStarCompass(radius = 18): THREE.Group {
  const g = new THREE.Group()
  g.name = 'astral-meridian-layer'
  g.visible = false

  // Starfield particles
  const starCount = 360
  const positions = new Float32Array(starCount * 3)
  for (let i = 0; i < starCount; i++) {
    const theta = (i * 2.39996) % (Math.PI * 2)
    const phi = Math.acos(1 - ((i + 0.5) / starCount) * 1.15)
    const r = 46 + (i % 7) * 5
    positions[i * 3] = r * Math.sin(phi) * Math.cos(theta)
    positions[i * 3 + 1] = Math.abs(r * Math.cos(phi)) - 4
    positions[i * 3 + 2] = r * Math.sin(phi) * Math.sin(theta)
  }
  const starGeo = new THREE.BufferGeometry()
  starGeo.setAttribute('position', new THREE.BufferAttribute(positions, 3))
  const stars = new THREE.Points(
    starGeo,
    new THREE.PointsMaterial({ color: '#fde68a', size: 0.36, transparent: true, opacity: 0.85 })
  )
  g.add(stars)

  // Concentric golden astral compass rings (罗经星环)
  const compass = new THREE.Group()
  compass.name = 'animated-astral-compass'
  const ringRadii = [radius * 0.45, radius * 0.78, radius * 1.08]
  ringRadii.forEach((r, idx) => {
    const ring = new THREE.Mesh(
      new THREE.TorusGeometry(r, idx === 1 ? 0.045 : 0.028, 8, 96),
      new THREE.MeshBasicMaterial({
        color: idx === 1 ? '#fbbf24' : '#2dd4bf',
        transparent: true,
        opacity: idx === 1 ? 0.65 : 0.38,
      })
    )
    ring.rotation.x = Math.PI / 2
    ring.position.y = -1.6
    compass.add(ring)
  })

  // 28 Mansion tick marks (二十八宿刻度星点)
  for (let m = 0; m < 28; m++) {
    const ang = (m / 28) * Math.PI * 2
    const r = radius * 0.78
    const starDot = new THREE.Mesh(
      new THREE.SphereGeometry(m % 7 === 0 ? 0.14 : 0.075, 8, 8),
      new THREE.MeshBasicMaterial({ color: m % 7 === 0 ? '#fde047' : '#5eead4' })
    )
    starDot.position.set(Math.cos(ang) * r, -1.6, Math.sin(ang) * r)
    compass.add(starDot)
  }
  g.add(compass)

  return g
}

export function buildDriftingClouds(): {
  group: THREE.Group
  clouds: { sprite: THREE.Sprite; angle: number; dist: number; y: number; speed: number }[]
} {
  const group = new THREE.Group()
  group.name = 'celadon-surface-only'
  const clouds: { sprite: THREE.Sprite; angle: number; dist: number; y: number; speed: number }[] = []
  const cloudTex = getSoftCloudTexture()
  for (let i = 0; i < 16; i++) {
    const sprite = new THREE.Sprite(
      new THREE.SpriteMaterial({
        map: cloudTex,
        color: '#f5efe0',
        transparent: true,
        opacity: 0.32 + (i % 3) * 0.08,
        depthWrite: false,
      })
    )
    const ang = (i / 16) * Math.PI * 2
    const dist = 14 + (i % 4) * 5
    const y = -3.8 + (i % 4) * 1.2
    sprite.scale.set(9.5 + (i % 3) * 3.2, 3.8 + (i % 2) * 1.3, 1)
    sprite.position.set(Math.cos(ang) * dist, y, Math.sin(ang) * dist)
    group.add(sprite)
    clouds.push({ sprite, angle: ang, dist, y, speed: 0.01 + (i % 3) * 0.004 })
  }
  return { group, clouds }
}

function addCeladonPineTree(group: THREE.Group, x: number, z: number, scale = 1, tint = '#2f6b58') {
  const tree = new THREE.Group()
  tree.userData.surfaceMesh = true
  const trunk = new THREE.Mesh(
    new THREE.CylinderGeometry(0.05 * scale, 0.11 * scale, 0.85 * scale, 7),
    new THREE.MeshStandardMaterial({ color: '#543b26', roughness: 0.92 })
  )
  trunk.position.set(x, 0.42 * scale, z)
  trunk.castShadow = true
  tree.add(trunk)

  const leafMat = new THREE.MeshStandardMaterial({ color: tint, roughness: 0.82 })
  const canopies: [number, number, number, number][] = [
    [0, 1.0, 0, 0.46],
    [-0.24, 0.86, 0.14, 0.32],
    [0.24, 0.88, -0.14, 0.33],
    [0.02, 1.26, 0, 0.3],
  ]
  canopies.forEach(([ox, oy, oz, r]) => {
    const c = new THREE.Mesh(new THREE.IcosahedronGeometry(r * scale, 1), leafMat)
    c.scale.set(1.25, 0.72, 1.25) // Song-dynasty flat-topped pine silhouette
    c.position.set(x + ox * scale, oy * scale, z + oz * scale)
    c.castShadow = true
    tree.add(c)
  })
  group.add(tree)
}

export function buildSongPavilion(tiers: number, scale = 1, roofTint = '#26534c', accentStar = '#fbbf24'): THREE.Group {
  const g = new THREE.Group()
  const roofTex = getRoofTileTextures(roofTint)
  const stoneMat = new THREE.MeshStandardMaterial({ color: '#d2c7b0', roughness: 0.88 })
  const plasterMat = new THREE.MeshStandardMaterial({ color: '#f4ebd6', roughness: 0.82 })
  const pillarMat = new THREE.MeshStandardMaterial({ color: '#8f241c', roughness: 0.55 })
  const goldMat = new THREE.MeshStandardMaterial({ color: '#d9a441', roughness: 0.32, metalness: 0.7 })
  const roofMat = new THREE.MeshStandardMaterial({
    map: roofTex.map,
    bumpMap: roofTex.bumpMap,
    bumpScale: 0.08,
    roughness: 0.6,
    metalness: 0.08,
  })
  const lanternMat = new THREE.MeshStandardMaterial({
    color: '#ffaa4c',
    emissive: '#ff7b1c',
    emissiveIntensity: 1.7,
    roughness: 0.3,
  })

  const surfaceWrap = new THREE.Group()
  surfaceWrap.userData.fadeInAstral = true

  const plinth = new THREE.Mesh(new THREE.BoxGeometry(2.4 * scale, 0.26 * scale, 2.4 * scale), stoneMat)
  plinth.position.y = 0.13 * scale
  plinth.receiveShadow = true
  plinth.castShadow = true
  surfaceWrap.add(plinth)

  let y = 0.26 * scale
  for (let t = 0; t < tiers; t++) {
    const w = 1.88 * scale * Math.pow(0.76, t)
    const h = 0.8 * scale * Math.pow(0.9, t)

    const core = new THREE.Mesh(new THREE.BoxGeometry(w * 0.78, h, w * 0.78), plasterMat)
    core.position.y = y + h / 2
    core.castShadow = true
    core.receiveShadow = true
    surfaceWrap.add(core)

    const winBand = new THREE.Mesh(
      new THREE.BoxGeometry(w * 0.8, h * 0.34, w * 0.8),
      new THREE.MeshStandardMaterial({ color: '#ffe0a3', emissive: '#f59e0b', emissiveIntensity: 0.8, roughness: 0.25 })
    )
    winBand.position.y = y + h * 0.52
    surfaceWrap.add(winBand)

    const pOff = w * 0.45
    for (const sx of [-1, 1]) {
      for (const sz of [-1, 1]) {
        const pillar = new THREE.Mesh(new THREE.CylinderGeometry(0.055 * scale, 0.06 * scale, h, 8), pillarMat)
        pillar.position.set(sx * pOff, y + h / 2, sz * pOff)
        pillar.castShadow = true
        surfaceWrap.add(pillar)
      }
    }

    const eavesRadius = w * 0.96
    const roofGeo = new THREE.ConeGeometry(eavesRadius, 0.5 * scale, 4, 3)
    const rPos = roofGeo.attributes.position
    for (let i = 0; i < rPos.count; i++) {
      const ry = rPos.getY(i)
      const rx = rPos.getX(i)
      const rz = rPos.getZ(i)
      const normY = (ry + 0.25 * scale) / (0.5 * scale)
      const flare = 1 + Math.pow(1 - normY, 2) * 0.24
      const upturn = normY < 0.16 ? 0.085 * scale : 0
      rPos.setXYZ(i, rx * flare, ry + upturn, rz * flare)
    }
    roofGeo.computeVertexNormals()
    const roof = new THREE.Mesh(roofGeo, roofMat)
    roof.rotation.y = Math.PI / 4
    roof.position.y = y + h + 0.21 * scale
    roof.castShadow = true
    surfaceWrap.add(roof)

    if (t === 0) {
      for (const sx of [-1, 1]) {
        const lantern = new THREE.Mesh(new THREE.SphereGeometry(0.085 * scale, 8, 8), lanternMat)
        lantern.position.set(sx * w * 0.55, y + h - 0.08 * scale, w * 0.55)
        surfaceWrap.add(lantern)
      }
    }
    y += h + 0.3 * scale
  }

  const finial = new THREE.Mesh(new THREE.CylinderGeometry(0.02 * scale, 0.085 * scale, 0.4 * scale, 8), goldMat)
  finial.position.y = y + 0.2 * scale
  surfaceWrap.add(finial)
  g.add(surfaceWrap)

  // Inner Astral Star Core (星官内核 — glows through X-Ray in Astral Meridian mode!)
  const astralCore = new THREE.Group()
  astralCore.name = 'astral-meridian-layer'
  astralCore.visible = false

  const starNode = new THREE.Mesh(
    new THREE.OctahedronGeometry(0.32 * scale, 1),
    new THREE.MeshStandardMaterial({
      color: '#ffffff',
      emissive: accentStar,
      emissiveIntensity: 2.4,
      roughness: 0.1,
    })
  )
  starNode.position.y = 0.9 * scale
  starNode.name = 'animated-crystal'
  astralCore.add(starNode)

  const meridianPillar = new THREE.Mesh(
    new THREE.CylinderGeometry(0.03 * scale, 0.03 * scale, y + 0.5 * scale, 8),
    new THREE.MeshBasicMaterial({ color: accentStar, transparent: true, opacity: 0.7 })
  )
  meridianPillar.position.y = (y + 0.5 * scale) / 2
  astralCore.add(meridianPillar)

  const orbitRing = new THREE.Mesh(
    new THREE.TorusGeometry(0.85 * scale, 0.025 * scale, 8, 32),
    new THREE.MeshBasicMaterial({ color: '#2dd4bf', transparent: true, opacity: 0.75 })
  )
  orbitRing.rotation.x = Math.PI / 2
  orbitRing.position.y = 0.9 * scale
  orbitRing.name = 'animated-scan-ring'
  astralCore.add(orbitRing)

  g.add(astralCore)
  return g
}

function buildReflectiveRiver(width: number, depth: number): THREE.Mesh {
  const normalMap = getWaterNormalTexture()
  const water = new THREE.Mesh(
    new THREE.PlaneGeometry(width, depth),
    new THREE.MeshPhysicalMaterial({
      color: '#347872',
      normalMap,
      normalScale: new THREE.Vector2(0.42, 0.42),
      roughness: 0.08,
      metalness: 0.1,
      clearcoat: 1.0,
      clearcoatRoughness: 0.06,
      envMapIntensity: 1.8,
      transparent: true,
      opacity: 0.9,
    })
  )
  water.rotation.x = -Math.PI / 2
  water.name = 'animated-water'
  return water
}

/**
 * Builds a single floating island in Overworld whose density/architecture grows organically with `spec.prosperity`.
 */
export function buildCeladonFloatingIsland(spec: IslandSpec, seed: number): THREE.Group {
  const g = new THREE.Group()
  const rock = getCliffRockTextures()
  const grass = getGrassTextures('celadon')
  const radius = spec.radius
  const prosperity = spec.prosperity ?? 1

  const landGroup = new THREE.Group()
  landGroup.userData.fadeInAstral = true

  // Azurite-malachite tinted sculpted cliff rock (青绿山石岩壁)
  const underGeo = new THREE.SphereGeometry(radius, 28, 18, 0, Math.PI * 2, Math.PI * 0.48, Math.PI * 0.52)
  const pos = underGeo.attributes.position
  for (let i = 0; i < pos.count; i++) {
    const x = pos.getX(i)
    const y = pos.getY(i)
    const z = pos.getZ(i)
    const r = Math.hypot(x, z) / radius
    const depth = Math.max(0, -y / radius)
    const n = fbm2(x * 0.7 + seed, z * 0.7 + seed * 1.3, 4)
    const taper = Math.pow(Math.max(0.05, 1 - depth * 0.65), 0.7) * (0.78 + n * 0.42)
    pos.setXYZ(i, x * taper, y * (1.28 + n * 0.45) - (1 - r) * 0.15, z * taper)
  }
  underGeo.computeVertexNormals()
  const cliff = new THREE.Mesh(
    underGeo,
    new THREE.MeshStandardMaterial({
      color: '#6e8c80',
      map: rock.map,
      bumpMap: rock.bumpMap,
      bumpScale: 0.18,
      roughness: 0.9,
    })
  )
  cliff.castShadow = true
  cliff.receiveShadow = true
  landGroup.add(cliff)

  const topGeo = new THREE.CircleGeometry(radius * 0.98, 28)
  topGeo.rotateX(-Math.PI / 2)
  const tPos = topGeo.attributes.position
  for (let i = 0; i < tPos.count; i++) {
    const x = tPos.getX(i)
    const z = tPos.getZ(i)
    const dist = Math.hypot(x, z) / radius
    const h = (1 - dist * dist) * 0.24 + (fbm2(x * 0.8 + seed, z * 0.8, 3) - 0.5) * 0.15
    tPos.setY(i, h)
  }
  topGeo.computeVertexNormals()
  const top = new THREE.Mesh(
    topGeo,
    new THREE.MeshStandardMaterial({
      map: grass.map,
      bumpMap: grass.bumpMap,
      bumpScale: 0.08,
      roughness: 0.86,
    })
  )
  top.position.y = 0.02
  top.receiveShadow = true
  landGroup.add(top)
  g.add(landGroup)

  // Architecture grows with real data prosperity!
  const tiers = spec.kind === 'wiki' ? 3 : prosperity >= 3 ? 2 : 1
  const mainScale = prosperity === 0 ? 0.45 : 0.62 + prosperity * 0.06
  const roofColor = spec.kind === 'personal' ? '#275950' : spec.kind === 'wiki' ? '#1f4d47' : '#335259'
  const starAccent = spec.kind === 'personal' ? '#34d399' : spec.kind === 'wiki' ? '#fbbf24' : '#38bdf8'

  const mainPav = buildSongPavilion(tiers, mainScale, roofColor, starAccent)
  mainPav.position.set(prosperity >= 2 ? -0.22 : 0, 0.12, -0.15)
  g.add(mainPav)

  // Secondary courtyard buildings for prosperous project/knowledge islands
  if (prosperity >= 2) {
    const subCount = Math.min(3, (spec.serviceCount || 2) - 1)
    for (let s = 0; s < Math.max(1, subCount); s++) {
      const ang = 0.6 + s * 1.65
      const sub = buildSongPavilion(1, 0.38, '#38585e', '#2dd4bf')
      sub.position.set(Math.cos(ang) * radius * 0.48, 0.08, Math.sin(ang) * radius * 0.48)
      g.add(sub)
    }
  }

  // Celadon river stream on prosperous islands
  if (prosperity >= 2 || spec.kind === 'wiki' || spec.kind === 'personal') {
    const stream = buildReflectiveRiver(radius * 1.45, 0.52)
    stream.position.set(0, 0.16, 0.58)
    stream.rotation.z = 0.18
    landGroup.add(stream)
  }

  // Pine trees grow with prosperity
  const treeCount = prosperity + 1
  for (let t = 0; t < treeCount; t++) {
    const ang = -0.8 + t * 1.7
    addCeladonPineTree(landGroup, Math.cos(ang) * radius * 0.56, Math.sin(ang) * radius * 0.56, 0.65 + (t % 2) * 0.15)
  }

  // Running index task -> golden astral ring orbiting island
  if (spec.status === 'running') {
    const scanRing = new THREE.Mesh(
      new THREE.TorusGeometry(radius * 0.92, 0.04, 8, 40),
      new THREE.MeshStandardMaterial({ color: '#fbbf24', emissive: '#f59e0b', emissiveIntensity: 2.0 })
    )
    scanRing.rotation.x = Math.PI / 2
    scanRing.position.y = 1.15
    scanRing.name = 'animated-scan-ring'
    g.add(scanRing)
  }

  // Sub-island Astral Root Constellation (visible in Astral Meridian X-Ray mode)
  const rootConstellation = new THREE.Group()
  rootConstellation.name = 'astral-meridian-layer'
  rootConstellation.visible = false
  const starCount = Math.max(2, (spec.serviceCount || 2) + prosperity)
  const prevPts: THREE.Vector3[] = [new THREE.Vector3(0, 0.8, 0)]
  for (let k = 0; k < Math.min(7, starCount); k++) {
    const ang = (k / Math.min(7, starCount)) * Math.PI * 2
    const pt = new THREE.Vector3(
      Math.cos(ang) * radius * 0.55,
      -0.4 - (k % 3) * 0.55,
      Math.sin(ang) * radius * 0.55
    )
    const dot = new THREE.Mesh(
      new THREE.SphereGeometry(0.11, 8, 8),
      new THREE.MeshBasicMaterial({ color: k % 2 === 0 ? '#fde047' : '#2dd4bf' })
    )
    dot.position.copy(pt)
    rootConstellation.add(dot)
    prevPts.push(pt)
  }
  const lineGeo = new THREE.BufferGeometry().setFromPoints([...prevPts, prevPts[0]])
  rootConstellation.add(
    new THREE.Line(
      lineGeo,
      new THREE.LineBasicMaterial({ color: '#fbbf24', transparent: true, opacity: 0.65 })
    )
  )
  g.add(rootConstellation)

  return g
}

/**
 * Builds the full Song-Dynasty Celadon Continent terrain with Bian River, Rainbow Bridge, lantern boat, and astral root grid.
 */
export function buildCeladonContinentTerrain(spec: IslandSpec): THREE.Group {
  const g = new THREE.Group()
  const radius = 11.8
  const rock = getCliffRockTextures()
  const grass = getGrassTextures('celadon')

  const landGroup = new THREE.Group()
  landGroup.userData.fadeInAstral = true

  const rimGeo = new THREE.CylinderGeometry(radius, radius * 0.62, 3.6, 48, 8, false)
  const rPos = rimGeo.attributes.position
  for (let i = 0; i < rPos.count; i++) {
    const x = rPos.getX(i)
    const y = rPos.getY(i)
    const z = rPos.getZ(i)
    const n = fbm2(x * 0.22 + 4.7, z * 0.22 + y * 0.4, 4)
    const sc = 0.92 + n * 0.16
    rPos.setX(i, x * sc)
    rPos.setZ(i, z * sc)
  }
  rimGeo.computeVertexNormals()
  const rim = new THREE.Mesh(
    rimGeo,
    new THREE.MeshStandardMaterial({ color: '#69877b', map: rock.map, bumpMap: rock.bumpMap, bumpScale: 0.22, roughness: 0.92 })
  )
  rim.position.y = -1.82
  rim.receiveShadow = true
  landGroup.add(rim)

  const segs = 56
  const terrainGeo = new THREE.PlaneGeometry(radius * 2, radius * 2, segs, segs)
  terrainGeo.rotateX(-Math.PI / 2)
  const pos = terrainGeo.attributes.position
  for (let i = 0; i < pos.count; i++) {
    let x = pos.getX(i)
    let z = pos.getZ(i)
    const d = Math.hypot(x, z)
    if (d > radius * 0.98) {
      const k = (radius * 0.98) / d
      x *= k
      z *= k
      pos.setX(i, x)
      pos.setZ(i, z)
    }
    const edgeFactor = Math.max(0, 1 - Math.pow(Math.min(1, d / (radius * 0.96)), 3))
    const rimHills = Math.max(0, (d / radius - 0.58) * 2.4) * fbm2(x * 0.25 + 4.7, z * 0.25, 4) * 2.2 * edgeFactor
    let y = rimHills + (fbm2(x * 0.18 + 4.7, z * 0.18, 3) - 0.5) * 0.2 * edgeFactor
    const riverCenterZ = -0.15 * x + Math.sin(x * 0.26) * 0.65
    const distRiver = Math.abs(z - riverCenterZ)
    if (distRiver < 2.15) {
      y -= Math.cos((distRiver / 2.15) * (Math.PI / 2)) * 0.72
    }
    pos.setY(i, y)
  }
  terrainGeo.computeVertexNormals()
  const terrain = new THREE.Mesh(
    terrainGeo,
    new THREE.MeshStandardMaterial({ map: grass.map, bumpMap: grass.bumpMap, bumpScale: 0.1, roughness: 0.88 })
  )
  terrain.receiveShadow = true
  landGroup.add(terrain)

  const water = buildReflectiveRiver(23.2, 4.5)
  water.position.set(0, -0.18, 0.05)
  water.rotation.z = 0.14
  landGroup.add(water)

  // Arched Wooden Rainbow Bridge (汴河虹桥)
  const wood = getWoodPlankTextures()
  const woodMat = new THREE.MeshStandardMaterial({ map: wood.map, bumpMap: wood.bumpMap, bumpScale: 0.06, roughness: 0.78 })
  const redMat = new THREE.MeshStandardMaterial({ color: '#9e261c', roughness: 0.55 })
  const bridge = new THREE.Group()
  bridge.position.set(0, 0.02, 0.05)
  const deck = new THREE.Mesh(new THREE.BoxGeometry(2.2, 0.24, 4.4), woodMat)
  deck.position.y = 0.44
  deck.castShadow = true
  bridge.add(deck)
  for (const sx of [-1.04, 1.04]) {
    const rail = new THREE.Mesh(new THREE.BoxGeometry(0.12, 0.34, 4.4), redMat)
    rail.position.set(sx, 0.7, 0)
    bridge.add(rail)
    const lantern = new THREE.Mesh(
      new THREE.SphereGeometry(0.11, 8, 8),
      new THREE.MeshStandardMaterial({ color: '#ffad54', emissive: '#ff7b1c', emissiveIntensity: 1.8 })
    )
    lantern.position.set(sx, 0.98, 0)
    bridge.add(lantern)
  }
  landGroup.add(bridge)

  // Gliding Song lantern boat
  const boat = new THREE.Group()
  boat.name = 'animated-boat'
  const hull = new THREE.Mesh(new THREE.BoxGeometry(1.3, 0.2, 0.48), woodMat)
  const canopy = new THREE.Mesh(
    new THREE.CylinderGeometry(0.24, 0.24, 0.65, 8, 1, false, 0, Math.PI),
    new THREE.MeshStandardMaterial({ color: '#3b332b', roughness: 0.85 })
  )
  canopy.rotation.z = Math.PI / 2
  canopy.position.set(-0.08, 0.12, 0)
  const boatLantern = new THREE.Mesh(
    new THREE.SphereGeometry(0.13, 8, 8),
    new THREE.MeshStandardMaterial({ color: '#ffae42', emissive: '#ff6f00', emissiveIntensity: 2.2 })
  )
  boatLantern.position.set(0.45, 0.26, 0)
  boat.add(hull, canopy, boatLantern)
  boat.position.set(-4, -0.04, 0.6)
  landGroup.add(boat)

  const treeCount = 4 + (spec.prosperity ?? 1) * 2
  for (let i = 0; i < treeCount; i++) {
    const ang = (i / treeCount) * Math.PI * 2 + 0.3
    const dist = 7.4 + (i % 2) * 1.4
    addCeladonPineTree(landGroup, Math.cos(ang) * dist, Math.sin(ang) * dist, 1.05 + (i % 3) * 0.15)
  }

  g.add(landGroup)
  return g
}

export function buildCeladonBuilding(b: ContinentBuildingSpec): THREE.Group {
  const s = b.scale ?? 1
  const tiers = b.role === 'library' || b.role === 'beacon' ? 3 : b.role === 'hub' || b.role === 'tower' ? 2 : 1
  const roofTint = b.role === 'portal' ? '#334c58' : b.role === 'workshop' ? '#4a3d2c' : '#26534c'
  return buildSongPavilion(tiers, s, roofTint, b.accent || '#fbbf24')
}

/**
 * Toggles the entire 3D scene between:
 * - `astral = false`: 表态 · 东方青绿山水 (Warm Song-dynasty celadon landscape)
 * - `astral = true`:  里态 · 星宿经脉透视 (Obsidian night sky + translucent jade buildings + luminous golden/cyan star meridians)
 */
export function applyAstralMeridianState(root: THREE.Object3D, astral: boolean) {
  root.traverse(obj => {
    if (obj.name === 'astral-meridian-layer') {
      obj.visible = astral
    } else if (obj.name === 'celadon-surface-only') {
      obj.visible = !astral
    }
    if (obj.userData?.fadeInAstral) {
      obj.traverse(child => {
        const mesh = child as THREE.Mesh
        if (!mesh.isMesh || !mesh.material) return
        if ((child as THREE.Object3D).name === 'animated-water') return
        const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material]
        for (const m of mats) {
          const std = m as THREE.MeshStandardMaterial
          if (astral) {
            if (std.userData.origOpacity === undefined) {
              std.userData.origOpacity = std.opacity
              std.userData.origTransparent = std.transparent
              std.userData.origWireframe = std.wireframe
            }
            std.transparent = true
            std.opacity = 0.22
            std.depthWrite = false
          } else if (std.userData.origOpacity !== undefined) {
            std.opacity = std.userData.origOpacity
            std.transparent = std.userData.origTransparent
            std.wireframe = std.userData.origWireframe
            std.depthWrite = true
          }
          std.needsUpdate = true
        }
      })
    }
  })
}
