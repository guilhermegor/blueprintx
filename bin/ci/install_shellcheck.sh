#!/usr/bin/env bash
# Install the pinned, checksum-verified ShellCheck for the root CI jobs (Linux x86_64).
# The root pre-commit hooks pin the same version through shellcheck-py.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
STR_VERSION="0.12.0"
STR_SHA256="28827970d4166f58329182a0593f506ea54b40e34f18414ff43392baff9dc754"

if ! grep -qF "shellcheck-py==${STR_VERSION}." "$REPO_ROOT/.pre-commit-config.yaml"; then
	echo ".pre-commit-config.yaml does not pin shellcheck-py ${STR_VERSION}" >&2
	exit 1
fi

str_tmp="$(mktemp -d)"
curl -fsSL -o "$str_tmp/shellcheck.tar.xz" \
	"https://github.com/koalaman/shellcheck/releases/download/v${STR_VERSION}/shellcheck-v${STR_VERSION}.linux.x86_64.tar.xz"
echo "${STR_SHA256}  $str_tmp/shellcheck.tar.xz" | sha256sum -c -
tar -xJf "$str_tmp/shellcheck.tar.xz" -C "$str_tmp" --strip-components=1
sudo install -m 755 "$str_tmp/shellcheck" /usr/local/bin/shellcheck
rm -rf "$str_tmp"

# The runner ships its own copy; fail if PATH still resolves to that one.
shellcheck --version | grep -xF "version: ${STR_VERSION}" >/dev/null
