#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Les contributeurs de rtsp-web
# Installation ou mise à jour de rtsp-web + MediaMTX
# Debian 12 / 13 (amd64, arm64, armhf)
#
#   sudo ./install.sh            installation complète, avec le tri automatique
#                                (MegaDetector et BioCLIP 2, environ 3,5 Go à
#                                télécharger la première fois)
#   sudo ./install.sh --sans-ia  sans le tri automatique
set -euo pipefail

WITH_AI=1
for arg in "$@"; do
  case "$arg" in
    --sans-ia|--no-ai) WITH_AI=0 ;;
    *) echo "Option inconnue : $arg (seule option : --sans-ia)" >&2; exit 1 ;;
  esac
done

[[ $EUID -eq 0 ]] || { echo "Lancez ce script avec sudo." >&2; exit 1; }

SRC="$(cd "$(dirname "$0")" && pwd)"
APP=/opt/rtsp-web
ETC=/etc/rtsp-web
MTX_VERSION=v1.21.3
HLSJS_VERSION=1.5.13
VENV_AI="$APP/venv-ai"
MODELS=/var/lib/rtsp-web/models
MD_URL=https://github.com/agentmorris/MegaDetector/releases/download/v1000.0
declare -A MD_SHA256=(
  [md_v1000.0.0-redwood.pt]=acd98883074f7ea31d5c69ff0492e723f55f83bed8baa7dd3e248e11a6d0e545
  [md_v1000.0.0-cedar.pt]=48f72a8b086dfd6a3ef6defaef422bd4a250b9084981044dcc2bb35764c93ca5
)
# Identification des espèces : BioCLIP 2 (Imageomics, licence MIT), version épinglée
OPENCLIP_VERSION=4.2.2
BIOCLIP_URL=https://huggingface.co/imageomics/bioclip-2/resolve/2957b322090f9cb17ae72c71981c7218a28d81e0
declare -A BIOCLIP_SHA256=(
  [open_clip_config.json]=1bf947e96e943fe50efd5c3e26c37f843a2fa3c358967719a68c8a6d17ce68c8
  [open_clip_model.safetensors]=b7b2bf6fbc95799e42630e394cf95803892ab447c1a8ab629dbc82fbeaf7dfef
)
BIOCLIP_DIR="$MODELS/bioclip-2"
VERSION=$(grep -oP '__version__ = "\K[^"]+' "$SRC/app.py")

case "$(dpkg --print-architecture)" in
  amd64) MTX_ARCH=linux_amd64 ;;
  arm64) MTX_ARCH=linux_arm64 ;;
  armhf) MTX_ARCH=linux_armv7
         if [[ $WITH_AI -eq 1 ]]; then
           echo "Tri automatique indisponible sur armhf (pas de PyTorch) : installation sans."
           WITH_AI=0
         fi ;;
  *) echo "Architecture non prise en charge : $(dpkg --print-architecture)" >&2; exit 1 ;;
esac

echo "==> rtsp-web $VERSION"
echo "==> Paquets"
apt-get update
apt-get install -y --no-install-recommends \
  python3 python3-flask python3-yaml python3-waitress python3-opencv python3-numpy \
  curl ca-certificates
[[ $WITH_AI -eq 1 ]] && apt-get install -y --no-install-recommends python3-venv

echo "==> Utilisateurs système"
for u in rtsp-web mediamtx; do
  id "$u" &>/dev/null || useradd --system --no-create-home --shell /usr/sbin/nologin "$u"
done

echo "==> MediaMTX $MTX_VERSION"
if ! /usr/local/bin/mediamtx --version 2>/dev/null | grep -q "$MTX_VERSION"; then
  TMP=$(mktemp -d)
  curl -fsSL "https://github.com/bluenviron/mediamtx/releases/download/${MTX_VERSION}/mediamtx_${MTX_VERSION}_${MTX_ARCH}.tar.gz" \
    | tar xz -C "$TMP"
  install -m 755 "$TMP/mediamtx" /usr/local/bin/mediamtx
  rm -rf "$TMP"
fi
install -d /etc/mediamtx
if [[ -f /etc/mediamtx/mediamtx.yml ]] && ! cmp -s "$SRC/mediamtx.yml" /etc/mediamtx/mediamtx.yml; then
  cp /etc/mediamtx/mediamtx.yml "/etc/mediamtx/mediamtx.yml.$(date +%Y%m%d%H%M%S).bak"
fi
install -m 644 "$SRC/mediamtx.yml" /etc/mediamtx/mediamtx.yml

echo "==> Application"
install -d "$APP/templates" "$APP/static"
install -m 644 "$SRC"/*.py "$APP/"
install -m 644 "$SRC"/templates/*.html "$APP/templates/"
install -m 644 "$SRC"/static/*.js "$SRC"/static/*.css "$SRC"/static/*.png "$SRC"/static/*.svg "$APP/static/"
rm -f "$APP/templates/index.html"            # gabarit de la version 2
if [[ ! -s "$APP/static/hls.min.js" ]]; then
  # Lecteur de secours (HLS), copié en local : l'interface marche sans Internet
  curl -fsSL "https://cdn.jsdelivr.net/npm/hls.js@${HLSJS_VERSION}/dist/hls.min.js" \
       -o "$APP/static/hls.min.js" \
    || echo "ATTENTION : hls.js non téléchargé ; le repli HLS ne marchera que sur Safari." >&2
fi

if [[ $WITH_AI -eq 1 ]]; then
  echo "==> Tri automatique (MegaDetector) et identification des espèces (BioCLIP 2)"
  MEM_MB=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
  SWAP_MB=$(awk '/SwapTotal/ {print int($2/1024)}' /proc/meminfo)
  # MegaDetector et BioCLIP 2 réunis occupent environ 2,6 Go. Avec moins de
  # mémoire vive, la mémoire d'échange (swap) prend le relais : l'analyse
  # reste juste mais devient plus lente (environ 7 s par animal au lieu de 1 s).
  if [[ $((MEM_MB + SWAP_MB)) -lt 5000 ]]; then
    echo "    ATTENTION : ${MEM_MB} Mo de mémoire vive et ${SWAP_MB} Mo d'échange (swap) ;"
    echo "    l'analyse en demande environ 5 Go en tout. Ajoutez de la mémoire ou de la swap."
  elif [[ "$MEM_MB" -lt 4000 ]]; then
    echo "    Info : ${MEM_MB} Mo de mémoire vive ; l'analyse passera en partie par la swap (plus lente)."
  fi
  # Environnement Python séparé : PyTorch (version processeur, sans carte
  # graphique) et la bibliothèque megadetector, sans toucher au Python du système.
  [[ -x "$VENV_AI/bin/python" ]] || python3 -m venv "$VENV_AI"
  "$VENV_AI/bin/pip" install -q --upgrade pip
  if ! "$VENV_AI/bin/python" -c "import torch, torchvision" 2>/dev/null; then
    echo "    PyTorch (version processeur), téléchargement d'environ 250 Mo…"
    "$VENV_AI/bin/pip" install -q torch torchvision --index-url https://download.pytorch.org/whl/cpu
  fi
  echo "    Bibliothèques megadetector et open_clip…"
  "$VENV_AI/bin/pip" install -q --upgrade "megadetector>=10,<11" "yolov9pip>=0.0.4" \
    "open_clip_torch==$OPENCLIP_VERSION"
  install -d -o rtsp-web -g rtsp-web -m 750 /var/lib/rtsp-web "$MODELS"
  for f in "${!MD_SHA256[@]}"; do
    if ! echo "${MD_SHA256[$f]}  $MODELS/$f" | sha256sum -c --status 2>/dev/null; then
      echo "    Poids du modèle $f…"
      curl -fL --progress-bar "$MD_URL/$f" -o "$MODELS/$f.part"
      echo "${MD_SHA256[$f]}  $MODELS/$f.part" | sha256sum -c --status \
        || { rm -f "$MODELS/$f.part"; echo "Fichier $f corrompu (empreinte incorrecte)." >&2; exit 1; }
      mv "$MODELS/$f.part" "$MODELS/$f"
    fi
  done
  chown rtsp-web:rtsp-web "$MODELS"/*.pt

  # BioCLIP 2 : le modèle publié (1,7 Go) est découpé une fois en deux parties
  # (image.pt, texte.pt) que l'analyse charge séparément, pour tenir dans peu
  # de mémoire vive ; le fichier publié est ensuite effacé.
  STAMP="$BIOCLIP_DIR/source.sha256"
  if [[ ! -s "$BIOCLIP_DIR/image.pt" || ! -s "$BIOCLIP_DIR/texte.pt" ]] \
     || [[ "$(cat "$STAMP" 2>/dev/null)" != "${BIOCLIP_SHA256[open_clip_model.safetensors]}" ]]; then
    FREE_MB=$(df -BM --output=avail "$MODELS" | tail -1 | tr -dc '0-9')
    if [[ -n "$FREE_MB" && "$FREE_MB" -lt 3600 ]]; then
      echo "    ATTENTION : ${FREE_MB} Mo libres sous $MODELS ; la préparation de BioCLIP 2 en demande 3,5 Go." >&2
    fi
    SRC_BC="$BIOCLIP_DIR/source"
    install -d -o rtsp-web -g rtsp-web -m 750 "$BIOCLIP_DIR" "$SRC_BC"
    for f in "${!BIOCLIP_SHA256[@]}"; do
      if ! echo "${BIOCLIP_SHA256[$f]}  $SRC_BC/$f" | sha256sum -c --status 2>/dev/null; then
        echo "    BioCLIP 2 : $f…"
        curl -fL --progress-bar "$BIOCLIP_URL/$f" -o "$SRC_BC/$f.part"
        echo "${BIOCLIP_SHA256[$f]}  $SRC_BC/$f.part" | sha256sum -c --status \
          || { rm -f "$SRC_BC/$f.part"; echo "Fichier $f corrompu (empreinte incorrecte)." >&2; exit 1; }
        mv "$SRC_BC/$f.part" "$SRC_BC/$f"
      fi
    done
    chown -R rtsp-web:rtsp-web "$BIOCLIP_DIR"
    echo "    Préparation de BioCLIP 2…"
    if runuser -u rtsp-web -- env XDG_CACHE_HOME=/tmp TORCH_HOME=/tmp \
         "$VENV_AI/bin/python" -I "$APP/ai_worker.py" --prepare-species "$SRC_BC" "$BIOCLIP_DIR"; then
      echo "${BIOCLIP_SHA256[open_clip_model.safetensors]}" > "$STAMP"
      chown rtsp-web:rtsp-web "$STAMP"
      rm -rf "$SRC_BC"
    else
      echo "    ATTENTION : préparation de BioCLIP 2 impossible ; l'identification des espèces restera inactive." >&2
    fi
  fi
  echo "    Vérification du chargement du modèle…"
  printf '' | runuser -u rtsp-web -- env XDG_CACHE_HOME=/tmp TORCH_HOME=/tmp YOLO_CONFIG_DIR=/tmp \
      MPLCONFIGDIR=/tmp "$VENV_AI/bin/python" -I "$APP/ai_worker.py" \
      --model "$MODELS/md_v1000.0.0-redwood.pt" --threads 1 2>/dev/null | grep -q '"ready": true' \
    && echo "    MegaDetector opérationnel." \
    || echo "    ATTENTION : le modèle ne se charge pas ; détails dans journalctl -u rtsp-web après redémarrage."
fi

echo "==> Configuration"
install -d -m 750 -g rtsp-web "$ETC"
if [[ ! -f "$ETC/config.yaml" ]]; then
  install -m 640 -g rtsp-web "$SRC/config.yaml" "$ETC/config.yaml"
  echo "    Exemple copié dans $ETC/config.yaml : indiquez l'adresse de vos caméras et le dossier du NAS."
else
  echo "    $ETC/config.yaml existant conservé."
  grep -q "^storage:" "$ETC/config.yaml" || \
    echo "    ATTENTION : pas de section « storage » : les photos resteront sur ce serveur. Modèle : $SRC/config.yaml"
  grep -q "detection: *true" "$ETC/config.yaml" || \
    echo "    ATTENTION : aucune caméra n'a « detection: true » : la détection n'apparaîtra pas dans l'interface."
  grep -q "^site:" "$ETC/config.yaml" || \
    echo "    Info : pas de section « site » (latitude, longitude) : les données de soleil, de lune et de météo ne seront pas calculées (modèle : $SRC/config.yaml)."
  grep -q "^video:" "$ETC/config.yaml" || \
    echo "    Info : pas de section « video » : tampon vidéo de 30 minutes par défaut (modèle : $SRC/config.yaml)."
  grep -q "^activity:" "$ETC/config.yaml" || \
    echo "    Info : pas de section « activity » : passages regroupés par jour (animaux diurnes). Pour des animaux nocturnes : « activity: period: night » (modèle : $SRC/config.yaml)."
  if [[ $WITH_AI -eq 1 ]]; then
    grep -q "^ai:" "$ETC/config.yaml" || \
      echo "    Info : pas de section « ai » : tri automatique actif avec les réglages par défaut (modèle : $SRC/config.yaml)."
  fi
fi

NAS=$(python3 -c "import yaml;print(((yaml.safe_load(open('$ETC/config.yaml')) or {}).get('storage') or {}).get('nas_dir') or '')")
if [[ -n "$NAS" ]]; then
  if timeout 15 test -d "$NAS"; then
    if timeout 15 runuser -u rtsp-web -- test -w "$NAS"; then
      echo "    NAS : $NAS accessible en écriture."
    else
      echo "    ATTENTION : l'utilisateur rtsp-web ne peut pas écrire dans $NAS (options uid/gid du montage ou droits du NAS)."
    fi
  else
    echo "    ATTENTION : $NAS introuvable pour l'instant (partage non monté ?). Les photos attendront sur ce serveur."
  fi
fi

FREE_GB=$(df -BG --output=avail /var/lib | tail -1 | tr -dc '0-9')
if [[ -n "$FREE_GB" && "$FREE_GB" -lt 3 ]]; then
  echo "    ATTENTION : seulement ${FREE_GB} Go libres sous /var/lib ; le tampon vidéo demande 1 à 2 Go par heure et par caméra."
fi

echo "==> Services"
install -m 644 "$SRC/mediamtx.service" /etc/systemd/system/mediamtx.service
install -m 644 "$SRC/rtsp-web.service" /etc/systemd/system/rtsp-web.service
systemctl daemon-reload
systemctl enable mediamtx rtsp-web
systemctl restart mediamtx
systemctl restart rtsp-web

if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then
  echo "    Pare-feu ufw actif : ouvrez 8080/tcp, 8889/tcp, 8189/udp et 8888/tcp au réseau local."
fi

PORT=$(python3 -c "import yaml;print(((yaml.safe_load(open('$ETC/config.yaml')) or {}).get('server') or {}).get('port',8080))")
IP=$(hostname -I | awk '{print $1}')
echo
echo "rtsp-web $VERSION installé. Interface : http://${IP}:${PORT}/"
echo "Journaux : journalctl -u rtsp-web -f   et   journalctl -u mediamtx -f"
