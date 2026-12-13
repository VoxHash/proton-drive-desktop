#!/usr/bin/env bash
# Guided installer for Proton Drive Desktop (Linux only — not a Windows-style .exe).
#
# Interactive (or flag-driven) wrapper around existing cold-install paths:
#   1) User install → ~/.local  (source tarball / checkout + ./install.sh)
#   2) AppImage download       (verify SHA-256; no privilege elevation)
#   3) Debian/Ubuntu .deb      (verify SHA-256; elevates only after explicit confirm)
#
# Opsec:
#   - Never silently elevates (sudo/pkexec only for .deb after a typed yes)
#   - GUI assets verified against GitHub Release SHA256SUMS before install/use
#   - Optional CLI fetch stays inside ./install.sh (Proton SHA-512 only)
#   - No phone-home beyond api.github.com / github.com Releases
#   - Never vendors unofficial proton-drive binaries
#
# Usage:
#   ./scripts/guided-install.sh
#   ./scripts/guided-install.sh --method=user [--yes] [--skip-cli|--with-cli]
#   ./scripts/guided-install.sh --method=appimage [--dest DIR]
#   ./scripts/guided-install.sh --method=deb [--yes]
#   ./scripts/guided-install.sh --tag=v1.20.0
#   ./install.sh --guided   # same entry from the one-shot installer
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Prefer repo root when this file lives in scripts/; fall back to cwd for copied copies.
if [ -f "${SCRIPT_DIR}/../install.sh" ] && [ -d "${SCRIPT_DIR}/../proton_drive_desktop" ]; then
  REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
else
  REPO_ROOT=""
fi

GITHUB_REPO="VoxHash/proton-drive-desktop"
API_LATEST="https://api.github.com/repos/${GITHUB_REPO}/releases/latest"
API_TAG_PREFIX="https://api.github.com/repos/${GITHUB_REPO}/releases/tags/"
USER_AGENT="proton-drive-desktop-guided-install/1.0 (+https://github.com/${GITHUB_REPO})"

METHOD=""
ASSUME_YES=0
SKIP_CLI=0
FORCE_CLI=0
TAG=""
DEST_DIR="${HOME}/Downloads"
WORK_DIR=""

c_bold=$'\033[1m'; c_green=$'\033[32m'; c_yellow=$'\033[33m'; c_red=$'\033[31m'; c_reset=$'\033[0m'
# Progress on stderr so $(prepare_release_workspace) only captures the extracted path.
say() { echo "${c_bold}==>${c_reset} $*" >&2; }
ok() { echo "${c_green}OK${c_reset} $*" >&2; }
warn() { echo "${c_yellow}!${c_reset} $*" >&2; }
die() { echo "${c_red}error: $*${c_reset}" >&2; exit 1; }

usage() {
  sed -n '2,22p' "$0" | sed 's/^# \{0,1\}//'
  exit 0
}

cleanup() {
  if [ -n "${WORK_DIR}" ] && [ -d "${WORK_DIR}" ]; then
    rm -rf "${WORK_DIR}"
  fi
}
trap cleanup EXIT

while [ $# -gt 0 ]; do
  case "$1" in
    --method=user|--method=appimage|--method=deb) METHOD="${1#--method=}" ;;
    --method)
      shift
      [ $# -gt 0 ] || die "--method needs user|appimage|deb"
      METHOD="$1"
      ;;
    --yes|-y) ASSUME_YES=1 ;;
    --skip-cli) SKIP_CLI=1 ;;
    --with-cli) FORCE_CLI=1 ;;
    --tag=*) TAG="${1#--tag=}" ;;
    --tag)
      shift
      [ $# -gt 0 ] || die "--tag needs a value (e.g. v1.20.0)"
      TAG="$1"
      ;;
    --dest=*) DEST_DIR="${1#--dest=}" ;;
    --dest)
      shift
      [ $# -gt 0 ] || die "--dest needs a directory"
      DEST_DIR="$1"
      ;;
    -h|--help) usage ;;
    *) die "unknown option: $1 (try --help)" ;;
  esac
  shift
done

case "${METHOD}" in
  ""|user|appimage|deb) ;;
  *) die "invalid --method=${METHOD} (want user|appimage|deb)" ;;
esac

[ "$(uname -s)" = "Linux" ] || die "guided-install supports Linux only"

need_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "required command not found: $1"
}

confirm() {
  local prompt="$1"
  if [ "$ASSUME_YES" -eq 1 ]; then
    return 0
  fi
  local reply=""
  read -r -p "${prompt} [y/N] " reply || true
  case "${reply}" in
    y|Y|yes|YES) return 0 ;;
    *) return 1 ;;
  esac
}

download_file() {
  local url="$1"
  local dest="$2"
  need_cmd curl
  curl -fSL --progress-bar -A "${USER_AGENT}" -o "${dest}" "${url}" \
    || die "download failed: ${url}"
}

fetch_release_json() {
  need_cmd curl
  local url
  if [ -n "${TAG}" ]; then
    url="${API_TAG_PREFIX}${TAG}"
  else
    url="${API_LATEST}"
  fi
  curl -fsSL -A "${USER_AGENT}" -H "Accept: application/vnd.github+json" "${url}" \
    || die "could not fetch GitHub Releases JSON from ${url}"
}

# Prints: tag_name, then one line per asset: name<TAB>browser_download_url
parse_release_assets() {
  local json="$1"
  python3 - "$json" <<'PY'
import json, sys
payload = json.loads(sys.argv[1])
tag = str(payload.get("tag_name") or "").strip()
if not tag:
    print("error: release JSON missing tag_name", file=sys.stderr)
    raise SystemExit(1)
print(tag)
assets = payload.get("assets") if isinstance(payload.get("assets"), list) else []
for asset in assets:
    if not isinstance(asset, dict):
        continue
    name = str(asset.get("name") or "").strip()
    url = str(asset.get("browser_download_url") or "").strip()
    if name and url:
        print(f"{name}\t{url}")
PY
}

sha256_of() {
  sha256sum "$1" | awk '{print $1}'
}

verify_against_sha256sums() {
  local sums_file="$1"
  local asset_path="$2"
  local basename
  basename="$(basename "${asset_path}")"
  python3 - "$sums_file" "$basename" "$asset_path" <<'PY'
import hashlib, pathlib, re, sys
sums_path, name, asset = pathlib.Path(sys.argv[1]), sys.argv[2], pathlib.Path(sys.argv[3])
text = sums_path.read_text(encoding="utf-8", errors="replace")
pat = re.compile(r"^([0-9a-fA-F]{64})\s+\*?(?:\.\/)?(.+)$", re.MULTILINE)
expected = None
for match in pat.finditer(text):
    if pathlib.Path(match.group(2).strip()).name == name:
        expected = match.group(1).strip().lower()
        break
if not expected:
    print(f"error: SHA256SUMS has no entry for {name}", file=sys.stderr)
    raise SystemExit(1)
actual = hashlib.sha256(asset.read_bytes()).hexdigest()
if actual != expected:
    print(f"error: checksum mismatch for {name}\n  expected={expected}\n  actual=  {actual}", file=sys.stderr)
    raise SystemExit(1)
print(actual)
PY
}

pick_asset_url() {
  local assets_blob="$1"
  local pattern="$2"
  python3 - "$assets_blob" "$pattern" <<'PY'
import re, sys
blob, pattern = sys.argv[1], sys.argv[2]
rx = re.compile(pattern)
for line in blob.splitlines():
    if "\t" not in line:
        continue
    name, url = line.split("\t", 1)
    if rx.search(name):
        print(f"{name}\t{url}")
        raise SystemExit(0)
print(f"error: no release asset matching /{pattern}/", file=sys.stderr)
raise SystemExit(1)
PY
}

prepare_release_workspace() {
  say "Fetching GitHub Release metadata${TAG:+ (tag ${TAG})}"
  local json assets_blob tag_name row sums_name sums_url tarball_name tarball_url
  json="$(fetch_release_json)"
  assets_blob="$(parse_release_assets "${json}")"
  tag_name="$(printf '%s\n' "${assets_blob}" | head -n1)"
  assets_blob="$(printf '%s\n' "${assets_blob}" | tail -n +2)"
  ok "Release ${tag_name}"

  row="$(pick_asset_url "${assets_blob}" '^SHA256SUMS$')"
  sums_name="${row%%$'\t'*}"
  sums_url="${row#*$'\t'}"

  row="$(pick_asset_url "${assets_blob}" 'proton-drive-desktop-.*\.tar\.gz$')"
  tarball_name="${row%%$'\t'*}"
  tarball_url="${row#*$'\t'}"

  WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/proton-drive-desktop-guided.XXXXXX")"
  say "Downloading ${sums_name} and ${tarball_name}"
  download_file "${sums_url}" "${WORK_DIR}/${sums_name}"
  download_file "${tarball_url}" "${WORK_DIR}/${tarball_name}"
  say "Verifying SHA-256 for ${tarball_name}"
  verify_against_sha256sums "${WORK_DIR}/${sums_name}" "${WORK_DIR}/${tarball_name}" >/dev/null
  ok "SHA-256 verified for ${tarball_name}"

  say "Extracting source tarball"
  tar -xzf "${WORK_DIR}/${tarball_name}" -C "${WORK_DIR}"
  local extracted
  extracted="$(find "${WORK_DIR}" -mindepth 1 -maxdepth 1 -type d -name 'proton-drive-desktop-*' | head -n1)"
  [ -n "${extracted}" ] || die "extracted source directory not found"
  [ -x "${extracted}/install.sh" ] || chmod +x "${extracted}/install.sh"
  printf '%s\n' "${extracted}"
  # Stash assets blob + sums for AppImage/deb helpers
  printf '%s\n' "${assets_blob}" > "${WORK_DIR}/.assets"
  if [ "${sums_name}" != "SHA256SUMS" ]; then
    cp -f "${WORK_DIR}/${sums_name}" "${WORK_DIR}/SHA256SUMS"
  fi
  printf '%s\n' "${tag_name}" > "${WORK_DIR}/.tag"
}

local_checkout_ready() {
  [ -n "${REPO_ROOT}" ] \
    && [ -f "${REPO_ROOT}/install.sh" ] \
    && [ -d "${REPO_ROOT}/proton_drive_desktop" ] \
    && [ -f "${REPO_ROOT}/Makefile" ]
}

install_args_for_user() {
  local args=()
  if [ "$ASSUME_YES" -eq 1 ]; then
    args+=(--yes)
  fi
  if [ "$SKIP_CLI" -eq 1 ]; then
    args+=(--skip-cli)
  elif [ "$FORCE_CLI" -eq 1 ]; then
    args+=(--with-cli)
  fi
  printf '%s\n' "${args[@]}"
}

do_user_install() {
  local source_dir=""
  if local_checkout_ready && [ -z "${TAG}" ]; then
    say "Using local checkout at ${REPO_ROOT}"
    if ! confirm "Install GUI to ~/.local via ./install.sh from this checkout?"; then
      die "aborted"
    fi
    source_dir="${REPO_ROOT}"
  else
    if ! confirm "Download latest GitHub Release source tarball, verify SHA-256, then install to ~/.local?"; then
      die "aborted"
    fi
    source_dir="$(prepare_release_workspace)"
  fi

  mapfile -t install_args < <(install_args_for_user)
  say "Running ./install.sh ${install_args[*]:-}"
  (
    cd "${source_dir}"
    chmod +x ./install.sh
    ./install.sh "${install_args[@]}"
  )
  ok "User install finished (GUI under ~/.local)"
}

do_appimage() {
  mkdir -p "${DEST_DIR}"
  if ! confirm "Download AppImage to ${DEST_DIR}, verify SHA-256, and chmod +x? (no sudo)"; then
    die "aborted"
  fi
  if [ -z "${WORK_DIR}" ] || [ ! -f "${WORK_DIR}/.assets" ]; then
    prepare_release_workspace >/dev/null
  fi
  local assets_blob row name url dest
  assets_blob="$(cat "${WORK_DIR}/.assets")"
  row="$(pick_asset_url "${assets_blob}" 'ProtonDriveDesktop-.*\.AppImage$')" || \
    die "this release has no AppImage asset (CI AppImage step may have been skipped)"
  name="${row%%$'\t'*}"
  url="${row#*$'\t'}"
  dest="${DEST_DIR}/${name}"
  say "Downloading ${name}"
  download_file "${url}" "${dest}"
  say "Verifying SHA-256 for ${name}"
  verify_against_sha256sums "${WORK_DIR}/SHA256SUMS" "${dest}" >/dev/null
  chmod 755 "${dest}"
  ok "AppImage ready: ${dest}"
  echo
  say "Run it with:"
  echo "  ${dest}"
  echo "  # still needs system proton-drive on PATH (never bundled)"
}

do_deb() {
  if ! confirm "Download .deb, verify SHA-256, then run sudo dpkg -i? (elevates only if you confirm)"; then
    die "aborted"
  fi
  if [ -z "${WORK_DIR}" ] || [ ! -f "${WORK_DIR}/.assets" ]; then
    prepare_release_workspace >/dev/null
  fi
  local assets_blob row name url dest
  assets_blob="$(cat "${WORK_DIR}/.assets")"
  row="$(pick_asset_url "${assets_blob}" 'proton-drive-desktop_.*_all\.deb$')" || \
    die "this release has no .deb asset (CI deb step may have been skipped)"
  name="${row%%$'\t'*}"
  url="${row#*$'\t'}"
  dest="${WORK_DIR}/${name}"
  say "Downloading ${name}"
  download_file "${url}" "${dest}"
  say "Verifying SHA-256 for ${name}"
  verify_against_sha256sums "${WORK_DIR}/SHA256SUMS" "${dest}" >/dev/null
  ok "SHA-256 verified for ${name}"

  if ! confirm "Install ${name} system-wide with: sudo dpkg -i ${dest} ?"; then
    mkdir -p "${DEST_DIR}"
    cp -f "${dest}" "${DEST_DIR}/${name}"
    ok "Verified .deb saved to ${DEST_DIR}/${name} (not installed; no elevation)"
    return 0
  fi
  need_cmd sudo
  sudo dpkg -i "${dest}" || {
    warn "dpkg reported an error — try: sudo apt-get install -f"
    exit 1
  }
  ok "Installed ${name}"
  echo
  say "Launch: proton-drive-desktop"
  echo "  # still needs system proton-drive on PATH (never bundled)"
  echo "Remove later with: sudo dpkg -r proton-drive-desktop"
}

prompt_method() {
  if [ -n "${METHOD}" ]; then
    return
  fi
  if [ "$ASSUME_YES" -eq 1 ]; then
    METHOD="user"
    return
  fi
  echo
  say "Proton Drive Desktop — guided installer (Linux)"
  echo "  Choose how to install this GUI (official proton-drive CLI stays separate)."
  echo
  echo "  1) User install to ~/.local   (recommended; wraps ./install.sh)"
  echo "  2) Download AppImage only    (verify SHA-256; no sudo)"
  echo "  3) Install Debian/Ubuntu .deb (verify SHA-256; sudo only after confirm)"
  echo "  q) Quit"
  echo
  local choice=""
  read -r -p "Selection [1]: " choice || true
  case "${choice:-1}" in
    1|user) METHOD="user" ;;
    2|appimage) METHOD="appimage" ;;
    3|deb) METHOD="deb" ;;
    q|Q|quit) die "aborted" ;;
    *) die "invalid selection: ${choice}" ;;
  esac
}

main() {
  need_cmd python3
  need_cmd tar
  need_cmd sha256sum
  prompt_method
  case "${METHOD}" in
    user) do_user_install ;;
    appimage) do_appimage ;;
    deb) do_deb ;;
    *) die "internal: unknown method ${METHOD}" ;;
  esac
}

main "$@"
