"""Hatch hook: ship prebuilt Mojo ``boreal_tz_kernels.so`` in wheels.

Editable installs skip compilation and keep the ``mojo.importer`` + ``.mojo``
fallback. Wheel / conda package builds run ``scripts/build_mojo_extensions.sh``
and force-include the resulting shared library.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class MojoExtensionBuildHook(BuildHookInterface):
    PLUGIN_NAME = "mojo-ext"

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if version == "editable":
            return

        root = Path(self.root)
        script = root / "scripts" / "build_mojo_extensions.sh"
        if not script.is_file():
            raise FileNotFoundError(f"missing {script}")

        env = os.environ.copy()
        subprocess.check_call(["bash", str(script)], cwd=str(root), env=env)

        force = build_data.setdefault("force_include", {})
        src = root / "src" / "boreal_tz_kernels.so"
        if not src.is_file():
            raise FileNotFoundError(f"expected {src} after Mojo extension build")
        force[str(src)] = "boreal_tz_kernels.so"

        for rel in ("boreal/tz/data/boreal_tz.tzbin", "boreal/tz/data/tz_asset_manifest.json"):
            data_src = root / "src" / rel
            if not data_src.is_file():
                raise FileNotFoundError(f"expected {data_src}; run `boreal-tz rebuild-asset` first")
            force[str(data_src)] = rel
