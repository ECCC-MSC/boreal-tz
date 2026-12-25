#!/usr/bin/env bash
# Shared paths and environment for boreal-tz conda packaging scripts.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

export BOREAL_TZ_PUBLISH_DIR="${BOREAL_TZ_PUBLISH_DIR:-${CMC_PUBLISH_DIR:-}}"
export BOREAL_TZ_PUBLISH_GROUP="${BOREAL_TZ_PUBLISH_GROUP:-}"
export BOREAL_TZ_PUBLISH_SSH_TARGET="${BOREAL_TZ_PUBLISH_SSH_TARGET:-}"
if [[ -n "${BOREAL_TZ_PUBLISH_DIR}" ]]; then
  export BOREAL_TZ_PROD_CHANNEL="${BOREAL_TZ_PROD_CHANNEL:-file://${BOREAL_TZ_PUBLISH_DIR}}"
else
  export BOREAL_TZ_PROD_CHANNEL="${BOREAL_TZ_PROD_CHANNEL:-}"
fi
export BOREAL_TZ_MAX_CHANNEL="${BOREAL_TZ_MAX_CHANNEL:-https://conda.modular.com/max-nightly}"

_resolve_conda_output() {
  local candidate="${1:-${ROOT}/build/channel}"
  mkdir -p "${candidate}"
  (cd "${candidate}" && pwd)
}

export BOREAL_TZ_CONDA_OUTPUT="${BOREAL_TZ_CONDA_OUTPUT:-${ROOT}/build/channel}"
BOREAL_TZ_CONDA_OUTPUT="$(_resolve_conda_output "${BOREAL_TZ_CONDA_OUTPUT}")" || exit 1
export BOREAL_TZ_CONDA_OUTPUT
export BOREAL_TZ_TEST_ENV="${BOREAL_TZ_TEST_ENV:-boreal-tz-test-${CI_JOB_ID:-local}}"
export BOREAL_TZ_PYTHON_VERSIONS="${BOREAL_TZ_PYTHON_VERSIONS:-3.12 3.13 3.14}"
export BOREAL_TZ_PKG_PREFIXES="${BOREAL_TZ_PKG_PREFIXES:-boreal-tz}"

conda_ci_channel_args() {
  CONDA_CI_CHANNEL_ARGS=(-c "${BOREAL_TZ_MAX_CHANNEL}" -c fortiers -c conda-forge)
  if [[ "${CONDA_USE_PROD_CHANNEL:-0}" == "1" && -d "${BOREAL_TZ_PUBLISH_DIR}/linux-64" ]]; then
    CONDA_CI_CHANNEL_ARGS=(-c "${BOREAL_TZ_PROD_CHANNEL}" "${CONDA_CI_CHANNEL_ARGS[@]}")
  fi
}

load_mamba() {
  local mamba_dot="${CMC_MAMBA_DOT:-}"
  if command -v conda >/dev/null 2>&1; then
    return 0
  fi
  if [[ ! -e "${mamba_dot}" ]]; then
    return 0
  fi
  local restore_u=0
  [[ $- == *u* ]] && restore_u=1
  set +u
  # shellcheck disable=SC1090
  . r.load.dot "${mamba_dot}"
  (( restore_u )) && set -u
}

export CONDA_TEST_PKG="boreal-tz"
export CONDA_TEST_USE_PROD_STACK=0
export CONDA_TEST_CHANNEL="${BOREAL_TZ_CONDA_OUTPUT}"
export CONDA_TEST_PROD_CHANNEL="${BOREAL_TZ_PROD_CHANNEL}"
export CONDA_TEST_MAX_CHANNEL="${BOREAL_TZ_MAX_CHANNEL}"
# shellcheck source=pixi_test_common.sh
source "${ROOT}/scripts/conda/pixi_test_common.sh"

cleanup_test_env() {
  pixi_conda_test_cleanup_all
}
