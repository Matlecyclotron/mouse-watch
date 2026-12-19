# SPDX-License-Identifier: GPL-3.0-or-later
"""Moteur horaire et exports 6.7. Base temporaire, sans caméra ni réseau."""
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


class Activity(unittest.TestCase):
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
            self.assertEqual(len(tables), 4)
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
                             {"heures.csv", "jours.csv", "passages.csv", "LISEZMOI.txt"})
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
