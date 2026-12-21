#!/usr/bin/env bash
# DEMO STUB – your repository already has .github/workflows/scripts/deploy_bundle.sh.
# Keep your existing script; this stub only lets the demo run end to end.
set -euo pipefail
databricks bundle deploy -t "${TARGET:?}"
