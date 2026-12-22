#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck source=env_common.sh
source "${ROOT}/scripts/conda/env_common.sh"

bash "${ROOT}/scripts/conda/reindex_channel.sh" "${BOREAL_TZ_CONDA_OUTPUT}"
echo "Channel indexed: file://${BOREAL_TZ_CONDA_OUTPUT}"
