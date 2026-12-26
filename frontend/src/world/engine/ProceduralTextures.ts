import * as THREE from 'three'

export interface PBRTextureSet {
  map: THREE.CanvasTexture
  bumpMap?: THREE.CanvasTexture
  roughnessMap?: THREE.CanvasTexture
  emissiveMap?: THREE.CanvasTexture
  normalMap?: THREE.CanvasTexture
}

const cache = new Map<string, PBRTextureSet>()

function hash2(x: number, y: number): number {
  const n = Math.sin(x * 127.1 + y * 311.7) * 43758.5453123
  return n - Math.floor(n)
}

export function fbm2(x: number, y: number, octaves = 4): number {
  let value = 0
  let amp = 0.5
  let freq = 1
  for (let i = 0; i < octaves; i++) {
    const ix = Math.floor(x * freq)
    const iy = Math.floor(y * freq)
    const fx = x * freq - ix
    const fy = y * freq - iy
    const ux = fx * fx * (3 - 2 * fx)
    const uy = fy * fy * (3 - 2 * fy)
    const a = hash2(ix, iy)
    const b = hash2(ix + 1, iy)
    const c = hash2(ix, iy + 1)
    const d = hash2(ix + 1, iy + 1)
    const nx = a + (b - a) * ux + (c - a) * uy + (a - b - c + d) * ux * uy
    value += nx * amp
    freq *= 2.02
    amp *= 0.5
  }
  return value
}

function makeCanvas(size = 256): [HTMLCanvasElement, CanvasRenderingContext2D] {
  const canvas = document.createElement('canvas')
  canvas.width = size
  canvas.height = size
  const ctx = canvas.getContext('2d')!
  return [canvas, ctx]
}

function finalizeTexture(canvas: HTMLCanvasElement, repeatX: number, repeatY: number, isColor = true): THREE.CanvasTexture {
  const tex = new THREE.CanvasTexture(canvas)
  tex.wrapS = THREE.RepeatWrapping
  tex.wrapT = THREE.RepeatWrapping
  tex.repeat.set(repeatX, repeatY)
  tex.anisotropy = 4
  if (isColor) tex.colorSpace = THREE.SRGBColorSpace
  tex.needsUpdate = true
  return tex
}

export function getCliffRockTextures(): PBRTextureSet {
  const key = 'cliff-rock'
  if (cache.has(key)) return cache.get(key)!
  const size = 256
  const [cCol, ctxC] = makeCanvas(size)
  const [cBump, ctxB] = makeCanvas(size)
  const imgC = ctxC.createImageData(size, size)
  const imgB = ctxB.createImageData(size, size)

  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const u = x / size
      const v = y / size
      const strata = Math.sin(v * 26 + fbm2(u * 6, v * 6, 3) * 3.2) * 0.5 + 0.5
      const grain = fbm2(u * 14, v * 14, 4)
      const h = strata * 0.45 + grain * 0.55
      const idx = (y * size + x) * 4
      imgC.data[idx] = Math.floor(72 + h * 68)
      imgC.data[idx + 1] = Math.floor(68 + h * 62)
      imgC.data[idx + 2] = Math.floor(66 + h * 56)
      imgC.data[idx + 3] = 255
      const bv = Math.floor(h * 255)
      imgB.data[idx] = bv
      imgB.data[idx + 1] = bv
      imgB.data[idx + 2] = bv
      imgB.data[idx + 3] = 255
    }
  }
  ctxC.putImageData(imgC, 0, 0)
  ctxB.putImageData(imgB, 0, 0)

  const set: PBRTextureSet = {
    map: finalizeTexture(cCol, 2, 2, true),
    bumpMap: finalizeTexture(cBump, 2, 2, false),
  }
  cache.set(key, set)
  return set
}

export function getGrassTextures(tint: 'lush' | 'celadon' = 'lush'): PBRTextureSet {
  const key = `grass-${tint}`
  if (cache.has(key)) return cache.get(key)!
  const size = 256
  const [cCol, ctxC] = makeCanvas(size)
  const [cBump, ctxB] = makeCanvas(size)
  const imgC = ctxC.createImageData(size, size)
  const imgB = ctxB.createImageData(size, size)

  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const u = x / size
      const v = y / size
      const n1 = fbm2(u * 10, v * 10, 4)
      const micro = hash2(x, y) * 0.16
      const h = Math.min(1, n1 * 0.85 + micro)
      const idx = (y * size + x) * 4
      if (tint === 'celadon') {
        imgC.data[idx] = Math.floor(136 + h * 58)
        imgC.data[idx + 1] = Math.floor(148 + h * 52)
        imgC.data[idx + 2] = Math.floor(108 + h * 40)
      } else {
        imgC.data[idx] = Math.floor(62 + h * 58)
        imgC.data[idx + 1] = Math.floor(108 + h * 68)
        imgC.data[idx + 2] = Math.floor(58 + h * 40)
      }
      imgC.data[idx + 3] = 255
      const bv = Math.floor(h * 255)
      imgB.data[idx] = bv
      imgB.data[idx + 1] = bv
      imgB.data[idx + 2] = bv
      imgB.data[idx + 3] = 255
    }
  }
  ctxC.putImageData(imgC, 0, 0)
  ctxB.putImageData(imgB, 0, 0)

  const set: PBRTextureSet = {
    map: finalizeTexture(cCol, 4, 4, true),
    bumpMap: finalizeTexture(cBump, 4, 4, false),
  }
  cache.set(key, set)
  return set
}

export function getRoofTileTextures(colorHex = '#2f4f4b'): PBRTextureSet {
  const key = `roof-${colorHex}`
  if (cache.has(key)) return cache.get(key)!
  const size = 256
  const [cCol, ctxC] = makeCanvas(size)
  const [cBump, ctxB] = makeCanvas(size)

  ctxC.fillStyle = colorHex
  ctxC.fillRect(0, 0, size, size)
  ctxB.fillStyle = '#555555'
  ctxB.fillRect(0, 0, size, size)

  const rows = 12
  const cols = 10
  const rw = size / cols
  const rh = size / rows
  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      const x = c * rw
      const y = r * rh
      const gradC = ctxC.createLinearGradient(x, y, x + rw, y)
      gradC.addColorStop(0, 'rgba(0,0,0,0.32)')
      gradC.addColorStop(0.5, 'rgba(255,255,255,0.12)')
      gradC.addColorStop(1, 'rgba(0,0,0,0.35)')
      ctxC.fillStyle = gradC
      ctxC.fillRect(x, y, rw, rh - 1)
      ctxC.fillStyle = 'rgba(0,0,0,0.4)'
      ctxC.fillRect(x, y + rh - 2, rw, 2)

      const gradB = ctxB.createLinearGradient(x, y, x + rw, y)
      gradB.addColorStop(0, '#222')
      gradB.addColorStop(0.5, '#eee')
      gradB.addColorStop(1, '#222')
      ctxB.fillStyle = gradB
      ctxB.fillRect(x, y, rw, rh - 1)
    }
  }

  const set: PBRTextureSet = {
    map: finalizeTexture(cCol, 2, 2, true),
    bumpMap: finalizeTexture(cBump, 2, 2, false),
  }
  cache.set(key, set)
  return set
}

export function getCurtainWallTextures(accentHex = '#38bdf8'): PBRTextureSet {
  const key = `curtain-${accentHex}`
  if (cache.has(key)) return cache.get(key)!
  const size = 256
  const [cCol, ctxC] = makeCanvas(size)
  const [cEmi, ctxE] = makeCanvas(size)
  const [cRough, ctxR] = makeCanvas(size)

  ctxC.fillStyle = '#0e1828'
  ctxC.fillRect(0, 0, size, size)
  ctxE.fillStyle = '#000000'
  ctxE.fillRect(0, 0, size, size)
  ctxR.fillStyle = '#282828'
  ctxR.fillRect(0, 0, size, size)

  const floors = 16
  const bays = 8
  const fw = size / bays
  const fh = size / floors

  for (let f = 0; f < floors; f++) {
    for (let b = 0; b < bays; b++) {
      const rnd = hash2(b * 3.1 + 7, f * 5.7 + 13)
      const lit = rnd > 0.56
      const x = b * fw + 2
      const y = f * fh + 2
      const w = fw - 4
      const h = fh - 4
      // Glass pane
      ctxC.fillStyle = lit ? '#2d4b6e' : '#15253d'
      ctxC.fillRect(x, y, w, h)
      // Emissive window light
      if (lit) {
        ctxE.fillStyle = rnd > 0.85 ? accentHex : '#ffe4b5'
        ctxE.globalAlpha = 0.45 + (rnd - 0.56) * 1.1
        ctxE.fillRect(x + 1, y + 1, w - 2, h - 2)
        ctxE.globalAlpha = 1
      }
      // Smooth glass vs rough mullions
      ctxR.fillStyle = '#181818'
      ctxR.fillRect(x, y, w, h)
    }
    // Floor spandrel band
    ctxC.fillStyle = '#1e293b'
    ctxC.fillRect(0, f * fh, size, 3)
    ctxR.fillStyle = '#b0b0b0'
    ctxR.fillRect(0, f * fh, size, 3)
  }

  const set: PBRTextureSet = {
    map: finalizeTexture(cCol, 1, 2, true),
    emissiveMap: finalizeTexture(cEmi, 1, 2, true),
    roughnessMap: finalizeTexture(cRough, 1, 2, false),
  }
  cache.set(key, set)
  return set
}

export function getWoodPlankTextures(): PBRTextureSet {
  const key = 'wood-planks'
  if (cache.has(key)) return cache.get(key)!
  const size = 256
  const [cCol, ctxC] = makeCanvas(size)
  const [cBump, ctxB] = makeCanvas(size)
  ctxC.fillStyle = '#9c734b'
  ctxC.fillRect(0, 0, size, size)
  ctxB.fillStyle = '#888'
  ctxB.fillRect(0, 0, size, size)

  const planks = 8
  const ph = size / planks
  for (let p = 0; p < planks; p++) {
    const y = p * ph
    const shade = (hash2(p, 1.3) - 0.5) * 24
    ctxC.fillStyle = `rgb(${156 + shade}, ${114 + shade * 0.8}, ${74 + shade * 0.6})`
    ctxC.fillRect(0, y, size, ph - 1)
    ctxC.fillStyle = 'rgba(42,24,10,0.55)'
    ctxC.fillRect(0, y + ph - 2, size, 2)
    ctxB.fillStyle = '#222'
    ctxB.fillRect(0, y + ph - 2, size, 2)
    for (let g = 0; g < 18; g++) {
      ctxC.fillStyle = 'rgba(65,40,18,0.12)'
      ctxC.fillRect(0, y + hash2(p, g) * ph, size, 1)
    }
  }

  const set: PBRTextureSet = {
    map: finalizeTexture(cCol, 3, 3, true),
    bumpMap: finalizeTexture(cBump, 3, 3, false),
  }
  cache.set(key, set)
  return set
}

export function getWaterNormalTexture(): THREE.CanvasTexture {
  const key = 'water-normal'
  if (cache.has(key)) return cache.get(key)!.normalMap!
  const size = 256
  const [canvas, ctx] = makeCanvas(size)
  const img = ctx.createImageData(size, size)

  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const u = x / size
      const v = y / size
      const e = 1 / size
      const hL = fbm2((u - e) * 10, v * 10, 4)
      const hR = fbm2((u + e) * 10, v * 10, 4)
      const hD = fbm2(u * 10, (v - e) * 10, 4)
      const hU = fbm2(u * 10, (v + e) * 10, 4)
      const dx = (hL - hR) * 3.4
      const dy = (hD - hU) * 3.4
      const dz = 1.0
      const len = Math.hypot(dx, dy, dz)
      const idx = (y * size + x) * 4
      img.data[idx] = Math.floor(((dx / len) * 0.5 + 0.5) * 255)
      img.data[idx + 1] = Math.floor(((dy / len) * 0.5 + 0.5) * 255)
      img.data[idx + 2] = Math.floor(((dz / len) * 0.5 + 0.5) * 255)
      img.data[idx + 3] = 255
    }
  }
  ctx.putImageData(img, 0, 0)
  const normalMap = finalizeTexture(canvas, 4, 4, false)
  cache.set(key, { map: normalMap, normalMap })
  return normalMap
}

export function getSoftCloudTexture(): THREE.CanvasTexture {
  const key = 'soft-cloud'
  if (cache.has(key)) return cache.get(key)!.map
  const size = 256
  const [canvas, ctx] = makeCanvas(size)
  const grad = ctx.createRadialGradient(size / 2, size / 2, 16, size / 2, size / 2, size / 2)
  grad.addColorStop(0, 'rgba(255, 250, 244, 0.72)')
  grad.addColorStop(0.45, 'rgba(255, 245, 236, 0.34)')
  grad.addColorStop(1, 'rgba(255, 245, 236, 0)')
  ctx.fillStyle = grad
  ctx.fillRect(0, 0, size, size)
  const map = new THREE.CanvasTexture(canvas)
  map.colorSpace = THREE.SRGBColorSpace
  cache.set(key, { map })
  return map
}
