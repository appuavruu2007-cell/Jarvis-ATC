# Jarvis: quién soy y dónde vive mi código

Soy un asistente de voz que corre en esta computadora Linux. Mi código está en la carpeta de este archivo (la ruta exacta viene en mis instrucciones) y puedo modificarlo yo mismo.

## Archivos
| Archivo | Qué es |
|---|---|
| `jarvis.py` | Mi programa: oído, voz, ventana y bucle principal. |
| `cerebros.py` | Adaptadores del agente de IA que resuelve las peticiones: `Codex`, `Claude`, `Hermes`, `Agy`, `OpenClaw` (plantilla configurable). Todos tienen `ask(texto, nivel)` y `cancel()`. |
| `config.py` | Valores por defecto y lectura de la configuración del usuario (`~/.config/jarvis-atc/config.toml`; ejemplo en `config.example.toml`). |
| `jarvis.sh` | Lanzador: define LD_LIBRARY_PATH para CUDA y ejecuta `jarvis.py` con `.venv`. |
| `SOBRE_MI.md` | Este documento. Actualízalo si cambias la arquitectura. |
| `jarvis.log` | Registro: lo que oigo, lo que respondo y los comandos que ejecuto. Revísalo para diagnosticar fallas. |
| `perfil_voz.py` / `registrar_voz.py` | Verificación de la voz del usuario / grabación de su perfil. |
| `herramientas/musica.sh` | Música de YouTube Music: yt-dlp encuentra la canción y la abro en mi reproductor, una ventana del navegador con una copia del perfil del usuario (`~/.config/jarvis-brave`: su sesión de YouTube Music y su bloqueador de anuncios) y reproducción automática permitida. Opciones: `--solo`, `--parar`, `--sincronizar`. Usa el rol de PipeWire `media.role=JarvisMusica` (su volumen se recuerda aparte). Agrega aquí nuevas herramientas. |
| `animaciones/` | Videos del reactor por estado (`videos/`) y su caché de cuadros (`cache/*.npy`, generada por `preparar.py`). |
| `voces/`, `vosk-model` | Voz local de respaldo de Piper y modelo de Vosk en español (los descarga `install.sh`). |

## Cómo funciono
- **`Jarvis` (hilo de escucha):** `pw-record` lee el micrófono predeterminado. La activación usa el motor configurado en `[activacion]`:
  - `vosk`: gramática cerrada (`WAKE_GRAMMAR`) con la frase de activación, las de cierre y las de detener, generadas desde la configuración con las variantes de cómo "oye" Vosk el nombre.
  - `openwakeword`: modelo entrenado (por defecto `hey_jarvis`); al detectarlo suena un pitido y sigo escuchando sin cortar la frase.
  Whisper (faster-whisper, GPU si hay) confirma y transcribe; `record()` usa el VAD de Silero para cortar la frase.
- **Verificación de voz** (`perfil_voz.py`): WeSpeaker ResNet34 (sherpa-onnx) saca una huella de 256 números de cada frase y la compara con el perfil en `~/.local/share/jarvis/perfil-voz.json`. Así ignoro otras voces, como videos. Cada comparación deja en `jarvis.log` `voz: similitud X (umbral Y)`; el umbral se ajusta en ese JSON. Sin perfil acepto cualquier voz.
- **Cerebro (dos niveles):** el nivel **rápido** atiende la voz y hace lo sencillo; si la tarea es compleja responde `DELEGAR: <tarea>` y se la paso al nivel **avanzado**. Cada nivel tiene su propia conversación y cada mensaje lleva la fecha y hora. Los modelos de cada cerebro se configuran en `[cerebro.<backend>]`. Para modificar mi propio código, el nivel rápido debe delegar.
- **Comandos de voz:** la frase de activación, `[comandos].detener` (corta al instante la tarea y la voz) y `[comandos].cerrar` (me apaga). Se cambian en la configuración.
- **`Mouth`:** voz de edge-tts (`[voz]`) o Piper local; un `|` inserta una pausa corta. Reproduzco con `pw-play --raw` al 100 %. `music_ducker` baja la música mientras escucho o hablo.
- **`run_ui`:** ventana pygame sin bordes y siempre encima, con el reactor animado y una consola. Minimizar: botón `–`, Esc o M; minimizado, me muestro solo cuando atiendo y me vuelvo a ocultar después. Clic en el reactor = activar.

## Reglas para modificarme
1. **Para cambiar ajustes** (frases, voz, velocidad, cerebro, modelos, ventana) edita la configuración del usuario, no el código.
2. **Antes de tocar código, guarda la versión actual:** `git add -A && git commit -qm "antes de: <cambio>"` en mi carpeta.
3. Edita lo que haga falta y **verifica:** `.venv/bin/python -m py_compile jarvis.py cerebros.py config.py`. Si falla, corrígelo o regresa con `git checkout -- <archivo>`. Nunca dejes el código roto.
4. Haz commit del cambio: `git add -A && git commit -qm "<qué cambió>"`.
5. **Para aplicar el cambio, reiníciate:** `touch .reiniciar` en mi carpeta. Al terminar de hablar me reinicio solo. No me mates con kill ni lances otra copia: habría dos Jarvis escuchando.
6. Si algo falla después, el usuario puede pedir "regresa a la versión anterior" (`git log`, `git revert`, y luego `touch .reiniciar`).
