# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Les contributeurs de rtsp-web
"""Synthèses du lever au coucher et du coucher au lever suivant."""
import datetime as dt
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

import activity
import astro

if TYPE_CHECKING:
    from stats import Site

DAY = {"debut": "Deux premières heures", "milieu": "Milieu du jour", "fin": "Deux dernières heures"}
NIGHT = {"soir": "Crépuscule du soir", "nuit": "Nuit profonde", "matin": "Crépuscule du matin",
         "levee": "Lune levée", "couchee": "Lune couchée",
         "nuit_levee": "Nuit profonde, lune levée", "nuit_couchee": "Nuit profonde, lune couchée"}
WEATHER = {"temperature": "Température moyenne (°C)", "pluie": "Pluie estimée (mm)",
           "vent": "Vent moyen (km/h)", "humidite": "Humidité moyenne (%)",
           "nuages": "Nébulosité moyenne (%)"}


@dataclass(frozen=True)
class Period:
    site: "Site"
    date: dt.date
    start: float
    end: float
    a: float
    b: float

    def windows(self, night):
        if not night:
            # Sur les jours de moins de quatre heures les deux fenêtres se chevauchent.
            left, right = self.start + 7200, self.end - 7200
            bounds = [(self.a, min(left, self.b)), (max(left, self.a), min(right, self.b)),
                      (max(right, self.a), self.b)]
            return {k: [(a, b)] if a < b else [] for k, (a, b) in zip(DAY, bounds)}
        result = {k: [] for k in NIGHT}
        for a, b, phase, up in astro.phases(self.a, self.b, self.site.lat, self.site.lon):
            moon = "levee" if up else "couchee"
            result[moon].append((a, b))
            # Les bornes du cycle priment sur les écarts numériques de dichotomie.
            if phase == "jour":
                phase = "soir" if a == self.start else "matin"
            result[phase].append((a, b))
            if phase == "nuit":
                result["nuit_" + moon].append((a, b))
        return result


def periods(hourly):
    """Inclure la fin de la nuit précédente et découper aux changements de site."""
    sites = hourly.stats.sites
    delta = dt.timedelta(days=1)
    for i, site in enumerate(sites):
        first = max(hourly.since, site.start) if i else hourly.since
        last = min(hourly.until, sites[i + 1].start) if i + 1 < len(sites) else hourly.until
        if site.lat is None or first >= last:
            continue
        # Une date locale de marge de chaque côté pour conserver les deux
        # cycles tronqués. Les jours de changement d’heure font 23 ou 25 h.
        first_date = dt.datetime.fromtimestamp(first, site.zone).date()
        last_date = dt.datetime.fromtimestamp(last, site.zone).date()
        start = dt.datetime.combine(first_date - delta, dt.time(), tzinfo=site.zone)
        end = dt.datetime.combine(last_date + 2 * delta, dt.time(), tzinfo=site.zone)
        for rise_or_set, next_edge, is_night in astro.solar_cycles(
                start.timestamp(), end.timestamp(), site.lat, site.lon):
            if rise_or_set >= last or next_edge <= first:
                continue
            date = dt.datetime.fromtimestamp(rise_or_set, site.zone).date()
            yield is_night, Period(site, date, rise_or_set, next_edge, max(rise_or_set, first), min(next_edge, last))


def _weather_hours(stats, period):
    a = period.a
    while a < period.b:
        b = min(period.b, (int(a // 3600) + 1) * 3600)
        yield a, b, stats.weather_hour(a)
        a = b


def weather(hours, prefix, observed=None):
    """Pondérer les moyennes et répartir le cumul de pluie sur l’heure UTC."""
    totals = Counter()
    missing = set()
    duration = 0.
    available = False
    for a, b, values in hours:
        seconds = b - a if observed is None else observed.seconds(a, b)
        if not seconds:
            continue
        duration += seconds
        for key in WEATHER:
            value = values[key]
            if value is None:
                missing.add(key)
            else:
                available = True
                totals[key] += value * seconds
    if not duration:
        return {}
    result = {prefix + "meteo": "absente" if not available else "partielle" if missing else "complète"}
    for key in WEATHER:
        if key not in missing:
            result[prefix + key] = round(totals[key] / (3600 if key == "pluie" else duration), 3)
    return result


def _coverage(timeline, intervals):
    """Ne considérer que les secondes appartenant à la condition étudiée."""
    if not intervals:
        return 0., None
    # Un lever de lune ne doit pas découper le journal du crépuscule, ni inversement.
    merged = activity.Intervals(intervals)
    parts = [timeline.coverage(a, b) for a, b in zip(merged.starts, merged.ends)]
    qualities = {quality for _, quality in parts}
    if qualities == {"inconnue"}:
        return None, "inconnue"
    quality = qualities.pop() if len(qualities) == 1 else "partielle"
    return sum(seconds or 0. for seconds, _ in parts), quality


def _counts(hourly, timeline, events, intervals, prefix=""):
    seconds, quality = _coverage(timeline, intervals)
    total = len(events)
    tags, groups, outside = Counter(), Counter(), set()
    for ts, tag in events:
        group = hourly.groups.get(tag, "autres")
        tags[tag] += 1
        groups[group] += 1
        if ts not in timeline.observed:
            outside.add(group)
    duration = prefix + "s" if prefix else "observation_s"
    row = {duration: round(seconds, 6) if seconds is not None else None,
           prefix + "passages": total if total or seconds else None,
           prefix + "passages_100h": None if outside else activity.rate(total, seconds, quality)}
    for group in activity.GROUPS:
        count = groups[group]
        row[prefix + group] = count if count or seconds else None
        if not prefix:
            row[group + "_100h"] = None if group in outside else activity.rate(count, seconds, quality)
    for key in hourly.labels:
        row[prefix + "espece_" + key] = tags[key] if tags[key] or seconds else None
    if not prefix:
        row["couverture"] = quality
    return row


def _timing(period, events, prefix=""):
    if not events:
        return {}
    first, last = events[0][0], events[-1][0]

    def local(ts):
        return dt.datetime.fromtimestamp(ts, period.site.zone).isoformat(timespec="seconds")

    return {prefix + "premier": local(first), prefix + "dernier": local(last),
            prefix + "apres_h": round((first - period.start) / 3600, 4),
            prefix + "avant_h": round((period.end - last) / 3600, 4)}


def rows(hourly, presences, night, cycles=None):
    # Les présences sont déjà triées et dédoublonnées avant filtrage par période.
    by_camera = defaultdict(list)
    for ev in presences:
        by_camera[ev["camera"]].append((ev["start"], ev["tag"]))
    if cycles is None:
        cycles = (period for is_night, period in periods(hourly) if is_night == night)
    for period in cycles:
        site, a, b = period.site, period.a, period.b
        windows = period.windows(night)
        hours = list(_weather_hours(hourly.stats, period))
        common = {"date": period.date, "site": site.name,
                  "debut_utc": activity._utc(a), "fin_utc": activity._utc(b),
                  "partielle": "oui" if a > period.start or b < period.end else "non",
                  "duree_s": round(period.end - period.start, 6),
                  "fenetre_s": round(b - a, 6), **weather(hours, "periode_")}
        for key, ts in (("debut_local", period.start), ("fin_locale", period.end)):
            common[key] = dt.datetime.fromtimestamp(ts, site.zone).isoformat(timespec="seconds")
        for cid, timeline in hourly.timelines.items():
            source = by_camera[cid]
            events = source[bisect_left(source, (a,)):bisect_left(source, (b,))]
            row = {**common, "camera_id": cid, "camera": hourly.stats.names.get(cid, cid),
                   "reglages_modifies": "oui" if timeline.changed(a, b) else "non",
                   **_counts(hourly, timeline, events, [(a, b)]), **_timing(period, events),
                   **weather(hours, "surveillance_", timeline.observed)}
            if row["observation_s"] is not None:
                row["surveillance_pct"] = round(100 * row["observation_s"] / (b - a), 2)
            for key in hourly.labels:
                selected = [event for event in events if event[1] == key]
                row.update(_timing(period, selected, "espece_" + key + "_"))
            for key, intervals in windows.items():
                selected = [event for event in events if any(x <= event[0] < y for x, y in intervals)]
                row.update(_counts(hourly, timeline, selected, intervals, key + "_"))
            yield row


def columns(labels, night):
    begin, end = ("coucher", "lever") if night else ("lever", "coucher")
    cols = []

    def add(key, name, desc, width=4):
        cols.append((key, name, width, desc))

    add("date", "Date", "Date locale du " + begin + " du soleil.")
    add("site", "Site", "Site en vigueur sur la fenêtre.")
    add("camera", "Caméra", "Nom de la caméra.")
    add("camera_id", "Identifiant caméra", "Clé de la caméra.")
    add("debut_local", begin.capitalize(), "Début naturel du cycle en heure locale avec décalage UTC.", 6)
    add("fin_locale", end.capitalize(), "Fin naturelle du cycle en heure locale avec décalage UTC.", 6)
    add("debut_utc", "Début retenu UTC", "Borne incluse après découpage de la période.", 6)
    add("fin_utc", "Fin retenue UTC", "Borne exclue après découpage de la période.", 6)
    add("partielle", "Période partielle", "Oui si les dates, le moment de l’export ou un changement de site tronquent le cycle.")
    add("duree_s", "Cycle (s)", "Durée du cycle naturel complet.")
    add("fenetre_s", "Fenêtre (s)", "Durée incluse dans l’export.")
    add("couverture", "Couverture", "Qualité du journal sur la fenêtre retenue.")
    add("reglages_modifies", "Réglages modifiés", "Changement du mode, des zones ou des seuils.")
    add("surveillance_pct", "Part surveillée (%)", "Durée surveillée rapportée à la fenêtre incluse.")

    def timing(prefix, title):
        add(prefix + "premier", title + "Premier", "Premier passage de la fenêtre en heure locale.", 6)
        add(prefix + "dernier", title + "Dernier", "Dernier passage de la fenêtre en heure locale.", 6)
        add(prefix + "apres_h", title + "Après le " + begin + " (h)", "Du " + begin + " au premier passage.", 5)
        add(prefix + "avant_h", title + "Avant le " + end + " (h)", "Du dernier passage au " + end + ".", 5)

    def counts(prefix, title):
        add(prefix + "s" if prefix else "observation_s", title + "Observation (s)", "Secondes réellement surveillées.", 5)
        add(prefix + "passages", title + "Passages", "Présences commençant dans cette fenêtre.", 5)
        add(prefix + "passages_100h", title + "Passages / 100 h", "Taux rapporté aux seules secondes surveillées de cette fenêtre.", 6)
        for group, name in activity.GROUPS.items():
            add(prefix + group, title + name, "Passages du groupe dans cette fenêtre.", 5)
            if not prefix:
                add(group + "_100h", name + " / 100 h", "Taux du groupe pour la période retenue.", 5)
        for key, name in labels.items():
            add(prefix + "espece_" + key, title + "Espèce · " + name, "Passages de cette espèce dans la fenêtre.", 6)

    counts("", "")
    timing("", "")
    for prefix, title in (("periode_", "Période · "), ("surveillance_", "Surveillance · ")):
        add(prefix + "meteo", title + "Météo", "Disponibilité sur la durée correspondante.", 5)
        for key, label in WEATHER.items():
            add(prefix + key, title + label, "Moyenne pondérée ou cumul estimé sur la durée correspondante.", 6)
    for key, name in labels.items():
        timing("espece_" + key + "_", name + " · ")
    for key, name in (NIGHT if night else DAY).items():
        counts(key + "_", name + " · ")
    return cols
