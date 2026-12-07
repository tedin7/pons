#!/bin/sh
# Assembles the PonsProton component tarball (Wine Proton WoW64 + DXVK +
# Wine-Mono + Steam Play compatibilitytools.d/PonsProton templates).
#
# Output: ${OUT:-/root/pons-work/out}/pons-proton-<PROTON_VERSION>-dxvk-<DXVK_VERSION>.tar.xz
#
# Upstream archives are cached under ${CACHE:-/root/pons-work/cache/wine} and
# checked against pinned SHA-256 checksums before unpacking. Versions, URLs,
# checksums, or local archive paths can be overridden via environment variables.
set -eu

PROTON_VERSION="${PROTON_VERSION:-11.0-3}"
DXVK_VERSION="${DXVK_VERSION:-3.2}"
MONO_VERSION="${MONO_VERSION:-11.3.0}"
STEAM_BRIDGE_TAG="${STEAM_BRIDGE_TAG:-GE-Proton11-17}"

WINE_TAR="wine-proton-${PROTON_VERSION}-amd64-wow64.tar.xz"
WINE_URL="${WINE_URL:-https://github.com/Kron4ek/Wine-Builds/releases/download/proton-${PROTON_VERSION}/${WINE_TAR}}"
WINE_SHA256="${WINE_SHA256:-152cfcbc7b5e97ab40bfb648aecb8f874fd4a17246b6491c77fe8295374c9718}"

DXVK_TAR="dxvk-${DXVK_VERSION}.tar.gz"
DXVK_URL="${DXVK_URL:-https://github.com/doitsujin/dxvk/releases/download/v${DXVK_VERSION}/${DXVK_TAR}}"
DXVK_SHA256="${DXVK_SHA256:-17449ed21602377971289eb2984750699825ac1bac3bbfa2426b2bba0f355692}"

MONO_TAR="wine-mono-${MONO_VERSION}-x86.tar.xz"
MONO_URL="${MONO_URL:-https://github.com/wine-mono/wine-mono/releases/download/wine-mono-${MONO_VERSION}/${MONO_TAR}}"
MONO_SHA256="${MONO_SHA256:-54a1b0111c3fe4b785eae688af94d27e64995707ad648b6fee8000381b80d298}"

# Proton's lsteamclient (Windows<->Linux Steamworks IPC bridge) + steam.exe helper
# matching Wine Proton 11.0 ABI (~1.2 MB compressed, extracts only those 5 files).
BRIDGE_TAR="${STEAM_BRIDGE_TAG}-x86_64.tar.gz"
BRIDGE_URL="${BRIDGE_URL:-https://github.com/GloriousEggroll/proton-ge-custom/releases/download/${STEAM_BRIDGE_TAG}/${BRIDGE_TAR}}"
BRIDGE_SHA256="${BRIDGE_SHA256:-2ea856b78585da26858095001c2f41daae4b418c024d26aa752e7b260fe94c78}"

HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="${OUT:-/root/pons-work/out}"
CACHE="${CACHE:-/root/pons-work/cache/wine}"
VERSION="${PROTON_VERSION}-dxvk-${DXVK_VERSION}"
OUT_FILE="$OUT/pons-proton-${VERSION}.tar.xz"

for cmd in curl tar xz sha256sum sed stat install; do
    command -v "$cmd" >/dev/null 2>&1 || { echo "Missing required tool: $cmd" >&2; exit 1; }
done

mkdir -p "$OUT" "$CACHE"

fetch() {
    url="$1"
    file="$2"
    sha="$3"
    if [ -f "$file" ]; then
        if printf '%s  %s\n' "$sha" "$file" | sha256sum -c --quiet - 2>/dev/null; then
            echo "cached    $(basename "$file")"
            return 0
        fi
        echo "re-fetch  $(basename "$file") (checksum mismatch)"
        rm -f "$file"
    fi
    echo "download  $url"
    tmp="$file.part"
    curl -fsSL "$url" -o "$tmp"
    printf '%s  %s\n' "$sha" "$tmp" | sha256sum -c --quiet - || {
        rm -f "$tmp"
        echo "BAD SHA   $(basename "$file") (expected $sha)" >&2
        exit 1
    }
    mv -f "$tmp" "$file"
}

WINE_ARCHIVE="${WINE_ARCHIVE:-$CACHE/$WINE_TAR}"
DXVK_ARCHIVE="${DXVK_ARCHIVE:-$CACHE/$DXVK_TAR}"
MONO_ARCHIVE="${MONO_ARCHIVE:-$CACHE/$MONO_TAR}"
BRIDGE_ARCHIVE="${BRIDGE_ARCHIVE:-$CACHE/$BRIDGE_TAR}"

fetch "$WINE_URL" "$WINE_ARCHIVE" "$WINE_SHA256"
fetch "$DXVK_URL" "$DXVK_ARCHIVE" "$DXVK_SHA256"
fetch "$MONO_URL" "$MONO_ARCHIVE" "$MONO_SHA256"
fetch "$BRIDGE_URL" "$BRIDGE_ARCHIVE" "$BRIDGE_SHA256"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/pons-proton-build.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT INT TERM
STAGE="$WORK/stage"
DXVK_TMP="$WORK/dxvk"

mkdir -p \
    "$STAGE/opt/pons/wine/share/wine/mono" \
    "$STAGE/opt/pons/dxvk/x64" \
    "$STAGE/opt/pons/dxvk/x32" \
    "$STAGE/opt/pons/share/PonsProton" \
    "$DXVK_TMP"

echo "unpack    $WINE_TAR -> /opt/pons/wine"
tar -C "$STAGE/opt/pons/wine" --strip-components=1 -xJf "$WINE_ARCHIVE"
# Drop C headers and man pages: unused at runtime on Android.
rm -rf "$STAGE/opt/pons/wine/include" "$STAGE/opt/pons/wine/share/man"

[ -x "$STAGE/opt/pons/wine/bin/wine" ] || { echo "ERROR: bin/wine missing from $WINE_TAR" >&2; exit 1; }
[ -x "$STAGE/opt/pons/wine/bin/wineserver" ] || { echo "ERROR: bin/wineserver missing from $WINE_TAR" >&2; exit 1; }

echo "unpack    $BRIDGE_TAR (lsteamclient + steam.exe) -> /opt/pons/wine/lib/wine"
tar -C "$STAGE/opt/pons/wine" --strip-components=2 -xzf "$BRIDGE_ARCHIVE" \
    "${STEAM_BRIDGE_TAG}-x86_64/files/lib/wine/x86_64-unix/lsteamclient.so" \
    "${STEAM_BRIDGE_TAG}-x86_64/files/lib/wine/x86_64-windows/lsteamclient.dll" \
    "${STEAM_BRIDGE_TAG}-x86_64/files/lib/wine/x86_64-windows/steam.exe" \
    "${STEAM_BRIDGE_TAG}-x86_64/files/lib/wine/i386-windows/lsteamclient.dll" \
    "${STEAM_BRIDGE_TAG}-x86_64/files/lib/wine/i386-windows/steam.exe"
[ -f "$STAGE/opt/pons/wine/lib/wine/x86_64-unix/lsteamclient.so" ] || {
    echo "ERROR: lsteamclient.so missing after unpack" >&2
    exit 1
}

echo "unpack    $MONO_TAR -> /opt/pons/wine/share/wine/mono"
tar -C "$STAGE/opt/pons/wine/share/wine/mono" -xJf "$MONO_ARCHIVE"
[ -d "$STAGE/opt/pons/wine/share/wine/mono/wine-mono-${MONO_VERSION}" ] || {
    echo "ERROR: wine-mono-${MONO_VERSION} directory missing after unpack" >&2
    exit 1
}

echo "unpack    $DXVK_TAR -> /opt/pons/dxvk"
tar -C "$DXVK_TMP" --strip-components=1 -xzf "$DXVK_ARCHIVE"
cp "$DXVK_TMP/x64/"*.dll "$STAGE/opt/pons/dxvk/x64/"
cp "$DXVK_TMP/x32/"*.dll "$STAGE/opt/pons/dxvk/x32/"
chmod 644 "$STAGE/opt/pons/dxvk/x64/"*.dll "$STAGE/opt/pons/dxvk/x32/"*.dll
printf '%s\n' "$DXVK_VERSION" > "$STAGE/opt/pons/dxvk/version"

echo "template  /opt/pons/share/PonsProton"
sed \
    -e "s/@PROTON_VERSION@/${PROTON_VERSION}/g" \
    -e "s/@DXVK_VERSION@/${DXVK_VERSION}/g" \
    "$HERE/PonsProton/compatibilitytool.vdf.in" \
    > "$STAGE/opt/pons/share/PonsProton/compatibilitytool.vdf"
chmod 644 "$STAGE/opt/pons/share/PonsProton/compatibilitytool.vdf"
install -m 644 "$HERE/PonsProton/toolmanifest.vdf" "$STAGE/opt/pons/share/PonsProton/toolmanifest.vdf"
install -m 755 "$HERE/PonsProton/proton" "$STAGE/opt/pons/share/PonsProton/proton"

echo "pack      $OUT_FILE"
XZ_OPT="${XZ_OPT:--T0 -6}" tar -C "$STAGE" \
    --sort=name --mtime='@0' --owner=0 --group=0 --numeric-owner \
    -cJf "$OUT_FILE.tmp" opt
mv -f "$OUT_FILE.tmp" "$OUT_FILE"

SIZE="$(stat -c %s "$OUT_FILE")"
SHA="$(sha256sum "$OUT_FILE" | awk '{print $1}')"
echo ""
echo "Built:   $OUT_FILE"
echo "version: $VERSION"
echo "size:    $SIZE"
echo "sha256:  $SHA"
echo ""
echo "Update Component.kt (Components.PROTON) and upload with tools/dev/publish-components.sh."
