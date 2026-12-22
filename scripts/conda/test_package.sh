#!/usr/bin/env bash
# Install boreal-tz from indexed build/channel via pixi; run non-bench/non-io tests.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck source=env_common.sh
source "${ROOT}/scripts/conda/env_common.sh"

ensure_pixi_ci
conda_ci_channel_args

FAIL=0
PASS=0
log_pass() { echo "PASS: $*"; PASS=$((PASS + 1)); }
log_fail() { echo "FAIL: $*"; FAIL=$((FAIL + 1)); }

if ! ls "${BOREAL_TZ_CONDA_OUTPUT}/linux-64"/boreal-tz-*.conda &>/dev/null 2>&1; then
  echo "No boreal-tz conda packages built under ${BOREAL_TZ_CONDA_OUTPUT}/linux-64" >&2
  exit 1
fi
if [[ ! -f "${BOREAL_TZ_CONDA_OUTPUT}/linux-64/repodata.json" ]]; then
  echo "Missing repodata.json; run index_channel before conda-test" >&2
  exit 1
fi

unset LD_LIBRARY_PATH
pixi_conda_test_cleanup_all

for py in ${BOREAL_TZ_PYTHON_VERSIONS}; do
  echo "=== Python ${py} (pixi) ==="
  work=$(pixi_conda_test_workdir "${py}")

  write_pixi_conda_test_manifest "${work}" "${py}" \
    'max = "==26.8.0.dev2026111105"' \
    'numpy = ">=2,<3"' \
    'xarray = ">=2024.1"' \
    'tzdata = "*"' \
    'shapely = ">=2.0"' \
    'pandas = ">=2"' \
    'pyarrow = ">=16"' \
    'netcdf4 = "*"' \
    'pytest = "*"' \
    "$(pixi_conda_test_pkg_dep "${py}")"

  if ! pixi_conda_test_install "${work}"; then
    log_fail "pixi install python=${py} (max + boreal-tz)"
    pixi_conda_test_cleanup "${work}"
    continue
  fi

  if pixi_conda_test_run "${work}" python -c "
from pathlib import Path
import boreal.tz
import boreal.tz._mojo as m

path = Path(boreal.tz.__file__).resolve()
text = str(path)
print(f'boreal-tz {boreal.tz.__version__} @ {path}')
if '/src/boreal/tz/' in text:
    raise SystemExit('refusing editable/repo src import: ' + text)
if 'site-packages' not in text:
    raise SystemExit('expected site-packages install, got: ' + text)
root = path.parents[2]
assert (root / 'boreal_tz_kernels.so').is_file(), f'missing .so in {root}'
assert (path.parent / 'data' / 'boreal_tz.tzbin').is_file(), 'missing boreal_tz.tzbin'
assert (path.parent / 'data' / 'tz_asset_manifest.json').is_file(), 'missing tz_asset_manifest.json'
ok = m.available()
print('mojo available', ok, 'root', root)
assert ok, 'boreal_tz_kernels failed to load from package'
"; then
    log_pass "import + mojo + tzbin py${py}"
  else
    log_fail "import + mojo + tzbin py${py}"
    pixi_conda_test_cleanup "${work}"
    continue
  fi

  echo "=== pytest (not bench and not io and not live) python ${py} ==="
  if pixi_conda_test_run "${work}" env -u PYTHONPATH PYTHONNOUSERSITE=1 \
    pytest -q -m "not bench and not io and not live" "${ROOT}/tests"; then
    log_pass "pytest py${py}"
  else
    log_fail "pytest py${py}"
  fi

  pixi_conda_test_cleanup "${work}"
done

echo "=== boreal-tz conda test summary: ${PASS} passed, ${FAIL} failed ==="
[[ "${FAIL}" -eq 0 ]]
