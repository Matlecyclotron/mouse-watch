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

Identification de l'espèce (version 6.2, section ai.species) : quand
MegaDetector voit un animal, BioCLIP 2 compare son cadre aux espèces de la
liste qui ont un nom latin et aux espèces de référence (species.py).
  - espèce de la liste avec une confiance d'au moins ai.species.threshold :
    le passage est marqué de cette espèce (marquage « auto ») ;
  - sinon : les meilleures propositions sont seulement enregistrées et
    affichées dans la visionneuse.
Comme pour le tri, un marquage fait par vous n'est jamais modifié. La reprise
des passages anciens identifie aussi l'espèce des passages déjà reconnus
comme « animal ».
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
LABELS_TIMEOUT = 1800        # calcul des noms d'espèces (lent si la mémoire manque)
SPECIES_TIMEOUT = 180        # identification d'un animal (s)
SPECIES_TOP = 3              # propositions gardées par passage
WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ai_worker.py")
LABELS = {"animal": "Animal", "person": "Personne", "vehicle": "Véhicule", "empty": "Rien"}


class AIUnavailable(Exception):
    pass


class Analyzer(threading.Thread):
    """File d'attente des analyses et dialogue avec le processus MegaDetector."""

    def __init__(self, cfg: dict, storage, state_dir: str, species=None):
        super().__init__(daemon=True, name="ai")
        cfg = cfg or {}
        self.storage = storage
        self.species = species               # SpeciesStore (liste des espèces)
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
        # Identification de l'espèce (BioCLIP 2) : active dès que le modèle est
        # préparé (install.sh), sauf « ai.species.enabled: false »
        sp_cfg = cfg.get("species") or {}
        self.sp_dir = str(sp_cfg.get("model_dir", os.path.join(state_dir, "models", "bioclip-2")))
        self.sp_enabled = self.enabled and species is not None and bool(
            sp_cfg.get("enabled", os.path.exists(os.path.join(self.sp_dir, "image.pt"))))
        self.sp_threshold = _clamp(sp_cfg.get("threshold", 0.85), 0.3, 0.99, 0.85)
        self.sp_cache = os.path.join(self.cache_dir, "textes-especes.pt")
        self.sp_state = "starting" if self.sp_enabled else "off"
        self.sp_error = ""
        self.sp_counts = {"auto": 0, "proposed": 0, "failed": 0}
        self._labels = {}                    # texte BioCLIP → (clé, dans la liste)
        self._labels_dirty = True
        self._job_id = 0
        if self.enabled:
            os.makedirs(self.work_dir, exist_ok=True)
            for name in os.listdir(self.work_dir):          # restes d'un arrêt brutal
                _remove(os.path.join(self.work_dir, name))

    # ----------------------------------------------------------- dépôt
    def available(self) -> bool:
        """Faut-il attendre une analyse pour les nouveaux passages ?"""
        return self.enabled and self.state in ("starting", "ready")

    def submit(self, frames: list, eid: str = None, on_result=None, backfill=False,
               species_bbox=None) -> bool:
        """Met en file un passage : frames = images BGR (la première est la photo
        enregistrée). eid : passage enregistré ; on_result(verdict) : rappel
        facultatif (mode Observation). species_bbox : identification de
        l'espèce seule, dans ce cadre de la photo (passage déjà trié).
        Renvoie False si l'analyse est refusée."""
        if not self.available() or not frames:
            return False
        if self._queue.qsize() >= QUEUE_MAX:
            log.warning("file d'analyse pleine : passage non analysé")
            return False
        job = {"key": eid or f"obs-{time.time():.3f}", "eid": eid, "on_result": on_result,
               "backfill": backfill, "species_bbox": species_bbox,
               "paths": [], "queued": time.time()}
        # Les images attendent sur le disque, pas en mémoire. PNG (sans perte) :
        # une compression JPEG de plus dégrade nettement l'identification.
        for i, frame in enumerate(frames[:self.frames]):
            path = os.path.join(self.work_dir, f"{job['key']}_{i}.png")
            if not cv2.imwrite(path, frame, [cv2.IMWRITE_PNG_COMPRESSION, 1]):
                _cleanup(job)
                return False
            job["paths"].append(path)
        self._queue.put(job)
        return True

    def species_changed(self):
        """La liste des espèces a changé : les candidats de l'identification
        seront transmis de nouveau au processus d'analyse (dès qu'il est libre)."""
        self._labels_dirty = True
        with self._lock:
            if self.sp_state == "error" and self.sp_error.startswith("noms"):
                self.sp_state = "starting"   # nouvel essai du calcul des noms

    def status(self) -> dict:
        with self._lock:
            avg = sum(self.durations) / len(self.durations) if self.durations else None
            return {"enabled": self.enabled, "state": self.state, "error": self.error,
                    "model": os.path.basename(self.model), "threshold": self.threshold,
                    "on_empty": self.on_empty, "on_person": self.on_person,
                    "queue": self._queue.qsize() + (1 if self._busy else 0),
                    "avg_s": round(avg, 1) if avg is not None else None,
                    "counts": dict(self.counts), "info": dict(self.info),
                    "backfill": dict(self.backfill, remaining=self.unanalysed()),
                    "species": {"enabled": self.sp_enabled, "state": self.sp_state,
                                "error": self.sp_error, "threshold": self.sp_threshold,
                                "candidates": len({k for k, _l in self._labels.values()}),
                                "listed": len({k for k, listed in self._labels.values()
                                               if listed}),
                                "counts": dict(self.sp_counts)}}

    def species_ready(self) -> bool:
        return self.sp_enabled and self.sp_state == "ready"

    # ------------------------------------------------- passages anciens
    def _todo_sql(self) -> str:
        """Condition SQL des passages à reprendre : jamais triés, ou reconnus
        comme « animal » sans espèce identifiée (si l'identification marche)."""
        cond = "ai_state IN ('off', 'failed')"
        if self.sp_enabled and self.sp_state in ("starting", "ready"):
            cond = (f"({cond} OR (ai_state='done' AND ai_label='animal' "
                    "AND sp_state IN ('off', 'failed')))")
        return f"deleted=0 AND {cond}"

    def unanalysed(self) -> int:
        """Passages présents (non supprimés) à analyser."""
        return self.storage._sql(f"SELECT COUNT(*) FROM events WHERE {self._todo_sql()}",
                                 fetch=True)[0][0]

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
                    f"SELECT id FROM events WHERE {self._todo_sql()} "
                    "ORDER BY start DESC LIMIT ?", (len(skipped) + 1,), fetch=True)
                todo = [r[0] for r in rows if r[0] not in skipped]
                if not todo:
                    break
                eid = todo[0]
                skipped.add(eid)          # une seule tentative par passage
                event = self.storage.get_event(eid)
                if event["ai"]["state"] in ("off", "failed"):
                    # Tri complet (MegaDetector, puis espèce si animal)
                    frames = self._event_frames(eid)
                    self.storage.set_ai_result(eid, "pending")
                    ok = bool(frames) and self.submit(frames, eid=eid, backfill=True)
                    if not ok:
                        self.storage.set_ai_result(eid, "failed")
                else:
                    # Déjà trié « animal » : espèce seule, sur la photo et son cadre
                    bbox = _best_animal(event["ai"]["detections"])
                    frames = self._event_frames(eid, photo_only=True) if bbox else []
                    self.storage.set_species_result(eid, "pending")
                    ok = bool(frames) and self.submit(frames, eid=eid, backfill=True,
                                                      species_bbox=bbox)
                    if not ok:
                        self.storage.set_species_result(eid, "failed")
                if not ok:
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

    def _event_frames(self, eid: str, photo_only: bool = False) -> list:
        """Photo du passage, puis deux images de son extrait vidéo s'il en a un
        (sauf photo_only)."""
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
        if event["clip_state"] == "ok" and self.frames > 1 and not photo_only:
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
        cmd = [self.python, "-I", WORKER, "--model", self.model, "--threads", str(self.threads)]
        if self.sp_enabled:
            cmd += ["--species-dir", self.sp_dir, "--species-cache", self.sp_cache]
        self._proc = subprocess.Popen(
            cmd,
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
            if self.sp_enabled:
                # Le processus a perdu la liste des candidats : à renvoyer
                self._labels_dirty = True
                if msg.get("species"):
                    self.sp_state, self.sp_error = "starting", ""
                else:
                    self.sp_state = "error"
                    self.sp_error = msg.get("species_error") or "BioCLIP 2 non chargé"
        log.info("MegaDetector prêt (%s, PyTorch %s, %s fils, chargé en %s s)",
                 msg.get("model"), msg.get("torch"), msg.get("threads"), msg.get("load_s"))
        if self.sp_enabled and self.sp_state == "error":
            log.error("identification des espèces indisponible : %s", self.sp_error)

    def _request(self, obj: dict, timeout: float):
        """Envoie une demande au processus et attend sa réponse (None : pas de
        réponse dans le délai, le processus sera relancé)."""
        self._job_id += 1
        obj = dict(obj, id=f"r{self._job_id}")
        self._proc.stdin.write(json.dumps(obj) + "\n")
        self._proc.stdin.flush()
        msg = self._read(timeout)
        if msg is None:
            self._kill_worker()
            return None
        if msg.get("id") != obj["id"]:
            return {"error": "réponse inattendue"}
        return msg

    def _sync_labels(self):
        """Transmet les espèces candidates au processus si la liste a changé."""
        if not (self.species_ready() or self.sp_state == "starting") or not self._labels_dirty:
            return
        self._labels_dirty = False
        cands = self.species.candidates()
        started = time.time()
        msg = self._request({"op": "labels", "labels": [c[0] for c in cands]}, LABELS_TIMEOUT)
        if msg is None or "error" in msg:
            reason = (msg or {}).get("error", "pas de réponse dans le délai")
            with self._lock:
                self.sp_state, self.sp_error = "error", f"noms des espèces : {reason}"
            self._labels_dirty = True        # nouvel essai au redémarrage du processus
            log.error("identification des espèces : calcul des noms impossible (%s)", reason)
            return
        with self._lock:
            self._labels = {text: (key, listed) for text, key, listed in cands}
            self.sp_state, self.sp_error = "ready", ""
        log.info("identification des espèces prête : %d espèces candidates "
                 "(%d nom(s) calculé(s) en %.0f s)",
                 len({c[1] for c in cands}), msg.get("computed", 0), time.time() - started)

    def _classify(self, path: str, bbox) -> list:
        """Espèces les plus probables pour l'animal du cadre bbox de l'image path :
        [{"key", "score", "listed"}], les confiances des noms d'une même
        espèce additionnées. None si l'identification a échoué."""
        msg = self._request({"op": "species", "image": path, "bbox": bbox, "top": 10},
                            SPECIES_TIMEOUT)
        if msg is None or "error" in msg:
            log.warning("identification de l'espèce impossible : %s",
                        (msg or {}).get("error", "pas de réponse dans le délai"))
            return None
        scores = {}
        for item in msg.get("species") or []:
            key, listed = self._labels.get(item["label"], (None, False))
            if key:
                prev = scores.get(key, (0.0, listed))
                scores[key] = (prev[0] + float(item["score"]), listed)
        ranked = sorted(scores.items(), key=lambda kv: -kv[1][0])[:SPECIES_TOP]
        return [{"key": k, "score": round(s, 4), "listed": listed}
                for k, (s, listed) in ranked]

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
            if self._labels_dirty and self.sp_state in ("starting", "ready"):
                # Liste des espèces nouvelle ou modifiée : calcul des noms dès que
                # le processus est libre, avant le passage suivant
                with self._lock:
                    self._busy = True
                try:
                    self._sync_labels()
                except Exception:             # noqa: BLE001
                    log.exception("transmission des espèces candidates impossible")
                    self._kill_worker()
                finally:
                    with self._lock:
                        self._busy = False
                continue
            try:
                job = self._queue.get(timeout=5)
            except queue.Empty:
                continue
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
            if job.get("species_bbox"):
                self.storage.set_species_result(job["eid"], "failed")
            else:
                self.storage.set_ai_result(job["eid"], "failed")
        if job["on_result"]:
            job["on_result"](None)

    def _process(self, job):
        event = None
        if job["eid"]:
            event = self.storage.get_event(job["eid"])
            if event is None or event["deleted"]:
                return
        if job.get("species_bbox"):
            # Reprise d'un passage déjà trié « animal » : espèce seule
            if not self.species_ready() or not self._labels:
                self.storage.set_species_result(job["eid"], "off")
                return
            result = self._classify(job["paths"][0], job["species_bbox"])
            self._apply_species(event, result)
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
        verdict = self.verdict(msg["results"])
        # Espèce : sur l'image où MegaDetector voit le mieux l'animal
        verdict["species"] = None
        if verdict["label"] == "animal" and self.species_ready() and self._labels:
            bbox = _best_animal(verdict["detections"])
            if bbox:
                verdict["species"] = self._classify(job["paths"][verdict["best"]], bbox)
                verdict["species_failed"] = verdict["species"] is None
                if verdict["species"]:
                    top = verdict["species"][0]
                    verdict["species_text"] = f"{self.species_name(top['key'])} ({top['score']:.2f})"
        with self._lock:
            self.durations.append(time.time() - started)
            self.counts[verdict["label"]] += 1
        if job["eid"]:
            self._apply(job, verdict)
        if job["on_result"]:
            job["on_result"](verdict)

    def species_name(self, key: str) -> str:
        """Nom français d'une espèce de la liste ou de référence."""
        name = self.species.names().get(key) if self.species else None
        if name is None and self.species:
            ref = self.species.reference(key)
            name = ref["name"] if ref else None
        return name or key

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
            self.storage.set_tag(eid, "false", source="ai", backfill=job.get("backfill", False))
        if label == "animal" and (verdict.get("species") or verdict.get("species_failed")):
            self._apply_species(self.storage.get_event(eid), verdict.get("species"))
        self.storage.set_ai_result(eid, "done", label, verdict["conf"], verdict["detections"])
        log.info("[%s] analyse : %s (%.2f)%s", event["camera"], LABELS[label], verdict["conf"],
                 {"hide": " → fausse alerte", "delete": " → supprimé"}.get(action, "")
                 if not user_tagged else "")
        if action == "delete" and not user_tagged:
            self.storage.delete_event(self.storage.get_event(eid))

    def _apply_species(self, event: dict, result):
        """Enregistre l'espèce identifiée ; marque le passage si l'espèce est dans
        la liste et assez sûre, sauf marquage fait par l'utilisateur."""
        eid = event["id"]
        if not result:
            self.storage.set_species_result(eid, "failed")
            with self._lock:
                self.sp_counts["failed"] += 1
            return
        best = result[0]
        self.storage.set_species_result(eid, "done", best["key"], best["score"], result)
        name = self.species_name(best["key"])
        self.storage.update_meta(eid, {"espece": {
            "proposee": name, "cle": best["key"], "confiance": best["score"],
            "propositions": [{"espece": self.species_name(r["key"]), "confiance": r["score"]}
                             for r in result]}})
        current = self.storage.get_event(eid)       # marquage peut-être changé entre-temps
        user_tagged = bool(current and current["tag"] and current["tag_source"] == "user")
        auto = (best["listed"] and best["score"] >= self.sp_threshold and not user_tagged
                and self.species.exists(best["key"]))
        if auto:
            self.storage.set_tag(eid, best["key"], source="ai")
        with self._lock:
            self.sp_counts["auto" if auto else "proposed"] += 1
        log.info("[%s] espèce : %s (%.2f)%s", event["camera"], name, best["score"],
                 " → marqué" if auto else (" (marquage de l'utilisateur conservé)"
                                           if user_tagged else " (proposition)"))


def _best_animal(detections) -> list:
    """Cadre de l'animal le plus sûr parmi des détections, ou None."""
    animals = [d for d in detections or [] if d.get("category") == "animal"]
    return max(animals, key=lambda d: d["conf"])["bbox"] if animals else None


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
