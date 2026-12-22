#!/usr/bin/env bash
# Hatch wheel overlay: boreal-tz_<calver>_all.ssm (lib/python + boreal-tz CLI).
# Load with py312, then apps/boreal-tz/<YYYY.M>/<N>. Does not ship an interpreter.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck source=../lib_mojo_isa.sh
source "${ROOT}/scripts/lib_mojo_isa.sh"

cd "${ROOT}"

version=""
if command -v pixi >/dev/null 2>&1; then
  version="$(pixi run -e packaging hatch version 2>/dev/null | tail -n1 | tr -d '[:space:]')"
fi
if [[ -z "${version}" ]]; then
  echo "ssm-package: could not resolve hatch version" >&2
  exit 1
fi

if [[ "${version}" == *dev* || ! "${version}" =~ ^20[0-9]{2}\.[0-9]+\.[0-9]+$ ]]; then
  if [[ "${BOREAL_TZ_SSM_ALLOW_DEV:-0}" != "1" ]]; then
    echo "ssm-package: refusing version '${version}' (want CalVer YYYY.M.N; set BOREAL_TZ_SSM_ALLOW_DEV=1 for snapshots)" >&2
    exit 1
  fi
  version="$(printf '%s' "${version}" | tr '+/' '--')"
fi

pkg_name="boreal-tz_${version}_all"
echo "SSM overlay package: ${pkg_name} (hatch wheel -> lib/python)"

work="$(mktemp -d "${TMPDIR:-/tmp}/boreal-tz-ssm.XXXXXX")"
trap 'rm -rf "${work}"' EXIT

rm -rf "${ROOT}/dist"
pixi run -e packaging hatch build -t wheel
wheel="$(ls -1 "${ROOT}/dist"/boreal_tz-*.whl "${ROOT}/dist"/boreal-tz-*.whl 2>/dev/null | head -n1 || true)"
if [[ -z "${wheel}" ]]; then
  echo "ssm-package: hatch did not produce a wheel in dist/" >&2
  exit 1
fi

ssm_root="${work}/${pkg_name}"
lib_dir="${ssm_root}/lib/python"
mkdir -p "${lib_dir}" "${ssm_root}/.ssm.d" "${ssm_root}/bin" "${ssm_root}/etc/profile.d"
python3 -m zipfile -e "${wheel}" "${lib_dir}"

mapfile -t so_files < <(find "${lib_dir}" -name 'boreal_tz_kernels.so' | sort)
if [[ "${#so_files[@]}" -eq 0 ]]; then
  echo "ssm-package: no boreal_tz_kernels.so in wheel" >&2
  exit 1
fi
chmod a+x "${so_files[@]}"
boreal_tz_assert_no_avx512 "${so_files[@]}"
boreal_tz_assert_ldd_ok "${so_files[@]}"

if [[ ! -f "${lib_dir}/boreal/tz/data/boreal_tz.tzbin" ]]; then
  echo "ssm-package: missing boreal/tz/data/boreal_tz.tzbin in wheel" >&2
  exit 1
fi

python3 - "${lib_dir}" "${ssm_root}/bin" <<'PY'
import sys
from pathlib import Path

lib_dir = Path(sys.argv[1])
bin_dir = Path(sys.argv[2])
for dist_info in lib_dir.glob("*.dist-info"):
    ep = dist_info / "entry_points.txt"
    if not ep.is_file():
        continue
    section = None
    for raw in ep.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
            continue
        if section == "console_scripts" and "=" in line:
            name, target = [s.strip() for s in line.split("=", 1)]
            module, func = target.split(":", 1)
            script = bin_dir / name
            script.write_text(
                f"""#!/usr/bin/env python3
import os
import sys

_script_dir = os.path.dirname(os.path.realpath(__file__))
_pkg_root = os.path.abspath(os.path.join(_script_dir, os.pardir))
_lib_path = os.path.join(_pkg_root, "lib", "python")
if os.path.isdir(_lib_path) and _lib_path not in sys.path:
    sys.path.insert(0, _lib_path)

def _run():
    module = __import__("{module}", fromlist=["{func}"])
    func = getattr(module, "{func}")
    return func()

if __name__ == "__main__":
    sys.exit(_run())
""",
                encoding="utf-8",
            )
            script.chmod(0o755)
PY

cat > "${ssm_root}/etc/profile.d/boreal-tz.sh" <<'EOF'
# Overlay on py312: PYTHONPATH + MAX runtime libs. No interpreter.
_boreal_tz_pkg="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
_lib="${_boreal_tz_pkg}/lib/python"
case ":${PYTHONPATH:-}:" in
  *":${_lib}:"*) ;;
  *) export PYTHONPATH="${_lib}${PYTHONPATH:+:${PYTHONPATH}}" ;;
esac
if [[ -n "${CONDA_PREFIX:-}" && -d "${CONDA_PREFIX}/lib" ]]; then
  case ":${LD_LIBRARY_PATH:-}:" in
    *":${CONDA_PREFIX}/lib:"*) ;;
    *) export LD_LIBRARY_PATH="${CONDA_PREFIX}/lib${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}" ;;
  esac
fi
export BOREAL_TZ_PREFIX="${_boreal_tz_pkg}"
unset _boreal_tz_pkg _lib
EOF

python3 - "${ssm_root}/.ssm.d/control.json" "${pkg_name}" "${version}" <<'PY'
import datetime
import json
import os
import subprocess
import sys
from pathlib import Path

path, pkg_name, version = sys.argv[1], sys.argv[2], sys.argv[3]
host = subprocess.run(["hostname", "-f"], capture_output=True, text=True, check=False).stdout.strip()
uname = subprocess.run(["uname", "-a"], capture_output=True, text=True, check=False).stdout.strip()
control = {
    "name": "boreal-tz",
    "version": version,
    "platform": "all",
    "maintainer": "CMDS",
    "description": "boreal-tz overlay (wheel + AVX2 Mojo .so + NRCan/TBB .tzbin; load py312 first)",
    "x-build-date": datetime.datetime.now().strftime("%c"),
    "x-build-platform": os.getenv("BASE_ARCH", "unknown"),
    "x-build-host": host,
    "x-build-user": os.getenv("USER", "unknown"),
    "x-build-uname": uname,
    "x-package": pkg_name,
}
Path(path).write_text(json.dumps(control, indent=4) + "\n", encoding="utf-8")
PY

archive="${work}/${pkg_name}.ssm"
tar -C "${work}" -czf "${archive}" "${pkg_name}"

user="${USER:-unknown}"
mkdir -p "/tmp/${user}" "${HOME}/public"
dest_tmp="/tmp/${user}/${pkg_name}.ssm"
dest_pub="${HOME}/public/${pkg_name}.ssm"
cp -f "${archive}" "${dest_tmp}"
cp -f "${archive}" "${dest_pub}"
echo "Package is here: ${dest_tmp}"
echo "Also copied to: ${dest_pub}"
tar -tzf "${dest_tmp}" | head -n 40 || true
