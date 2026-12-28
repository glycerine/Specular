#!/usr/bin/env bash
set -euo pipefail
dir="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "${SPECULAR_PYTHON:-python3}" -I "$dir/../../src/specular/phaselib.py" veil "$@"
