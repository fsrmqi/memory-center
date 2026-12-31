#!/usr/bin/env bash
# Upgrade local Memory Center installations (host pipx CLI/MCP proxy + Docker Compose service).
# 一键升级本机两处 Memory Center 安装：宿主机 pipx 工具与 Docker Compose 常驻服务。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

DRY_RUN=false
SKIP_PIPX=false
SKIP_DOCKER=false
SKIP_FRONTEND=false
FORCE=false
COMPOSE_FILES_ARG=""
OFFLINE_BASE=""
WAIT_SECONDS="${MEMORY_CENTER_UPGRADE_WAIT_SECONDS:-90}"

say() { printf '%s\n' "$*"; }
warn() { printf 'WARN: %s\n' "$*" >&2; }
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Usage / 用法:
  ./scripts/upgrade-local.sh [options]

Upgrades both local Memory Center targets to the version in pyproject.toml:
同时将以下两处本机安装升级到当前仓库 pyproject.toml 的版本：
  1. Host pipx package via ./install.sh (memory-center-mcp / memory-center-service / etc.)
  2. Docker Compose service container (auto-detecting active compose files)

Options / 选项:
  --dry-run                Print planned actions without changing anything / 仅预览步骤
  --skip-pipx              Skip host pipx upgrade / 跳过宿主机 pipx 升级
  --skip-docker            Skip Docker Compose rebuild & restart / 跳过容器构建重启
  --skip-build-frontend    Skip host frontend build before pipx install / 跳过宿主机前端构建
  --compose-files a,b      Comma-separated compose files (default: auto-detect) / 指定 Compose 文件
  --offline-base IMAGE     Build wheel locally and layer onto an existing local image (no pull) / 离线基于本地镜像增量构建
  --force                  Continue even if queued/running jobs exist / 忽略进行中任务强制重启
  -h, --help               Show this help / 显示帮助
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=true; shift ;;
    --skip-pipx) SKIP_PIPX=true; shift ;;
    --skip-docker) SKIP_DOCKER=true; shift ;;
    --skip-build-frontend) SKIP_FRONTEND=true; shift ;;
    --compose-files)
      [[ $# -ge 2 ]] || fail "--compose-files requires an argument."
      COMPOSE_FILES_ARG="$2"
      shift 2
      ;;
    --offline-base)
      [[ $# -ge 2 ]] || fail "--offline-base requires a local image tag."
      OFFLINE_BASE="$2"
      shift 2
      ;;
    --force) FORCE=true; shift ;;
    -h|--help) usage; exit 0 ;;
    *) fail "Unknown option: $1 (use --help for usage)" ;;
  esac
done

run_cmd() {
  if [[ "$DRY_RUN" == true ]]; then
    say "[dry-run] $*"
    return 0
  fi
  "$@"
}

TARGET_VERSION="$(
  python3 - "$REPO_ROOT/pyproject.toml" <<'PY'
import re, sys
text = open(sys.argv[1], encoding="utf-8").read()
match = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
if not match:
    sys.exit(1)
print(match.group(1))
PY
)" || fail "Could not read version from pyproject.toml"

say "==> Target version / 目标版本: ${TARGET_VERSION}"
say "==> Repository / 仓库目录: ${REPO_ROOT}"

detect_compose_container() {
  command -v docker >/dev/null 2>&1 || return 0
  docker ps -a --format '{{.Names}}' 2>/dev/null | while IFS= read -r name; do
    [[ -n "$name" ]] || continue
    local wd svc
    wd="$(docker inspect "$name" --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' 2>/dev/null || true)"
    svc="$(docker inspect "$name" --format '{{index .Config.Labels "com.docker.compose.service"}}' 2>/dev/null || true)"
    if [[ "$wd" == "$REPO_ROOT" && "$svc" == "memory-center" ]]; then
      printf '%s\n' "$name"
      return 0
    fi
  done
}

resolve_compose_files() {
  local -a files=()
  if [[ -n "$COMPOSE_FILES_ARG" ]]; then
    IFS=',' read -r -a files <<< "$COMPOSE_FILES_ARG"
  else
    local container=""
    container="$(detect_compose_container || true)"
    if [[ -n "$container" ]]; then
      local label
      label="$(docker inspect "$container" --format '{{index .Config.Labels "com.docker.compose.project.config_files"}}' 2>/dev/null || true)"
      if [[ -n "$label" ]]; then
        IFS=',' read -r -a files <<< "$label"
      fi
    fi
    if [[ ${#files[@]} -eq 0 ]]; then
      [[ -f "$REPO_ROOT/compose.yaml" ]] && files+=("$REPO_ROOT/compose.yaml")
      [[ -f "$REPO_ROOT/compose.override.yaml" ]] && files+=("$REPO_ROOT/compose.override.yaml")
    fi
  fi
  printf '%s\n' "${files[@]}"
}

check_active_jobs() {
  local container="$1"
  [[ -n "$container" ]] || return 0
  local state
  state="$(docker inspect "$container" --format '{{.State.Running}}' 2>/dev/null || echo false)"
  [[ "$state" == "true" ]] || return 0
  local active_info
  active_info="$(
    docker exec "$container" python - <<'PY' 2>/dev/null || echo "check_failed"
import json, urllib.request
active = []
page = 1
while True:
    url = f"http://127.0.0.1:8765/api/v1/jobs?page={page}&page_size=50"
    data = json.loads(urllib.request.urlopen(url, timeout=5).read().decode())
    items = data.get("items") or []
    for item in items:
        if item.get("status") in ("queued", "running"):
            active.append(f"{item.get('id')}:{item.get('status')}")
    if page >= int(data.get("pages") or 1):
        break
    page += 1
print(",".join(active))
PY
  )"
  if [[ "$active_info" == "check_failed" ]]; then
    warn "Could not inspect active jobs inside ${container}; continuing."
    return 0
  fi
  if [[ -n "$active_info" ]]; then
    if [[ "$FORCE" == true ]]; then
      warn "Active jobs detected (${active_info}), continuing because --force was set."
    else
      fail "Active jobs detected in ${container}: ${active_info}. Wait for them to finish or re-run with --force."
    fi
  else
    say "==> No queued/running jobs in ${container}."
  fi
}

# 1. Host frontend build so pipx wheel ships the latest static admin UI.
if [[ "$SKIP_PIPX" == false && "$SKIP_FRONTEND" == false && -f "$REPO_ROOT/frontend/package.json" ]]; then
  if command -v npm >/dev/null 2>&1 && [[ -d "$REPO_ROOT/frontend/node_modules" ]]; then
    say "==> [1/3] Building frontend for pipx package / 构建前端静态产物"
    if [[ "$DRY_RUN" == true ]]; then
      say "[dry-run] (cd \"$REPO_ROOT/frontend\" && npm run build)"
    else
      (cd "$REPO_ROOT/frontend" && npm run build)
    fi
  else
    warn "npm or frontend/node_modules not found; skipping host frontend build (existing static assets will be packaged)."
  fi
fi

# 2. Host pipx package upgrade (reuses ./install.sh staged upgrade + rollback).
if [[ "$SKIP_PIPX" == false ]]; then
  say "==> [2/3] Upgrading host pipx installation / 升级宿主机 pipx 安装"
  if [[ "$DRY_RUN" == true ]]; then
    say "[dry-run] \"$REPO_ROOT/install.sh\""
  else
    "$REPO_ROOT/install.sh"
  fi
else
  say "==> [2/3] Skipping host pipx upgrade (--skip-pipx)."
fi

# 3. Docker Compose service rebuild & restart.
COMPOSE_FILES=()
CONTAINER_NAME=""
if [[ "$SKIP_DOCKER" == false ]]; then
  if ! command -v docker >/dev/null 2>&1; then
    warn "docker not found; skipping Docker Compose upgrade."
    SKIP_DOCKER=true
  else
    while IFS= read -r f; do
      [[ -n "$f" ]] && COMPOSE_FILES+=("$f")
    done < <(resolve_compose_files)
    [[ ${#COMPOSE_FILES[@]} -gt 0 ]] || fail "No Compose files found. Pass --compose-files or --skip-docker."
    CONTAINER_NAME="$(detect_compose_container || true)"
    say "==> [3/3] Upgrading Docker Compose service / 升级 Docker Compose 服务"
    say "    Compose files: ${COMPOSE_FILES[*]}"
    if [[ -n "$CONTAINER_NAME" && "$DRY_RUN" == false ]]; then
      check_active_jobs "$CONTAINER_NAME"
    fi
    COMPOSE_ARGS=()
    for f in "${COMPOSE_FILES[@]}"; do
      [[ -f "$f" ]] || fail "Compose file not found: $f"
      COMPOSE_ARGS+=(-f "$f")
    done
    if [[ -n "$OFFLINE_BASE" ]]; then
      TARGET_IMAGE="memory-center:${TARGET_VERSION}"
      say "    Offline mode: layering local wheel onto ${OFFLINE_BASE} -> ${TARGET_IMAGE}"
      if [[ "$DRY_RUN" == true ]]; then
        say "[dry-run] build wheel -> docker build --pull=false -t ${TARGET_IMAGE} (FROM ${OFFLINE_BASE})"
        say "[dry-run] (cd \"$REPO_ROOT\" && docker compose ${COMPOSE_ARGS[*]} up -d --no-build)"
      else
        WHEEL_PY=""
        if [[ -x "$REPO_ROOT/.venv/bin/python" ]]; then
          WHEEL_PY="$REPO_ROOT/.venv/bin/python"
        else
          WHEEL_PY="$(command -v python3 || true)"
        fi
        [[ -n "$WHEEL_PY" ]] || fail "No Python interpreter found to build local wheel."
        docker image inspect "$OFFLINE_BASE" >/dev/null 2>&1 || fail "Local base image not found: ${OFFLINE_BASE}"
        TMP_WHL="$(mktemp -d)"
        trap 'rm -rf -- "$TMP_WHL"' EXIT
        (cd "$REPO_ROOT" && "$WHEEL_PY" -m pip wheel --no-deps --no-build-isolation --wheel-dir "$TMP_WHL" .)
        WHEEL_FILE="$(ls "$TMP_WHL"/memory_center-*.whl | head -n 1)"
        [[ -f "$WHEEL_FILE" ]] || fail "Wheel build did not produce memory_center-*.whl"
        WHEEL_NAME="$(basename "$WHEEL_FILE")"
        docker build --pull=false -t "$TARGET_IMAGE" -f - "$TMP_WHL" <<DOCKERFILE
FROM ${OFFLINE_BASE}
USER root
COPY ${WHEEL_NAME} /tmp/
RUN pip install --no-cache-dir --no-index --no-deps --force-reinstall /tmp/${WHEEL_NAME} \
    && rm -f /tmp/${WHEEL_NAME}
USER memory
DOCKERFILE
        rm -rf -- "$TMP_WHL"
        trap - EXIT
        (cd "$REPO_ROOT" && docker compose "${COMPOSE_ARGS[@]}" up -d --no-build)
      fi
    elif [[ "$DRY_RUN" == true ]]; then
      say "[dry-run] (cd \"$REPO_ROOT\" && docker compose ${COMPOSE_ARGS[*]} up -d --build)"
    else
      (cd "$REPO_ROOT" && docker compose "${COMPOSE_ARGS[@]}" up -d --build)
    fi
  fi
else
  say "==> [3/3] Skipping Docker Compose upgrade (--skip-docker)."
fi

if [[ "$DRY_RUN" == true ]]; then
  say "==> Dry run complete / 预览完成，未执行任何改动。"
  exit 0
fi

# Verification / 升级后核验
FAILED=0
if [[ "$SKIP_PIPX" == false ]]; then
  PIPX_PYTHON=""
  if command -v pipx >/dev/null 2>&1; then
    PIPX_VENVS="$(pipx environment --value PIPX_LOCAL_VENVS 2>/dev/null || true)"
    [[ -x "${PIPX_VENVS}/memory-center/bin/python" ]] && PIPX_PYTHON="${PIPX_VENVS}/memory-center/bin/python"
  fi
  if [[ -n "$PIPX_PYTHON" ]]; then
    PIPX_VER="$("$PIPX_PYTHON" -c 'import memory_center; print(memory_center.__version__)')"
    say "==> Host pipx version / 宿主机 pipx 版本: ${PIPX_VER}"
    if [[ "$PIPX_VER" != "$TARGET_VERSION" ]]; then
      warn "Host pipx version mismatch: expected ${TARGET_VERSION}, got ${PIPX_VER}"
      FAILED=1
    fi
  else
    warn "Could not locate pipx venv Python to verify version."
    FAILED=1
  fi
fi

if [[ "$SKIP_DOCKER" == false ]]; then
  CONTAINER_NAME="$(detect_compose_container || true)"
  if [[ -z "$CONTAINER_NAME" ]]; then
    warn "Could not find running memory-center container after docker compose up."
    FAILED=1
  else
    say "==> Waiting for ${CONTAINER_NAME} to become ready (up to ${WAIT_SECONDS}s)..."
    READY=false
    DEADLINE=$((SECONDS + WAIT_SECONDS))
    SERVICE_STATUS=""
    while (( SECONDS < DEADLINE )); do
      SERVICE_STATUS="$(
        docker exec "$CONTAINER_NAME" python -c \
          'import urllib.request; print(urllib.request.urlopen("http://127.0.0.1:8765/api/v1/service/status", timeout=2).read().decode())' \
          2>/dev/null || true
      )"
      if [[ -n "$SERVICE_STATUS" ]]; then
        READY="$(
          python3 -c 'import json,sys; d=json.loads(sys.argv[1]); print("true" if d.get("ready") else "false")' "$SERVICE_STATUS" 2>/dev/null || echo false
        )"
        [[ "$READY" == "true" ]] && break
      fi
      sleep 2
    done
    if [[ "$READY" != "true" ]]; then
      warn "Container ${CONTAINER_NAME} did not report ready within ${WAIT_SECONDS}s."
      FAILED=1
    else
      CONTAINER_VER="$(
        python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("version",""))' "$SERVICE_STATUS" 2>/dev/null || true
      )"
      say "==> Container version / 容器服务版本: ${CONTAINER_VER} (ready=true)"
      if [[ "$CONTAINER_VER" != "$TARGET_VERSION" ]]; then
        warn "Container version mismatch: expected ${TARGET_VERSION}, got ${CONTAINER_VER}"
        FAILED=1
      fi
    fi
  fi
fi

if [[ "$FAILED" -ne 0 ]]; then
  fail "Upgrade finished with verification warnings. See messages above."
fi

say "==> All local installations upgraded and verified at ${TARGET_VERSION}!"
say "    Admin UI: http://127.0.0.1:8765/admin/"
say "    MCP URL : http://127.0.0.1:8765/mcp"
