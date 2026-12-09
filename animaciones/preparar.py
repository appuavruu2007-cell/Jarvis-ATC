#!/usr/bin/env python3
"""Convierte los videos de animaciones/ en cuadros pequeños (cache/*.npy) que la ventana de Jarvis carga rápido.
Uso: .venv/bin/python animaciones/preparar.py [tamaño=190] [fps=20]"""
import subprocess, sys
from pathlib import Path
import numpy as np

A = Path(__file__).resolve().parent
size = int(sys.argv[1]) if len(sys.argv) > 1 else 190
fps = int(sys.argv[2]) if len(sys.argv) > 2 else 20
# los videos originales (4K, opcionales) en animaciones/; si no están, las versiones ligeras del repo en videos/
vids = {m.name: m for m in sorted((A / "videos").glob("jarvis_*.mp4"))} | {m.name: m for m in sorted(A.glob("jarvis_*.mp4"))}
(A / "cache").mkdir(exist_ok=True)
for mp4 in vids.values():
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(mp4), "-vf", f"fps={fps},scale={size}:{size}:flags=lanczos",
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"], capture_output=True, check=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, size, size, 3)
    out = A / "cache" / f"{mp4.stem.removeprefix('jarvis_')}.npy"
    np.save(out, frames)
    print(f"{out.name}: {len(frames)} cuadros, {frames.nbytes / 1e6:.1f} MB")
