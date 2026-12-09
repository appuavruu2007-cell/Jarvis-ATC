#!/usr/bin/env bash
# Instala Jarvis - ATC: entorno virtual, modelos de voz y configuración inicial.
# Requisitos del sistema: python3 (3.11+), PipeWire (pw-record/pw-play/wpctl), ffmpeg, rsync, unzip, curl.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
for c in python3 pw-record pw-play wpctl ffmpeg curl unzip rsync; do
  command -v "$c" >/dev/null || { echo "Falta '$c'. En Ubuntu: sudo apt install python3-venv pipewire-bin wireplumber ffmpeg curl unzip rsync"; exit 1; }
done

echo "▸ Entorno virtual"
[[ -d .venv ]] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
if command -v nvidia-smi >/dev/null; then echo "▸ GPU NVIDIA detectada: librerías CUDA"; .venv/bin/pip install -q -r requirements-cuda.txt; fi

echo "▸ Modelo de Vosk (palabra de activación, español)"
if [[ ! -e vosk-model ]]; then
  curl -L -o /tmp/vosk-es.zip https://alphacephei.com/vosk/models/vosk-model-small-es-0.42.zip
  unzip -q /tmp/vosk-es.zip -d . && mv vosk-model-small-es-0.42 vosk-model && rm /tmp/vosk-es.zip
fi

echo "▸ Voz local de respaldo (Piper es_MX)"
mkdir -p voces
for ext in onnx onnx.json; do
  [[ -f voces/es_MX-ald-medium.$ext ]] || curl -sL -o voces/es_MX-ald-medium.$ext \
    "https://huggingface.co/rhasspy/piper-voices/resolve/main/es/es_MX/ald/medium/es_MX-ald-medium.$ext"
done

echo "▸ Modelo de verificación de voz (WeSpeaker ResNet34)"
VM="${XDG_CACHE_HOME:-$HOME/.cache}/jarvis-voice"
mkdir -p "$VM"
[[ -f "$VM/wespeaker_en_voxceleb_resnet34.onnx" ]] || curl -L -o "$VM/wespeaker_en_voxceleb_resnet34.onnx" \
  https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_resnet34.onnx

echo "▸ Animaciones"
[[ -d animaciones/cache ]] || .venv/bin/python animaciones/preparar.py

CFG="${XDG_CONFIG_HOME:-$HOME/.config}/jarvis-atc/config.toml"
if [[ ! -f "$CFG" ]]; then mkdir -p "$(dirname "$CFG")"; cp config.example.toml "$CFG"; echo "▸ Configuración creada en $CFG"; fi

echo
echo "Listo. Siguientes pasos:"
echo "  1. (Recomendado) Graba tu perfil de voz:  .venv/bin/python registrar_voz.py"
echo "  2. Ajusta $CFG (frases de activación, cerebro, voz…)"
echo "  3. Inicia:  ./jarvis.sh"
