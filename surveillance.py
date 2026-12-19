# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Les contributeurs de rtsp-web
"""Journal de surveillance. Seul ce fil écrit les transitions et les points de reprise."""
import logging
import queue
import threading
import time

log = logging.getLogger("rtsp-web.surveillance")
MAX_GAP = 3  # secondes sans image analysée avant de déclarer le flux interrompu
CHECKPOINT = 10


class Surveillance(threading.Thread):
    def __init__(self, storage, detectors):
        super().__init__(daemon=True, name="surveillance")
        self.storage = storage
        self.queue = queue.SimpleQueue()
        self.current = {}
        for detector in detectors.values():
            detector.on_analysis = self.report

    def report(self, camera, state, ts):
        self.queue.put((camera, state, ts))

    def close(self):
        self.queue.put(None)
        self.join()

    def update(self, camera, state, ts):
        previous = self.current.get(camera)
        extend = False
        if previous:
            old, last, saved, ids = previous
            if ts < last:
                return
            if old == "record" and ts - last > MAX_GAP:
                # Ne pas attribuer à la surveillance le délai de lecture RTSP.
                self.update(camera, "interrupted", last)
                return self.update(camera, state, ts)
            extend = old == state
            if extend and ts - saved < CHECKPOINT:
                self.current[camera] = old, ts, saved, ids
                return
        else:
            ids = None
        ids = self.storage.save_state(camera, state, ts, ids, extend)
        self.current[camera] = state, ts, ts, ids

    def tick(self, now, closing=False):
        for camera, (state, last, _, ids) in list(self.current.items()):
            if closing:
                self.storage.save_state(camera, state, last if state == "record" else now, ids, True)
            elif state == "record":
                if now - last > MAX_GAP:
                    self.update(camera, "interrupted", last)
            else:
                self.update(camera, state, now)

    def run(self):
        next_tick = 0
        while True:
            try:
                event = self.queue.get(timeout=1)
            except queue.Empty:
                event = ()
            try:
                if event is None:
                    self.tick(time.time(), closing=True)
                    return
                if event:
                    self.update(*event)

                now = event[2] if event else time.time()
                if now >= next_tick:
                    self.tick(now)
                    next_tick = now + 1
            except Exception:
                log.exception("échec de journalisation de la surveillance")
                if event is None:
                    return
