import type { BiomeId, BiomePalette } from './types'

export const BIOME_STORAGE_KEY = 'mc.world.biomes.v1'

export interface BiomeMetadata {
  id: BiomeId
  name: string
  shortName: string
  tagline: string
  palette: BiomePalette
}

export const BIOME_METADATA: Record<BiomeId, BiomeMetadata> = {
  'study-courtyard': {
    id: 'study-courtyard',
    name: '温馨微缩书房庭院',
    shortName: '微缩书房',
    tagline: '暖木、绿植与暖金灯光，适合个人空间与日常记录',
    palette: {
      skyTop: '#1f2937',
      skyBottom: '#6b5b53',
      fogColor: '#2d3340',
      fogDensity: 0.012,
      ambientColor: '#fff5e4',
      sunColor: '#ffd89b',
      groundTop: '#7cb57e',
      groundSide: '#8c6d53',
      accent: '#34d399',
      accentSecondary: '#f59e0b',
      labelTheme: 'dark',
    },
  },
  'qingming-scroll': {
    id: 'qingming-scroll',
    name: '清明上河图 · 青绿山水',
    shortName: '华夏古风',
    tagline: '宣纸暖金、青绿远山、汴河虹桥与飞檐藏书阁',
    palette: {
      skyTop: '#d8ceb4',
      skyBottom: '#efe6cf',
      fogColor: '#e5dac0',
      fogDensity: 0.011,
      ambientColor: '#fff8e8',
      sunColor: '#ffe7b8',
      groundTop: '#d3c79e',
      groundSide: '#9e8d67',
      accent: '#b91c1c',
      accentSecondary: '#0f766e',
      labelTheme: 'light',
    },
  },
  'cyber-metropolis': {
    id: 'cyber-metropolis',
    name: '赛博都市 · 神经星图',
    shortName: '赛博星图',
    tagline: '深空蓝黑、发光数据塔与高架光桥，突出微服务拓扑',
    palette: {
      skyTop: '#060a16',
      skyBottom: '#13203d',
      fogColor: '#0b1224',
      fogDensity: 0.013,
      ambientColor: '#a5c8ff',
      sunColor: '#67e8f9',
      groundTop: '#16233b',
      groundSide: '#0d1526',
      accent: '#38bdf8',
      accentSecondary: '#fbbf24',
      labelTheme: 'dark',
    },
  },
  'artisan-forge': {
    id: 'artisan-forge',
    name: '百工锻造大陆',
    shortName: '百工锻造',
    tagline: '暖岩高台、熔金炉火与浮空晶体，呈现 Skill 演进',
    palette: {
      skyTop: '#1d1424',
      skyBottom: '#572a36',
      fogColor: '#2a1826',
      fogDensity: 0.012,
      ambientColor: '#ffd6cc',
      sunColor: '#fb923c',
      groundTop: '#5c4b51',
      groundSide: '#362a31',
      accent: '#fb7185',
      accentSecondary: '#fbbf24',
      labelTheme: 'dark',
    },
  },
  observatory: {
    id: 'observatory',
    name: '精密天文台 · 控制中枢',
    shortName: '天文观测',
    tagline: '星轨仪环与透明机柜呼吸灯，一览任务与调用流',
    palette: {
      skyTop: '#0d1526',
      skyBottom: '#233554',
      fogColor: '#131f36',
      fogDensity: 0.012,
      ambientColor: '#dbeafe',
      sunColor: '#93c5fd',
      groundTop: '#334155',
      groundSide: '#1e293b',
      accent: '#22d3ee',
      accentSecondary: '#a78bfa',
      labelTheme: 'dark',
    },
  },
}

export const BIOME_LIST: BiomeMetadata[] = Object.values(BIOME_METADATA)

export function isBiomeId(value: string | null | undefined): value is BiomeId {
  return Boolean(value && Object.prototype.hasOwnProperty.call(BIOME_METADATA, value))
}

export function readCustomBiomes(): Record<string, BiomeId> {
  try {
    const raw = globalThis.localStorage?.getItem(BIOME_STORAGE_KEY)
    if (!raw) return {}
    const parsed = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object') return {}
    const out: Record<string, BiomeId> = {}
    for (const [k, v] of Object.entries(parsed)) {
      if (typeof v === 'string' && isBiomeId(v)) out[k] = v
    }
    return out
  } catch {
    return {}
  }
}

export function saveCustomBiome(islandId: string, biome: BiomeId): boolean {
  try {
    const current = readCustomBiomes()
    current[islandId] = biome
    globalThis.localStorage?.setItem(BIOME_STORAGE_KEY, JSON.stringify(current))
    return true
  } catch {
    return false
  }
}

export function resolveIslandBiome(islandId: string, defaultBiome: BiomeId): BiomeId {
  const custom = readCustomBiomes()[islandId]
  return custom && isBiomeId(custom) ? custom : defaultBiome
}
