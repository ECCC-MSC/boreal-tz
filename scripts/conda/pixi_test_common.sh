#!/usr/bin/env bash
# Pixi-based ephemeral envs for conda-test (mamba/conda reserved for channel indexing).
#
# Required before source (set in each repo's env_common.sh):
#   CONDA_TEST_PKG       - conda package name (e.g. aether)
#   CONDA_TEST_CHANNEL   - absolute path to build/channel (indexed file:// channel)

: "${CONDA_TEST_PKG:?CONDA_TEST_PKG must be set}"
: "${CONDA_TEST_CHANNEL:?CONDA_TEST_CHANNEL must be set}"

ensure_pixi_ci() {
  if ! command -v pixi >/dev/null 2>&1; then
    echo "pixi required for conda-test (load via SSM pixi domain)" >&2
    exit 1
  fi
}

# Back-compat alias: only reindex_channel.sh / publish should call this.
load_conda_indexer() {
  load_mamba "$@"
}

conda_py_build_tag() {
  local py="$1"
  py="${py/./}"
  echo "py${py}"
}

pixi_conda_test_workdir() {
  local py="$1"
  local py_key="${py//./}"
  echo "${TMPDIR:-/tmp}/pixi-conda-test-${CONDA_TEST_PKG}-py${py_key}-${CI_JOB_ID:-local}"
}

# Channel order: local build first, max-nightly (MAX/Mojo), optional prod, fortiers, forge.
pixi_conda_channels_json() {
  local local_ch="file://${CONDA_TEST_CHANNEL}"
  local max_ch="${CONDA_TEST_MAX_CHANNEL:-https://conda.modular.com/max-nightly}"
  if [[ "${CONDA_TEST_USE_PROD_STACK:-0}" == "1" && -n "${CONDA_TEST_PROD_CHANNEL:-}" ]]; then
    printf '["%s", "%s", "%s", "fortiers", "conda-forge"]' \
      "${local_ch}" "${CONDA_TEST_PROD_CHANNEL}" "${max_ch}"
    return 0
  fi
  if [[ -n "${CONDA_TEST_PROD_CHANNEL:-}" && "${CONDA_USE_PROD_CHANNEL:-0}" == "1" ]]; then
    printf '["%s", "%s", "%s", "fortiers", "conda-forge"]' \
      "${CONDA_TEST_PROD_CHANNEL}" "${local_ch}" "${max_ch}"
    return 0
  fi
  printf '["%s", "%s", "fortiers", "conda-forge"]' "${local_ch}" "${max_ch}"
}

# Args: workdir python-version dep-line dep-line ...
# Each dep-line is a TOML line under [dependencies], e.g. 'python = "3.12.*"'
write_pixi_conda_test_manifest() {
  local work="$1"
  local py="$2"
  shift 2
  local channels
  channels=$(pixi_conda_channels_json)
  mkdir -p "${work}"
  {
    echo "[workspace]"
    echo "channels = ${channels}"
    echo 'platforms = ["linux-64"]'
    echo 'channel-priority = "disabled"'
    echo ""
    echo "[dependencies]"
    echo "python = \"${py}.*\""
    local line
    for line in "$@"; do
      echo "${line}"
    done
  } > "${work}/pixi.toml"
  echo "  pixi manifest: ${work}/pixi.toml"
}

pixi_conda_test_install() {
  local work="$1"
  echo "  pixi install (${work})"
  (
    cd "${work}"
    env -u PIXI_PROJECT_MANIFEST \
      -u PIXI_ENVIRONMENT_NAME \
      -u PIXI_ENVIRONMENT \
      PIXI_NO_PROGRESS_BAR="${PIXI_NO_PROGRESS_BAR:-1}" \
      pixi install --environment default
  )
}

pixi_conda_test_run() {
  local work="$1"
  shift
  (
    cd "${work}"
    env -u PIXI_PROJECT_MANIFEST \
      -u PIXI_ENVIRONMENT_NAME \
      -u PIXI_ENVIRONMENT \
      pixi run --environment default "$@"
  )
}

pixi_conda_test_cleanup() {
  rm -rf "$1"
}

pixi_conda_test_cleanup_all() {
  local pattern
  shopt -s nullglob
  for pattern in "${TMPDIR:-/tmp}"/pixi-conda-test-"${CONDA_TEST_PKG}"-py*-*; do
    rm -rf "${pattern}"
  done
  shopt -u nullglob
}

# Install built package from indexed local channel (file:// first in channels).
pixi_conda_test_pkg_dep() {
  local py="${1:-}"
  if [[ "${CONDA_TEST_PKG_NOARCH:-0}" == "1" ]]; then
    echo "${CONDA_TEST_PKG} = \"*\""
    return 0
  fi
  local tag
  tag=$(conda_py_build_tag "${py}")
  echo "${CONDA_TEST_PKG} = { version = \"*\", build = \"${tag}*\" }"
}
