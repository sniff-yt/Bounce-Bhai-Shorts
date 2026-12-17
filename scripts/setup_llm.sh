#!/usr/bin/env bash
# Local text LLM for the writers + agents (no API keys): llama.cpp CPU build + Gemma 4 12B instruct (Q4_K_M GGUF).
# Why Gemma 4 12B (2026-12-17): same 12B / ~7.1 GB footprint as Gemma 3 12B (fits the 16 GB runner next to Godot),
# but native tool calling and far better multi-step agent work (BFCL multi-turn 72 vs 6.5 for Gemma 3 12B),
# keeps vision for the style critic and Hindi/Telugu, and has an optional thinking mode.
#
#   bash scripts/setup_llm.sh            # download llama.cpp + model into $LLM_HOME (skips what is already there)
#   bash scripts/setup_llm.sh start      # ... and start llama-server in the background, wait until it answers
#   bash scripts/setup_llm.sh bg         # ... start it in the background and return at once (model loads meanwhile;
#                                        #     local_llm.py waits for it on the first call)
#
# The workflows cache $LLM_HOME with actions/cache (key = LLAMA_BUILD + model file), so the ~7.3 GB model is
# downloaded once (~7.1 GB) and restored in ~1-2 min afterwards. Everything is overridable by env:
#   LLM_HOME        default ~/.cache/bb-llm
#   LLAMA_BUILD     llama.cpp release tag (pinned; CPU build picks AVX2/AVX-512 kernels at runtime)
#   LLM_MODEL_URL   GGUF to use (default Gemma 4 12B it Q4_K_M from unsloth)
#   LLM_MMPROJ_URL  optional vision projector (style_evolve.py's AI critic). For Gemma 4 12B:
#                   https://huggingface.co/unsloth/gemma-4-12b-it-GGUF/resolve/main/mmproj-F16.gguf
#                   (~175 MB); llama-server then starts with --mmproj and accepts images
#   LLM_MMPROJ_DIR  where the projector goes (default $LLM_HOME)
#   LLM_CTX         context size (default 8192)       LLM_THREADS  default nproc
#   LLM_PORT        default 8080
set -euo pipefail

LLM_HOME="${LLM_HOME:-$HOME/.cache/bb-llm}"
LLAMA_BUILD="${LLAMA_BUILD:-b13401}"
LLM_MODEL_URL="${LLM_MODEL_URL:-https://huggingface.co/unsloth/gemma-4-12b-it-GGUF/resolve/main/gemma-4-12b-it-Q4_K_M.gguf}"
LLM_CTX="${LLM_CTX:-8192}"
LLM_THREADS="${LLM_THREADS:-$(nproc)}"
LLM_PORT="${LLM_PORT:-8080}"
MODEL="$LLM_HOME/$(basename "${LLM_MODEL_URL%%\?*}")"
BIN_DIR="$LLM_HOME/llama-$LLAMA_BUILD"
mkdir -p "$LLM_HOME"

# ---- llama.cpp prebuilt CPU binaries
if [ ! -x "$BIN_DIR/llama-server" ]; then
  echo "downloading llama.cpp $LLAMA_BUILD"
  curl -fsSL --retry 4 --retry-delay 5 -o "$LLM_HOME/llama.tgz" \
    "https://github.com/ggml-org/llama.cpp/releases/download/$LLAMA_BUILD/llama-$LLAMA_BUILD-bin-ubuntu-${LLAMA_ARCH:-x64}.tar.gz"
  tar xzf "$LLM_HOME/llama.tgz" -C "$LLM_HOME"
  [ -d "$LLM_HOME/llama-$LLAMA_BUILD" ] || mv "$LLM_HOME/build/bin" "$BIN_DIR"   # older tarball layout
  rm -f "$LLM_HOME/llama.tgz"
fi
"$BIN_DIR/llama-server" --version 2>&1 | head -2 || true

# ---- model (resumable; a partial file from a cancelled run is continued, not restarted)
if [ ! -s "$MODEL" ] || [ -f "$MODEL.part" ]; then
  echo "downloading model $(basename "$MODEL")"
  for i in 1 2 3 4; do
    curl -fL --retry 3 --retry-delay 5 -C - -o "$MODEL.part" "$LLM_MODEL_URL" && break
    echo "model download attempt $i failed, retrying"; sleep 10
  done
  mv "$MODEL.part" "$MODEL"
fi
ls -la "$MODEL"
MMPROJ=""
if [ -n "${LLM_MMPROJ_URL:-}" ]; then
  MMPROJ_DIR="${LLM_MMPROJ_DIR:-$LLM_HOME}"; mkdir -p "$MMPROJ_DIR"     # its own cache dir in style.yml
  MMPROJ="$MMPROJ_DIR/${LLM_MMPROJ_NAME:-$(basename "${LLM_MMPROJ_URL%%\?*}")}"
  if [ ! -s "$MMPROJ" ] || [ -f "$MMPROJ.part" ]; then
    echo "downloading vision projector $(basename "$MMPROJ")"
    for i in 1 2 3; do curl -fL --retry 3 --retry-delay 5 -C - -o "$MMPROJ.part" "$LLM_MMPROJ_URL" && break; sleep 10; done
    mv "$MMPROJ.part" "$MMPROJ"
  fi
  ls -la "$MMPROJ"
fi
# drop models from older cache generations so the cache stays one model wide (mmproj files live in their own cache)
find "$LLM_HOME" -maxdepth 1 -name '*.gguf' ! -name 'mmproj-*' ! -name "$(basename "$MODEL")" -delete || true
find "$LLM_HOME" -maxdepth 1 -type d -name 'llama-b*' ! -name "llama-$LLAMA_BUILD" -exec rm -rf {} + || true

if [ -n "${GITHUB_ENV:-}" ]; then
  { echo "LLM_BIN=$BIN_DIR/llama-server"; echo "LLM_MODEL_PATH=$MODEL"; echo "LLM_URL=http://127.0.0.1:$LLM_PORT"
    echo "LLM_CTX=$LLM_CTX"; echo "LLM_THREADS=$LLM_THREADS"; if [ -n "$MMPROJ" ]; then echo "LLM_MMPROJ=$MMPROJ"; fi; } >> "$GITHUB_ENV"
fi

export LLM_BIN="$BIN_DIR/llama-server" LLM_MODEL_PATH="$MODEL" LLM_URL="http://127.0.0.1:$LLM_PORT" LLM_CTX LLM_THREADS
if [ -n "$MMPROJ" ]; then export LLM_MMPROJ="$MMPROJ"; fi
case "${1:-}" in
  start) python3 "$(dirname "$0")/local_llm.py" start ;;
  bg) nohup python3 "$(dirname "$0")/local_llm.py" start > /tmp/llm-start.log 2>&1 &
      echo "llama-server starting in the background (log /tmp/llama-server.log)" ;;
esac
