#!/usr/bin/env python3
"""Graba tu perfil de voz para que Jarvis ignore otras voces (videos, otras personas).

Uso: ~/Jarvis/.venv/bin/python ~/Jarvis/registrar_voz.py
Lee en voz alta cada frase con tu tono normal, a la distancia a la que hablas con Jarvis.
"""
import subprocess
import sys
import time

import numpy as np
from faster_whisper.vad import VadOptions, get_speech_timestamps

from perfil_voz import PROFILE, RATE, VoiceProfile

FRASES = [
    "Abre una terminal nueva y muéstrame cuánto espacio libre tiene el disco.",
    "Busca en mis documentos el último reporte de inspección y ábrelo.",
    "Crea una carpeta llamada pruebas en el escritorio, por favor.",
    "¿Qué hora es y qué tengo pendiente para mañana en la mañana?",
    "Actualiza el sistema y avísame cuando termine de instalar todo.",
    "Programa un script en Python que ordene mis fotos por fecha.",
]
C, D, B, R = "\033[1;36m", "\033[2m", "\033[1m", "\033[0m"


def grabar(mic, timeout=10.0) -> np.ndarray | None:
    opts = VadOptions(min_silence_duration_ms=1000, speech_pad_ms=200)
    buf = np.zeros(0, np.int16)
    t0 = time.time()
    while True:
        buf = np.concatenate([buf, np.frombuffer(mic.stdout.read(RATE // 5 * 2), np.int16)])
        sp = get_speech_timestamps(buf.astype(np.float32) / 32768, opts)
        if not sp:
            if time.time() - t0 > timeout:
                return None
            buf = buf[-RATE:]
            continue
        if (len(buf) - sp[-1]["end"]) / RATE >= 1.0 or len(buf) > 20 * RATE:
            return np.concatenate([buf[s["start"]:s["end"]] for s in sp])


def main() -> None:
    print(f"{C}── Perfil de voz de Jarvis ──{R}\n")
    print("Lee cada frase en voz alta, con tu tono normal y a la distancia a la que le hablas a Jarvis.")
    print(f"{D}Pausa los videos o el audio del celular mientras grabas.{R}\n")
    vp = VoiceProfile()
    mic = subprocess.Popen(["pw-record", "--rate", str(RATE), "--channels", "1", "--format", "s16", "-"],
                           stdout=subprocess.PIPE)
    embs: list[np.ndarray] = []
    try:
        i = 0
        while i < len(FRASES):
            print(f"{B}[{i + 1}/{len(FRASES)}]{R} «{FRASES[i]}»")
            print(f"   {D}escuchando…{R}", end="", flush=True)
            audio = grabar(mic)
            if audio is None:
                print(f"\r   no oí nada; repite la frase.          ")
                continue
            e = vp.embed(audio)
            if e is None:
                print(f"\r   muy corto ({len(audio) / RATE:.1f} s); repite la frase completa.")
                continue
            if embs:
                sim = float(np.mean([e @ x for x in embs]))
                if sim < 0.45:
                    print(f"\r   no se parece a las anteriores ({sim:.2f}); ¿había ruido u otra voz? Repite.")
                    continue
                print(f"\r   ✓ grabada ({len(audio) / RATE:.1f} s, parecido {sim:.2f})            ")
            else:
                print(f"\r   ✓ grabada ({len(audio) / RATE:.1f} s)            ")
            embs.append(e)
            i += 1
    finally:
        mic.terminate()
    data = vp.save(embs)
    print(f"\n{C}Perfil guardado{R} en {PROFILE}")
    print(f"Parecido de cada muestra con tu perfil: {data['similitud_muestras']}  (umbral {data['umbral']})")
    print("Para que Jarvis use el perfil nuevo, reinícialo (o dile «reinicia»).")
    input("\nEnter para cerrar…")


if __name__ == "__main__":
    sys.exit(main())
