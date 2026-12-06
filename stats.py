# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Les contributeurs de rtsp-web
"""
Collecte des données d'activité (versions 5 et 6).

  - périodes d'observation : quand chaque caméra surveillait réellement
    (position Enregistrement, analyse active) ;
  - historique daté des changements de réglages ;
  - météo horaire récupérée auprès d'Open-Meteo ;
  - éphémérides calculées localement (astro.py) ;
  - deux tableaux prêts à l'export : une ligne par passage, une ligne par jour
    (animaux diurnes) ou par nuit (animaux nocturnes), selon activity.period.

Tout est conservé dans la base SQLite du stockage (events.db).
"""
import datetime as dt
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import astro
from species import REFERENCE_SPECIES

log = logging.getLogger("rtsp-web.stats")

TICK = 30                       # secondes entre deux relevés d'observation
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
        ("date", "Date", 2.6, "Date du passage (heure locale du serveur)."),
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
        ("periode", "Période", 2.6, "jour, crépuscule (soleil entre l'horizon et 12° dessous) ou nuit."),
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
             "(données antérieures à la version 5)."),
            ("observation_active_h", "Observation de nuit (h)", 3.6, "Part de l'observation située "
             "entre le coucher et le lever du soleil."),
            ("passages", "Passages", 2.2, "Nombre de passages retenus cette nuit-là ; une "
             "présence enregistrée en plusieurs morceaux (suites) compte pour un."),
            ("passages_par_heure", "Passages par heure", 3.2, "Passages divisés par les heures "
             "d'observation (vide si moins d'un quart d'heure d'observation). C'est le chiffre "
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
         "(données antérieures à la version 5)."),
        ("observation_active_h", "Observation de jour (h)", 3.6, "Part de l'observation située "
         "entre le lever et le coucher du soleil."),
        ("passages", "Passages", 2.2, "Nombre de passages retenus ce jour-là ; une "
         "présence enregistrée en plusieurs morceaux (suites) compte pour un."),
        ("passages_par_heure", "Passages par heure", 3.2, "Passages divisés par les heures "
         "d'observation (vide si moins d'un quart d'heure d'observation). C'est le chiffre "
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


def night_noon(ts: float) -> dt.datetime:
    """Midi local qui ouvre la « nuit » contenant l'instant ts."""
    local = dt.datetime.fromtimestamp(ts)
    day = local.date() if local.hour >= 12 else local.date() - dt.timedelta(days=1)
    return dt.datetime(day.year, day.month, day.day, 12)


def day_start(ts: float) -> dt.datetime:
    """Minuit local qui ouvre le jour contenant l'instant ts."""
    d = dt.datetime.fromtimestamp(ts).date()
    return dt.datetime(d.year, d.month, d.day)


def _local_time(ts):
    return dt.datetime.fromtimestamp(ts).time().replace(microsecond=0) if ts else None


def _round(value, digits=1):
    return None if value is None else round(value, digits)


class Stats(threading.Thread):

    def __init__(self, storage, settings, detectors: dict, camera_names: dict,
                 site: dict = None, weather: dict = None, period: str = "day",
                 species=None):
        super().__init__(daemon=True, name="stats")
        self.storage = storage
        self.settings = settings
        self.detectors = detectors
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
        self._open = {}                       # caméra -> ligne d'observation en cours
        self._snapshots = {cid: settings.get(cid) for cid in detectors}
        sql = storage._sql
        sql("""CREATE TABLE IF NOT EXISTS observation (
                 id INTEGER PRIMARY KEY AUTOINCREMENT, camera TEXT NOT NULL,
                 start REAL NOT NULL, end REAL NOT NULL)""")
        sql("CREATE INDEX IF NOT EXISTS observation_start ON observation(start)")
        sql("""CREATE TABLE IF NOT EXISTS weather (
                 hour INTEGER PRIMARY KEY, temp REAL, humidity REAL, precip REAL,
                 cloud REAL, wind REAL)""")
        sql("CREATE TABLE IF NOT EXISTS settings_log (ts REAL NOT NULL, camera TEXT NOT NULL, changes TEXT NOT NULL)")
        sql("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        settings.subscribe(self._on_settings)

    # ---------------------------------------------------------------- outils
    def _meta(self, key, default=None):
        rows = self.storage._sql("SELECT value FROM meta WHERE key=?", (key,), fetch=True)
        return rows[0][0] if rows else default

    def _set_meta(self, key, value):
        self.storage._sql("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, str(value)))

    # ----------------------------------------------------------- observation
    def _track(self):
        now = time.time()
        for cid, det in self.detectors.items():
            active = (self.settings.get(cid)["mode"] == "record"
                      and det.status()["state"] == "running")
            if active and cid in self._open:
                self.storage._sql("UPDATE observation SET end=? WHERE id=?", (now, self._open[cid]))
            elif active:
                self.storage._sql("INSERT INTO observation (camera, start, end) VALUES (?,?,?)",
                                  (cid, now, now))
                self._open[cid] = self.storage._sql(
                    "SELECT MAX(id) FROM observation WHERE camera=?", (cid,), fetch=True)[0][0]
            else:
                self._open.pop(cid, None)

    def _observed(self, camera: str, a: float, b: float):
        """Secondes d'observation de la caméra dans [a, b] ; None si aucune donnée."""
        rows = self.storage._sql(
            "SELECT start, end FROM observation WHERE camera=? AND end>? AND start<?",
            (camera, a, b), fetch=True)
        if not rows:
            known = self.storage._sql("SELECT MIN(start) FROM observation", fetch=True)[0][0]
            return None if known is None or known > b else 0.0
        return sum(max(0.0, min(e, b) - max(s, a)) for s, e in rows)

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

    def _detection_changed(self, camera: str, a: float, b: float) -> bool:
        rows = self.storage._sql(
            "SELECT changes FROM settings_log WHERE camera=? AND ts>=? AND ts<?",
            (camera, a, b), fetch=True)
        keys = {"zones", "min_size", "sensitivity", "persistence", "cooldown", "max_event"}
        return any(keys & set(json.loads(r[0])) for r in rows)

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
        self.store_weather(data)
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
        count = 0
        for i, hour in enumerate(hourly["time"]):
            if hour > now:                     # prévisions : non conservées
                continue
            values = [column(name)[i] for name in WEATHER_VARS]
            if all(v is None for v in values):
                continue
            temp, humidity, precip, cloud, wind = values
            self.storage._sql("INSERT OR REPLACE INTO weather VALUES (?,?,?,?,?,?)",
                              (int(hour), temp, humidity, precip, cloud, wind))
            count += 1
        return count

    def _weather_at(self, ts: float) -> dict:
        """Météo de l'heure du passage. Les précipitations d'Open-Meteo sont le
        cumul de l'heure précédant chaque horodatage : on lit donc l'heure suivante."""
        hour = int(ts // 3600) * 3600
        rows = dict((r[0], r) for r in self.storage._sql(
            "SELECT * FROM weather WHERE hour IN (?,?)", (hour, hour + 3600), fetch=True))
        cur, nxt = rows.get(hour), rows.get(hour + 3600)
        return {"temperature": _round(cur[1]) if cur else None,
                "humidite": _round(cur[2], 0) if cur else None,
                "pluie": _round(nxt[3]) if nxt else None,
                "nuages": _round(cur[4], 0) if cur else None,
                "vent": _round(cur[5]) if cur else None}

    def _weather_between(self, a: float, b: float) -> dict:
        rows = self.storage._sql("SELECT * FROM weather WHERE hour>=? AND hour<=?",
                                 (int(a // 3600) * 3600, int(b // 3600) * 3600 + 3600), fetch=True)
        if not rows:
            return {"temp_min": None, "temp_max": None, "temp_moy": None, "pluie": None,
                    "nuages": None, "vent": None}
        col = lambda i: [r[i] for r in rows if r[i] is not None]
        mean = lambda v: sum(v) / len(v) if v else None
        rain = [r[3] for r in rows[1:] if r[3] is not None]     # cumuls des heures de la nuit
        return {"temp_min": _round(min(col(1), default=None)),
                "temp_max": _round(max(col(1), default=None)), "temp_moy": _round(mean(col(1))),
                "pluie": _round(sum(rain)) if rain else None,
                "nuages": _round(mean(col(4)), 0), "vent": _round(mean(col(5)))}

    # --------------------------------------------------------------- tableaux
    @property
    def unit_name(self) -> str:
        return "nuit" if self.period == "night" else "jour"

    def passage_columns(self) -> list:
        return passage_columns(self.period)

    def unit_columns(self) -> list:
        return unit_columns(self.period)

    def _unit_start(self, ts: float) -> dt.datetime:
        return night_noon(ts) if self.period == "night" else day_start(ts)

    def _unit_sun(self, start: dt.datetime) -> dict:
        """Début et fin de la période d'activité (coucher/lever ou lever/coucher)
        de l'unité qui commence à `start`, plus les repères lunaires de la nuit."""
        if not self.has_site:
            return {}
        if self.period == "night":
            n = astro.night(start.timestamp(), self.lat, self.lon)
            return {"begin": n["sunset"], "end": n["sunrise"], "moon": n}
        d = astro.day(start.timestamp(), self.lat, self.lon)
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

    def _events(self, since=None, until=None, camera=None, species=None) -> list:
        """Passages retenus : hors fausses alertes ; species = « * » pour les seuls
        passages identifiés, ou la clé d'une espèce."""
        events = self.storage.list_events(camera=camera, since=since, before=until,
                                          limit=100000, include_deleted=True)
        if species == "*":
            keep = lambda e: e["tag"] not in ("", "false")
        elif species:
            keep = lambda e: e["tag"] == species
        else:
            keep = lambda e: e["tag"] != "false"
        return sorted((e for e in events if keep(e)), key=lambda e: e["start"])

    def passages(self, since=None, until=None, camera=None, species=None) -> list:
        rows, units = [], {}
        names = self._species_names()
        latin, ref_names = self._species_details()
        night = self.period == "night"
        for ev in self._events(since, until, camera, species):
            ts = ev["start"]
            local = dt.datetime.fromtimestamp(ts)
            ai, sp = ev["ai"], ev["species"]
            row = {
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
                row["nuit"] = night_noon(ts).date()
            if self.has_site:
                start = self._unit_start(ts)
                if start not in units:
                    units[start] = self._unit_sun(start)
                sun = units[start]
                rel_begin = _round((ts - sun["begin"]) / 3600, 2) if sun["begin"] else None
                rel_end = _round((sun["end"] - ts) / 3600, 2) if sun["end"] else None
                moon_alt = astro.moon_altitude(ts, self.lat, self.lon)
                row.update({
                    "periode": astro.period(ts, self.lat, self.lon),
                    "soleil_hauteur": _round(astro.sun_altitude(ts, self.lat, self.lon)),
                    "lune_eclairement": _round(astro.moon_illumination(ts), 0),
                    "lune_hauteur": _round(moon_alt),
                    "lune_visible": "oui" if moon_alt > 0 else "non",
                })
                if night:
                    row.update({"h_apres_coucher": rel_begin, "h_avant_lever": rel_end})
                else:
                    row.update({"h_apres_lever": rel_begin, "h_avant_coucher": rel_end})
            row.update(self._weather_at(ts))
            rows.append(row)
        return rows

    def units(self, since=None, until=None, camera=None, species=None) -> list:
        """Une ligne par jour (ou par nuit) et par caméra."""
        events = self._events(since, until, camera, species)
        names = self._species_names()
        cameras = [camera] if camera else list(self.names)
        first = self.storage._sql("SELECT MIN(start) FROM observation", fetch=True)[0][0]
        known = [t for t in (first, events[0]["start"] if events else None) if t]
        if not known:
            return []
        start = self._unit_start(max(min(known), since or 0))
        last = min(until or time.time(), time.time())
        by_unit, chains = {}, set()
        for ev in events:
            # Une présence coupée en plusieurs passages (6.4) compte une fois
            chain = ev["continues"] or ev["id"]
            if chain in chains:
                continue
            chains.add(chain)
            by_unit.setdefault((self._unit_start(ev["start"]), ev["camera"]), []).append(ev)

        rows = []
        while start.timestamp() <= last:
            nxt = start + dt.timedelta(days=1)
            if self.period == "day":
                nxt = dt.datetime(nxt.year, nxt.month, nxt.day)     # minuit, même au changement d'heure
            a, b = start.timestamp(), nxt.timestamp()
            sun = self._unit_sun(start)
            begin, end = sun.get("begin"), sun.get("end")
            meteo = self._weather_between(begin, end) if begin and end else {}
            for cid in cameras:
                evs = by_unit.get((start, cid), [])
                times = [e["start"] for e in evs]
                observed = self._observed(cid, a, b)
                if not times and not observed:
                    continue                      # ni passage ni observation : non listé
                hours = observed / 3600 if observed is not None else None
                counts = {}
                for e in evs:
                    label = names.get(e["tag"], e["tag"])
                    counts[label] = counts.get(label, 0) + 1
                row = {
                    self.unit_name: start.date(), "camera": self.names.get(cid, cid),
                    "observation_h": _round(hours, 2),
                    "passages": len(times),
                    "passages_par_heure": _round(len(times) / hours, 2)
                                          if hours and hours >= MIN_OBSERVATION_H else None,
                    "especes": " ; ".join(f"{k} : {v}" for k, v in
                                          sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))),
                    "premier_passage": _local_time(times[0]) if times else None,
                    "dernier_passage": _local_time(times[-1]) if times else None,
                    "reglages_modifies": "oui" if self._detection_changed(cid, a, b) else "non",
                }
                if begin and end:
                    active = self._observed(cid, begin, end)
                    row.update({
                        "observation_active_h": _round(active / 3600, 2) if active is not None else None,
                        "premier_relatif_h": _round((times[0] - begin) / 3600, 2) if times else None,
                        "dernier_relatif_h": _round((end - times[-1]) / 3600, 2) if times else None,
                        "coucher": _local_time(begin if self.period == "night" else end),
                        "lever": _local_time(end if self.period == "night" else begin),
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
            start = nxt
        return rows

    # ------------------------------------------------------------------- état
    def status(self) -> dict:
        last = self._meta("weather_last")
        grid = self._meta("weather_grid")
        until = self.storage._sql("SELECT MAX(hour) FROM weather", fetch=True)[0][0]
        coords = None
        if self.has_site:
            sent = self.sent_coordinates()
            coords = {"latitude": self.lat, "longitude": self.lon,
                      "sent_latitude": sent[0], "sent_longitude": sent[1]}
        return {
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
        today = dt.date.today().isoformat()
        if (not self.storage.nas_dir or dt.datetime.now().hour < EXPORT_HOUR
                or self._meta("nas_export_day") == today):
            return
        files = export.csv_files(self)
        self.storage.write_nas_files({f"statistiques/{name}": data for name, data in files.items()})
        self._set_meta("nas_export_day", today)
        log.info("données d'activité copiées sur le NAS (statistiques/)")

    def run(self):
        next_weather = 0.0
        while True:
            try:
                self._track()
            except Exception:                  # noqa: BLE001
                log.exception("relevé d'observation impossible")
            if self.weather_enabled and time.time() >= next_weather:
                try:
                    self.fetch_weather()
                    self.weather_error = ""
                    next_weather = time.time() + WEATHER_INTERVAL
                except (urllib.error.URLError, OSError, KeyError, ValueError) as exc:
                    self.weather_error = f"météo indisponible : {exc}"
                    log.warning("%s", self.weather_error)
                    next_weather = time.time() + 1800      # nouvel essai dans 30 min
            try:
                self._daily_export()
            except Exception as exc:           # noqa: BLE001 — NAS absent, etc.
                log.debug("copie des données sur le NAS reportée : %s", exc)
            time.sleep(TICK)
