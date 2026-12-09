"""Perfil de voz del usuario: reconoce si quien habla es él o ella (WeSpeaker ResNet34 vía sherpa-onnx).

El modelo convierte un fragmento de voz en una "huella" de 256 números. Dos frases de la misma
persona dan similitud alta (~0.6–0.9) y personas distintas, baja (~0.0–0.4), sin importar lo que digan.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import numpy as np

RATE = 16000
MODEL = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "jarvis-voice/wespeaker_en_voxceleb_resnet34.onnx"
PROFILE = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "jarvis/perfil-voz.json"
THRESHOLD = 0.45      # similitud mínima para aceptar la voz (ajustar con los puntajes de jarvis.log)
MIN_SECONDS = 0.8     # con menos voz la huella no es confiable


class VoiceProfile:
    def __init__(self) -> None:
        import sherpa_onnx as so
        cfg = so.SpeakerEmbeddingExtractorConfig(model=str(MODEL), num_threads=2)
        self.ex = so.SpeakerEmbeddingExtractor(cfg)
        self.ref: np.ndarray | None = None
        self.threshold = THRESHOLD
        self._mtime = 0.0
        self.reload()

    def reload(self) -> None:
        """Carga el perfil si el archivo cambió (p. ej. tras correr registrar_voz.py)."""
        m = PROFILE.stat().st_mtime if PROFILE.exists() else 0.0
        if m == self._mtime:
            return
        self._mtime = m
        if m:
            data = json.loads(PROFILE.read_text())
            self.ref = np.asarray(data["referencia"], np.float32)
            self.threshold = float(data.get("umbral", THRESHOLD))
        else:
            self.ref = None

    @property
    def enrolled(self) -> bool:
        self.reload()
        return self.ref is not None

    def embed(self, audio: np.ndarray) -> np.ndarray | None:
        """audio int16 o float32 a 16 kHz -> huella normalizada (None si es muy corto)."""
        a = audio.astype(np.float32)
        if audio.dtype == np.int16:
            a /= 32768
        if len(a) < MIN_SECONDS * RATE:
            return None
        s = self.ex.create_stream()
        s.accept_waveform(RATE, a)
        s.input_finished()
        v = np.asarray(self.ex.compute(s), np.float32)
        n = np.linalg.norm(v)
        return v / n if n else None

    def score(self, audio: np.ndarray) -> float | None:
        if self.ref is None:
            return None
        v = self.embed(audio)
        return None if v is None else float(v @ self.ref)

    def save(self, embeddings: list[np.ndarray]) -> dict:
        E = np.stack(embeddings)
        ref = E.mean(axis=0)
        ref /= np.linalg.norm(ref)
        self_scores = E @ ref
        PROFILE.parent.mkdir(parents=True, exist_ok=True)
        data = {"modelo": MODEL.name, "creado": time.strftime("%Y-%m-%d %H:%M"), "umbral": THRESHOLD,
                "referencia": ref.tolist(), "muestras": len(embeddings),
                "similitud_muestras": [round(float(x), 3) for x in self_scores]}
        PROFILE.write_text(json.dumps(data))
        os.chmod(PROFILE, 0o600)
        self.ref = ref
        return data
