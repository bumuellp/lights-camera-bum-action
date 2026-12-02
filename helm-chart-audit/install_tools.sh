#!/usr/bin/env bash
# ==============================================================================
# Install SHA256-verified kubeconform, kube-score, and trivy binaries
# ==============================================================================
set -euo pipefail

BIN_DIR="${BIN_DIR:-${HOME}/.local/share/helm-audit-tools}"
BIN_DIR="${BIN_DIR/#\~/${HOME}}"
SKIP_KUBECONFORM="${SKIP_KUBECONFORM:-false}"
SKIP_TRIVY="${SKIP_TRIVY:-false}"

ARCH="$(uname -m)"
case "$ARCH" in
x86_64 | amd64) ;;
*)
	echo "ERROR: Unsupported architecture for audit tools: ${ARCH} (linux/amd64 only)" >&2
	exit 1
	;;
esac

mkdir -p "$BIN_DIR"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

KUBECONFORM_VERSION="v0.6.7"
KUBECONFORM_SHA256="95f14e87aa28c09d5941f11bd024c1d02fdc0303ccaa23f61cef67bc92619d73"

KUBESCORE_VERSION="v1.18.0"
KUBESCORE_SHA256="2f4c3a43045ac4006fa1adcf970660828d2df09c4e9165bafe27d36479fa355a"

TRIVY_VERSION="v0.76.2"
TRIVY_SHA256="bc0fc726e017b8927a62b2d3531d7a84ee01769daf5c99ed866dced54089fdbf"

install_verified_tool() {
	local target_bin="$1"
	local version="$2"
	local url="$3"
	local expected_sha="$4"
	local archive="${target_bin}.tar.gz"
	local marker="${BIN_DIR}/.${target_bin}-version"

	if [ -x "${BIN_DIR}/${target_bin}" ] && [ -f "$marker" ] && [ "$(cat "$marker")" = "$version" ]; then
		echo "${target_bin} ${version} already installed."
		return 0
	fi

	echo "Installing ${target_bin} ${version}..."
	curl -fsSL --proto '=https' --tlsv1.2 -o "${TMP_DIR}/${archive}" "$url"
	echo "${expected_sha}  ${TMP_DIR}/${archive}" | sha256sum -c -
	tar -xzf "${TMP_DIR}/${archive}" -C "$BIN_DIR" "$target_bin"
	chmod +x "${BIN_DIR}/${target_bin}"
	printf '%s' "$version" >"$marker"
}

if [ "$SKIP_KUBECONFORM" != "true" ]; then
	install_verified_tool \
		"kubeconform" \
		"$KUBECONFORM_VERSION" \
		"https://github.com/yannh/kubeconform/releases/download/${KUBECONFORM_VERSION}/kubeconform-linux-amd64.tar.gz" \
		"$KUBECONFORM_SHA256"
fi

install_verified_tool \
	"kube-score" \
	"$KUBESCORE_VERSION" \
	"https://github.com/zegl/kube-score/releases/download/${KUBESCORE_VERSION}/kube-score_${KUBESCORE_VERSION#v}_linux_amd64.tar.gz" \
	"$KUBESCORE_SHA256"

if [ "$SKIP_TRIVY" != "true" ]; then
	install_verified_tool \
		"trivy" \
		"$TRIVY_VERSION" \
		"https://github.com/aquasecurity/trivy/releases/download/${TRIVY_VERSION}/trivy_${TRIVY_VERSION#v}_Linux-64bit.tar.gz" \
		"$TRIVY_SHA256"
fi

if [ -n "${GITHUB_PATH:-}" ]; then
	echo "$BIN_DIR" >>"$GITHUB_PATH"
fi
