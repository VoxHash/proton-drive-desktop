#!/usr/bin/env bash
# Update packaging/arch/PKGBUILD pkgver + sha256sums from a GitHub Release SHA256SUMS.
# Usage:
#   ./scripts/aur-sync-sums.sh              # latest release
#   ./scripts/aur-sync-sums.sh v1.22.0      # pin tag
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PKGBUILD="$ROOT/packaging/arch/PKGBUILD"
REPO="VoxHash/proton-drive-desktop"
TAG="${1:-}"

if [ -z "$TAG" ]; then
  TAG="$(curl -fsSL "https://api.github.com/repos/${REPO}/releases/latest" \
    | python3 -c 'import json,sys; print(json.load(sys.stdin)["tag_name"])')"
fi

VERSION="${TAG#v}"
SUMS_URL="https://github.com/${REPO}/releases/download/${TAG}/SHA256SUMS"
TARBALL="proton-drive-desktop-${VERSION}.tar.gz"

TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT
curl -fsSL "$SUMS_URL" -o "$TMP"

SHA="$(awk -v f="$TARBALL" '$2 == f { print $1; exit }' "$TMP")"
[ -n "$SHA" ] || { echo "No SHA-256 for $TARBALL in $SUMS_URL" >&2; exit 1; }
echo "$SHA" | grep -Eq '^[0-9a-f]{64}$' || { echo "Bad SHA-256: $SHA" >&2; exit 1; }

python3 - "$PKGBUILD" "$VERSION" "$SHA" <<'PY'
import pathlib, re, sys
path = pathlib.Path(sys.argv[1])
version, sha = sys.argv[2], sys.argv[3]
text = path.read_text(encoding="utf-8")
text, n1 = re.subn(r"^pkgver=.*$", f"pkgver={version}", text, count=1, flags=re.M)
text, n2 = re.subn(r"^pkgrel=.*$", "pkgrel=1", text, count=1, flags=re.M)
text, n3 = re.subn(
    r"^sha256sums=\('[0-9a-fA-F]{64}'\)$",
    f"sha256sums=('{sha}')",
    text,
    count=1,
    flags=re.M,
)
if n1 != 1 or n2 != 1 or n3 != 1:
    raise SystemExit(f"Failed to patch PKGBUILD (pkgver={n1}, pkgrel={n2}, sha={n3})")
path.write_text(text, encoding="utf-8")
print(f"Updated {path} → pkgver={version} sha256={sha}")
PY

chmod +x "$ROOT/scripts/aur-publish.sh"
"$ROOT/scripts/aur-publish.sh" --printsrcinfo
echo "Next: ./scripts/aur-publish.sh"
