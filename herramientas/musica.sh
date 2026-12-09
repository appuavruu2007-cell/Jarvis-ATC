#!/usr/bin/env bash
# Pone música de YouTube Music en el reproductor de Jarvis: una ventana del navegador con una COPIA de tu
# perfil (tu sesión de YouTube Music / Premium y tu bloqueador de anuncios) que reproduce sola, sin clics.
# Navegador: JARVIS_NAVEGADOR=brave-browser|chromium|google-chrome (por defecto, el primero instalado).
# Uso: musica.sh "cartel de santa"           -> primera canción + radio con canciones parecidas
#      musica.sh --solo "cartel de santa x"  -> solo esa canción
#      musica.sh --parar                     -> cierra el reproductor de Jarvis
#      musica.sh --sincronizar               -> vuelve a copiar el perfil de Brave (si se perdió la sesión)
# La música arranca al 60 % (JARVIS_MUSICA_VOL); Jarvis la baja sola mientras te escucha o te habla.
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"
NAV="${JARVIS_NAVEGADOR:-}"
if [[ -z "$NAV" ]]; then
  for n in brave-browser brave chromium chromium-browser google-chrome; do command -v "$n" >/dev/null && { NAV="$n"; break; }; done
fi
[[ -z "$NAV" ]] && { echo "No encontré Brave, Chromium ni Chrome." >&2; exit 1; }
case "$NAV" in
  brave*) ORIGEN="$HOME/.config/BraveSoftware/Brave-Browser" ;;
  chromium*) ORIGEN="$HOME/.config/chromium" ;;
  *) ORIGEN="$HOME/.config/google-chrome" ;;
esac
PERFIL="$HOME/.config/jarvis-brave"   # copia del perfil, solo para la música de Jarvis

parar() { pkill -f -- "--user-data-dir=$PERFIL" 2>/dev/null || true; }

sincronizar() {
  parar; sleep 0.5
  mkdir -p "$PERFIL"
  cp -f "$ORIGEN/Local State" "$PERFIL/" 2>/dev/null || true
  rsync -a --delete --exclude 'Cache' --exclude 'Code Cache' --exclude 'GPUCache' \
        --exclude 'Service Worker/CacheStorage' --exclude 'Sessions' --exclude 'Current *' --exclude 'Last *' \
        "$ORIGEN/Default/" "$PERFIL/Default/"
}

case "${1:-}" in
  --parar) parar; echo "Música detenida."; exit 0 ;;
  --sincronizar) sincronizar; echo "Perfil sincronizado."; exit 0 ;;
esac
radio=1
if [[ "${1:-}" == "--solo" ]]; then radio=0; shift; fi
q="$*"
[[ -z "$q" ]] && { echo "Uso: musica.sh [--solo|--parar|--sincronizar] <búsqueda>" >&2; exit 1; }
[[ -d "$PERFIL/Default" ]] || sincronizar

res=$("$DIR/.venv/bin/yt-dlp" --flat-playlist --print "%(id)s|%(title)s" "ytsearch1:$q" 2>/dev/null | head -1 || true)
id="${res%%|*}"; titulo="${res#*|}"
if [[ -z "$id" ]]; then
  url="https://music.youtube.com/search?q=$(python3 -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1]))' "$q")"
  echo "No encontré la canción; abro la búsqueda: $url"
else
  url="https://music.youtube.com/watch?v=$id"
  [[ $radio == 1 ]] && url="$url&list=RDAMVM$id"
  echo "Sonando: $titulo"
fi
parar; sleep 0.5   # una sola canción a la vez
# Rol propio en PipeWire: su volumen se recuerda aparte y no afecta a tu navegador principal
PULSE_PROP="media.role=JarvisMusica" \
setsid -f "$NAV" --user-data-dir="$PERFIL" --autoplay-policy=no-user-gesture-required \
  --no-first-run --no-default-browser-check --window-size=900,700 --app="$url" >/dev/null 2>&1
# volumen inicial: 60 % (se aplica en cuanto la música empieza a sonar)
VOL="${JARVIS_MUSICA_VOL:-0.6}"
( for _ in $(seq 1 40); do
    ids=$(pw-dump 2>/dev/null | python3 -c "
import json,sys
for o in json.load(sys.stdin):
    p=o.get('info',{}).get('props',{})
    if p.get('media.class')=='Stream/Output/Audio' and p.get('media.role')=='JarvisMusica': print(o['id'])")
    if [[ -n "$ids" ]]; then for i in $ids; do wpctl set-volume "$i" "$VOL"; done; exit 0; fi
    sleep 0.5
  done ) >/dev/null 2>&1 &
disown
