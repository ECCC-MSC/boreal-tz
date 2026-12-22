#!/usr/bin/env bash
# Deploy boreal-tz_<calver>_all.ssm to ${SSM_APPS_ROOT:-/path/to/ssm/apps}/boreal-tz/<YYYY.M>/<N>.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck source=../conda/env_common.sh
source "${ROOT}/scripts/conda/env_common.sh"

cd "${ROOT}"

SSH_TARGET="${BOREAL_TZ_PUBLISH_SSH_TARGET:-${SSM_DEPLOY_SSH_TARGET:-}}"
SSM_ROOT="${BOREAL_TZ_SSM_ROOT:-${SSM_APPS_ROOT:-/path/to/ssm/apps}/boreal-tz}"

ssh_base_opts() {
  local -a opts=(
    -o BatchMode=yes
    -o PreferredAuthentications=publickey
    -o PubkeyAuthentication=yes
    -o GSSAPIAuthentication=no
    -o IdentitiesOnly=yes
    -o StrictHostKeyChecking=no
    -o UserKnownHostsFile=/dev/null
    -o LogLevel=ERROR
  )
  local key="${SSM_DEPLOY_SSH_KEY:-}"
  if [[ -n "${key}" && -f "${key}" ]]; then
    local key_use
    key_use="$(mktemp)"
    cp -f "${key}" "${key_use}"
    [[ -n "$(tail -c1 "${key_use}" 2>/dev/null || true)" ]] && printf '\n' >> "${key_use}"
    chmod 600 "${key_use}"
    opts+=(-i "${key_use}")
  else
    local cand
    for cand in "${HOME}/.ssh/id_rsa" "${HOME}/.ssh/id_ed25519" "${HOME}/.ssh/id_ecdsa"; do
      if [[ -f "${cand}" ]]; then
        opts+=(-i "${cand}")
      fi
    done
  fi
  printf '%s\n' "${opts[@]}"
}

mapfile -t SSH_OPTS < <(ssh_base_opts)

version=""
if command -v pixi >/dev/null 2>&1; then
  version="$(pixi run -e packaging hatch version 2>/dev/null | tail -n1 | tr -d '[:space:]')"
fi
if [[ -z "${version}" || "${version}" == *dev* || ! "${version}" =~ ^20[0-9]{2}\.[0-9]+\.[0-9]+$ ]]; then
  echo "ssm-deploy: refusing version '${version:-<empty>}' (want CalVer YYYY.M.N)" >&2
  exit 1
fi

year="${version%%.*}"
rest="${version#*.}"
month="${rest%%.*}"
build="${rest#*.}"
version_dir="${year}.${month}/${build}"
pkg_name="boreal-tz_${version}_all"
public_dir="${HOME}/public"
ssm_file="${public_dir}/${pkg_name}.ssm"
if [[ ! -f "${ssm_file}" ]]; then
  ssm_file="/tmp/${USER:-unknown}/${pkg_name}.ssm"
fi
if [[ ! -f "${ssm_file}" ]]; then
  echo "ssm-deploy: package missing; run make ssm-package first" >&2
  exit 1
fi

if [[ "${ssm_file}" != "${public_dir}/${pkg_name}.ssm" ]]; then
  mkdir -p "${public_dir}"
  cp -f "${ssm_file}" "${public_dir}/${pkg_name}.ssm"
  ssm_file="${public_dir}/${pkg_name}.ssm"
fi

deploy_body() {
  set -e
  local SSM_ROOT="$1"
  local VERSION_DIR="$2"
  local PKG_NAME="$3"
  local PUBLIC_DIR="$4"

  if [[ -f ~/.profile ]]; then
    # shellcheck disable=SC1090
    source ~/.profile
  fi

  mkdir -p "${SSM_ROOT}"
  cd "${SSM_ROOT}"

  if [[ ! -d master ]]; then
    ssm created -d master
  fi

  if [[ -d "${VERSION_DIR}" ]]; then
    echo "Removing existing ${SSM_ROOT}/${VERSION_DIR} for stable redeploy..."
    rm -rf "${VERSION_DIR}"
  fi

  cd master
  ssm uninstall -d "$(pwd -P)" -p "${PKG_NAME}" 2>/dev/null || true
  ssm install -d "$(pwd -P)" -p "${PKG_NAME}" -r "${PUBLIC_DIR}"

  cd ..
  mkdir -p ssm_repository bundle
  if [[ -f "${PUBLIC_DIR}/${PKG_NAME}.ssm" ]]; then
    cp -f "${PUBLIC_DIR}/${PKG_NAME}.ssm" "ssm_repository/${PKG_NAME}.ssm"
  fi

  mkdir -p "${VERSION_DIR}"
  ssm created -d "${VERSION_DIR}"
  ssm publish --verbose -pp all -d "$(pwd -P)/master" -p "${PKG_NAME}" -P "$(pwd -P)/${VERSION_DIR}"

  local ver="${PKG_NAME#boreal-tz_}"
  ver="${ver%_all}"
  local BNDL="${SSM_ROOT}/bundle/${ver}.bndl"
  local PY312="${SSM_PYTHON_PREFIX:-}"
  mkdir -p "${SSM_ROOT}/bundle"
  printf '%s\n' "${PY312}" "${SSM_ROOT}/${VERSION_DIR}" > "${BNDL}"
  chmod 644 "${BNDL}"
  echo "Published ${PKG_NAME} to ${SSM_ROOT}/${VERSION_DIR}"
  echo "Bundle: ${BNDL} (py312 then boreal-tz overlay)"
}

owns_domain() {
  [[ -d "${SSM_ROOT}" ]] && [[ "$(stat -c '%u' "${SSM_ROOT}")" == "$(id -u)" ]]
}

if owns_domain; then
  echo "Deploying ${ssm_file} -> ${SSM_ROOT}/${version_dir} (local; domain owner)"
  deploy_body "${SSM_ROOT}" "${version_dir}" "${pkg_name}" "${public_dir}"
else
  echo "Deploying ${ssm_file} -> ${SSM_ROOT}/${version_dir} as ${SSH_TARGET}"
  env -u SSH_AUTH_SOCK -u SSH_AGENT_PID \
    ssh "${SSH_OPTS[@]}" "${SSH_TARGET}" bash -l -s -- \
      "${SSM_ROOT}" \
      "${version_dir}" \
      "${pkg_name}" \
      "${public_dir}" \
      <<'REMOTE'
set -e
SSM_ROOT="$1"
VERSION_DIR="$2"
PKG_NAME="$3"
PUBLIC_DIR="$4"

if [ -f ~/.profile ]; then
  # shellcheck disable=SC1090
  source ~/.profile
fi

mkdir -p "${SSM_ROOT}"
cd "${SSM_ROOT}"

if [ ! -d master ]; then
  ssm created -d master
fi

if [ -d "${VERSION_DIR}" ]; then
  echo "Removing existing ${SSM_ROOT}/${VERSION_DIR} for stable redeploy..."
  rm -rf "${VERSION_DIR}"
fi

cd master
ssm uninstall -d "$(pwd -P)" -p "${PKG_NAME}" 2>/dev/null || true
ssm install -d "$(pwd -P)" -p "${PKG_NAME}" -r "${PUBLIC_DIR}"

cd ..
mkdir -p ssm_repository bundle
if [ -f "${PUBLIC_DIR}/${PKG_NAME}.ssm" ]; then
  cp -f "${PUBLIC_DIR}/${PKG_NAME}.ssm" "ssm_repository/${PKG_NAME}.ssm"
fi

mkdir -p "${VERSION_DIR}"
ssm created -d "${VERSION_DIR}"
ssm publish --verbose -pp all -d "$(pwd -P)/master" -p "${PKG_NAME}" -P "$(pwd -P)/${VERSION_DIR}"

ver="${PKG_NAME#boreal-tz_}"
ver="${ver%_all}"
BNDL="${SSM_ROOT}/bundle/${ver}.bndl"
PY312="${SSM_PYTHON_PREFIX:-}"
mkdir -p "${SSM_ROOT}/bundle"
printf '%s\n' "${PY312}" "${SSM_ROOT}/${VERSION_DIR}" > "${BNDL}"
chmod 644 "${BNDL}"
echo "Published ${PKG_NAME} to ${SSM_ROOT}/${VERSION_DIR}"
echo "Bundle: ${BNDL} (py312 then boreal-tz overlay)"
REMOTE
fi

echo "OK: ${pkg_name} at ${SSM_ROOT}/${version_dir}"
echo "Load: . r.load.dot ${SSM_PYTHON_PREFIX:-}"
echo "      . r.load.dot ${SSM_ROOT}/${version_dir}"
