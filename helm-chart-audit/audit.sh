#!/usr/bin/env bash
# ==============================================================================
# Render Helm charts and run kubeconform, kube-score, and Trivy config audits
# ==============================================================================
set -euo pipefail
shopt -s nullglob

BIN_DIR="${BIN_DIR:-${HOME}/.local/share/helm-audit-tools}"
BIN_DIR="${BIN_DIR/#\~/${HOME}}"
if [ -d "$BIN_DIR" ]; then
	export PATH="${BIN_DIR}:${PATH}"
fi

CHARTS_DIR="${CHARTS_DIR:-charts}"
CHARTS="${CHARTS:-}"
K8S_VERSION="${K8S_VERSION:-1.36.4}"
K8S_MINOR="${K8S_MINOR:-v1.36}"
SKIP_CRDS="${SKIP_CRDS-HelmChart,HelmChartConfig}"
CHART_NAMESPACES="${CHART_NAMESPACES:-}"
CHART_KUBE_SCORE_IGNORES="${CHART_KUBE_SCORE_IGNORES:-}"
DEFAULT_KUBE_SCORE_IGNORES="${DEFAULT_KUBE_SCORE_IGNORES-pod-networkpolicy}"
COMBINED_KUBE_SCORE="${COMBINED_KUBE_SCORE:-}"
TRIVY_CONFIG="${TRIVY_CONFIG:-trivy.yaml}"
TRIVY_IGNOREFILE="${TRIVY_IGNOREFILE:-.trivyignore.yaml}"
SKIP_KUBECONFORM="${SKIP_KUBECONFORM:-false}"
SKIP_TRIVY="${SKIP_TRIVY:-false}"

CRDS_CATALOG_SHA="b50f3fbc45169a14b6d2d3f767b32fd96ef4a3fa"
SCHEMA_CRD="https://raw.githubusercontent.com/datreeio/CRDs-catalog/${CRDS_CATALOG_SHA}/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"

combined_out=""
if [ -n "${RENDER_DIR:-}" ]; then
	mkdir -p "$RENDER_DIR"
	trap 'if [ -n "${combined_out:-}" ] && [ -f "$combined_out" ]; then rm -f "$combined_out"; fi' EXIT
else
	RENDER_DIR="$(mktemp -d)"
	trap 'rm -rf "$RENDER_DIR"; if [ -n "${combined_out:-}" ] && [ -f "$combined_out" ]; then rm -f "$combined_out"; fi' EXIT
fi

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
	echo "ERROR: No application Helm charts found to audit." >&2
	exit 1
fi

lookup_chart_setting() {
	local mapping="$1"
	local cname="$2"
	local fallback="$3"
	local pairs=()
	local pair key val

	IFS=$' \t\n' read -r -d '' -a pairs <<<"$mapping" || true
	for pair in "${pairs[@]}"; do
		[ -n "$pair" ] || continue
		key="${pair%%=*}"
		val="${pair#*=}"
		if [ "$key" = "$cname" ]; then
			printf '%s' "$val"
			return 0
		fi
	done
	printf '%s' "$fallback"
}

audit_manifest() {
	local cname="$1"
	local out="$2"
	local ignores

	if [ ! -s "$out" ]; then
		echo "Skipping empty rendered output: ${out}"
		return 0
	fi

	if [ "$SKIP_KUBECONFORM" != "true" ]; then
		echo "=== Kubeconform: ${out} ==="
		local kc_args=(
			-summary -strict
			-kubernetes-version "$K8S_VERSION"
			-schema-location default
			-schema-location "$SCHEMA_CRD"
		)
		if [ -n "$SKIP_CRDS" ]; then
			kc_args+=(-skip "$SKIP_CRDS")
		fi
		kubeconform "${kc_args[@]}" "$out"
	fi

	echo "=== Kube-score (standalone): ${out} ==="
	ignores="$(lookup_chart_setting "$CHART_KUBE_SCORE_IGNORES" "$cname" "$DEFAULT_KUBE_SCORE_IGNORES")"
	local ks_args=(score --kubernetes-version "$K8S_MINOR")
	if [ -n "$ignores" ]; then
		ks_args+=(--ignore-test "$ignores")
	fi
	kube-score "${ks_args[@]}" "$out"
}

for chart in "${app_charts[@]}"; do
	helm dependency update "$chart"
	cname="$(basename "$chart")"
	ns="$(lookup_chart_setting "$CHART_NAMESPACES" "$cname" "default")"

	default_out="${RENDER_DIR}/${cname}-default.yaml"
	echo "=== Rendering ${chart} (default values, namespace=${ns}) ==="
	helm template "ci-default" "$chart" --namespace "$ns" >"$default_out"
	audit_manifest "$cname" "$default_out"

	for vf in "${chart}"/ci/*-values.yaml; do
		[ -e "$vf" ] || continue
		fname="$(basename "$vf" .yaml)"
		out="${RENDER_DIR}/${cname}-${fname}.yaml"
		echo "=== Rendering ${chart} (${fname}) ==="
		helm template "ci-${fname}" "$chart" --namespace "$ns" -f "$vf" >"$out"
		audit_manifest "$cname" "$out"
	done
done

if [ -n "$COMBINED_KUBE_SCORE" ]; then
	echo "=== Combined multi-chart kube-score ==="
	combined_out="$(mktemp)"
	: >"$combined_out"
	while IFS= read -r line || [ -n "$line" ]; do
		line="${line#"${line%%[![:space:]]*}"}"
		[ -n "$line" ] || continue
		case "$line" in
		\#*) continue ;;
		esac
		read -r rel chart_dir vf <<<"$line"
		if [ -z "${rel:-}" ] || [ -z "${chart_dir:-}" ] || [ -z "${vf:-}" ]; then
			echo "ERROR: Invalid combined-kube-score spec line: '${line}'" >&2
			exit 1
		fi
		helm template "$rel" "$chart_dir" -f "$vf" >>"$combined_out"
	done <<<"$COMBINED_KUBE_SCORE"

	if [ -s "$combined_out" ]; then
		kube-score score --kubernetes-version "$K8S_MINOR" "$combined_out"
	fi
fi

if [ "$SKIP_TRIVY" != "true" ]; then
	echo "=== Trivy Misconfiguration Scan on Rendered Manifests ==="
	trivy_args=(config)
	if [ -n "$TRIVY_CONFIG" ] && [ -f "$TRIVY_CONFIG" ]; then
		trivy_args+=(--config "$TRIVY_CONFIG")
	elif [ -n "$TRIVY_CONFIG" ] && [ "$TRIVY_CONFIG" != "trivy.yaml" ]; then
		echo "ERROR: trivy-config file not found: '${TRIVY_CONFIG}'." >&2
		exit 1
	else
		trivy_args+=(--exit-code 1)
	fi
	if [ -n "$TRIVY_IGNOREFILE" ] && [ -f "$TRIVY_IGNOREFILE" ]; then
		trivy_args+=(--ignorefile "$TRIVY_IGNOREFILE")
	elif [ -n "$TRIVY_IGNOREFILE" ] && [ "$TRIVY_IGNOREFILE" != ".trivyignore.yaml" ]; then
		echo "ERROR: trivy-ignorefile not found: '${TRIVY_IGNOREFILE}'." >&2
		exit 1
	fi
	trivy "${trivy_args[@]}" "$RENDER_DIR"
fi
