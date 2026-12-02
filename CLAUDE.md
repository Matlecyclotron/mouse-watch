# mouse-watch (rtsp-web) — consignes pour Claude Code

Piège photographique pour la faune sauvage, sous Debian. Projet personnel,
dépôt GitHub `Matlecyclotron/mouse-watch`, licence GPL-3.0-or-later.

## Noms
- Le dépôt s'appelle **mouse-watch** ; l'application garde son nom technique
  **rtsp-web** : service systemd `rtsp-web`, code dans `/opt/rtsp-web`,
  configuration `/etc/rtsp-web/config.yaml`, données `/var/lib/rtsp-web`.
  Ne pas renommer ces chemins.

## Architecture
- Raspberry Pi + Camera Module 2 NoIR (MediaMTX sur le Pi) → RTSP → serveur
  Debian : MediaMTX v1.21.3 (relais WebRTC/HLS, enregistrement continu fMP4,
  API 127.0.0.1:9997, relecture 127.0.0.1:9996) + application Flask/Waitress.
- Python 3 du système, paquets Debian uniquement (python3-flask, -yaml,
  -waitress, -opencv, -numpy) : pas de pip pour l'application principale.
- Le tri automatique (MegaDetector) et l'identification des espèces
  (BioCLIP 2, version 6.2) tournent dans un processus séparé (`ai_worker.py`)
  lancé avec `/opt/rtsp-web/venv-ai/bin/python` (PyTorch CPU, `megadetector`,
  `yolov9pip`, `open_clip_torch` épinglé). BioCLIP 2 est découpé à
  l'installation en `image.pt` et `texte.pt`
  (`/var/lib/rtsp-web/models/bioclip-2`). L'application principale n'importe
  jamais torch et doit fonctionner sans ce module (`install.sh --sans-ia`).
- Photos/extraits écrits d'abord en local puis copiés sur le NAS (autofs,
  `/mnt/nas/cameras`) ; un NAS absent ne doit jamais bloquer la détection.

| Fichier | Rôle |
| --- | --- |
| `app.py` | démarrage, pages, API (`__version__` ici) |
| `mediamtx.py` | déclaration des caméras auprès de MediaMTX |
| `detection.py` | détection de mouvement OpenCV (MOG2, zones, seuils) |
| `storage.py` | fichiers, copie NAS, index SQLite `events.db` |
| `settings.py` | réglages de l'interface (`settings.json`) |
| `recording.py` | extraits vidéo tirés de l'enregistrement MediaMTX |
| `stats.py`, `astro.py`, `export.py` | données d'activité, soleil/lune, ODS/CSV |
| `species.py` | liste des espèces (table `species`) |
| `ai.py`, `ai_worker.py` | tri automatique MegaDetector, identification BioCLIP 2 |
| `templates/`, `static/` | interface (HTML, CSS, JS sans framework ni build) |

## Règles
- **Langue** : interface, messages de journal, commentaires du code,
  CHANGELOG et `README.fr.md` en français ; `README.md` en anglais, à tenir
  à jour en même temps que la version française.
- **Interface** : thème sombre systématique (variables CSS dans
  `static/app.css`), accessible au clavier, utilisable sur téléphone.
- **Écritures par l'API** : en-tête `X-Requested-With: rtsp-web` obligatoire
  (vérifié dans `app.py`) ; les actions groupées sont limitées à 500 passages.
- **Base de données** : toute nouvelle colonne passe par une migration dans
  `Storage.__init__` ; les données des versions précédentes doivent être
  reprises sans perte. Un passage supprimé reste compté (suppression douce).
- **Marquage** : un marquage fait par l'utilisateur (`tag_source = 'user'`)
  n'est jamais modifié par un traitement automatique.
- **Configuration** : `install.sh` conserve le `config.yaml` existant ; toute
  nouvelle clé doit avoir une valeur par défaut raisonnable et figurer dans
  `config.yaml` (modèle commenté), les README et l'onglet Mode d'emploi
  (`templates/aide.html`).
- **Secrets** : ne jamais committer le vrai `/etc/rtsp-web/config.yaml`,
  ni `/etc/nas-credentials`, ni aucun identifiant.
- **`install.sh`** doit rester exécutable (`git update-index --chmod=+x`).

## Versions et Git
- Numérotation `X.Y.Z` ; à chaque version : `__version__` dans `app.py`,
  section en tête de `CHANGELOG.md`, numéros dans les commandes
  d'installation des deux README.
- Une branche par version en cours de développement, créée depuis `main` ;
  fusion dans `main` puis tag `vX.Y.Z` et release GitHub une fois validée.
- Feuille de route : version 6.2 = identification des espèces par
  BioCLIP 2 (SpeciesNet essayé et écarté) ; version 7 = page Statistiques.

## Tester
- Syntaxe : `python3 -m py_compile *.py` et `node --check static/*.js`.
- Essai local : copier `config.yaml`, faire pointer `storage.state_dir`,
  `storage.local_dir` et `storage.nas_dir` vers des dossiers temporaires,
  lancer `mediamtx mediamtx.yml &` puis `python3 app.py -c config.yaml -v`.
  Une caméra simulée peut être publiée avec ffmpeg (`-f lavfi -i color=…`
  avec un rectangle en mouvement, sortie `-f rtsp`).
- Vérifier l'interface dans un navigateur, y compris en largeur téléphone.
- Feuille de route détaillée : docs/feuille-de-route.md (à mettre à jour à chaque version).
