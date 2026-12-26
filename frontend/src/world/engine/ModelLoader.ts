import * as THREE from 'three'
import { GLTFLoader, type GLTF } from 'three/examples/jsm/loaders/GLTFLoader.js'
import { DRACOLoader } from 'three/examples/jsm/loaders/DRACOLoader.js'

export interface ModelSlotEntry {
  url: string
  scale?: number
  rotationY?: number
  offsetY?: number
}

export type ModelManifest = Record<string, ModelSlotEntry>

interface CachedGltf {
  scene: THREE.Group
  animations: THREE.AnimationClip[]
}

const MANIFEST_URL = '/admin/models/manifest.json'
const loader = new GLTFLoader()
const draco = new DRACOLoader()
draco.setDecoderPath('/admin/models/draco/')
loader.setDRACOLoader(draco)

let manifestPromise: Promise<ModelManifest> | null = null
const urlCache = new Map<string, Promise<CachedGltf | null>>()
const activeMixers = new Set<THREE.AnimationMixer>()

export function tickModelMixers(dt: number) {
  for (const mixer of activeMixers) {
    mixer.update(dt)
  }
}

export function clearModelMixers() {
  for (const mixer of activeMixers) {
    mixer.stopAllAction()
  }
  activeMixers.clear()
}

export function loadModelManifest(): Promise<ModelManifest> {
  if (manifestPromise) return manifestPromise
  manifestPromise = fetch(MANIFEST_URL)
    .then(async res => {
      if (!res.ok) return {}
      const data = await res.json()
      return data && typeof data === 'object' ? (data as ModelManifest) : {}
    })
    .catch(() => ({}))
  return manifestPromise
}

function normalizeModel(scene: THREE.Group, targetSize: number, entry: ModelSlotEntry): THREE.Group {
  const wrapper = new THREE.Group()
  const box = new THREE.Box3().setFromObject(scene)
  const size = new THREE.Vector3()
  const center = new THREE.Vector3()
  box.getSize(size)
  box.getCenter(center)

  const maxDim = Math.max(size.x, size.y, size.z, 0.001)
  const autoScale = (targetSize / maxDim) * (entry.scale ?? 1)
  scene.scale.setScalar(autoScale)
  scene.position.set(
    -center.x * autoScale,
    -box.min.y * autoScale + (entry.offsetY ?? 0),
    -center.z * autoScale
  )
  if (entry.rotationY) scene.rotation.y = entry.rotationY

  scene.traverse(child => {
    const mesh = child as THREE.Mesh
    if (mesh.isMesh) {
      mesh.castShadow = true
      mesh.receiveShadow = true
    }
  })

  wrapper.add(scene)
  return wrapper
}

function loadGltfByUrl(url: string): Promise<CachedGltf | null> {
  let pending = urlCache.get(url)
  if (!pending) {
    pending = new Promise<CachedGltf | null>(resolve => {
      loader.load(
        url,
        (gltf: GLTF) => resolve({ scene: gltf.scene, animations: gltf.animations || [] }),
        undefined,
        () => resolve(null)
      )
    })
    urlCache.set(url, pending)
  }
  return pending
}

/**
 * Loads a configured .glb/.gltf asset for a named slot and swaps it into `container`,
 * automatically playing embedded animations if present.
 */
export async function attachOptionalGlbModel(
  slotName: string,
  container: THREE.Group,
  targetSize: number
): Promise<boolean> {
  const manifest = await loadModelManifest()
  const entry = manifest[slotName]
  if (!entry?.url) return false

  const cached = await loadGltfByUrl(entry.url)
  if (!cached || !container.parent) return false

  const clonedScene = cached.scene.clone(true)
  const normalized = normalizeModel(clonedScene, targetSize, entry)
  container.clear()
  container.add(normalized)

  if (cached.animations.length > 0) {
    const mixer = new THREE.AnimationMixer(clonedScene)
    for (const clip of cached.animations) {
      mixer.clipAction(clip).play()
    }
    activeMixers.add(mixer)
  }
  return true
}
