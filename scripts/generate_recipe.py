#!/usr/bin/env python3
"""Generate conda-recipe/recipe.yaml from pyproject.toml + hatch version."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

from jinja2 import Environment, FileSystemLoader

ROOT = Path(__file__).parent.parent
PYPROJECT_PATH = ROOT / "pyproject.toml"
RECIPE_TEMPLATE_PATH = ROOT / "conda-recipe"
RECIPE_TEMPLATE_NAME = "recipe.yaml.jinja"
OUTPUT_RECIPE_PATH = ROOT / "conda-recipe/recipe.yaml"

SKIP_RUN_DEPS = frozenset({"python", "pytest", "mojo"})

with open(PYPROJECT_PATH, "rb") as f:
    pyproject_data = tomllib.load(f)

project_data = pyproject_data["project"]
pixi_data = pyproject_data["tool"]["pixi"]

pretend = (
    os.environ.get("HATCH_VCS_PRETEND_VERSION") or os.environ.get("SETUPTOOLS_SCM_PRETEND_VERSION") or ""
).strip()
if pretend:
    version = pretend
else:
    result = subprocess.run(
        [sys.executable, "-m", "hatch", "version"],
        capture_output=True,
        text=True,
        check=True,
    )
    version = result.stdout.strip()
# Conda versions must not contain PEP 440 local (+g...) segments.
version = version.split("+", 1)[0]


def conda_build_number(version_str: str) -> int:
    """Derive conda recipe build number from hatch / calver / semver versions."""
    parts = version_str.split(".")
    for idx in (2, 1):
        if len(parts) > idx:
            match = re.match(r"^(\d+)", parts[idx])
            if match:
                return int(match.group(1))
    return 0


build_number = conda_build_number(version)

name = project_data["name"]
summary = project_data.get("description", "")
homepage = project_data.get("urls", {}).get("Homepage", "")
license_str = project_data.get("license", "")
if isinstance(license_str, dict):
    license_str = license_str.get("text") or license_str.get("file") or ""
SPDX_LICENSE_MAP = {
    "GPL-3.0": "GPL-3.0-only",
    "LGPL-3.0": "LGPL-3.0-only",
}
license_str = SPDX_LICENSE_MAP.get(license_str, license_str) or "LGPL-3.0-or-later"


max_pin = pixi_data.get("dependencies", {}).get("max", "").strip()
if not max_pin:
    raise SystemExit("ERROR: missing [tool.pixi.dependencies].max in pyproject.toml")
max_spec = f"max {max_pin}"


def pixi_pin_to_conda(dep_name: str, pin: str) -> str:
    """Format a pixi dependency pin as a conda/mamba match spec."""
    if dep_name == "max":
        return max_spec
    if not pin or pin == "*":
        return dep_name
    if pin[0] in "=><!":
        return f"{dep_name} {pin}"
    return f"{dep_name}{pin}"


def conda_run_dependencies(pixi_deps: dict) -> list[str]:
    specs: list[str] = []
    for dep_name, pin in pixi_deps.items():
        if dep_name in SKIP_RUN_DEPS:
            continue
        if isinstance(pin, str):
            specs.append(pixi_pin_to_conda(dep_name, pin))
        else:
            specs.append(dep_name)
    return sorted(specs)


run_dependencies = conda_run_dependencies(pixi_data.get("dependencies", {}))

env = Environment(
    loader=FileSystemLoader(RECIPE_TEMPLATE_PATH),
    trim_blocks=True,
    lstrip_blocks=True,
)
template = env.get_template(RECIPE_TEMPLATE_NAME)

rendered = template.render(
    name=name,
    version=version,
    build_number=build_number,
    homepage=homepage,
    license=license_str,
    summary=summary,
    max_spec=max_spec,
    dependencies=run_dependencies,
)

with open(OUTPUT_RECIPE_PATH, "w") as f:
    f.write(rendered + "\n")

print(f"Generated {OUTPUT_RECIPE_PATH} for {name} version {version}")
