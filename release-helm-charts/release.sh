#!/usr/bin/env bash
# ==============================================================================
# Package and idempotently push non-library Helm charts to an OCI registry
# ==============================================================================
set -euo pipefail
shopt -s nullglob

: "${REGISTRY_TOKEN:?REGISTRY_TOKEN must be set}"
: "${REGISTRY_USER:?REGISTRY_USER must be set}"

CHARTS_DIR="${CHARTS_DIR:-charts}"
CHARTS="${CHARTS:-}"
REGISTRY_HOST="${REGISTRY_HOST:-}"
REGISTRY="${REGISTRY:-}"
REPOSITORY_OWNER="${REPOSITORY_OWNER:-}"

if [ -z "$REGISTRY" ]; then
	: "${REPOSITORY_OWNER:?REPOSITORY_OWNER or REGISTRY must be set}"
	REGISTRY_HOST="${REGISTRY_HOST:-ghcr.io}"
	owner_lower="$(printf '%s' "$REPOSITORY_OWNER" | tr '[:upper:]' '[:lower:]')"
	REGISTRY="oci://${REGISTRY_HOST}/${owner_lower}/charts"
else
	REGISTRY="${REGISTRY%/}"
	if [ -z "$REGISTRY_HOST" ]; then
		stripped="${REGISTRY#oci://}"
		REGISTRY_HOST="${stripped%%/*}"
	fi
fi

if [ -n "${PKG_DIR:-}" ]; then
	mkdir -p "$PKG_DIR"
	CLEAN_PKG_DIR="false"
else
	PKG_DIR="$(mktemp -d)"
	CLEAN_PKG_DIR="true"
fi

cleanup() {
	helm registry logout "$REGISTRY_HOST" >/dev/null 2>&1 || true
	if [ "$CLEAN_PKG_DIR" = "true" ]; then
		rm -rf "$PKG_DIR"
	fi
}
trap cleanup EXIT

discovered=()
if [ -n "$CHARTS" ]; then
	IFS=$' \t\n' read -r -d '' -a discovered <<<"$CHARTS" || true
else
	for chart_yaml in "${CHARTS_DIR}"/*/Chart.yaml; do
		[ -f "$chart_yaml" ] || continue
		discovered+=("${chart_yaml%/Chart.yaml}")
	done
fi

app_charts=()
for chart in "${discovered[@]}"; do
	if [ ! -f "${chart}/Chart.yaml" ]; then
		echo "ERROR: Chart.yaml not found in '${chart}'." >&2
		exit 1
	fi
	ctype="$(awk -F': *' '/^type:/ {print $2; exit}' "${chart}/Chart.yaml" | tr -d "\"' \r")"
	if [ "$ctype" != "library" ]; then
		app_charts+=("$chart")
	fi
done

if [ "${#app_charts[@]}" -eq 0 ]; then
	echo "ERROR: No application Helm charts found to release." >&2
	exit 1
fi

printf '%s\n' "$REGISTRY_TOKEN" | helm registry login "$REGISTRY_HOST" -u "$REGISTRY_USER" --password-stdin

for chart in "${app_charts[@]}"; do
	meta="$(helm show chart "$chart")"
	name="$(printf '%s\n' "$meta" | awk -F': *' '/^name:/ {print $2; exit}' | tr -d "\"' \r")"
	version="$(printf '%s\n' "$meta" | awk -F': *' '/^version:/ {print $2; exit}' | tr -d "\"' \r")"

	if [ -z "$name" ] || [ -z "$version" ]; then
		echo "ERROR: Failed to resolve name/version for ${chart}" >&2
		exit 1
	fi

	if helm show chart "${REGISTRY}/${name}" --version "$version" >/dev/null 2>&1; then
		echo "Skipping ${name}:${version} (already published at ${REGISTRY}/${name})"
		continue
	fi

	echo "Packaging and pushing ${name}:${version} -> ${REGISTRY}"
	helm dependency update "$chart"
	helm package "$chart" --destination "$PKG_DIR"
	helm push "${PKG_DIR}/${name}-${version}.tgz" "$REGISTRY"
done
