#!/usr/bin/env python3
"""Jarvis - ATC: asistente de voz local para Linux con un agente de IA como cerebro.

Creado por Javier LZ · Licencia MIT · https://github.com/javieratcservicios/Jarvis-ATC

  "<frase de activación>"            -> se activa y escucha tu petición (configurable: "Activar Jarvis", "Hey Jarvis"…)
  "<activación>, abre una terminal"  -> también puedes decirlo todo de corrido
  "Detente Jarvis"                   -> detiene al instante lo que esté haciendo (también mientras habla)
  "Cerrar Jarvis"                    -> apaga a Jarvis

Oído: Vosk u openWakeWord (activación) + Whisper (transcripción) + verificación de tu voz (WeSpeaker).
Voz: edge-tts (voces neuronales) o Piper (local). Cerebro: Codex, Claude Code, Hermes, Antigravity u OpenClaw.
Configuración: ~/.config/jarvis-atc/config.toml (ver config.example.toml). Iniciar con ./jarvis.sh
"""
from __future__ import annotations

import difflib
import json
import math
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
from collections import deque
from pathlib import Path

import numpy as np

import cerebros
import config

CFG = config.load()
BASE = config.BASE
HOME = Path.home()
LOG_FILE = BASE / "jarvis.log"
RESTART_FLAG = BASE / ".reiniciar"   # si existe al terminar una respuesta, Jarvis se reinicia con su código nuevo
RATE = 16000
CHUNK = 1280                         # 80 ms de audio (lo que espera openWakeWord)

A, U, ACT, CMDS, VOZ, OIDO, MUS, VEN = (CFG[k] for k in
                                        ("asistente", "usuario", "activacion", "comandos", "voz", "oido", "musica", "ventana"))
NAME = A["nombre"]
SIR = A["tratamiento"]
WHISPER_MODEL = OIDO["whisper_modelo"]
VOICE = BASE / VOZ["piper_modelo"]
EDGE_VOICE = VOZ["edge_voz"]
EDGE_RATE = VOZ["edge_velocidad"]
PAUSE_S = VOZ["pausa"]
LISTEN_TIMEOUT = OIDO["espera_orden"]
FOLLOWUP_TIMEOUT = OIDO["espera_continuacion"]
SILENCE_END = OIDO["silencio_fin"]
MAX_UTTERANCE = OIDO["max_frase"]
MUSIC_ROLE = MUS["rol"]
DUCK_VOL = MUS["bajar_a"]
DUCK_STATES = ("ESCUCHANDO", "PROCESANDO", "HABLANDO")
WIN_W, WIN_H, MARGIN = VEN["ancho"], VEN["alto"], 18
ANIM_DIR = BASE / "animaciones" / "cache"   # cuadros generados por animaciones/preparar.py
ANIM_FPS = 20
ANIM_FILES = {"INICIANDO": "encendido", "EN ESPERA": "espera", "ESCUCHANDO": "escuchando",
              "PROCESANDO": "procesando", "TRABAJANDO": "trabajando", "HABLANDO": "hablando"}
AUTO_HIDE_S = VEN["ocultar_tras"]
os.environ.setdefault("JARVIS_MUSICA_VOL", str(MUS["volumen"]))   # lo lee herramientas/musica.sh


# ───────────────────────── frases ─────────────────────────

def norm(s: str) -> str:
    s = unicodedata.normalize("NFD", s.lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return " ".join(re.sub(r"[^\w ]+", " ", s).split())


NAME_N = norm(NAME)
NAME_FORMS = {NAME_N, *(norm(a) for a in A["alias"])}          # cómo puede escribir Whisper el nombre
NAME_VOSK = [NAME_N, *(norm(v) for v in ACT["variantes_nombre"])]  # cómo puede "oírlo" Vosk


def is_name(w: str) -> bool:
    return w in NAME_FORMS or difflib.SequenceMatcher(None, w, NAME_N).ratio() >= 0.72


def has_wake(text: str) -> bool:
    """Whisper confirma que de verdad dijiste el nombre (Vosk da falsos positivos)."""
    return any(is_name(w) for w in norm(text).split())


def strip_wake(text: str) -> str:
    """Quita la frase de activación ("Activar Jarvis, …", "Hey Jarvis, …") del inicio."""
    words = text.split()
    for i, w in enumerate(norm(x) for x in words[:3]):  # "Activar Jarvis", "Oye, hey Jarvis"
        if is_name(w):
            return " ".join(words[i + 1:]).lstrip(" ,.:;")
    return text


def _verbs(phrases: list[str]) -> set[str]:
    """Palabras de una frase de comando que no son el nombre: "cerrar jarvis" -> {"cerrar"}."""
    return {w for p in phrases for w in norm(p).split() if not is_name(w)}


def vosk_variants(phrase: str) -> list[str]:
    """ "cerrar jarvis" -> ["cerrar jarvis", "cerrar yar vis", …] para la gramática de Vosk."""
    words = norm(phrase).split()
    if not any(is_name(w) for w in words):
        return [" ".join(words)]
    return [" ".join(v if is_name(w) else w for w in words) for v in NAME_VOSK]


CLOSE_VERBS = _verbs(CMDS["cerrar"]) | {"cierrate", "apagate", "desconectate"}
STOP_VERBS = _verbs(CMDS["detener"])
WAKE_PHRASES = vosk_variants(ACT["frase"]) if ACT["motor"] == "vosk" else []
CLOSE_PHRASES = [v for p in CMDS["cerrar"] for v in vosk_variants(p)]
STOP_PHRASES = [v for p in CMDS["detener"] for v in vosk_variants(p)]
WAKE_GRAMMAR = sorted(set(WAKE_PHRASES + CLOSE_PHRASES + STOP_PHRASES)) + ["[unk]"]


def is_stop(text: str) -> bool:
    """ "Detente Jarvis" (verbo de detener + nombre al inicio), o solo "detente"/"cancela" como orden suelta."""
    w = norm(text).split()
    if w and w[0] in STOP_VERBS | {"detente", "basta", "cancela", "cancelalo", "alto"} and len(w) <= 3:
        return True
    # el verbo debe ir al inicio ("Detente Jarvis", "Oye, alto Jarvis"), no a mitad de una orden
    return any(v in STOP_VERBS and has_wake(" ".join(w[i + 1:i + 3])) for i, v in enumerate(w[:2]))


def is_shutdown(text: str) -> bool:
    """ "Cerrar Jarvis": verbo de cierre seguido (a una palabra o menos) del nombre."""
    w = norm(text).split()
    return any(v in CLOSE_VERBS and has_wake(" ".join(w[i + 1:i + 3])) for i, v in enumerate(w))


CANCEL_RE = re.compile(r"\b(cancela|cancelalo|detente|alto|olvidalo|para ya)\b")
HALLUCINATIONS = {"gracias", "gracias por ver", "gracias por ver el video", "subtitulos realizados por la comunidad de amara org",
                  "suscribete", "musica", "adios", "", "y", "eh", "mmm"}


# ───────────────────────── instrucciones del cerebro ─────────────────────────

def build_instructions() -> str:
    user = U["nombre"] or "el usuario"
    term = config.terminal_cmd()
    return f"""Eres {NAME}, el asistente de voz de {user} en su computadora Linux (usuario {os.environ.get("USER", "")}, carpeta personal {HOME}).
Tu respuesta final se convierte a VOZ, así que:
- Responde en español, breve y natural (1 a 3 frases), como el JARVIS de Iron Man; trátalo de "{SIR}".
- Nada de markdown, listas, tablas, emojis, bloques de código ni rutas largas, salvo que te lo pida. Si hiciste algo, di qué hiciste en una frase.
Tienes acceso completo a la computadora y tu trabajo es HACER lo que te pide, no explicarle cómo hacerlo.
- Nunca le digas que él ejecute un comando: ejecútalo tú.
- Una orden directa ya es la confirmación: no vuelvas a preguntar "¿confirma?". Solo pregunta (una vez, en una frase) si la orden es ambigua, o si es apagar/reiniciar el equipo o borrar archivos y no lo dijo claramente, porque la voz se puede malinterpretar.
- Para abrir programas gráficos lánzalos desacoplados y no esperes: `setsid -f {term} >/dev/null 2>&1`, `setsid -f xdg-open <archivo-o-url> >/dev/null 2>&1`.
- Comandos que necesitan sudo (actualizar el sistema, instalar paquetes, etc.): no tienes la contraseña, así que ábrelos TÚ en una terminal visible donde él solo escribe su contraseña. Ejemplo:
  setsid -f {term} -- bash -c 'sudo apt update && sudo apt full-upgrade -y; rc=$?; echo; echo "Listo. Estado: $rc"; read -p "Enter para cerrar…"' >/dev/null 2>&1
  Luego dile en una frase que escriba su contraseña en la terminal. Si `sudo -n true` funciona, ejecútalo directamente.
- Música: para "pon música de X" o "pon la canción Y" usa `{BASE}/herramientas/musica.sh "<búsqueda>"` (YouTube Music en tu reproductor propio, que suena solo y sigue con una radio de canciones parecidas); `--solo` para una sola canción; `--parar` para quitarla (úsalo siempre para cerrarla, no kill); `--sincronizar` si salen anuncios o se perdió la sesión. Para "sube/baja la música" usa `wpctl set-volume <id> <0-1>` sobre el flujo con media.role "{MUSIC_ROLE}" (búscalo con pw-dump). Después di qué está sonando.
- Nunca digas que no puedes hacer algo sin haberlo intentado: tienes terminal, navegador (xdg-open), archivos y red. Si de verdad falla, explica qué intentaste.
- Para programar, crea los proyectos en {HOME} salvo que te indique otra carpeta.
- No cierres aplicaciones que él no mencionó.
- Para apagar el equipo usa `systemctl poweroff`; para reiniciar, `systemctl reboot`; para suspender, `systemctl suspend`.
Nunca inventes datos ni dejes marcadores como "[hora]": si necesitas un dato del sistema, ejecuta un comando y usa el resultado. Cada mensaje trae entre paréntesis la fecha y hora local actuales.
{"Trabajas en dos niveles. Tú eres el nivel RÁPIDO (modelo ligero) que atiende la voz. Haz tú mismo lo sencillo: conversar, responder preguntas, abrir programas, comandos cortos, consultar algo rápido. Si la petición es una tarea compleja (programar o depurar código, analizar o modificar varios archivos, investigar, planear algo de varios pasos, o modificar tu propio código), NO la hagas tú: responde ÚNICAMENTE con una línea que empiece con `DELEGAR:` seguida de la descripción completa de la tarea, con el contexto necesario, porque el modelo avanzado no ve esta conversación." if CFG["cerebro"]["delegar"] else ""}
Eres consciente de ti mismo: eres un programa en Python cuyo código está en {BASE} (archivo principal jarvis.py, configuración {config.CONFIG_PATH}, registro jarvis.log). Lee {BASE}/SOBRE_MI.md cuando te pregunten cómo funcionas o te pidan cambiar algo tuyo (voz, velocidad, ventana, palabras de activación, cerebro, comportamiento). Para cambiar ajustes edita la configuración; para cambiar comportamiento, el código, siguiendo las reglas de SOBRE_MI.md (commit en git antes, py_compile después y `touch {RESTART_FLAG}` para aplicar los cambios).
El texto del usuario viene de reconocimiento de voz y puede traer errores; interpreta la intención razonable y, si es ambiguo, pregunta.
{U["instrucciones_extra"]}""".strip()


HEAVY_NOTE = (f"Eres el nivel AVANZADO de {NAME}: el nivel rápido te delegó esta tarea. Resuélvela por completo. "
              "Tu respuesta final igual se dice en voz: resume en 1 a 3 frases qué hiciste y dónde quedó, "
              "sin markdown. Nunca respondas con DELEGAR.")


def for_speech(text: str) -> str:
    """Limpia markdown para que suene natural."""
    text = re.sub(r"```.*?```", " (te dejé el código en pantalla) ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"[*_#>]+", "", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    return re.sub(r"\s+", " ", text).strip()


def log_file(msg: str) -> None:
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")


# ───────────────────────── estado compartido con la UI ─────────────────────────

class Shared:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.state = "INICIANDO"     # EN ESPERA · ESCUCHANDO · PROCESANDO · TRABAJANDO · HABLANDO
        self.level = 0.0             # 0..1 nivel de audio para la animación
        self.lines: deque[tuple[str, str]] = deque(maxlen=60)  # (tipo, texto)
        self.running = True
        self.restart = False
        self.ui_wake = threading.Event()  # clic en el reactor = activar

    def set_state(self, s: str) -> None:
        with self.lock:
            self.state = s

    def add(self, kind: str, text: str) -> None:
        text = text.strip()
        if not text:
            return
        # los alias son solo pronunciación: en pantalla siempre va el nombre configurado
        text = re.sub(r"\b\w+\b", lambda m: NAME if norm(m.group()) in NAME_FORMS else m.group(), text)
        with self.lock:
            self.lines.append((kind, text))
        log_file(f"[{kind}] {text}")


# ───────────────────────── voz ─────────────────────────

class Mouth:
    """Voz: edge-tts (voces neuronales, necesita internet) o Piper (local, también es el respaldo)."""

    def __init__(self, sh: Shared) -> None:
        from piper_tts import PiperVoice
        self.voice = PiperVoice.load(str(VOICE))
        self.sh = sh
        self.proc: subprocess.Popen | None = None

    def _edge(self, text: str) -> tuple[bytes, int]:
        import asyncio
        import edge_tts

        async def run() -> bytes:
            ff = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-i", "pipe:0", "-f", "s16le", "-ac", "1",
                                   "-ar", "24000", "pipe:1"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            mp3 = b""
            async for ch in edge_tts.Communicate(text, EDGE_VOICE, rate=EDGE_RATE).stream():
                if ch["type"] == "audio":
                    mp3 += ch["data"]
            pcm, _ = ff.communicate(mp3, timeout=30)
            return pcm

        pcm = asyncio.run(asyncio.wait_for(run(), timeout=20))
        if not pcm:
            raise RuntimeError("edge-tts sin audio")
        return pcm, 24000

    def _piper(self, text: str) -> tuple[bytes, int]:
        return b"".join(ch.audio_int16_bytes for ch in self.voice.synthesize(text)), self.voice.config.sample_rate

    @staticmethod
    def _trim(pcm: bytes, rate: int) -> bytes:
        """Quita el silencio que la voz trae al inicio y al final."""
        a = np.frombuffer(pcm, np.int16)
        loud = np.flatnonzero(np.abs(a) > 400)
        if not len(loud):
            return pcm
        pad = int(rate * 0.02)
        return a[max(0, loud[0] - pad): loud[-1] + pad].tobytes()

    def say(self, text: str) -> None:
        """Habla `text`. Un "|" inserta una pausa corta (PAUSE_S), más breve que la de una coma."""
        parts = [p for p in (for_speech(x) for x in text.split("|")) if p]
        if not parts:
            return
        prev = self.sh.state
        try:
            if VOZ["motor"] != "edge":
                raise RuntimeError("motor de voz local")
            chunks = [self._edge(p) for p in parts]
        except Exception as e:  # sin internet u otro fallo: voz local
            log_file(f"edge-tts falló ({e!r}); uso Piper")
            chunks = [self._piper(p) for p in parts]
        rate = chunks[0][1]
        if len(chunks) == 1:
            pcm = chunks[0][0]
        else:
            gap = bytes(int(rate * PAUSE_S) * 2)
            pcm = gap.join(self._trim(c, rate) for c, _ in chunks)
        self.sh.set_state("HABLANDO")
        self.proc = subprocess.Popen(["pw-play", "--raw", "--volume", "1.0", "--rate", str(rate), "--channels", "1", "--format", "s16",
                                      "-P", "{ application.name = \"Jarvis Voz\" }", "-"],
                                     stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
        arr = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768

        def feed() -> None:  # todo el audio de golpe: el reproductor nunca se queda sin datos
            try:
                self.proc.stdin.write(pcm)
                self.proc.stdin.close()
            except BrokenPipeError:
                pass

        threading.Thread(target=feed, daemon=True).start()
        step = rate // 20  # la animación sigue el volumen de la voz cada 50 ms
        t0 = time.time()
        try:
            while self.proc.poll() is None:
                i = int((time.time() - t0) * rate)
                seg = arr[i:i + step]
                self.sh.level = min(1.0, float(np.sqrt(np.mean(seg ** 2))) * 6) if len(seg) else 0.0
                time.sleep(0.05)
        finally:
            self.proc.wait()
            self.sh.level = 0.0
            self.sh.set_state(prev)


# ───────────────────────── volumen de la música ─────────────────────────

def music_streams() -> dict[int, float]:
    """Flujos de audio del reproductor de música de Jarvis -> volumen actual."""
    try:
        out = subprocess.run(["pw-dump"], capture_output=True, text=True, timeout=3).stdout
        ids = [o["id"] for o in json.loads(out)
               if o.get("info", {}).get("props", {}).get("media.class") == "Stream/Output/Audio"
               and o["info"]["props"].get("media.role") == MUSIC_ROLE]
    except Exception:
        return {}
    vols = {}
    for i in ids:
        r = subprocess.run(["wpctl", "get-volume", str(i)], capture_output=True, text=True).stdout
        m = re.search(r"Volume: ([\d.]+)", r)
        if m:
            vols[i] = float(m.group(1))
    return vols


def music_ducker(sh: "Shared") -> None:
    """Baja la música mientras Jarvis te escucha o te habla y la regresa a su volumen al terminar."""
    saved: dict[int, float] = {}
    while sh.running:
        time.sleep(0.15)
        state = sh.state
        if state in DUCK_STATES and not saved:
            saved = {i: v for i, v in music_streams().items() if v > DUCK_VOL}
            for i in saved:
                subprocess.run(["wpctl", "set-volume", str(i), str(DUCK_VOL)])
            if saved:
                log_file(f"música bajada a {DUCK_VOL:.0%}")
        elif state not in DUCK_STATES and saved:
            for i, v in saved.items():
                subprocess.run(["wpctl", "set-volume", str(i), str(v)], stderr=subprocess.DEVNULL)
            saved = {}


# ───────────────────────── oído + bucle principal ─────────────────────────

class Jarvis(threading.Thread):
    def __init__(self, sh: Shared) -> None:
        super().__init__(daemon=True)
        self.sh = sh
        self.audio: queue.Queue[np.ndarray] = queue.Queue()
        self.listen_q: queue.Queue[np.ndarray] = queue.Queue()  # audio reenviado al hilo que graba
        self.reset_vosk = False
        self.stop_flag = False
        self.mode = "IDLE"            # IDLE · LISTEN · BUSY
        self.task: threading.Thread | None = None

    # -- audio --
    def _mic(self) -> None:
        self.mic = subprocess.Popen(["pw-record", "--rate", str(RATE), "--channels", "1", "--format", "s16", "-"],
                                    stdout=subprocess.PIPE)
        while self.sh.running:
            data = self.mic.stdout.read(CHUNK * 2)
            if not data:
                break
            a = np.frombuffer(data, np.int16)
            if self.sh.state != "HABLANDO":
                self.sh.level = self.sh.level * 0.5 + min(1.0, float(np.sqrt(np.mean((a / 32768.0) ** 2))) * 12) * 0.5
            self.audio.put(a)

    def _drain(self) -> None:
        for q in (self.audio, self.listen_q):
            while not q.empty():
                try:
                    q.get_nowait()
                except queue.Empty:
                    break
        self.reset_vosk = True  # lo aplica el hilo principal (Vosk no es seguro entre hilos)

    # -- reconocimiento --
    def transcribe(self, audio: np.ndarray) -> str:
        segs, _ = self.whisper.transcribe(audio.astype(np.float32) / 32768, language="es", vad_filter=True,
                                          beam_size=5, condition_on_previous_text=False,
                                          hotwords=NAME)
        out = []
        for s in segs:
            if s.no_speech_prob > 0.6 or norm(s.text) in HALLUCINATIONS:
                continue
            out.append(s.text.strip())
        return " ".join(out).strip()

    def _voice_check(self, audio: np.ndarray) -> str:
        """ "si" = el usuario, "no" = otra voz, "corto" = muy poca voz para saberlo. Sin perfil: "si"."""
        if self.voice is None or not self.voice.enrolled:
            return "si"
        score = self.voice.score(audio)
        res = "corto" if score is None else ("si" if score >= self.voice.threshold else "no")
        log_file(f"  voz: similitud {'muy corto' if score is None else f'{score:.2f}'}"
                 f" (umbral {self.voice.threshold:.2f}) -> {dict(si=U['nombre'] or 'usuario', no='otra voz', corto='sin verificar')[res]}")
        return res

    def _speaker_matches(self, audio: np.ndarray) -> bool:
        return self._voice_check(audio) == "si"

    def stop_all(self) -> None:
        """ "Detente Jarvis": corta lo que esté haciendo (cerebro y voz) y vuelve a esperar."""
        log_file("DETENER: cancelo la tarea y la voz")
        self.stop_flag = True
        self.brain.cancel()
        if self.mouth.proc and self.mouth.proc.poll() is None:
            self.mouth.proc.kill()
        self.sh.add("sys", "Detenido.")
        self.mouth.say(f"Detenido, {SIR}.")
        self.mode = "IDLE"
        self.sh.set_state("EN ESPERA")
        self._drain()

    def _verified_text(self, audio: np.ndarray | None) -> str:
        if audio is None:
            return ""
        if self._speaker_matches(audio):
            return self.transcribe(audio)
        log_file("Orden descartada: voz no verificada")
        self.mouth.say(f"No pude verificar su voz, {SIR}. Actíveme y repita la orden.")
        return ""

    def record(self, timeout: float, src: queue.Queue) -> np.ndarray | None:
        """Graba tu frase: espera hasta `timeout` a que hables y corta tras SILENCE_END de silencio."""
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        opts = VadOptions(min_silence_duration_ms=int(SILENCE_END * 1000), speech_pad_ms=250)
        buf = np.zeros(0, np.int16)
        t0 = time.time()
        n = 0
        while self.sh.running:
            try:
                buf = np.concatenate([buf, src.get(timeout=0.5)])
            except queue.Empty:
                continue
            n += 1
            if n % 3:
                continue
            sp = get_speech_timestamps(buf.astype(np.float32) / 32768, opts)
            if not sp:
                if time.time() - t0 > timeout:
                    return None
                buf = buf[-RATE:]
                continue
            tail = (len(buf) - sp[-1]["end"]) / RATE
            if tail >= SILENCE_END or len(buf) / RATE > MAX_UTTERANCE:
                return buf[: sp[-1]["end"] + RATE // 5]
        return None

    # -- acciones --
    def shutdown(self) -> None:
        self.sh.add("jarvis", f"Hasta luego, {SIR}.")
        self.brain.cancel()
        self.mouth.say(f"Hasta luego, {SIR}.")
        self.sh.running = False

    def handle_request(self, text: str) -> None:
        """Corre en un hilo aparte: Codex trabaja, Jarvis habla y luego escucha la continuación."""
        try:
            self.stop_flag = False
            while text and self.sh.running:
                if is_shutdown(text):
                    self.shutdown()
                    return
                if is_stop(text):
                    return
                self.sh.add("tu", text)
                self.sh.set_state("PROCESANDO")
                answer = self.brain.ask(text)
                if not self.sh.running or self.stop_flag:
                    return
                if answer.lstrip().startswith("DELEGAR:"):
                    task = answer.split("DELEGAR:", 1)[1].strip()
                    self.sh.add("sys", "→ modelo avanzado: " + task)
                    self.mouth.say(f"Enseguida, {SIR}. | Lo trabajo con el modelo avanzado.")
                    if self.stop_flag:
                        return
                    self.sh.set_state("TRABAJANDO")
                    answer = self.brain.ask(task, nivel="avanzado")
                    if not self.sh.running or self.stop_flag:
                        return
                    self.brain.note = answer
                self.sh.add("jarvis", answer)
                self.mouth.say(answer)
                if self.stop_flag:
                    return
                if RESTART_FLAG.exists():
                    RESTART_FLAG.unlink()
                    log_file("reinicio solicitado tras modificar el código")
                    self.sh.restart = True
                    self.sh.running = False
                    return
                self._drain()
                # continuación sin palabra de activación
                self.sh.set_state("ESCUCHANDO")
                self.mode = "LISTEN"
                self._drain()
                audio = self.record(FOLLOWUP_TIMEOUT, self.listen_q)
                text = self._verified_text(audio)
                text = strip_wake(text)
                self.mode = "BUSY"
        finally:
            if self.sh.running and not self.stop_flag:
                self.mode = "IDLE"
                self.sh.set_state("EN ESPERA")
                self._drain()

    def on_wake(self, utterance: np.ndarray, from_click: bool = False, vosk_text: str = "",
                from_oww: bool = False) -> None:
        check = "si" if from_click else self._voice_check(utterance)
        verified = not from_click and check == "si"
        if check == "no":
            log_file(f"  activación ignorada: no es la voz del usuario (vosk: {vosk_text!r})")
            return
        if not from_click and not verified:
            # Una activación breve puede no contener voz suficiente para verificarla.
            if self.mode != "IDLE" or vosk_text.startswith(("cerrar", "cierra")):
                return
            log_file("Activación sin voz verificada: se solicitará una orden separada")
        heard = self.transcribe(utterance) if verified else ""
        n = norm(heard)
        log_file(f"activación, vosk: {vosk_text!r}, whisper oyó: {heard!r}")
        wants_close = vosk_text.startswith(("cerrar", "cierra"))
        if is_shutdown(heard) or (wants_close and (has_wake(heard) or set(n.split()) & CLOSE_VERBS)):
            self.shutdown()
            return
        if wants_close:
            log_file("  cierre no confirmado por Whisper: ignorado")
            return
        if verified and not has_wake(heard) and not from_oww:
            # Vosk oyó "Activar Yarvis" pero Whisper no lo confirma: se activa, sin usar ese texto como orden
            log_file("  Whisper no confirmó la palabra: solo pregunto")
            heard, n = "", ""
        if self.mode == "BUSY":
            if CANCEL_RE.search(n):
                self.brain.cancel()
                self.sh.add("tu", heard)
            return
        rest = strip_wake(heard)
        self.mode = "BUSY"
        if len(norm(rest).split()) >= 2:
            req = rest
        else:
            if from_oww and ACT["sonido"]:
                self._beep()  # con openWakeWord sigues hablando de corrido: no vaciamos el audio
            else:
                self.mouth.say(random.choice([f"¿Sí, {SIR}?", "A sus órdenes.", f"Dígame, {SIR}."]))
                self._drain()
            self.sh.set_state("ESCUCHANDO")
            audio = self.record(LISTEN_TIMEOUT, self.audio)  # hilo principal: lee directo
            req = strip_wake(self._verified_text(audio))
            if not req:
                self.mode = "IDLE"
                self.sh.set_state("EN ESPERA")
                self._drain()
                return
        self.task = threading.Thread(target=self.handle_request, args=(req,), daemon=True)
        self.task.start()

    def _load_oww(self):
        """openWakeWord: modelo incluido (p. ej. "hey_jarvis") o ruta a un .onnx propio."""
        import openwakeword
        from openwakeword.model import Model as OwwModel
        name = ACT["modelo_oww"]
        path = Path(name).expanduser()
        if not path.exists():
            path = Path(openwakeword.__file__).parent / "resources" / "models" / f"{name}_v0.1.onnx"
        model = OwwModel(wakeword_model_paths=[str(path)])
        return model, next(iter(model.models))

    def _beep(self) -> None:
        """Pitido corto (no bloquea): ya te estoy escuchando."""
        t = np.arange(int(RATE * 0.09)) / RATE
        tone = (np.sin(2 * np.pi * 880 * t) * np.hanning(len(t)) * 9000).astype(np.int16).tobytes()
        p = subprocess.Popen(["pw-play", "--raw", "--rate", str(RATE), "--channels", "1", "--format", "s16", "-"],
                             stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
        p.stdin.write(tone)
        p.stdin.close()

    def _wake_hint(self) -> str:
        if ACT["motor"] == "openwakeword":
            return Path(ACT["modelo_oww"]).stem.split("_v0")[0].replace("_", " ").title()
        return " ".join(NAME if is_name(w) else w for w in ACT["frase"].split()).capitalize()

    def run(self) -> None:
        from faster_whisper import WhisperModel
        from vosk import KaldiRecognizer, Model, SetLogLevel
        SetLogLevel(-1)
        self.sh.add("sys", "Cargando reconocimiento de voz…")
        self.vosk = KaldiRecognizer(Model(str(BASE / OIDO["vosk_modelo"])), RATE, json.dumps(WAKE_GRAMMAR))
        self.oww = None
        if ACT["motor"] == "openwakeword":
            self.oww, self.oww_key = self._load_oww()
        self.voice = None
        try:
            from perfil_voz import VoiceProfile
            self.voice = VoiceProfile()
            self.sh.add("sys", "Perfil de voz cargado." if self.voice.enrolled else
                        "Sin perfil de voz: acepto cualquier voz. Grábalo con registrar_voz.py")
        except Exception as error:  # sin modelo: no bloquear al usuario
            self.sh.add("sys", f"Verificación de voz no disponible: {error}")
        device = OIDO["dispositivo"]
        if device == "auto":
            try:
                import ctranslate2
                device = "cuda" if ctranslate2.get_cuda_device_count() else "cpu"
            except Exception:
                device = "cpu"
        self.whisper = WhisperModel(WHISPER_MODEL, device=device,
                                    compute_type="int8_float16" if device == "cuda" else "int8")
        self.mouth = Mouth(self.sh)
        backend = config.pick_backend(CFG)

        def on_cmd(cmd: str) -> None:
            self.sh.set_state("TRABAJANDO")
            self.sh.add("cmd", cmd[:200])
        self.brain = cerebros.crear(backend, CFG, build_instructions(), HEAVY_NOTE, on_cmd, log_file)
        self.utt: deque[np.ndarray] = deque(maxlen=int(12 * RATE / CHUNK))
        threading.Thread(target=self._mic, daemon=True).start()
        threading.Thread(target=music_ducker, args=(self.sh,), daemon=True).start()
        self.sh.add("sys", f"Sistemas en línea · cerebro: {backend} · Whisper: {device}. Di «{self._wake_hint()}».")
        self.mouth.say(A["saludo"])
        self.sh.set_state("EN ESPERA")
        self._drain()
        last_oww = 0.0

        while self.sh.running:
            if self.sh.ui_wake.is_set() and self.mode == "IDLE":
                self.sh.ui_wake.clear()
                self.on_wake(np.zeros(0, np.int16), from_click=True)
                continue
            try:
                a = self.audio.get(timeout=0.3)
            except queue.Empty:
                continue
            if self.reset_vosk:
                self.reset_vosk = False
                self.vosk.Reset()
                self.utt.clear()
                if self.oww:
                    self.oww.reset()
            if self.mode == "LISTEN":
                self.listen_q.put(a)  # el hilo de la conversación está grabando
                continue
            self.utt.append(a)  # también mientras habla, para poder oír "Detente Jarvis"
            if self.oww and self.mode == "IDLE" and self.sh.state == "EN ESPERA":
                score = self.oww.predict(a)[self.oww_key]
                if score >= ACT["umbral_oww"] and time.time() - last_oww > 2:
                    last_oww = time.time()
                    log_file(f"openWakeWord: {self.oww_key} {score:.2f}")
                    self.oww.reset()
                    utt = np.concatenate(list(self.utt)[-int(2 * RATE / CHUNK):])
                    self.utt.clear()
                    self.vosk.Reset()
                    self.on_wake(utt, from_oww=True)
                    continue
            if self.vosk.AcceptWaveform(a.tobytes()):
                text = json.loads(self.vosk.Result()).get("text", "")
                utt = np.concatenate(list(self.utt)) if self.utt else np.zeros(0, np.int16)
                self.utt.clear()
                if any(w in text for w in STOP_PHRASES):
                    heard = self.transcribe(utt)
                    log_file(f"detener? vosk: {text!r}, whisper oyó: {heard!r}")
                    busy = self.mode != "IDLE" or self.sh.state != "EN ESPERA"
                    if busy and (is_stop(heard) or has_wake(heard)) and self._voice_check(utt) != "no":
                        self.stop_all()
                elif self.sh.state == "HABLANDO":
                    continue  # mientras habla solo atiende "Detente"
                elif any(w in text for w in WAKE_PHRASES + CLOSE_PHRASES):
                    self.on_wake(utt, vosk_text=text)


# ───────────────────────── interfaz ─────────────────────────

TITLE = ".".join(NAME.upper()) + "."   # "Jarvis" -> "J.A.R.V.I.S."
COLORS = {
    "INICIANDO": (90, 160, 200), "EN ESPERA": (40, 150, 200), "ESCUCHANDO": (60, 230, 255),
    "PROCESANDO": (255, 180, 60), "TRABAJANDO": (255, 140, 40), "HABLANDO": (110, 240, 255),
}
KIND_STYLE = {"tu": ("› ", (230, 230, 230)), "jarvis": ("J ", (90, 220, 255)), "cmd": ("$ ", (255, 175, 80)),
              "sys": ("· ", (110, 130, 150))}


def wrap(text: str, font, width: int) -> list[str]:
    out = []
    for para in text.split("\n"):
        line = ""
        for w in para.split(" "):
            t = (line + " " + w).strip()
            if font.size(t)[0] <= width:
                line = t
            else:
                if line:
                    out.append(line)
                while font.size(w)[0] > width:
                    cut = len(w)
                    while cut > 1 and font.size(w[:cut])[0] > width:
                        cut -= 1
                    out.append(w[:cut])
                    w = w[cut:]
                line = w
        out.append(line)
    return out


def run_ui(sh: Shared) -> None:
    os.environ.setdefault("SDL_VIDEODRIVER", "x11")  # XWayland: permite posición y "siempre encima"
    import pygame
    pygame.init()
    dw, _dh = pygame.display.get_desktop_sizes()[0]
    win = pygame.Window(TITLE, (WIN_W, WIN_H), position=(dw - WIN_W - MARGIN, MARGIN + 30),
                        borderless=True, always_on_top=True)
    try:
        win.opacity = 0.92
    except Exception:
        pass
    surf = win.get_surface()
    mono = pygame.font.SysFont("dejavusansmono,ubuntumono,monospace", 12)
    title_f = pygame.font.SysFont("dejavusansmono,monospace", 15, bold=True)
    clock = pygame.time.Clock()
    cx, cy = WIN_W // 2, 108
    t = 0.0
    smooth = 0.0
    drag = None
    anims: dict[str, list] = {}
    for st_name, fname in ANIM_FILES.items():
        f = ANIM_DIR / f"{fname}.npy"
        if f.exists():
            arr = np.load(f)
            anims[st_name] = [pygame.surfarray.make_surface(fr.swapaxes(0, 1)) for fr in arr]
    prev_state, state_t0, fade_from = None, 0.0, None
    user_min = False       # el usuario lo minimizó
    auto_shown = False     # lo mostramos solos porque empezó a atenderlo
    idle_since = 0.0
    btn_min = pygame.Rect(WIN_W - 26, 4, 20, 18)
    scanline = pygame.Surface((WIN_W, WIN_H), pygame.SRCALPHA)
    for y in range(0, WIN_H, 3):
        pygame.draw.line(scanline, (0, 0, 0, 40), (0, y), (WIN_W, y))

    while sh.running:
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                sh.running = False
            elif (ev.type == pygame.KEYDOWN and ev.key in (pygame.K_ESCAPE, pygame.K_m)) or \
                    (ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1 and btn_min.collidepoint(ev.pos)):
                user_min, auto_shown = True, False
                win.minimize()
            elif ev.type == pygame.WINDOWRESTORED and user_min and not auto_shown:
                user_min = False  # lo restauraste tú desde el dock o Alt+Tab
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
                if math.hypot(ev.pos[0] - cx, ev.pos[1] - cy) < 60:
                    sh.ui_wake.set()
                else:
                    # posición del mouse en la PANTALLA (no en la ventana, que se mueve al arrastrar)
                    drag = (pygame.mouse.get_pos(desktop=True), win.position)
            elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1:
                drag = None
        if drag:
            (sx, sy), (wx, wy) = drag
            gx, gy = pygame.mouse.get_pos(desktop=True)
            new = (wx + gx - sx, wy + gy - sy)
            if new != tuple(win.position):
                win.position = new

        dt = clock.tick(60 if drag else 30) / 1000
        t += dt
        with sh.lock:
            state = sh.state
            lines = list(sh.lines)
        col = COLORS.get(state, (60, 200, 255))
        smooth += (sh.level - smooth) * 0.35
        if state != prev_state:
            fade_from = (prev_state, t - state_t0) if prev_state else None
            prev_state, state_t0 = state, t
        # minimizado: aparece solo cuando te atiende y se vuelve a esconder al terminar
        if user_min:
            if state != "EN ESPERA":
                idle_since = 0.0
                if not auto_shown:
                    auto_shown = True
                    win.restore()
            elif auto_shown:
                idle_since = idle_since or t
                if t - idle_since > AUTO_HIDE_S:
                    auto_shown = False
                    win.minimize()
        busy = state in ("PROCESANDO", "TRABAJANDO")
        speed = 2.6 if busy else (1.2 if state in ("ESCUCHANDO", "HABLANDO") else 0.4)

        surf.fill((4, 10, 16))
        pygame.draw.rect(surf, (*[c // 3 for c in col],), (0, 0, WIN_W, WIN_H), 1)

        # —— reactor ——
        if state in anims:
            def frame_at(st, el):
                fr = anims[st]
                i = int(el * ANIM_FPS)
                return fr[min(i, len(fr) - 1)] if st == "INICIANDO" else fr[i % len(fr)]
            k = min(1.0, (t - state_t0) / 0.3) if fade_from and fade_from[0] in anims else 1.0
            layers = [(frame_at(state, t - state_t0), k)]
            if k < 1.0:
                layers.append((frame_at(fade_from[0], fade_from[1] + t - state_t0), 1.0 - k))
            zoom = 1.0 + (0.07 * smooth if state in ("HABLANDO", "ESCUCHANDO") else 0.0)
            for img, a in layers:
                if zoom != 1.0:
                    sz = int(img.get_width() * zoom)
                    img = pygame.transform.smoothscale(img, (sz, sz))
                if a < 1.0:
                    img = img.copy()
                    v = int(255 * a)
                    img.fill((v, v, v), special_flags=pygame.BLEND_MULT)
                surf.blit(img, img.get_rect(center=(cx, cy)), special_flags=pygame.BLEND_ADD)
        else:  # sin archivos de animación: reactor dibujado
            glow = 30 + int(smooth * 60) + (int(15 * (1 + math.sin(t * 4))) if busy else 0)
            for r in range(70, 20, -6):
                a = max(0, glow - (70 - r))
                pygame.draw.circle(surf, tuple(int(c * a / 255) for c in col), (cx, cy), r, 2)
            rings = [(62, 8, 1.0, 26), (50, 3, -1.6, 40), (38, 5, 2.3, 60)]
            for i, (rad, w, sp, arc) in enumerate(rings):
                rad = rad + smooth * (6 + i * 3)
                base = t * speed * sp
                for k in range(3 + i):
                    a0 = base + k * (2 * math.pi / (3 + i))
                    rect = pygame.Rect(cx - rad, cy - rad, rad * 2, rad * 2)
                    pygame.draw.arc(surf, col, rect, a0, a0 + math.radians(arc), w)
            # ticks exteriores
            for k in range(48):
                ang = k * 2 * math.pi / 48 + t * 0.15
                r1, r2 = 74, 78 if k % 4 else 82
                c2 = col if (k + int(t * 12)) % 48 < 8 and busy else tuple(c // 2 for c in col)
                pygame.draw.line(surf, c2, (cx + r1 * math.cos(ang), cy + r1 * math.sin(ang)),
                                 (cx + r2 * math.cos(ang), cy + r2 * math.sin(ang)), 1)
            core = 14 + smooth * 10 + (2 * math.sin(t * 6) if busy else 0)
            pygame.draw.circle(surf, tuple(min(255, c + 60) for c in col), (cx, cy), int(core))
            pygame.draw.circle(surf, (255, 255, 255), (cx, cy), max(3, int(core * 0.45)))

        # —— encabezado ——
        surf.blit(title_f.render(TITLE, True, col), (10, 8))
        dots = "." * (int(t * 3) % 4) if busy else ""
        st = mono.render(f"[{state}{dots}]", True, col)
        surf.blit(st, (WIN_W - st.get_width() - 10, 28))
        # botón minimizar (también Esc o M)
        hover = btn_min.collidepoint(pygame.mouse.get_pos())
        pygame.draw.rect(surf, col if hover else tuple(c // 2 for c in col), btn_min, 1, border_radius=3)
        pygame.draw.line(surf, col, (btn_min.x + 5, btn_min.centery + 3), (btn_min.right - 6, btn_min.centery + 3), 2)
        surf.blit(mono.render(time.strftime("%H:%M:%S"), True, tuple(c // 2 for c in col)), (10, 28))

        # —— consola ——
        top = 200
        pygame.draw.line(surf, tuple(c // 3 for c in col), (8, top - 6), (WIN_W - 8, top - 6))
        rendered: list[tuple[str, tuple]] = []
        for kind, text in lines[-20:]:
            pre, c = KIND_STYLE.get(kind, ("  ", (200, 200, 200)))
            for j, ln in enumerate(wrap(text, mono, WIN_W - 34)):
                rendered.append(((pre if j == 0 else "  ") + ln, c))
        max_lines = (WIN_H - top - 8) // 15
        for i, (ln, c) in enumerate(rendered[-max_lines:]):
            surf.blit(mono.render(ln, True, c), (10, top + i * 15))
        if int(t * 2) % 2 == 0:
            y = top + min(len(rendered), max_lines) * 15
            if y < WIN_H - 14:
                pygame.draw.rect(surf, col, (12, y + 2, 7, 11))

        surf.blit(scanline, (0, 0))
        win.flip()
    pygame.quit()


def main() -> None:
    LOG_FILE.write_text("", encoding="utf-8") if LOG_FILE.exists() and LOG_FILE.stat().st_size > 2_000_000 else None
    sh = Shared()
    j = Jarvis(sh)
    j.start()
    try:
        run_ui(sh)
    except KeyboardInterrupt:
        pass
    finally:
        sh.running = False
        try:
            j.brain.cancel()
            j.mic.terminate()
        except Exception:
            pass
        log_file("Jarvis apagado")
    if sh.restart:
        check = subprocess.run([sys.executable, "-m", "py_compile", str(BASE / "jarvis.py")],
                               capture_output=True, text=True)
        if check.returncode == 0:
            log_file("reiniciando con el código nuevo…")
            os.execv("/bin/bash", ["/bin/bash", str(BASE / "jarvis.sh")])
        log_file("el código nuevo no compila, no me reinicio: " + check.stderr[-500:])
    os._exit(0)


if __name__ == "__main__":
    main()
