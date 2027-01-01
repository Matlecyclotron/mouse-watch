# SPDX-License-Identifier: GPL-3.0-or-later
"""Conservation des extraits de fausses alertes, sur deux dossiers temporaires."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from ai import Analyzer
from storage import Storage, NasTimeout


class FalseClips(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.local = self.root / "local"
        self.nas = self.root / "nas"
        self.restart()

    def restart(self):
        self.db = Storage(self.nas, self.local, self.root)
        self.addCleanup(self.db._db.close)
        self.addCleanup(self.db._nas.shutdown)

    def capture(self, root="", pending=False):
        start = time.time() - 10 * 86400
        eid = self.db.save_event("jardin", np.zeros((20, 30, 3), np.uint8),
                                 start, start + 5, 1, clip_expected=True, continues=root)
        if not pending:
            self.db.attach_clip(eid, b"mp4")
        return eid

    def check_photo(self, eid, folder):
        event = self.db.get_event(eid)
        photo = folder / event["file"]
        self.assertTrue(photo.is_file())
        self.assertTrue(Path(self.db.thumb_path(eid)).is_file())
        self.assertFalse(photo.with_suffix(".mp4").exists())
        self.assertNotIn("video", json.loads(photo.with_suffix(".json").read_text()))
        self.assertFalse(event["deleted"])
        self.assertEqual(event["clip_state"], "none")
        self.assertEqual(event["tag"], "false")

    def test_manual_and_pending(self):
        root = self.capture()
        other = self.capture(root)
        late = self.capture(root, pending=True)
        self.db.tag_by_user(root, "false")
        self.db._cleanup_clips("pending")
        self.check_photo(root, self.local)
        self.db.attach_clip(late, b"mp4")
        self.db._cleanup_clips("pending")
        self.db._move_pending()
        for eid in (root, late, other):
            self.check_photo(eid, self.nas)

    def test_auto_restart_and_correction(self):
        early, corrected = self.capture(), self.capture()
        now = time.time()
        with patch("storage.time.time", return_value=now):
            for eid in (early, corrected):
                self.db.set_tag(eid, "false", "ai")
        self.db._move_pending()
        self.restart()
        with patch("storage.time.time", return_value=now + 7 * 86400 - 1):
            self.db._cleanup_clips("nas")
            self.assertEqual(self.db.read_clip(self.db.get_event(early)), b"mp4")
        self.db.tag_by_user(corrected, "souris")
        self.db.set_tag(corrected, "false", "ai")
        with patch("storage.time.time", return_value=now + 7 * 86400):
            self.db._cleanup_clips("nas")
        self.check_photo(early, self.nas)
        self.assertEqual(self.db.get_event(corrected)["tag"], "souris")
        self.assertEqual(self.db.read_clip(self.db.get_event(corrected)), b"mp4")

    def test_correction_after_failed_removal(self):
        eid = self.capture()
        self.db.tag_by_user(eid, "false")
        with patch("storage.os.remove", side_effect=PermissionError()), self.assertLogs("rtsp-web.storage"):
            self.db._cleanup_clips("pending")
        self.db.tag_by_user(eid, "")
        self.db._cleanup_clips("pending")
        self.assertEqual(self.db.read_clip(self.db.get_event(eid)), b"mp4")

    def test_user_tag_on_another_segment(self):
        root = self.capture()
        other = self.capture(root)
        self.db.set_tag(other, "souris")
        self.db.tag_by_user(root, "false")
        self.db._cleanup_clips("pending")
        self.check_photo(root, self.local)
        self.assertEqual(self.db.read_clip(self.db.get_event(other)), b"mp4")

    def test_nas_retry(self):
        eid = self.capture()
        self.db._move_pending()
        self.db.tag_by_user(eid, "false")
        with patch.object(self.db, "_on_nas", side_effect=NasTimeout()), self.assertLogs("rtsp-web.storage"):
            self.db._cleanup_clips("nas")
        self.assertEqual(self.db.get_event(eid)["clip_state"], "ok")
        with patch("storage.os.replace", side_effect=OSError()), self.assertLogs("rtsp-web.storage"):
            self.db._cleanup_clips("nas")
        self.restart()
        self.db._cleanup_clips("nas")
        self.check_photo(eid, self.nas)

    def test_backfill_and_legacy(self):
        old, backfill = self.capture(), self.capture()
        self.db._sql("UPDATE events SET tag='false', tag_source='user' WHERE id=?", (old,))
        self.db._sql("DROP INDEX events_clip_due")
        self.db._sql("ALTER TABLE events DROP COLUMN clip_due")
        self.restart()
        analyzer = Analyzer.__new__(Analyzer)
        analyzer.storage, analyzer.model, analyzer.on_empty = self.db, "test", "delete"
        analyzer._apply({"eid": backfill, "backfill": True},
                        {"label": "empty", "conf": 0, "detections": []})
        with patch("storage.time.time", return_value=time.time() + 30 * 86400):
            self.db._cleanup_clips("pending")
        for eid in (old, backfill):
            self.assertEqual(self.db.get_event(eid)["tag"], "false")
            self.assertEqual(self.db.read_clip(self.db.get_event(eid)), b"mp4")
