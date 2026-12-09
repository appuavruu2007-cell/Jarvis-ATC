"""Configuración de Jarvis - ATC.

Se lee de ~/.config/jarvis-atc/config.toml (o de la ruta en JARVIS_CONFIG). Todo lo que no
esté en ese archivo usa los valores por defecto de abajo. Ver config.example.toml.
"""
from __future__ import annotations

import copy
import os
import shutil
import tomllib
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG_PATH = Path(os.environ.get("JARVIS_CONFIG") or
                   Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "jarvis-atc" / "config.toml")

DEFAULTS: dict = {
    "asistente": {
        "nombre": "Jarvis",                 # cómo se escribe en pantalla
        "alias": ["yarvis", "harvis", "jarbis", "yarbis"],  # cómo lo puede escribir el reconocimiento de voz
        "idioma": "es",
        "tratamiento": "señor",             # cómo te llama ("señor", "señora", "jefe", tu nombre…)
        "saludo": "Sistemas en línea | señor.",   # "|" = pausa corta
    },
    "usuario": {
        "nombre": "",                       # tu nombre (vacío = no lo menciona)
        "instrucciones_extra": "",          # reglas propias que se agregan a las instrucciones del cerebro
    },
    "activacion": {
        # motor de la palabra de activación:
        #  "vosk"          -> cualquier frase cuyas palabras conozca el modelo de Vosk (p. ej. "activar jarvis")
        #  "openwakeword"  -> modelo entrenado (más preciso con ruido y música); incluido: "hey_jarvis"
        "motor": "vosk",
        "frase": "activar jarvis",          # para vosk
        "variantes_nombre": ["yar vis", "yar bis", "ya vis", "ya bis", "jar vis", "jar bis"],  # cómo "oye" Vosk el nombre
        "modelo_oww": "hey_jarvis",         # nombre incluido en openwakeword o ruta a un .onnx propio
        "umbral_oww": 0.5,
        "sonido": True,                     # con openwakeword: pitido corto al activarse (y sigue escuchando)
    },
    "comandos": {
        "cerrar": ["cerrar jarvis", "cierra jarvis"],
        "detener": ["detente jarvis", "alto jarvis", "para jarvis", "basta jarvis", "cancela jarvis"],
    },
    "cerebro": {
        "backend": "auto",                  # auto | codex | claude | hermes | agy | openclaw
        "orden_auto": ["codex", "claude", "hermes", "agy", "openclaw"],
        "delegar": True,                    # el nivel rápido pasa lo complejo al nivel avanzado
        "codex": {"rapido": "gpt-6-luna:low", "avanzado": "gpt-6.2-astra:high"},
        "claude": {"rapido": "haiku", "avanzado": "opus"},
        "hermes": {"rapido": "", "avanzado": ""},     # vacío = modelo por defecto de Hermes
        "agy": {"rapido": "", "avanzado": ""},
        # OpenClaw (u otro agente por línea de comandos): plantilla del comando. {prompt}, {session}, {model}
        "openclaw": {"rapido": "", "avanzado": "",
                     "comando": ["openclaw", "agent", "--message", "{prompt}", "--session-id", "{session}", "--json"]},
    },
    "voz": {
        "motor": "edge",                    # edge (en línea, voces neuronales) | piper (local)
        "edge_voz": "es-MX-JorgeNeural",
        "edge_velocidad": "+15%",
        "piper_modelo": "voces/es_MX-ald-medium.onnx",
        "pausa": 0.15,
    },
    "oido": {
        "whisper_modelo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
        "dispositivo": "auto",              # auto | cuda | cpu
        "vosk_modelo": "vosk-model",
        "silencio_fin": 1.0,                # s de silencio que cierran tu frase
        "espera_orden": 7.0,
        "espera_continuacion": 6.0,
        "max_frase": 15.0,
    },
    "musica": {"rol": "JarvisMusica", "volumen": 0.6, "bajar_a": 0.12},
    "ventana": {"ancho": 330, "alto": 400, "ocultar_tras": 4.0},
}


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in extra.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load() -> dict:
    cfg = DEFAULTS
    if CONFIG_PATH.exists():
        with CONFIG_PATH.open("rb") as f:
            cfg = _merge(DEFAULTS, tomllib.load(f))
    return cfg


def pick_backend(cfg: dict) -> str:
    """El cerebro configurado, o el primero instalado (backend = "auto")."""
    want = cfg["cerebro"]["backend"]
    if want != "auto":
        return want
    for name in cfg["cerebro"]["orden_auto"]:
        exe = cfg["cerebro"]["openclaw"]["comando"][0] if name == "openclaw" else name
        if shutil.which(exe):
            return name
    raise RuntimeError("No encontré ningún cerebro instalado (codex, claude, hermes, agy u openclaw).")


def terminal_cmd() -> str:
    """Comando para abrir una terminal nueva en este escritorio."""
    for t, cmd in (("ptyxis", "ptyxis --new-window"), ("gnome-terminal", "gnome-terminal --window"),
                   ("kgx", "kgx"), ("konsole", "konsole"), ("xfce4-terminal", "xfce4-terminal"),
                   ("alacritty", "alacritty"), ("kitty", "kitty"), ("xterm", "xterm")):
        if shutil.which(t):
            return cmd
    return "x-terminal-emulator"
