import type * as THREE from 'three'

export type BiomeId =
  | 'study-courtyard'
  | 'qingming-scroll'
  | 'cyber-metropolis'
  | 'artisan-forge'
  | 'observatory'

export type IslandKind = 'personal' | 'wiki' | 'project' | 'skills' | 'system'

export interface BiomePalette {
  skyTop: string
  skyBottom: string
  fogColor: string
  fogDensity: number
  ambientColor: string
  sunColor: string
  groundTop: string
  groundSide: string
  accent: string
  accentSecondary: string
  labelTheme: 'light' | 'dark'
}

export interface IslandSpec {
  id: string
  kind: IslandKind
  name: string
  subtitle: string
  defaultBiome: BiomeId
  workspaceId?: string
  position: [number, number, number]
  radius: number
  status?: 'ready' | 'running' | 'stale' | 'paused' | 'not_indexed'
  badgeCount?: number
  serviceCount?: number
  knowledgeCount?: number
  prosperity?: number
  services?: { service_id: string; name: string; path: string; type: string }[]
}

export interface WorldDrawerTarget {
  section:
    | 'personal'
    | 'projects'
    | 'jobs'
    | 'traces'
    | 'document'
    | 'wiki'
    | 'wiki-sources'
    | 'memory'
    | 'governance'
    | 'skills'
    | 'models'
    | 'credentials'
  title: string
  subtitle?: string
  workspace?: string
  personalView?: 'today' | 'records' | 'reviews' | 'candidates'
}

export interface ContinentBuildingSpec {
  id: string
  name: string
  subtitle: string
  role: 'hub' | 'library' | 'tower' | 'workshop' | 'portal' | 'beacon' | 'garden'
  position: [number, number, number]
  scale?: number
  accent?: string
  drawer: WorldDrawerTarget
}

export interface ProjectedLabel {
  id: string
  name: string
  subtitle: string
  x: number
  y: number
  visible: boolean
  accent: string
  labelTheme: 'light' | 'dark'
  badgeCount?: number
  status?: string
  hovered?: boolean
}

export interface PickableAnchor {
  id: string
  name: string
  subtitle: string
  accent: string
  labelTheme: 'light' | 'dark'
  badgeCount?: number
  status?: string
  object: THREE.Object3D
  labelOffsetY: number
  onSelect: () => void
}

export interface BiomeTheme {
  id: BiomeId
  name: string
  shortName: string
  tagline: string
  palette: BiomePalette
  buildIslandMiniature(spec: IslandSpec): THREE.Group
  buildContinentTerrain(spec: IslandSpec): THREE.Group
  buildStructure(building: ContinentBuildingSpec): THREE.Group
}
