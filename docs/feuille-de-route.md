# rtsp-web — Feuille de route des évolutions


## Point de départ

La version 7.0.0 du 1er janvier 2027 réunit la page Statistiques et la gestion
des vidéos des fausses alertes développée sur la branche 6.10. Le fonctionnement des versions
7.0 à 7.4 a été confirmé sur le serveur Debian.

La souris ayant quitté son terrier, l'outil s'est ouvert à toute la faune sauvage : la version 6 a apporté le tri automatique par MegaDetector, la version 6.1 le thème sombre, les Réglages en onglets et le mode d'emploi. La version 6.2 a ajouté l'identification des espèces par BioCLIP 2, validée sur le serveur le 4 décembre 2026. La version 6.3 a ajouté l'application pour téléphone (PWA), accessible par Tailscale, validée le 4 décembre 2026. La version 6.4 corrige l'enregistrement des présences de plus d'une minute, validée sur le serveur le 6 décembre 2026. La version 6.5 regroupe par rôle les commandes de la visionneuse, validée sur le serveur le 6 décembre 2026 ; la photo haute définition prise par le Pi y a été essayée puis écartée. Les versions 6.6 à 6.9 ont fiabilisé les durées de surveillance et les exports horaires et solaires.

La version actuelle repose sur deux briques installées sur le serveur Debian :

- **MediaMTX** récupère le flux du Raspberry Pi en RTSP et le rediffuse aux navigateurs en WebRTC (moins d'une seconde de décalage), avec un repli en HLS.
- **rtsp-web** (Python, Flask, OpenCV) déclare les caméras auprès de MediaMTX, détecte les passages et en enregistre une photo et un extrait vidéo sur le NAS, et sert l'interface : direct, passages, statistiques et réglages.

La caméra est une Raspberry Pi Camera Module 2 NoIR. D'abord placée à 20 cm de l'entrée d'un terrier de souris, elle est désormais orientée vers le sol et filme surtout des oiseaux. Aucun achat de caméra n'est prévu pour l'instant.

## Version 3 (livrée) : détection de mouvement et photo

À chaque passage dans la zone de l'entrée, une photo en pleine résolution est enregistrée sur le NAS.

**Analyse du flux.** Un module Python avec OpenCV (paquet Debian `python3-opencv`) lit le flux réémis localement par MediaMTX. Il analyse une image réduite (320 × 180) à 15 images par seconde au moins, pour ne pas manquer une souris rapide. La détection compare chaque image à un modèle de l'arrière-plan qui s'adapte lentement (soustraction de fond).

**Filtres contre les fausses alertes :**

- Zones de détection tracées à main levée dans l'interface, au ras du sol autour de l'entrée, avec d'éventuelles zones d'exclusion (voir Tracé des zones).
- Taille minimale de 3 à 4 % de l'image, la souris en occupant environ 10 %.
- Persistance : le mouvement doit durer quelques images et toucher le sol, ce qui écarte les insectes proches de l'objectif.
- Rejet des changements globaux (allumage de l'éclairage, variation d'exposition).
- Délai de carence entre deux événements, pour qu'un aller-retour donne une seule photo.
- Adaptation lente de l'arrière-plan, pour qu'une souris immobile ne soit pas absorbée dans le décor.

**Tracé des zones.** Le contour se dessine à main levée, au doigt ou à la souris, sur l'image en direct ; la forme se ferme au relâchement. Le zoom reste disponible pendant le tracé pour suivre précisément le bord du terrier.

- **Plusieurs zones** à surveiller sont possibles, par exemple pour deux entrées.
- **Zones d'exclusion**, tracées de la même façon dans une autre couleur, pour retirer de l'analyse un élément mobile (touffe d'herbe) sans redessiner le reste.
- **Retouche** : après le tracé, chaque sommet peut être déplacé ; boutons « Annuler le dernier tracé » et « Tout effacer ».

En arrière-plan, le tracé (plusieurs centaines de points) est simplifié en une forme de 20 à 60 sommets (algorithme de Ramer-Douglas-Peucker). Les coordonnées sont enregistrées en proportion de l'image (0 à 1) dans `settings.json`, pour rester valables si la résolution change. Le serveur convertit les zones en masque avec OpenCV (`cv2.fillPoly`) : zones à surveiller moins zones d'exclusion.

**Photo retenue.** L'application garde l'image où la zone en mouvement est la plus grande, en pleine résolution, au format JPEG. Une fiche JSON l'accompagne : date, heure, durée du passage, taille détectée.

**Activation depuis l'interface.** Chaque caméra a un sélecteur à trois positions :

- **Arrêtée** : aucune analyse. Le serveur cesse de décoder le flux pour la détection ; le direct reste disponible.
- **Observation** : l'application détecte et affiche les passages sans enregistrer. Position utilisée pour régler les seuils lors d'une première nuit.
- **Enregistrement** : détection et photos sur le NAS.

Une version compacte du sélecteur figure dans la barre de chaque vignette, la version complète sur la page de réglages. Un repère permanent sur la vignette signale la position, par exemple un point rouge en enregistrement. La position est conservée après un redémarrage ; chaque changement est noté dans le journal du service, avec l'heure.

**Stockage sur le NAS.** Le partage est monté par autofs ; chemin retenu sur le serveur : `/mnt/nas/cameras`. Les fichiers sont rangés par caméra puis par date : `terrier/2026-11-12/02-14-37.jpg`. Chaque photo est d'abord écrite sur le disque local, puis copiée sur le NAS dès qu'il répond : un NAS injoignable ne bloque ni ne perd rien. Le service systemd est adapté pour autoriser l'écriture dans ce dossier.

**Interface.** Une page « Passages » liste les photos par nuit, avec agrandissement et suppression. La page de réglages permet de tracer la zone, d'ajuster les seuils et de choisir la position du sélecteur.

## Organisation de la configuration (version 3)

Les réglages d'installation restent dans le fichier YAML ; les réglages de détection passent dans l'interface.

**Fichier YAML (`/etc/rtsp-web/config.yaml`) : l'installation.** Il contient le chemin du NAS, le dossier tampon local, la durée de conservation, la liste des caméras et les ports. Ces réglages changent rarement et touchent au système : ils s'éditent à la main, puis le service redémarre. L'interface n'ayant pas d'authentification, les laisser hors de l'interface évite qu'un poste du réseau modifie le chemin d'écriture.

```yaml
storage:
  nas_dir: /mnt/nas/cameras              # partage monté par autofs
  local_dir: /var/lib/rtsp-web/pending   # tampon si le NAS ne répond pas
  keep_days: 0                           # 0 = jamais d'effacement automatique

cameras:
  - id: jardin
    name: "Jardin"
    url: "rtsp://192.168.1.30:8554/cam"
    detection: true                      # autorise la détection (position choisie dans l'interface)
```

**Interface : les réglages de détection.** Zone autour du terrier, taille minimale, sensibilité, persistance, délai entre deux passages et position du sélecteur (arrêtée, observation, enregistrement). Ils prennent effet immédiatement, sans redémarrage. L'application les enregistre dans `/var/lib/rtsp-web/settings.json`, fichier non destiné à l'édition manuelle. Le YAML peut fournir des valeurs de départ ; un bouton rétablit ces valeurs par défaut.

**Droits d'écriture du service.** Le service systemd utilise `ProtectSystem=full`, qui laisse `/mnt` accessible en écriture pour le partage monté par autofs ; les droits de l'utilisateur `rtsp-web` limitent ce qu'il peut écrire. Un changement de chemin du NAS demande seulement de redémarrer le service.

**État du stockage dans l'interface.** Au démarrage puis régulièrement, l'application vérifie qu'elle peut écrire sur le NAS et affiche son état : disponible, injoignable (photos conservées en local en attendant) ou écriture refusée (problème de droits).

## Version 4 (livrée) : module d'enregistrement vidéo

Chaque passage enregistré produit, en plus de la photo, un extrait vidéo couvrant 2 secondes avant le début du passage et 2 secondes après sa fin.

**Principe : un tampon continu.** La détection réagit toujours après le début du passage : pour remonter de 2 secondes, la vidéo doit déjà être enregistrée. MediaMTX enregistre donc le flux en continu sur le disque local du serveur et efface automatiquement ce qui dépasse une durée choisie. À chaque passage, l'application découpe la bonne portion de ce tampon.

```
caméra ─► MediaMTX ─► tampon continu (disque local, 30 min glissantes)
                          │
détection : passage de 02:14:37 à 02:14:39
                          │
                          └─► extrait 02:14:35 → 02:14:41 (MP4, sans réencodage)
                                  ─► dossier local ─► NAS, à côté de la photo
```

**Côté MediaMTX :**

- Enregistrement activé caméra par caméra, par l'API locale, au moment où l'application déclare la caméra (`mediamtx.py`) : format fMP4 en fichiers de quelques secondes, effacement après 30 minutes (réglable).
- Tampon dans `/var/lib/mediamtx/recordings`, dossier d'état du service `mediamtx` : c'est le seul endroit où ce service verrouillé peut écrire.
- Service de relecture (« playback ») activé dans `mediamtx.yml`, à l'écoute de 127.0.0.1 uniquement. Il fournit un extrait à partir d'une heure de début et d'une durée, sans réencodage.

**Côté rtsp-web : nouveau module `recording.py`.**

- À la fin d'un passage en position Enregistrement, la détection crée la photo comme aujourd'hui, puis confie l'extrait au module vidéo.
- Le module attend quelques secondes que MediaMTX ait écrit la fin du passage et la marge, puis demande l'extrait au service de relecture.
- Il vérifie la durée obtenue et retente quelques fois si la fin n'est pas encore disponible.
- L'extrait porte le nom de la photo (`02-14-37.mp4`) et suit le même chemin : écrit en local, puis copié sur le NAS par le module de stockage.
- Un extrait en échec n'empêche jamais la photo : le passage est simplement marqué « vidéo indisponible ».
- L'index SQLite reçoit une colonne pour l'extrait (fichier et état), ajoutée automatiquement lors de la mise à jour.

**Interface :**

- **Passages** : repère « vidéo » sur les vignettes ; la visionneuse lit l'extrait, permet de revenir à la photo et de télécharger l'un ou l'autre.
- **Réglages** : case « Enregistrer aussi un extrait vidéo » pour chaque caméra, et marges avant et après (2 s par défaut, jusqu'à 10 s), prises en compte immédiatement.
- **Stockage** : état de l'enregistrement continu (actif ou non, espace occupé par le tampon).

**Configuration.** Une seule clé nouvelle dans `config.yaml`, la durée du tampon :

```yaml
video:
  buffer_minutes: 30    # tampon continu sur le disque local du serveur
```

L'activation par caméra et les marges se règlent dans l'interface et sont conservées dans `settings.json`.

**Capacités et limites :**

- Espace : 1 à 2 Go par heure en 1080p, soit 0,5 à 1 Go pour un tampon de 30 minutes sur le serveur. Chaque extrait pèse 1 à 3 Mo sur le NAS.
- Écriture continue sur le disque du serveur : sans conséquence pour un disque dur ou un SSD récent.
- Sans réencodage, un extrait commence sur une image clé : il peut démarrer jusqu'à une ou deux secondes plus tôt que demandé, selon le réglage de la caméra.
- Pas d'extrait en position Observation, ni pour un passage ignoré par le délai entre deux passages.
- Pas de son : la Camera Module 2 n'en transmet pas.

**Tests prévus.** Même méthode que pour la version 3 : caméra simulée traversée par un objet, vérification que l'extrait couvre bien 2 s avant et après le passage, NAS débranché, redémarrage de MediaMTX pendant un passage. Le format exact des requêtes du service de relecture sera vérifié sur la version de MediaMTX installée (v1.21.3).

## Version 4.1 (livrée) : actions groupées sur les passages

Mise à jour de la branche principale, indépendante de la version 5.

- **Sélection** : bouton « Sélectionner » dans la page Passages, cases à cocher sur les vignettes, case « Toute la nuit » par groupe, plage avec Maj + clic, touche Échap pour sortir.
- **Barre d'actions** fixée en bas de page : nombre de passages choisis (dont avec vidéo), tout sélectionner ou désélectionner, télécharger, supprimer.
- **Téléchargement** : une archive ZIP préparée sur le serveur (photos et vidéos, ou photos seules), avec les fiches JSON et l'arborescence caméra/date du NAS. Archive conservée 30 minutes dans `/var/lib/rtsp-web/downloads` ; les fichiers illisibles (NAS injoignable) sont listés dans l'archive.
- **Suppression** groupée avec confirmation ; si le NAS ne répond pas, les passages non supprimés restent sélectionnés.
- Au plus 500 passages par action.

Reporté dans la version 5.1, avec un marquage groupé en plus.

## Version 5 (livrée) : collecte des données d'activité

Objectif : enregistrer dès que possible des données fiables et comparables dans le temps, avant même de les présenter en graphiques. Plus la collecte commence tôt, plus les séries seront longues.

**Périodes d'observation.** Le serveur note les intervalles pendant lesquels chaque caméra était en position Enregistrement, en ligne, avec une analyse active. Sans cela, une nuit sans passage ne se distingue pas d'une nuit sans surveillance. Ces périodes permettent de calculer un taux : passages par heure d'observation.

**Marquage des passages.** Dans la page Passages, chaque passage peut être marqué « souris », « autre animal » ou « fausse alerte ». Les statistiques retiennent au choix les passages confirmés ou tous ceux qui ne sont pas écartés. Supprimer une photo conserve la ligne de l'index, marquée « supprimée », pour ne pas fausser les comptes.

**Historique des réglages.** Chaque changement de zone ou de seuil est daté : il modifie ce qui est détecté, donc les comparaisons dans le temps.

**Données astronomiques, calculées localement.** À partir des coordonnées du terrain et sans service extérieur ni bibliothèque supplémentaire (module `astro.py`) : heures de coucher et de lever du soleil, crépuscules, phase et présence de la lune. Chaque passage est aussi situé en « heures après le coucher du soleil », mesure insensible à l'allongement des nuits et au changement d'heure.

**Météo, depuis Open-Meteo.** Une fois par jour, le serveur récupère les valeurs horaires de la veille pour les coordonnées du terrain : température, précipitations, couverture nuageuse, vent, humidité.

- Service gratuit pour un usage non commercial, sans clé d'accès ; données sous licence CC BY 4.0, avec mention de la source.
- Données de modèles météorologiques, pas de mesures sur place : une averse très locale peut leur échapper. L'historique ancien repose sur la réanalyse ERA5, à environ 30 km de résolution.
- Alternative plus fidèle si une station est proche : les observations des stations Météo-France, en accès libre, mais plus lourdes à exploiter.

**Stockage.** La base SQLite de l'application réunit passages, périodes d'observation, météo horaire et éphémérides.

**Export des données.** Un bouton « Télécharger les données », dans la page Passages puis dans la page Statistiques, ouvre un panneau de choix :

- **période** : dernière semaine, dernier mois, tout, ou dates libres ;
- **caméra** : une seule ou toutes ;
- **passages retenus** : seulement ceux marqués « souris », ou tous ceux qui ne sont pas écartés comme fausse alerte ;
- **format** : « Tableur (LibreOffice) » par défaut, ou « CSV ».

**Contenu.** Deux tableaux prêts à l'emploi, plutôt que des données brutes à recouper :

- **Passages** : une ligne par passage, enrichie de son contexte (date, heure, durée, taille, marquage, heures depuis le coucher du soleil, phase de la lune, température, pluie et nuages à cette heure-là).
- **Nuits** : une ligne par nuit, y compris les nuits sans passage (durée d'observation, nombre de passages, taux par heure, premier et dernier passage, coucher et lever du soleil, météo résumée). C'est la base des comparaisons dans le temps.

**Format tableur (ODS), pour LibreOffice.** Un seul fichier avec trois feuilles : « Passages », « Nuits » et « Notice », qui décrit chaque colonne. Les cellules sont typées (dates, heures, nombres) : tri, filtres, tableaux croisés et graphiques fonctionnent dès l'ouverture, sans fenêtre d'import. Largeur des colonnes ajustée, ligne d'en-tête figée. Généré en Python avec une bibliothèque des dépôts Debian ; un export XLSX pour Excel pourrait s'ajouter facilement.

**Format CSV, pour l'archive et les scripts.** Un fichier ZIP réunit les deux tableaux en CSV et la notice. Fichiers texte en UTF-8, virgule comme séparateur et point décimal, lisibles par tout logiciel (Python, R).

- **Copie quotidienne sur le NAS** : chaque matin, les CSV complets sont écrits dans un dossier `statistiques/` du partage. Les données restent accessibles et sauvegardées sans ouvrir l'interface, même en cas de panne du serveur.
- **Adresse de téléchargement directe** pour les scripts, du type `/api/export.csv?depuis=2026-11-01`, avec les mêmes choix que le panneau.

**Configuration.** Nouvelles clés dans `config.yaml` :

```yaml
site:
  latitude: 47.50      # coordonnées du terrain (exemple)
  longitude: -2.00
weather:
  enabled: true        # récupération quotidienne depuis Open-Meteo
```

## Version 5.1 (livrée) : fusion des versions 4.1 et 5

La branche version-5 reçoit les actions groupées de la 4.1, adaptées aux données d'activité :

- **Suppression groupée** : les passages supprimés restent comptés dans les données (sauf fausses alertes) et sont ignorés par les actions groupées suivantes.
- **Marquage groupé** (nouveau) : un menu « Marquer comme » dans la barre de sélection marque d'un coup les passages choisis (souris, autre animal, fausse alerte, non marqué). Utile pour écarter en une fois une nuit de fausses alertes.
- **Téléchargement groupé** en archive ZIP, inchangé.

La publication se fait par une fusion Git de main dans version-5 ; les sept fichiers en conflit sont remplacés par leur version fusionnée.

## Version 5.2 (livrée) : rappel des paramètres météo dans les Réglages

Une carte « Données d'activité » dans la page Réglages rappelle :

- les coordonnées du terrain déclarées dans `config.yaml`, et les coordonnées arrondies (environ 1 km) transmises à Open-Meteo ;
- la source et le modèle météo ; le modèle se choisit avec la nouvelle clé `weather.model` (`best_match`, sélection automatique, par défaut ; `meteofrance_seamless` pour Météo-France). Un changement de modèle entraîne une nouvelle récupération des 92 derniers jours ;
- la maille de calcul réellement utilisée par le modèle (position et altitude), renvoyée par Open-Meteo ;
- la date et l'heure de la dernière mise à jour, la dernière heure de données disponible et, le cas échéant, l'erreur de la dernière tentative.

## Version 6 (livrée) : faune sauvage et tri automatique

L'outil passe d'un terrier de souris à toute la faune sauvage, et MegaDetector écarte les fausses alertes sans intervention.

**Tri automatique par MegaDetector.** Chaque passage retenu par la détection de mouvement est analysé sur trois images par [MegaDetector](https://github.com/agentmorris/MegaDetector) (version MDv1000, licence MIT), qui indique s'il voit un animal, une personne ou un véhicule. Il ne reconnaît pas l'espèce.

- Rien vu : le passage est classé « fausse alerte (auto) » et masqué ; il reste sur le NAS. Personne ou véhicule : même traitement par défaut. Chaque cas est réglable : masquer, supprimer ou garder.
- Animal : la photo retenue devient l'image où l'animal est le mieux vu, et la visionneuse dessine son cadre.
- Un marquage fait par l'utilisateur n'est jamais modifié ; la copie vers le NAS attend la fin de l'analyse.
- Deux modèles : redwood (le plus précis, environ 4 s par image en test) et cedar (environ 0,7 s). Environ 2,5 Go de mémoire vive.

**Architecture.** Le modèle tourne dans un processus séparé, à priorité basse (ai\_worker.py), avec son propre environnement Python (/opt/rtsp-web/venv-ai : PyTorch version processeur et bibliothèque megadetector). L'application principale reste sur les paquets Debian et fonctionne comme en version 5 sans ce module (install.sh --sans-ia).

**Généralisation.**

- Marquage par espèce : liste de départ des oiseaux et mammifères des jardins, complétée depuis l'interface ; touches 1 à 6 pour les espèces les plus marquées, X pour fausse alerte, 0 pour non marqué. Les marquages « souris » et « autre animal » sont repris.
- Période étudiée (activity.period) : day par défaut (passages regroupés par jour, situés par rapport au lever et au coucher du soleil), night pour les animaux nocturnes.
- Exports : espèce, auteur du marquage et verdict du détecteur par passage ; feuille Jours (ou Nuits) avec le nombre de passages par espèce ; filtre par espèce.
- Seuils de départ adaptés aux oiseaux : taille minimale 2 %, persistance 2, délai 20 s.

## Version 6.1 (livrée) : modifications de l'interface

- Thème sombre systématique.
- Page Réglages répartie en sous-onglets, un par catégorie (seuils, tri automatique, stockage, etc.).
- Sous-onglet « Mode d'emploi » rappelant le fonctionnement de chaque réglage.

## Version 6.2 (livrée) : identification des espèces par BioCLIP 2

L'espèce de chaque animal vu par MegaDetector est proposée par [BioCLIP 2](https://huggingface.co/imageomics/bioclip-2) (Imageomics, licence MIT).

**SpeciesNet écarté.** Prévu au départ, [SpeciesNet](https://github.com/google/cameratrapai) a été essayé le 1er décembre 2026 sur 7 photos réelles du piège : il ne donne jamais l'espèce, seulement « oiseau » ou « mammifère », et classe au hasard les animaux partiellement hors champ. Il est entraîné sur des pièges classiques placés à 1 ou 2 m ; nos images sont des gros plans du sol, en couleurs faussées par la caméra NoIR. Trois de nos espèces courantes (mésanges charbonnière et bleue, accenteur mouchet) manquent même à ses étiquettes.

**BioCLIP 2 en liste fermée.** BioCLIP 2 compare l'animal à une liste de candidats : les espèces de la liste qui ont un nom latin, plus 42 espèces de référence courantes en France. Sur les 7 photos, la bonne espèce arrive en tête 6 fois ; le chat vu de près de nuit est pris pour une belette.

- Une espèce de la liste à 0,85 ou plus marque le passage (« auto ») ; sinon, les trois meilleures propositions s'affichent dans la visionneuse. Une espèce de référence n'est jamais marquée automatiquement ; choisie, elle s'ajoute à la liste.
- Le marquage de l'utilisateur prime toujours. Filtre « À vérifier » et bouton « Confirmer » (touche C) dans la page Passages.
- Nom latin et nom anglais dans la table des espèces : le texte « nom latin (nom anglais) » donne des réponses nettement plus sûres que le latin seul. Le nom anglais ne s'affiche jamais ; l'interface montre « nom français — nom latin ».
- Exports : nom latin, espèce proposée et confiance.

**Mémoire.** Le serveur est une VM de 2,5 Go de mémoire vive. MegaDetector et BioCLIP 2 réunis occupent environ 2,6 Go : la mémoire d'échange (swap) prend le relais. Mesuré : mêmes réponses, environ 7 s par animal au lieu de 0,8 s. Pour limiter la charge, le modèle publié est découpé à l'installation en une partie image (toujours chargée, lue en place sur le disque) et une partie texte (chargée quelques secondes quand la liste change) ; les noms des espèces sont calculés avec 8 phrases au lieu de 80 (mêmes réponses, 10 fois plus rapide) et gardés en cache.

**Validée sur le serveur** le 4 décembre 2026 (avec au moins 2,5 Go de swap). Le seuil de 0,85 sera à revoir après quelques semaines, à l'aide des colonnes « Espèce » et « Espèce proposée » des exports.

## Version 6.3 (livrée) : application pour téléphone (PWA)

Consulter les passages et les marquer depuis le téléphone, sans exposer le serveur à Internet : l'accès passe par Tailscale, déjà installé sur le serveur.

**PWA plutôt qu'application native.** L'API (liste des passages, vignettes, photos, extraits, marquage) et l'interface adaptée au téléphone existaient déjà. Une application web installable ne demande ni magasin d'applications, ni compilation, ni nouveau langage, et se met à jour avec le serveur. Elle reste dans le dépôt mouse-watch ; une application native éventuelle aurait son propre dépôt, avec l'API documentée ici.

- Manifeste (`/manifest.webmanifest`, nom tiré de `server.title`), icônes (empreinte de patte), plein écran, ouverture sur la page Passages.
- Service worker (`/sw.js`, servi à la racine) : seule la page « Serveur injoignable » est gardée en cache ; passages, photos et marquages viennent toujours du serveur. Il n'existe qu'en HTTPS.
- HTTPS par `tailscale serve --bg 8080` (certificat valide, accès limité au tailnet). Aucune nouvelle clé de configuration.

**Validée** le 4 décembre 2026 sur Android via Tailscale : installation, consultation, marquage, page hors connexion.

**Limite connue.** Le direct ne fonctionne pas par `tailscale serve` : la page en HTTPS appelle les ports WebRTC (8889) et HLS (8888) de MediaMTX, qui ne sont pas relayés en HTTPS, et WebRTC devrait annoncer l'adresse Tailscale (`webrtcAdditionalHosts`). À traiter plus tard si le direct sur le téléphone devient utile.

## Version 6.4 (livrée) : présences prolongées

**Constat** (5 décembre 2026). Une souris restée quasiment immobile plusieurs minutes devant la caméra a donné plusieurs fichiers, et le dernier s'arrêtait avant son départ. Cause : un passage était clos d'office à 60 secondes (`MAX_EVENT`), et le passage suivant, commencé à l'image d'après, tombait sous le délai entre deux passages (20 s) et était ignoré. Une minute sur deux était perdue. La segmentation d'une minute de MediaMTX n'y était pour rien.

- Le passage qui suit une coupure est une « suite » (colonne `continues` : identifiant du premier passage) : pas de délai, photo, extrait et analyse propres.
- Durée maximale d'un passage réglable par caméra (`max_event`, 30 à 600 s, 60 par défaut), dans les seuils.
- Décor figé pendant toute la présence (l'ancien plafond de 60 s, `FREEZE_MAX`, aurait fondu un animal immobile dans le décor avec des passages plus longs). Garde-fou : réapprentissage après 30 minutes de présence ininterrompue (`CHAIN_MAX`).
- Marquage étendu aux morceaux d'une même présence ; une présence compte pour un passage dans les tableaux par jour ou par nuit ; colonne `suite_de` dans l'export.

**Essais** : scénario simulé (rectangle quasi immobile 150 s, durée maximale 30 s) : l'ancienne version enregistre 0–60 s et 120–150 s, la nouvelle cinq morceaux contigus reliés au premier. Garde-fou, migration d'une base 6.3, API, export et pages vérifiés localement.

**Validée** le 6 décembre 2026 sur le serveur, avec une vraie caméra.

## Version 6.5 (livrée) : visionneuse réorganisée

**Visionneuse regroupée (faite).** Les commandes de la fenêtre d'un passage étaient réparties sur quatre barres sans ordre : navigation et fermeture séparées, marquage coupé en deux, « Supprimer » collé aux téléchargements. Elles sont désormais rangées par rôle : en-tête (passage, rang, navigation, fermeture), affichage posé sur l'image, marquage en trois lignes (Proposé, Espèce, Sinon), puis Fichiers avec un seul menu « Télécharger » et la suppression à l'écart. Maquettes comparées : proposition A retenue (image en pleine largeur) contre un panneau latéral.

**Photo haute définition (essayée et écartée).** L'idée : une photo pleine définition (3280 × 2464) à chaque passage, au lieu d'une image du flux vidéo (1920 × 1080, compressée en H.264). `rpicam-still` ne peut pas servir tel quel : MediaMTX occupe la caméra du Pi, et couper le flux ferait perdre la vidéo au moment du passage. Solution étudiée : Picamera2 sur le Pi, qui produit à la fois la vidéo réduite (4:3) et l'image pleine définition gardée en mémoire.

Essai du 6 décembre 2026 sur le Pi 3 (Debian 13, 64 bits, libcamera 0.8) : faisable, 12,9 images par seconde avec la vidéo 1640 × 1232 encodée en parallèle, 0,19 s par JPEG, charge 0,8, 416 Mo de mémoire libre. Mais, sur une photo de nuit sous infrarouge, la pleine définition n'apporte presque rien : ramenée en 1920 × 1080, l'image est quasi identique. La netteté y est limitée par la lumière, le temps de pose et le lissage du bruit, non par le nombre de pixels. Le gain ne justifiait pas la perte de fluidité (30 → 12,5 images par seconde) ni un service de plus à maintenir sur le Pi. Écartée le 6 décembre 2026.

Constat annexe : de nuit, la caméra NoIR donne des images magenta (canal vert presque nul) ; en luminance seule, elles sont parfaitement lisibles. Piste possible : photos de nuit en noir et blanc (saturation à 0 sur le Pi, ou conversion sur le serveur).

## Version 6.6 (livrée) — Fiabilité de la collecte

Journal de surveillance par caméra, interruptions, couverture des relevés,
historique des sites et fuseaux, météo par site avec rattrapage des lacunes.
Les données antérieures sont rattachées au premier site par hypothèse.

**Validation sur le serveur Debian le 19 décembre 2026.** Après la migration,
SQLite a confirmé l’intégrité de la base. Le journal distingue la reconnexion,
l’apprentissage du décor et la reprise de la surveillance. L’export ODS conserve
les relevés météo et les passages dont le média a été supprimé. Les décomptes
journaliers concordent avec les passages après regroupement des suites.
La journée de migration est marquée partielle et son taux reste vide.

**Suivi du 26 décembre.** Le journal de surveillance couvre les six journées
complètes du 20 au 25 décembre. Copie quotidienne vérifiée le 1er janvier
2027 (voir le bilan de la 6.9).

## Version 6.7 (livrée) — Activité horaire

Le moteur calcule les durées réelles de jour, des deux crépuscules, de nuit
profonde et avec lune levée. L’export Heures détaille les espèces, quatre
groupes exclusifs, la météo et les taux pour 100 heures par caméra.

**Essais locaux.** Vérification des transitions, des changements d’heure, des
corrections de marquage, des suites à cheval sur minuit et des exports ODS et
CSV. Relecture des 234 segments exportés le 19 décembre en 6.6, avec concordance
des 233 présences sur les 31 journées.

**Retour du 19 décembre.** Le premier export 6.7 a révélé des suites écartées
réapparues dans Passages et un taux calculé à partir d’une observation du
21 novembre antérieure au début de la surveillance enregistrée. Les tests de
régression couvrent le filtrage par segment et la vérification des horaires
pour chaque taux.

**Validation sur le serveur Debian le 19 décembre 2026.** Après correction,
l’export ODS contient 234 segments pour 233 présences. Les 95 suites écartées
ne figurent plus dans Passages. Le passage du 21 novembre reste compté et
les deux taux journaliers sont vides. Les décomptes et les durées des 947
lignes horaires concordent avec les synthèses des 31 journées exportées.

**Suivi du 26 décembre.** La première journée complète du journal a été
vérifiée. Copie de `heures.csv` contrôlée le 1er janvier 2027 (voir la 6.9).

## Version 6.8 (livrée) — Journées solaires et nuits

Deux nouvelles synthèses par caméra dans les exports ODS et CSV. Journées
solaires détaille le début et la fin du jour. Nuits rattache chaque nuit au
coucher et distingue les crépuscules, la nuit profonde et les temps avec ou
sans lune levée. Les conditions météo sont pondérées sur la période retenue
et sur les seuls intervalles surveillés.

**Essais locaux.** Limites de l’export, changements d’heure et de site,
passages autour de minuit, corrections, pluie et interruptions. Relecture
des six feuilles dans LibreOffice. Les 234 segments de l’export 6.7 rejoués
avec les coordonnées d’exemple donnent 233 présences au total.

**Validation sur le serveur Debian le 26 décembre 2026.** Les six feuilles
de l’export ODS recensent 264 segments pour 263 présences indépendantes,
dont 199 de jour et 64 de nuit. Les décomptes et les durées des 47 journées
solaires et des 47 nuits concordent avec les 1 119 lignes de la feuille Heures.
Les taux et les périodes partielles aux bornes de l’export ont été vérifiés.

**Suivi du 1er janvier 2027.** Copie automatique de `journees_solaires.csv`
et `nuits_solaires.csv` vérifiée sur le NAS (voir la 6.9).

## Version 6.9 (livrée) — Validation croisée des exports et performances

**Essais locaux du 26 décembre 2026.** Sur 90 jours simulés et deux caméras,
les 4 320 présences et les secondes surveillées concordent entre les synthèses
horaires, civiles et solaires. Les tests vérifient les taux après correction
d’une souris en rougegorge sur A et un arrêt de 15 minutes sur B. Un export
filtré sur deux jours compare les cellules de l’ODS aux CSV, au ZIP et aux
données préparées pour le NAS.

**Mesures reproductibles.** Depuis la racine du dépôt, avec les dépendances
de l’application, lancer chaque format dans un processus distinct.

```sh
PYTHONPATH=. python3 tests/mesure_exports.py zip --jours 90
PYTHONPATH=. python3 tests/mesure_exports.py ods --jours 90
```

Le scénario de mesure utilise deux caméras en continu, une présence par heure
et par caméra et une météo complète. Le temps exclut la préparation de la base
temporaire. Le pic mémoire inclut tout le processus. Sur la machine de test,
le pic passe d’environ 86 à 76 Mio pour le ZIP et de 82 à 77 Mio pour l’ODS.
La génération prend environ 0,8 s et 1,1 s respectivement. Les contenus
décompressés restent identiques à ceux de la 6.8 en modes jour et nuit.

**Validation sur le serveur Debian le 26 décembre 2026.** L’export ODS de
14 h 32 contient 268 segments pour 267 présences, dont 203 de jour et 64
de nuit. Les décomptes des 1 119 lignes horaires, des 38 journées civiles,
des 47 journées solaires et des 47 nuits concordent. Les durées surveillées
cumulées des synthèses horaires et solaires diffèrent de 6 microsecondes.
Les 4 303 taux horaires et solaires renseignés ont été recalculés sans écart
à la précision affichée.

**Contrôle du NAS le 1er janvier 2027.** À 7 h 00 min 08 s, les cinq CSV
du mode jour et `LISEZMOI.txt` ont été mis à jour dans `statistiques/`.
L’ancien `nuits.csv` du 1er décembre correspond au mode nuit. Les nuits
solaires sont bien à jour dans `nuits_solaires.csv`.

Comparaison de l’ODS et du ZIP du 26 décembre avec la copie du NAS sur
les dates révolues jusqu’au 25 décembre inclus, en excluant la nuit du
25 au 26. Les 81 961 cellules de données concordent sur 247 segments,
1 104 lignes horaires, 37 jours civils, 46 journées solaires et 46 nuits.
La notice du NAS est identique à celle du ZIP.

Sur la copie complète du NAS, les 313 segments correspondent à 303 présences,
dont 221 de jour et 82 de nuit. Les décomptes concordent pour chaque heure,
jour civil et cycle solaire. Les durées cumulées des synthèses horaires et
solaires diffèrent de 4 microsecondes. Les 5 140 taux horaires et solaires
renseignés concordent à la précision affichée.

Pour retrouver ces présences dans `passages.csv`, compter les identifiants
distincts en prenant `suite_de` si renseigné, sinon `id`. Le 31 décembre,
quatre suites renvoient à un premier segment de 1 h 42 min 37 s absent du
détail. Cette présence est bien comptée une seule fois dans les synthèses.

## Version 6.10 (intégrée à la 7.0) — Vidéos des fausses alertes

Après confirmation manuelle, les vidéos des segments marqués sont supprimées
dès que possible. En mode `hide`, le délai est de sept jours à partir du
classement automatique. Une correction avant l'échéance annule la suppression.
Les photos et les fiches sont conservées. Les classements antérieurs à la
migration et l'analyse des anciens passages ne déclenchent aucun effacement.

**Essais locaux du 1er janvier 2027.** Les 41 tests passent, dont six sur la
conservation des extraits. Deux dossiers temporaires simulent le serveur et
le NAS. Les essais couvrent la migration, les corrections, les segments liés,
les échecs d'écriture et la reprise après interruption. Dans Chromium, la
visionneuse et la sélection groupée ont été vérifiées sur données fictives
à 390 et 1 366 pixels de large.

**Validation à prévoir sur le serveur Debian.** Contrôler sur des passages
de test la conservation des photos et fiches, la disparition des MP4 sur le
NAS et le maintien de la vidéo après correction d'une fausse alerte automatique.

## Version 7.0 (livrée) — Tableau de bord Statistiques

La page présente par défaut les 30 derniers jours ou nuits civiles. Les
filtres de dates, caméra et espèce sont communs avec les téléchargements
ODS et CSV. Elle regroupe les présences par marquage, compare les caméras
et détaille les premières et dernières observations par jour ou nuit.
Le taux global est calculé avant arrondi sur les secondes cumulées.

**Essais locaux.** Deux caméras sur sept jours simulés donnent 336 présences
pour 336 heures de surveillance. Contrôles des corrections, des segments,
des données absentes ou partielles et du rattachement à la nuit précédente.

## Version 7.0.1 (en développement) — Téléchargements

La page Statistiques regroupe les exports ODS et CSV. La page Passages
reste dédiée à la consultation, au marquage et au téléchargement des médias.

## Version 7.1 (validée) — Graphique d’activité

Les barres présentent les présences ou le taux pour 100 heures par jour
ou nuit civile. La courbe utilise les sept dernières périodes consécutives
terminées dans la sélection, avec un taux calculable pour chacune.
Le taux glissant est pondéré par le temps surveillé. Les filtres de la page
s’appliquent aux deux séries. Le graphique SVG est tracé localement.

**Essais locaux.** Contrôle sur deux caméras, durées inégales, absence de
surveillance, correction d’espèce et nuit de 23 heures. Vérification du
graphique dans Chromium sur données simulées en largeur téléphone et ordinateur.

## Version 7.2 (validée) — Actogramme

Un point par présence en heure locale, une ligne par jour ou nuit civile
et par site. Les courbes solaires reprennent les horaires des exports.
Les filtres de dates, caméra et espèce du tableau de bord s’appliquent
à l’actogramme. Les points superposés restent consultables un par un.

**Essais locaux.** Vérification des filtres, des segments liés et des
corrections, des dates sans surveillance, des sites sans coordonnées et
des heures répétées en automne. Dans Chromium, contrôle de 45 dates
simulées, de la pagination et des axes à minuit et midi.

## Version 7.3 (validée) — Premiers et derniers passages

Le tableau affiche les écarts au lever et au coucher du soleil, inversés
pour les nuits civiles. Deux graphiques donnent les écarts médians et les
décomptes de jour, au crépuscule et de nuit. Les filtres de la page
s’appliquent aux calculs. Les périodes incomplètes et les présences hors
surveillance sont signalées dans le détail et écartées de la synthèse.

**Essais locaux.** Contrôle des écarts avant et après le repère solaire,
des crépuscules, des médianes sur deux caméras, des périodes tronquées et
du passage à l’heure d’hiver. Affichage vérifié dans Chromium sur 45 dates
simulées, en mode nuit sur téléphone et en mode jour sur ordinateur.

## Version 7.4 (validée) — Météo et lune

Six tableaux comparent les taux pour 100 heures par condition. La météo
est regroupée par heure. La présence de la lune et sa fraction éclairée
sont comparées uniquement entre le coucher et le lever du soleil.
Les relevés absents sont traités séparément pour chaque facteur.

**Essais locaux.** Deux caméras, durées inégales, journal partiel,
mesures absentes, horaires des cumuls de pluie, changement de visibilité
de la lune et présence aux bornes des intervalles. Contrôle du rendu
dans Chromium sur 45 dates simulées.

## Version 7.5 (en développement) — Événements indépendants

Le délai saisi dans Statistiques est désactivé par défaut. Chaque retour
de la même espèce sur une caméra et un site donnés relance le délai.
Le calcul se fait sur les présences de la sélection après prise en compte
des suites et des corrections. Les synthèses retiennent le début du groupe.
Les passages d’origine et la copie quotidienne sur le NAS restent intacts.

**Essais locaux.** Vérification du seuil exact, du passage à minuit, des
changements de site, des corrections, des caméras distinctes et des
exports ODS et CSV. Contrôle dans Chromium sur téléphone et ordinateur.

**Précautions d'interprétation.** Un passage mesure une activité, pas un nombre d'animaux : le même animal peut passer plusieurs fois, et l'entrée ne se distingue pas de la sortie. Quelques semaines ne suffisent pas à dégager une tendance. Les facteurs sont aussi liés entre eux (à l'automne, les nuits s'allongent pendant que la température baisse) : une corrélation ne désigne pas une cause.

## Évolutions envisagées plus tard

Ces idées ne sont pas planifiées ; l'architecture actuelle permet de les ajouter sans la refaire.

**Réglages du site.** Afficher la chronologie des sites dans la carte « Données d’activité ».

**Commande de l'éclairage infrarouge.** Le Raspberry Pi allume et éteint le projecteur par un petit relais ou un transistor sur une broche GPIO, selon l'heure du coucher et du lever du soleil. L'application sait alors exactement quand la lumière change et suspend la détection quelques secondes, ce qui évite les fausses alertes des cellules crépusculaires qui clignotent au seuil.

**Plage horaire automatique.**&#32;

Le sélecteur passe seul en enregistrement du coucher au lever du soleil, heures calculées pour la position du terrain, puis revient à la position précédente. Les souris étant surtout actives la nuit, cela évite d'y penser chaque soir.

**Notifications.** À chaque passage, un message avec la photo est envoyé sur le téléphone, par exemple via ntfy (service open source, auto-hébergeable sur le serveur) ou par e-mail. Un réglage limiterait le nombre de messages par nuit.

**Plusieurs caméras.** Déjà prévu : une entrée de plus dans `config.yaml`. La détection et les réglages (zone, seuils) seront propres à chaque caméra.

**Capture côté serveur.** Aujourd'hui, la capture se fait dans le navigateur. Un bouton pourrait aussi demander au serveur une photo en pleine résolution, rangée directement sur le NAS avec les passages.

**Comptes et accès à distance.** Authentification dans l'interface, puis accès hors du réseau local par un reverse proxy (Caddy ou nginx) en HTTPS, ou plus simplement par un VPN comme WireGuard. La version 6.3 passe par Tailscale ; restent le direct à travers Tailscale et, si besoin, une application native (dépôt séparé) avec un contrat d'API versionné.

**Caméras motorisées (PTZ).** Pilotage orientation et zoom depuis l'interface par le protocole ONVIF, pour d'éventuelles caméras du commerce.

**Caméras en H.265.** Les navigateurs le lisent mal en WebRTC. MediaMTX peut lancer FFmpeg pour réencoder ces flux en H.264, au prix d'environ un cœur de processeur par flux 1080p.

## Prérequis matériels et réglages

La qualité de la détection dépend autant de l'installation que du logiciel ; ces points sont à traiter avant la version 3.

- [ ] **Mise au point de la caméra.** La Camera Module 2 NoIR est réglée en usine pour les distances supérieures à un mètre environ : à 20 cm, l'image est floue. Tourner l'objectif dans le sens inverse des aiguilles d'une montre, avec la clé fournie ou une pince fine, en vérifiant la netteté dans l'interface (zoom au maximum sur l'entrée).
- [ ] **Éclairage infrarouge.** Un petit projecteur à 850 nm, grand angle et sans point chaud (par exemple Tendelux AI4), décalé de quelques dizaines de centimètres de la caméra pour limiter les reflets des insectes. À cette distance, l'éloigner ou l'orienter de biais s'il surexpose l'image.
- [ ] **Temps de pose nocturne.** Limiter le temps de pose dans la configuration MediaMTX du Raspberry Pi pour éviter le flou de mouvement. Compromis à ajuster sur place : image plus sombre, mais nette.
- [ ] **Fixation.** Caméra et éclairage solidement fixés : la moindre vibration due au vent fait bouger toute l'image.
- [ ] **Montage du NAS.** Installer autofs et monter le partage, puis communiquer son chemin. L'utilisateur `rtsp-web` doit pouvoir y écrire : options `uid=` et `gid=` pour un partage SMB, ou droits du dossier côté NAS pour du NFS.

## Vue d'ensemble

| Évolution | Étape | Complexité | Dépend de |
| --- | --- | --- | --- |
| Détection de mouvement et photo, avec sélecteur dans l'interface | Version 3 (livrée) | Moyenne | Mise au point, éclairage, montage du NAS |
| Module d'enregistrement vidéo (2 s avant et après) | Version 4 (livrée) | Moyenne | MediaMTX (enregistrement et relecture), version 3 |
| Actions groupées sur les passages (téléchargement ZIP, suppression) | Version 4.1 (livrée) | Faible | Version 4 |
| Collecte des données d'activité : observation, marquage, astronomie, météo, export ODS et CSV | Versions 5 à 5.2 (livrées) | Moyenne | Coordonnées du terrain, accès Internet du serveur (météo) |
| Faune sauvage : marquage par espèce, période jour ou nuit, tri automatique par MegaDetector | Version 6 (livrée) | Moyenne | Versions 5.2, processeur 64 bits et 2,5 Go de mémoire libre |
| Interface : thème sombre, Réglages en onglets, mode d'emploi | Version 6.1 (livrée) | Faible | Version 6 |
| Identification des espèces par BioCLIP 2 | Version 6.2 (livrée) | Moyenne | Version 6, environ 5 Go de mémoire vive et d'échange réunies |
| Application pour téléphone (PWA) via Tailscale | Version 6.3 (livrée) | Faible | Version 6.2, Tailscale avec HTTPS |
| Présences prolongées filmées sans interruption | Version 6.4 (livrée) | Faible | Version 4 |
| Visionneuse et commandes de marquage | Version 6.5 (livrée) | Faible | Version 6.4 |
| Journal de surveillance, synthèses horaires et solaires, exports | Versions 6.6 à 6.9 (livrées) | Moyenne | Version 6.5 |
| Conservation des vidéos de fausses alertes | Version 6.10 (intégrée à la 7.0) | Faible | Version 6.9 |
| Événements indépendants | Version 7.5 (en développement) | Moyenne | Version 7.4 |
| Météo et lune | Version 7.4 (validée) | Moyenne | Version 7.3 |
| Premiers et derniers passages et phases solaires | Version 7.3 (validée) | Moyenne | Version 7.2 |
| Actogramme et courbes solaires | Version 7.2 (validée) | Moyenne | Version 7.1 |
| Graphique d’activité et tendance sur sept périodes | Version 7.1 (validée) | Moyenne | Version 7.0 |
| Tableau de bord Statistiques | Version 7.0 (livrée) | Moyenne | Versions 5 et 6, quelques semaines de données |
| Historique daté des sites (déplacement de la caméra) | Plus tard | Moyenne | Version 5.2 |
| Commande de l'éclairage par le Pi | Plus tard | Faible | Relais ou transistor sur le Pi |
| Plage horaire automatique | Plus tard | Faible | Version 3 (sélecteur) |
| Notifications | Plus tard | Faible | Version 3 |
| Plusieurs caméras | Plus tard | Faible | Déjà prévu dans l'architecture |
| Capture côté serveur | Plus tard | Faible | Version 3 (accès au NAS) |
| Comptes et accès à distance | Plus tard | Moyenne | Reverse proxy ou VPN |
| Caméras motorisées (PTZ) | Plus tard | Élevée | Caméra compatible ONVIF |
| Caméras en H.265 | Plus tard | Faible | FFmpeg sur le serveur |
