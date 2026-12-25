#!/usr/bin/env bash
# Build repodata.json for a conda channel (linux-64/ and noarch/ each need repodata for pixi/mamba).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck source=env_common.sh
source "${ROOT}/scripts/conda/env_common.sh"

CHANNEL_ROOT="${1:-${BOREAL_TZ_CONDA_OUTPUT}}"

if [[ ! -d "${CHANNEL_ROOT}" ]]; then
  echo "Channel root not found: ${CHANNEL_ROOT}" >&2
  exit 1
fi

load_conda_indexer
if ! command -v conda >/dev/null 2>&1; then
  echo "conda not available; load conda indexer (mamba) before reindexing" >&2
  exit 1
fi

mkdir -p "${CHANNEL_ROOT}/linux-64" "${CHANNEL_ROOT}/noarch"

prepare_subdir_for_index() {
  local sub="$1"
  local subpath="${CHANNEL_ROOT}/${sub}"

  if [[ ! -w "${subpath}" ]]; then
    echo "Cannot write ${subpath}; need group rwx on channel subdir (eccc_cmd_shared)" >&2
    return 1
  fi

  local name f
  for name in repodata.json repodata_from_packages.json current_repodata.json index.html; do
    f="${subpath}/${name}"
    if [[ -f "${f}" && ! -w "${f}" ]]; then
      echo "  removing non-writable ${f}"
      rm -f "${f}" || {
        echo "Cannot remove ${f}; ask channel owner: rm -f ${f} or chmod g+w" >&2
        return 1
      }
    fi
  done

  if [[ -d "${subpath}/.cache" ]]; then
    echo "  clearing ${subpath}/.cache"
    if ! rm -rf "${subpath}/.cache" 2>/dev/null; then
      echo "  note: cannot clear ${subpath}/.cache (will index ${sub} in staging)" >&2
      return 2
    fi
  fi
  return 0
}

index_subdir_in_staging() {
  local sub="$1"
  local subpath="${CHANNEL_ROOT}/${sub}"
  local staging
  staging=$(mktemp -d "${TMPDIR:-/tmp}/boreal-tz-index-${sub}.XXXXXX")
  mkdir -p "${staging}/${sub}"
  shopt -s nullglob
  local pkgs=("${subpath}"/*.conda)
  shopt -u nullglob
  if [[ ${#pkgs[@]} -gt 0 ]]; then
    cp -a "${pkgs[@]}" "${staging}/${sub}/"
  fi
  echo "  staging index ${sub} -> ${staging}"
  conda index --threads 1 --subdir "${sub}" "${staging}"
  for meta in repodata.json repodata_from_packages.json current_repodata.json index.html; do
    [[ -f "${staging}/${sub}/${meta}" ]] || continue
    cp -a "${staging}/${sub}/${meta}" "${subpath}/${meta}"
  done
  rm -rf "${staging}"
}

INDEX_IN_PLACE=1
for sub in linux-64 noarch; do
  rc=0
  prepare_subdir_for_index "${sub}" || rc=$?
  if [[ "${rc}" -eq 1 ]]; then
    exit 1
  fi
  if [[ "${rc}" -eq 2 ]]; then
    INDEX_IN_PLACE=0
  fi
done

if [[ "${INDEX_IN_PLACE}" -eq 1 ]]; then
  echo "Indexing channel: ${CHANNEL_ROOT} (linux-64 + noarch)"
  conda index --threads 1 "${CHANNEL_ROOT}"
else
  echo "Indexing channel: ${CHANNEL_ROOT} (mixed: in-place + staging)"
  for sub in linux-64 noarch; do
    rc=0
    prepare_subdir_for_index "${sub}" || rc=$?
    if [[ "${rc}" -eq 0 ]]; then
      conda index --threads 1 --subdir "${sub}" "${CHANNEL_ROOT}"
    else
      index_subdir_in_staging "${sub}"
    fi
  done
fi

for sub in linux-64 noarch; do
  subpath="${CHANNEL_ROOT}/${sub}"
  [[ -d "${subpath}" ]] || continue
  if [[ ! -f "${subpath}/repodata.json" ]]; then
    echo "Missing ${subpath}/repodata.json after conda index" >&2
    exit 1
  fi
  shopt -s nullglob
  local_pkgs=("${subpath}"/*.conda)
  shopt -u nullglob
  size=$(stat -c '%s' "${subpath}/repodata.json")
  if [[ ${#local_pkgs[@]} -gt 0 && "${size}" -lt 200 ]]; then
    echo "repodata.json too small (${size} bytes) in ${subpath}" >&2
    exit 1
  fi
  echo "  ${sub}/repodata.json (${size} bytes, ${#local_pkgs[@]} packages)"
done
