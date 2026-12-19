# SPDX-License-Identifier: GPL-3.0-or-later
"""Régressions 6.6 avec SQLite, sans réseau ni caméra physique."""
import datetime as dt
import io
import json
import sqlite3
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

import numpy as np

import astro
import export
from detection import Detector, WARMUP_FRAMES
from settings import SettingsStore
from stats import Stats, WEATHER_VARS
from storage import Storage

SITE = dict(name="Jardin", latitude=47.5, longitude=-2., timezone="Europe/Paris")


def weather(hour, values):
    return {"hourly": {"time": [hour], **{k: [v] for k, v in zip(WEATHER_VARS, values)}}}


class Collecte(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.settings = SettingsStore(self.path / "settings.json", ["a"])

    def start_stats(self, site=SITE, **kwargs):
        self.db = Storage(None, self.path / "photos", self.path)
        self.addCleanup(self.db._db.close)
        self.det = Detector("a", "", self.settings, self.db)
        self.stats = Stats(self.db, self.settings, {"a": self.det}, {"a": "A"}, site, **kwargs)
        return self.stats.surveillance

    def event(self, ts):
        self.db._sql("""INSERT INTO events(id,camera,start,end,size,rel,location)
                        VALUES (?,'a',?,?,1,'','pending')""", (str(ts), ts, ts + 1))

    def test_interruption_et_reprise(self):
        journal = self.start_stats()
        for ts, state in [(0, "off"), (5, "learning"), (10, "record"), (11, "record"),
                          (20, "record"), (22, "observe"), (25, "error")]:
            journal.update("a", state, ts)
        journal.tick(30, closing=True)
        self.assertEqual(self.stats.coverage("a", 0, 30), (3, "complète"))
        self.assertEqual(self.stats.coverage("a", 12, 19), (0, "complète"))
        self.assertEqual(self.stats.coverage("b", 0, 30), (None, "inconnue"))
        self.assertEqual(self.stats.coverage("a", 0, 40), (3, "partielle"))
        journal = self.start_stats()
        journal.update("a", "record", 40)
        journal.update("a", "off", 42)
        self.assertEqual(self.stats.coverage("a", 0, 42), (5, "partielle"))
        self.assertEqual(self.stats.coverage("a", 30, 40), (None, "inconnue"))

    def test_reprise_apres_arret_brutal(self):
        journal = self.start_stats()
        for t in range(15):
            journal.update("a", "record", t)
        journal = self.start_stats()
        journal.update("a", "off", 60)
        journal.tick(80)
        self.assertEqual(self.stats.coverage("a", 0, 80), (10, "partielle"))

    def test_watchdog(self):
        journal = self.start_stats()
        journal.update("a", "record", 0)
        journal.update("a", "record", 1)
        journal.tick(5)
        journal.tick(20)
        self.assertEqual(self.stats.coverage("a", 0, 20), (1, "complète"))

    def test_apprentissage_et_arret(self):
        journal = self.start_stats()
        frame = np.zeros((120, 160, 3), np.uint8)
        cfg = self.settings.get("a")
        for _ in range(WARMUP_FRAMES):
            self.assertFalse(self.det._analyse(frame, cfg, time.monotonic()))
        self.assertTrue(self.det._analyse(frame, cfg, time.monotonic()))
        journal.start()
        self.det.start()
        self.det.stop()
        self.det.join(2)
        journal.close()
        self.assertFalse(self.det.is_alive())
        self.assertTrue(self.db._sql("SELECT * FROM camera_state", fetch=True))

    def test_migration_deux_fois(self):
        with sqlite3.connect(self.path / "events.db") as db:
            db.executescript("""
                CREATE TABLE weather(hour INTEGER PRIMARY KEY,temp REAL,humidity REAL,
                                     precip REAL,cloud REAL,wind REAL);
                INSERT INTO weather VALUES(0,7,90,3,20,4);
                CREATE TABLE observation(id INTEGER PRIMARY KEY,camera TEXT,start REAL,end REAL);
                INSERT INTO observation VALUES(1,'a',0,600);
            """)
        db.close()
        for _ in range(2):
            self.start_stats()
            self.assertEqual(self.stats.coverage("a", 0, 900), (600, "historique"))
            self.assertEqual(self.stats._weather_at(1)["temperature"], 7)
            self.assertEqual(len(self.stats.sites), 1)
        self.assertEqual(self.db._sql("PRAGMA integrity_check", fetch=True), [("ok",)])

    def test_deplacement_et_export(self):
        t = int(time.time() // 86400 - 1) * 86400 + 43200
        with patch("time.time", return_value=t - 60):
            self.start_stats()
        self.event(t)
        self.stats.store_weather(weather(t, [5, 80, 0, 0, 6]))
        with patch("time.time", return_value=t + 60):
            self.start_stats(dict(SITE, name="Bois", latitude=43.))
        self.event(t + 120)
        self.stats.store_weather(weather(t, [10, 70, 0, 0, 9]))
        rows = self.stats.passages()
        self.assertEqual([r["temperature"] for r in rows], [5, 10])
        self.assertEqual(rows[0]["soleil_hauteur"], round(astro.sun_altitude(t, 47.5, -2.), 1))
        self.assertEqual([r["site"] for r in self.stats.units()], ["Jardin", "Bois"])
        with zipfile.ZipFile(io.BytesIO(export.ods_bytes(self.stats))) as ods:
            ElementTree.fromstring(ods.read("content.xml"))
        self.assertIn(b"decalage_utc", export.csv_files(self.stats)["passages.csv"])

    def test_fuseau(self):
        self.start_stats()
        for date, duration in [(dt.date(2026, 3, 29), 23), (dt.date(2026, 10, 25), 25)]:
            a = self.stats.boundary(date, 0)
            b = self.stats.boundary(date + dt.timedelta(days=1), 0)
            self.assertEqual(b - a, duration * 3600)
        self.event(a + 7200)
        self.event(a + 10800)
        rows = self.stats.passages()
        self.assertEqual(rows[0]["heure"], rows[1]["heure"])
        self.assertEqual([r["decalage_utc"] for r in rows], ["+02:00", "+01:00"])

    def test_meteo(self):
        self.start_stats()
        self.stats.store_weather(weather(0, [8, 70, 1, None, 4]))
        self.stats.store_weather(weather(0, [None, None, None, 80, None]))
        self.stats.store_weather(weather(3600, [6, 65, 2, 75, 4]))
        row = self.stats._weather_at(1)
        self.assertEqual((row["temperature"], row["pluie"], row["nuages"]), (8, 2, 80))
        self.assertIsNone(self.stats._weather_between(0, 7200)["pluie"])
        self.assertIsNone(self.stats._weather_at(3600)["pluie"])

    def test_rattrapage(self):
        self.start_stats()
        self.stats._set_meta("weather_backfill", 1)
        for days in (92, 3):
            with patch("urllib.request.urlopen", return_value=io.BytesIO(
                    json.dumps(weather(0, [1]*5)).encode())) as request:
                self.stats.fetch_weather()
                self.assertIn(f"past_days={days}&", request.call_args.args[0].full_url)

    def test_api_export(self):
        from app import create_app

        self.start_stats(dict(SITE, timezone="America/Montreal"))
        a = self.stats.boundary(dt.date(2026, 1, 2), 0)
        self.event(a - 1)
        self.event(a)
        self.event(a + 86400)
        app = create_app(dict(cfg={"cameras": [{"id": "a"}]}, manager=None,
                              settings=self.settings, storage=self.db, detectors={"a": self.det},
                              recorder=None, stats=self.stats, species=None, analyzer=None))
        app.testing = True
        client = app.test_client()
        dates = "?depuis=2026-01-02&jusqu=2026-01-02"
        result = client.get("/api/export.csv" + dates)
        self.assertEqual(len(result.data.splitlines()), 2)
        self.assertIn(b"-05:00", result.data)
        self.assertTrue(zipfile.is_zipfile(io.BytesIO(client.get("/api/export" + dates).data)))

    def test_jour_arrete_et_jour_sans_passage(self):
        self.start_stats()
        a = self.stats.boundary(dt.date(2026, 1, 2), 0)
        b, c = a + 86400, a + 172800
        ids = self.db.save_state("a", "off", a, None, False)
        ids = self.db.save_state("a", "record", b, ids, False)
        self.db.save_state("a", "off", c, ids, False)
        stop, active = self.stats.units(a, c)
        self.assertEqual(stop["observation_h"], 0)
        self.assertIsNone(stop["passages"])
        self.assertIsNone(stop["passages_par_heure"])
        self.assertEqual(active["observation_h"], 24)
        self.assertEqual(active["passages"], 0)
        self.assertEqual(active["passages_par_heure"], 0)

    def test_flux_simule(self):
        from unittest.mock import Mock

        journal = self.start_stats()
        self.settings.update("a", {"mode": "record"})
        cap = Mock()
        cap.retrieve.return_value = True, np.zeros((120, 160, 3), np.uint8)

        def grab():
            if cap.grab.call_count == WARMUP_FRAMES + 4:
                self.det.stop()
            return True

        cap.grab.side_effect = grab
        self.det.cap = cap
        journal.start()
        try:
            with patch("detection.MAX_FPS", 10**9):
                self.det.run()
        finally:
            journal.close()
        rows = self.db._sql("SELECT state FROM camera_state ORDER BY id", fetch=True)
        self.assertEqual(rows, [("learning",), ("record",), ("off",)])
        self.assertTrue(self.db._sql("SELECT end-start FROM observation", fetch=True)[0][0] > 0)
