import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { Sky } from 'three/examples/jsm/objects/Sky.js'
import { EffectComposer } from 'three/examples/jsm/postprocessing/EffectComposer.js'
import { RenderPass } from 'three/examples/jsm/postprocessing/RenderPass.js'
import { UnrealBloomPass } from 'three/examples/jsm/postprocessing/UnrealBloomPass.js'
import { OutputPass } from 'three/examples/jsm/postprocessing/OutputPass.js'
import { applyAstralMeridianState, ASTRAL_NIGHT_SKY, CELADON_DAY_SKY } from '../biomes/celadonAstral'
import { clearModelMixers, tickModelMixers } from './ModelLoader'
import type { PickableAnchor, ProjectedLabel } from '../biomes/types'

export interface SkyPreset {
  elevation: number
  azimuth: number
  turbidity: number
  rayleigh: number
  mieCoefficient: number
  mieDirectionalG: number
  exposure: number
  fogColor: string
  fogDensity: number
  ambientColor: string
  ambientIntensity: number
  sunColor: string
  sunIntensity: number
  bloomStrength: number
  bloomThreshold: number
}

interface CameraTween {
  startPos: THREE.Vector3
  endPos: THREE.Vector3
  startTarget: THREE.Vector3
  endTarget: THREE.Vector3
  elapsed: number
  duration: number
}

export interface WorldEngineCallbacks {
  onLabels(labels: ProjectedLabel[]): void
  onHover(id: string | null): void
  onContextLost(): void
  onBackgroundClick?: () => void
}

export class WorldEngine {
  readonly scene = new THREE.Scene()
  readonly camera: THREE.PerspectiveCamera
  readonly renderer: THREE.WebGLRenderer
  readonly controls: OrbitControls

  private container: HTMLElement
  private callbacks: WorldEngineCallbacks
  private rootGroup = new THREE.Group()
  private sky: Sky
  private pmremGenerator: THREE.PMREMGenerator
  private envRT: THREE.WebGLRenderTarget | null = null
  private composer: EffectComposer
  private bloomPass: UnrealBloomPass

  private ambientLight: THREE.AmbientLight
  private sunLight: THREE.DirectionalLight
  private fillLight: THREE.DirectionalLight
  private hemiLight: THREE.HemisphereLight

  private anchors: PickableAnchor[] = []
  private tickHandlers: ((dt: number, elapsed: number) => void)[] = []
  private raycaster = new THREE.Raycaster()
  private pointer = new THREE.Vector2()
  private tempVec = new THREE.Vector3()

  private rafId = 0
  private lastTs = 0
  private elapsed = 0
  private paused = false
  private disposed = false
  private hoveredId: string | null = null
  private pointerDownPos = { x: 0, y: 0 }
  private tween: CameraTween | null = null
  private resizeObserver: ResizeObserver

  constructor(container: HTMLElement, callbacks: WorldEngineCallbacks) {
    this.container = container
    this.callbacks = callbacks

    const w = Math.max(1, container.clientWidth)
    const h = Math.max(1, container.clientHeight)

    this.camera = new THREE.PerspectiveCamera(42, w / h, 0.2, 420)
    this.camera.position.set(0, 14, 22)

    this.renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' })
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    this.renderer.setSize(w, h)
    this.renderer.shadowMap.enabled = true
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping
    this.renderer.toneMappingExposure = 1.0
    this.renderer.outputColorSpace = THREE.SRGBColorSpace
    container.appendChild(this.renderer.domElement)

    // Physical atmospheric sky + PMREM environment reflections
    this.sky = new Sky()
    this.sky.scale.setScalar(320)
    this.scene.add(this.sky)
    this.pmremGenerator = new THREE.PMREMGenerator(this.renderer)
    this.pmremGenerator.compileEquirectangularShader()

    // Post-processing: Render -> Selective Bloom -> ACES Output
    this.composer = new EffectComposer(this.renderer)
    this.composer.addPass(new RenderPass(this.scene, this.camera))
    this.bloomPass = new UnrealBloomPass(new THREE.Vector2(w, h), 0.32, 0.45, 0.86)
    this.composer.addPass(this.bloomPass)
    this.composer.addPass(new OutputPass())

    this.controls = new OrbitControls(this.camera, this.renderer.domElement)
    this.controls.enableDamping = true
    this.controls.dampingFactor = 0.06
    this.controls.maxPolarAngle = Math.PI * 0.47
    this.controls.minPolarAngle = 0.18
    this.controls.minDistance = 6.5
    this.controls.maxDistance = 54

    this.ambientLight = new THREE.AmbientLight('#ffffff', 0.42)
    this.hemiLight = new THREE.HemisphereLight('#dbeafe', '#334155', 0.55)
    this.sunLight = new THREE.DirectionalLight('#fff5e0', 2.2)
    this.sunLight.position.set(22, 28, 16)
    this.sunLight.castShadow = true
    this.sunLight.shadow.mapSize.set(2048, 2048)
    this.sunLight.shadow.camera.near = 2
    this.sunLight.shadow.camera.far = 90
    this.sunLight.shadow.bias = -0.0004
    this.sunLight.shadow.normalBias = 0.03
    const d = 24
    this.sunLight.shadow.camera.left = -d
    this.sunLight.shadow.camera.right = d
    this.sunLight.shadow.camera.top = d
    this.sunLight.shadow.camera.bottom = -d

    this.fillLight = new THREE.DirectionalLight('#93c5fd', 0.45)
    this.fillLight.position.set(-18, 10, -14)

    this.scene.add(this.ambientLight, this.hemiLight, this.sunLight, this.fillLight, this.rootGroup)

    this.renderer.domElement.addEventListener('pointerdown', this.handlePointerDown)
    this.renderer.domElement.addEventListener('pointermove', this.handlePointerMove)
    this.renderer.domElement.addEventListener('pointerup', this.handlePointerUp)
    this.renderer.domElement.addEventListener('webglcontextlost', this.handleContextLost)
    document.addEventListener('visibilitychange', this.handleVisibility)

    this.resizeObserver = new ResizeObserver(() => this.resize())
    this.resizeObserver.observe(container)

    this.lastTs = performance.now()
    this.loop(this.lastTs)
  }

  applySkyPreset(preset: SkyPreset) {
    const uniforms = this.sky.material.uniforms
    uniforms['turbidity'].value = preset.turbidity
    uniforms['rayleigh'].value = preset.rayleigh
    uniforms['mieCoefficient'].value = preset.mieCoefficient
    uniforms['mieDirectionalG'].value = preset.mieDirectionalG

    const phi = THREE.MathUtils.degToRad(90 - preset.elevation)
    const theta = THREE.MathUtils.degToRad(preset.azimuth)
    const sunDir = new THREE.Vector3().setFromSphericalCoords(1, phi, theta)
    uniforms['sunPosition'].value.copy(sunDir)

    this.sunLight.position.copy(sunDir).multiplyScalar(36)
    this.sunLight.color.set(preset.sunColor)
    this.sunLight.intensity = preset.sunIntensity

    this.ambientLight.color.set(preset.ambientColor)
    this.ambientLight.intensity = preset.ambientIntensity
    this.renderer.toneMappingExposure = preset.exposure
    this.scene.fog = new THREE.FogExp2(preset.fogColor, preset.fogDensity)

    this.bloomPass.strength = preset.bloomStrength
    this.bloomPass.threshold = preset.bloomThreshold

    // Bake sky into PMREM environment map for realistic glass/metal/water reflections
    if (this.envRT) this.envRT.dispose()
    const envScene = new THREE.Scene()
    const envSky = new Sky()
    envSky.scale.setScalar(100)
    const eu = envSky.material.uniforms
    eu['turbidity'].value = preset.turbidity
    eu['rayleigh'].value = preset.rayleigh
    eu['mieCoefficient'].value = preset.mieCoefficient
    eu['mieDirectionalG'].value = preset.mieDirectionalG
    eu['sunPosition'].value.copy(sunDir)
    envScene.add(envSky)
    this.envRT = this.pmremGenerator.fromScene(envScene, 0.04)
    this.scene.environment = this.envRT.texture
    envSky.geometry.dispose()
    envSky.material.dispose()
  }

  clearContent() {
    clearModelMixers()
    this.anchors = []
    this.tickHandlers = []
    this.hoveredId = null
    this.disposeObject(this.rootGroup)
    this.rootGroup.clear()
  }

  addContent(object: THREE.Object3D) {
    this.rootGroup.add(object)
  }

  setAstralMode(astral: boolean) {
    this.applySkyPreset(astral ? ASTRAL_NIGHT_SKY : CELADON_DAY_SKY)
    applyAstralMeridianState(this.rootGroup, astral)
  }

  registerAnchors(anchors: PickableAnchor[]) {
    this.anchors = anchors
  }

  onTick(handler: (dt: number, elapsed: number) => void) {
    this.tickHandlers.push(handler)
  }

  flyTo(position: [number, number, number], target: [number, number, number], duration = 0.65) {
    const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    if (reduced || duration <= 0) {
      this.camera.position.set(...position)
      this.controls.target.set(...target)
      this.controls.update()
      this.tween = null
      return
    }
    this.tween = {
      startPos: this.camera.position.clone(),
      endPos: new THREE.Vector3(...position),
      startTarget: this.controls.target.clone(),
      endTarget: new THREE.Vector3(...target),
      elapsed: 0,
      duration,
    }
  }

  private resize() {
    if (this.disposed) return
    const w = Math.max(1, this.container.clientWidth)
    const h = Math.max(1, this.container.clientHeight)
    this.camera.aspect = w / h
    this.camera.updateProjectionMatrix()
    this.renderer.setSize(w, h)
    this.composer.setSize(w, h)
  }

  private handleVisibility = () => {
    this.paused = document.hidden
    if (!this.paused && !this.disposed) {
      this.lastTs = performance.now()
    }
  }

  private handleContextLost = (e: Event) => {
    e.preventDefault()
    this.callbacks.onContextLost()
  }

  private updatePointer(e: PointerEvent) {
    const rect = this.renderer.domElement.getBoundingClientRect()
    this.pointer.x = ((e.clientX - rect.left) / rect.width) * 2 - 1
    this.pointer.y = -((e.clientY - rect.top) / rect.height) * 2 + 1
  }

  private pickAnchor(e: PointerEvent): PickableAnchor | null {
    if (!this.anchors.length) return null
    this.updatePointer(e)
    this.raycaster.setFromCamera(this.pointer, this.camera)
    const objs = this.anchors.map(a => a.object)
    const hits = this.raycaster.intersectObjects(objs, true)
    if (!hits.length) return null
    const hitObj = hits[0].object
    for (const anchor of this.anchors) {
      let cur: THREE.Object3D | null = hitObj
      while (cur) {
        if (cur === anchor.object) return anchor
        cur = cur.parent
      }
    }
    return null
  }

  private handlePointerDown = (e: PointerEvent) => {
    this.pointerDownPos = { x: e.clientX, y: e.clientY }
    this.tween = null
  }

  private handlePointerMove = (e: PointerEvent) => {
    const hit = this.pickAnchor(e)
    const nextId = hit?.id ?? null
    if (nextId !== this.hoveredId) {
      this.hoveredId = nextId
      this.renderer.domElement.style.cursor = nextId ? 'pointer' : 'grab'
      this.callbacks.onHover(nextId)
    }
  }

  private handlePointerUp = (e: PointerEvent) => {
    const dist = Math.hypot(e.clientX - this.pointerDownPos.x, e.clientY - this.pointerDownPos.y)
    if (dist > 6) return
    const hit = this.pickAnchor(e)
    if (hit) hit.onSelect()
    else this.callbacks.onBackgroundClick?.()
  }

  private projectLabels() {
    const w = this.container.clientWidth
    const h = this.container.clientHeight
    const projected: ProjectedLabel[] = this.anchors.map(anchor => {
      anchor.object.getWorldPosition(this.tempVec)
      this.tempVec.y += anchor.labelOffsetY
      this.tempVec.project(this.camera)
      const visible = this.tempVec.z < 1 && this.tempVec.z > -1
      return {
        id: anchor.id,
        name: anchor.name,
        subtitle: anchor.subtitle,
        x: (this.tempVec.x * 0.5 + 0.5) * w,
        y: (-this.tempVec.y * 0.5 + 0.5) * h,
        visible,
        accent: anchor.accent,
        labelTheme: anchor.labelTheme,
        badgeCount: anchor.badgeCount,
        status: anchor.status,
        hovered: this.hoveredId === anchor.id,
      }
    })
    this.callbacks.onLabels(projected)
  }

  private loop = (ts: number) => {
    if (this.disposed) return
    this.rafId = requestAnimationFrame(this.loop)
    if (this.paused) return

    const dt = Math.min(0.05, Math.max(0.001, (ts - this.lastTs) / 1000))
    this.lastTs = ts
    this.elapsed += dt

    if (this.tween) {
      this.tween.elapsed += dt
      const u = Math.min(1, this.tween.elapsed / this.tween.duration)
      const ease = 1 - Math.pow(1 - u, 3)
      this.camera.position.lerpVectors(this.tween.startPos, this.tween.endPos, ease)
      this.controls.target.lerpVectors(this.tween.startTarget, this.tween.endTarget, ease)
      if (u >= 1) this.tween = null
    }

    tickModelMixers(dt)
    for (const fn of this.tickHandlers) fn(dt, this.elapsed)
    this.controls.update()
    this.composer.render()
    this.projectLabels()
  }

  private disposeObject(obj: THREE.Object3D) {
    obj.traverse(child => {
      const mesh = child as THREE.Mesh
      if (mesh.geometry) mesh.geometry.dispose()
      if (mesh.material) {
        if (Array.isArray(mesh.material)) mesh.material.forEach(m => m.dispose())
        else mesh.material.dispose()
      }
    })
  }

  dispose() {
    this.disposed = true
    cancelAnimationFrame(this.rafId)
    this.resizeObserver.disconnect()
    document.removeEventListener('visibilitychange', this.handleVisibility)
    this.renderer.domElement.removeEventListener('pointerdown', this.handlePointerDown)
    this.renderer.domElement.removeEventListener('pointermove', this.handlePointerMove)
    this.renderer.domElement.removeEventListener('pointerup', this.handlePointerUp)
    this.renderer.domElement.removeEventListener('webglcontextlost', this.handleContextLost)
    this.clearContent()
    this.envRT?.dispose()
    this.pmremGenerator.dispose()
    this.sky.geometry.dispose()
    this.sky.material.dispose()
    this.composer.dispose()
    this.controls.dispose()
    this.renderer.dispose()
    this.renderer.domElement.remove()
  }
}
