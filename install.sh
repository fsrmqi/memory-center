#!/usr/bin/env bash

set -euo pipefail

REPO_URL="${MEMORY_CENTER_REPO_URL:-git+https://github.com/fsrmqi/memory-center.git}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_INSTALL_TARGET="$REPO_URL"
if [[ -f "${SCRIPT_DIR}/pyproject.toml" ]]; then
  DEFAULT_INSTALL_TARGET="$SCRIPT_DIR"
fi
INSTALL_TARGET="${MEMORY_CENTER_INSTALL_TARGET:-$DEFAULT_INSTALL_TARGET}"
EXTRAS="${MEMORY_CENTER_EXTRAS:-}"
PYTHON_BIN="${PYTHON_BIN:-}"

say() {
  printf '%s\n' "$*"
}

fail() {
  say "ERROR: $*" >&2
  exit 1
}

need_cmd() {
  command -v "$1" >/dev/null 2>&1
}

is_supported_python() {
  "$1" - <<'PY' >/dev/null 2>&1
import sys
sys.exit(0 if sys.version_info >= (3, 10) else 1)
PY
}

choose_python() {
  local candidate
  for candidate in python3.12 python3.11 python3.10 python3; do
    if need_cmd "$candidate" && is_supported_python "$candidate"; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  return 1
}

user_bin_dir() {
  "$PYTHON_BIN" - <<'PY'
import site
import sys
base = site.USER_BASE
if not base:
    sys.exit(1)
print(base + "/bin")
PY
}

if [[ -z "$PYTHON_BIN" ]]; then
  PYTHON_BIN="$(choose_python || true)"
fi

if [[ -z "$PYTHON_BIN" ]] || ! need_cmd "$PYTHON_BIN" || ! is_supported_python "$PYTHON_BIN"; then
  fail "Python 3.10+ not found. Install python3.10, python3.11, or newer first, or set PYTHON_BIN explicitly."
fi

if ! need_cmd pipx; then
  say "pipx not found. Installing pipx with ${PYTHON_BIN} -m pip --user pipx ..."
  "$PYTHON_BIN" -m pip install --user pipx || fail "Failed to install pipx."
  "$PYTHON_BIN" -m pipx ensurepath || true
  USER_BIN="$(user_bin_dir 2>/dev/null || true)"
  if [[ -n "${USER_BIN:-}" ]]; then
    export PATH="${USER_BIN}:$PATH"
  fi
  export PATH="$HOME/.local/bin:$PATH"
fi

if ! need_cmd pipx; then
  USER_BIN="$(user_bin_dir 2>/dev/null || true)"
  say ""
  say "pipx is installed, but the current shell cannot find it yet."
  say "Run one of the following, then rerun install.sh:"
  if [[ -n "${USER_BIN:-}" ]]; then
    say "  export PATH=\"${USER_BIN}:\$PATH\""
  fi
  say "  export PATH=\"\$HOME/.local/bin:\$PATH\""
  say ""
  say "To make it permanent in zsh:"
  if [[ -n "${USER_BIN:-}" ]]; then
    say "  echo 'export PATH=\"${USER_BIN}:\$PATH\"' >> ~/.zshrc"
  else
    say "  echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.zshrc"
  fi
  say "  source ~/.zshrc"
  fail "pipx is still not available in PATH."
fi

PACKAGE_SPEC="$INSTALL_TARGET"
if [[ -n "$EXTRAS" ]]; then
  if [[ "$INSTALL_TARGET" == git+* ]]; then
    say "WARNING: extras are not applied automatically for raw git targets."
    say "WARNING: install base package first, then run a manual pipx inject if needed."
  else
    PACKAGE_SPEC="${PACKAGE_SPEC}[${EXTRAS}]"
  fi
fi

say "Installing Memory Center with pipx ..."
say "Package: ${PACKAGE_SPEC}"

INSTALL_VENVS="$(pipx environment --value PIPX_LOCAL_VENVS)"
INSTALL_BIN="$(pipx environment --value PIPX_BIN_DIR)"
[[ -n "$INSTALL_VENVS" && -n "$INSTALL_BIN" ]] || fail "Cannot locate the pipx installation directories."
CURRENT_VENV="$INSTALL_VENVS/memory-center"

if [[ -d "$CURRENT_VENV" ]]; then
  UPGRADE_LOCK="$INSTALL_VENVS/.memory-center-upgrade.lock"
  mkdir "$UPGRADE_LOCK" || fail "Another Memory Center upgrade is running."
  UPGRADE_DIR="$(mktemp -d "$INSTALL_VENVS/.memory-center-upgrade.XXXXXX")" || {
    rmdir "$UPGRADE_LOCK"
    fail "Could not create the upgrade staging directory."
  }
  RESTORE_REQUIRED=false
  restore_installation() {
    local result=$?
    trap - EXIT
    if [[ "$RESTORE_REQUIRED" == true ]]; then
      say "Upgrade failed. Restoring the previous installation."
      if { [[ ! -e "$CURRENT_VENV" ]] || mv "$CURRENT_VENV" "$UPGRADE_DIR/failed"; } &&
        mv "$UPGRADE_DIR/previous" "$CURRENT_VENV" &&
        cp -pPR "$UPGRADE_DIR/links/." "$INSTALL_BIN/"; then
        say "Previous installation restored."
      else
        say "ERROR: Automatic rollback was incomplete. Recovery files are in $UPGRADE_DIR." >&2
        rmdir "$UPGRADE_LOCK"
        exit 1
      fi
    fi
    rm -rf -- "$UPGRADE_DIR"
    rmdir "$UPGRADE_LOCK"
    exit "$result"
  }
  trap restore_installation EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  say "Preparing the new version. The current installation remains available."
  PIPX_HOME="$UPGRADE_DIR/staged" PIPX_BIN_DIR="$UPGRADE_DIR/staged-bin" \
    PIPX_MAN_DIR="$UPGRADE_DIR/staged-man" PIPX_DEFAULT_PYTHON="$PYTHON_BIN" \
    pipx install --python "$PYTHON_BIN" "$PACKAGE_SPEC" ||
    fail "Could not prepare the new version. The current installation is still available."
  "$UPGRADE_DIR/staged-bin/memory-center-service" --help >/dev/null ||
    fail "The new service could not start. The current installation is still available."

  mkdir "$UPGRADE_DIR/links"
  for entry in "$INSTALL_BIN"/*; do
    if [[ -L "$entry" && "$(readlink "$entry")" == "$CURRENT_VENV"/bin/* ]]; then
      cp -pP "$entry" "$UPGRADE_DIR/links/"
    fi
  done
  cp -pPR "$CURRENT_VENV" "$UPGRADE_DIR/previous"
  RESTORE_REQUIRED=true
  pipx install --force --python "$PYTHON_BIN" "$PACKAGE_SPEC" ||
    fail "Could not switch to the new version."
  "$CURRENT_VENV/bin/memory-center-service" --help >/dev/null ||
    fail "The updated service did not pass its startup check."
  RESTORE_REQUIRED=false
else
  pipx install --python "$PYTHON_BIN" "$PACKAGE_SPEC"
fi

say ""
say "Memory Center installed."
say "Start the service: memory-center-service"
say "Check readiness: curl -fsS http://127.0.0.1:8765/health/ready"
say "Open the admin page: http://127.0.0.1:8765/admin/"
if [[ -n "$EXTRAS" && "$INSTALL_TARGET" == git+* ]]; then
  say ""
  say "For extras on a git target, run manually after install:"
  say "  pipx inject memory-center <extra-package>"
fi
