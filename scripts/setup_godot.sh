#!/usr/bin/env bash
# Install the Godot 4 editor binary used by engine/godot_elim (elimination race, 3D, Movie Maker mode).
# No GPU needed: renders with the GL Compatibility renderer on Mesa llvmpipe under Xvfb.
# Cached: the binary lands in $GODOT_DIR (default ~/.cache/godot); re-runs are a no-op.
# usage: bash scripts/setup_godot.sh   -> prints the binary path on the last line
set -euo pipefail
GODOT_VERSION="${GODOT_VERSION:-4.8-stable}"
GODOT_DIR="${GODOT_DIR:-$HOME/.cache/godot}"
case "$(uname -m)" in
  x86_64) ARCH=x86_64 ;;
  aarch64|arm64) ARCH=arm64 ;;
  *) echo "unsupported arch $(uname -m)" >&2; exit 1 ;;
esac
BIN="$GODOT_DIR/Godot_v${GODOT_VERSION}_linux.${ARCH}"
if [ ! -x "$BIN" ]; then
  mkdir -p "$GODOT_DIR"
  URL="https://github.com/godotengine/godot/releases/download/${GODOT_VERSION}/Godot_v${GODOT_VERSION}_linux.${ARCH}.zip"
  echo "downloading $URL" >&2
  curl -fsSL --retry 3 -o "$GODOT_DIR/godot.zip" "$URL"
  (cd "$GODOT_DIR" && unzip -oq godot.zip && rm -f godot.zip)
  chmod +x "$BIN"
fi
# Runtime deps for software GL rendering (skip when apt is unavailable or already installed).
if ! command -v xvfb-run >/dev/null 2>&1 && command -v apt-get >/dev/null 2>&1; then
  sudo apt-get install -y --no-install-recommends xvfb xauth libgl1-mesa-dri libglu1-mesa \
    libxcursor1 libxinerama1 libxrandr2 libxi6 >&2
fi
"$BIN" --version >&2 || true
echo "$BIN"
