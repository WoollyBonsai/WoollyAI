#!/usr/bin/env bash
set -euo pipefail

# Woolly Local AI — Fedora KDE Plasma 6 (Wayland) Setup Script
# Installs/verifies system dependencies, builds llama.cpp (CUDA or CPU),
# and compiles the native Qt6 LayerShell Notch UI.

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CPU_ONLY=0
SKIP_LLAMA=0

for arg in "$@"; do
  case "$arg" in
    --cpu-only) CPU_ONLY=1 ;;
    --skip-llama) SKIP_LLAMA=1 ;;
    -h|--help)
      echo "Usage: $0 [--cpu-only] [--skip-llama]"
      exit 0
      ;;
  esac
done

echo "[1/5] Checking Fedora KDE Plasma 6 system dependencies..."
PKGS=(
  git cmake ninja-build gcc-c++ pkgconf-pkg-config
  ffmpeg pipewire-utils portaudio espeak-ng ydotool spectacle wl-clipboard
  qt6-qtbase-devel qt6-qtdeclarative-devel layer-shell-qt kf6-kwindowsystem-devel
  vulkan-headers vulkan-loader-devel spirv-headers-devel glslc
  polkit python3 python3-pip
)

MISSING=()
for p in "${PKGS[@]}"; do
  if ! rpm -q "$p" >/dev/null 2>&1; then
    MISSING+=("$p")
  fi
done

if [ "${#MISSING[@]}" -gt 0 ]; then
  echo "Installing missing RPM packages: ${MISSING[*]}"
  sudo dnf install -y "${MISSING[@]}"
else
  echo "All core RPM dependencies are already installed."
fi

echo "[2/5] Checking Python dependencies..."
if ! python3 -c "import fastapi, uvicorn, websockets, numpy, onnxruntime, faster_whisper, soundfile, pydantic, aiohttp, httpx, pytest, kokoro_onnx, rapidocr_onnxruntime, PIL" >/dev/null 2>&1; then
  python3 -m pip install --user --break-system-packages --upgrade \
    fastapi uvicorn websockets numpy onnxruntime faster-whisper soundfile \
    pydantic aiohttp httpx pytest kokoro-onnx rapidocr-onnxruntime pillow
else
  echo "All required Python packages are already installed."
fi

echo "[3/5] Configuring llama.cpp (llama-server)..."
LLAMA_DIR="$REPO_ROOT/models/llama.cpp"
if [ "$SKIP_LLAMA" -eq 0 ]; then
  mkdir -p "$REPO_ROOT/models"
  if [ ! -d "$LLAMA_DIR" ]; then
    git clone --depth 1 https://github.com/ggml-org/llama.cpp.git "$LLAMA_DIR"
  fi
  CMAKE_FLAGS=(-B "$LLAMA_DIR/build" -G Ninja -DLLAMA_BUILD_SERVER=ON)
  if [ "$CPU_ONLY" -eq 0 ] && command -v nvcc >/dev/null 2>&1; then
    echo "CUDA toolkit detected (nvcc) — building llama-server with GGML_CUDA=ON"
    CMAKE_FLAGS+=(-DGGML_CUDA=ON)
  elif [ "$CPU_ONLY" -eq 0 ] && command -v glslc >/dev/null 2>&1 && command -v nvidia-smi >/dev/null 2>&1; then
    echo "Vulkan shader compiler detected (glslc) — building llama-server with GGML_VULKAN=ON for GPU offload"
    CMAKE_FLAGS+=(-DGGML_VULKAN=ON)
  elif [ "$CPU_ONLY" -eq 0 ] && command -v nvidia-smi >/dev/null 2>&1; then
    echo "WARNING: NVIDIA driver detected but neither 'nvcc' nor 'glslc' found. Building CPU fallback."
    CMAKE_FLAGS+=(-DGGML_CUDA=OFF)
  else
    echo "Building llama-server in CPU mode (ideal for Xeon LAN server or fallback)."
    CMAKE_FLAGS+=(-DGGML_CUDA=OFF)
  fi
  cmake -S "$LLAMA_DIR" "${CMAKE_FLAGS[@]}"
  cmake --build "$LLAMA_DIR/build" --target llama-server -j"$(nproc)"

  WHISPER_DIR="$REPO_ROOT/models/whisper.cpp"
  if [ ! -d "$WHISPER_DIR" ]; then
    git clone --depth 1 https://github.com/ggml-org/whisper.cpp.git "$WHISPER_DIR"
  fi
  if command -v glslc >/dev/null 2>&1; then
    cmake -S "$WHISPER_DIR" -B "$WHISPER_DIR/build" -G Ninja -DGGML_VULKAN=ON -DWHISPER_BUILD_SERVER=ON -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_EXAMPLES=ON
    cmake --build "$WHISPER_DIR/build" --target whisper-server whisper-cli -j"$(nproc)"
  fi
else
  echo "Skipping llama.cpp build (--skip-llama)."
fi

echo "[4/5] Building native Qt6 LayerShell Notch UI..."
NOTCH_DIR="$REPO_ROOT/segment2-notch-agent/notch-ui"
if [ -f "$NOTCH_DIR/CMakeLists.txt" ]; then
  cmake -S "$NOTCH_DIR" -B "$NOTCH_DIR/build" -G Ninja
  cmake --build "$NOTCH_DIR/build" -j"$(nproc)"
fi

echo "[5/5] Installing systemd user unit templates..."
UNIT_DST="$HOME/.config/systemd/user"
mkdir -p "$UNIT_DST"
for f in "$REPO_ROOT"/scripts/systemd/*.service; do
  [ -f "$f" ] || continue
  sed "s|__WOOLLY_ROOT__|$REPO_ROOT|g" "$f" > "$UNIT_DST/$(basename "$f")"
done
systemctl --user daemon-reload || true

echo ""
echo "Setup complete!"
echo "Next steps:"
echo "  1. Download offline models: python3 scripts/download_models.py"
echo "  2. Launch Segment 1 Voice Studio: python3 segment1-voice-studio/app.py"
echo "  3. Launch Segment 2 Daemon + UI: systemctl --user start woolly-daemon woolly-notch-ui"
