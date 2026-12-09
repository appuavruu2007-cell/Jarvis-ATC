"""Cerebros de Jarvis: el agente de IA que resuelve lo que pides.

Todos funcionan igual hacia Jarvis: `ask(texto, nivel)` devuelve la respuesta final (texto para decir en voz)
y mantiene una conversación por nivel ("rapido" atiende la voz, "avanzado" las tareas delegadas).
Mientras trabajan avisan los comandos que ejecutan con `on_cmd` (se muestran en la ventana).

Backends: codex, claude (Claude Code), hermes (Hermes Agent), agy (Antigravity), openclaw (plantilla configurable).
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Callable

HOME = Path.home()
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


class Cerebro:
    nombre = "base"

    def __init__(self, cfg: dict, instrucciones: str, nota_avanzado: str,
                 on_cmd: Callable[[str], None], log: Callable[[str], None]) -> None:
        self.cfg = cfg["cerebro"].get(self.nombre, {})
        self.instrucciones = instrucciones
        self.nota_avanzado = nota_avanzado
        self.on_cmd = on_cmd
        self.log = log
        self.sesiones: dict[str, str | None] = {"rapido": None, "avanzado": None}
        self.proc: subprocess.Popen | None = None
        self.cancelado = False
        self.nota = ""  # resultado de la última tarea avanzada, para que el nivel rápido lo sepa

    # — interfaz pública —
    def ask(self, texto: str, nivel: str = "rapido") -> str:
        self.cancelado = False
        now = time.localtime()
        texto = f"(Ahora: {DIAS[now.tm_wday]} {time.strftime('%d/%m/%Y %H:%M', now)})\n{texto}"
        if nivel == "rapido" and self.nota:
            texto = f"(Resultado de la tarea que delegaste: {self.nota})\n\n{texto}"
            self.nota = ""
        primero = self.sesiones[nivel] is None
        if primero:
            cabeza = self.instrucciones if nivel == "rapido" else self.instrucciones + "\n\n" + self.nota_avanzado
            texto = cabeza + ("\n\nPetición del usuario (por voz): " if nivel == "rapido" else "\n\nTarea: ") + texto
        modelo = self.cfg.get("rapido" if nivel == "rapido" else "avanzado", "")
        self.log(f"cerebro [{self.nombre}/{nivel}: {modelo or 'por defecto'}]")
        try:
            respuesta = self._ask(texto, nivel, modelo)
        except FileNotFoundError as e:
            return f"No encontré el programa del cerebro {self.nombre}: {e.filename}."
        finally:
            self.proc = None
        if self.cancelado:
            return "Tarea cancelada."
        return respuesta or "Lo siento, el cerebro no respondió. Revise el registro de Jarvis."

    def cancel(self) -> None:
        self.cancelado = True
        if self.proc and self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass

    # — para las subclases —
    def _ask(self, texto: str, nivel: str, modelo: str) -> str:
        raise NotImplementedError

    def _run(self, cmd: list[str], stdin: str | None, on_line: Callable[[str], None]) -> tuple[int, str]:
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                     cwd=str(HOME), start_new_session=True)
        if stdin is not None:
            self.proc.stdin.write(stdin)
            self.proc.stdin.close()
        for line in self.proc.stdout:
            on_line(line)
        rc = self.proc.wait()
        err = self.proc.stderr.read() if self.proc.stderr else ""
        if rc and not self.cancelado:
            self.log(f"{self.nombre} terminó con código {rc}: {err[-600:]}")
        return rc, err


def _json(line: str) -> dict | None:
    try:
        v = json.loads(line)
        return v if isinstance(v, dict) else None
    except json.JSONDecodeError:
        return None


class Codex(Cerebro):
    """OpenAI Codex CLI: `codex exec --json`, conversación con `codex exec resume <id>`."""
    nombre = "codex"

    def _ask(self, texto, nivel, modelo):
        args = ["--skip-git-repo-check", "--json", "--dangerously-bypass-approvals-and-sandbox"]
        if modelo:
            m, _, esfuerzo = modelo.partition(":")
            args += ["-m", m] + (["-c", f'model_reasoning_effort="{esfuerzo}"'] if esfuerzo else [])
        sid = self.sesiones[nivel]
        cmd = (["codex", "exec", "resume", sid, *args, "-"] if sid else ["codex", "exec", *args, "-C", str(HOME), "-"])
        out = {"r": ""}

        def line(l):
            ev = _json(l) or {}
            t, item = ev.get("type", ""), ev.get("item") or {}
            if t == "thread.started":
                self.sesiones[nivel] = ev.get("thread_id")
            elif t == "item.started" and item.get("type") == "command_execution":
                self.on_cmd(item.get("command", ""))
            elif t == "item.completed" and item.get("type") == "agent_message":
                out["r"] = item.get("text", "")
            elif t == "item.completed" and item.get("type") == "file_change":
                for ch in item.get("changes", []):
                    self.on_cmd(f"{ch.get('kind', 'edit')} {ch.get('path', '')}")
        self._run(cmd, texto, line)
        return out["r"]


class Claude(Cerebro):
    """Claude Code: `claude -p --output-format stream-json`, conversación con `--resume <id>`."""
    nombre = "claude"

    def _ask(self, texto, nivel, modelo):
        sid = self.sesiones[nivel]
        cmd = ["claude", "-p", "--output-format", "stream-json", "--verbose", "--dangerously-skip-permissions"]
        if modelo:
            cmd += ["--model", modelo]
        if sid:
            cmd += ["--resume", sid]
        else:
            sid = str(uuid.uuid4())
            cmd += ["--session-id", sid]
            self.sesiones[nivel] = sid
        out = {"r": ""}

        def line(l):
            ev = _json(l) or {}
            if ev.get("type") == "assistant":
                for c in ev.get("message", {}).get("content", []):
                    if c.get("type") == "tool_use":
                        inp = c.get("input", {})
                        self.on_cmd(inp.get("command") or f"{c.get('name')} {inp.get('file_path', '')}".strip())
            elif ev.get("type") == "result":
                out["r"] = ev.get("result") or ""
                self.sesiones[nivel] = ev.get("session_id") or self.sesiones[nivel]
        self._run(cmd, texto, line)
        return out["r"]


class Hermes(Cerebro):
    """Hermes Agent (Nous Research): `hermes chat --oneshot --format stream-json`, conversación con `--resume`."""
    nombre = "hermes"

    def _ask(self, texto, nivel, modelo):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write(texto)
            qfile = f.name
        cmd = ["hermes", "chat", "--query-file", qfile, "--oneshot", "-Q", "--format", "stream-json", "--yolo"]
        if modelo:
            cmd += ["-m", modelo]
        if self.sesiones[nivel]:
            cmd += ["--resume", self.sesiones[nivel]]
        out = {"r": "", "txt": []}

        def line(l):
            ev = _json(l) or {}
            t = ev.get("type")
            if ev.get("session_id"):
                self.sesiones[nivel] = ev["session_id"]
            if t == "result":
                out["r"] = ev.get("text") or ""
            elif t == "text":
                out["txt"].append(ev.get("text", ""))
            elif t and "tool" in t:
                self.on_cmd(str(ev.get("command") or ev.get("name") or ev.get("tool") or t)[:200])
        try:
            self._run(cmd, None, line)
        finally:
            os.unlink(qfile)
        return out["r"] or "".join(out["txt"])


class Agy(Cerebro):
    """Antigravity CLI: `agy -p ... --output-format json`, conversación con `--resume <id>`."""
    nombre = "agy"

    def _ask(self, texto, nivel, modelo):
        cmd = ["agy", "-p", texto, "--output-format", "json", "--mode", "accept-edits",
               "--add-dir", str(HOME), "--print-timeout", "0s"]
        if modelo:
            cmd += ["--model", modelo]
        if self.sesiones[nivel]:
            cmd += ["--resume", self.sesiones[nivel]]
        buf = []
        self._run(cmd, None, buf.append)
        ev = _json("".join(buf)) or {}
        if ev.get("conversation_id"):
            self.sesiones[nivel] = ev["conversation_id"]
        if ev.get("status") not in (None, "SUCCESS"):  # agy sale con 0 aunque falle
            self.log(f"agy: {ev.get('status')} {str(ev)[:400]}")
        return (ev.get("response") or "").strip()


class OpenClaw(Cerebro):
    """OpenClaw u otro agente por línea de comandos, definido con la plantilla `cerebro.openclaw.comando`.
    Variables: {prompt}, {session}, {model}. Si la salida es JSON se toma `response`, `text`, `result` o `reply`."""
    nombre = "openclaw"

    def _ask(self, texto, nivel, modelo):
        sid = self.sesiones[nivel] or f"jarvis-{nivel}-{uuid.uuid4().hex[:8]}"
        self.sesiones[nivel] = sid
        cmd = [a.format(prompt=texto, session=sid, model=modelo) for a in self.cfg["comando"]]
        buf = []
        self._run(cmd, None, buf.append)
        raw = "".join(buf).strip()
        ev = _json(raw)
        if ev:
            for k in ("response", "text", "result", "reply", "message"):
                if isinstance(ev.get(k), str):
                    return ev[k]
        return raw


BACKENDS = {"codex": Codex, "claude": Claude, "hermes": Hermes, "agy": Agy, "openclaw": OpenClaw}


def crear(nombre: str, cfg: dict, instrucciones: str, nota_avanzado: str, on_cmd, log) -> Cerebro:
    if nombre not in BACKENDS:
        raise ValueError(f"Cerebro desconocido: {nombre}. Opciones: {', '.join(BACKENDS)}")
    return BACKENDS[nombre](cfg, instrucciones, nota_avanzado, on_cmd, log)
