# mouse-watch

*[English version](README.md)*

Piège photographique pour la faune sauvage, sous Debian : interface web de
visionnage de caméras pour le réseau local, détection de mouvement, photo
et extrait vidéo de chaque passage, tri automatique des fausses alertes par
MegaDetector, identification automatique des espèces par BioCLIP 2,
marquage par espèce et données d'activité exportables (horaires, soleil,
lune, météo).

> Le dépôt s'appelle mouse-watch ; l'application s'installe sous son nom
> technique, rtsp-web (service, dossiers et configuration).

```
Raspberry Pi + caméra          Serveur Debian                                  Navigateurs
(MediaMTX)          ──RTSP──►  MediaMTX (relais) ──WebRTC / HLS──────────────► Direct, Passages,
                               rtsp-web : détection (OpenCV), interface :8080   Réglages
                                   │      └─ tri et espèces (MegaDetector, BioCLIP 2, facultatif)
                                   └── photos et extraits vidéo ──► disque local ──► NAS (autofs)
```

## Fonctions

- **Direct** : mosaïque des caméras en quasi temps réel (WebRTC, repli HLS),
  zoom numérique, capture d'image, plein écran, et sélecteur de détection
  sur chaque vignette : *Arrêtée*, *Observation* ou *Enregistrement*.
- **Passages** : photos et extraits vidéo classés par jour (ou par nuit),
  lecture, téléchargement, suppression, marquage par espèce (liste
  modifiable) ou comme fausse alerte, cadre de l'animal vu par le détecteur,
  et export des données d'activité pour LibreOffice ou en CSV.
  Le bouton **Sélectionner** permet de cocher plusieurs passages (une journée
  entière, ou une plage avec Maj + clic) pour les marquer, les télécharger
  en une archive ZIP ou les supprimer d'un coup, jusqu'à 500 à la fois.
- **Réglages** (par caméra), en onglets : zones de détection tracées à main levée sur
  l'image en direct, zones d'exclusion, seuils, affichage du mouvement
  détecté, journal des dernières détections (retenues ou écartées, et
  pourquoi, avec le verdict du détecteur), extrait vidéo et ses marges avant
  et après, état du stockage et du tri automatique, liste des espèces, et
  un onglet *Mode d'emploi* qui décrit chaque réglage et ses valeurs
  possibles. L'interface est en thème sombre.
- **Tri automatique** (version 6) : chaque passage est soumis à
  [MegaDetector](https://github.com/agentmorris/MegaDetector), qui dit s'il
  voit un animal, une personne ou un véhicule. Les passages où il ne voit
  rien (ombre, feuille, lumière) sont classés « fausse alerte » et masqués ;
  la photo retenue devient l'image où l'animal est le mieux vu.
- **Identification des espèces** (version 6.2) : quand MegaDetector voit un
  animal, [BioCLIP 2](https://huggingface.co/imageomics/bioclip-2) propose
  son espèce parmi celles de votre liste et une quarantaine d'espèces
  courantes en France. Au-dessus d'un seuil de confiance, le passage est
  marqué automatiquement (« auto ») ; sinon, les propositions s'affichent
  dans la visionneuse, à un clic.
- **Application pour téléphone** (version 6.3) : en HTTPS, par exemple via
  Tailscale, l'interface s'installe sur l'écran d'accueil d'un téléphone
  comme une application (PWA), qui s'ouvre en plein écran sur la page
  Passages.

## Installation ou mise à jour (Debian 12 ou 13)

```bash
curl -L -o mouse-watch-7.5.0.tar.gz https://github.com/Matlecyclotron/mouse-watch/archive/refs/tags/v7.5.0.tar.gz
tar xzf mouse-watch-7.5.0.tar.gz && cd mouse-watch-7.5.0
sudo ./install.sh            # ou : sudo ./install.sh --sans-ia
sudo nano /etc/rtsp-web/config.yaml
sudo systemctl restart rtsp-web
```

Le téléchargement direct suppose un dépôt public. Pour un dépôt privé,
passez par Git sur le serveur, après `gh auth login` :

```bash
git clone https://github.com/Matlecyclotron/mouse-watch.git
cd mouse-watch && git checkout v7.5.0
```

Ouvrez ensuite `http://<adresse-du-serveur>:8080/`.

Le script installe MediaMTX (version figée), Flask, Waitress et OpenCV
depuis les dépôts Debian, crée deux utilisateurs système et deux services
démarrés au boot : `mediamtx` et `rtsp-web`. Il conserve un
`/etc/rtsp-web/config.yaml` existant et signale ce qui manque pour la
version 6.

Sauf avec l'option `--sans-ia`, il installe aussi le tri automatique et
l'identification des espèces : un environnement Python séparé
(`/opt/rtsp-web/venv-ai`) avec PyTorch en version processeur et les
bibliothèques `megadetector` et `open_clip_torch`, et les poids des modèles
dans `/var/lib/rtsp-web/models` (environ 3,5 Go téléchargés une seule fois,
3 Go sur le disque). Il faut un processeur 64 bits (amd64 ou arm64).
L'analyse occupe environ 2,6 Go de mémoire : avec moins de mémoire vive, la
mémoire d'échange (swap) prend le relais, avec les mêmes résultats mais plus
lentement (environ 7 s au lieu de 1 s par animal). Le script prévient si
mémoire vive et swap réunies font moins de 5 Go.

**Depuis la version 6.1** : relancez `sudo ./install.sh`. Il télécharge
BioCLIP 2 (1,7 Go, vérifié) et le prépare une fois pour toutes. Les espèces
de la liste de départ reçoivent leur nom latin, ainsi que celles que vous
avez ajoutées si leur nom français est connu ; donnez le leur aux autres
dans l'onglet Espèces. Le bouton « Analyser les passages anciens » propose
aussi l'espèce des passages déjà triés « animal ». Sur un serveur qui a peu
de mémoire vive, ajoutez d'abord de la swap (au moins 2,5 Go pour 2,5 Go de
mémoire vive).

**Depuis la version 5** : relancez `sudo ./install.sh`. Les marquages
« souris » et « autre animal » sont repris dans la liste des espèces. Les
passages sont désormais regroupés **par jour** ; pour des animaux
nocturnes, ajoutez à `config.yaml` la section `activity` avec
`period: night`. Le tri automatique est actif dès qu'il est installé ; la
section `ai` de `config.yaml` permet de le régler ou de le désactiver.

**Depuis la version 4** : relancez `sudo ./install.sh`, puis ajoutez à
`/etc/rtsp-web/config.yaml` la section `site` (latitude et longitude) pour
obtenir les données de soleil, de lune et de météo. Vos passages existants
sont repris ; les durées d'observation ne sont connues qu'à partir de la
version 5.

**Depuis la version 3** : relancez `sudo ./install.sh`. Rien d'autre n'est
obligatoire : l'extrait vidéo est activé par défaut, avec un tampon de
30 minutes. La section `video` de `config.yaml` permet de changer cette durée.

**Depuis la version 2** : relancez `sudo ./install.sh`, puis ajoutez à
`/etc/rtsp-web/config.yaml` la section `storage`, `detection: true` sur la
caméra concernée et, si besoin, `rtsp_port` dans la section `mediamtx`
(modèle : `config.yaml` de l'archive).

## Configuration

Deux niveaux de réglages :

- **`/etc/rtsp-web/config.yaml`**, édité à la main : caméras, ports, dossier
  du NAS, durée de conservation, valeurs de départ des seuils. Redémarrer le
  service après modification.
- **L'interface (Réglages)** : position du sélecteur, zones, seuils, extrait
  vidéo et marges. Pris en
  compte immédiatement et conservés dans `/var/lib/rtsp-web/settings.json`
  (fichier géré par l'application).

Extrait :

```yaml
storage:
  nas_dir: /mnt/nas/cameras              # vide : stockage local seul
  local_dir: /var/lib/rtsp-web/pending   # tampon si le NAS ne répond pas
  keep_days: 0                           # 0 = pas de limite générale de conservation

video:
  buffer_minutes: 30                     # tampon de l'enregistrement continu

site:
  # name: "Jardin"
  # timezone: "Europe/Paris"
  latitude: 47.50                        # au centième de degré : inutile d'être plus précis
  longitude: -2.00

weather:
  enabled: true                          # météo horaire depuis Open-Meteo
  model: best_match                      # ou meteofrance_seamless, ecmwf_ifs025…

activity:
  period: day                            # day (oiseaux) ou night (animaux nocturnes)

ai:
  enabled: true                          # tri automatique par MegaDetector
  model: /var/lib/rtsp-web/models/md_v1000.0.0-redwood.pt
  on_empty: hide                         # rien vu : fausse alerte masquée
  species:
    enabled: true                        # identification des espèces par BioCLIP 2
    threshold: 0.85                      # confiance du marquage automatique

cameras:
  - id: jardin
    name: "Jardin"
    url: "rtsp://192.168.1.30:8554/cam"
    detection: true
```

## Stockage sur le NAS

Les photos sont rangées par caméra puis par date :
`/mnt/nas/cameras/jardin/2026-11-12/09-14-37.jpg`, accompagnées d'une
fiche `.json` (heure, durée, taille de l'objet, verdict du détecteur).

Chaque photo est d'abord écrite sur le serveur, puis copiée sur le NAS dès
qu'il répond. Un NAS éteint ou injoignable ne bloque ni la détection ni
l'interface ; l'en-tête de l'interface indique son état et le nombre de
photos en attente.

Exemple de montage autofs d'un partage SMB (paquets `autofs` et `cifs-utils`) :

```bash
# /etc/auto.master.d/nas.autofs
/mnt/nas  /etc/auto.nas  --timeout=300

# /etc/auto.nas
cameras  -fstype=cifs,rw,uid=rtsp-web,gid=rtsp-web,file_mode=0664,dir_mode=0775,credentials=/etc/nas-credentials  ://192.168.1.10/cameras

# /etc/nas-credentials (chmod 600)
username=...
password=...
```

Pour un partage NFS (paquet `nfs-common`) :
`cameras  -fstype=nfs4,rw  192.168.1.10:/volume1/cameras`, en donnant au
dossier côté NAS les droits d'écriture pour l'utilisateur `rtsp-web` (même
identifiant numérique que sur le serveur, ou dossier ouvert en écriture).

Évitez l'option `--ghost` d'autofs : elle fait apparaître le dossier même
quand le partage n'est pas monté.

## Extraits vidéo

Chaque passage enregistré produit, en plus de la photo, un extrait MP4
couvrant 2 secondes avant le début du passage et 2 secondes après sa fin
(marges réglables de 0 à 10 secondes dans **Réglages**). L'extrait porte le
nom de la photo (`02-14-37.mp4`) et la suit sur le NAS.

Pour remonter avant le déclenchement, MediaMTX enregistre le flux en
continu dans `/var/lib/mediamtx/recordings` et efface ce qui dépasse la
durée du tampon (30 minutes par défaut). Cet enregistrement ne tourne que
pour les caméras en position **Enregistrement** avec l'extrait vidéo coché.
L'extrait est découpé sans réencodage, quelques secondes après la fin du
passage ; il peut commencer un peu plus tôt que demandé, sur l'image clé
précédente.

Si l'extrait échoue, la photo est tout de même conservée, et le passage est
marqué « vidéo indisponible ».

Un passage dure au plus une minute (réglable de 30 secondes à 10 minutes :
**Durée maximale d'un passage**, dans les seuils). Un animal qui reste plus
longtemps donne plusieurs passages consécutifs, chacun avec sa photo et son
extrait : le premier, puis ses « suites », enregistrées sans tenir compte du
délai entre deux passages, si bien que toute la présence est filmée. La
galerie les signale par « suite » ; marquer l'un d'eux marque aussi les
autres, et l'ensemble ne compte que pour un passage dans les données
d'activité (colonne `suite_de` de l'export). Après 30 minutes de présence
ininterrompue, le décor est réappris, pour qu'un objet tombé dans le champ
ne soit pas enregistré indéfiniment.

## Tri automatique (MegaDetector)

La détection de mouvement réagit à tout ce qui bouge : ombres, feuilles,
insectes, variations de lumière. Chaque passage retenu est donc confié à
MegaDetector, un modèle libre (licence MIT) entraîné sur des millions
d'images de pièges photographiques. Il indique s'il voit un **animal**, une
**personne** ou un **véhicule**, avec un indice de confiance et le cadre
de l'objet. Il ne reconnaît pas l'espèce : c'est le rôle de BioCLIP 2
(section suivante).

- Trois images du passage sont analysées (la plus grande tache détectée et
  deux autres réparties sur la durée) ; un animal vu sur l'une suffit.
- **Rien vu** : le passage est marqué « fausse alerte (auto) » et masqué
  de la page Passages (filtre *Fausses alertes* pour vérifier).
- **Personne ou véhicule** : même traitement par défaut.
- **Animal** : la photo retenue devient l'image où l'animal est le mieux
  vu, et son cadre s'affiche dans la visionneuse (bouton *Cadre du
  détecteur*).
- La copie vers le NAS attend la fin de l'analyse. L'analyse tourne à
  priorité basse, dans un processus séparé : la détection de mouvement et
  l'interface ne sont pas ralenties.

Réglages, dans la section `ai` de `config.yaml` :

| Clé | Rôle | Défaut |
| --- | --- | --- |
| `enabled` | active le tri | `true` si installé |
| `model` | `md_v1000.0.0-redwood.pt` (le plus précis, 3 à 4 s par image) ou `md_v1000.0.0-cedar.pt` (environ 4 fois plus rapide) | redwood |
| `threshold` | confiance minimale, de 0 à 1 ; plus bas : moins d'animaux manqués, plus de fausses alertes gardées | 0,2 |
| `frames` | images analysées par passage (1 à 6) | 3 |
| `threads` | cœurs du processeur utilisés | 2 |
| `on_empty` | rien vu : `hide` (fausse alerte), `delete` (suppression) ou `keep` | `hide` |
| `on_person` | personne ou véhicule : `hide`, `delete` ou `keep` | `hide` |

**Vidéos des fausses alertes.** Après confirmation d'un marquage manuel,
la suppression définitive des vidéos des segments marqués démarre aussitôt.
En mode `hide`, l'IA laisse sept jours après le classement pour vérifier
la vidéo. La visionneuse indique l'échéance. Marquer une espèce ou choisir
*Non marqué* avant l'échéance annule la suppression. Les photos, vignettes
et fiches restent soumises à la durée générale `storage.keep_days`.
Cette règle s'applique aussi avec `keep_days: 0`. Si le NAS est indisponible,
le nettoyage reprend à son retour. Les alertes déjà classées avant la
mise à jour restent intactes. L'option IA `delete` supprime toujours
l'ensemble des fichiers dès l'analyse.

**Passages enregistrés avant le tri.** Le bouton *Analyser les passages
anciens*, dans la carte **Tri automatique** de la page Réglages, les soumet
un à un à MegaDetector : la photo, plus deux images de l'extrait vidéo s'il
existe. L'analyse passe après les nouveaux passages, affiche son avancement
et peut être arrêtée puis reprise. Elle ne supprime rien, même avec
`on_empty: delete`, et ne remplace pas les photos déjà copiées sur le NAS.
Comptez quelques secondes par passage (environ 12 s avec redwood, moins de
2 s avec cedar).

La carte **Tri automatique** de la page Réglages indique l'état du
détecteur, le temps moyen par passage et le bilan depuis le démarrage ; le
tableau « Dernières détections » donne le verdict de chaque passage, y
compris en position *Observation* (utile pour régler les seuils).

## Identification des espèces (BioCLIP 2)

Quand MegaDetector voit un animal, son cadre est confié à
[BioCLIP 2](https://huggingface.co/imageomics/bioclip-2) (Imageomics,
licence MIT), un modèle entraîné sur plus de 200 millions d'images du
vivant. Plutôt que de deviner parmi des milliers d'espèces, il compare
l'animal à une liste fermée de candidats :

- les espèces de votre liste qui ont un **nom latin** (onglet Espèces des
  Réglages ; la liste de départ les a, « Oiseau » et « Autre animal » sont
  des catégories générales et ne sont jamais proposées) ;
- une quarantaine d'**espèces de référence** courantes en France (pics,
  troglodyte, rougequeue, belette, fouine, campagnols…), pour qu'un animal
  absent de votre liste ne soit pas forcé vers l'espèce la plus proche de
  la liste.

La décision :

- une espèce de votre liste qui atteint le seuil (0,85 par défaut)
  **marque le passage** avec la mention « auto » ; vérifiez ces marquages
  avec le filtre « À vérifier » de la page Passages, et confirmez-les avec
  le bouton « Confirmer » (touche C) ou choisissez une autre espèce ;
- sinon, les trois meilleures propositions s'affichent dans la visionneuse,
  avec leur nom latin et leur confiance ; un clic marque le passage, et une
  espèce de référence s'ajoute du même coup à votre liste ;
- vos marquages ne sont jamais modifiés ; une espèce de référence n'est
  jamais marquée automatiquement.

Avec une caméra NoIR, les couleurs sont faussées et l'identification se
trompe parfois avec une forte confiance (un chat vu de près, de nuit, pris
pour une belette dans nos essais). Sur des photos réelles du piège, la
bonne espèce est arrivée en tête pour 6 photos sur 7 (un petit
échantillon), sans aucun marquage automatique faux.

Réglages, section `ai.species` de `config.yaml` :

| Clé | Rôle | Défaut |
| --- | --- | --- |
| `enabled` | active l'identification | `true` si installée |
| `threshold` | confiance à partir de laquelle une espèce de la liste marque le passage (0,3 à 0,99) ; plus bas : plus de marquages automatiques, plus d'erreurs à corriger | 0,85 |

Pour tenir dans peu de mémoire, le modèle publié est découpé à
l'installation en une partie image (toujours chargée, lue sur le disque au
besoin) et une partie texte (chargée quelques secondes quand la liste des
espèces change) ; les noms des espèces sont calculés une fois et gardés en
cache. Comptez environ 1 s par animal avec assez de mémoire vive, 7 s quand
la swap est sollicitée.

## Statistiques

La page **Statistiques** (`/statistiques`) s'ouvre sur les 30 derniers jours
ou nuits civiles, période en cours comprise. En mode nuit, choisissez la date
du soir pour une période de midi à midi. Filtrez par dates incluses, caméra
et espèce, puis cliquez sur **Appliquer**. Les liens ODS et CSV (ZIP)
reprennent la sélection affichée.

Les présences regroupent les extraits liés et excluent les fausses alertes.
Le tableau compare les caméras et indique les heures du premier et du dernier
passage par jour ou nuit. Le taux global utilise la somme des heures réellement
surveillées par les caméras sélectionnées. Un tiret indique un taux indisponible
si la couverture est incomplète, la durée nulle ou une présence hors surveillance.
Les relevés historiques sont approximatifs.

Le graphique **Activité** affiche le taux pour 100 heures ou le nombre
de présences par jour ou nuit. Touchez une barre ou utilisez les flèches
du clavier pour lire les valeurs. Une croix indique une donnée indisponible.
La courbe orange commence après sept périodes consécutives terminées avec
un taux calculable dans la sélection. Elle montre le nombre moyen de
présences ou le taux calculé sur les présences et les heures cumulées
de ces sept périodes. Une lacune interrompt la courbe. Le graphique
fonctionne sans connexion Internet.

L’**actogramme** place un point à l’heure locale du début de chaque présence.
Chaque ligne représente un jour de minuit à minuit ou une nuit de midi à midi.
Les traits orange et vert indiquent le lever et le coucher du soleil lorsque
les coordonnées sont disponibles. La zone claire correspond au jour.
Les filtres du tableau de bord s’appliquent aussi à ce graphique.

Touchez une ligne pour lire le point le plus proche. Les flèches haut et bas
changent de date, gauche et droite parcourent les présences de la ligne,
y compris les points superposés. Le détail indique l’espèce, la caméra et
le décalage UTC. Les boutons de dates parcourent les pages de 31 lignes.
Une ligne vide peut aussi correspondre à un arrêt de la surveillance.

**Premiers et derniers passages** compare les heures observées au lever
et au coucher du soleil. Pour une nuit civile, le premier passage est
comparé au coucher du soir et le dernier au lever du lendemain. Le détail
par caméra donne les écarts à la minute près et indique la phase solaire.

Les deux graphiques montrent l’écart médian et la répartition entre jour,
crépuscule et nuit. Chaque ligne retenue représente une période civile
par site et caméra avec au moins une présence. La période doit être terminée,
avec un journal complet, des repères solaires et toutes les présences sous
surveillance. Un arrêt enregistré peut donc limiter les observations.
Les lignes hors synthèse restent consultables. Une présence unique fournit
les deux horaires. Les filtres de la page s’appliquent à ces calculs.

**Météo et lune** compare les présences pour 100 heures selon la pluie,
la température, la couverture nuageuse, le vent et l’humidité. Les relevés
sont horaires. Un cumul de pluie positif classe l’heure entière avec pluie.
Les valeurs manquantes excluent uniquement le facteur concerné.

La comparaison lunaire couvre le coucher au lever du soleil, crépuscules
compris. Elle sépare la lune couchée et la lune levée par tranches de 25 %
de sa fraction éclairée, estimée au milieu de chaque intervalle. Il s’agit
d’une indication astronomique, sans mesure de la lumière reçue au sol.

Chaque caméra contribue ses durées réellement surveillées, même sans passage.
Les heures avec journal incomplet, historique approximatif ou présence hors
surveillance sont exclues pour la caméra concernée. Les filtres de la page
s’appliquent aux six tableaux. Vérifiez les heures disponibles avant de
comparer des taux. Une association observée ne permet pas de conclure à une cause.

**Événements indépendants.** Dans Statistiques, le champ *Délai (min)*
vaut 0 par défaut. Avec 30, deux présences de la même espèce sur la même
caméra et le même site sont regroupées si moins de 30 minutes séparent la
fin de la première du début de la suivante. Chaque retour relance le délai.
À exactement 30 minutes, un nouvel événement commence. Les passages sans
marquage, *Oiseau (espèce indéterminée)* et *Autre animal* restent distincts.

Le regroupement commence dans la sélection et peut franchir minuit.
Les graphiques, les taux et les synthèses comptent chaque groupe au début
de sa première présence. L’actogramme en indique l’effectif. L’API accepte
par exemple `/api/export.csv?table=heures&delai=30`. La notice ODS ou ZIP
rappelle le délai. Les segments de *Passages*, les médias et la copie
quotidienne sur le NAS restent inchangés. Remettez 0 puis cliquez sur
*Appliquer* pour retrouver le décompte initial.

## Données d'activité

L'application collecte ce qu'il faut pour étudier l'activité dans le temps :
nombre de passages, horaires, et leur contexte.

- **Périodes d'observation** : le serveur note quand chaque caméra
  surveillait réellement (position *Enregistrement*, analyse active). Une
  journée sans passage se distingue ainsi d'une journée sans surveillance,
  et l'activité s'exprime en passages par heure d'observation.
- **Période étudiée** : section `activity` de `config.yaml`. Avec
  `period: day` (défaut, animaux diurnes comme les oiseaux), les passages
  sont regroupés par jour, de minuit à minuit, et situés en heures après le
  lever et avant le coucher du soleil. Avec `period: night` (animaux
  nocturnes), ils sont regroupés par nuit, de midi à midi, et situés en
  heures après le coucher et avant le lever. Ces mesures sont insensibles
  au changement d'heure.
- **Espèces** : dans **Passages**, la visionneuse propose les six espèces
  les plus marquées (touches 1 à 6), la liste complète, *Fausse alerte*
  (touche X) et *Non marqué* (touche 0) ; les flèches passent au passage
  suivant. La touche C confirme un marquage automatique ; le filtre
  « À vérifier » regroupe les marquages automatiques et les passages non
  marqués qui ont des propositions. *Nouvelle espèce…* complète la liste, qui se gère aussi dans
  Réglages. La liste de départ reprend les oiseaux et mammifères courants
  des jardins. Les fausses alertes sont exclues des données. Supprimer une
  photo conserve le passage dans les comptes.
- **Soleil et lune** : calculés sur le serveur à partir des coordonnées du
  site (section `site` de `config.yaml`).
- **Météo** : température, pluie, nuages, vent et humidité, heure par heure,
  récupérés auprès d'[Open-Meteo](https://open-meteo.com) (données CC BY 4.0,
  issues de modèles météorologiques). Le serveur doit avoir accès à
  Internet ; seules les coordonnées, arrondies au centième de degré
  (environ 1 km), sont transmises.
- **Historique des réglages** : les changements de zone et de seuils sont
  datés, car ils modifient ce qui est détecté.

La carte **Données d'activité** de la page Réglages rappelle les
coordonnées du terrain, celles transmises à Open-Meteo, le modèle météo
(clé `weather.model` : `best_match`, sélection automatique, par défaut ;
`meteofrance_seamless` pour Météo-France), la maille de calcul réellement
utilisée par le modèle, et la date de la dernière mise à jour.

Dans **Statistiques**, appliquez vos filtres puis choisissez **ODS** ou **CSV (ZIP)**.

- **Tableur LibreOffice (.ods)** : un classeur à six feuilles, *Passages*
  (une ligne par passage, avec l'espèce et son nom latin, qui l'a indiquée,
  le verdict du détecteur et l'espèce proposée par l'identification avec sa
  confiance), *Heures* (une ligne par heure et par caméra),
  *Jours* ou *Nuits civiles* (une ligne par jour ou par nuit, y compris
  sans passage, avec le nombre de passages par espèce, une présence en
  plusieurs morceaux comptant pour un), *Journées solaires*, *Nuits* et *Notice*
  (signification de chaque colonne) ;
- **CSV (.zip)** : les mêmes tableaux en fichiers texte.

Chaque matin, les données complètes sont aussi copiées en CSV dans le
dossier `statistiques/` du NAS. Pour un script, une adresse directe existe :
`http://<serveur>:8080/api/export.csv?table=passages&depuis=2026-11-01`
(`table=heures`, `table=jours` ou `table=nuits` pour les synthèses, `jusqu`, `camera` et
`retenus` sont aussi acceptés : `tous`, `identifies` ou la clé d'une espèce,
par exemple `retenus=merle-noir`).

Un passage mesure une activité, pas un nombre d'animaux : le même animal
peut passer plusieurs fois, et l'entrée ne se distingue pas de la sortie.

### Vérifier les exports et comparer deux caméras

Après une correction d’espèce, refaites l’export avec les mêmes filtres sur
des dates révolues. Pour chaque caméra et site, additionnez les présences de
*Heures*, y compris les lignes à zéro. Lorsque tous les cycles sont calculables,
le total doit égaler celui de *Journées solaires* et *Nuits* réunies, nuits
partielles comprises. Comparez aussi les secondes surveillées. *Passages*
détaille les segments et peut donc contenir davantage de lignes.

Comparez les taux sur les fenêtres fiables en tenant compte du temps surveillé.
Avec 12 présences en 60 h et 9 en 30 h, les caméras donnent respectivement
20 et 30 présences pour 100 h. Pour les regrouper, divisez 100 × 21 par 90,
soit 23,33 présences pour 100 heures de surveillance cumulées. Un même animal
peut être enregistré par les deux caméras.

### Journées solaires et nuits depuis la 6.8

Les deux tableaux sont disponibles quel que soit le réglage `activity.period`.
Le mode jour conserve la synthèse *Jours* et le mode nuit conserve la synthèse
de midi à midi sous le nom *Nuits civiles* (`nuits.csv`, `table=nuits`).

- **Journées solaires** (`journees_solaires.csv`, `table=journees_solaires`)
  couvre le lever inclus jusqu’au coucher exclu. Les deux premières et les
  deux dernières heures sont mesurées depuis les véritables bornes solaires.
  Elles se chevauchent si le jour dure moins de quatre heures.
- **Nuits** (`nuits_solaires.csv`, `table=nuits_solaires`) va du coucher inclus
  au lever suivant exclu. La date est celle du coucher. Les crépuscules du
  soir et du matin encadrent la nuit profonde (soleil sous −12°). Comparez
  la lune levée (hauteur positive) et couchée sur la nuit entière ou uniquement
  en nuit profonde. Ces deux comparaisons se recoupent.

Chaque ligne correspond à une caméra et un site. Les dates du filtre, le moment
de l’export et les changements de site limitent la fenêtre comptée. Ainsi,
une date civile peut contenir la fin d’une nuit et le début de la suivante,
toutes deux marquées partielles. Les heures locales comprennent le décalage UTC.
La couverture du journal est distincte du découpage de la période. Sans
coordonnées ou sans bornes solaires calculables, le cycle est omis.

Les premiers et derniers passages et leurs délais sont fournis pour l’ensemble
et par espèce. Filtrez par espèce pour obtenir ses taux dans chaque fenêtre.
La météo est calculée sur la fenêtre incluse puis sur les seules secondes
surveillées. Les valeurs sont supposées constantes et la pluie uniformément
répartie dans chaque heure UTC. Une variable manquante sur une partie de la
durée concernée laisse son agrégat vide. Aucune migration ni modification de
configuration n’est nécessaire depuis la 6.7.

### Activité horaire depuis la 6.7

La feuille *Heures* et `heures.csv` couvrent chaque heure UTC jusqu’au moment
de l’export, même sans détection. La date, l’heure locale et le décalage UTC
distinguent les 23 ou 25 heures des changements d’heure en France. Un changement
de site scinde la tranche. Le mode jour ou nuit détermine les bornes du filtre.

Les secondes surveillées sont réparties entre jour (soleil à −0,833° ou plus),
crépuscule du matin ou du soir et nuit profonde (sous −12°). Le temps avec lune
levée est indépendant. Les hauteurs au milieu de la fenêtre servent de repère.
Sans coordonnées, les colonnes astronomiques restent vides.

Les groupes sont exclusifs. Oiseaux inclut les oiseaux indéterminés. Rongeurs
inclut Souris, mulot, écureuil roux, campagnols du référentiel, rat surmulot et
lérot, y compris les mammifères ajoutés avec ces noms latins. Les autres animaux
marqués sont séparés des non identifiés. Chaque espèce retenue a une colonne
`espece_<clé>`. Le marquage humain prime, puis le premier segment identifié.
Une présence compte au premier segment même si une suite tombe dans une autre
heure. La feuille *Passages* conserve le marquage de chaque segment retenu
et exclut les suites classées en fausses alertes. Les synthèses sont recalculées
à chaque export.

Pour obtenir un taux par espèce, filtrez avec `retenus=souris` par exemple.
Sur plusieurs heures, multipliez les passages cumulés par 100 et divisez par
les heures surveillées cumulées. Incluez les zéros et écartez les fenêtres de
couverture inconnue ou partielle. Pour une comparaison météo, écartez aussi les
heures sans la variable étudiée. Une faible durée peut donner un taux élevé.
Le taux pour 100 h exige une durée positive, une couverture complète ou
historique et un début de présence dans un intervalle surveillé pour chaque
passage compté. Si un début tombe hors surveillance, le nombre reste visible
et le taux reste vide. Cette règle s’applique au total et à chaque groupe
séparément. Le taux horaire de la synthèse conserve son seuil de 15 min.

### Collecte à partir de la version 6.6

Le journal de chaque caméra exclut les phases d’apprentissage et les suspensions
de l’analyse. Après plus de trois secondes sans confirmation d’analyse, le suivi
s’arrête à la dernière confirmation. Les changements sont enregistrés immédiatement
et un point de reprise est écrit environ toutes les dix secondes. Après une panne,
le temps entre le dernier relevé et le redémarrage reste inconnu.

Dans les exports, *Couverture* décrit la connaissance de l’état de la caméra.
Une couverture complète peut inclure un arrêt connu (zéro heure, passages vides).
Une durée positive sans passage donne zéro passage. Une couverture partielle
conserve la durée connue et les passages, avec un taux vide. Sans historique,
la durée reste vide. Les anciens relevés sont marqués *historique* et gardent
leur précision d’origine.

Les clés facultatives `site.name` (par défaut « Site ») et `site.timezone`
(par défaut le fuseau du serveur, exemple `Europe/Paris`) s’appliquent aux
exports. Le décalage UTC distingue les heures locales répétées. Modifier le nom,
le fuseau ou les coordonnées crée une nouvelle période au redémarrage. Une
journée ou nuit à cheval sur deux sites donne deux lignes. Vérifiez le site avant
la première mise à jour, les données antérieures lui seront attribuées par
hypothèse. Les déplacements passés ne peuvent pas être reconstitués.

La météo du site courant est actualisée toutes les six heures. Un contrôle
quotidien recherche les lacunes sur les 92 derniers jours. La pluie associée
à 8 h couvre 8 h à 9 h et provient du cumul horodaté 9 h. Un cumul incomplet
reste vide. La migration SQLite est automatique. Sauvegardez `events.db`
service arrêté avant mise à jour pour permettre un retour à la version précédente.

## Régler la détection

1. Dans **Réglages**, tracez la zone à surveiller (le sol où les oiseaux se
   posent, l'entrée d'un terrier). Ajoutez au besoin une zone d'exclusion
   sur un élément qui bouge au vent.
2. Passez en **Observation** pour une première journée : rien n'est
   enregistré, mais le tableau « Dernières détections » indique ce qui a été
   retenu ou écarté, et pourquoi.
3. Ajustez les seuils :

   | Seuil | Effet | Départ |
   | --- | --- | --- |
   | Taille minimale | écarte ce qui est plus petit (insectes, feuilles) | 2 % |
   | Sensibilité | contraste nécessaire pour voir un mouvement | 6/10 |
   | Persistance | images consécutives avant de retenir un passage | 2 |
   | Délai entre deux passages | un oiseau qui picore = une seule photo | 20 s |
   | Durée maximale d'un passage | au-delà, la présence continue dans une « suite » | 1 min |

   Avec le tri automatique, mieux vaut des seuils permissifs : les fausses
   alertes en plus sont écartées par MegaDetector, alors qu'un animal manqué
   par la détection de mouvement est perdu.

4. Passez en **Enregistrement**.

Les changements brusques de toute l'image (allumage de l'éclairage
infrarouge, variation d'exposition) sont ignorés automatiquement.

## Réseau

| Port | Usage |
| --- | --- |
| 8080/tcp | interface web |
| 8889/tcp | WebRTC (établissement de la connexion) |
| 8189/udp | WebRTC (vidéo) |
| 8888/tcp | HLS (repli) |
| 8554/tcp | RTSP réémis par le serveur (facultatif : VLC, enregistreur) |

Le service de relecture de MediaMTX (9996/tcp) n'écoute que sur le serveur
lui-même : il n'y a pas à l'ouvrir.

## Application pour téléphone (Tailscale)

L'interface s'installe sur un téléphone comme une application (PWA) :
icône sur l'écran d'accueil, plein écran, page « Serveur injoignable » quand
la connexion est coupée. L'installation demande le HTTPS. Sans exposer le
serveur à Internet, [Tailscale](https://tailscale.com) le fournit :

1. Dans la console d'administration Tailscale (*DNS*), activer
   **MagicDNS** et **HTTPS Certificates**.
2. Sur le serveur : `sudo tailscale serve --bg 8080`, puis
   `tailscale serve status` affiche l'adresse
   `https://<serveur>.<tailnet>.ts.net` (le réglage survit au redémarrage).
3. Sur le téléphone : installer Tailscale, se connecter au même compte,
   ouvrir cette adresse, puis :
   - **Android (Chrome)** : menu ⋮ → *Installer l'application* ;
   - **iPhone (Safari)** : *Partager* → *Sur l'écran d'accueil*.

L'application s'ouvre sur la page Passages : parcourir, visionner et marquer
les passages. Elle se met à jour avec le serveur et ne garde en cache que la
page « Serveur injoignable » : passages, photos et extraits viennent
toujours du serveur. Le direct ne fonctionne pas à travers
`tailscale serve` : les ports WebRTC et HLS de MediaMTX ne sont pas relayés
en HTTPS.

## Exploitation

```bash
systemctl status mediamtx rtsp-web
journalctl -u rtsp-web -f          # caméras, détection, passages, NAS
journalctl -u mediamtx -f          # connexions vidéo
curl http://localhost:8080/healthz
```

## Limites

- **Accès** : pas d'authentification ; l'interface est destinée à un réseau
  local de confiance. Ne pas l'exposer sur Internet sans reverse proxy avec
  HTTPS et authentification. Via Tailscale, l'accès est limité aux
  appareils de votre tailnet (et à ses ACL).
- **Codec** : WebRTC lit le H.264 partout ; le H.265 n'est lu que par
  certains navigateurs.
- **Charge** : la détection décode le flux complet de la caméra ; l'analyse
  elle-même, faite en 320 pixels de large, est légère. Le tri automatique
  et l'identification des espèces occupent deux cœurs quelques secondes par
  passage et environ 2,6 Go de mémoire (vive, ou d'échange en plus lent) ;
  si les passages arrivent plus vite qu'ils ne sont traités, ils attendent
  leur tour (jusqu'à 200).
- **Espèces** : l'identification ne choisit que parmi les espèces
  candidates (votre liste et les espèces de référence). Avec une caméra
  NoIR, les couleurs sont faussées : vérifiez les marquages automatiques,
  surtout de nuit.
- **Disque du serveur** : le tampon vidéo occupe 1 à 2 Go par heure et par
  caméra en 1080p, soit 0,5 à 1 Go avec le réglage par défaut. Chaque extrait
  pèse 1 à 3 Mo sur le NAS.

## Organisation du code

| Fichier | Rôle |
| --- | --- |
| `app.py` | démarrage, pages et API web |
| `mediamtx.py` | déclaration des caméras auprès de MediaMTX, état des flux |
| `detection.py` | détection de mouvement (OpenCV) |
| `storage.py` | photos : écriture locale, copie vers le NAS, index SQLite |
| `settings.py` | réglages de l'interface (`settings.json`) |
| `recording.py` | extraits vidéo, tirés de l'enregistrement continu de MediaMTX |
| `surveillance.py` | journal des états par caméra |
| `solar.py` | synthèses par journée solaire et par nuit |
| `activity.py` | intervalles surveillés et synthèses horaires |
| `stats.py` | périodes d'observation, météo, tableaux de données d'activité |
| `astro.py` | soleil et lune, calculés localement |
| `export.py` | export ODS (LibreOffice) et CSV |
| `species.py` | liste des espèces, noms latins, espèces de référence |
| `ai.py` | tri automatique et identification des espèces : file d'attente, décision, actions |
| `ai_worker.py` | processus MegaDetector et BioCLIP 2, lancé dans `venv-ai` |
| `templates/`, `static/` | interface web |

## Développement

```bash
sudo apt install python3-flask python3-yaml python3-opencv python3-numpy
mediamtx mediamtx.yml &
# dans config.yaml : storage.state_dir et storage.local_dir vers un dossier local
python3 app.py -c config.yaml -v
```

## Licence

mouse-watch (nom technique : rtsp-web) est un logiciel libre, distribué sous licence
[GNU GPL version 3 ou ultérieure](LICENSE) (GPL-3.0-or-later). Vous pouvez
l'utiliser, l'étudier, le modifier et le redistribuer ; toute version
modifiée redistribuée doit l'être sous la même licence, avec son code source.

Les composants utilisés gardent leur propre licence : MediaMTX (MIT),
Flask et Waitress (BSD, ZPL), OpenCV et hls.js (Apache 2.0), tous
compatibles avec la GPL-3.0.
