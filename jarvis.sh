#!/usr/bin/env bash
# Inicia Jarvis - ATC (con las librerías CUDA del entorno virtual, si están instaladas).
DIR="$(cd "$(dirname "$0")" && pwd)"
for SP in "$DIR"/.venv/lib/python3*/site-packages/nvidia; do
  [[ -d "$SP" ]] && export LD_LIBRARY_PATH="$SP/cublas/lib:$SP/cudnn/lib:$SP/cuda_nvrtc/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
done
export PATH="$HOME/.local/bin:$PATH"
exec "$DIR/.venv/bin/python" -u "$DIR/jarvis.py" "$@"
