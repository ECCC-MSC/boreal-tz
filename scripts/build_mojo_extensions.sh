#!/usr/bin/env bash
# Build Python-loadable Mojo extension (boreal_tz_kernels.so).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="${ROOT}/src"
# shellcheck source=lib_mojo_isa.sh
source "${ROOT}/scripts/lib_mojo_isa.sh"

if [[ -z "${CONDA_PREFIX:-}" ]]; then
  if [[ -d "${ROOT}/.pixi/envs/dev" ]]; then
    export CONDA_PREFIX="${ROOT}/.pixi/envs/dev"
  elif [[ -d "${ROOT}/.pixi/envs/packaging" ]]; then
    export CONDA_PREFIX="${ROOT}/.pixi/envs/packaging"
  elif [[ -d "${ROOT}/.pixi/envs/default" ]]; then
    export CONDA_PREFIX="${ROOT}/.pixi/envs/default"
  fi
fi
if [[ -f "${CONDA_PREFIX:-}/etc/conda/activate.d/10-activate-max.sh" ]]; then
  source "${CONDA_PREFIX}/etc/conda/activate.d/10-activate-max.sh"
fi

MOJO_BIN="${MOJO_BIN:-}"
if [[ -z "${MOJO_BIN}" ]]; then
  if command -v mojo >/dev/null 2>&1; then
    MOJO_BIN="$(command -v mojo)"
  elif [[ -x "${ROOT}/.pixi/envs/dev/bin/mojo" ]]; then
    MOJO_BIN="${ROOT}/.pixi/envs/dev/bin/mojo"
  elif [[ -x "${ROOT}/.pixi/envs/packaging/bin/mojo" ]]; then
    MOJO_BIN="${ROOT}/.pixi/envs/packaging/bin/mojo"
  elif [[ -x "${ROOT}/.pixi/envs/default/bin/mojo" ]]; then
    MOJO_BIN="${ROOT}/.pixi/envs/default/bin/mojo"
  fi
fi

if [[ -z "${MOJO_BIN}" || ! -x "${MOJO_BIN}" ]]; then
  echo "build_mojo_extensions: mojo not found (set MOJO_BIN or run pixi install)" >&2
  exit 1
fi

SO="${SRC}/boreal_tz_kernels.so"
echo "Building Mojo shared lib -> ${SO}"
echo "  mojo: $("${MOJO_BIN}" --version 2>/dev/null | head -1 || true)"
echo "  target-cpu: ${MOJO_TARGET_CPU}"

"${MOJO_BIN}" build --target-cpu "${MOJO_TARGET_CPU}" "${SRC}/boreal_tz_kernels.mojo" --emit shared-lib -o "${SO}" -I "${SRC}"

ls -la "${SO}"
boreal_tz_assert_no_avx512 "${SO}"
boreal_tz_assert_ldd_ok "${SO}"
boreal_tz_strip_mojo_rpath "${SO}"
echo "OK: Mojo extension built (${MOJO_TARGET_CPU})"
