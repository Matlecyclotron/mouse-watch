# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Les contributeurs de rtsp-web
"""
Détection de mouvement, une instance par caméra.

Le flux est lu localement depuis MediaMTX, analysé en petite résolution
(soustraction de fond), et filtré : zones dessinées dans l'interface,
taille minimale, persistance, rejet des changements globaux, délai entre
deux passages. La photo retenue est l'image en pleine résolution où
l'objet est le plus grand.
"""
import json
import logging
import threading
import time
from collections import deque

import cv2
import numpy as np

log = logging.getLogger("rtsp-web.detection")

ANALYSIS_WIDTH = 320
MAX_FPS = 15                 # images analysées par seconde au plus
WARMUP_FRAMES = 30           # apprentissage initial du décor
NOISE_FLOOR = 0.3            # % de l'image : en dessous, ce n'est rien
GLOBAL_CHANGE = 45.0         # % de l'image qui change d'un coup : lumière
GLOBAL_PAUSE = 3.0           # secondes d'attente après un changement global
END_GAP = 0.7                # secondes sans mouvement pour clore un passage
LEARNING_RATE = 0.005        # adaptation du décor (≈ 15 s à 15 im/s)
CHAIN_MAX = 1800.0           # présence continue au-delà de laquelle le décor est réappris
STUCK_LEVEL = 25.0           # % de l'image vu en mouvement sans interruption...
STUCK_TIME = 20.0            # ... pendant ce temps (s) : réapprentissage forcé
LOG_SIZE = 50
SAMPLE_GAP = 0.4             # secondes entre deux images gardées pour l'analyse
SAMPLE_MAX = 8               # images gardées au plus par passage (hors meilleure)
AI_TEXT = {"animal": "animal", "person": "personne", "vehicle": "véhicule",
           "empty": "rien vu"}

RESULTS = {
    "saved": "Passage enregistré",
    "observed": "Passage détecté (observation)",
    "continued": "Suite du passage enregistrée",
    "cooldown": "Ignoré : délai entre deux passages",
    "small": "Écarté : trop petit",
    "brief": "Écarté : trop bref",
    "global": "Écarté : changement global",
}


def var_threshold(sensitivity: int) -> float:
    """Sensibilité 1..10 → seuil de la soustraction de fond (64 → 10)."""
    return float(70 - 6 * int(sensitivity))


class Detector(threading.Thread):

    def __init__(self, camera_id: str, url: str, settings, storage, recorder=None,
                 analyzer=None):
        super().__init__(daemon=True, name=f"detect-{camera_id}")
        self.cid = camera_id
        self.url = url
        self.settings = settings
        self.storage = storage
        self.recorder = recorder
        self.analyzer = analyzer               # MegaDetector (ai.py), facultatif
        self._wake = threading.Event()
        self.on_analysis = None
        self._reported = None
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self.cap = None
        self.state = "off"
        self.error = ""
        self.fps = 0.0
        self.log = deque(maxlen=LOG_SIZE)
        self.last_mask = None
        settings.subscribe(self._on_settings)
        self._reset_analysis()

    # ---------------------------------------------------------- état interne
    def _reset_analysis(self):
        self.bg = None
        self.bg_sensitivity = None
        self.frames = 0
        self.busy_since = None
        self.zone_key = None
        self.zone_mask = None
        self.episode = None
        self.chain = None
        self.pause_until = 0.0
        self.last_event_end = 0.0

    def _on_settings(self, cid):
        if cid == self.cid:
            self._wake.set()

    def stop(self):
        self._stop_event.set()
        self._wake.set()

    def status(self) -> dict:
        with self._lock:
            relearning = self.state == "running" and (self.bg is None or self.frames <= WARMUP_FRAMES)
            return {"state": self.state, "error": self.error, "fps": round(self.fps, 1),
                    "relearning": relearning}

    def _relearn(self):
        """Réapprend entièrement le décor (nouveau modèle + apprentissage initial).

        Une simple réinitialisation sur une seule image ne suffit pas : elle
        ignore le bruit normal du capteur, fort en faible lumière, qui serait
        alors pris pour du mouvement partout (bug corrigé en 4.0.1)."""
        self.bg = None
        self.episode = None
        self.chain = None
        self.busy_since = None
        with self._lock:
            self.last_mask = None

    def detections(self) -> list:
        with self._lock:
            return [dict(e) for e in self.log]

    def mask_png(self):
        with self._lock:
            fg = None if self.last_mask is None else self.last_mask.copy()
        if fg is None:
            return None
        rgba = np.zeros((*fg.shape, 4), np.uint8)
        rgba[fg > 0] = (224, 168, 110, 150)        # BGRA : bleu clair translucide
        ok, png = cv2.imencode(".png", rgba)
        return png.tobytes() if ok else None

    def _report(self, state):
        now = time.time()
        if self.on_analysis and (self._reported != state or now - self._reported_at >= 1):
            self.on_analysis(self.cid, state, now)
            self._reported, self._reported_at = state, now

    def _set_state(self, state: str, error: str = ""):
        with self._lock:
            if state != self.state:
                log.info("[%s] détection : %s", self.cid, state)
            self.state, self.error = state, error

        if state != "running":
            self._report(state)

    # ------------------------------------------------------------ lecture
    def _open(self):
        open_t = getattr(cv2, "CAP_PROP_OPEN_TIMEOUT_MSEC", None)
        read_t = getattr(cv2, "CAP_PROP_READ_TIMEOUT_MSEC", None)
        cap = None
        if open_t is not None and read_t is not None:
            try:
                cap = cv2.VideoCapture(self.url, cv2.CAP_FFMPEG, [open_t, 10000, read_t, 10000])
            except (TypeError, cv2.error):
                cap = None
        if cap is None:
            cap = cv2.VideoCapture(self.url, cv2.CAP_FFMPEG)
        if not cap.isOpened():
            cap.release()
            return None
        return cap

    def _release(self):
        if self.cap is not None:
            self.cap.release()
            self.cap = None
            self._reset_analysis()

    def run(self):
        backoff = 2
        last_analysis = 0.0
        fps_count, fps_since = 0, time.monotonic()
        while not self._stop_event.is_set():
            cfg = self.settings.get(self.cid)
            if cfg["mode"] == "off":
                self._release()
                self._set_state("off")
                with self._lock:
                    self.last_mask = None
                self._wake.wait(5)
                self._wake.clear()
                continue

            if self.cap is None:
                self._set_state("connecting")
                self.cap = self._open()
                if self.cap is None:
                    self._set_state("error", "Flux de la caméra indisponible pour l'analyse.")
                    self._wake.wait(backoff)
                    self._wake.clear()
                    backoff = min(backoff * 2, 30)
                    continue
                backoff = 2

            if not self.cap.grab():
                self._release()
                self._set_state("error", "Lecture du flux interrompue, reconnexion…")
                time.sleep(1)
                continue

            now = time.monotonic()
            if now - last_analysis < 1.0 / MAX_FPS:
                continue                       # image lue mais pas décodée en couleur
            ok, frame = self.cap.retrieve()
            if not ok or frame is None:
                self._report("error")
                continue
            last_analysis = now
            self._set_state("running")
            try:
                active = self._analyse(frame, cfg, now)
                self._report(cfg["mode"] if active else "learning")
            except cv2.error as exc:
                self._report("error")
                log.exception("[%s] erreur d'analyse : %s", self.cid, exc)

            fps_count += 1
            if now - fps_since >= 2:
                with self._lock:
                    self.fps = fps_count / (now - fps_since)
                fps_count, fps_since = 0, now
        self._report("off")
        self._release()

    # ------------------------------------------------------------ analyse
    def _zone_mask(self, zones: dict, w: int, h: int):
        key = (json.dumps(zones, sort_keys=True), w, h)
        if key != self.zone_key:
            include, exclude = zones.get("include", []), zones.get("exclude", [])
            mask = np.zeros((h, w), np.uint8) if include else np.full((h, w), 255, np.uint8)
            scale = np.array([w, h], np.float32)
            for poly in include:
                cv2.fillPoly(mask, [np.round(np.array(poly, np.float32) * scale).astype(np.int32)], 255)
            for poly in exclude:
                cv2.fillPoly(mask, [np.round(np.array(poly, np.float32) * scale).astype(np.int32)], 0)
            self.zone_key, self.zone_mask = key, mask
        return self.zone_mask

    def _analyse(self, frame, cfg: dict, now: float):
        fh, fw = frame.shape[:2]
        aw = ANALYSIS_WIDTH
        ah = max(1, round(fh * aw / fw))
        small = cv2.resize(frame, (aw, ah), interpolation=cv2.INTER_AREA)
        gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (5, 5), 0)

        if self.bg is None or self.bg_sensitivity != cfg["sensitivity"]:
            self.bg = cv2.createBackgroundSubtractorMOG2(
                history=500, varThreshold=var_threshold(cfg["sensitivity"]), detectShadows=False)
            self.bg_sensitivity = cfg["sensitivity"]
            self.frames = 0
            self.episode = None
            with self._lock:
                self.last_mask = None

        self.frames += 1
        if self.frames <= WARMUP_FRAMES:
            self.bg.apply(gray, learningRate=-1)
            return
        if (self.episode and self.episode["best"] > 0) or self.chain is not None:
            # Présence d'un objet de taille suffisante : le décor est figé pour
            # ne pas absorber un animal immobile, pendant tout le passage et ses
            # suites (CHAIN_MAX au plus). Les petites taches (bruit du capteur)
            # ne figent rien, sinon le décor ne s'adapterait plus.
            lr = 0.0
        elif now < self.pause_until:
            lr = 0.05
        else:
            lr = LEARNING_RATE
        fg = self.bg.apply(gray, learningRate=lr)
        fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        fg = cv2.dilate(fg, np.ones((5, 5), np.uint8))
        with self._lock:
            self.last_mask = fg

        total = 100.0 * cv2.countNonZero(fg) / fg.size
        if total >= GLOBAL_CHANGE:
            self._log(time.time(), total, 0.0, "global")
            log.info("[%s] changement global de l'image (%.0f %%) : réapprentissage du décor",
                     self.cid, total)
            self._relearn()
            self.pause_until = now + GLOBAL_PAUSE
            return
        # Garde-fou : une grande part de l'image « en mouvement » sans
        # interruption pendant longtemps signale un décor qui ne correspond
        # plus à la réalité ; on le réapprend.
        if total >= STUCK_LEVEL:
            if self.busy_since is None:
                self.busy_since = now
            elif now - self.busy_since >= STUCK_TIME:
                log.warning("[%s] image vue en mouvement depuis %.0f s : réapprentissage forcé",
                            self.cid, now - self.busy_since)
                self._relearn()
                return
        else:
            self.busy_since = None
        if now < self.pause_until:
            return

        zone = cv2.bitwise_and(fg, self._zone_mask(cfg["zones"], aw, ah))
        contours = cv2.findContours(zone, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[-2]
        size = 100.0 * max((cv2.contourArea(c) for c in contours), default=0.0) / (aw * ah)
        self._track(frame, size, cfg, now)
        return True

    def _track(self, frame, size: float, cfg: dict, now: float):
        wall = time.time()
        ep = self.episode
        if size >= NOISE_FLOOR:
            if ep is None:
                ep = self.episode = {"mono_start": now, "start": wall, "last": now,
                                     "last_wall": wall, "max": 0.0, "consec": 0,
                                     "event": False, "best": 0.0, "frame": None,
                                     "best_t": 0.0, "samples": [], "sample_t": 0.0,
                                     "chain": self._take_chain(now)}
            ep["last"], ep["last_wall"] = now, wall
            ep["max"] = max(ep["max"], size)
            if size >= cfg["min_size"]:
                ep["consec"] += 1
                if size > ep["best"]:
                    ep["best"], ep["frame"], ep["best_t"] = size, frame.copy(), now
                elif self.analyzer is not None and now - ep["sample_t"] >= SAMPLE_GAP:
                    # Autres images du passage pour l'analyse : la plus grande
                    # tache n'est pas toujours l'image où l'animal est le plus net
                    ep["samples"].append((now, frame.copy()))
                    ep["sample_t"] = now
                    if len(ep["samples"]) > SAMPLE_MAX:
                        ep["samples"] = ep["samples"][::2]
                if ep["consec"] >= cfg["persistence"]:
                    ep["event"] = True
            else:
                ep["consec"] = 0
            if now - ep["mono_start"] >= cfg["max_event"]:
                self._finish(cfg, now, cut=True)
        elif ep is not None and now - ep["last"] > END_GAP:
            self._finish(cfg, now)
        elif ep is None and self.chain is not None and now - self.chain["at"] > END_GAP:
            self.chain = None                  # l'animal est parti juste à la coupure

    def _take_chain(self, now: float):
        """Suite d'un passage coupé à la durée maximale, si le mouvement reprend
        aussitôt (même présence) ; sinon None."""
        chain, self.chain = self.chain, None
        if chain is not None and now - chain["at"] <= END_GAP:
            return chain
        return None

    def _ai_frames(self, ep: dict) -> list:
        """Meilleure image (la photo du passage) puis quelques autres, réparties
        sur la durée du passage."""
        frames = [ep["frame"]]
        want = (self.analyzer.frames if self.analyzer else 1) - 1
        others = [f for t, f in ep["samples"] if abs(t - ep["best_t"]) >= SAMPLE_GAP / 2]
        if want > 0 and others:
            step = len(others) / want
            picks = sorted({min(len(others) - 1, int(step * (i + 0.5))) for i in range(want)})
            frames += [others[i] for i in picks]
        return frames

    def _finish(self, cfg: dict, now: float, cut: bool = False):
        """Clôt le passage en cours. cut : coupé parce qu'il a atteint la durée
        maximale ; le mouvement qui suit aussitôt en sera la suite."""
        ep, self.episode = self.episode, None
        start, end = ep["start"], ep["last_wall"]
        chain = ep["chain"]
        eid, analyse = None, False
        if ep["event"]:
            analyse = self.analyzer is not None and self.analyzer.available()
            # La suite d'un passage n'est pas soumise au délai entre deux
            # passages : sans cela, une minute sur deux était perdue (6.4.0).
            if chain is None and start - self.last_event_end < cfg["cooldown"]:
                result = "cooldown"
                analyse = False
            elif cfg["mode"] == "record":
                want_clip = self.recorder is not None and cfg.get("video", False)
                try:
                    eid = self.storage.save_event(self.cid, ep["frame"], start, end,
                                                  ep["best"], clip_expected=want_clip,
                                                  ai_expected=analyse,
                                                  continues=chain["root"] if chain else "")
                    if want_clip:
                        self.recorder.request(eid, self.cid, start, end,
                                              cfg["pre_roll"], cfg["post_roll"])
                    result = "continued" if chain and chain["root"] else "saved"
                except Exception:              # noqa: BLE001 — ne jamais arrêter la détection
                    log.exception("[%s] enregistrement impossible", self.cid)
                    result, analyse = "observed", False
            else:
                result = "observed"
            if result != "cooldown":
                self.last_event_end = end
            if cut and result != "cooldown":
                self._start_chain(chain, eid, start, end, now)
            if result not in ("saved", "continued"):
                log.info("[%s] %s (%.1f %%)", self.cid, RESULTS[result], ep["best"])
        elif ep["max"] < cfg["min_size"]:
            result = "small"
        else:
            result = "brief"
        entry = self._log(start, ep["max"], end - start, result)
        if analyse:
            entry["ai"] = "analyse…"
            if not self.analyzer.submit(self._ai_frames(ep), eid=eid,
                                        on_result=lambda v, e=entry: self._ai_logged(e, v)):
                entry["ai"] = ""
                if eid:
                    self.storage.set_ai_result(eid, "off")

    def _start_chain(self, chain, eid, start: float, end: float, now: float):
        """Prépare la suite d'un passage coupé à la durée maximale."""
        root = chain["root"] if chain else (eid or "")
        since = chain["since"] if chain else start
        if end - since >= CHAIN_MAX:
            # Présence ininterrompue depuis trop longtemps : sans doute un objet
            # posé dans le champ (branche, feuille…), plus un animal. Le décor
            # est réappris et l'objet y est intégré.
            log.warning("[%s] présence continue depuis %.0f min : réapprentissage du décor",
                        self.cid, (end - since) / 60)
            self._relearn()
            return
        self.chain = {"root": root, "since": since, "at": now}

    def _ai_logged(self, entry: dict, verdict):
        """Ajoute le verdict de MegaDetector (et l'espèce proposée) au journal."""
        with self._lock:
            entry["ai"] = "analyse impossible" if verdict is None else \
                f"{AI_TEXT[verdict['label']]} ({verdict['conf']:.2f})"
            if verdict and verdict.get("species_text"):
                entry["ai"] += " — " + verdict["species_text"]

    def _log(self, start: float, size: float, duration: float, result: str) -> dict:
        entry = {"time": start, "size": round(size, 1), "duration": round(duration, 1),
                 "result": result, "label": RESULTS[result], "ai": ""}
        with self._lock:
            self.log.appendleft(entry)
        return entry
