#!/usr/bin/env bash
# ==============================================================================
# Install the plugins of a Packer template and validate it
# ==============================================================================
set -euo pipefail

TEMPLATE="${TEMPLATE:-.}"
VAR_FILE="${VAR_FILE:-}"

args=()
if [ -n "$VAR_FILE" ]; then
	args+=("-var-file=$VAR_FILE")
fi

packer init "$TEMPLATE"
packer validate "${args[@]}" "$TEMPLATE"
