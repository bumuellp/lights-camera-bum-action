#!/usr/bin/env bash
# ==============================================================================
# Install SHA256-verified helm-unittest plugin if not already present
# ==============================================================================
set -euo pipefail

HELM_UNITTEST_VERSION="${HELM_UNITTEST_VERSION:-v0.7.2}"
HELM_UNITTEST_SHA256="${HELM_UNITTEST_SHA256:-}"

if helm plugin list | awk 'NR>1 && $1 == "unittest" {found=1} END {exit !found}'; then
	echo "helm-unittest plugin already installed."
	exit 0
fi

ARCH="$(uname -m)"
case "$ARCH" in
x86_64 | amd64)
	PKG_ARCH="amd64"
	DEFAULT_SHA256="25a9a7867eff63e567511cc488b370f22ea06ae8d2bdb0a418de7ab83a143b9e"
	;;
aarch64 | arm64)
	PKG_ARCH="arm64"
	DEFAULT_SHA256="f846181c854d6330b255acb22c8864cd5f1feb79190e3dca5e425428112926e8"
	;;
*)
	echo "ERROR: Unsupported architecture: ${ARCH}" >&2
	exit 1
	;;
esac

if [ -n "$HELM_UNITTEST_SHA256" ]; then
	EXPECTED_SHA256="$HELM_UNITTEST_SHA256"
elif [ "$HELM_UNITTEST_VERSION" = "v0.7.2" ]; then
	EXPECTED_SHA256="$DEFAULT_SHA256"
else
	echo "ERROR: HELM_UNITTEST_SHA256 must be provided when HELM_UNITTEST_VERSION != v0.7.2" >&2
	exit 1
fi

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

TARBALL="helm-unittest-linux-${PKG_ARCH}-${HELM_UNITTEST_VERSION#v}.tgz"
URL="https://github.com/helm-unittest/helm-unittest/releases/download/${HELM_UNITTEST_VERSION}/${TARBALL}"

curl -fsSL --proto '=https' --tlsv1.2 -o "${TMP_DIR}/${TARBALL}" "$URL"
echo "${EXPECTED_SHA256}  ${TMP_DIR}/${TARBALL}" | sha256sum -c -

PLUGIN_DIR="$(helm env HELM_PLUGINS)/helm-unittest"
mkdir -p "$PLUGIN_DIR"
tar -xzf "${TMP_DIR}/${TARBALL}" -C "$PLUGIN_DIR"
