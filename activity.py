# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Les contributeurs de rtsp-web
"""Calculs d'activité sur des intervalles UTC semi-ouverts [début, fin[."""
import datetime as dt
import json
import math
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict

import astro
from species import DEFAULT_SPECIES, REFERENCE_SPECIES, activity_groups

GROUPS = {"oiseaux": "Oiseaux", "rongeurs": "Rongeurs", "autres": "Autres",
          "non_identifies": "Non identifiés"}
PHASES = ("jour", "matin", "soir", "nuit")


def rate(count, seconds, quality):
    """Calcul avant arrondi, y compris pour les fenêtres de moins de 15 minutes."""
    if seconds and quality in ("complète", "historique"):
        return round(count * 360000 / seconds, 2)
    return None


def daily_series(samples):
    """Regrouper les caméras et sites par date locale avant tout arrondi."""
    days = defaultdict(list)
    for date, count, seconds, quality, covered, finished in samples:
        days[date].append((count, seconds, quality, covered, finished))

    series = []
    for date, parts in sorted(days.items()):
        count = sum(n for n, *_ in parts)
        seconds = sum(s or 0 for _, s, *_ in parts)
        reliable = all(q in ("complète", "historique") and covered
                       for _, _, q, covered, _ in parts)
        finished = all(part[-1] for part in parts)
        point = dict(date=date.isoformat(), count=count if count or seconds else None,
                     seconds=seconds if any(p[1] is not None for p in parts) else None,
                     rate=rate(count, seconds, "complète") if reliable else None,
                     historical=any(p[2] == "historique" for p in parts),
                     finished=finished, mean=None, trend=None)
        series.append(point)
        # Sept dates civiles consécutives, même lors d'un changement d'heure.
        window = series[-7:]
        if (len(window) == 7 and window[0]["date"] == (date - dt.timedelta(days=6)).isoformat()
                and all(p["finished"] and p["rate"] is not None for p in window)):
            visits = sum(p["count"] for p in window)
            point["mean"] = round(visits / 7, 2)
            point["trend"] = rate(visits, sum(p["seconds"] for p in window), "complète")
    return series


# Bornes inférieures incluses. La pluie distingue le cumul nul du cumul positif.
CONDITIONS = {
    "pluie": ("Pluie", (), ("Sans pluie", "Avec pluie")),
    "temperature": ("Température", (0, 5, 10, 15, 20, 25),
                    ("< 0 °C", "0 à < 5 °C", "5 à < 10 °C", "10 à < 15 °C",
                     "15 à < 20 °C", "20 à < 25 °C", "≥ 25 °C")),
    "nuages": ("Couverture nuageuse", (25, 50, 75),
               ("< 25 %", "25 à < 50 %", "50 à < 75 %", "≥ 75 %")),
    "vent": ("Vent", (5, 15, 30), ("< 5 km/h", "5 à < 15 km/h", "15 à < 30 km/h", "≥ 30 km/h")),
    "humidite": ("Humidité relative", (40, 60, 80),
                 ("< 40 %", "40 à < 60 %", "60 à < 80 %", "≥ 80 %")),
    "lune": ("Lune pendant la nuit", (25, 50, 75),
             ("Couchée", "Levée · < 25 %", "Levée · 25 à < 50 %", "Levée · 50 à < 75 %", "Levée · ≥ 75 %")),
}


def conditions(stats, events, timelines, since, until):
    """Comparer chaque facteur sur ses propres heures de surveillance exploitables."""
    result = {key: dict(title=title, seconds=0., groups=[
        dict(label=label, count=0, seconds=0.) for label in labels])
        for key, (title, _, labels) in CONDITIONS.items()}

    def add(key, index, seconds, count):
        group = result[key]["groups"][index]
        group["seconds"] += seconds
        group["count"] += count
        result[key]["seconds"] += seconds

    times = defaultdict(list)
    for event in events:
        times[event["camera"]].append(event["start"])
    # Parcourir uniquement les heures avec surveillance, même pour une longue sélection.
    hours = set()
    for timeline in timelines.values():
        for start, end in zip(timeline.observed.starts, timeline.observed.ends):
            hours.update(range(int(max(start, since) // 3600), math.ceil(min(end, until) / 3600)))
    for hour in sorted(hours):
        a, stop = max(since, hour * 3600), min(until, (hour + 1) * 3600)
        while a < stop:
            site = stats.site_at(a)
            b = next((s.start for s in stats.sites[1:] if a < s.start < stop), stop)
            weather = stats.weather_hour(a)
            phases = None
            for cid, timeline in timelines.items():
                seconds, quality = timeline.coverage(a, b)
                if quality != "complète" or not seconds:
                    continue
                stamps = times[cid]
                visits = stamps[bisect_left(stamps, a):bisect_left(stamps, b)]
                if any(ts not in timeline.observed for ts in visits):
                    continue
                for key, value in weather.items():
                    if value is not None:
                        index = int(value > 0) if key == "pluie" else bisect_right(CONDITIONS[key][1], value)
                        add(key, index, seconds, len(visits))
                if site.lat is None:
                    continue
                if phases is None:
                    phases = list(astro.phases(a, b, site.lat, site.lon))
                for start, end, phase, up in phases:
                    if phase == "jour":
                        continue
                    duration = timeline.observed.seconds(start, end)
                    if duration:
                        index = 0
                        if up:
                            light = astro.moon_illumination((start + end) / 2)
                            index = 1 + bisect_right(CONDITIONS["lune"][1], light)
                        add("lune", index, duration, bisect_left(visits, end) - bisect_left(visits, start))
            a = b
    for factor in result.values():
        for group in factor["groups"]:
            group["rate"] = rate(group["count"], group["seconds"], "complète")
        factor["peak"] = max(g["rate"] or 0 for g in factor["groups"])
    return result


class Intervals:
    """Union triée des intervalles pour éviter les doubles comptes et les parcours répétés."""
    def __init__(self, rows):
        self.starts, self.ends = [], []
        for start, end in rows:
            if end <= start:
                continue
            if self.ends and start <= self.ends[-1]:
                self.ends[-1] = max(end, self.ends[-1])
            else:
                self.starts.append(start)
                self.ends.append(end)

    def __contains__(self, ts):
        index = bisect_right(self.starts, ts) - 1
        return index >= 0 and ts < self.ends[index]

    def seconds(self, a, b):
        first = bisect_right(self.ends, a)
        last = bisect_left(self.starts, b)
        return sum((min(self.ends[i], b) - max(self.starts[i], a)
                    for i in range(first, last)), 0.)


class Timeline:
    """Les arrêts connus et les trous du journal ont des significations distinctes."""
    def __init__(self, storage, camera, start, end):
        rows = storage._sql("""
            SELECT start,end,0 FROM observation WHERE camera=? AND end>? AND start<?
            UNION ALL
            SELECT start,end,1 FROM camera_state WHERE camera=? AND end>? AND start<?
            ORDER BY start""", (camera, start, end) * 2, fetch=True)
        self.observed = Intervals((s, e) for s, e, state in rows if not state)
        self.known = Intervals((s, e) for s, e, state in rows if state)

        keys = {"mode", "zones", "min_size", "sensitivity", "persistence", "cooldown", "max_event"}
        changes = storage._sql(
            "SELECT ts,changes FROM settings_log WHERE camera=? AND ts>=? AND ts<? ORDER BY ts",
            (camera, start, end), fetch=True)
        self.changes = [ts for ts, data in changes if keys.intersection(json.loads(data))]

    def changed(self, a, b):
        return bisect_left(self.changes, a) < bisect_left(self.changes, b)

    def coverage(self, a, b):
        seconds = self.observed.seconds(a, b)
        known = self.known.seconds(a, b)
        if not known:
            return (seconds, "historique") if seconds else (None, "inconnue")
        return seconds, "complète" if known >= b - a - 1e-6 else "partielle"

    def exposure(self, phases):
        durations = dict.fromkeys(PHASES, 0.)
        moon = 0.
        for start, end, phase, up in phases:
            duration = self.observed.seconds(start, end)
            durations[phase] += duration
            if up:
                moon += duration
        row = {f"{key}_s": round(value, 6) for key, value in durations.items()}
        row["lune_levee_s"] = round(moon, 6)
        return row


def columns(labels):
    cols = [
        ("site", "Site", 3, "Site en vigueur. Un déplacement scinde l’heure en deux lignes."),
        ("camera", "Caméra", 3, "Nom de la caméra."),
        ("camera_id", "Identifiant caméra", 4, "Clé stable de la caméra, même si deux noms sont identiques."),
        ("debut_utc", "Début UTC", 4.5, "Début inclus de la fenêtre, en UTC."),
        ("fin_utc", "Fin UTC", 4.5, "Fin exclue. Les bornes tiennent compte de la période demandée."),
        ("date", "Date locale", 3, "Date du début dans le fuseau du site."),
        ("heure", "Heure locale", 3, "Début local de la tranche horaire UTC."),
        ("decalage_utc", "Décalage UTC", 3, "Permet de distinguer les heures locales répétées."),
        ("reglages_modifies", "Réglages modifiés", 4, "Mode, zones ou seuils modifiés pendant la fenêtre."),
        ("couverture", "Couverture", 3, "Qualité du journal, comme dans la synthèse par jour ou nuit."),
        ("observation_s", "Observation (s)", 3.5, "Durée réellement surveillée. Vide si inconnue."),
        ("jour_s", "Jour (s)", 3, "Surveillance avec le soleil à −0,833° ou plus."),
        ("matin_s", "Crépuscule matin (s)", 4, "Soleil montant, de −12° inclus à −0,833° exclu."),
        ("soir_s", "Crépuscule soir (s)", 4, "Soleil descendant, de −0,833° exclu à −12° inclus."),
        ("nuit_s", "Nuit profonde (s)", 4, "Soleil sous −12°. Les quatre durées s’additionnent."),
        ("lune_levee_s", "Lune levée (s)", 3.5, "Surveillance avec la lune au-dessus de 0°, jour compris."),
        ("repere_utc", "Repère UTC", 4.5, "Milieu de la fenêtre, utilisé pour les hauteurs et délais."),
        ("lever", "Lever", 2.5, "Heure locale du lever du soleil de cette date."),
        ("coucher", "Coucher", 2.5, "Heure locale du coucher du soleil de cette date."),
        ("soleil_hauteur", "Soleil (°)", 3, "Hauteur au repère. Les durées utilisent les transitions réelles."),
        ("h_apres_lever", "Après le lever (h)", 4, "Du lever au repère. Négatif avant le lever."),
        ("h_avant_coucher", "Avant le coucher (h)", 4, "Du repère au coucher. Négatif après le coucher."),
        ("lune_hauteur", "Lune (°)", 3, "Hauteur de la lune au repère."),
        ("lune_eclairement", "Lune éclairée (%)", 4, "Fraction éclairée du disque au repère."),
        ("meteo", "Météo", 3, "Complète, partielle ou absente selon les cinq variables disponibles."),
        ("temperature", "Température (°C)", 4, "Température à 2 m au début de l’heure UTC."),
        ("pluie", "Pluie (mm)", 3, "Cumul de l’heure UTC entière, horodaté à l’heure suivante, même si la fenêtre est partielle."),
        ("vent", "Vent (km/h)", 3, "Vitesse à 10 m."),
        ("humidite", "Humidité (%)", 3, "Humidité relative à 2 m."),
        ("nuages", "Nuages (%)", 3, "Nébulosité."),
        ("passages", "Passages", 3, "Débuts de présences retenues. Sans surveillance connue, seuls les passages attestés figurent."),
        ("passages_100h", "Passages / 100 h", 4, "100 × passages / heures surveillées. Vide si arrêt, couverture partielle ou inconnue."),
    ]
    for key, label in GROUPS.items():
        cols.append((key, label, 3.5, "Nombre de passages retenus dans le groupe."))
        cols.append((key + "_100h", label + " / 100 h", 4.5, "Même durée surveillée que pour le total."))
    for key, name in labels.items():
        cols.append(("espece_" + key, "Espèce · " + name, 5, "Passages attribués à cette espèce retenue."))
    return cols


def _utc(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).isoformat().replace("+00:00", "Z")


def _sky(site, a, b, days):
    mid = (a + b) / 2
    local = dt.datetime.fromtimestamp(mid, site.zone)
    midnight = dt.datetime.combine(local.date(), dt.time(), tzinfo=site.zone)
    key = site.id, local.date()
    if key not in days:
        days[key] = astro.day(midnight.timestamp(), site.lat, site.lon)
    rise, setting = days[key]["sunrise"], days[key]["sunset"]

    def clock(ts):
        return dt.datetime.fromtimestamp(ts, site.zone).time().replace(microsecond=0) if ts else None

    return {"lever": clock(rise), "coucher": clock(setting),
            "h_apres_lever": round((mid - rise) / 3600, 3) if rise else None,
            "h_avant_coucher": round((setting - mid) / 3600, 3) if setting else None,
            "soleil_hauteur": round(astro.sun_altitude(mid, site.lat, site.lon), 2),
            "lune_hauteur": round(astro.moon_altitude(mid, site.lat, site.lon), 2),
            "lune_eclairement": round(astro.moon_illumination(mid), 1)}


class Hourly:
    """Une série chronologique indépendante de la présentation jour/nuit."""
    def __init__(self, stats, events, since, until, camera, species):
        self.stats = stats
        self.cameras = [camera] if camera else list(stats.names)
        if since is None:
            first = stats.first_record()
            since = stats._unit_start(first).timestamp() if first is not None else until
        self.since, self.until = since, until
        self.timelines = {cid: Timeline(stats.storage, cid, since, until) for cid in self.cameras}
        catalogue = {k: (n, g, lat) for k, n, g, lat, _ in DEFAULT_SPECIES + REFERENCE_SPECIES}
        if stats.species:
            catalogue.update({s["key"]: (s["name"], s["group"], s["latin"]) for s in stats.species.list()})
        self.groups = activity_groups((k, g, lat) for k, (_, g, lat) in catalogue.items())
        self.counts = defaultdict(Counter)
        self.outside = defaultdict(set)
        keys = {species} if species and species != "*" else set()
        for event in events:
            ts, tag = event["start"], event["tag"]
            cid = event["camera"]
            if cid not in self.timelines:
                continue
            key = stats.site_at(ts).id, cid, int(ts // 3600)
            self.counts[key][tag] += 1
            if ts not in self.timelines[cid].observed:
                self.outside[key].add(self.groups.get(tag, "autres"))
            if tag:
                keys.add(tag)
        self.labels = {key: catalogue[key][0] if key in catalogue else key for key in sorted(keys)}
        self.columns = columns(self.labels)

    def rows(self):
        stats = self.stats
        days = {}
        a = self.since
        while a < self.until:
            hour = int(a // 3600)
            site = stats.site_at(a)
            change = next((s.start for s in stats.sites[1:] if s.start > a), self.until)
            b = min((hour + 1) * 3600, self.until, change)
            local = dt.datetime.fromtimestamp(a, site.zone)
            offset = (local if site.zone else local.astimezone()).strftime("%z")
            weather = stats._weather_at(a)
            available = sum(value is not None for value in weather.values())
            common = {"site": site.name, "debut_utc": _utc(a), "fin_utc": _utc(b),
                      "date": local.date(), "heure": local.time().replace(microsecond=0),
                      "decalage_utc": offset[:3] + ":" + offset[3:], "repere_utc": _utc((a + b) / 2),
                      "meteo": "complète" if available == 5 else "partielle" if available else "absente",
                      **weather}
            phases = None
            if site.lat is not None:
                common.update(_sky(site, a, b, days))
            for cid, timeline in self.timelines.items():
                seconds, quality = timeline.coverage(a, b)
                changed = timeline.changed(a, b)
                row = {**common, "camera": stats.names.get(cid, cid), "camera_id": cid,
                       "couverture": quality,
                       "reglages_modifies": "oui" if changed else "non",
                       "observation_s": round(seconds, 6) if seconds is not None else None}
                if seconds is not None and site.lat is not None:
                    if phases is None:
                        phases = list(astro.phases(a, b, site.lat, site.lon))
                    row.update(timeline.exposure(phases))
                bucket = site.id, cid, hour
                counts = self.counts.get(bucket, Counter())
                outside = self.outside.get(bucket, ())
                total = sum(counts.values())
                row["passages"] = total if total or seconds else None
                row["passages_100h"] = None if outside else rate(total, seconds, quality)
                groups = Counter()
                for key, count in counts.items():
                    groups[self.groups.get(key, "autres")] += count
                for key in GROUPS:
                    row[key] = groups[key] if seconds or groups[key] else None
                    row[key + "_100h"] = None if key in outside else rate(groups[key], seconds, quality)
                for key in self.labels:
                    row["espece_" + key] = counts[key] if seconds or counts[key] else None
                yield row
            a = b
