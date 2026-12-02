#!/usr/bin/env bash
# Build DroneCompressor.app with PyInstaller
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ ! -d .venv ]]; then
  echo "Create venv first: python3.12 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt"
  exit 1
fi
# shellcheck disable=SC1091
source .venv/bin/activate

pip install -q -r "$ROOT/requirements.txt"

FFMPEG="$ROOT/bin/macos/ffmpeg"
if [[ ! -e "$FFMPEG" ]] || [[ -L "$FFMPEG" ]]; then
  echo "FFmpeg di bin/macos belum static. Mengunduh…"
  bash "$ROOT/scripts/fetch_static_ffmpeg_macos.sh"
fi

# Build arm64 (Apple Silicon) wajib memakai ffmpeg arm64. Binary x86_64 jalan
# lewat Rosetta 2 dan encoding software jauh lebih lambat.
HOST_ARCH="$(uname -m)"
FFMPEG_ARCHS="$(lipo -archs "$FFMPEG" 2>/dev/null || file -b "$FFMPEG")"
if [[ "$HOST_ARCH" == "arm64" ]] && [[ "$FFMPEG_ARCHS" != *arm64* ]]; then
  if [[ "${ALLOW_X86_FFMPEG:-0}" != "1" ]]; then
    echo "ERROR: build arm64 tetapi $FFMPEG adalah ($FFMPEG_ARCHS)."
    echo "Ganti dengan ffmpeg arm64 di bin/macos/ffmpeg dan ffprobe di bin/macos/ffprobe,"
    echo "atau jalankan dengan ALLOW_X86_FFMPEG=1 untuk tetap membangun (lebih lambat)."
    exit 1
  fi
  echo "WARNING: membundle ffmpeg x86_64 ke build arm64 (berjalan lewat Rosetta)."
fi

export MACOSX_DEPLOYMENT_TARGET="${MACOSX_DEPLOYMENT_TARGET:-12.0}"
python "$ROOT/scripts/check_macos_minos.py" --pyside

echo "Building DroneCompressor.app…"
rm -rf build dist
pyinstaller --noconfirm build_macos.spec

APP="$ROOT/dist/DroneCompressor.app"
if [[ -d "$APP" ]]; then
  python "$ROOT/scripts/check_macos_minos.py" "$APP"
  codesign --force --deep --sign - "$APP" || true
  xattr -cr "$APP" || true
  echo ""
  echo "OK: $APP"
  file "$APP/Contents/MacOS/DroneCompressor"
  echo "Jalankan: open \"$APP\""
else
  echo "Build gagal — app tidak ditemukan"
  exit 1
fi
