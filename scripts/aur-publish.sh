#!/usr/bin/env bash
# Push packaging/arch/{PKGBUILD,.SRCINFO} to the AUR package repo.
# Requires: SSH access as aur@aur.archlinux.org (add this machine's public key under
# https://aur.archlinux.org/account/ → SSH Public Key), git, makepkg.
#
# Usage:
#   ./scripts/aur-publish.sh              # sync current packaging/arch to AUR
#   ./scripts/aur-publish.sh --dry-run    # print plan only
#   ./scripts/aur-publish.sh --printsrcinfo  # regenerate .SRCINFO from PKGBUILD
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ARCH_DIR="$ROOT/packaging/arch"
PKGBUILD="$ARCH_DIR/PKGBUILD"
SRCINFO="$ARCH_DIR/.SRCINFO"
PKGNAME="proton-drive-desktop"
AUR_REMOTE="ssh://aur@aur.archlinux.org/${PKGNAME}.git"
DRY_RUN=0
ONLY_SRCINFO=0

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --printsrcinfo) ONLY_SRCINFO=1 ;;
    -h|--help)
      sed -n '2,12p' "$0"
      exit 0
      ;;
    *)
      echo "Unknown argument: $arg" >&2
      exit 2
      ;;
  esac
done

[ -f "$PKGBUILD" ] || { echo "Missing $PKGBUILD" >&2; exit 1; }

regen_srcinfo() {
  if ! command -v makepkg >/dev/null 2>&1; then
    echo "makepkg is required to regenerate .SRCINFO" >&2
    exit 1
  fi
  (
    cd "$ARCH_DIR"
    makepkg --printsrcinfo > .SRCINFO
  )
  echo "Wrote $SRCINFO"
}

if [ "$ONLY_SRCINFO" -eq 1 ]; then
  regen_srcinfo
  exit 0
fi

regen_srcinfo
[ -f "$SRCINFO" ] || { echo "Missing $SRCINFO after regen" >&2; exit 1; }

pkgbuild_text="$(cat "$PKGBUILD")"
echo "$pkgbuild_text" | grep -q "releases/download/v" || {
  echo "PKGBUILD must use GitHub Releases download URL" >&2
  exit 1
}
echo "$pkgbuild_text" | grep -Eq "sha256sums=\('([0-9a-f]{64})'\)" || {
  echo "PKGBUILD must pin a 64-hex sha256sums entry (no SKIP)" >&2
  exit 1
}
if echo "$pkgbuild_text" | grep -qE "sha256sums=\('SKIP'\)"; then
  echo "PKGBUILD must not use sha256sums SKIP for release tarballs" >&2
  exit 1
fi

pkgver="$(sed -n 's/^pkgver=//p' "$PKGBUILD" | head -n1)"
pkgrel="$(sed -n 's/^pkgrel=//p' "$PKGBUILD" | head -n1)"
[ -n "$pkgver" ] || { echo "Could not read pkgver" >&2; exit 1; }

commit_msg="update to ${pkgver}-${pkgrel}"

echo "Package: $PKGNAME ${pkgver}-${pkgrel}"
echo "Remote:  $AUR_REMOTE"
echo "Commit:  $commit_msg"

if [ "$DRY_RUN" -eq 1 ]; then
  echo "Dry run only — not cloning or pushing."
  exit 0
fi

auth_hint() {
  echo "Cannot authenticate to aur.archlinux.org over SSH." >&2
  echo "1. Create / sign in at https://aur.archlinux.org/account/" >&2
  echo "2. Paste this host's SSH public key under SSH Public Key" >&2
  echo "3. Re-run: ./scripts/aur-publish.sh" >&2
  if [ -f "${HOME}/.ssh/id_ed25519.pub" ]; then
    echo "Local public key:" >&2
    cat "${HOME}/.ssh/id_ed25519.pub" >&2
  fi
}

TMP="$(mktemp -d)"
cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT

set +e
git clone "$AUR_REMOTE" "$TMP/aur" >"$TMP/clone.out" 2>"$TMP/clone.err"
clone_rc=$?
set -e

if [ "$clone_rc" -ne 0 ]; then
  err="$(cat "$TMP/clone.err" 2>/dev/null || true)"
  if echo "$err" | grep -qiE 'Permission denied|publickey|Authentication failed'; then
    auth_hint
    echo "$err" >&2
    exit 1
  fi
  # Brand-new package name: AUR may reject clone until first push; init locally.
  mkdir -p "$TMP/aur"
  git -C "$TMP/aur" init -b master
  git -C "$TMP/aur" remote add origin "$AUR_REMOTE"
fi

cp -f "$PKGBUILD" "$TMP/aur/PKGBUILD"
cp -f "$SRCINFO" "$TMP/aur/.SRCINFO"

git -C "$TMP/aur" add PKGBUILD .SRCINFO
if git -C "$TMP/aur" diff --cached --quiet 2>/dev/null; then
  # Empty repo has no commits yet — diff --cached --quiet can be true with staged files
  # before the first commit only when index matches HEAD; force commit when no HEAD.
  if git -C "$TMP/aur" rev-parse --verify HEAD >/dev/null 2>&1; then
    echo "AUR package already up to date (${pkgver}-${pkgrel})."
    exit 0
  fi
fi

git -C "$TMP/aur" -c user.name="VoxHash" -c user.email="contact@voxhash.dev" \
  commit -m "$commit_msg"

set +e
git -C "$TMP/aur" push -u origin HEAD:master >"$TMP/push.out" 2>"$TMP/push.err"
push_rc=$?
set -e

if [ "$push_rc" -ne 0 ]; then
  err="$(cat "$TMP/push.err" 2>/dev/null || true)"
  if echo "$err" | grep -qiE 'Permission denied|publickey|Authentication failed'; then
    auth_hint
  fi
  echo "$err" >&2
  exit 1
fi

echo "Published $PKGNAME ${pkgver}-${pkgrel} to AUR."
echo "https://aur.archlinux.org/packages/${PKGNAME}"
