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
Au démarrage, une ligne {"ready": true, ...} ou {"error": "..."} est écrite ;
« ready » indique aussi si l'identification des espèces est active
({"species": true} ou {"species": false, "species_error": "..."}).

Identification des espèces (si --species-dir est donné) :

  entrée  {"id": "...", "op": "labels", "labels": ["Turdus merula (Common blackbird)", ...]}
  sortie  {"id": "...", "labels": 36, "computed": 2, "ms": 950}
  entrée  {"id": "...", "op": "species", "image": "/chemin/a.jpg",
           "bbox": [x, y, l, h], "top": 3}
  sortie  {"id": "...", "species": [{"label": "Turdus merula (Common blackbird)",
                                     "score": 0.95}, ...], "ms": 780}

« labels » fixe la liste des espèces candidates (le texte de chacune, en
pratique « nom latin (nom anglais) ») ; les textes déjà calculés sont repris
du cache. Une erreur est renvoyée sous la forme {"id": "...", "error": "..."}.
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


class Species:
    """Identification des espèces par BioCLIP 2, sur une liste fermée.

    Chaque espèce candidate est décrite par un texte (son nom latin) ; le
    modèle compare l'image de l'animal à ces textes et renvoie les plus
    proches. Les textes sont calculés une fois (partie texte chargée le temps
    du calcul) et gardés dans un cache sur disque."""

    PHRASES = 8          # phrases modèles par espèce (80 n'améliore rien, 10 fois plus lent)
    MARGIN = 0.15        # marge autour du cadre de l'animal

    def __init__(self, model_dir: str, cache_path: str):
        import torch
        import open_clip
        from open_clip.zero_shot_metadata import OPENAI_IMAGENET_TEMPLATES
        self.torch = torch
        self.F = torch.nn.functional
        self.dir = model_dir
        self.cache_path = cache_path
        model, cfg = species_skeleton(model_dir)
        missing = species_load(model, model_dir, SPECIES_IMAGE)
        if missing:
            raise RuntimeError(f"partie image incomplète : {missing[:3]}")
        self.visual = model.visual.eval()
        pre = cfg.get("preprocess_cfg") or {}
        self.preprocess = open_clip.image_transform(
            cfg["model_cfg"]["vision_cfg"].get("image_size", 224), is_train=False,
            mean=pre.get("mean"), std=pre.get("std"),
            resize_mode=pre.get("resize_mode"), interpolation=pre.get("interpolation"))
        self.context = int(cfg["model_cfg"]["text_cfg"].get("context_length", 77))
        self.templates = OPENAI_IMAGENET_TEMPLATES[:self.PHRASES]
        st = os.stat(os.path.join(model_dir, SPECIES_TEXT))
        # Le cache ne vaut que pour ces poids et ce nombre de phrases
        self.signature = f"{st.st_size}-{int(st.st_mtime)}-{self.PHRASES}"
        self.cache = self._read_cache()
        self.labels, self.matrix = [], None

    def _read_cache(self) -> dict:
        try:
            data = self.torch.load(self.cache_path, weights_only=True)
            if data.get("signature") == self.signature:
                return data
        except Exception:               # noqa: BLE001 — absent ou illisible : recalcul
            pass
        return {"signature": self.signature, "scale": None, "emb": {}}

    def _write_cache(self):
        os.makedirs(os.path.dirname(self.cache_path) or ".", exist_ok=True)
        self.torch.save(self.cache, self.cache_path + ".part")
        os.replace(self.cache_path + ".part", self.cache_path)

    def set_labels(self, labels: list) -> dict:
        """Fixe la liste des candidats ; calcule les textes manquants."""
        torch = self.torch
        labels = [str(lab).strip() for lab in labels if str(lab).strip()]
        todo = [lab for lab in dict.fromkeys(labels) if lab not in self.cache["emb"]]
        if todo or self.cache["scale"] is None:
            from open_clip.tokenizer import SimpleTokenizer
            model, _cfg = species_skeleton(self.dir)
            missing = species_load(model, self.dir, SPECIES_TEXT)
            if missing:
                raise RuntimeError(f"partie texte incomplète : {missing[:3]}")
            tokenizer = SimpleTokenizer(context_length=self.context)
            with torch.no_grad():
                for lab in todo:
                    emb = model.encode_text(tokenizer([t(lab) for t in self.templates]))
                    emb = self.F.normalize(emb, dim=-1).mean(0)
                    self.cache["emb"][lab] = (emb / emb.norm()).clone()
                self.cache["scale"] = float(model.logit_scale.exp())
            del model                   # partie texte libérée
            self._write_cache()
        self.labels = labels
        self.matrix = torch.stack([self.cache["emb"][lab] for lab in labels], 1) \
            if labels else None
        return {"labels": len(labels), "computed": len(todo)}

    def classify(self, path: str, bbox, top: int = 3) -> list:
        """Espèces les plus probables pour l'animal dans le cadre bbox
        ([x, y, largeur, hauteur] relatifs) de l'image path."""
        if self.matrix is None:
            raise RuntimeError("aucune espèce candidate")
        from PIL import Image
        with Image.open(path) as img:
            img = img.convert("RGB")
            W, H = img.size
            x, y, w, h = (float(v) for v in bbox)
            m = self.MARGIN
            box = (int(max(0, x - m * w) * W), int(max(0, y - m * h) * H),
                   int(min(1, x + w * (1 + m)) * W), int(min(1, y + h * (1 + m)) * H))
            crop = img.crop(box) if box[2] > box[0] and box[3] > box[1] else img
            tensor = self.preprocess(crop).unsqueeze(0)
        with self.torch.no_grad():
            feat = self.F.normalize(self.visual(tensor), dim=-1)
            probs = (self.cache["scale"] * feat @ self.matrix).softmax(-1)[0]
        best = probs.topk(min(top, len(self.labels)))
        return [{"label": self.labels[i], "score": round(float(v), 4)}
                for v, i in zip(best.values, best.indices)]


def main():
    parser = argparse.ArgumentParser(description="Analyse MegaDetector pour rtsp-web")
    parser.add_argument("--model", help="fichier de poids .pt")
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--species-dir", help="dossier de BioCLIP 2 préparé (facultatif)")
    parser.add_argument("--species-cache", help="fichier cache des noms d'espèces")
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
    # Identification des espèces : facultative. Un échec ici laisse le tri
    # par MegaDetector fonctionner normalement.
    species, species_error, species_s = None, "", None
    if args.species_dir:
        sys.stdout = sys.stderr
        try:
            started = time.time()
            species = Species(args.species_dir, args.species_cache
                              or os.path.join(args.species_dir, "textes-cache.pt"))
            species_s = round(time.time() - started, 1)
        except Exception as exc:                # noqa: BLE001
            species_error = f"{type(exc).__name__}: {exc}"
    sys.stdout = real_stdout
    reply({"ready": True, "model": os.path.basename(args.model),
           "torch": torch.__version__, "threads": torch.get_num_threads(),
           "load_s": round(load_s, 1),
           "species": species is not None, "species_error": species_error,
           "species_load_s": species_s})

    for line in sys.stdin:
        try:
            job = json.loads(line)
        except ValueError:
            continue
        started = time.time()
        op = job.get("op", "detect")
        if op in ("labels", "species"):
            sys.stdout = sys.stderr
            try:
                if species is None:
                    raise RuntimeError(species_error or "identification des espèces inactive")
                if op == "labels":
                    out = species.set_labels(job.get("labels") or [])
                else:
                    out = {"species": species.classify(job["image"], job["bbox"],
                                                       int(job.get("top", 3)))}
                out.update(id=job.get("id"), ms=round((time.time() - started) * 1000))
            except Exception as exc:            # noqa: BLE001
                out = {"id": job.get("id"), "error": f"{type(exc).__name__}: {exc}"}
            finally:
                sys.stdout = real_stdout
            reply(out)
            continue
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
