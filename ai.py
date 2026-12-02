# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Les contributeurs de rtsp-web
"""
Tri automatique des passages par MegaDetector (version 6).

La détection de mouvement garde quelques images de chaque passage. Ce module
les confie à MegaDetector, qui dit s'il y voit un animal, une personne ou un
véhicule. Il ne reconnaît pas l'espèce : il sert à écarter les fausses
alertes (ombres, feuilles, changements de lumière) et à cadrer l'animal.

Le modèle tourne dans un processus séparé (ai_worker.py), lancé avec le
Python de l'environnement /opt/rtsp-web/venv-ai : l'application principale
n'a pas besoin de PyTorch, et si ce module n'est pas installé, elle
fonctionne comme en version 5.

Ce que l'analyse change, selon config.yaml (section ai) :
  - « rien vu » (on_empty) : masquer (marquage fausse alerte), supprimer
    ou garder le passage ;
  - personne ou véhicule (on_person) : mêmes choix ;
  - animal : la photo retenue devient l'image où l'animal est le plus net
    pour le détecteur, et son cadre s'affiche dans la page Passages.
Un marquage fait par vous n'est jamais modifié par l'analyse.

Les passages enregistrés avant l'installation du tri peuvent être analysés
après coup (bouton de la page Réglages) : photo du passage et deux images
tirées de son extrait vidéo, quand il en a un. Cette reprise ne passe qu'à
vide, après les passages du moment, et ne supprime jamais rien : « supprimer »
y vaut « masquer ».
"""
import json
import logging
import os
import queue
import select
import subprocess
import threading
import time
from collections import deque

import cv2
import numpy as np

log = logging.getLogger("rtsp-web.ai")

ACTIONS = ("hide", "delete", "keep")
QUEUE_MAX = 200              # analyses en attente au plus (sinon passage non analysé)
START_TIMEOUT = 300          # chargement du modèle (s)
JOB_TIMEOUT = 240            # analyse d'un passage (s)
RESTART_DELAY = 60           # attente avant de relancer un processus défaillant
WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ai_worker.py")
LABELS = {"animal": "Animal", "person": "Personne", "vehicle": "Véhicule", "empty": "Rien"}


class AIUnavailable(Exception):
    pass


class Analyzer(threading.Thread):
    """File d'attente des analyses et dialogue avec le processus MegaDetector."""

    def __init__(self, cfg: dict, storage, state_dir: str):
        super().__init__(daemon=True, name="ai")
        cfg = cfg or {}
        self.storage = storage
        self.python = str(cfg.get("python", "/opt/rtsp-web/venv-ai/bin/python"))
        # Sans section « ai » dans config.yaml (mise à jour depuis la version 5),
        # le tri est actif dès que son environnement est installé.
        self.enabled = bool(cfg.get("enabled", os.path.exists(self.python)))
        self.model = str(cfg.get("model", os.path.join(state_dir, "models",
                                                       "md_v1000.0.0-redwood.pt")))
        self.threshold = _clamp(cfg.get("threshold", 0.2), 0.01, 0.99, 0.2)
        self.frames = int(_clamp(cfg.get("frames", 3), 1, 6, 3))
        self.threads = int(_clamp(cfg.get("threads", 2), 1, 16, 2))
        self.on_empty = _action(cfg.get("on_empty", "hide"), "on_empty")
        self.on_person = _action(cfg.get("on_person", "hide"), "on_person")
        self.work_dir = os.path.join(state_dir, "ai")
        self.cache_dir = os.path.join(state_dir, "cache")
        self._queue = queue.Queue()
        self._proc = None
        self._lock = threading.Lock()
        self._busy = False
        self.state = "off" if not self.enabled else "starting"
        self.error = ""
        self.info = {}
        self.durations = deque(maxlen=20)
        self.counts = {"animal": 0, "person": 0, "vehicle": 0, "empty": 0, "failed": 0}
        self.backfill = {"running": False, "done": 0, "total": 0, "error": ""}
        self._backfill_stop = threading.Event()
        self._labels_dirty = True
        if self.enabled:
            os.makedirs(self.work_dir, exist_ok=True)
            for name in os.listdir(self.work_dir):          # restes d'un arrêt brutal
                _remove(os.path.join(self.work_dir, name))

    # ----------------------------------------------------------- dépôt
    def available(self) -> bool:
        """Faut-il attendre une analyse pour les nouveaux passages ?"""
        return self.enabled and self.state in ("starting", "ready")

    def submit(self, frames: list, eid: str = None, on_result=None, backfill=False) -> bool:
        """Met en file un passage : frames = images BGR (la première est la photo
        enregistrée). eid : passage enregistré ; on_result(verdict) : rappel
        facultatif (mode Observation). Renvoie False si l'analyse est refusée."""
        if not self.available() or not frames:
            return False
        if self._queue.qsize() >= QUEUE_MAX:
            log.warning("file d'analyse pleine : passage non analysé")
            return False
        job = {"key": eid or f"obs-{time.time():.3f}", "eid": eid, "on_result": on_result,
               "backfill": backfill,
               "paths": [], "queued": time.time()}
        # Les images attendent sur le disque, pas en mémoire
        for i, frame in enumerate(frames[:self.frames]):
            path = os.path.join(self.work_dir, f"{job['key']}_{i}.jpg")
            if not cv2.imwrite(path, frame, [cv2.IMWRITE_JPEG_QUALITY, 90]):
                _cleanup(job)
                return False
            job["paths"].append(path)
        self._queue.put(job)
        return True

    def species_changed(self):
        """La liste des espèces a changé : les candidats de l'identification
        seront recalculés avant la prochaine analyse."""
        self._labels_dirty = True

    def status(self) -> dict:
        with self._lock:
            avg = sum(self.durations) / len(self.durations) if self.durations else None
            return {"enabled": self.enabled, "state": self.state, "error": self.error,
                    "model": os.path.basename(self.model), "threshold": self.threshold,
                    "on_empty": self.on_empty, "on_person": self.on_person,
                    "queue": self._queue.qsize() + (1 if self._busy else 0),
                    "avg_s": round(avg, 1) if avg is not None else None,
                    "counts": dict(self.counts), "info": dict(self.info),
                    "backfill": dict(self.backfill, remaining=self.unanalysed())}

    # ------------------------------------------------- passages anciens
    def unanalysed(self) -> int:
        """Passages présents (non supprimés) jamais analysés."""
        return self.storage._sql("SELECT COUNT(*) FROM events WHERE deleted=0 "
                                 "AND ai_state IN ('off', 'failed')", fetch=True)[0][0]

    def start_backfill(self) -> bool:
        with self._lock:
            if self.backfill["running"] or not self.available():
                return False
            total = self.unanalysed()
            self.backfill = {"running": True, "done": 0, "total": total, "error": ""}
        self._backfill_stop.clear()
        threading.Thread(target=self._backfill_loop, daemon=True, name="ai-backfill").start()
        log.info("analyse des passages anciens : %d passage(s)", total)
        return True

    def stop_backfill(self):
        self._backfill_stop.set()

    def _idle(self) -> bool:
        with self._lock:
            return self._queue.qsize() == 0 and not self._busy

    def _backfill_loop(self):
        skipped = set()                  # passages déjà tentés pendant cette reprise
        try:
            while not self._backfill_stop.is_set():
                if not self._idle():     # les passages du moment d'abord
                    self._backfill_stop.wait(1)
                    continue
                if self.state != "ready":
                    if self.state == "error":
                        raise AIUnavailable(self.error)
                    self._backfill_stop.wait(5)
                    continue
                rows = self.storage._sql(
                    "SELECT id FROM events WHERE deleted=0 AND ai_state IN ('off', 'failed') "
                    "ORDER BY start DESC LIMIT ?", (len(skipped) + 1,), fetch=True)
                todo = [r[0] for r in rows if r[0] not in skipped]
                if not todo:
                    break
                eid = todo[0]
                skipped.add(eid)          # une seule tentative par passage
                frames = self._event_frames(eid)
                self.storage.set_ai_result(eid, "pending")
                if not frames or not self.submit(frames, eid=eid, backfill=True):
                    self.storage.set_ai_result(eid, "failed")
                    with self._lock:
                        self.backfill["done"] += 1
                    continue
                # attendre que ce passage soit traité avant le suivant
                while not self._idle() and not self._backfill_stop.is_set():
                    self._backfill_stop.wait(0.5)
                with self._lock:
                    self.backfill["done"] += 1
        except Exception as exc:          # noqa: BLE001
            log.warning("analyse des passages anciens interrompue : %s", exc)
            with self._lock:
                self.backfill["error"] = str(exc)
        with self._lock:
            self.backfill["running"] = False
        log.info("analyse des passages anciens terminée (%d traité(s))", self.backfill["done"])

    def _event_frames(self, eid: str) -> list:
        """Photo du passage, puis deux images de son extrait vidéo s'il en a un."""
        event = self.storage.get_event(eid)
        if event is None or event["deleted"]:
            return []
        try:
            photo = cv2.imdecode(np.frombuffer(self.storage.read_photo(event), np.uint8),
                                 cv2.IMREAD_COLOR)
        except Exception:                 # noqa: BLE001 — NAS absent, fichier effacé…
            return []
        if photo is None:
            return []
        frames = [photo]
        if event["clip_state"] == "ok" and self.frames > 1:
            path = os.path.join(self.work_dir, f"{eid}_clip.mp4")
            try:
                with open(path, "wb") as fh:
                    fh.write(self.storage.read_clip(event))
                cap = cv2.VideoCapture(path)
                count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
                # l'extrait commence avant le passage et finit après : images du milieu
                want = self.frames - 1
                for i in range(want):
                    if count <= 0:
                        break
                    cap.set(cv2.CAP_PROP_POS_FRAMES, int(count * (0.3 + 0.4 * (i + 0.5) / want)))
                    ok, frame = cap.read()
                    if ok:
                        frames.append(frame)
                cap.release()
            except Exception:             # noqa: BLE001 — la photo seule suffit
                pass
            finally:
                _remove(path)
        return frames

    # ----------------------------------------------------------- processus
    def _start_worker(self):
        if not os.path.exists(self.python):
            raise AIUnavailable(f"environnement d'analyse absent ({self.python}) : "
                                "relancez install.sh sans --sans-ia")
        if not os.path.exists(self.model):
            raise AIUnavailable(f"modèle introuvable : {self.model}")
        os.makedirs(self.cache_dir, exist_ok=True)
        env = dict(os.environ)
        env.update({"TORCH_HOME": self.cache_dir, "XDG_CACHE_HOME": self.cache_dir,
                    "YOLO_CONFIG_DIR": self.cache_dir, "MPLCONFIGDIR": self.cache_dir,
                    "OMP_NUM_THREADS": str(self.threads), "MKL_NUM_THREADS": str(self.threads),
                    "PYTHONUNBUFFERED": "1"})
        env.pop("PYTHONPATH", None)
        self._proc = subprocess.Popen(
            [self.python, "-I", WORKER, "--model", self.model, "--threads", str(self.threads)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1, env=env, cwd=self.cache_dir,
            # Priorité basse : la détection de mouvement et l'interface passent avant
            preexec_fn=lambda: os.nice(10))
        threading.Thread(target=self._drain_stderr, args=(self._proc,), daemon=True).start()
        msg = self._read(START_TIMEOUT)
        if msg is None:
            raise AIUnavailable("le modèle ne s'est pas chargé à temps")
        if "error" in msg:
            raise AIUnavailable(f"chargement du modèle impossible : {msg['error']}")
        with self._lock:
            self.info = {k: msg.get(k) for k in ("model", "torch", "threads", "load_s")}
            self.state, self.error = "ready", ""
        log.info("MegaDetector prêt (%s, PyTorch %s, %s fils, chargé en %s s)",
                 msg.get("model"), msg.get("torch"), msg.get("threads"), msg.get("load_s"))

    @staticmethod
    def _drain_stderr(proc):
        for line in proc.stderr:
            line = line.rstrip()
            if line:
                log.debug("worker : %s", line)

    def _read(self, timeout: float):
        """Lit une réponse JSON du processus ; None si délai dépassé ou arrêt."""
        deadline = time.time() + timeout
        proc = self._proc
        while True:
            left = deadline - time.time()
            if left <= 0 or proc is None or proc.poll() is not None:
                return None
            ready, _, _ = select.select([proc.stdout], [], [], min(left, 5))
            if not ready:
                continue
            line = proc.stdout.readline()
            if not line:
                return None
            try:
                return json.loads(line)
            except ValueError:
                continue

    def _kill_worker(self):
        proc, self._proc = self._proc, None
        if proc and proc.poll() is None:
            proc.kill()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                pass

    # ----------------------------------------------------------- boucle
    def run(self):
        if not self.enabled:
            return
        while True:
            if self._proc is None or self._proc.poll() is not None:
                try:
                    self._start_worker()
                except (AIUnavailable, OSError) as exc:
                    self._kill_worker()
                    with self._lock:
                        self.state, self.error = "error", str(exc)
                    log.error("analyse automatique indisponible : %s", exc)
                    self._fail_queue()
                    time.sleep(RESTART_DELAY)
                    with self._lock:
                        self.state = "starting"
                    continue
            job = self._queue.get()
            with self._lock:
                self._busy = True
            try:
                self._process(job)
            except Exception:                 # noqa: BLE001 — ne jamais arrêter le fil
                log.exception("analyse de %s impossible", job["key"])
                self._finish_failed(job)
            finally:
                _cleanup(job)
                with self._lock:
                    self._busy = False

    def _fail_queue(self):
        """Module indisponible : les passages en attente sont libérés sans analyse."""
        while True:
            try:
                job = self._queue.get_nowait()
            except queue.Empty:
                return
            self._finish_failed(job)
            _cleanup(job)

    def _finish_failed(self, job):
        with self._lock:
            self.counts["failed"] += 1
        if job["eid"]:
            self.storage.set_ai_result(job["eid"], "failed")
        if job["on_result"]:
            job["on_result"](None)

    def _process(self, job):
        if job["eid"]:
            event = self.storage.get_event(job["eid"])
            if event is None or event["deleted"]:
                return
        started = time.time()
        self._proc.stdin.write(json.dumps({"id": job["key"], "images": job["paths"],
                                           "threshold": min(self.threshold, 0.1)}) + "\n")
        self._proc.stdin.flush()
        msg = self._read(JOB_TIMEOUT)
        if msg is None or msg.get("id") != job["key"] or "error" in msg:
            reason = (msg or {}).get("error", "pas de réponse dans le délai")
            log.warning("analyse de %s échouée : %s", job["key"], reason)
            if msg is None:
                self._kill_worker()               # relancé au tour suivant
            self._finish_failed(job)
            return
        with self._lock:
            self.durations.append(time.time() - started)
        verdict = self.verdict(msg["results"])
        with self._lock:
            self.counts[verdict["label"]] += 1
        if job["eid"]:
            self._apply(job, verdict)
        if job["on_result"]:
            job["on_result"](verdict)

    # ----------------------------------------------------------- décision
    def verdict(self, results: list) -> dict:
        """Résume les détections des images d'un passage.

        animal si au moins une image montre un animal au-dessus du seuil ;
        sinon personne ou véhicule ; sinon « empty ». best : indice de
        l'image retenue ; detections : cadres de cette image au-dessus du seuil."""
        best, best_conf, label = 0, 0.0, "empty"
        top = 0.0
        for priority in ("animal", "person", "vehicle"):
            for i, dets in enumerate(results):
                for d in dets:
                    top = max(top, d["conf"])
                    if d["category"] == priority and d["conf"] >= self.threshold \
                            and d["conf"] > best_conf:
                        best, best_conf, label = i, d["conf"], priority
            if label != "empty":
                break
        keep = lambda i: [d for d in (results[i] if len(results) > i else [])
                          if d["conf"] >= self.threshold]
        return {"label": label, "conf": best_conf if label != "empty" else top,
                "best": best, "detections": keep(best), "photo_detections": keep(0)}

    def _apply(self, job, verdict):
        eid = job["eid"]
        event = self.storage.get_event(eid)
        if event is None or event["deleted"]:
            return
        label = verdict["label"]
        if label == "animal" and verdict["best"] > 0:
            # L'image où le détecteur voit le mieux l'animal remplace la photo
            frame = cv2.imread(job["paths"][verdict["best"]])
            if frame is None or not self.storage.replace_photo(eid, frame):
                # photo déjà sur le NAS : les cadres affichés sont ceux de la photo
                verdict["detections"] = verdict["photo_detections"]
        self.storage.update_meta(eid, {"ia": {
            "modele": os.path.basename(self.model), "verdict": label,
            "confiance": round(verdict["conf"], 3), "detections": verdict["detections"]}})
        action = "keep"
        if label == "empty":
            action = self.on_empty
        elif label in ("person", "vehicle"):
            action = self.on_person
        if job.get("backfill") and action == "delete":
            action = "hide"                    # reprise : jamais de suppression
        user_tagged = event["tag"] and event["tag_source"] == "user"
        if action in ("hide", "delete") and not user_tagged:
            self.storage.set_tag(eid, "false", source="ai")
        self.storage.set_ai_result(eid, "done", label, verdict["conf"], verdict["detections"])
        log.info("[%s] analyse : %s (%.2f)%s", event["camera"], LABELS[label], verdict["conf"],
                 {"hide": " → fausse alerte", "delete": " → supprimé"}.get(action, "")
                 if not user_tagged else "")
        if action == "delete" and not user_tagged:
            self.storage.delete_event(self.storage.get_event(eid))


def _clamp(value, lo, hi, default):
    try:
        return min(hi, max(lo, float(value)))
    except (TypeError, ValueError):
        return default


def _action(value, name):
    if value in ACTIONS:
        return value
    log.warning("ai.%s : « %s » inconnu (hide, delete ou keep) : hide utilisé", name, value)
    return "hide"


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _cleanup(job):
    for path in job.get("paths", []):
        _remove(path)
