#!/usr/bin/env bash
# Run with Pillow installed to regenerate the README demo.
set -euo pipefail
SCRIPT_DIR=$(cd -- "$(dirname -- "$0")" && pwd)
python "$SCRIPT_DIR/record_demo.py"
