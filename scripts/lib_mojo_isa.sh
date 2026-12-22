# Shared Mojo ISA pin for HPC (source from other scripts).
# x86-64-v3 = AVX2 + FMA + BMI2. Not AVX-512 (x86-64-v4 / Ice Lake native).
# shellcheck shell=bash

MOJO_TARGET_CPU="${MOJO_TARGET_CPU:-x86-64-v3}"

boreal_tz_strip_mojo_rpath() {
  local f pe=""
  if [[ "$#" -lt 1 ]]; then
    echo "strip_mojo_rpath: no files" >&2
    return 1
  fi
  if command -v patchelf >/dev/null 2>&1; then
    pe="$(command -v patchelf)"
  elif [[ -n "${CONDA_PREFIX:-}" && -x "${CONDA_PREFIX}/bin/patchelf" ]]; then
    pe="${CONDA_PREFIX}/bin/patchelf"
  elif [[ -n "${PREFIX:-}" && -x "${PREFIX}/bin/patchelf" ]]; then
    pe="${PREFIX}/bin/patchelf"
  fi
  if [[ -z "${pe}" ]]; then
    echo "strip_mojo_rpath: patchelf not found (add packaging dep)" >&2
    return 1
  fi
  for f in "$@"; do
    if [[ ! -f "${f}" ]]; then
      echo "strip_mojo_rpath: missing ${f}" >&2
      return 1
    fi
    "${pe}" --remove-rpath "${f}"
    echo "strip_mojo_rpath: removed RPATH from ${f}"
  done
}

boreal_tz_with_runtime_libs() {
  local p
  for p in "${CONDA_PREFIX:-}" "${PREFIX:-}"; do
    if [[ -n "${p}" && -d "${p}/lib" ]]; then
      case ":${LD_LIBRARY_PATH:-}:" in
        *":${p}/lib:"*) ;;
        *) export LD_LIBRARY_PATH="${p}/lib${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}" ;;
      esac
      return 0
    fi
  done
}

boreal_tz_assert_no_avx512() {
  local f
  if [[ "$#" -lt 1 ]]; then
    echo "assert_no_avx512: no files" >&2
    return 1
  fi
  for f in "$@"; do
    if [[ ! -f "${f}" ]]; then
      echo "assert_no_avx512: missing ${f}" >&2
      return 1
    fi
    if objdump -d "${f}" 2>/dev/null | grep -Eiq 'zmm[0-9]|avx512'; then
      echo "assert_no_avx512: AVX-512 / zmm found in ${f}" >&2
      return 1
    fi
  done
  echo "assert_no_avx512: ok ($*)"
}

boreal_tz_assert_ldd_ok() {
  local f line
  if [[ "$#" -lt 1 ]]; then
    echo "assert_ldd_ok: no files" >&2
    return 1
  fi
  boreal_tz_with_runtime_libs
  for f in "$@"; do
    if [[ ! -f "${f}" ]]; then
      echo "assert_ldd_ok: missing ${f}" >&2
      return 1
    fi
    while IFS= read -r line; do
      if [[ "${line}" == *"not found"* ]]; then
        echo "assert_ldd_ok: unresolved library in ${f}: ${line}" >&2
        return 1
      fi
    done < <(ldd "${f}" 2>/dev/null || true)
  done
  echo "assert_ldd_ok: ok ($*)"
}
