# Memory Center 3D 写实模型槽位说明（GLB / GLTF）

Memory Center 3D 浮空群岛支持零代码热替换写实 `.glb` / `.gltf` 3D 模型（支持 Draco 压缩）。

## 使用方式

1. 将写实模型文件（`.glb`）放入本目录（`frontend/public/models/`），构建后会自动提供在 `/admin/models/` 路径下。
2. 在本目录创建 `manifest.json`，把模型路径绑定到对应槽位名即可自动替换程序化建筑：

```json
{
  "island:wiki": { "url": "/admin/models/qingming-island.glb", "scale": 1.0 },
  "building:b-wiki-library": { "url": "/admin/models/song-pagoda.glb", "scale": 1.1 },
  "role:cyber-metropolis:tower": { "url": "/admin/models/skyscraper.glb", "scale": 1.0 },
  "role:qingming-scroll:library": { "url": "/admin/models/cangshuge.glb", "scale": 1.2 },
  "role:study-courtyard:hub": { "url": "/admin/models/study-villa.glb", "scale": 1.0 }
}
```

## 支持的槽位命名优先级

- **浮岛缩略槽位**：`island:<islandId>`（如 `island:personal`、`island:wiki`、`island:project:my-ws`）或 `biome-island:<biomeId>`
- **子岛建筑槽位**：`building:<buildingId>` 或 `role:<biomeId>:<role>`（`role` 为 `hub` / `library` / `tower` / `workshop` / `portal` / `beacon` / `garden`）

未配置的槽位会自动使用内置的高精 PBR 程序化写实建筑作为默认渲染。
