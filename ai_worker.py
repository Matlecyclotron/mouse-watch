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

Identification des espèces (version 6.2) : BioCLIP 2 (Imageomics, licence
MIT). Pour tenir dans peu de mémoire vive, le modèle publié est découpé une
fois pour toutes à l'installation (option --prepare-species) en deux
fichiers : image.pt (partie qui analyse les photos, toujours chargée) et
texte.pt (partie qui calcule les noms d'espèces, chargée seulement quand la
liste change). Ces fichiers sont lus en place (mmap) : le système peut
libérer leurs pages sans passer par la mémoire d'échange.
"""
import argparse
import json
import os
import sys
import time

CATEGORIES = {"1": "animal", "2": "person", "3": "vehicle"}
SPECIES_CONFIG = "open_clip_config.json"
SPECIES_IMAGE = "image.pt"
SPECIES_TEXT = "texte.pt"


def reply(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


# ------------------------------------------------------------ BioCLIP 2
def species_skeleton(model_dir: str):
    """Structure du modèle BioCLIP 2 sans mémoire réservée (device « meta »)."""
    import torch
    import open_clip
    with open(os.path.join(model_dir, SPECIES_CONFIG), encoding="utf-8") as fh:
        cfg = json.load(fh)
    with torch.device("meta"):
        model = open_clip.model.CLIP(**cfg["model_cfg"])
    return model, cfg


def species_load(model, model_dir: str, part: str):
    """Charge une partie (image ou texte) sur le squelette, lue en place (mmap).
    Renvoie les noms des éléments restés vides de cette partie (liste vide si
    tout est chargé)."""
    import warnings
    import torch
    state = torch.load(os.path.join(model_dir, part), mmap=True, weights_only=True)
    mask = state.pop("attn_mask", None)
    with warnings.catch_warnings():
        # torch signale à tort chaque copie vers « meta » alors que assign=True
        warnings.simplefilter("ignore")
        model.load_state_dict(state, strict=False, assign=True)
    if mask is not None:
        model.attn_mask = mask
    prefix = "visual." if part == SPECIES_IMAGE else ""
    return [n for n, p in list(model.named_parameters()) + list(model.named_buffers())
            if p.is_meta and (n.startswith("visual.") == bool(prefix))]


def prepare_species(source_dir: str, model_dir: str) -> int:
    """Découpe le modèle publié (open_clip_model.safetensors) en image.pt et
    texte.pt, tenseur par tenseur, sans construire le modèle complet : la
    préparation ne demande pas plus de mémoire que la plus grosse partie."""
    import shutil
    import torch
    from safetensors import safe_open
    os.makedirs(model_dir, exist_ok=True)
    weights = os.path.join(source_dir, "open_clip_model.safetensors")
    shutil.copyfile(os.path.join(source_dir, SPECIES_CONFIG),
                    os.path.join(model_dir, SPECIES_CONFIG))
    with open(os.path.join(model_dir, SPECIES_CONFIG), encoding="utf-8") as fh:
        context = int(json.load(fh)["model_cfg"]["text_cfg"].get("context_length", 77))
    for part, visual in ((SPECIES_IMAGE, True), (SPECIES_TEXT, False)):
        state = {}
        with safe_open(weights, framework="pt") as fh:
            for key in fh.keys():
                if key.startswith("visual.") == visual:
                    state[key] = fh.get_tensor(key)
        if not visual:
            # Le masque d'attention du texte n'est pas enregistré avec les poids
            # (tampon non persistant) ; sans lui, les noms d'espèces seraient
            # mal calculés. Même calcul qu'open_clip : masque causal.
            state["attn_mask"] = torch.full((context, context), float("-inf")).triu_(1)
        path = os.path.join(model_dir, part)
        torch.save(state, path + ".part")
        os.replace(path + ".part", path)
        del state
    # Vérification : les deux parties remplissent tout le squelette
    model, _cfg = species_skeleton(model_dir)
    missing = species_load(model, model_dir, SPECIES_IMAGE) \
        + species_load(model, model_dir, SPECIES_TEXT)
    if missing:
        print(f"éléments non chargés : {missing[:5]}", file=sys.stderr)
        return 1
    print("BioCLIP 2 préparé : " + ", ".join(
        f"{p} {os.path.getsize(os.path.join(model_dir, p)) // 2**20} Mo"
        for p in (SPECIES_IMAGE, SPECIES_TEXT)))
    return 0


def main():
    parser = argparse.ArgumentParser(description="Analyse MegaDetector pour rtsp-web")
    parser.add_argument("--model", help="fichier de poids .pt")
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--prepare-species", nargs=2, metavar=("SOURCE", "DOSSIER"),
                        help="prépare BioCLIP 2 (installation) puis quitte")
    args = parser.parse_args()
    if args.prepare_species:
        return prepare_species(*args.prepare_species)
    if not args.model:
        parser.error("--model est obligatoire")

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
