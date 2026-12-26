import * as THREE from 'three'
import { BIOME_METADATA } from './registry'
import type { BiomeId, BiomeTheme, ContinentBuildingSpec, IslandSpec } from './types'
import {
  fbm2,
  getCliffRockTextures,
  getCurtainWallTextures,
  getGrassTextures,
  getRoofTileTextures,
  getWaterNormalTexture,
  getWoodPlankTextures,
} from '../engine/ProceduralTextures'
import type { SkyPreset } from '../engine/WorldEngine'

export const OVERWORLD_SKY: SkyPreset = {
  elevation: 13,
  azimuth: 145,
  turbidity: 6.5,
  rayleigh: 1.85,
  mieCoefficient: 0.0045,
  mieDirectionalG: 0.82,
  exposure: 0.96,
  fogColor: '#b9c8d8',
  fogDensity: 0.0085,
  ambientColor: '#fff4e6',
  ambientIntensity: 0.45,
  sunColor: '#ffe0b5',
  sunIntensity: 2.35,
  bloomStrength: 0.28,
  bloomThreshold: 0.88,
}

export const BIOME_SKY_PRESETS: Record<BiomeId, SkyPreset> = {
  'study-courtyard': {
    elevation: 28,
    azimuth: 135,
    turbidity: 4.5,
    rayleigh: 1.35,
    mieCoefficient: 0.0035,
    mieDirectionalG: 0.8,
    exposure: 1.0,
    fogColor: '#cdd9e3',
    fogDensity: 0.009,
    ambientColor: '#fff8ee',
    ambientIntensity: 0.5,
    sunColor: '#ffebc8',
    sunIntensity: 2.4,
    bloomStrength: 0.22,
    bloomThreshold: 0.9,
  },
  'qingming-scroll': {
    elevation: 20,
    azimuth: 150,
    turbidity: 8.5,
    rayleigh: 1.6,
    mieCoefficient: 0.006,
    mieDirectionalG: 0.84,
    exposure: 0.98,
    fogColor: '#dfd7c3',
    fogDensity: 0.011,
    ambientColor: '#fff5df',
    ambientIntensity: 0.55,
    sunColor: '#ffe4b0',
    sunIntensity: 2.2,
    bloomStrength: 0.25,
    bloomThreshold: 0.88,
  },
  'cyber-metropolis': {
    elevation: 1.8,
    azimuth: 170,
    turbidity: 10,
    rayleigh: 2.8,
    mieCoefficient: 0.005,
    mieDirectionalG: 0.86,
    exposure: 0.86,
    fogColor: '#121c33',
    fogDensity: 0.011,
    ambientColor: '#7ea8e8',
    ambientIntensity: 0.42,
    sunColor: '#90c8ff',
    sunIntensity: 1.6,
    bloomStrength: 0.42,
    bloomThreshold: 0.78,
  },
  'artisan-forge': {
    elevation: 4.5,
    azimuth: 162,
    turbidity: 11,
    rayleigh: 3.1,
    mieCoefficient: 0.008,
    mieDirectionalG: 0.85,
    exposure: 0.9,
    fogColor: '#36232b',
    fogDensity: 0.011,
    ambientColor: '#ffd1bd',
    ambientIntensity: 0.42,
    sunColor: '#ff9d5c',
    sunIntensity: 2.1,
    bloomStrength: 0.42,
    bloomThreshold: 0.78,
  },
  observatory: {
    elevation: 2.4,
    azimuth: 165,
    turbidity: 8,
    rayleigh: 2.5,
    mieCoefficient: 0.004,
    mieDirectionalG: 0.84,
    exposure: 0.9,
    fogColor: '#18243b',
    fogDensity: 0.01,
    ambientColor: '#bfdbfe',
    ambientIntensity: 0.44,
    sunColor: '#a5c8ff',
    sunIntensity: 1.85,
    bloomStrength: 0.36,
    bloomThreshold: 0.82,
  },
}

/**
 * Creates an organic sculpted rocky floating island with natural cliff strata and textured top plateau.
 */
function buildSculptedFloatingIsland(
  radius: number,
  topTex: ReturnType<typeof getGrassTextures> | null,
  topColor: string,
  seed: number
): THREE.Group {
  const g = new THREE.Group()
  const rock = getCliffRockTextures()

  // Sculpted cliff underside (hemisphere displaced with FBM rock strata)
  const underGeo = new THREE.SphereGeometry(radius, 28, 18, 0, Math.PI * 2, Math.PI * 0.48, Math.PI * 0.52)
  const pos = underGeo.attributes.position
  for (let i = 0; i < pos.count; i++) {
    const x = pos.getX(i)
    const y = pos.getY(i)
    const z = pos.getZ(i)
    const r = Math.hypot(x, z) / radius
    const depth = Math.max(0, -y / radius)
    const n = fbm2(x * 0.7 + seed, z * 0.7 + seed * 1.3, 4)
    const crag = 0.78 + n * 0.42
    // Taper into dramatic floating crag below
    const taper = Math.pow(Math.max(0.05, 1 - depth * 0.65), 0.7) * crag
    pos.setXYZ(i, x * taper, y * (1.28 + n * 0.45) - (1 - r) * 0.15, z * taper)
  }
  underGeo.computeVertexNormals()
  const cliffMesh = new THREE.Mesh(
    underGeo,
    new THREE.MeshStandardMaterial({
      map: rock.map,
      bumpMap: rock.bumpMap,
      bumpScale: 0.18,
      roughness: 0.92,
      metalness: 0.04,
    })
  )
  cliffMesh.castShadow = true
  cliffMesh.receiveShadow = true
  g.add(cliffMesh)

  // Sculpted top meadow/deck cap
  const topGeo = new THREE.CircleGeometry(radius * 0.98, 28)
  topGeo.rotateX(-Math.PI / 2)
  const tPos = topGeo.attributes.position
  for (let i = 0; i < tPos.count; i++) {
    const x = tPos.getX(i)
    const z = tPos.getZ(i)
    const dist = Math.hypot(x, z) / radius
    const h = (1 - dist * dist) * 0.24 + (fbm2(x * 0.8 + seed, z * 0.8, 3) - 0.5) * 0.16 * (1 - dist * 0.5)
    tPos.setY(i, h)
  }
  topGeo.computeVertexNormals()
  const topMesh = new THREE.Mesh(
    topGeo,
    new THREE.MeshStandardMaterial({
      color: topTex ? '#ffffff' : topColor,
      map: topTex?.map,
      bumpMap: topTex?.bumpMap,
      bumpScale: 0.08,
      roughness: 0.86,
      metalness: 0.04,
    })
  )
  topMesh.position.y = 0.02
  topMesh.receiveShadow = true
  g.add(topMesh)

  return g
}

/**
 * Builds a realistic sculpted continent island with rolling hills, cliff rim, and optional carved riverbed.
 */
function buildSculptedContinent(
  radius: number,
  topTex: ReturnType<typeof getGrassTextures> | null,
  topColor: string,
  carveRiver: boolean,
  seed: number
): THREE.Group {
  const g = new THREE.Group()
  const rock = getCliffRockTextures()

  // Rocky cliff rim & underside
  const rimGeo = new THREE.CylinderGeometry(radius, radius * 0.62, 3.6, 48, 8, false)
  const rPos = rimGeo.attributes.position
  for (let i = 0; i < rPos.count; i++) {
    const x = rPos.getX(i)
    const y = rPos.getY(i)
    const z = rPos.getZ(i)
    const n = fbm2(x * 0.22 + seed, z * 0.22 + y * 0.4, 4)
    const scale = 0.92 + n * 0.16
    rPos.setX(i, x * scale)
    rPos.setZ(i, z * scale)
  }
  rimGeo.computeVertexNormals()
  const rim = new THREE.Mesh(
    rimGeo,
    new THREE.MeshStandardMaterial({
      map: rock.map,
      bumpMap: rock.bumpMap,
      bumpScale: 0.22,
      roughness: 0.92,
    })
  )
  rim.position.y = -1.82
  rim.receiveShadow = true
  g.add(rim)

  // High-res displaced terrain surface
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
    // Keep center building zone gently flat, raise natural hills around perimeter
    const rimHills = Math.max(0, (d / radius - 0.58) * 2.4) * fbm2(x * 0.25 + seed, z * 0.25, 4) * 2.1 * edgeFactor
    let y = rimHills + (fbm2(x * 0.18 + seed, z * 0.18, 3) - 0.5) * 0.22 * edgeFactor
    if (carveRiver) {
      // Diagonal winding Bian River channel
      const riverCenterZ = -0.15 * x + Math.sin(x * 0.26) * 0.65
      const distRiver = Math.abs(z - riverCenterZ)
      if (distRiver < 2.2) {
        const trough = Math.cos((distRiver / 2.2) * (Math.PI / 2))
        y -= trough * 0.72
      }
    }
    pos.setY(i, y)
  }
  terrainGeo.computeVertexNormals()

  const terrain = new THREE.Mesh(
    terrainGeo,
    new THREE.MeshStandardMaterial({
      color: topTex ? '#ffffff' : topColor,
      map: topTex?.map,
      bumpMap: topTex?.bumpMap,
      bumpScale: 0.1,
      roughness: 0.88,
      metalness: 0.03,
    })
  )
  terrain.receiveShadow = true
  g.add(terrain)
  return g
}

function addRealisticTree(group: THREE.Group, x: number, z: number, foliageColor: string, scale = 1) {
  const trunk = new THREE.Mesh(
    new THREE.CylinderGeometry(0.06 * scale, 0.12 * scale, 0.85 * scale, 7),
    new THREE.MeshStandardMaterial({ color: '#5c4028', roughness: 0.92 })
  )
  trunk.position.set(x, 0.42 * scale, z)
  trunk.castShadow = true
  group.add(trunk)

  const leafMat = new THREE.MeshStandardMaterial({ color: foliageColor, roughness: 0.84 })
  const clusters: [number, number, number, number][] = [
    [0, 1.05, 0, 0.48],
    [-0.24, 0.88, 0.16, 0.34],
    [0.25, 0.9, -0.14, 0.35],
    [0.04, 1.32, -0.05, 0.32],
  ]
  clusters.forEach(([ox, oy, oz, r]) => {
    const puff = new THREE.Mesh(new THREE.IcosahedronGeometry(r * scale, 1), leafMat)
    puff.position.set(x + ox * scale, oy * scale, z + oz * scale)
    puff.castShadow = true
    puff.receiveShadow = true
    group.add(puff)
  })
}

/**
 * Realistic Song-Dynasty multi-tier pavilion with stone plinth, crimson pillars, swept curved tile eaves, and warm lanterns.
 */
function buildRealisticSongPavilion(tiers: number, scale = 1, roofTint = '#2d4c48'): THREE.Group {
  const g = new THREE.Group()
  const roofTex = getRoofTileTextures(roofTint)
  const stoneMat = new THREE.MeshStandardMaterial({ color: '#cfc5b0', roughness: 0.88 })
  const plasterMat = new THREE.MeshStandardMaterial({ color: '#f3ead5', roughness: 0.82 })
  const pillarMat = new THREE.MeshStandardMaterial({ color: '#8f241c', roughness: 0.55 })
  const goldMat = new THREE.MeshStandardMaterial({ color: '#d4a148', roughness: 0.35, metalness: 0.65 })
  const roofMat = new THREE.MeshStandardMaterial({
    map: roofTex.map,
    bumpMap: roofTex.bumpMap,
    bumpScale: 0.08,
    roughness: 0.62,
    metalness: 0.08,
  })
  const lanternMat = new THREE.MeshStandardMaterial({
    color: '#ff9d42',
    emissive: '#ff7b1c',
    emissiveIntensity: 1.6,
    roughness: 0.3,
  })

  // Stone podium plinth
  const plinth = new THREE.Mesh(new THREE.BoxGeometry(2.45 * scale, 0.28 * scale, 2.45 * scale), stoneMat)
  plinth.position.y = 0.14 * scale
  plinth.receiveShadow = true
  plinth.castShadow = true
  g.add(plinth)

  let y = 0.28 * scale
  for (let t = 0; t < tiers; t++) {
    const w = 1.9 * scale * Math.pow(0.76, t)
    const h = 0.82 * scale * Math.pow(0.9, t)

    // Core plaster wall with warm glowing window strip
    const core = new THREE.Mesh(new THREE.BoxGeometry(w * 0.78, h, w * 0.78), plasterMat)
    core.position.y = y + h / 2
    core.castShadow = true
    core.receiveShadow = true
    g.add(core)

    // Warm interior window glow band
    const winBand = new THREE.Mesh(
      new THREE.BoxGeometry(w * 0.8, h * 0.34, w * 0.8),
      new THREE.MeshStandardMaterial({ color: '#ffd996', emissive: '#f59e0b', emissiveIntensity: 0.85, roughness: 0.25 })
    )
    winBand.position.y = y + h * 0.52
    g.add(winBand)

    // 4 crimson corner colonnade pillars
    const pOff = w * 0.45
    for (const sx of [-1, 1]) {
      for (const sz of [-1, 1]) {
        const pillar = new THREE.Mesh(new THREE.CylinderGeometry(0.055 * scale, 0.06 * scale, h, 8), pillarMat)
        pillar.position.set(sx * pOff, y + h / 2, sz * pOff)
        pillar.castShadow = true
        g.add(pillar)
      }
    }

    // Swept flared Song-dynasty roof (Lathe-style curved flare via 4-sided custom tapered profile)
    const eavesRadius = w * 0.96
    const roofGeo = new THREE.ConeGeometry(eavesRadius, 0.52 * scale, 4, 3)
    const rPos = roofGeo.attributes.position
    for (let i = 0; i < rPos.count; i++) {
      const ry = rPos.getY(i)
      const rx = rPos.getX(i)
      const rz = rPos.getZ(i)
      // Curve eaves gently outward & upward at the bottom rim
      const normY = (ry + 0.26 * scale) / (0.52 * scale)
      const flare = 1 + Math.pow(1 - normY, 2) * 0.22
      const upturn = normY < 0.15 ? 0.08 * scale : 0
      rPos.setXYZ(i, rx * flare, ry + upturn, rz * flare)
    }
    roofGeo.computeVertexNormals()
    const roof = new THREE.Mesh(roofGeo, roofMat)
    roof.rotation.y = Math.PI / 4
    roof.position.y = y + h + 0.22 * scale
    roof.castShadow = true
    roof.receiveShadow = true
    g.add(roof)

    // Hanging lanterns on first tier eaves
    if (t === 0) {
      for (const sx of [-1, 1]) {
        const lantern = new THREE.Mesh(new THREE.SphereGeometry(0.09 * scale, 8, 8), lanternMat)
        lantern.position.set(sx * w * 0.55, y + h - 0.08 * scale, w * 0.55)
        g.add(lantern)
      }
    }
    y += h + 0.32 * scale
  }

  // Golden roof finial spire
  const finial = new THREE.Mesh(new THREE.CylinderGeometry(0.02 * scale, 0.09 * scale, 0.42 * scale, 8), goldMat)
  finial.position.y = y + 0.22 * scale
  g.add(finial)

  return g
}

/**
 * Realistic modern glass-curtain-wall skyscraper with stepped setbacks, illuminated office windows, and rooftop crown.
 */
function buildRealisticSkyscraper(height: number, width: number, accentHex: string): THREE.Group {
  const g = new THREE.Group()
  const curtain = getCurtainWallTextures(accentHex)

  const glassMat = new THREE.MeshStandardMaterial({
    map: curtain.map,
    emissiveMap: curtain.emissiveMap,
    emissive: '#ffffff',
    emissiveIntensity: 0.95,
    roughnessMap: curtain.roughnessMap,
    roughness: 0.28,
    metalness: 0.72,
    envMapIntensity: 1.5,
  })
  const trimMat = new THREE.MeshStandardMaterial({ color: '#1e293b', roughness: 0.35, metalness: 0.8 })
  const neonMat = new THREE.MeshStandardMaterial({
    color: accentHex,
    emissive: accentHex,
    emissiveIntensity: 1.8,
    roughness: 0.2,
  })

  // Podium base
  const podium = new THREE.Mesh(new THREE.BoxGeometry(width * 1.28, 0.36, width * 1.28), trimMat)
  podium.position.y = 0.18
  podium.castShadow = true
  podium.receiveShadow = true
  g.add(podium)

  // Main glass tower shaft
  const shaft = new THREE.Mesh(new THREE.BoxGeometry(width, height, width), glassMat)
  shaft.position.y = 0.36 + height / 2
  shaft.castShadow = true
  shaft.receiveShadow = true
  g.add(shaft)

  // Upper stepped setback crown
  const crownH = height * 0.28
  const crown = new THREE.Mesh(new THREE.BoxGeometry(width * 0.72, crownH, width * 0.72), glassMat)
  crown.position.y = 0.36 + height + crownH / 2
  crown.castShadow = true
  g.add(crown)

  // Illuminated rooftop rim + antenna spire
  const rim = new THREE.Mesh(new THREE.BoxGeometry(width * 0.76, 0.08, width * 0.76), neonMat)
  rim.position.y = 0.36 + height + crownH + 0.04
  g.add(rim)

  const spire = new THREE.Mesh(new THREE.CylinderGeometry(0.02, 0.045, 0.75, 6), trimMat)
  spire.position.y = 0.36 + height + crownH + 0.42
  g.add(spire)

  const beacon = new THREE.Mesh(new THREE.SphereGeometry(0.06, 8, 8), neonMat)
  beacon.position.y = 0.36 + height + crownH + 0.82
  g.add(beacon)

  return g
}

function buildReflectiveWaterPlane(width: number, depth: number, tint = '#2e6f73'): THREE.Mesh {
  const normalMap = getWaterNormalTexture()
  const water = new THREE.Mesh(
    new THREE.PlaneGeometry(width, depth),
    new THREE.MeshPhysicalMaterial({
      color: tint,
      normalMap,
      normalScale: new THREE.Vector2(0.45, 0.45),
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

// ==================== 5 REALISTIC BIOME THEMES ====================

const studyCourtyardTheme: BiomeTheme = {
  ...BIOME_METADATA['study-courtyard'],
  buildIslandMiniature(spec) {
    const g = buildSculptedFloatingIsland(spec.radius, getGrassTextures('lush'), '#5f9a66', 1.2)
    const villa = buildRealisticSongPavilion(1, 0.72, '#8b4513')
    villa.position.y = 0.12
    g.add(villa)
    addRealisticTree(g, -1.05, 0.65, '#3f8a4c', 0.85)
    addRealisticTree(g, 1.0, -0.55, '#529c59', 0.78)
    return g
  },
  buildContinentTerrain() {
    const g = buildSculptedContinent(11.5, getGrassTextures('lush'), '#5e9664', false, 1.2)
    const wood = getWoodPlankTextures()
    const deck = new THREE.Mesh(
      new THREE.BoxGeometry(8.6, 0.16, 6.8),
      new THREE.MeshStandardMaterial({ map: wood.map, bumpMap: wood.bumpMap, bumpScale: 0.05, roughness: 0.76 })
    )
    deck.position.y = 0.1
    deck.receiveShadow = true
    g.add(deck)

    // Small reflective courtyard garden pond
    const pond = buildReflectiveWaterPlane(3.2, 2.2, '#3a8085')
    pond.position.set(0, 0.19, 2.2)
    g.add(pond)

    const trees: [number, number, number, string][] = [
      [-7.4, -4.6, 1.35, '#3b8248'], [-8.1, 2.4, 1.15, '#4b9454'], [7.4, -4.0, 1.25, '#c97b36'],
      [6.9, 4.7, 1.3, '#3f8a4c'], [-3.4, -7.2, 1.15, '#559c5b'], [3.2, 7.1, 1.1, '#d98a3c'],
    ]
    trees.forEach(([x, z, s, c]) => addRealisticTree(g, x, z, c, s))
    return g
  },
  buildStructure(b) {
    const g = new THREE.Group()
    const s = b.scale ?? 1
    const wood = getWoodPlankTextures()
    const roof = getRoofTileTextures(b.role === 'hub' ? '#7c3f23' : '#355c54')
    const base = new THREE.Mesh(
      new THREE.BoxGeometry(2.2 * s, 1.25 * s, 1.85 * s),
      new THREE.MeshStandardMaterial({ color: '#f3ead9', roughness: 0.82 })
    )
    base.position.y = 0.62 * s
    base.castShadow = true
    base.receiveShadow = true
    g.add(base)

    // Warm backlit panoramic study glass windows
    const glass = new THREE.Mesh(
      new THREE.BoxGeometry(1.7 * s, 0.72 * s, 1.9 * s),
      new THREE.MeshStandardMaterial({
        color: '#ffe8b8',
        emissive: '#f59e0b',
        emissiveIntensity: 0.75,
        roughness: 0.15,
        metalness: 0.3,
      })
    )
    glass.position.y = 0.66 * s
    g.add(glass)

    // Wooden porch floor
    const porch = new THREE.Mesh(
      new THREE.BoxGeometry(2.6 * s, 0.12 * s, 2.3 * s),
      new THREE.MeshStandardMaterial({ map: wood.map, bumpMap: wood.bumpMap, bumpScale: 0.04, roughness: 0.78 })
    )
    porch.position.y = 0.06 * s
    porch.receiveShadow = true
    g.add(porch)

    const roofMesh = new THREE.Mesh(
      new THREE.ConeGeometry(1.9 * s, 0.9 * s, 4),
      new THREE.MeshStandardMaterial({ map: roof.map, bumpMap: roof.bumpMap, bumpScale: 0.08, roughness: 0.65 })
    )
    roofMesh.rotation.y = Math.PI / 4
    roofMesh.position.y = 1.68 * s
    roofMesh.castShadow = true
    g.add(roofMesh)
    return g
  },
}

const qingmingScrollTheme: BiomeTheme = {
  ...BIOME_METADATA['qingming-scroll'],
  buildIslandMiniature(spec) {
    const g = buildSculptedFloatingIsland(spec.radius, getGrassTextures('celadon'), '#c9be97', 4.7)
    const pagoda = buildRealisticSongPavilion(3, 0.64, '#294d46')
    pagoda.position.set(-0.2, 0.12, -0.25)
    g.add(pagoda)
    const stream = buildReflectiveWaterPlane(spec.radius * 1.5, 0.62, '#3a7a75')
    stream.position.set(0, 0.16, 0.65)
    stream.rotation.z = 0.18
    g.add(stream)
    addRealisticTree(g, 0.92, -0.35, '#467d62', 0.75)
    return g
  },
  buildContinentTerrain() {
    const g = buildSculptedContinent(11.8, getGrassTextures('celadon'), '#cfc49e', true, 4.7)

    // Reflective animated Bian River surface inside carved riverbed
    const water = buildReflectiveWaterPlane(23.2, 4.6, '#397c76')
    water.position.set(0, -0.18, 0.05)
    water.rotation.z = 0.14
    g.add(water)

    // Classic Arched Wooden Rainbow Bridge (虹桥)
    const wood = getWoodPlankTextures()
    const woodMat = new THREE.MeshStandardMaterial({ map: wood.map, bumpMap: wood.bumpMap, bumpScale: 0.06, roughness: 0.78 })
    const redMat = new THREE.MeshStandardMaterial({ color: '#9e261c', roughness: 0.55 })

    const bridgeGroup = new THREE.Group()
    bridgeGroup.position.set(0, 0.02, 0.05)
    const deckCurve = new THREE.Mesh(new THREE.BoxGeometry(2.3, 0.24, 4.4), woodMat)
    deckCurve.position.y = 0.45
    deckCurve.castShadow = true
    deckCurve.receiveShadow = true
    bridgeGroup.add(deckCurve)

    // Stone bridge abutments
    const abutMat = new THREE.MeshStandardMaterial({ color: '#b8ae99', roughness: 0.9 })
    for (const sz of [-2.1, 2.1]) {
      const abut = new THREE.Mesh(new THREE.BoxGeometry(2.5, 0.6, 0.75), abutMat)
      abut.position.set(0, 0.18, sz)
      bridgeGroup.add(abut)
    }
    // Crimson bridge balustrades & lantern posts
    for (const sx of [-1.08, 1.08]) {
      const rail = new THREE.Mesh(new THREE.BoxGeometry(0.12, 0.34, 4.4), redMat)
      rail.position.set(sx, 0.72, 0)
      bridgeGroup.add(rail)
      const postLantern = new THREE.Mesh(
        new THREE.SphereGeometry(0.11, 8, 8),
        new THREE.MeshStandardMaterial({ color: '#ffad54', emissive: '#ff7b1c', emissiveIntensity: 1.8 })
      )
      postLantern.position.set(sx, 1.0, 0)
      bridgeGroup.add(postLantern)
    }
    g.add(bridgeGroup)

    // Gliding Song-dynasty lantern boat on the river
    const boat = new THREE.Group()
    boat.name = 'animated-boat'
    const hull = new THREE.Mesh(new THREE.BoxGeometry(1.3, 0.2, 0.48), woodMat)
    const canopy = new THREE.Mesh(
      new THREE.CylinderGeometry(0.24, 0.24, 0.65, 8, 1, false, 0, Math.PI),
      new THREE.MeshStandardMaterial({ color: '#3b332b', roughness: 0.85 })
    )
    canopy.rotation.z = Math.PI / 2
    canopy.position.set(-0.08, 0.12, 0)
    const lantern = new THREE.Mesh(
      new THREE.SphereGeometry(0.13, 8, 8),
      new THREE.MeshStandardMaterial({ color: '#ffae42', emissive: '#ff6f00', emissiveIntensity: 2.2 })
    )
    lantern.position.set(0.45, 0.26, 0)
    boat.add(hull, canopy, lantern)
    boat.position.set(-4, -0.04, 0.6)
    g.add(boat)

    // Riverbank willows & pines
    const trees: [number, number, number][] = [
      [-6.8, -4.4, 1.2], [7.2, -4.8, 1.15], [-7.5, 4.5, 1.1], [6.8, 4.6, 1.2], [-2.5, -6.8, 1.05],
    ]
    trees.forEach(([x, z, s]) => addRealisticTree(g, x, z, '#457c63', s))
    return g
  },
  buildStructure(b) {
    const s = b.scale ?? 1
    const tiers = b.role === 'library' ? 3 : b.role === 'hub' ? 2 : 1
    const roofTint = b.role === 'portal' ? '#364552' : '#284d46'
    return buildRealisticSongPavilion(tiers, s, roofTint)
  },
}

const cyberMetropolisTheme: BiomeTheme = {
  ...BIOME_METADATA['cyber-metropolis'],
  buildIslandMiniature(spec) {
    const g = buildSculptedFloatingIsland(spec.radius, null, '#1a273e', 8.3 + spec.position[0])
    const count = Math.min(5, Math.max(2, spec.serviceCount || 3))
    for (let i = 0; i < count; i++) {
      const ang = (i / count) * Math.PI * 2
      const dist = count === 2 ? 0.5 : 0.72
      const h = 1.05 + ((i * 29) % 10) * 0.14
      const tower = buildRealisticSkyscraper(h, 0.44, i === 0 ? '#38bdf8' : '#f59e0b')
      tower.position.set(Math.cos(ang) * dist, 0.1, Math.sin(ang) * dist)
      g.add(tower)
    }
    if (spec.status === 'running') {
      const ring = new THREE.Mesh(
        new THREE.TorusGeometry(spec.radius * 0.88, 0.045, 8, 36),
        new THREE.MeshStandardMaterial({ color: '#fbbf24', emissive: '#f59e0b', emissiveIntensity: 1.8 })
      )
      ring.rotation.x = Math.PI / 2
      ring.position.y = 1.15
      ring.name = 'animated-scan-ring'
      g.add(ring)
    }
    return g
  },
  buildContinentTerrain() {
    const g = buildSculptedContinent(11.6, null, '#152033', false, 8.3)
    const grid = new THREE.GridHelper(18, 24, 0x38bdf8, 0x1e3a5f)
    grid.position.y = 0.06
    g.add(grid)

    const halo = new THREE.Mesh(
      new THREE.TorusGeometry(9.6, 0.06, 8, 64),
      new THREE.MeshStandardMaterial({ color: '#38bdf8', emissive: '#0ea5e9', emissiveIntensity: 1.5 })
    )
    halo.rotation.x = Math.PI / 2
    halo.position.y = 0.15
    g.add(halo)
    return g
  },
  buildStructure(b) {
    const s = b.scale ?? 1
    const h = (b.role === 'tower' ? 2.5 : b.role === 'beacon' ? 3.1 : 1.75) * s
    return buildRealisticSkyscraper(h, 1.35 * s, b.accent || '#38bdf8')
  },
}

const artisanForgeTheme: BiomeTheme = {
  ...BIOME_METADATA['artisan-forge'],
  buildIslandMiniature(spec) {
    const g = buildSculptedFloatingIsland(spec.radius, null, '#4d3e44', 11.4)
    const hall = new THREE.Mesh(
      new THREE.CylinderGeometry(0.75, 0.96, 0.85, 8),
      new THREE.MeshStandardMaterial({ color: '#3d3036', roughness: 0.72, metalness: 0.35 })
    )
    hall.position.y = 0.5
    hall.castShadow = true
    g.add(hall)
    const core = new THREE.Mesh(
      new THREE.OctahedronGeometry(0.38, 0),
      new THREE.MeshStandardMaterial({ color: '#fb7185', emissive: '#f43f5e', emissiveIntensity: 1.8, roughness: 0.15, metalness: 0.4 })
    )
    core.position.y = 1.48
    core.name = 'animated-crystal'
    g.add(core)
    return g
  },
  buildContinentTerrain() {
    const g = buildSculptedContinent(11.4, null, '#46383e', false, 11.4)
    const lavaCore = new THREE.Mesh(
      new THREE.CylinderGeometry(2.2, 2.6, 0.18, 24),
      new THREE.MeshStandardMaterial({ color: '#ff8a3d', emissive: '#ea580c', emissiveIntensity: 1.9, roughness: 0.25 })
    )
    lavaCore.position.y = 0.12
    g.add(lavaCore)
    return g
  },
  buildStructure(b) {
    const g = new THREE.Group()
    const s = b.scale ?? 1
    const accent = b.accent || '#fb7185'
    const basalt = new THREE.Mesh(
      new THREE.CylinderGeometry(1.15 * s, 1.45 * s, 1.35 * s, 8),
      new THREE.MeshStandardMaterial({ color: '#3b3036', roughness: 0.62, metalness: 0.45 })
    )
    basalt.position.y = 0.68 * s
    basalt.castShadow = true
    g.add(basalt)

    const band = new THREE.Mesh(
      new THREE.TorusGeometry(1.25 * s, 0.05 * s, 8, 28),
      new THREE.MeshStandardMaterial({ color: accent, emissive: accent, emissiveIntensity: 1.6 })
    )
    band.rotation.x = Math.PI / 2
    band.position.y = 1.2 * s
    g.add(band)

    const gem = new THREE.Mesh(
      new THREE.OctahedronGeometry(0.45 * s, 0),
      new THREE.MeshStandardMaterial({ color: accent, emissive: accent, emissiveIntensity: 1.6, roughness: 0.12, metalness: 0.4 })
    )
    gem.position.y = 2.15 * s
    gem.name = 'animated-crystal'
    g.add(gem)
    return g
  },
}

const observatoryTheme: BiomeTheme = {
  ...BIOME_METADATA.observatory,
  buildIslandMiniature(spec) {
    const g = buildSculptedFloatingIsland(spec.radius, null, '#2e3c52', 15.1)
    const base = new THREE.Mesh(
      new THREE.CylinderGeometry(0.75, 0.88, 0.65, 16),
      new THREE.MeshStandardMaterial({ color: '#475569', roughness: 0.42, metalness: 0.6 })
    )
    base.position.y = 0.42
    const dome = new THREE.Mesh(
      new THREE.SphereGeometry(0.74, 20, 12, 0, Math.PI * 2, 0, Math.PI / 2),
      new THREE.MeshStandardMaterial({ color: '#cbd5e1', roughness: 0.28, metalness: 0.72, envMapIntensity: 1.5 })
    )
    dome.position.y = 0.74
    const ring = new THREE.Mesh(
      new THREE.TorusGeometry(1.12, 0.04, 8, 36),
      new THREE.MeshStandardMaterial({ color: '#22d3ee', emissive: '#06b6d4', emissiveIntensity: 1.6 })
    )
    ring.rotation.set(Math.PI / 3, 0.25, 0)
    ring.position.y = 0.95
    ring.name = 'animated-scan-ring'
    g.add(base, dome, ring)
    return g
  },
  buildContinentTerrain() {
    const g = buildSculptedContinent(11.4, null, '#28364a', false, 15.1)
    for (const r of [4.2, 7.6]) {
      const ring = new THREE.Mesh(
        new THREE.TorusGeometry(r, 0.045, 8, 64),
        new THREE.MeshStandardMaterial({ color: '#38bdf8', emissive: '#0284c7', emissiveIntensity: 1.2, metalness: 0.5 })
      )
      ring.rotation.x = Math.PI / 2
      ring.position.y = 0.1
      g.add(ring)
    }
    return g
  },
  buildStructure(b) {
    const g = new THREE.Group()
    const s = b.scale ?? 1
    const accent = b.accent || '#22d3ee'
    const pillar = new THREE.Mesh(
      new THREE.CylinderGeometry(1.0 * s, 1.2 * s, 1.65 * s, 20),
      new THREE.MeshStandardMaterial({ color: '#334155', roughness: 0.4, metalness: 0.65 })
    )
    pillar.position.y = 0.82 * s
    pillar.castShadow = true
    g.add(pillar)

    const dome = new THREE.Mesh(
      new THREE.SphereGeometry(0.98 * s, 24, 14, 0, Math.PI * 2, 0, Math.PI / 2),
      new THREE.MeshStandardMaterial({ color: '#e2e8f0', roughness: 0.24, metalness: 0.78, envMapIntensity: 1.6 })
    )
    dome.position.y = 1.65 * s
    dome.castShadow = true
    g.add(dome)

    const slit = new THREE.Mesh(
      new THREE.BoxGeometry(0.24 * s, 0.72 * s, 0.6 * s),
      new THREE.MeshStandardMaterial({ color: '#0f172a', roughness: 0.2, metalness: 0.8 })
    )
    slit.position.set(0, 2.15 * s, 0.68 * s)
    g.add(slit)

    const ring = new THREE.Mesh(
      new THREE.TorusGeometry(1.32 * s, 0.04 * s, 8, 36),
      new THREE.MeshStandardMaterial({ color: accent, emissive: accent, emissiveIntensity: 1.6 })
    )
    ring.rotation.set(Math.PI / 3, 0.2, 0)
    ring.position.y = 1.9 * s
    ring.name = 'animated-scan-ring'
    g.add(ring)
    return g
  },
}

const THEMES: Record<BiomeId, BiomeTheme> = {
  'study-courtyard': studyCourtyardTheme,
  'qingming-scroll': qingmingScrollTheme,
  'cyber-metropolis': cyberMetropolisTheme,
  'artisan-forge': artisanForgeTheme,
  observatory: observatoryTheme,
}

export function getBiomeTheme(id: BiomeId): BiomeTheme {
  return THEMES[id] ?? cyberMetropolisTheme
}
