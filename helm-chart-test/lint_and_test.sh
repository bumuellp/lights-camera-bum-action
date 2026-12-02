#!/usr/bin/env bash
# ==============================================================================
# Lint library/application Helm charts, run helm unittest, and optional ct lint
# ==============================================================================
set -euo pipefail
shopt -s nullglob

CHARTS_DIR="${CHARTS_DIR:-charts}"
CHARTS="${CHARTS:-}"
CT_CONFIG="${CT_CONFIG:-ct.yaml}"
RUN_CT="${RUN_CT:-true}"
GITHUB_EVENT_NAME="${GITHUB_EVENT_NAME:-}"

discovered=()
if [ -n "$CHARTS" ]; then
	IFS=$' \t\n' read -r -d '' -a discovered <<<"$CHARTS" || true
else
	for chart_yaml in "${CHARTS_DIR}"/*/Chart.yaml; do
		[ -f "$chart_yaml" ] || continue
		discovered+=("${chart_yaml%/Chart.yaml}")
	done
fi

if [ "${#discovered[@]}" -eq 0 ]; then
	echo "ERROR: No Helm charts found in '${CHARTS_DIR}'." >&2
	exit 1
fi

lib_charts=()
app_charts=()
for chart in "${discovered[@]}"; do
	if [ ! -f "${chart}/Chart.yaml" ]; then
		echo "ERROR: Chart.yaml not found in '${chart}'." >&2
		exit 1
	fi
	ctype="$(awk -F': *' '/^type:/ {print $2; exit}' "${chart}/Chart.yaml" | tr -d "\"' \r")"
	if [ "$ctype" = "library" ]; then
		lib_charts+=("$chart")
	else
		app_charts+=("$chart")
	fi
done

for chart in "${lib_charts[@]}"; do
	echo "=== Linting library chart ${chart} ==="
	helm lint --strict "$chart"
done

for chart in "${app_charts[@]}"; do
	echo "=== Updating dependencies for ${chart} ==="
	helm dependency update "$chart"

	echo "=== Linting ${chart} (default values) ==="
	helm lint --strict "$chart"

	for vf in "${chart}"/ci/*-values.yaml; do
		[ -e "$vf" ] || continue
		echo "=== Linting ${chart} with ${vf} ==="
		helm lint --strict "$chart" -f "$vf"
	done
done

for chart in "${app_charts[@]}"; do
	if [ -d "${chart}/tests" ]; then
		echo "=== Running helm unittest for ${chart} ==="
		helm unittest "$chart"
	fi
done

if [ "$RUN_CT" = "true" ] && [ "$GITHUB_EVENT_NAME" = "pull_request" ] && [ -n "$CT_CONFIG" ]; then
	if [ -f "$CT_CONFIG" ]; then
		echo "=== Running chart-testing (ct lint) ==="
		ct lint --config "$CT_CONFIG"
	elif [ "$CT_CONFIG" != "ct.yaml" ]; then
		echo "ERROR: ct-config file not found: '${CT_CONFIG}'." >&2
		exit 1
	fi
fi
