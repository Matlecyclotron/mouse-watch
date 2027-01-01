# SPDX-License-Identifier: GPL-3.0-or-later
"""Moteur horaire et exports. Base temporaire, sans caméra ni réseau."""
import csv
import datetime as dt
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

import activity
import astro
import export
from app import create_app
from settings import SettingsStore
from species import SpeciesStore
from stats import Stats, WEATHER_VARS
from storage import Storage


class ActivityFixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name)
        self.db = Storage(None, path / "photos", path)
        self.addCleanup(self.db._db.close)
        self.species = SpeciesStore(self.db)
        self.settings = SettingsStore(path / "settings.json", ["a", "b"])
        self.stats = Stats(self.db, self.settings, {}, {"a": "A", "b": "B"},
                           dict(timezone="Europe/Paris", latitude=47.5, longitude=-2.),
                           species=self.species)
        self.t = self.stats.boundary(dt.date(2026, 1, 2), 0)

    def state(self, a, b, state="record", camera="a"):
        ids = self.db.save_state(camera, state, a, None, False)
        self.db.save_state(camera, state, b, ids, True)

    def event(self, eid, ts, tag="", root="", source="ai", deleted=False):
        self.db._sql("""INSERT INTO events(id,camera,start,end,size,rel,location,tag,
                     continues,tag_source,deleted) VALUES (?,'a',?,?,1,'','pending',?,?,?,?)""",
                     (eid, ts, ts + 1, tag, root, source, deleted))

    def hours(self, start, end, **kwargs):
        return list(self.stats.hourly(start, end, **kwargs).rows())

    def populate(self, days):
        start = self.t
        end = start + days * 86400
        for camera in ("a", "b"):
            self.state(start, end, camera=camera)
        self.db.save_weather((h, 12, 72, 0.1, 45, 10, 1, "test")
                             for h in range(int(start), int(end) + 1, 3600))
        with self.db._db as db:
            db.executemany("""INSERT INTO events(id,camera,start,end,size,rel,location,tag,tag_source)
                              VALUES (?,?,?,?,1,'','pending',?,'ai')""",
                           ((str(i), "ab"[i % 2], h, h + 1, ("souris", "oiseau", "rougegorge")[i % 3])
                            for i, h in enumerate(range(int(start), int(end), 1800))))
        return dict(since=start, until=end)



class Dashboard(ActivityFixture):
    def client(self):
        app = create_app(dict(cfg={"cameras": [{"id": "a"}, {"id": "b"}]}, manager=None,
                              settings=self.settings, storage=self.db, detectors={}, recorder=None,
                              stats=self.stats, species=self.species, analyzer=None))
        app.testing = True
        return app.test_client()

    def test_cumul_et_filtres(self):
        period = self.populate(7)
        data = self.stats.dashboard(**period)
        self.assertEqual((data["count"], data["seconds"], data["rate"]), (336, 336 * 3600, 100))
        self.assertEqual(len(data["rows"]), 14)
        data = self.stats.dashboard(**period, camera="a", species="souris")
        self.assertEqual(data["count"], 56)
        self.assertEqual(data["rate"], 33.33)
        self.assertEqual(sum(r["passages"] for r in data["rows"]), data["count"])

    def test_tendance_ponderee(self):
        day = 86400
        # Six jours entiers, puis une seule heure suivie de 23 h d'arrêt.
        self.state(self.t, self.t + 6 * day + 3600)
        self.state(self.t + 6 * day + 3600, self.t + 7 * day, "off")
        self.event("unique", self.t + 6 * day + 5, "souris")
        points = self.stats.dashboard(self.t, self.t + 7 * day, "a")["series"]
        self.assertEqual(len(points), 7)
        self.assertTrue(all(p["trend"] is None for p in points[:6]))
        self.assertEqual(points[0]["rate"], 0)
        self.assertEqual(points[-1]["rate"], 100)
        self.assertEqual(points[-1]["trend"], round(100 / 145, 2))
        self.assertEqual(points[-1]["mean"], round(1 / 7, 2))

    def test_interruption_et_reprise_de_la_tendance(self):
        day = 86400
        self.state(self.t, self.t + 7 * day)
        self.state(self.t + 8 * day, self.t + 16 * day)
        points = self.stats.dashboard(self.t, self.t + 15.5 * day, "a")["series"]
        self.assertEqual(points[6]["trend"], 0)
        self.assertIsNone(points[7]["count"])
        self.assertTrue(all(p["trend"] is None for p in points[7:14]))
        self.assertEqual(points[14]["trend"], 0)
        self.assertFalse(points[-1]["finished"])
        self.assertIsNone(points[-1]["trend"])

    def test_serie_filtree_et_cameras(self):
        period = self.populate(8)
        points = self.stats.dashboard(**period, species="souris")["series"]
        self.assertEqual(points[-1]["seconds"], 48 * 3600)
        self.assertEqual(points[-1]["mean"], 16)
        self.assertEqual(points[-1]["trend"], 33.33)
        self.db.tag_by_user("0", "false")
        points = self.stats.dashboard(**period, camera="a", species="souris")["series"]
        self.assertEqual(points[0]["count"], 7)
        self.assertEqual(points[-1]["mean"], 8)

    def test_serie_nuit_heure_ete(self):
        self.stats.period = "night"
        a = self.stats.boundary(dt.date(2026, 3, 28), 12)
        b = self.stats.boundary(dt.date(2026, 3, 29), 12)
        self.state(a, b)
        self.event("apres_minuit", a + 13 * 3600, "souris")
        point, = self.stats.dashboard(a, b, "a")["series"]
        self.assertEqual(point["date"], "2026-03-28")
        self.assertEqual(point["seconds"], 23 * 3600)
        self.assertEqual(point["rate"], round(100 / 23, 2))

    def test_actogramme_filtres_et_soleil(self):
        period = self.populate(2)
        data = self.stats.dashboard(**period, camera="b", species="souris")
        self.assertEqual(len(data["actogram"]), 2)
        for day, row in zip(data["actogram"], data["rows"]):
            self.assertEqual(day["rise"], str(row["lever"]))
            self.assertEqual(day["setting"], str(row["coucher"]))
            self.assertEqual(len(day["visits"]), row["passages"])
            self.assertTrue(all(v["camera"] == "B" and v["label"] == "Souris, mulot"
                                for v in day["visits"]))
        self.assertTrue(data["actogram"][0]["observed"])

    def test_actogramme_nuit_heure_hiver(self):
        self.stats.period = "night"
        a = self.stats.boundary(dt.date(2026, 10, 24), 12)
        b = self.stats.boundary(dt.date(2026, 10, 25), 12)
        self.state(a, b)
        self.event("ete", a + 14.5 * 3600, "souris")
        self.event("hiver", a + 15.5 * 3600, "souris")
        data = self.stats.dashboard(a, b, "a")
        night, = data["actogram"]
        self.assertEqual(night["date"], "2026-10-24")
        self.assertEqual(night["rise"], str(data["rows"][0]["lever"]))
        self.assertEqual(night["setting"], str(data["rows"][0]["coucher"]))
        self.assertEqual([(v["time"], v["offset"]) for v in night["visits"]],
                         [("02:30:00", "+02:00"), ("02:30:00", "+01:00")])

    def test_actogramme_sans_coordonnees_et_lacune(self):
        from dataclasses import replace
        self.stats.sites = [replace(self.stats.site, lat=None, lon=None)]
        self.state(self.t, self.t + 86400)
        self.event("a", self.t + 100, "souris")
        first, gap = self.stats.dashboard(self.t, self.t + 172800, "a")["actogram"]
        self.assertIsNone(first["rise"])
        self.assertIsNone(first["setting"])
        self.assertEqual(len(first["visits"]), 1)
        self.assertEqual(gap["visits"], [])
        self.assertFalse(gap["observed"])

    def test_reperes_et_crepuscules(self):
        t = self.t
        self.state(t, t + 86400)
        sun = self.stats._unit_sun(self.stats._unit_start(t), self.stats.site)
        self.event("aube", sun["begin"] - 900, "rougegorge")
        self.event("soir", sun["end"] + 600, "rougegorge")
        self.event("rejet", t + 5, "false")
        data = self.stats.dashboard(t, t + 86400, "a")
        first, last = data["solar_summary"]
        self.assertEqual((first["mark"], first["offset"]), ("lever", -900))
        self.assertEqual((last["mark"], last["offset"]), ("coucher", 600))
        for edge in (first, last):
            self.assertEqual(dict(edge["phases"])["crépuscule"], 1)
        page = self.client().get("/statistiques?depuis=2026-01-02&jusqu=2026-01-02&camera=a").text
        self.assertIn("15 min avant le lever", page)
        self.assertIn("10 min après le coucher", page)

    def test_mediane_par_camera_et_filtre(self):
        t = self.t
        sun = self.stats._unit_sun(self.stats._unit_start(t), self.stats.site)
        for cid in ("a", "b"):
            self.state(t, t + 86400, camera=cid)
        self.event("a", sun["begin"] + 60, "souris")
        self.event("b", sun["begin"] + 180, "souris")
        self.db._sql("UPDATE events SET camera='b' WHERE id='b'")
        self.event("autre", t + 30, "rougegorge")
        first, last = self.stats.dashboard(t, t + 86400, species="souris")["solar_summary"]
        self.assertEqual((first["count"], first["offset"]), (2, 120))
        self.assertEqual(last["count"], 2)

    def test_synthese_solaire_incomplete(self):
        t = self.t
        self.state(t, t + 7200)
        self.event("a", t + 60, "souris")
        for end in (t + 7200, t + 86400):
            data = self.stats.dashboard(t, end, "a")
            self.assertEqual(data["solar_summary"], [])
            self.assertFalse(data["rows"][0]["solar_valid"])
            self.assertIn("first", data["rows"][0])

    def test_nuit_reperes_et_heure_hiver(self):
        self.stats.period = "night"
        a = self.stats.boundary(dt.date(2026, 10, 24), 12)
        b = self.stats.boundary(dt.date(2026, 10, 25), 12)
        self.state(a, b)
        self.event("unique", a + 15.5 * 3600, "souris")
        first, last = self.stats.dashboard(a, b, "a")["solar_summary"]
        self.assertEqual((first["mark"], last["mark"]), ("coucher", "lever"))
        sun = self.stats._unit_sun(self.stats._unit_start(a), self.stats.site)
        self.assertAlmostEqual(first["offset"] - last["offset"], sun["end"] - sun["begin"])
        self.assertEqual(dict(last["phases"])["nuit"], 1)

    def test_conditions_meteo_et_releves_absents(self):
        t = self.t
        self.state(t, t + 7200)
        self.event("a", t + 60, "souris")
        self.event("b", t + 3600, "oiseau")
        self.db.save_weather([(t, 5, 80, 14, 25, 15, 1, "test"),
                              (t + 3600, None, 60, 0, 0, 5, 1, "test"),
                              (t + 7200, None, None, 0.1, None, None, 1, "test")])
        factors = self.stats.dashboard(t, t + 7200, "a", "souris")["conditions"]
        dry, rain = factors["pluie"]["groups"]
        self.assertEqual((dry["rate"], rain["rate"]), (100, 0))
        self.assertEqual(factors["temperature"]["seconds"], 3600)
        self.assertEqual(factors["humidite"]["seconds"], 7200)
        for key, index in (("temperature", 2), ("humidite", 3), ("nuages", 1), ("vent", 2)):
            self.assertEqual(factors[key]["groups"][index]["count"], 1)
        self.assertIsNone(factors["temperature"]["groups"][0]["rate"])

    def test_conditions_lune_et_frontieres(self):
        t = self.t
        self.state(t, t + 3600)
        self.event("jour", t + 1, "oiseau")
        self.event("crepuscule", t + 900, "souris")
        self.event("nuit", t + 1800, "souris")
        phases = [(t, t + 900, "jour", True), (t + 900, t + 1800, "soir", False),
                  (t + 1800, t + 3600, "nuit", True)]
        with patch("astro.phases", return_value=phases), patch("astro.moon_illumination", return_value=50):
            moon = self.stats.dashboard(t, t + 3600, "a")["conditions"]["lune"]
        self.assertEqual(moon["seconds"], 2700)
        self.assertEqual([g["count"] for g in moon["groups"]], [1, 0, 0, 1, 0])
        self.assertEqual(moon["groups"][0]["rate"], 400)
        self.assertEqual(moon["groups"][3]["rate"], 200)

    def test_conditions_interruption_et_cameras(self):
        t = self.t
        self.state(t, t + 1800)
        self.state(t + 1800, t + 3600, "off")
        self.state(t, t + 3600, camera="b")
        self.db.save_weather([(t, 12, 50, 0, 10, 10, 1, "test")])
        self.event("a", t + 1, "souris")
        def group():
            return self.stats.dashboard(t, t + 3600)["conditions"]["vent"]["groups"][1]
        self.assertEqual(group()["rate"], 66.67)
        self.event("hors", t + 2700, "souris")
        self.assertEqual(group()["seconds"], 3600)
        self.assertEqual(group()["count"], 0)

    def test_conditions_journal_partiel_et_site_sans_position(self):
        from dataclasses import replace
        self.stats.sites = [replace(self.stats.site, lat=None, lon=None)]
        t = self.t
        self.state(t, t + 5400)
        self.db.save_weather([(t + h, 5, 60, 0, 25, 5, 1, "test") for h in (0, 3600)])
        data = self.stats.dashboard(t, t + 7200, "a")["conditions"]
        self.assertEqual(data["vent"]["seconds"], 3600)
        self.assertEqual(data["lune"]["seconds"], 0)
        page = self.client().get("/statistiques?depuis=2026-01-02&jusqu=2026-01-02").text
        self.assertIn("Aucune durée nocturne exploitable", page)
        self.assertIn("Météo et lune", page)

    def test_regroupement_suites_et_seuil(self):
        t = self.t
        self.state(t, t + 3600)
        self.event("a", t, "souris")
        self.event("suite", t + 90, "souris", root="a")
        self.event("b", t + 150, "souris")
        self.event("c", t + 210, "souris")
        self.event("d", t + 271, "souris")
        result = self.stats.dashboard(t, t + 3600, "a", gap=1)
        self.assertEqual((result["original_count"], result["count"]), (4, 2))
        self.assertEqual([v["members"] for v in result["actogram"][0]["visits"]], [3, 1])
        self.assertEqual(result["rate"], 200)
        self.assertEqual(self.stats.dashboard(t, t + 3600, "a")["count"], 4)

    def test_groupes_distincts(self):
        from dataclasses import replace
        t = self.t
        self.stats.sites.append(replace(self.stats.site, id=2, start=t + 30, name="Bois"))
        for i, tag in enumerate(["souris", "rougegorge", "souris", "", "", "oiseau", "oiseau",
                                 "autre", "autre", "false", "souris"]):
            self.event(str(i), t + i * 2, tag)
        self.db._sql("UPDATE events SET camera='b' WHERE id='10'")
        self.event("site", t + 35, "souris")
        _, presences = self.stats.export_events(gap=5)
        self.assertEqual(len(presences), 10)
        self.assertEqual(presences[0]["members"], 2)
        self.assertEqual(len(self.stats.export_events(species="souris", gap=5)[1]), 3)
        self.db.tag_by_user("2", "merle-noir")
        self.assertEqual(len(self.stats.export_events(gap=5)[1]), 11)

    def test_regroupement_minuit_et_selection(self):
        t = self.t
        self.state(t, t + 172800)
        self.event("soir", t + 86350, "souris")
        self.event("matin", t + 86410, "souris")
        data = self.stats.dashboard(t, t + 172800, "a", gap=2)
        self.assertEqual([p["count"] for p in data["series"]], [1, 0])
        self.assertEqual(self.stats.dashboard(t + 86400, t + 172800, "a", gap=2)["count"], 1)

    def test_exports_regroupes(self):
        t = self.t
        self.state(t, t + 86400)
        self.event("un", t + 43200, "souris")
        self.event("deux", t + 43300, "souris", deleted=True)
        client = self.client()
        params = "?depuis=2026-01-02&jusqu=2026-01-02&camera=a&delai=30"
        page = client.get("/statistiques" + params).text
        self.assertIn("Avant regroupement · 2", page)
        self.assertIn("Présences<strong>1</strong>", page)
        self.assertEqual(page.count("delai=30"), 2)
        with zipfile.ZipFile(io.BytesIO(client.get("/api/export" + params + "&format=csv").data)) as z:
            self.assertIn("30 min", z.read("LISEZMOI.txt").decode())
            for table in ("passages", "heures", "jours", "journees_solaires", "nuits_solaires"):
                raw = client.get("/api/export.csv" + params + "&table=" + table).data
                self.assertEqual(raw, z.read(table + ".csv"))
                rows = list(csv.DictReader(io.StringIO(raw.decode())))
                if table == "passages":
                    self.assertEqual(len(rows), 2)
                    self.assertEqual(raw, export.single_csv(self.stats, "passages"))
                else:
                    self.assertEqual(sum(int(r["passages"] or 0) for r in rows),
                                     0 if table == "nuits_solaires" else 1)
        with zipfile.ZipFile(io.BytesIO(client.get("/api/export" + params).data)) as z:
            xml = z.read("content.xml")
            self.assertIn("30 min", xml.decode())
            tables = ElementTree.fromstring(xml).findall(".//{*}table")
            self.assertEqual(len(tables[0].findall("{*}table-row")), 3)
            row = tables[2].findall("{*}table-row")[1]
            self.assertEqual("".join(row[4].itertext()), "1")
        for value in ("-1", "3.5", "abc"):
            self.assertEqual(client.get("/statistiques?delai=" + value).status_code, 400)
            self.assertEqual(client.get("/api/export?delai=" + value).status_code, 400)

    def test_segments_et_couverture(self):
        t = self.t
        self.state(t, t + 3600)
        self.event("a", t + 1, "souris", deleted=True)
        self.event("suite", t + 5, "rougegorge", root="a", source="user")
        self.event("rejet", t + 8, "false")
        result = self.stats.dashboard(t, t + 3600, "a")
        self.assertEqual(result["count"], 1)
        self.assertEqual(len(result["actogram"][0]["visits"]), 1)
        self.assertEqual(result["actogram"][0]["visits"][0]["label"], self.species.names()["rougegorge"])
        self.assertEqual(result["labels"], [(self.species.names()["rougegorge"], 1)])
        self.assertEqual(result["rate"], 100)
        self.assertIsNone(self.stats.dashboard(t, t + 7200, "a")["rate"])
        self.assertIsNone(self.stats.dashboard(t, t + 3600)["rate"])

    def test_page_de_nuit(self):
        self.stats.period = "night"
        self.state(self.t + 43200, self.t + 129600)
        self.event("nocturne", self.t + 86401, "souris")
        self.event("matin", self.t + 60, "souris")
        url = "/statistiques?depuis=2026-01-02&jusqu=2026-01-02&camera=a&retenus=souris"
        page = self.client().get(url).get_data(as_text=True)
        self.assertIn("Détail par nuit", page)
        self.assertIn("Activité par nuit", page)
        self.assertIn('id="actogram-plot" data-origin="12"', page)
        self.assertIn("actogramme.js", page)
        self.assertIn("Moyenne sur 7 nuits", page)
        self.assertIn("statistiques.js", page)
        self.assertIn("Présences<strong>1</strong>", page)
        self.assertIn("Heures surveillées<strong>24,00</strong>", page)
        self.assertIn("camera=a&amp;retenus=souris", page)
        self.assertIn("00:00:01", page)

    def test_exports_uniquement_dans_statistiques(self):
        client = self.client()
        passages = client.get("/passages").get_data(as_text=True)
        for marker in ("export-open", "export-dialog", "/api/export"):
            self.assertNotIn(marker, passages)
        for button in ("viewer-download", "viewer-download-clip", "sel-download"):
            self.assertIn(f'id="{button}"', passages)
        page = client.get("/statistiques").get_data(as_text=True)
        self.assertEqual(page.count('href="/api/export?'), 2)
        self.assertIn("format=csv", page)

    def test_vide_et_dates_invalides(self):
        client = self.client()
        self.assertIn("Aucune donnée", client.get("/statistiques").get_data(as_text=True))
        self.assertIn('role="alert"', client.get(
            "/statistiques?depuis=2026-01-03&jusqu=2026-01-02").get_data(as_text=True))
        for query in ("depuis=abc", "jusqu=9999-12-31", "retenus=inconnu"):
            self.assertEqual(client.get("/statistiques?" + query).status_code, 400)
        self.assertEqual(client.get("/statistiques?camera=absente").status_code, 404)


class Activity(ActivityFixture):
    def test_lever_et_lune(self):
        a = self.t + 8 * 3600
        self.state(a, a + 1200, "off")
        self.state(a + 1200, a + 3600)
        self.event("oiseau", a + 2100, "rougegorge")
        def sun(ts, *_):
            return astro.SUN_HORIZON + (ts - a - 2400) / 300

        with patch("astro.sun_altitude", sun), patch("astro.moon_altitude", lambda t, *_: a + 1500 - t):
            row, = self.hours(a, a + 3600, camera="a")
            self.assertEqual(self.stats.passages()[0]["periode"], "crépuscule")
        self.assertEqual(row["observation_s"], 2400)
        self.assertAlmostEqual(row["jour_s"], 1200, places=4)
        self.assertAlmostEqual(row["matin_s"], 1200, places=4)
        self.assertAlmostEqual(row["lune_levee_s"], 300, places=4)
        self.assertEqual(row["oiseaux"], 1)
        self.assertEqual(row["passages_100h"], 150)

    def test_intervalles_et_deux_cameras(self):
        a = self.t
        self.state(a, a + 2700)
        self.state(a + 2700, a + 7200, "off")
        self.event("avant", a + 7500, "souris")
        rows = self.hours(a, a + 10800)
        self.assertEqual(len(rows), 6)
        observed, stopped, unknown = rows[::2]
        self.assertEqual([observed[k] for k in ("observation_s", "passages", "passages_100h")], [2700, 0, 0])
        self.assertEqual([stopped[k] for k in ("observation_s", "passages", "passages_100h")], [0, None, None])
        self.assertEqual([unknown[k] for k in ("observation_s", "passages", "passages_100h")], [None, 1, None])
        self.assertTrue(all(r["observation_s"] is None for r in rows[1::2]))
        self.assertEqual(observed["meteo"], "absente")
        self.assertIsNone(observed["pluie"])
        self.assertEqual(activity.rate(6, 30 * 3600, "complète"), 20)
        self.assertEqual(activity.rate(1, 25 * 3600, "complète"), 4)
        self.assertIsNone(activity.rate(2, 600, "partielle"))

    def test_corrections_et_suites(self):
        t = self.t
        self.state(t - 3600, t + 3600)
        self.event("premier", t - 300, "souris", deleted=True)
        self.event("suite", t + 20, "souris", "premier")
        self.event("suivant", t + 300, "oiseau")
        self.db.tag_by_user("suite", "rougegorge")
        hours = self.hours(t - 3600, t + 3600, camera="a")
        self.assertEqual([r["oiseaux"] for r in hours], [1, 1])
        self.assertEqual([r["espece_rougegorge"] for r in hours], [1, 0])
        self.assertEqual(self.hours(t, t + 3600, camera="a", species="rougegorge")[0]["passages"], 0)
        self.assertEqual([r["passages"] for r in self.stats.units(t - 3600, t + 3600)], [1, 1])
        self.stats.period = "night"
        night, = self.stats.units(t - 3600, t + 3600)
        self.assertEqual(night["passages"], 2)
        self.db.tag_by_user("suite", "false")
        self.assertEqual(self.stats.units(t - 3600, t + 3600)[0]["passages"], 1)
        self.assertEqual(self.hours(t - 3600, t, camera="a")[0]["passages"], 0)
        self.assertEqual(len(self.stats.passages()), 1)

    def test_groupes_et_proposition_ia(self):
        t = self.t
        self.state(t, t + 86400)
        rat = self.species.add("Rat du jardin", "mammifere", "Rattus norvegicus")
        for i, key in enumerate(("oiseau", "herisson", "autre", "crocidure-musette", "", rat["key"])):
            self.event(str(i), t + i, key)
        self.db._sql("UPDATE events SET sp_state='done',sp_key='souris' WHERE id='4'")
        self.event("souris", t + 43200, "souris")
        rows = self.hours(t, t + 86400, camera="a")
        self.assertEqual([rows[0][k] for k in activity.GROUPS], [1, 1, 3, 1])
        self.assertEqual(rows[12]["rongeurs"], 1)
        self.assertNotIn("espece_souris", [c[0] for c in self.stats.hourly(t, t + 3600).columns])
        self.assertEqual(sum(r["passages"] for r in rows), 7)
        self.assertEqual(self.stats.units(t, t + 86400)[0]["passages"], 7)
        self.assertEqual(self.hours(t, t + 3600, camera="a", species="*")[0]["passages"], 5)

    def test_heures_legales_et_durees(self):
        for day, expected in [(dt.date(2026, 3, 29), 23), (dt.date(2026, 10, 25), 25)]:
            a = self.stats.boundary(day, 0)
            b = self.stats.boundary(day + dt.timedelta(days=1), 0)
            self.state(a, b)
            rows = self.hours(a, b, camera="a")
            self.assertEqual(len(rows), expected)
            self.assertEqual(len({r["debut_utc"] for r in rows}), expected)
            self.assertEqual([r["decalage_utc"] for r in rows if r["heure"].hour == 2],
                             [] if expected == 23 else ["+02:00", "+01:00"])
            self.assertEqual(sum(r["observation_s"] for r in rows), self.stats.units(a, b)[0]["observation_h"] * 3600)
            for row in rows:
                self.assertAlmostEqual(sum(row[k + "_s"] for k in activity.PHASES), 3600, places=4)
            self.assertTrue(all(sum(row[k + "_s"] for row in rows) > 0 for k in activity.PHASES))

    def test_api_et_archives(self):
        t = self.t
        self.state(t, t + 86400)
        self.event("a", t + 1, "souris")
        self.db._sql("INSERT INTO settings_log VALUES (?,?,?)", (t, "a", '{"mode":"record"}'))
        data = {"time": [t, t + 3600], **{var: [1, 2] for var in WEATHER_VARS}}
        self.stats.store_weather({"hourly": data})
        app = create_app(dict(cfg={"cameras": [{"id": "a"}]}, manager=None, settings=self.settings,
                              storage=self.db, detectors={}, recorder=None, stats=self.stats,
                              species=self.species, analyzer=None))
        app.testing = True
        url = "/api/export.csv?table=heures&camera=a&depuis=2026-01-02&jusqu=2026-01-02"
        result = app.test_client().get(url)
        self.assertEqual(result.status_code, 200)
        rows = list(csv.DictReader(io.StringIO(result.data.decode())))
        self.assertEqual(len(rows), 24)
        self.assertEqual(rows[0]["pluie"], "2.0")
        self.assertEqual(rows[0]["reglages_modifies"], "oui")
        self.assertEqual(rows[1]["meteo"], "partielle")
        filters = dict(since=t, until=t + 86400, camera="a")
        with zipfile.ZipFile(io.BytesIO(export.csv_zip(self.stats, **filters))) as z:
            self.assertEqual(z.read("heures.csv"), result.data)
        with zipfile.ZipFile(io.BytesIO(export.ods_bytes(self.stats, **filters))) as z:
            tables = ElementTree.fromstring(z.read("content.xml")).findall(".//{*}table")
            self.assertEqual(len(tables), 6)
            self.assertEqual(len(tables[1].findall("{*}table-row")), 25)
            self.assertIn("Souris, mulot", "".join(tables[1].itertext()))

    def test_changement_de_site(self):
        from dataclasses import replace

        a = self.t
        self.state(a, a + 3600)
        self.stats.sites.append(replace(self.stats.site, id=2, start=a + 900, name="Bois"))
        self.event("avant", a + 899, "oiseau")
        self.event("apres", a + 900, "souris")
        rows = self.hours(a, a + 3600, camera="a")
        self.assertEqual([r["site"] for r in rows], ["Site", "Bois"])
        self.assertEqual([r["observation_s"] for r in rows], [900, 2700])
        self.assertEqual([r["rongeurs"] for r in rows], [0, 1])
        self.assertEqual([r["passages"] for r in self.stats.units(a, a+3600)], [1, 1])

    def test_copie_quotidienne(self):
        import time

        self.db.nas_dir = self.db.local_dir
        self.addCleanup(self.db._nas.shutdown)
        end = int(time.time() // 3600) * 3600
        self.state(end - 3600, end)
        folder = Path(self.db.nas_dir) / "statistiques"
        with patch("stats.EXPORT_HOUR", 0):
            self.stats._daily_export()
            self.assertEqual({f.name for f in folder.iterdir()},
                             {"heures.csv", "jours.csv", "passages.csv", "LISEZMOI.txt",
                              "journees_solaires.csv", "nuits_solaires.csv"})
            with (folder / "heures.csv").open() as f:
                self.assertEqual(sum(float(r["observation_s"] or 0) for r in csv.DictReader(f)), 3600)
            with patch.object(self.db, "write_nas_files") as write:
                self.stats._daily_export()
                write.assert_not_called()

    def test_taux_partiel_et_courte_duree(self):
        a = self.t
        self.state(a, a + 600)
        self.event("a", a + 10, "souris")
        row, = self.hours(a, a + 3600, camera="a")
        self.assertEqual(row["couverture"], "partielle")
        self.assertIsNone(row["passages_100h"])
        self.state(a + 600, a + 3600, "off")
        row, = self.hours(a, a + 3600, camera="a")
        self.assertEqual(row["passages_100h"], 600)
        summary, = self.stats.units(a, a + 3600, camera="a")
        self.assertEqual(summary["passages_100h"], 600)
        self.assertIsNone(summary["passages_par_heure"])

    def test_segments_ecartes_et_marquage_individuel(self):
        t = self.t
        self.state(t, t + 3600)
        self.event("debut", t, "mesange-bleue", source="user")
        for i in range(1, 30):
            self.event(str(i), t + i * 60, "false", "debut", deleted=True)
        self.event("conserve", t + 1800, "", "debut", deleted=True)
        self.db._sql("UPDATE events SET ai_state='done', ai_label='empty' WHERE continues='debut'")
        filters = dict(since=t, until=t + 3600, camera="a")
        files = export.csv_files(self.stats, **filters)
        details = list(csv.DictReader(io.StringIO(files["passages.csv"].decode())))
        self.assertEqual([r["id"] for r in details], ["debut", "conserve"])
        self.assertEqual(details[1]["espece"], "non identifié")
        self.assertEqual(details[1]["supprime"], "oui")
        self.assertEqual(len(self.stats.passages(**filters, species="mesange-bleue")), 1)
        self.assertEqual(self.stats.units(**filters)[0]["passages"], 1)
        self.assertEqual(self.hours(t, t + 3600, camera="a")[0]["oiseaux"], 1)
        with zipfile.ZipFile(io.BytesIO(export.ods_bytes(self.stats, **filters))) as z:
            sheets = ElementTree.fromstring(z.read("content.xml")).findall(".//{*}table")
            self.assertEqual(len(sheets[0].findall("{*}table-row")), 3)

    def test_passage_hors_surveillance_historique(self):
        t = self.stats.boundary(dt.date(2026, 11, 21), 0)
        start = t + 22 * 3600 + 1388.465
        end = t + 86400
        self.db._sql("INSERT INTO observation(camera,start,end) VALUES ('a',?,?)", (start, end))
        self.event("souris", t + 21 * 3600 + 47 * 60 + 24, "souris")
        for period in ("day", "night"):
            self.stats.period = period
            row, = self.stats.units(t, end, camera="a")
            self.assertEqual((row["passages"], row["observation_h"]), (1, 1.61))
            self.assertIsNone(row["passages_par_heure"])
            self.assertIsNone(row["passages_100h"])
        self.event("avant", start - 1, "souris")
        self.event("pendant", start, "oiseau")
        hour, = self.hours(t + 22 * 3600, t + 23 * 3600, camera="a")
        self.assertEqual(hour["passages"], 2)
        self.assertIsNone(hour["passages_100h"])
        self.assertIsNone(hour["rongeurs_100h"])
        self.assertEqual(hour["oiseaux_100h"], round(360000 / 2211.535, 2))
        birds, = self.stats.units(t, end, camera="a", species="oiseau")
        self.assertEqual(birds["passages_100h"], round(360000 / 5811.535, 2))


class Solar(ActivityFixture):
    """Synthèses 6.8 sur les mêmes données que les exports horaires."""

    def cycles(self, a, b, night=False, **filters):
        name = "Nuits" if night else "Journées solaires"
        for sheet, columns, rows in export.tables(self.stats, since=a, until=b, camera="a", **filters):
            if sheet == name:
                data = list(rows)
                keys = [c[0] for c in columns]
                self.assertEqual(len(keys), len(set(keys)))
                for row in data:
                    self.assertFalse(row.keys() - set(keys))
                return data
        self.fail(name)

    def test_nuit_minuit_et_suites(self):
        t = self.t
        a, b = t - 43200, t + 43200
        self.state(a, b)
        self.event("a", t - 300, "souris", deleted=True)
        self.event("suite", t + 30, "souris", "a")
        self.event("b", t + 300, "oiseau")
        night, = self.cycles(a, b, True)
        self.assertEqual(night["date"], dt.date(2026, 1, 1))
        self.assertEqual(night["partielle"], "non")
        self.assertEqual((night["passages"], night["nuit_passages"]), (2, 2))
        self.assertEqual((night["oiseaux"], night["rongeurs"]), (1, 1))
        self.assertEqual(night["premier"], "2026-01-01T23:55:00+01:00")
        self.assertEqual(night["dernier"], "2026-01-02T00:05:00+01:00")
        self.assertAlmostEqual(night["soir_s"] + night["nuit_s"] + night["matin_s"],
                               night["observation_s"], places=4)
        self.assertAlmostEqual(night["levee_s"] + night["couchee_s"], night["observation_s"], places=4)
        self.assertAlmostEqual(night["nuit_levee_s"] + night["nuit_couchee_s"], night["nuit_s"], places=4)
        self.assertEqual((night["nuit_levee_passages"] or 0) + (night["nuit_couchee_passages"] or 0), 2)
        self.assertEqual(self.cycles(t, b, True)[0]["passages"], 1)
        self.db.tag_by_user("b", "false")
        self.assertEqual(self.cycles(a, b, True)[0]["passages"], 1)
        self.db.tag_by_user("b", "herisson")
        self.assertEqual(self.cycles(a, b, True)[0]["autres"], 1)

    def test_journee_et_bornes(self):
        a, b = self.t, self.t + 86400
        self.state(a, b)
        day, = self.cycles(a, b)
        rise = dt.datetime.fromisoformat(day["debut_utc"]).timestamp()
        setting = dt.datetime.fromisoformat(day["fin_utc"]).timestamp()
        self.event("avant", rise - 60, "rougegorge")
        self.event("lever", rise, "rougegorge")
        self.event("milieu", rise + 7200, "souris")
        self.event("soir", setting - 600, "rougegorge")
        self.event("coucher", setting, "oiseau")
        day, = self.cycles(a, b)
        self.assertEqual([day[k + "_passages"] for k in ("debut", "milieu", "fin")], [1, 1, 1])
        self.assertEqual(day["espece_rougegorge_apres_h"], 0)
        self.assertAlmostEqual(day["espece_rougegorge_avant_h"], 1 / 6, places=4)
        self.assertEqual(day["debut_espece_rougegorge"], 1)
        self.assertEqual(day["fin_espece_rougegorge"], 1)
        self.assertEqual(day["milieu_rongeurs"], 1)
        self.assertEqual((day["debut_s"], day["fin_s"]), (7200, 7200))
        dawn, dusk = self.cycles(a, b, True)
        self.assertEqual([r["partielle"] for r in (dawn, dusk)], ["oui", "oui"])
        self.assertEqual((dawn["passages"], dusk["passages"]), (1, 1))
        self.assertAlmostEqual(sum(r["observation_s"] for r in [dawn, day, dusk]), 86400, places=4)
        filtered, = self.cycles(a, b, species="rougegorge")
        self.assertEqual(filtered["passages"], 2)
        self.assertEqual(filtered["debut_passages_100h"], 50)
        self.assertEqual(filtered["fin_passages_100h"], 50)
        partial, = self.cycles(rise + 3600, setting - 3600)
        self.assertEqual(partial["partielle"], "oui")
        self.assertEqual((partial["debut_s"], partial["fin_s"]), (3600, 3600))

    def test_meteo_ponderee(self):
        h = self.t + 12 * 3600
        a, b = h + 1800, h + 7200
        self.state(a, h + 3600)
        self.state(h + 3600, b, "off")
        series = {"time": [h, h + 3600, h + 7200],
                  **{var: [10, 25, 30] for var in WEATHER_VARS}}
        series["precipitation"] = [99, 2, 4]
        self.stats.store_weather({"hourly": series})
        row, = self.cycles(a, b)
        self.assertEqual(row["periode_temperature"], 20)
        self.assertEqual(row["surveillance_temperature"], 10)
        self.assertEqual(row["periode_pluie"], 5)
        self.assertEqual(row["surveillance_pluie"], 1)
        self.assertEqual(row["surveillance_pct"], 33.33)
        self.db._sql("UPDATE weather SET precip=NULL WHERE hour=?", (b,))
        row, = self.cycles(a, b)
        self.assertEqual(row["periode_meteo"], "partielle")
        self.assertIsNone(row.get("periode_pluie"))
        self.assertEqual(row["surveillance_pluie"], 1)

    def test_couverture_inconnue_arret_et_historique(self):
        a, b = self.t + 12 * 3600, self.t + 14 * 3600
        self.event("hors", a + 1, "souris")
        row, = self.cycles(a, b)
        self.assertIsNone(row["observation_s"])
        self.assertEqual(row["passages"], 1)
        self.db._sql("INSERT INTO observation(camera,start,end) VALUES ('a',?,?)", (a+60, b))
        row, = self.cycles(a, b)
        self.assertIsNone(row["passages_100h"])
        self.assertIsNone(row["rongeurs_100h"])
        self.state(a + 86400, b + 86400, "off")
        row, = self.cycles(a + 86400, b + 86400)
        self.assertEqual(row["observation_s"], 0)
        self.assertIsNone(row["passages"])
        self.assertIsNone(row["passages_100h"])

    def test_changements_heure(self):
        for date, hours in [(dt.date(2026, 3, 28), 23), (dt.date(2026, 10, 24), 25)]:
            a = self.stats.boundary(date, 12)
            b = self.stats.boundary(date + dt.timedelta(days=1), 12)
            self.state(a, b)
            night, = self.cycles(a, b, True)
            self.assertNotEqual(night["debut_local"][-6:], night["fin_locale"][-6:])
            total = sum(day["observation_s"] for day in self.cycles(a, b)) + night["observation_s"]
            self.assertAlmostEqual(total, hours * 3600, places=4)

    def test_exports_deux_modes(self):
        a, b = self.t, self.t + 86400
        self.state(a, b)
        for period, civil in (("day", "Jours"), ("night", "Nuits civiles")):
            self.stats.period = period
            filters = dict(since=a, until=b, camera="a")
            files = export.csv_files(self.stats, **filters)
            self.assertIn("nuits.csv" if period == "night" else "jours.csv", files)
            for name in ("nuits_solaires", "journees_solaires"):
                self.assertEqual(files[name + ".csv"], export.single_csv(self.stats, name, **filters))
            with zipfile.ZipFile(io.BytesIO(export.ods_bytes(self.stats, **filters))) as z:
                tables = ElementTree.fromstring(z.read("content.xml")).findall(".//{*}table")
                self.assertEqual([next(iter(t.attrib.values())) for t in tables],
                                 ["Passages", "Heures", civil, "Journées solaires", "Nuits", "Notice"])

    def test_lune_et_interruption_en_nuit_profonde(self):
        t = self.t
        a, b = t - 3600, t + 3600
        self.state(a, t - 1800)
        self.state(t - 1800, t, "off")
        self.state(t, b)
        self.event("avant", t - 2700, "souris")
        self.event("apres", t + 900, "souris")
        with patch("astro.moon_altitude", lambda ts, *_: ts - t):
            row, = self.cycles(a, b, True)
        self.assertAlmostEqual(row["nuit_couchee_s"], 1800, places=4)
        self.assertAlmostEqual(row["nuit_levee_s"], 3600, places=4)
        self.assertEqual(row["nuit_levee_passages_100h"], 100)
        self.assertEqual(row["nuit_couchee_passages_100h"], 200)
        self.assertEqual(row["nuit_levee_espece_souris"], 1)

    def test_site_et_coordonnees_absentes(self):
        from dataclasses import replace

        a = self.t + 43200
        self.state(a, a + 3600)
        self.event("a", a + 900, "souris")
        self.event("b", a + 1800, "oiseau")
        self.stats.sites.append(replace(self.stats.site, id=2, start=a + 1800, name="Bois"))
        rows = self.cycles(a, a + 3600)
        self.assertEqual([(r["site"], r["observation_s"], r["passages"]) for r in rows],
                         [("Site", 1800, 1), ("Bois", 1800, 1)])
        self.stats.sites = [replace(self.stats.site, lat=None, lon=None)]
        self.assertEqual(self.cycles(a, a + 3600), [])
        self.assertEqual(self.cycles(a, a + 3600, True), [])
        self.assertEqual(self.hours(a, a + 3600, camera="a")[0]["passages"], 2)

    def test_api_solaire_et_compatibilite(self):
        self.stats.period = "night"
        app = create_app(dict(cfg={"cameras": [{"id": "a"}]}, manager=None, settings=self.settings,
                              storage=self.db, detectors={}, recorder=None, stats=self.stats,
                              species=self.species, analyzer=None))
        app.testing = True
        client = app.test_client()
        a = self.t + 43200
        b = a + 86400
        self.state(a, b)
        self.event("oiseau", a + 30, "rougegorge")
        self.event("souris", a + 43200, "souris")
        files = export.csv_files(self.stats, since=a, until=b, camera="a", species="souris")
        for table in ("journees_solaires", "nuits_solaires", "nuits"):
            url = f"/api/export.csv?depuis=2026-01-02&jusqu=2026-01-02&camera=a&retenus=souris&table={table}"
            self.assertEqual(client.get(url).data, files[table + ".csv"])

    def test_concordance_sur_deux_jours(self):
        a, b = self.t, self.t + 172800
        self.state(a, a + 30000)
        self.state(a + 30000, a + 42000, "off")
        self.state(a + 42000, b)
        for i in range(24):
            self.event(str(i), a + i * 7200, "souris" if i % 2 else "oiseau")
        filters = dict(since=a, until=b, camera="a")
        files = export.csv_files(self.stats, **filters)
        self.assertEqual(files, export.csv_files(self.stats, **filters))

        def totals(name, *keys):
            rows = list(csv.DictReader(io.StringIO(files[name + ".csv"].decode())))
            return [sum(float(row[key] or 0) for row in rows) for key in keys]

        keys = ("passages", "oiseaux", "rongeurs", "observation_s")
        hours = totals("heures", *keys)
        days = totals("journees_solaires", *keys)
        nights = totals("nuits_solaires", *keys)
        for expected, day, night in zip(hours, days, nights):
            self.assertAlmostEqual(expected, day + night, places=4)
        self.assertAlmostEqual(days[-1], totals("heures", "jour_s")[0], places=3)


class CrossChecks(ActivityFixture):
    def test_trois_mois_apres_correction(self):
        filters = self.populate(90)
        # B cesse de surveiller après son dernier passage, A reste active.
        stop = filters["until"] - 900
        for table in ("observation", "camera_state"):
            self.db._sql(f"UPDATE {table} SET end=? WHERE camera='b'", (stop,))
        self.state(stop, filters["until"], "off", camera="b")
        self.db.tag_by_user("0", "rougegorge")
        files = export.csv_files(self.stats, **filters)

        def rows(table):
            return list(csv.DictReader(io.StringIO(files[table + ".csv"].decode())))

        hours = rows("heures")
        solar = rows("journees_solaires") + rows("nuits_solaires")
        civil = rows("jours")
        self.assertEqual(len(hours), 4320)
        self.assertEqual(len(rows("passages")), 4320)
        for camera in ("a", "b"):
            corrected = int(camera == "a")
            duration = 2160 * 3600 - (900 if camera == "b" else 0)
            expected = {"passages": 2160, "espece_souris": 720 - corrected,
                        "espece_rougegorge": 720 + corrected, "rongeurs": 720 - corrected,
                        "oiseaux": 1440 + corrected, "observation_s": duration}
            for series in (hours, solar):
                selected = [r for r in series if r["camera_id"] == camera]
                for key, value in expected.items():
                    self.assertAlmostEqual(sum(float(r[key]) for r in selected), value, places=3)
                for row in selected:
                    for key in ("passages", "rongeurs", "oiseaux"):
                        rate = int(row[key]) * 360000 / float(row["observation_s"])
                        self.assertEqual(float(row[key + "_100h"]), round(rate, 2))
            days = [r for r in civil if r["camera"] == camera.upper()]
            self.assertEqual(sum(int(r["passages"]) for r in days), 2160)
            self.assertEqual(sum(float(r["observation_h"]) for r in days), duration / 3600)
            for row in days:
                self.assertEqual(float(row["passages_100h"]),
                                 round(100 * int(row["passages"]) / float(row["observation_h"]), 2))

    def test_archives_et_filtre_apres_correction(self):
        filters = self.populate(2)
        filters.update(camera="a", species="rougegorge")
        before = export.single_csv(self.stats, "heures", **filters)
        self.db.tag_by_user("0", "rougegorge")
        files = export.csv_files(self.stats, **filters)
        self.assertNotEqual(before, files["heures.csv"])
        with zipfile.ZipFile(io.BytesIO(export.csv_zip(self.stats, **filters))) as archive:
            self.assertEqual(files, {name: archive.read(name) for name in archive.namelist()})
        with zipfile.ZipFile(io.BytesIO(export.ods_bytes(self.stats, **filters))) as archive:
            tables = ElementTree.fromstring(archive.read("content.xml")).findall(".//{*}table")
        names = ("passages", "heures", "jours", "journees_solaires", "nuits_solaires")
        self.assertEqual(len(tables), len(names) + 1)
        for table, name in zip(tables, names):
            data = files[name + ".csv"]
            self.assertEqual(data, export.single_csv(self.stats, name, **filters))
            csv_rows = list(csv.reader(io.StringIO(data.decode())))
            ods_rows = table.findall("{*}table-row")
            self.assertEqual(len(csv_rows), len(ods_rows))
            keys = ("id", "espece") if name == "passages" else ("passages", "passages_100h")
            for key in keys:
                index = csv_rows[0].index(key)
                self.assertEqual([r[index] for r in csv_rows[1:]],
                                 ["".join(r[index].itertext()) for r in ods_rows[1:]])
        first = next(csv.DictReader(io.StringIO(files["heures.csv"].decode())))
        self.assertEqual((first["passages"], first["passages_100h"]), ("1", "100.0"))
