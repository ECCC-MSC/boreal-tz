# Packaging

`boreal-tz` is distributed as a **Conda package** (`linux-64`, Python 3.12–3.14) via `CMDS/ci-components/conda-publish@v1.1.0`. Per-library SSM overlays are retired.

## Channels

```toml
channels = [
  "https://conda.modular.com/max-nightly",
  "fortiers",
  "conda-forge",
]
channel-priority = "disabled"
```
