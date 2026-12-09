# Jarvis - ATC

**Asistente de voz para Linux que de verdad hace las cosas**: le hablas, y un agente de IA (Codex, Claude Code, Hermes, Antigravity u OpenClaw) ejecuta lo que pides en tu computadora — abrir programas, crear archivos, programar, actualizar el sistema, poner música, apagar el equipo — y te responde en voz.

> Creado por **Javier LZ** · Licencia MIT

```
"Activar Jarvis"                  → "¿Sí, señor?"
"Activar Jarvis, abre una terminal"   (también de corrido)
"Pon música de Cartel de Santa"   → YouTube Music, sin anuncios si tienes Premium
"Detente Jarvis"                  → corta al instante lo que esté haciendo
"Cerrar Jarvis"                   → se apaga
```

## Qué lo hace distinto
- **Elige tu cerebro.** Usa el agente de línea de comandos que ya tengas: `codex`, `claude`, `hermes`, `agy` u `openclaw` (o cualquier otro con una plantilla de comando). Con `backend = "auto"` toma el primero instalado.
- **Dos niveles de modelo.** Uno ligero atiende la voz (respuestas en 2–7 s) y delega lo complejo (programar, investigar, modificarse) a uno más capaz.
- **Solo te obedece a ti.** Verificación de hablante con WeSpeaker: ignora las voces de videos, la TV u otras personas.
- **Frases configurables.** Tú eliges la frase de activación, la de cierre y la de detener. Motor Vosk (cualquier frase en español) u openWakeWord ("Hey Jarvis", más robusto con ruido).
- **"Detente" en cualquier momento**, incluso mientras habla o mientras el agente trabaja.
- **Consciente de sí mismo.** Sabe dónde está su código y puede modificarse (con commit en git antes y reinicio automático).
- **Música sin estorbar.** Abre YouTube Music en un reproductor propio con tu sesión y tu bloqueador de anuncios, al 60 %, y la baja sola cuando te escucha o te habla.
- **Ventana discreta** siempre encima, con animaciones de reactor por estado, arrastrable y minimizable.

## Requisitos
- Linux con **PipeWire** (Ubuntu 22.10+, Fedora, etc.), Python 3.11+, `ffmpeg`.
- Al menos un agente instalado y con sesión iniciada: [Codex CLI](https://github.com/openai/codex), [Claude Code](https://claude.com/claude-code), [Hermes Agent](https://github.com/NousResearch/hermes-agent), Antigravity (`agy`) u OpenClaw.
- Recomendado: GPU NVIDIA (Whisper large-v3-turbo corre en ~1 s). En CPU usa `whisper_modelo = "small"`.
- Para música: Brave, Chromium o Chrome.

## Instalación
```bash
git clone https://github.com/javieratcservicios/Jarvis-ATC.git
cd Jarvis-ATC
./install.sh                         # entorno virtual, modelos y configuración inicial
.venv/bin/python registrar_voz.py    # (recomendado) graba tu perfil de voz: 6 frases
./jarvis.sh
```

## Configuración
Edita `~/.config/jarvis-atc/config.toml` (ver [`config.example.toml`](config.example.toml)). Ejemplos:

```toml
[activacion]
motor = "openwakeword"     # o "vosk"
frase = "activar jarvis"   # con vosk: cualquier frase en español

[comandos]
cerrar = ["cerrar jarvis", "apágate jarvis"]
detener = ["detente jarvis", "alto jarvis"]

[cerebro]
backend = "claude"         # auto | codex | claude | hermes | agy | openclaw

[cerebro.claude]
rapido = "haiku"
avanzado = "opus"

[usuario]
nombre = "Ana"
instrucciones_extra = "Nunca borres nada en ~/Trabajo."
```

### Cerebros probados
| Backend | Comando | Respuesta típica* |
|---|---|---|
| `claude` | `claude -p --output-format stream-json` | 2–3 s |
| `codex` | `codex exec --json` | 6–7 s |
| `agy` | `agy -p --output-format json` | 5–10 s |
| `hermes` | `hermes chat --oneshot --format stream-json` | 6–9 s |
| `openclaw` | plantilla en `[cerebro.openclaw].comando` | — |

\* Pregunta corta que ejecuta un comando, medida en una laptop con GTX 1650.

> ⚠️ **Seguridad:** Jarvis ejecuta los agentes **con permisos completos** (sin pedir aprobación), porque su objetivo es actuar por voz. Úsalo solo en tu propia computadora, graba tu perfil de voz y agrega en `instrucciones_extra` las carpetas que nunca debe tocar.

## Cómo funciona
```
micrófono ─ pw-record ─┬─ Vosk / openWakeWord ── activación, "detente", "cerrar"
                       ├─ WeSpeaker ─────────── ¿es tu voz?
                       └─ Silero VAD + Whisper ─ tu petición en texto
                                   │
                    cerebro rápido ─┴─ DELEGAR → cerebro avanzado
                                   │
                  edge-tts / Piper ─ pw-play  →  respuesta en voz
```
Detalles para desarrolladores (y para el propio Jarvis) en [`SOBRE_MI.md`](SOBRE_MI.md).

## Animaciones
El reactor usa seis videos, uno por estado (encendido, espera, escuchando, procesando, trabajando, hablando): los originales en 4K (2160×2160, 30 fps) están en [`animaciones/`](animaciones) y unas versiones ligeras de 380 px en [`animaciones/videos/`](animaciones/videos). `install.sh` los convierte en cuadros listos para la ventana (`animaciones/preparar.py`). Puedes reemplazarlos por los tuyos con los mismos nombres.

## Créditos
Creado por **Javier LZ**. Construido sobre [Vosk](https://alphacephei.com/vosk/), [faster-whisper](https://github.com/SYSTRAN/faster-whisper), [openWakeWord](https://github.com/dscripka/openWakeWord), [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) (WeSpeaker), [edge-tts](https://github.com/rany2/edge-tts), [Piper](https://github.com/rhasspy/piper), [pygame-ce](https://github.com/pygame-community/pygame-ce) y [yt-dlp](https://github.com/yt-dlp/yt-dlp). Ideas tomadas de [linux-voice-assistant](https://github.com/OHF-Voice/linux-voice-assistant), [GLaDOS](https://github.com/dnhkng/GLaDOS) y [pipecat](https://github.com/pipecat-ai/pipecat).

Jarvis es un nombre inspirado en el asistente de las películas de Iron Man; este proyecto no está afiliado a Marvel ni a Disney.

Licencia [MIT](LICENSE).
