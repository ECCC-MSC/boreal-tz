#!/usr/bin/env bash
# Consumer-style validation: install boreal-tz from the internal conda channel (or local build/channel).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck source=env_common.sh
source "${ROOT}/scripts/conda/env_common.sh"

ensure_pixi_ci

SOURCE="${BOREAL_TZ_TEST_PUBLISH_SOURCE:-prod}"  # prod | build
PY="${BOREAL_TZ_TEST_PUBLISH_PYTHON:-3.12}"
PY="${PY%% *}"

if [[ "${SOURCE}" == "build" ]]; then
  CHANNEL_ROOT="${BOREAL_TZ_CONDA_OUTPUT}"
else
  CHANNEL_ROOT="${BOREAL_TZ_PUBLISH_DIR}"
fi

if ! ls "${CHANNEL_ROOT}/linux-64"/boreal-tz-*.conda &>/dev/null; then
  echo "No boreal-tz packages under ${CHANNEL_ROOT}/linux-64" >&2
  exit 1
fi
if [[ ! -f "${CHANNEL_ROOT}/linux-64/repodata.json" ]]; then
  echo "Missing repodata.json in ${CHANNEL_ROOT}" >&2
  exit 1
fi

echo "=== test-publish from ${SOURCE} (${CHANNEL_ROOT}) py${PY} ==="
unset LD_LIBRARY_PATH
export CONDA_TEST_CHANNEL="${CHANNEL_ROOT}"
work="$(pixi_conda_test_workdir "${PY}")-${SOURCE}"
rm -rf "${work}"

cat > "${work}_prep" <<EOF
EOF
rm -f "${work}_prep"

mkdir -p "${work}"
cat > "${work}/pixi.toml" <<EOF
[workspace]
channels = ["file://${CHANNEL_ROOT}", "${BOREAL_TZ_MAX_CHANNEL}", "fortiers", "conda-forge"]
platforms = ["linux-64"]
channel-priority = "disabled"

[dependencies]
python = "${PY}.*"
max = "==26.8.0.dev2026111105"
shapely = ">=2.0"
pandas = ">=2"
pyarrow = ">=16"
netcdf4 = "*"
pytest = "*"
$(pixi_conda_test_pkg_dep "${PY}")
EOF

pixi_conda_test_install "${work}"
pixi_conda_test_run "${work}" python -c "
from pathlib import Path
import boreal.tz
import boreal.tz._mojo as m
path = Path(boreal.tz.__file__).resolve()
assert 'site-packages' in str(path), path
assert m.available(), 'boreal_tz_kernels failed to load'
print('Consumer gate OK:', boreal.tz.__version__, path)
"
pixi_conda_test_run "${work}" env -u PYTHONPATH PYTHONNOUSERSITE=1 \
  pytest -q -m "not bench and not io and not live" "${ROOT}/tests"
pixi_conda_test_cleanup "${work}"
