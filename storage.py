# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Les contributeurs de rtsp-web
"""
Stockage des passages.

Chaque photo est d'abord écrite sur le disque local du serveur (dossier
« pending »), puis copiée sur le NAS dès qu'il répond. Toutes les opérations
sur le NAS passent par un unique fil d'exécution avec délai maximal : un
partage autofs injoignable ne bloque ni la détection ni l'interface.
Un index SQLite garde la liste des passages pour l'interface.
"""
import concurrent.futures
import datetime as dt
import json
import logging
import os
import shutil
import sqlite3
import threading
import time

import cv2

log = logging.getLogger("rtsp-web.storage")

PROBE_INTERVAL = 10       # secondes entre deux vérifications du NAS
NAS_TIMEOUT = 15          # délai maximal d'une opération sur le NAS
AI_CLIP_DELAY = 7 * 86400  # délai après le classement automatique en fausse alerte
THUMB_WIDTH = 480
AI_LABELS = ("animal", "person", "vehicle", "empty")


class NasTimeout(Exception):
    pass


class Storage(threading.Thread):

    def __init__(self, nas_dir: str, local_dir: str, state_dir: str, keep_days: int = 0):
        super().__init__(daemon=True, name="storage")
        self.nas_dir = os.path.abspath(nas_dir) if nas_dir else None
        self.local_dir = os.path.abspath(local_dir)
        self.thumb_dir = os.path.join(state_dir, "thumbs")
        self.keep_days = int(keep_days or 0)
        os.makedirs(self.local_dir, exist_ok=True)
        os.makedirs(self.thumb_dir, exist_ok=True)

        self._db_lock = threading.Lock()
        self._db = sqlite3.connect(os.path.join(state_dir, "events.db"), check_same_thread=False)
        self._db.execute("""CREATE TABLE IF NOT EXISTS events (
            id TEXT PRIMARY KEY, camera TEXT NOT NULL, start REAL NOT NULL,
            end REAL NOT NULL, size REAL NOT NULL, rel TEXT NOT NULL,
            location TEXT NOT NULL)""")
        self._db.execute("CREATE INDEX IF NOT EXISTS events_start ON events(start)")
        columns = {r[1] for r in self._db.execute("PRAGMA table_info(events)")}
        if "clip_state" not in columns:          # mise à jour depuis la version 3
            self._db.execute("ALTER TABLE events ADD COLUMN clip_state TEXT NOT NULL DEFAULT 'none'")
        if "tag" not in columns:                 # mise à jour depuis la version 4
            self._db.execute("ALTER TABLE events ADD COLUMN tag TEXT NOT NULL DEFAULT ''")
            self._db.execute("ALTER TABLE events ADD COLUMN deleted INTEGER NOT NULL DEFAULT 0")
        if "ai_state" not in columns:            # mise à jour depuis la version 5
            # tag_source : qui a posé le marquage (« user » ou « ai ») ;
            # ai_state : off, pending, done ou failed ; ai_json : détections retenues
            for ddl in ("tag_source TEXT NOT NULL DEFAULT ''",
                        "ai_state TEXT NOT NULL DEFAULT 'off'",
                        "ai_label TEXT NOT NULL DEFAULT ''",
                        "ai_conf REAL NOT NULL DEFAULT 0",
                        "ai_json TEXT NOT NULL DEFAULT ''"):
                self._db.execute(f"ALTER TABLE events ADD COLUMN {ddl}")
            self._db.execute("UPDATE events SET tag_source='user' WHERE tag!=''")
        if "sp_state" not in columns:            # mise à jour depuis la version 6.1
            # Identification de l'espèce : sp_state (off, pending, done, failed),
            # sp_key (espèce la plus probable, de la liste ou de référence),
            # sp_conf (sa confiance), sp_json (meilleures propositions)
            for ddl in ("sp_state TEXT NOT NULL DEFAULT 'off'",
                        "sp_key TEXT NOT NULL DEFAULT ''",
                        "sp_conf REAL NOT NULL DEFAULT 0",
                        "sp_json TEXT NOT NULL DEFAULT ''"):
                self._db.execute(f"ALTER TABLE events ADD COLUMN {ddl}")
        if "continues" not in columns:           # mise à jour depuis la version 6.3
            # Identifiant du premier passage quand celui-ci en est la suite
            # (présence plus longue que la durée maximale d'un passage)
            self._db.execute("ALTER TABLE events ADD COLUMN continues TEXT NOT NULL DEFAULT ''")
        self._db.execute("CREATE INDEX IF NOT EXISTS events_continues ON events(continues)")
        if "clip_due" not in columns:           # 6.10 : laisser les archives intactes
            self._db.execute("ALTER TABLE events ADD COLUMN clip_due REAL")
        self._db.execute("CREATE INDEX IF NOT EXISTS events_clip_due ON events(location, clip_due) "
                         "WHERE deleted=0 AND (clip_due IS NOT NULL OR clip_state='removing')")
        self._migrate_species()
        self._migrate_activity()
        # Extraits ou analyses en cours lors d'un arrêt : perdus, la photo reste
        self._db.execute("UPDATE events SET clip_state='failed', clip_due=NULL WHERE clip_state='pending'")
        self._db.execute("UPDATE events SET ai_state='failed' WHERE ai_state='pending'")
        self._db.execute("UPDATE events SET sp_state='failed' WHERE sp_state='pending'")
        self._db.commit()

        # Un seul fil pour toutes les opérations sur le NAS
        self._nas = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="nas")
        self._wake = threading.Event()
        self._status_lock = threading.Lock()
        self._status = {"state": "disabled" if not self.nas_dir else "checking",
                        "message": "", "checked": 0, "last_copy": 0}

    def _migrate_activity(self):
        """6.6 : la première configuration reprend la météo historique (site 1)."""
        db = self._db
        db.execute("""CREATE TABLE IF NOT EXISTS observation (
            id INTEGER PRIMARY KEY AUTOINCREMENT, camera TEXT NOT NULL,
            start REAL NOT NULL, end REAL NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS obs_camera ON observation(camera,start)")
        db.execute("""CREATE TABLE IF NOT EXISTS camera_state (
            id INTEGER PRIMARY KEY, camera TEXT NOT NULL, state TEXT NOT NULL,
            start REAL NOT NULL, end REAL NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS state_camera ON camera_state(camera,start)")
        db.execute("""CREATE TABLE IF NOT EXISTS sites (
            id INTEGER PRIMARY KEY, start REAL NOT NULL, name TEXT NOT NULL,
            latitude REAL, longitude REAL, timezone TEXT NOT NULL)""")
        db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        columns = {r[1] for r in db.execute("PRAGMA table_info(weather)")}
        with db:
            if columns and "site" not in columns:
                if not db.in_transaction:
                    db.execute("BEGIN")
                db.execute("ALTER TABLE weather RENAME TO weather_legacy")
            db.execute("""CREATE TABLE IF NOT EXISTS weather (
                hour INTEGER, temp REAL, humidity REAL, precip REAL, cloud REAL,
                wind REAL, site INTEGER NOT NULL, model TEXT NOT NULL,
                PRIMARY KEY(site,hour))""")
            if columns and "site" not in columns:
                db.execute("""INSERT INTO weather SELECT *, 1, 'historique'
                              FROM weather_legacy""")
                db.execute("DROP TABLE weather_legacy")

    def save_weather(self, rows):
        """Conserver les valeurs connues si la réponse du même modèle est partielle."""
        with self._db_lock, self._db as db:
            return db.executemany("""INSERT INTO weather VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(site,hour) DO UPDATE SET
                temp=coalesce(excluded.temp,temp), humidity=coalesce(excluded.humidity,humidity),
                precip=coalesce(excluded.precip,precip), cloud=coalesce(excluded.cloud,cloud),
                wind=coalesce(excluded.wind,wind), model=excluded.model
                WHERE model=excluded.model OR
                (excluded.temp IS NOT NULL AND excluded.humidity IS NOT NULL AND
                 excluded.precip IS NOT NULL AND excluded.cloud IS NOT NULL AND excluded.wind IS NOT NULL)""", rows).rowcount

    def save_state(self, camera, state, ts, ids, extend):
        """Met à jour les deux historiques dans la même transaction."""
        with self._db_lock, self._db as db:
            if ids:
                status, observation = ids
                db.execute("UPDATE camera_state SET end=? WHERE id=?", (ts, status))
                if observation:
                    db.execute("UPDATE observation SET end=? WHERE id=?", (ts, observation))
                if extend:
                    return ids
            status = db.execute("INSERT INTO camera_state(camera,state,start,end) VALUES (?,?,?,?)",
                                (camera, state, ts, ts)).lastrowid
            observation = None
            if state == "record":
                observation = db.execute("INSERT INTO observation(camera,start,end) VALUES (?,?,?)",
                                         (camera, ts, ts)).lastrowid
            return status, observation

    def _migrate_species(self):
        """Version 6.2 : noms latin et anglais dans la table des espèces (créée
        par SpeciesStore, absente avant la version 6). Les espèces de la liste
        de départ reçoivent les leurs ; les espèces ajoutées restent sans nom
        latin tant qu'on ne leur en donne pas."""
        if not self._db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                "AND name='species'").fetchone():
            return
        columns = {r[1] for r in self._db.execute("PRAGMA table_info(species)")}
        if "latin" in columns:
            return
        from species import DEFAULT_SPECIES, SpeciesStore
        self._db.execute("ALTER TABLE species ADD COLUMN latin TEXT NOT NULL DEFAULT ''")
        self._db.execute("ALTER TABLE species ADD COLUMN english TEXT NOT NULL DEFAULT ''")
        for key, _name, _grp, latin, english in DEFAULT_SPECIES:
            self._db.execute("UPDATE species SET latin=?, english=? WHERE key=?",
                             (latin, english, key))
        # Espèces ajoutées avant la version 6.2 : si le nom français est celui
        # d'une espèce connue (« Pic épeiche »…), elle reçoit ses noms.
        for key, name in self._db.execute(
                "SELECT key, name FROM species WHERE builtin=0").fetchall():
            match = SpeciesStore._match_reference(name, "")
            if match:
                self._db.execute("UPDATE species SET latin=?, english=? WHERE key=?",
                                 (match[3], match[4], key))

    # ------------------------------------------------------------ utilitaires
    def _sql(self, query: str, args=(), fetch=False):
        with self._db_lock:
            cur = self._db.execute(query, args)
            rows = cur.fetchall() if fetch else None
            self._db.commit()
            return rows

    def _on_nas(self, fn, *args, timeout=NAS_TIMEOUT):
        future = self._nas.submit(fn, *args)
        try:
            return future.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            raise NasTimeout("le NAS ne répond pas") from None

    def _set_status(self, state: str, message: str = ""):
        with self._status_lock:
            if state != self._status["state"]:
                log.info("NAS : %s %s", state, message)
            self._status.update(state=state, message=message, checked=time.time())

    @staticmethod
    def _row(row) -> dict:
        (eid, camera, start, end, size, rel, location, clip_state, tag, deleted,
         tag_source, ai_state, ai_label, ai_conf, ai_json,
         sp_state, sp_key, sp_conf, sp_json, continues, clip_due) = row
        return {"id": eid, "camera": camera, "start": start, "end": end,
                "duration": round(end - start, 1), "size": round(size, 1),
                "file": rel, "location": location, "clip_state": clip_state, "clip_due": clip_due,
                "clip": rel[:-4] + ".mp4" if clip_state == "ok" and not deleted else None,
                "tag": tag, "tag_source": tag_source, "deleted": bool(deleted),
                "continues": continues,
                "ai": {"state": ai_state, "label": ai_label, "conf": round(ai_conf, 3),
                       "detections": json.loads(ai_json) if ai_json else []},
                "species": {"state": sp_state, "key": sp_key, "conf": round(sp_conf, 3),
                            "top": json.loads(sp_json) if sp_json else []}}

    @staticmethod
    def _companions(rel: str) -> list:
        """Fichiers d'un passage : photo, fiche JSON, extrait vidéo."""
        base = rel[:-4]
        return [rel, base + ".json", base + ".mp4"]

    # ------------------------------------------------------------- écriture
    def save_event(self, camera: str, frame, start: float, end: float, size: float,
                   clip_expected: bool = False, ai_expected: bool = False,
                   continues: str = "") -> str:
        """Enregistre la photo d'un passage (appelé par la détection).
        continues : identifiant du premier passage dont celui-ci est la suite."""
        stamp = dt.datetime.fromtimestamp(start)
        folder = os.path.join(camera, stamp.strftime("%Y-%m-%d"))
        name = stamp.strftime("%H-%M-%S")
        os.makedirs(os.path.join(self.local_dir, folder), exist_ok=True)
        rel = os.path.join(folder, name + ".jpg")
        n = 2
        while (os.path.exists(os.path.join(self.local_dir, rel))
               or self._sql("SELECT 1 FROM events WHERE rel=?", (rel,), fetch=True)):
            rel = os.path.join(folder, f"{name}-{n}.jpg")
            n += 1
        eid = f"{camera}_{stamp.strftime('%Y%m%d-%H%M%S')}_{int(start * 1000) % 1000:03d}"
        if n > 2:
            eid += f"-{n - 1}"

        ok, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
        if not ok:
            raise RuntimeError("encodage JPEG impossible")
        path = os.path.join(self.local_dir, rel)
        with open(path + ".part", "wb") as fh:
            fh.write(jpg.tobytes())
        os.replace(path + ".part", path)
        meta = {"camera": camera, "start": stamp.isoformat(timespec="milliseconds"),
                "end": dt.datetime.fromtimestamp(end).isoformat(timespec="milliseconds"),
                "duration_s": round(end - start, 2), "size_percent": round(size, 2),
                "photo": os.path.basename(rel)}
        if continues:
            meta["suite_de"] = continues
        with open(path[:-4] + ".json", "w", encoding="utf-8") as fh:
            json.dump(meta, fh, indent=2, ensure_ascii=False)

        h, w = frame.shape[:2]
        thumb = cv2.resize(frame, (THUMB_WIDTH, max(1, round(h * THUMB_WIDTH / w))),
                           interpolation=cv2.INTER_AREA)
        cv2.imwrite(os.path.join(self.thumb_dir, eid + ".jpg"), thumb,
                    [cv2.IMWRITE_JPEG_QUALITY, 80])

        self._sql("INSERT INTO events (id, camera, start, end, size, rel, location, clip_state, "
                  "ai_state, continues) VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (eid, camera, start, end, size, rel, "pending",
                   "pending" if clip_expected else "none", "pending" if ai_expected else "off",
                   continues))
        log.info("[%s] passage enregistré : %s", camera, rel)
        self._wake.set()
        return eid

    def attach_clip(self, eid: str, data):
        """Range l'extrait vidéo d'un passage (data = octets MP4, ou None si échec)."""
        event = self.get_event(eid)
        if event is None or event["deleted"]:  # passage supprimé entre-temps
            return
        if data is None:
            self._sql("UPDATE events SET clip_state='failed', clip_due=NULL WHERE id=?", (eid,))
            log.warning("[%s] extrait vidéo indisponible pour %s", event["camera"], event["file"])
            self._wake.set()
            return
        base = os.path.join(self.local_dir, event["file"][:-4])
        with open(base + ".mp4.part", "wb") as fh:
            fh.write(data)
        os.replace(base + ".mp4.part", base + ".mp4")
        try:
            with open(base + ".json", encoding="utf-8") as fh:
                meta = json.load(fh)
            meta["video"] = os.path.basename(base) + ".mp4"
            with open(base + ".json", "w", encoding="utf-8") as fh:
                json.dump(meta, fh, indent=2, ensure_ascii=False)
        except (OSError, ValueError):
            pass
        self._sql("UPDATE events SET clip_state='ok' WHERE id=?", (eid,))
        log.info("[%s] extrait vidéo enregistré : %s.mp4", event["camera"], event["file"][:-4])
        self._wake.set()

    # --------------------------------------------------------------- lecture
    def list_events(self, camera=None, before=None, limit=200, tag=None,
                    since=None, include_deleted=False) -> list:
        """Passages, du plus récent au plus ancien.

        tag : None (tous), "" (non marqués), "false" (fausses alertes),
        "!false" (tout sauf les fausses alertes), "?review" (à vérifier :
        espèce marquée automatiquement, ou propositions sur un passage non
        marqué) ou la clé d'une espèce.
        Les passages supprimés restent dans l'index pour les statistiques ;
        ils ne sont renvoyés que si include_deleted est vrai."""
        query, args = "SELECT * FROM events WHERE 1=1", []
        if not include_deleted:
            query += " AND deleted=0"
        if camera:
            query += " AND camera=?"
            args.append(camera)
        if tag == "!false":
            query += " AND tag!='false'"
        elif tag == "?review":
            query += (" AND ((tag_source='ai' AND tag!='false') "
                      "OR (tag='' AND sp_state='done'))")
        elif tag is not None:
            query += " AND tag=?"
            args.append(tag)
        if since:
            query += " AND start>=?"
            args.append(float(since))
        if before:
            query += " AND start<?"
            args.append(float(before))
        query += " ORDER BY start DESC LIMIT ?"
        args.append(max(1, min(int(limit), 100000)))
        return [self._row(r) for r in self._sql(query, args, fetch=True)]

    def activity_events(self, since, until, camera):
        """Lire les chaînes entières, même si une borne coupe une présence.

        La galerie garde sa limite de pagination. Ici, on ne charge ni images,
        ni listes de détections, ni candidats de l’IA.
        """
        conditions, args = [], []
        for column, value in (("start>=?", since), ("start<?", until), ("camera=?", camera)):
            if value is not None:
                conditions.append(column)
                args.append(value)
        where = " AND ".join(conditions) or "1"
        query = f"""WITH roots AS (
            SELECT DISTINCT coalesce(nullif(continues,''),id) FROM events WHERE {where}
        )
        SELECT id,camera,start,end,size,rel,location,clip_state,tag,deleted,
               tag_source,ai_state,ai_label,ai_conf,'',sp_state,sp_key,sp_conf,'',continues,clip_due
        FROM events WHERE id IN roots OR continues IN roots ORDER BY start,id"""
        return (self._row(row) for row in self._sql(query, args, fetch=True))

    def set_tag(self, eid: str, tag: str, source: str = "user", *, backfill=False):
        """Le délai part du classement, même pour une capture plus ancienne."""
        due = None
        if tag == "false" and not backfill:
            due = time.time() + (AI_CLIP_DELAY if source == "ai" else 0)
        self._sql("""UPDATE events SET tag=?, tag_source=?,
                     clip_due=CASE WHEN clip_state IN ('pending','ok') THEN ? END
                     WHERE id=? AND (? != 'ai' OR tag_source!='user')""",
                  (tag, source if tag else "", due, eid, source))
        if due is not None:
            self._wake.set()

    def tag_by_user(self, eid: str, tag: str) -> list:
        """Marquage par l'utilisateur, étendu aux autres morceaux de la même
        présence (passage coupé à la durée maximale et ses suites) : ceux qui
        ne portent pas de marquage de l'utilisateur, ou qui portent le même
        que le passage avant correction. Renvoie les identifiants marqués."""
        rows = self._sql("SELECT continues, tag FROM events WHERE id=?", (eid,), fetch=True)
        if not rows:
            return []
        root, old = rows[0][0] or eid, rows[0][1]
        with self._db_lock:
            others = [r[0] for r in self._db.execute(
                "SELECT id FROM events WHERE (id=? OR continues=?) AND id!=? AND deleted=0 "
                "AND (tag_source!='user' OR tag=?)", (root, root, eid, old))]
            ids = [eid] + others
            due = time.time() if tag == "false" else None
            self._db.executemany("""UPDATE events SET tag=?, tag_source=?,
                clip_due=CASE WHEN clip_state IN ('pending','ok') THEN ? END WHERE id=?""",
                [(tag, "user" if tag else "", due, i) for i in ids])
            self._db.commit()
        if due is not None:
            self._wake.set()
        return ids

    def set_ai_result(self, eid: str, state: str, label: str = "", conf: float = 0.0,
                      detections=None):
        self._sql("UPDATE events SET ai_state=?, ai_label=?, ai_conf=?, ai_json=? WHERE id=?",
                  (state, label, float(conf), json.dumps(detections or []), eid))
        if state != "pending":
            self._wake.set()                   # la copie vers le NAS attendait l'analyse

    def set_species_result(self, eid: str, state: str, key: str = "", conf: float = 0.0,
                           top=None):
        """Résultat de l'identification : top = [{"key": ..., "score": ...}, ...]."""
        self._sql("UPDATE events SET sp_state=?, sp_key=?, sp_conf=?, sp_json=? WHERE id=?",
                  (state, key, float(conf), json.dumps(top or []), eid))

    def replace_photo(self, eid: str, frame) -> bool:
        """Remplace la photo d'un passage encore sur le serveur (meilleure image
        choisie par l'analyse). Sans effet si elle est déjà copiée sur le NAS."""
        event = self.get_event(eid)
        if event is None or event["deleted"] or event["location"] != "pending":
            return False
        path = os.path.join(self.local_dir, event["file"])
        ok, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
        if not ok:
            return False
        with open(path + ".part", "wb") as fh:
            fh.write(jpg.tobytes())
        os.replace(path + ".part", path)
        h, w = frame.shape[:2]
        thumb = cv2.resize(frame, (THUMB_WIDTH, max(1, round(h * THUMB_WIDTH / w))),
                           interpolation=cv2.INTER_AREA)
        cv2.imwrite(self.thumb_path(eid), thumb, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return True

    def update_meta(self, eid: str, extra: dict):
        """Complète la fiche JSON d'un passage encore sur le serveur."""
        event = self.get_event(eid)
        if event is None or event["location"] != "pending":
            return
        path = os.path.join(self.local_dir, event["file"][:-4] + ".json")
        try:
            with open(path, encoding="utf-8") as fh:
                meta = json.load(fh)
            meta.update(extra)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(meta, fh, indent=2, ensure_ascii=False)
        except (OSError, ValueError):
            pass

    def get_event(self, eid: str):
        rows = self._sql("SELECT * FROM events WHERE id=?", (eid,), fetch=True)
        return self._row(rows[0]) if rows else None

    def thumb_path(self, eid: str) -> str:
        return os.path.join(self.thumb_dir, eid + ".jpg")

    def _read(self, event: dict, rel: str) -> bytes:
        if event["location"] == "pending":
            with open(os.path.join(self.local_dir, rel), "rb") as fh:
                return fh.read()

        def read():
            with open(os.path.join(self.nas_dir, rel), "rb") as fh:
                return fh.read()
        return self._on_nas(read)

    def read_photo(self, event: dict) -> bytes:
        return self._read(event, event["file"])

    def read_clip(self, event: dict) -> bytes:
        if event["clip_state"] != "ok":
            raise FileNotFoundError("pas d'extrait vidéo")
        return self._read(event, event["clip"])

    def delete_event(self, event: dict):
        rel = event["file"]
        targets = self._companions(rel)
        if event["location"] == "pending":
            for t in targets:
                _remove(os.path.join(self.local_dir, t))
        else:
            self._on_nas(lambda: [_remove(os.path.join(self.nas_dir, t)) for t in targets])
        _remove(self.thumb_path(event["id"]))
        # La ligne reste dans l'index, marquée supprimée : les statistiques
        # continuent de compter ce passage (sauf s'il est marqué fausse alerte).
        self._sql("UPDATE events SET deleted=1, clip_state='none' WHERE id=?", (event["id"],))
        log.info("[%s] photo et vidéo supprimées : %s", event["camera"], rel)

    def write_nas_files(self, files: dict):
        """Écrit des fichiers (chemin relatif -> octets) sur le NAS, sans bloquer."""
        if not self.nas_dir:
            raise OSError("NAS non configuré")

        def write():
            for rel, data in files.items():
                dst = os.path.join(self.nas_dir, rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(dst + ".part", "wb") as fh:
                    fh.write(data)
                os.replace(dst + ".part", dst)
        self._on_nas(write, timeout=60)

    def status(self) -> dict:
        with self._status_lock:
            st = dict(self._status)
        st["nas_dir"] = self.nas_dir
        st["pending"] = self._sql("SELECT COUNT(*) FROM events WHERE location='pending' AND deleted=0",
                                  fetch=True)[0][0]
        return st

    # ----------------------------------------------------- tâche de fond NAS
    def _probe(self):
        if not os.path.isdir(self.nas_dir):
            return "missing", "Dossier introuvable : le partage est-il monté ?"
        test = os.path.join(self.nas_dir, ".rtsp-web-test")
        try:
            with open(test, "w") as fh:
                fh.write("ok")
            os.remove(test)
        except PermissionError:
            return "denied", "Écriture refusée : vérifiez les droits du partage."
        except OSError as exc:
            return "unreachable", str(exc)
        return "ok", ""

    def _copy_one(self, rel: str):
        for name in self._companions(rel):
            src = os.path.join(self.local_dir, name)
            if not os.path.exists(src):
                continue
            dst = os.path.join(self.nas_dir, name)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(src, dst + ".part")
            if os.path.getsize(dst + ".part") != os.path.getsize(src):
                raise OSError("copie incomplète")
            os.replace(dst + ".part", dst)

    def _move_pending(self):
        # Un passage attend son extrait vidéo et son analyse avant d'être copié
        rows = self._sql("SELECT id, rel FROM events WHERE location='pending' AND deleted=0 "
                         "AND clip_state NOT IN ('pending','removing') AND ai_state!='pending' "
                         "ORDER BY start LIMIT 50", fetch=True)
        for eid, rel in rows:
            self._on_nas(self._copy_one, rel, timeout=60)
            self._sql("UPDATE events SET location='nas' WHERE id=?", (eid,))
            for name in self._companions(rel):
                _remove(os.path.join(self.local_dir, name))
            _prune_empty_dirs(self.local_dir, os.path.dirname(rel))
            with self._status_lock:
                self._status["last_copy"] = time.time()

    def _remove_false_clip(self, eid, location, rel):
        """Réserver la suppression au dernier moment, dans le fil qui écrit le fichier."""
        root = self.local_dir if location == "pending" else self.nas_dir
        base = os.path.join(root, rel[:-4])
        # Un partage démonté peut laisser un répertoire vide au point de montage.
        os.stat(base + ".jpg")
        with self._db_lock:
            cur = self._db.execute("""UPDATE events SET clip_state='removing'
                WHERE id=? AND location=? AND deleted=0 AND
                (clip_state='removing' OR (clip_state='ok' AND tag='false' AND clip_due<=?))""",
                (eid, location, time.time()))
            self._db.commit()
            if not cur.rowcount:
                return
        # En cas d'arrêt ou de panne, reprendre sans garder le verrou SQLite sur le NAS.
        try:
            _remove(base + ".mp4")
        except OSError:
            # La vidéo est encore disponible. Une correction doit pouvoir annuler la reprise.
            self._sql("""UPDATE events SET clip_state='ok' WHERE id=? AND deleted=0
                         AND clip_state='removing'""", (eid,))
            raise
        path = base + ".json"
        try:
            with open(path, encoding="utf-8") as fh:
                meta = json.load(fh)
        except FileNotFoundError:
            meta = {}
        except ValueError:
            log.warning("Fiche illisible, conservée telle quelle : %s", path)
            meta = {}
        if isinstance(meta, dict) and "video" in meta:
            del meta["video"]
            with open(path + ".part", "w", encoding="utf-8") as fh:
                json.dump(meta, fh, indent=2, ensure_ascii=False)
            os.replace(path + ".part", path)
        self._sql("UPDATE events SET clip_state='none', clip_due=NULL WHERE id=?", (eid,))
        log.info("Fausse alerte : extrait vidéo supprimé pour %s", eid)

    def _cleanup_clips(self, location):
        rows = self._sql("""SELECT id, rel FROM events WHERE deleted=0 AND location=?
            AND (clip_due IS NOT NULL OR clip_state='removing') AND ai_state!='pending'
            AND (clip_state='removing' OR (tag='false' AND clip_state='ok' AND clip_due<=?))
            ORDER BY clip_due LIMIT 50""", (location, time.time()), fetch=True)
        for eid, rel in rows:
            try:
                if location == "nas":
                    self._on_nas(self._remove_false_clip, eid, location, rel)
                else:
                    self._remove_false_clip(eid, location, rel)
            except (OSError, NasTimeout) as exc:
                log.warning("Suppression de la vidéo de %s différée : %s", eid, exc)
                if isinstance(exc, NasTimeout):
                    break

    def _cleanup(self):
        if self.keep_days <= 0:
            return
        limit = time.time() - self.keep_days * 86400
        old = self._sql("SELECT * FROM events WHERE start<? AND deleted=0", (limit,), fetch=True)
        for row in old:
            event = self._row(row)
            try:
                self.delete_event(event)
            except (OSError, NasTimeout) as exc:
                log.warning("effacement de %s différé : %s", event["file"], exc)
                break

    def run(self):
        last_cleanup = 0
        while True:
            self._cleanup_clips("pending")
            if self.nas_dir:
                try:
                    state, message = self._on_nas(self._probe)
                except NasTimeout as exc:
                    state, message = "unreachable", "Le NAS ne répond pas."
                    log.debug("%s", exc)
                self._set_status(state, message)
                if state == "ok":
                    try:
                        self._cleanup_clips("nas")
                        self._move_pending()
                    except (OSError, NasTimeout) as exc:
                        self._set_status("unreachable", f"Copie interrompue : {exc}")
            if time.time() - last_cleanup > 3600:
                last_cleanup = time.time()
                self._cleanup()
            self._wake.wait(PROBE_INTERVAL)
            self._wake.clear()


def _remove(path: str):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def _prune_empty_dirs(root: str, rel_dir: str):
    while rel_dir:
        try:
            os.rmdir(os.path.join(root, rel_dir))
        except OSError:
            return
        rel_dir = os.path.dirname(rel_dir)
