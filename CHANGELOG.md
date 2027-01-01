# Historique des versions

## 7.5.0 — En développement

- Regroupement facultatif des présences par espèce, caméra et site avec
  un délai en minutes. La valeur 0 conserve le décompte habituel.
- Comparaison des effectifs avant et après regroupement dans Statistiques.
  L’actogramme indique le nombre de présences regroupées.
- Les synthèses ODS et CSV reprennent le délai. Les segments de Passages,
  les médias et la copie quotidienne du NAS restent inchangés.

## 7.4.0 — Validée sur le serveur

- Nouvelle section Météo et lune dans Statistiques. Comparaison des présences
  pour 100 heures selon la pluie, la température, la nébulosité, le vent,
  l’humidité relative et la présence de la Lune pendant la nuit.
- Durées et décomptes par condition, en tenant compte des interruptions,
  des relevés manquants et des filtres de la page.

## 7.3.0 — Validée sur le serveur

- Dans Statistiques, comparaison des premiers et derniers passages aux heures
  du lever et du coucher. En mode nuit, les repères sont le coucher puis
  le lever du lendemain.
- Écarts médians et répartition entre jour, crépuscule et nuit selon les
  filtres actifs. Les périodes incomplètes restent visibles dans le détail
  par caméra, hors synthèse.

## 7.2.0 — Validée sur le serveur

- Actogramme dans Statistiques, filtré par dates, caméra et espèce.
  Une ligne par jour ou nuit civile et par site, un point par présence.
- Courbes du lever et du coucher du soleil et mise en évidence du jour.
- Lecture des présences à la souris, au clavier ou au toucher. Le décalage
  UTC distingue les heures répétées lors du passage à l’heure d’hiver.

## 7.1.0 — Validée sur le serveur

- Graphique d’activité par jour ou nuit civile dans Statistiques, avec
  choix du nombre de présences ou du taux pour 100 heures surveillées.
- Moyenne glissante sur sept périodes terminées. Le taux utilise les heures
  cumulées des caméras sélectionnées. Une lacune interrompt la courbe.
- Lecture des valeurs au clavier, à la souris ou au toucher.

## 7.0.1 — En préparation

- Les exports ODS et CSV sont regroupés dans Statistiques. La page Passages
  conserve le téléchargement des photos et vidéos, à l’unité ou par lot.

## 7.0.0 — 2027-01-01

- Nouvelle page Statistiques avec filtres par dates, caméra et espèce.
  Décompte des présences, heures surveillées, taux pour 100 heures,
  répartition par marquage et comparaison des caméras.
- Détail par jour ou nuit civile avec premiers et derniers passages.
  Les exports ODS et CSV reprennent les filtres de la page.

### Conservation des vidéos des fausses alertes (travaux de la branche 6.10)

- Après confirmation d’une fausse alerte manuelle, suppression immédiate
  des extraits vidéo des segments marqués. Photos, vignettes et fiches conservées.
- En mode `hide`, suppression de la vidéo sept jours après le classement
  automatique. La visionneuse indique l’échéance. Corriger le classement
  avant cette date annule la suppression.
- Migration SQLite sans suppression rétroactive. Reprise des suppressions
  après redémarrage ou indisponibilité du NAS. L’analyse des anciens
  passages reste sans suppression.

## 6.9.0 — 2026-12-26

- Écriture progressive des lignes de Passages et des CSV dans le ZIP pour
  réduire le pic de mémoire. Calcul des cycles solaires partagé entre les
  feuilles et réutilisation des horaires de lever et de coucher.
- Contrôles sur deux caméras et 90 jours simulés, avec correction d’espèce,
  arrêt de surveillance et comparaison des durées et des taux. Vérification
  des exports ODS, ZIP, CSV individuels et du contenu destiné au NAS.
- Exemple de comparaison des caméras dans les README et précisions dans
  le mode d’emploi. Formats, base et configuration inchangés depuis la 6.8.

## 6.8.0 — 2026-12-26

- Nouvelles feuilles Journées solaires et Nuits dans les exports ODS, avec
  leurs équivalents `journees_solaires.csv` et `nuits_solaires.csv` dans le
  ZIP, sur le NAS et par l’API. En mode nuit, le tableau de midi à midi devient
  Nuits civiles et conserve le fichier `nuits.csv`.
- Décomptes par groupe et par espèce, premiers et derniers passages et délais
  relatifs aux levers et couchers. Comparaison des deux premières et dernières
  heures du jour, des crépuscules, de la nuit profonde et de la présence de la lune.
- Durées et taux calculés sur la fenêtre retenue. Les périodes tronquées sont
  signalées. La météo de la période et celle de la surveillance sont séparées.
- Aucune migration ni nouvelle clé de configuration depuis la 6.7.

## 6.7.0 — 2026-12-19

- Nouvelle feuille Heures, fichier `heures.csv` dans le ZIP et sur le NAS et
  accès direct avec `/api/export.csv?table=heures`.
- Durées réellement surveillées par phase solaire et avec lune levée,
  météo horaire, groupes d’animaux et décomptes par espèce retenue.
- Taux pour 100 heures dans Heures et dans la synthèse Jours ou Nuits.
- Une présence fractionnée compte au début du premier segment, y compris
  lorsque les filtres coupent la présence. Priorité aux corrections humaines.
- La feuille Passages conserve les marquages individuels et exclut les suites
  classées en fausses alertes. Les taux restent vides si un passage compté
  débute hors des intervalles surveillés.
- Suppression du plafond de 100 000 événements pour les exports. Écriture
  du XML du classeur ligne par ligne dans l’archive.
- Aucune migration de la base ni modification de configuration depuis la 6.6.

## 6.6.0 — 2026-12-19

- Journal de surveillance par caméra indépendant de la météo et du NAS.
  Exclusion de l’apprentissage et des interruptions, points de reprise et
  correction de l’arrêt des fils de détection.
- Historique des sites et fuseau des exports. Les relevés antérieurs à la
  migration sont attribués au premier site configuré.
- Exports ODS et CSV enrichis du site, du décalage UTC des passages et de
  la couverture des relevés. Les taux restent vides si la couverture est partielle.
- Météo par site avec modèle enregistré, recherche quotidienne des lacunes
  sur 92 jours et conservation des valeurs connues en cas de réponse partielle.
- Migration SQLite automatique et tests de régression dans `tests/`.

## 6.5.0 — 2026-12-06

Visionneuse réorganisée.

- La fenêtre d'un passage regroupe ses commandes par rôle : en-tête (passage
  affiché, rang, plus récent / plus ancien, fermeture), commandes
  d'affichage posées sur l'image (Vidéo / Photo, avis du détecteur, cadre
  du détecteur), marquage en trois lignes (Proposé, Espèce, Sinon) et
  barre Fichiers en bas.
- Un seul bouton « Télécharger » ouvre la liste des fichiers du passage,
  avec leur format et la taille de la photo ; « Supprimer le passage » est
  mis à l'écart, à droite.
- Les touches du clavier (C, X, 0) sont rappelées sur les boutons ; Échap
  ferme d'abord la liste « Télécharger », puis la fenêtre.
- Sur téléphone, la fenêtre occupe tout l'écran : commandes d'affichage sous
  l'image, boutons de 44 px, espèces fréquentes sur deux colonnes.

## 6.4.0 — 2026-12-06

Présences prolongées filmées sans interruption.

- Correction : un passage était coupé au bout de 60 secondes, et le passage
  suivant, commencé aussitôt, était ignoré par le délai entre deux passages.
  Un animal resté plusieurs minutes devant la caméra n'était donc filmé
  qu'une minute sur deux, et son départ pouvait manquer.
- Le passage qui suit une coupure est désormais une « suite » : il est
  enregistré sans tenir compte du délai, avec sa photo, son extrait et son
  analyse. La galerie et la visionneuse l'indiquent (« suite du passage
  de 02:14:37 »).
- Nouveau réglage par caméra, **Durée maximale d'un passage** (seuils) :
  30 s à 10 min, 1 min par défaut. Valeur de départ dans
  `detection_defaults.max_event`.
- Le décor reste figé pendant toute la présence, suites comprises, pour
  qu'un animal immobile ne s'y fonde pas. Après 30 minutes de présence
  ininterrompue, il est réappris (objet tombé dans le champ).
- Marquer un passage marque aussi les autres morceaux de la même présence
  (sauf ceux que vous avez marqués autrement). Dans les données d'activité,
  une présence compte pour un passage ; nouvelle colonne `suite_de` dans le
  tableau des passages.
- Base de données : colonne `continues`, ajoutée automatiquement ; les
  passages existants sont repris sans changement.
- Délai de relecture des extraits proportionnel à leur durée.

## 6.3.0 — 2026-12-04

Application pour téléphone (PWA).

- L'interface s'installe sur l'écran d'accueil d'un téléphone comme une
  application : manifeste, icônes (empreinte de patte), plein écran,
  ouverture sur la page Passages, raccourcis Passages et Direct.
- Service worker : il ne garde en cache que la page « Serveur injoignable »,
  affichée quand le serveur ne répond pas (Tailscale coupé, service
  arrêté) ; passages, photos, extraits et marquages viennent toujours du
  serveur. Il n'est actif qu'en HTTPS.
- Accès recommandé : `tailscale serve --bg 8080` (HTTPS avec un certificat
  valide, sans exposition à Internet). Le direct ne fonctionne pas par cette
  voie.
- Nouvelles adresses : `/manifest.webmanifest`, `/sw.js`, `/hors-connexion`.
  Aucune nouvelle clé de configuration : le nom de l'application est
  `server.title`.
- `install.sh` copie aussi les icônes (`static/*.png`, `static/*.svg`).
- Mode d'emploi : section « Application pour téléphone ».

## 6.2.0 — 2026-12-02

Identification automatique des espèces par BioCLIP 2.

- Quand MegaDetector voit un animal, [BioCLIP 2](https://huggingface.co/imageomics/bioclip-2)
  (Imageomics, licence MIT) compare son cadre aux espèces de la liste qui
  ont un nom latin et à 42 espèces de référence courantes en France. Une
  espèce de la liste à 0,85 ou plus marque le passage (« auto ») ; sinon,
  les trois meilleures propositions sont enregistrées et affichées. Un
  marquage fait par l'utilisateur n'est jamais modifié ; une espèce de
  référence n'est jamais marquée automatiquement.
- Page Passages : pastilles « Espèce (auto, 93 %) » et « Espèce ? 76 % »,
  filtre « À vérifier (identification auto) ». Dans la visionneuse : les
  propositions avec nom latin et confiance, cliquables (une espèce de
  référence s'ajoute à la liste), et bouton « Confirmer » (touche C).
- Réglages : état de l'identification dans l'onglet Tri automatique ;
  colonne « Nom latin » modifiable et nom latin à l'ajout dans l'onglet
  Espèces, avec suggestions des espèces courantes.
- Liste des espèces : nom latin et nom anglais (ce dernier sert seulement à
  l'identification et ne s'affiche pas). « Souris, mulot » regroupe mulot
  sylvestre et souris grise. Les bases existantes sont reprises sans perte ;
  les espèces ajoutées avant cette version reçoivent leur nom latin si leur
  nom français est connu.
- « Analyser les passages anciens » propose aussi l'espèce des passages déjà
  triés « animal ».
- Exports : colonnes « Nom latin », « Espèce proposée » et « Confiance
  espèce ».
- Configuration : section `ai.species` (`enabled`, `threshold`).
- `install.sh` : `open_clip_torch` 4.2.2 et BioCLIP 2 à une révision épinglée
  (empreintes vérifiées, 1,7 Go), découpé une fois en deux parties pour
  tenir dans peu de mémoire ; avertissement si mémoire vive et swap
  réunies font moins de 5 Go. Avec 2,5 Go de mémoire vive, la swap prend le
  relais : mêmes résultats, environ 7 s par animal au lieu de 1 s.
- Analyse : images de travail en PNG au lieu de JPEG (une compression de
  plus faisait perdre en précision).
- SpeciesNet, prévu au départ, a été essayé et écarté : sur les photos du
  piège, il ne donne jamais l'espèce.

## 6.1.0 — 2026-12-01

Modifications de l'interface.

- Thème sombre systématique, quel que soit le réglage du système ou du
  navigateur.
- Page Réglages organisée en onglets : Détection (zones, position, seuils,
  dernières détections), Tri automatique, Vidéo, Stockage, Données
  d'activité, Espèces et Mode d'emploi. L'onglet ouvert figure dans
  l'adresse (`/reglages/<caméra>#tri`, par exemple) ; navigation au clavier
  avec les flèches. Le direct n'est chargé que dans l'onglet Détection.
- Nouvel onglet « Mode d'emploi » : fonctionnement de chaque réglage, valeurs
  possibles et valeurs de départ, clés du fichier de configuration. Chaque
  carte a un lien « Mode d'emploi » vers sa section.

## 6.0.1 — 2026-12-01

- Analyse après coup des passages enregistrés avant le tri automatique :
  bouton « Analyser les passages anciens » dans la carte « Tri automatique »
  des Réglages (avancement, durée restante estimée, arrêt possible). Chaque
  passage est analysé sur sa photo et deux images de son extrait vidéo ; la
  reprise ne passe qu'après les nouveaux passages et ne supprime jamais rien
  (« supprimer » y vaut « masquer »). Les photos déjà copiées sur le NAS ne
  sont pas remplacées.
- `install.sh` est de nouveau exécutable dans l'archive.

## 6.0.0 — 2026-12-01

Généralisation à toute la faune sauvage et tri automatique des passages.

- Tri automatique par MegaDetector (MDv1000, modèles « redwood » et
  « cedar ») : chaque passage est analysé sur trois images ; s'il n'y voit
  ni animal, ni personne, ni véhicule, il est classé « fausse alerte » et
  masqué (réglable : masquer, supprimer ou garder). Pour un animal, la
  photo retenue devient l'image où il est le mieux vu, et son cadre
  s'affiche dans la visionneuse. Un marquage fait par l'utilisateur n'est
  jamais modifié.
- Le modèle tourne dans un processus séparé, à priorité basse, avec son
  propre environnement Python (`/opt/rtsp-web/venv-ai`, PyTorch version
  processeur) : l'application principale reste sur les paquets Debian et
  fonctionne comme avant si ce module n'est pas installé
  (`install.sh --sans-ia`).
- Marquage par espèce : liste de départ des oiseaux et mammifères courants
  des jardins, modifiable depuis la page Passages (« Nouvelle espèce… ») et
  depuis Réglages. Raccourcis : 1 à 6 pour les espèces les plus marquées,
  X pour fausse alerte, 0 pour non marqué. Les marquages « souris » et
  « autre animal » des versions précédentes sont repris.
- Page Passages : filtre par espèce, fausses alertes masquées par défaut,
  marquage groupé vers n'importe quelle espèce, indication « analyse… »
  sur les vignettes.
- Période étudiée (`activity.period`) : `day` (par défaut, animaux diurnes),
  passages regroupés par jour et situés par rapport au lever et au coucher
  du soleil ; `night` pour les animaux nocturnes (fonctionnement des
  versions 5).
- Données d'activité : colonnes espèce, auteur du marquage, verdict et
  confiance du détecteur ; feuille « Jours » (ou « Nuits ») avec le nombre
  de passages par espèce et la température maximale ; export filtrable par
  espèce (`retenus=<espèce>` ou `identifies`).
- Réglages : carte « Tri automatique » (état, modèle, file d'attente, bilan),
  colonne « Détecteur » dans le journal des détections (aussi en position
  Observation), carte « Espèces », période étudiée dans « Données
  d'activité ».
- Seuils de départ adaptés aux oiseaux : taille minimale 2 %, persistance 2,
  délai entre deux passages 20 s.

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
