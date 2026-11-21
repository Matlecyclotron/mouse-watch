# Historique des versions

## 5.2.0 — 2026-11-21

- Réglages : nouvelle carte « Données d'activité » qui rappelle les
  coordonnées du terrain, les coordonnées arrondies transmises à
  Open-Meteo, le modèle météo, la maille de calcul réellement utilisée
  (position et altitude), la date et l'heure de la dernière mise à jour et
  la dernière heure de données disponible, ainsi que l'erreur éventuelle.
- Choix du modèle météo avec la clé `weather.model` de `config.yaml`
  (`best_match` par défaut, ou par exemple `meteofrance_seamless`) ; un
  changement de modèle entraîne une nouvelle récupération des 92 derniers
  jours.

## 5.1.0 — 2026-11-21

- Réunit la 5.0.0 (données d'activité) et la 4.1.0 (actions groupées sur
  les passages).
- Marquage groupé : la barre de sélection permet de marquer d'un coup les
  passages choisis comme souris, autre animal, fausse alerte ou non marqués.
- Suppression groupée adaptée à la version 5 : les passages supprimés
  restent comptés dans les données d'activité (sauf fausses alertes) et
  sont ignorés par les actions groupées suivantes.

## 5.0.0 — 2026-11-13

- Collecte des données d'activité : périodes d'observation de chaque caméra
  (position Enregistrement, analyse active) et historique daté des réglages.
- Marquage des passages (souris, autre animal, fausse alerte) dans la page
  Passages, avec filtre, navigation et raccourcis clavier. Supprimer une
  photo conserve désormais le passage dans l'index, pour les statistiques.
- Soleil et lune calculés localement (nouveau module `astro.py`, sans
  dépendance) : coucher, lever, crépuscules, éclairement et hauteur de la lune.
- Météo horaire récupérée auprès d'Open-Meteo (coordonnées arrondies à
  environ 1 km), conservée localement.
- Export des données : classeur LibreOffice (.ods) à trois feuilles
  (Passages, Nuits, Notice) ou CSV ; copie quotidienne en CSV dans le dossier
  `statistiques/` du NAS ; adresse directe `/api/export.csv`.
- Configuration : sections `site` (latitude, longitude) et `weather`.

## 4.1.0 — 2026-11-15

- Actions groupées dans la page Passages : bouton « Sélectionner », cases à
  cocher sur les vignettes, sélection d'une nuit entière ou d'une plage
  (Maj + clic), barre d'actions avec le nombre de passages choisis.
- Téléchargement de la sélection en une archive ZIP (photos et vidéos, ou
  photos seules), avec les fiches JSON et l'arborescence caméra/date du NAS ;
  les fichiers illisibles sont listés dans l'archive.
- Suppression groupée avec confirmation ; en cas d'échec (NAS injoignable),
  les passages non supprimés restent sélectionnés.
- Au plus 500 passages par action ; archives préparées conservées 30 minutes
  dans `/var/lib/rtsp-web/downloads`.

## 4.0.1 — 2026-11-11

- Correction : après un changement brusque de luminosité, la détection
  pouvait rester bloquée (image entièrement vue « en mouvement ») jusqu'à
  un passage par la position Arrêtée. Le décor est désormais entièrement
  réappris après chaque changement global de l'image.
- Garde-fou : si l'image reste largement « en mouvement » plus de 20 s
  d'affilée, le décor est réappris automatiquement.
- Le décor n'est plus figé par de petites taches de bruit, seulement par un
  objet de taille suffisante : meilleure adaptation en faible lumière.
- Réglages : message pendant le réapprentissage du décor.

## 4.0.0 — 2026-11-10

- Extrait vidéo de chaque passage enregistré : de 2 s avant le début à 2 s
  après la fin (marges réglables de 0 à 10 s), au format MP4, rangé à côté
  de la photo sur le NAS.
- Enregistrement continu par MediaMTX dans un tampon local
  (`/var/lib/mediamtx/recordings`, 30 minutes par défaut), actif seulement
  en position Enregistrement avec l'extrait vidéo coché ; découpe sans
  réencodage par le service de relecture de MediaMTX.
- Nouveau module `recording.py` ; index des passages complété (état de
  l'extrait), mis à jour automatiquement.
- Interface : lecture des extraits et bascule vers la photo dans Passages,
  repère « vidéo » sur les vignettes, réglages vidéo par caméra, état du
  tampon.
- Configuration : section `video` (`buffer_minutes`) et clé
  `mediamtx.playback` ; MediaMTX : relecture activée sur 127.0.0.1:9996.

## 3.0.0 — 2026-11-09

- Détection de mouvement par caméra (OpenCV) : zones tracées à main levée,
  zones d'exclusion, taille minimale, sensibilité, persistance, délai entre
  deux passages, rejet des changements globaux de l'image.
- Sélecteur à trois positions (arrêtée, observation, enregistrement) sur la
  page Direct et dans les réglages, conservé après redémarrage.
- Photo en pleine résolution de chaque passage, écrite localement puis
  copiée sur le NAS ; état du NAS affiché dans l'interface.
- Nouvelles pages : Passages (photos par nuit) et Réglages (par caméra).
- Configuration : sections `storage` et `detection_defaults`, clé
  `detection` par caméra ; réglages de l'interface dans
  `/var/lib/rtsp-web/settings.json`.
- Service systemd : dossier d'état `/var/lib/rtsp-web`, `ProtectSystem=full`
  pour l'écriture sur un partage monté sous `/mnt`.

## 2.0.0 — 2026-11-08

- MediaMTX installé sur le serveur comme relais ; lecture WebRTC (moins
  d'une seconde de latence) avec repli HLS.
- Caméras déclarées automatiquement auprès de MediaMTX par son API.
- Interface : zoom numérique, capture d'image, plein écran.

## 1.0.0 — 2026-11-08

- Première version : conversion RTSP vers HLS par FFmpeg, mosaïque web.
