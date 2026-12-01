# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Les contributeurs de rtsp-web
"""
Processus d'analyse des photos par MegaDetector (version 6).

Ce script tourne dans l'environnement Python séparé /opt/rtsp-web/venv-ai,
qui contient PyTorch et la bibliothèque « megadetector ». L'application
principale le lance et dialogue avec lui par lignes JSON :

  entrée  {"id": "...", "images": ["/chemin/a.jpg", ...], "threshold": 0.1}
  sortie  {"id": "...", "results": [[{"category": "animal", "conf": 0.93,
                                      "bbox": [x, y, l, h]}, ...], ...], "ms": 1234}

Les cadres sont en coordonnées relatives (0 à 1), origine en haut à gauche.
Au démarrage, une ligne {"ready": true, ...} ou {"error": "..."} est écrite.
Ainsi l'application principale n'importe jamais PyTorch : sans ce module
facultatif, elle fonctionne comme en version 5.
"""
import argparse
import json
import os
import sys
import time

CATEGORIES = {"1": "animal", "2": "person", "3": "vehicle"}


def reply(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def main():
    parser = argparse.ArgumentParser(description="Analyse MegaDetector pour rtsp-web")
    parser.add_argument("--model", required=True, help="fichier de poids .pt")
    parser.add_argument("--threads", type=int, default=2)
    args = parser.parse_args()

    # La sortie standard sert au dialogue : les messages des bibliothèques
    # (chargement du modèle, etc.) partent vers la sortie d'erreur (journal).
    real_stdout = sys.stdout
    sys.stdout = sys.stderr
    try:
        import torch
        torch.set_num_threads(max(1, args.threads))
        from megadetector.detection.run_detector import load_detector
        from megadetector.visualization import visualization_utils as vis_utils
        started = time.time()
        detector = load_detector(args.model)
        load_s = time.time() - started
    except Exception as exc:                    # noqa: BLE001
        sys.stdout = real_stdout
        reply({"error": f"{type(exc).__name__}: {exc}"})
        return 1
    sys.stdout = real_stdout
    reply({"ready": True, "model": os.path.basename(args.model),
           "torch": torch.__version__, "threads": torch.get_num_threads(),
           "load_s": round(load_s, 1)})

    for line in sys.stdin:
        try:
            job = json.loads(line)
        except ValueError:
            continue
        started = time.time()
        results = []
        try:
            threshold = float(job.get("threshold", 0.1))
            for path in job["images"]:
                image = vis_utils.load_image(path)
                sys.stdout = sys.stderr
                try:
                    out = detector.generate_detections_one_image(
                        image, os.path.basename(path), detection_threshold=threshold)
                finally:
                    sys.stdout = real_stdout
                results.append([
                    {"category": CATEGORIES.get(str(d["category"]), str(d["category"])),
                     "conf": round(float(d["conf"]), 4),
                     "bbox": [round(float(v), 4) for v in d["bbox"]]}
                    for d in out.get("detections") or []])
            reply({"id": job.get("id"), "results": results,
                   "ms": round((time.time() - started) * 1000)})
        except Exception as exc:                # noqa: BLE001 — une image illisible, etc.
            sys.stdout = real_stdout
            reply({"id": job.get("id"), "error": f"{type(exc).__name__}: {exc}"})
    return 0


if __name__ == "__main__":
    sys.exit(main())
