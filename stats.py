# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Les contributeurs de rtsp-web
"""
Collecte et export des données d'activité.

  - périodes d'observation : quand chaque caméra surveillait réellement
    (position Enregistrement, analyse active) ;
  - historique daté des changements de réglages ;
  - météo horaire récupérée auprès d'Open-Meteo ;
  - éphémérides calculées localement (astro.py) ;
  - tableaux par passage, par heure, par jour
    (animaux diurnes) ou par nuit (animaux nocturnes), selon activity.period.

Tout est conservé dans la base SQLite du stockage (events.db).
"""
import datetime as dt
import json
import logging
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import dataclass
from statistics import median
from zoneinfo import ZoneInfo

import activity
import astro
from surveillance import Surveillance
from species import REFERENCE_SPECIES

log = logging.getLogger("rtsp-web.stats")

TICK = 30                       # secondes entre deux vérifications de la copie NAS
WEATHER_INTERVAL = 6 * 3600     # secondes entre deux récupérations météo
WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
WEATHER_VARS = ("temperature_2m", "relative_humidity_2m", "precipitation",
                "cloud_cover", "wind_speed_10m")
MODEL_RE = re.compile(r"^[a-z0-9_]{1,40}$")
EXPORT_HOUR = 7                 # heure locale de la copie quotidienne sur le NAS
MIN_OBSERVATION_H = 0.25        # en dessous, pas de taux horaire

PERIODS = ("day", "night")
AI_LABELS = {"animal": "animal", "person": "personne", "vehicle": "véhicule", "empty": "rien"}

# Colonnes des tableaux : (clé, intitulé, largeur en cm, description).
# Le rattachement des passages dépend de la période étudiée (activity.period) :
# « day » pour les animaux diurnes (oiseaux), « night » pour les nocturnes.


def passage_columns(period: str) -> list:
    night = period == "night"
    cols = [
        ("date", "Date", 2.6, "Date du passage (heure locale du site)."),
        ("heure", "Heure", 2.2, "Heure de début du passage (heure locale)."),
    ]
    if night:
        cols.append(("nuit", "Nuit du", 2.6, "Nuit à laquelle le passage est rattaché : date du "
                     "soir. Une nuit va de midi à midi ; un passage à 2 h appartient à la nuit de la veille."))
    cols += [
        ("camera", "Caméra", 3.0, "Nom de la caméra."),
        ("espece", "Espèce", 4.0, "Marquage du passage : espèce, « non identifié » ou "
         "« fausse alerte »."),
        ("espece_latin", "Nom latin", 3.8, "Nom latin de l'espèce marquée. Vide : catégorie "
         "générale (oiseau, autre animal), espèce sans nom latin ou passage non marqué."),
        ("marque_par", "Marqué par", 2.4, "« vous » (page Passages) ou « IA » (tri ou "
         "identification automatique). Vide : passage non marqué."),
        ("ia", "Détecteur IA", 2.6, "Verdict de MegaDetector : animal, personne, véhicule ou rien. "
         "Vide : pas d'analyse."),
        ("ia_confiance", "Confiance IA", 2.4, "Confiance du détecteur dans ce verdict (0 à 1)."),
        ("espece_proposee", "Espèce proposée", 4.0, "Espèce la plus probable selon "
         "l'identification automatique (BioCLIP 2), qu'elle ait servi au marquage ou non ; elle "
         "peut différer de la colonne Espèce si vous avez corrigé. Vide : pas d'identification."),
        ("espece_confiance", "Confiance espèce", 2.6, "Confiance de l'identification dans "
         "l'espèce proposée (0 à 1). Au-dessus du seuil (0,85 par défaut), une espèce de la liste "
         "marque le passage automatiquement."),
        ("duree_s", "Durée (s)", 2.2, "Durée du passage, en secondes."),
        ("suite_de", "Suite de", 6.0, "Identifiant du premier passage quand celui-ci en est la "
         "suite : une présence plus longue que la durée maximale d'un passage est enregistrée en "
         "plusieurs morceaux, comptés une seule fois dans les tableaux par jour ou par nuit. "
         "Vide : début d'une présence."),
        ("taille_pct", "Taille (%)", 2.2, "Plus grande part de l'image occupée par l'objet détecté."),
        ("video", "Vidéo", 1.8, "Un extrait vidéo a été enregistré."),
        ("supprime", "Supprimé", 2.2, "La photo et la vidéo ont été supprimées ; le passage reste compté."),
        ("periode", "Période", 2.6, "jour, crépuscule (soleil de −12° inclus à −0,833° exclu) ou nuit."),
    ]
    if night:
        cols += [
            ("h_apres_coucher", "Heures après le coucher", 3.6, "Heures écoulées depuis le coucher "
             "du soleil de cette nuit (négatif : avant le coucher). Insensible au changement d'heure."),
            ("h_avant_lever", "Heures avant le lever", 3.4, "Heures restantes avant le lever du "
             "soleil (négatif : après le lever)."),
        ]
    else:
        cols += [
            ("h_apres_lever", "Heures après le lever", 3.4, "Heures écoulées depuis le lever du "
             "soleil ce jour-là (négatif : avant le lever). Insensible au changement d'heure."),
            ("h_avant_coucher", "Heures avant le coucher", 3.6, "Heures restantes avant le coucher "
             "du soleil (négatif : après le coucher)."),
        ]
    cols += [
        ("soleil_hauteur", "Soleil (°)", 2.2, "Hauteur du soleil au-dessus de l'horizon, en degrés."),
        ("lune_eclairement", "Lune éclairée (%)", 2.8, "Part éclairée du disque lunaire "
         "(0 : nouvelle lune, 100 : pleine lune)."),
        ("lune_hauteur", "Lune (°)", 2.2, "Hauteur de la lune au-dessus de l'horizon, en degrés."),
        ("lune_visible", "Lune levée", 2.4, "La lune était au-dessus de l'horizon."),
        ("temperature", "Température (°C)", 2.8, "Température à 2 m, à l'heure du passage (Open-Meteo)."),
        ("pluie", "Pluie (mm)", 2.2, "Précipitations pendant l'heure du passage (Open-Meteo)."),
        ("nuages", "Nuages (%)", 2.2, "Couverture nuageuse totale (Open-Meteo)."),
        ("vent", "Vent (km/h)", 2.4, "Vitesse du vent à 10 m (Open-Meteo)."),
        ("humidite", "Humidité (%)", 2.6, "Humidité relative à 2 m (Open-Meteo)."),
        ("horodatage_utc", "Horodatage UTC", 4.2, "Début du passage en temps universel (ISO 8601)."),
        ("id", "Identifiant", 6.0, "Identifiant du passage dans l'application."),
    ]
    return cols


def unit_columns(period: str) -> list:
    if period == "night":
        return [
            ("nuit", "Nuit du", 2.6, "Date du soir. La nuit va de midi à midi le lendemain."),
            ("camera", "Caméra", 3.0, "Nom de la caméra."),
            ("observation_h", "Observation (h)", 2.8, "Heures pendant lesquelles la caméra "
             "surveillait (position Enregistrement, analyse active), de midi à midi. Vide : inconnu "
             "(aucun historique disponible)."),
            ("observation_active_h", "Observation de nuit (h)", 3.6, "Part de l'observation située "
             "entre le coucher et le lever du soleil."),
            ("passages", "Passages", 2.2, "Nombre de passages retenus cette nuit-là ; une "
             "présence enregistrée en plusieurs morceaux (suites) compte pour un."),
            ("passages_par_heure", "Passages par heure", 3.2, "Passages divisés par les heures "
             "d'observation (vide si couverture partielle ou moins d'un quart d'heure d'observation). C'est le chiffre "
             "comparable d'une nuit à l'autre."),
            ("especes", "Espèces", 6.0, "Nombre de passages par espèce marquée."),
            ("premier_passage", "Premier passage", 2.8, "Heure locale du premier passage."),
            ("dernier_passage", "Dernier passage", 2.8, "Heure locale du dernier passage."),
            ("premier_relatif_h", "Premier : heures après le coucher", 4.6,
             "Délai entre le coucher du soleil et le premier passage."),
            ("dernier_relatif_h", "Dernier : heures avant le lever", 4.4,
             "Délai entre le dernier passage et le lever du soleil."),
            ("coucher", "Coucher du soleil", 2.8, "Heure locale du coucher du soleil."),
            ("lever", "Lever du soleil", 2.8, "Heure locale du lever du soleil, le lendemain matin."),
            ("duree_active_h", "Durée de la nuit (h)", 3.2, "Du coucher au lever du soleil."),
            ("lune_eclairement", "Lune éclairée (%)", 2.8, "Part éclairée du disque lunaire au "
             "milieu de la nuit."),
            ("lune_phase", "Lune", 2.6, "croissante ou décroissante."),
            ("temp_min", "Température min. (°C)", 3.2, "Température la plus basse entre le coucher "
             "et le lever."),
            ("temp_moy", "Température moy. (°C)", 3.2, "Température moyenne entre le coucher et le lever."),
            ("pluie", "Pluie (mm)", 2.2, "Cumul des précipitations entre le coucher et le lever."),
            ("nuages", "Nuages moy. (%)", 2.8, "Couverture nuageuse moyenne de la nuit."),
            ("vent", "Vent moy. (km/h)", 2.8, "Vent moyen de la nuit."),
            ("reglages_modifies", "Réglages modifiés", 3.0, "Une zone ou un seuil de détection a été "
             "modifié pendant cette nuit : la comparaison avec les autres nuits est à prendre avec prudence."),
        ]
    return [
        ("jour", "Jour", 2.6, "Date du jour (de minuit à minuit, heure locale)."),
        ("camera", "Caméra", 3.0, "Nom de la caméra."),
        ("observation_h", "Observation (h)", 2.8, "Heures pendant lesquelles la caméra surveillait "
         "(position Enregistrement, analyse active), de minuit à minuit. Vide : inconnu "
         "(aucun historique disponible)."),
        ("observation_active_h", "Observation de jour (h)", 3.6, "Part de l'observation située "
         "entre le lever et le coucher du soleil."),
        ("passages", "Passages", 2.2, "Nombre de passages retenus ce jour-là ; une "
         "présence enregistrée en plusieurs morceaux (suites) compte pour un."),
        ("passages_par_heure", "Passages par heure", 3.2, "Passages divisés par les heures "
         "d'observation (vide si couverture partielle ou moins d'un quart d'heure d'observation). C'est le chiffre "
         "comparable d'un jour à l'autre."),
        ("especes", "Espèces", 6.0, "Nombre de passages par espèce marquée."),
        ("premier_passage", "Premier passage", 2.8, "Heure locale du premier passage."),
        ("dernier_passage", "Dernier passage", 2.8, "Heure locale du dernier passage."),
        ("premier_relatif_h", "Premier : heures après le lever", 4.4,
         "Délai entre le lever du soleil et le premier passage."),
        ("dernier_relatif_h", "Dernier : heures avant le coucher", 4.6,
         "Délai entre le dernier passage et le coucher du soleil."),
        ("lever", "Lever du soleil", 2.8, "Heure locale du lever du soleil."),
        ("coucher", "Coucher du soleil", 2.8, "Heure locale du coucher du soleil."),
        ("duree_active_h", "Durée du jour (h)", 3.0, "Du lever au coucher du soleil."),
        ("temp_min", "Température min. (°C)", 3.2, "Température la plus basse entre le lever et le coucher."),
        ("temp_max", "Température max. (°C)", 3.2, "Température la plus haute entre le lever et le coucher."),
        ("temp_moy", "Température moy. (°C)", 3.2, "Température moyenne entre le lever et le coucher."),
        ("pluie", "Pluie (mm)", 2.2, "Cumul des précipitations entre le lever et le coucher."),
        ("nuages", "Nuages moy. (%)", 2.8, "Couverture nuageuse moyenne de la journée."),
        ("vent", "Vent moy. (km/h)", 2.8, "Vent moyen de la journée."),
        ("reglages_modifies", "Réglages modifiés", 3.0, "Une zone ou un seuil de détection a été "
         "modifié ce jour-là : la comparaison avec les autres jours est à prendre avec prudence."),
    ]


@dataclass(frozen=True)
class Site:
    id: int
    start: float
    name: str
    lat: float | None
    lon: float | None
    zone: ZoneInfo | None


def server_timezone():
    zone = os.environ.get("TZ", "").lstrip(":") or os.path.realpath("/etc/localtime")
    return zone.split("/zoneinfo/")[-1] if not zone.startswith("/") or "/zoneinfo/" in zone else ""


def _local_time(ts, zone):
    return dt.datetime.fromtimestamp(ts, zone).time().replace(microsecond=0) if ts else None


def _round(value, digits=1):
    return None if value is None else round(value, digits)


class Stats(threading.Thread):

    def __init__(self, storage, settings, detectors: dict, camera_names: dict,
                 site: dict = None, weather: dict = None, period: str = "day",
                 species=None):
        super().__init__(daemon=True, name="stats")
        self.storage = storage
        self.settings = settings
        self.names = camera_names
        site = site or {}
        self.lat, self.lon = site.get("latitude"), site.get("longitude")
        self.has_site = isinstance(self.lat, (int, float)) and isinstance(self.lon, (int, float))
        self.weather_enabled = bool((weather or {}).get("enabled", True)) and self.has_site
        # Modèle météo d'Open-Meteo : « best_match » (sélection automatique) par défaut
        self.weather_model = str((weather or {}).get("model") or "best_match")
        if not MODEL_RE.match(self.weather_model):
            log.warning("modèle météo « %s » invalide : sélection automatique utilisée",
                        self.weather_model)
            self.weather_model = "best_match"
        self.weather_error = ""
        if period not in PERIODS:
            log.warning("période d'activité « %s » inconnue : « day » utilisée", period)
            period = "day"
        self.period = period
        self.species = species                 # SpeciesStore : noms des espèces
        self.surveillance = Surveillance(storage, detectors)
        self._snapshots = {cid: settings.get(cid) for cid in detectors}
        sql = storage._sql
        sql("CREATE TABLE IF NOT EXISTS settings_log (ts REAL NOT NULL, camera TEXT NOT NULL, changes TEXT NOT NULL)")
        zone = site.get("timezone") or server_timezone()
        if zone:
            ZoneInfo(zone)  # vérifier avant de modifier l'historique
        name = str(site.get("name") or "Site")
        coords = (self.lat, self.lon) if self.has_site else (None, None)
        config = (name, *coords, zone)
        rows = sql("SELECT * FROM sites ORDER BY id", fetch=True)
        if not rows or rows[-1][2:] != config:
            sql("INSERT INTO sites(start,name,latitude,longitude,timezone) VALUES (?,?,?,?,?)",
                (time.time(), *config))
            rows = sql("SELECT * FROM sites ORDER BY id", fetch=True)
        self.sites = [Site(*r[:-1], ZoneInfo(r[-1]) if r[-1] else None) for r in rows]
        self.site = self.sites[-1]
        settings.subscribe(self._on_settings)

    def site_at(self, ts):
        # Avant la migration, seul le premier site configuré est disponible.
        return next((site for site in reversed(self.sites) if site.start <= ts), self.sites[0])

    def boundary(self, day, hour):
        """Borne locale du filtre, avec le fuseau en vigueur à cette date."""
        for site in reversed(self.sites):
            ts = dt.datetime.combine(day, dt.time(hour), tzinfo=site.zone).timestamp()
            if ts >= site.start:
                break
        return ts

    def start(self):
        self.surveillance.start()
        super().start()

    # ---------------------------------------------------------------- outils
    def _meta_key(self, key):
        # Le premier site reprend les clés de la version 6.5.
        if key.startswith("weather_") and self.site.id != 1:
            return f"{key}:{self.site.id}"
        return key

    def _meta(self, key, default=None):
        key = self._meta_key(key)
        rows = self.storage._sql("SELECT value FROM meta WHERE key=?", (key,), fetch=True)
        return rows[0][0] if rows else default

    def _set_meta(self, key, value):
        key = self._meta_key(key)
        self.storage._sql("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, str(value)))

    # ----------------------------------------------------------- observation
    def coverage(self, camera, a, b):
        """Durée surveillée connue et qualité de la couverture sur [a, b[."""
        return activity.Timeline(self.storage, camera, a, b).coverage(a, b)

    # --------------------------------------------------- historique réglages
    def _on_settings(self, cid: str):
        if cid not in self._snapshots:
            return
        new, old = self.settings.get(cid), self._snapshots[cid]
        changes = {k: new[k] for k in new if new[k] != old.get(k)}
        self._snapshots[cid] = new
        if changes:
            self.storage._sql("INSERT INTO settings_log VALUES (?,?,?)",
                              (time.time(), cid, json.dumps(changes, ensure_ascii=False)))

    # ------------------------------------------------------------------ météo
    def sent_coordinates(self):
        """Coordonnées transmises à Open-Meteo : arrondies au centième (≈ 1 km)."""
        return round(self.lat, 2), round(self.lon, 2)

    def fetch_weather(self):
        """Récupère la météo horaire récente (3 jours, ou 92 la première fois).

        Après un changement de modèle, les 92 jours sont récupérés à nouveau
        pour que la série reste homogène."""
        same_model = self._meta("weather_model", "best_match") == self.weather_model
        past = 3 if self._meta("weather_backfill") and same_model else 92
        # Vérifier les trous anciens au plus une fois par jour UTC.
        today = int(time.time() // 86400)
        check = self._meta("weather_check") != str(today)
        if check and past == 3:
            begin, end = (today - 92) * 86400, (today - 3) * 86400
            count = self.storage._sql("""SELECT COUNT(*) FROM weather
                WHERE site=? AND hour>=? AND hour<? AND temp IS NOT NULL AND humidity IS NOT NULL
                AND precip IS NOT NULL AND cloud IS NOT NULL AND wind IS NOT NULL""",
                (self.site.id, begin, end), fetch=True)[0][0]
            if count < (end - begin) // 3600:
                past = 92
        lat, lon = self.sent_coordinates()
        query = urllib.parse.urlencode({
            # Coordonnées arrondies au centième de degré (environ 1 km) :
            # suffisant pour la météo, sans transmettre l'emplacement exact.
            "latitude": lat, "longitude": lon,
            "models": self.weather_model,
            "hourly": ",".join(WEATHER_VARS),
            "past_days": past, "forecast_days": 1,
            "timeformat": "unixtime", "timezone": "GMT",
        })
        req = urllib.request.Request(f"{WEATHER_URL}?{query}",
                                     headers={"User-Agent": "rtsp-web (mouse-watch)"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.load(resp)
        if not self.store_weather(data):
            raise ValueError("aucune donnée météo exploitable")
        self._set_meta("weather_check", today)
        self._set_meta("weather_backfill", 1)
        self._set_meta("weather_model", self.weather_model)
        self._set_meta("weather_last", time.time())
        # Maille de calcul réellement utilisée par Open-Meteo (centre et altitude)
        self._set_meta("weather_grid", json.dumps({
            "latitude": data.get("latitude"), "longitude": data.get("longitude"),
            "elevation": data.get("elevation")}))

    def store_weather(self, data: dict) -> int:
        hourly = data["hourly"]
        now = time.time()

        def column(name):
            # Avec plusieurs modèles, Open-Meteo suffixe les variables du nom du modèle
            if name in hourly:
                return hourly[name]
            for key, values in hourly.items():
                if key.startswith(name + "_"):
                    return values
            return [None] * len(hourly["time"])
        columns = [column(name) for name in WEATHER_VARS]
        if any(len(values) != len(hourly["time"]) for values in columns):
            raise ValueError("série météo de longueur incohérente")
        rows = []
        for i, hour in enumerate(hourly["time"]):
            if hour > now:                     # prévisions : non conservées
                continue
            values = [series[i] for series in columns]
            if all(v is None for v in values):
                continue
            rows.append((int(hour), *values, self.site.id, self.weather_model))
        return self.storage.save_weather(rows)

    def weather_hour(self, ts: float) -> dict:
        """Météo de l'heure du passage. Les précipitations d'Open-Meteo sont le
        cumul de l'heure précédant chaque horodatage : on lit donc l'heure suivante."""
        hour = int(ts // 3600) * 3600
        rows = dict((r[0], r) for r in self.storage._sql(
            "SELECT * FROM weather WHERE site=? AND hour IN (?,?)",
            (self.site_at(ts).id, hour, hour + 3600), fetch=True))
        cur, nxt = rows.get(hour), rows.get(hour + 3600)
        return {"temperature": cur[1] if cur else None,
                "humidite": cur[2] if cur else None,
                "pluie": nxt[3] if nxt else None,
                "nuages": cur[4] if cur else None,
                "vent": cur[5] if cur else None}

    def _weather_at(self, ts: float) -> dict:
        return {key: _round(value, 0 if key in ("humidite", "nuages") else 1)
                for key, value in self.weather_hour(ts).items()}

    def _weather_between(self, a: float, b: float) -> dict:
        first, end = math.floor(a / 3600) * 3600, math.ceil(b / 3600) * 3600
        rows = self.storage._sql("SELECT * FROM weather WHERE site=? AND hour>=? AND hour<=? ORDER BY hour",
                                 (self.site_at(a).id, first, end), fetch=True)
        if not rows:
            return {"temp_min": None, "temp_max": None, "temp_moy": None, "pluie": None,
                    "nuages": None, "vent": None}
        col = lambda i: [r[i] for r in rows if r[0] < end and r[i] is not None]
        mean = lambda v: sum(v) / len(v) if v else None
        rain = [r[3] for r in rows if r[0] > a and r[3] is not None]     # cumuls des heures de la nuit
        if len(rain) != (end - first) // 3600:
            rain = []
        return {"temp_min": _round(min(col(1), default=None)),
                "temp_max": _round(max(col(1), default=None)), "temp_moy": _round(mean(col(1))),
                "pluie": _round(sum(rain)) if rain else None,
                "nuages": _round(mean(col(4)), 0), "vent": _round(mean(col(5)))}

    # --------------------------------------------------------------- tableaux
    @property
    def unit_name(self) -> str:
        return "nuit" if self.period == "night" else "jour"

    def passage_columns(self) -> list:
        return passage_columns(self.period) + [
            ("site", "Site", 3., "Site à la date du passage. Avant la 6.6, premier site configuré présumé."),
            ("decalage_utc", "Décalage UTC", 3., "Décalage de l’heure locale du site, au format ±HH:MM."),
        ]

    def unit_columns(self) -> list:
        return unit_columns(self.period) + [
            ("passages_100h", "Passages / 100 h", 4., "100 × passages / heures surveillées, même sous 15 min. "
             "Vide quand la durée est inconnue, nulle ou la couverture partielle."),
            ("site", "Site", 3., "Une ligne par site en cas de déplacement en cours de période."),
            ("couverture", "Couverture", 3., "Complète si tous les états sont connus, même à l’arrêt. "
             "Partielle si des intervalles manquent, inconnue sans relevé, historique pour les anciens "
             "relevés approximatifs. Les durées portent sur les seuls intervalles connus."),
        ]

    def _unit_start(self, ts: float) -> dt.datetime:
        local = dt.datetime.fromtimestamp(ts, self.site_at(ts).zone)
        hour = 12 if self.period == "night" else 0
        date = local.date() - dt.timedelta(days=int(local.hour < hour))
        return dt.datetime.combine(date, dt.time(hour), tzinfo=local.tzinfo)

    def _unit_sun(self, start: dt.datetime, site: Site) -> dict:
        """Début et fin de la période d'activité (coucher/lever ou lever/coucher)
        de l'unité qui commence à `start`, plus les repères lunaires de la nuit."""
        if site.lat is None:
            return {}
        if self.period == "night":
            n = astro.night(start.timestamp(), site.lat, site.lon)
            return {"begin": n["sunset"], "end": n["sunrise"], "moon": n}
        d = astro.day(start.timestamp(), site.lat, site.lon)
        return {"begin": d["sunrise"], "end": d["sunset"]}

    def _species_names(self) -> dict:
        names = self.species.names() if self.species else {}
        names[""] = "non identifié"
        names["false"] = "fausse alerte"
        return names

    def _species_details(self):
        """(noms latins, noms français des espèces de référence) par clé."""
        latin, ref_names = {}, {}
        for key, name, _grp, lat, _en in REFERENCE_SPECIES:
            latin[key], ref_names[key] = lat, name
        if self.species:
            latin.update({sp["key"]: sp["latin"] for sp in self.species.list()})
        return latin, ref_names

    def first_record(self):
        return self.storage._sql("""SELECT min(t) FROM (
            SELECT min(start) t FROM observation UNION ALL SELECT min(start) FROM camera_state
            UNION ALL SELECT min(start) FROM events
        )""", fetch=True)[0][0]

    def export_events(self, since=None, until=None, camera=None, species=None, gap=0):
        """Détail des segments et débuts de présence, issus de la même lecture."""
        events = []
        choices = {}
        ends = {}
        for event in self.storage.activity_events(since, until, camera):
            root = event["continues"] or event["id"]
            if gap:
                ends[root] = max(ends.get(root, event["end"]), event["end"])
            tag, source = event["tag"], event["tag_source"]
            # Priorité aux corrections humaines, puis au premier segment
            # identifié. À priorité égale, conserver le premier choix.
            priority = (source == "user", tag != "false", bool(tag))
            if root not in choices or priority > choices[root][0]:
                choices[root] = priority, tag
            if ((since is None or event["start"] >= since) and
                    (until is None or event["start"] < until) and
                    (camera is None or event["camera"] == camera)):
                events.append(event)

        def matches(tag):
            if tag == "false":
                return False
            if species == "*":
                return bool(tag)
            return not species or tag == species

        segments, presences = [], []
        groups = {}
        for event in events:
            _, tag = choices[event["continues"] or event["id"]]
            if tag == "false":
                continue  # présence entièrement écartée, y compris après correction
            if matches(event["tag"]):
                segments.append(event)
            if not event["continues"] and matches(tag):
                # Marquage collectif réservé aux synthèses, sans modifier le segment.
                presence = {"start": event["start"], "camera": event["camera"], "tag": tag}
                if gap and tag not in ("", "oiseau", "autre"):
                    # Temps d'absence depuis la fin du dernier passage, suites comprises.
                    key = (self.site_at(event["start"]).id, event["camera"], tag)
                    previous = groups.get(key)
                    if previous and event["start"] - previous["end"] < gap * 60:
                        previous["end"] = max(previous["end"], ends[event["id"]])
                        previous["members"] += 1
                        continue
                    presence.update(end=ends[event["id"]], members=1)
                    groups[key] = presence
                presences.append(presence)
        return segments, presences

    def hourly(self, since=None, until=None, camera=None, species=None, events=None):
        end = min(until, time.time()) if until is not None else time.time()
        if events is None:
            _, events = self.export_events(since, end, camera, species)
        return activity.Hourly(self, events, since, end, camera, species)

    def passages(self, since=None, until=None, camera=None, species=None, events=None) -> list:
        return list(self.iter_passages(since, until, camera, species, events))

    def iter_passages(self, since=None, until=None, camera=None, species=None, events=None):
        """Émettre le détail sans garder une deuxième copie de tous les segments."""
        units = {}
        names = self._species_names()
        latin, ref_names = self._species_details()
        night = self.period == "night"
        if events is None:
            events, _ = self.export_events(since, until, camera, species)
        for ev in events:
            ts = ev["start"]
            site = self.site_at(ts)
            local = dt.datetime.fromtimestamp(ts, site.zone)
            offset = local.astimezone().strftime("%z") if site.zone is None else local.strftime("%z")
            ai, sp = ev["ai"], ev["species"]
            row = {
                "site": site.name, "decalage_utc": offset[:3] + ":" + offset[3:],
                "date": local.date(), "heure": local.time().replace(microsecond=0),
                "camera": self.names.get(ev["camera"], ev["camera"]),
                "espece": names.get(ev["tag"], ev["tag"]),
                "marque_par": {"user": "vous", "ai": "IA"}.get(ev["tag_source"], ""),
                "ia": AI_LABELS.get(ai["label"], "") if ai["state"] == "done" else "",
                "ia_confiance": ai["conf"] if ai["state"] == "done" and ai["label"] else None,
                "espece_latin": latin.get(ev["tag"], "") if ev["tag"] not in ("", "false") else "",
                "espece_proposee": (names.get(sp["key"]) or ref_names.get(sp["key"], sp["key"]))
                                   if sp["state"] == "done" and sp["key"] else "",
                "espece_confiance": sp["conf"] if sp["state"] == "done" and sp["key"] else None,
                "duree_s": ev["duration"], "suite_de": ev["continues"],
                "taille_pct": ev["size"],
                "video": "oui" if ev["clip_state"] == "ok" else "non",
                "supprime": "oui" if ev["deleted"] else "non",
                "horodatage_utc": dt.datetime.fromtimestamp(ts, dt.timezone.utc)
                                    .strftime("%Y-%m-%dT%H:%M:%SZ"),
                "id": ev["id"],
            }
            if night:
                row["nuit"] = self._unit_start(ts).date()
            if site.lat is not None:
                key = (self._unit_start(ts), site)
                if key not in units:
                    units[key] = self._unit_sun(*key)
                sun = units[key]
                rel_begin = _round((ts - sun["begin"]) / 3600, 2) if sun["begin"] else None
                rel_end = _round((sun["end"] - ts) / 3600, 2) if sun["end"] else None
                moon_alt = astro.moon_altitude(ts, site.lat, site.lon)
                row.update({
                    "periode": astro.period(ts, site.lat, site.lon),
                    "soleil_hauteur": _round(astro.sun_altitude(ts, site.lat, site.lon)),
                    "lune_eclairement": _round(astro.moon_illumination(ts), 0),
                    "lune_hauteur": _round(moon_alt),
                    "lune_visible": "oui" if moon_alt > 0 else "non",
                })
                if night:
                    row.update({"h_apres_coucher": rel_begin, "h_avant_lever": rel_end})
                else:
                    row.update({"h_apres_lever": rel_begin, "h_avant_coucher": rel_end})
            row.update(self._weather_at(ts))
            yield row

    def _solar_summary(self, rows):
        """Une observation par période civile, par site et par caméra."""
        selected = [r for r in rows if r.get("solar_valid")]
        if not selected:
            return []
        marks = ("coucher", "lever") if self.period == "night" else ("lever", "coucher")
        result = []
        for key, mark in zip(("first", "last"), marks):
            values = [r[key] for r in selected]
            phases = Counter(v["phase"] for v in values)
            result.append(dict(mark=mark, count=len(values),
                               offset=median(v["offset"] for v in values),
                               phases=[(phase, phases[phase]) for phase in ("jour", "crépuscule", "nuit")]))
        return result

    def dashboard(self, since, until, camera=None, species=None, gap=0):
        """Même sélection que les exports, avec cumul des secondes avant arrondi."""
        end = min(until, time.time())
        cameras = [camera] if camera else list(self.names)
        _, events = self.export_events(since, end, camera, species, gap)
        events = [ev for ev in events if ev["camera"] in cameras]
        timelines = {cid: activity.Timeline(self.storage, cid, since, end) for cid in cameras}
        samples, actogram = [], []
        rows = self.units(since, end, camera, species, events, timelines,
                          samples=samples, actogram=actogram)
        names = self._species_names()
        counts = Counter(ev["tag"] for ev in events)
        labels = [(names.get(k, k), n) for k, n in counts.most_common()]
        by_camera = Counter(ev["camera"] for ev in events)
        outside = {ev["camera"] for ev in events
                   if ev["start"] not in timelines[ev["camera"]].observed}
        summary = []
        total = 0.
        reliable = True
        historical = False
        for cid, timeline in timelines.items():
            seconds, quality = timeline.coverage(since, end)
            total += seconds or 0
            historical |= quality == "historique"
            reliable &= quality in ("complète", "historique") and cid not in outside
            summary.append(dict(name=self.names[cid], count=by_camera[cid],
                                seconds=seconds, quality=quality,
                                rate=None if cid in outside else
                                activity.rate(by_camera[cid], seconds, quality)))
        return dict(count=len(events), labels=labels, cameras=summary, rows=rows,
                    original_count=sum(ev.get("members", 1) for ev in events),
                    series=activity.daily_series(samples), actogram=actogram,
                    solar_summary=self._solar_summary(rows),
                    conditions=activity.conditions(self, events, timelines, since, end),
                    historical=historical, seconds=total if any(
                        c["seconds"] is not None for c in summary) else None,
                    rate=activity.rate(len(events), total, "complète") if reliable else None)

    def _actogram_row(self, start, site, begin, end, events, names):
        """Les heures locales placent les points, le décalage distingue les heures répétées."""
        rise, setting = (end, begin) if self.period == "night" else (begin, end)

        def clock(ts):
            return dt.datetime.fromtimestamp(ts, site.zone).strftime("%H:%M:%S") if ts is not None else None

        visits = []
        for event in events:
            local = dt.datetime.fromtimestamp(event["start"], site.zone)
            offset = (local if site.zone else local.astimezone()).strftime("%z")
            visits.append(dict(time=local.strftime("%H:%M:%S"), offset=offset[:3] + ":" + offset[3:],
                               camera=self.names[event["camera"]], members=event.get("members", 1),
                               label=names.get(event["tag"], event["tag"])))
        return dict(date=start.date().isoformat(), site=site.name, site_id=site.id,
                    rise=clock(rise), setting=clock(setting), visits=visits, observed=False)

    def units(self, since=None, until=None, camera=None, species=None, events=None,
              timelines=None, *, samples=None, actogram=None) -> list:
        """Une ligne par jour (ou par nuit) et par caméra."""
        if events is None:
            _, events = self.export_events(since, until, camera, species)
        names = self._species_names()
        cameras = [camera] if camera else list(self.names)
        first = self.first_record()
        if first is None:
            return []
        cursor = max(first, since or 0)
        last = min(until if until is not None else time.time(), time.time())
        if timelines is None:
            start = self._unit_start(cursor).timestamp()
            timelines = {cid: activity.Timeline(self.storage, cid, start, last) for cid in cameras}
        by_unit = {}
        for ev in events:
            ts = ev["start"]
            key = self.site_at(ts).id, self._unit_start(ts), ev["camera"]
            by_unit.setdefault(key, []).append(ev)

        rows = []
        while cursor < last:
            site = self.site_at(cursor)
            start = self._unit_start(cursor)
            nxt = start + dt.timedelta(days=1)
            change = next((s.start for s in self.sites[1:] if s.start > cursor), last)
            a = max(start.timestamp(), site.start if site.id != 1 else 0, since or 0)
            b = min(nxt.timestamp(), change, last)
            sun = self._unit_sun(start, site)
            begin, end = sun.get("begin"), sun.get("end")
            if actogram is not None:
                # Réutiliser les éphémérides et les présences de la synthèse, y compris les dates vides.
                visits = sorted((ev for cid in cameras for ev in by_unit.get((site.id, start, cid), [])),
                                key=lambda ev: ev["start"])
                actogram.append(self._actogram_row(start, site, begin, end, visits, names))
            left, right = (max(begin, a), min(end, b)) if begin and end else (0, 0)
            meteo = self._weather_between(left, right) if left < right else {}
            for cid in cameras:
                evs = by_unit.get((site.id, start, cid), [])
                times = [e["start"] for e in evs]
                observed, coverage = timelines[cid].coverage(a, b)
                if actogram is not None and observed:
                    actogram[-1]["observed"] = True
                covered = all(ts in timelines[cid].observed for ts in times)
                if samples is not None:
                    # Inclure les lacunes du journal pour interrompre la courbe.
                    samples.append((start.date(), len(times), observed, coverage, covered,
                                    last >= nxt.timestamp()))
                if not times and observed is None:
                    continue                      # ni passage ni observation : non listé
                hours = observed / 3600 if observed is not None else None
                rate = None
                if covered and hours and hours >= MIN_OBSERVATION_H and coverage != "partielle":
                    rate = _round(len(times) / hours, 2)
                counts = {}
                for e in evs:
                    label = names.get(e["tag"], e["tag"])
                    counts[label] = counts.get(label, 0) + 1
                row = {
                    self.unit_name: start.date(), "camera": self.names.get(cid, cid),
                    "site": site.name, "couverture": coverage,
                    "observation_h": _round(hours, 2),
                    "passages": len(times) if times or observed else None,
                    "passages_par_heure": rate,
                    "passages_100h": activity.rate(len(times), observed, coverage) if covered else None,
                    "especes": " ; ".join(f"{k} : {v}" for k, v in
                                          sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))),
                    "premier_passage": _local_time(times[0], site.zone) if times else None,
                    "dernier_passage": _local_time(times[-1], site.zone) if times else None,
                    "reglages_modifies": "oui" if timelines[cid].changed(a, b) else "non",
                }
                if samples is not None and times and begin is not None and end is not None:
                    # Écarts signés en secondes réelles, même au changement d'heure.
                    for key, ts, mark in (("first", times[0], begin), ("last", times[-1], end)):
                        row[key] = dict(offset=ts - mark, phase=astro.period(ts, site.lat, site.lon))
                    row["solar_valid"] = (covered and coverage == "complète" and
                                          a == start.timestamp() and b == nxt.timestamp())
                if begin and end:
                    active = timelines[cid].coverage(left, right)[0] if left < right else None
                    row.update({
                        "observation_active_h": _round(active / 3600, 2) if active is not None else None,
                        "premier_relatif_h": _round((times[0] - begin) / 3600, 2) if times else None,
                        "dernier_relatif_h": _round((end - times[-1]) / 3600, 2) if times else None,
                        "coucher": _local_time(begin if self.period == "night" else end, site.zone),
                        "lever": _local_time(end if self.period == "night" else begin, site.zone),
                        "duree_active_h": _round((end - begin) / 3600, 2),
                    })
                    moon = sun.get("moon")
                    if moon:
                        row.update({
                            "lune_eclairement": _round(moon["moon_illumination"], 0),
                            "lune_phase": "croissante" if moon["moon_waxing"] else "décroissante",
                        })
                row.update(meteo)
                rows.append(row)
            cursor = b
        return rows

    # ------------------------------------------------------------------- état
    def status(self) -> dict:
        last = self._meta("weather_last")
        grid = self._meta("weather_grid")
        until = self.storage._sql("SELECT MAX(hour) FROM weather WHERE site=?", (self.site.id,), fetch=True)[0][0]
        coords = None
        if self.has_site:
            sent = self.sent_coordinates()
            coords = {"latitude": self.lat, "longitude": self.lon,
                      "sent_latitude": sent[0], "sent_longitude": sent[1]}
        return {
            "site_name": self.site.name, "timezone": str(self.site.zone or "serveur"),
            "site": self.has_site,
            "coordinates": coords,
            "weather": {"enabled": self.weather_enabled,
                        "model": self.weather_model,
                        "last": float(last) if last else None,
                        "data_until": until,
                        "grid": json.loads(grid) if grid else None,
                        "error": self.weather_error},
            "nas_export": self._meta("nas_export_day"),
            "period": self.period,
        }

    # ------------------------------------------------------------ tâche de fond
    def _daily_export(self):
        """Copie quotidienne des données en CSV dans <NAS>/statistiques/."""
        import export                          # import tardif : évite une boucle d'imports
        now = dt.datetime.now(self.site.zone)
        today = now.date().isoformat()
        if (not self.storage.nas_dir or now.hour < EXPORT_HOUR
                or self._meta("nas_export_day") == today):
            return
        files = export.csv_files(self)
        self.storage.write_nas_files({f"statistiques/{name}": data for name, data in files.items()})
        self._set_meta("nas_export_day", today)
        log.info("données d'activité copiées sur le NAS (statistiques/)")

    def run(self):
        next_weather = 0.0
        while True:
            if self.weather_enabled and time.time() >= next_weather:
                try:
                    self.fetch_weather()
                    self.weather_error = ""
                    next_weather = time.time() + WEATHER_INTERVAL
                except (urllib.error.URLError, OSError, KeyError, ValueError, TypeError) as exc:
                    self.weather_error = f"météo indisponible : {exc}"
                    log.warning("%s", self.weather_error)
                    next_weather = time.time() + 1800      # nouvel essai dans 30 min
            try:
                self._daily_export()
            except Exception as exc:           # noqa: BLE001 — NAS absent, etc.
                log.debug("copie des données sur le NAS reportée : %s", exc)
            time.sleep(TICK)
