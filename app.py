#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Les contributeurs de rtsp-web
"""
rtsp-web — interface web de visionnage de caméras sur le réseau local,
avec détection de mouvement et photo de chaque passage.

  mediamtx.py   déclare les caméras auprès de MediaMTX et suit leur état
  detection.py  analyse le flux de chaque caméra (OpenCV)
  storage.py    écrit les photos en local puis les copie sur le NAS
  settings.py   réglages modifiables depuis l'interface (settings.json)
  recording.py  extraits vidéo des passages, tirés de l'enregistrement continu
  stats.py      périodes d'observation, météo, tableaux de données d'activité
  astro.py      soleil et lune, calculés localement
  export.py     export des données en ODS (LibreOffice) et CSV
  species.py    liste des espèces utilisées pour marquer les passages
  ai.py         tri automatique des passages par MegaDetector (facultatif)
"""
import argparse
import datetime as dt
import logging
import secrets
import threading
import time
import zipfile
import os
import re
import signal
import sys

# Lecture RTSP par OpenCV en TCP : à définir avant le premier import de cv2
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")

import yaml  # noqa: E402
from flask import (Flask, Response, abort, jsonify, redirect, render_template,  # noqa: E402
                   request, send_file, send_from_directory, url_for)

from ai import Analyzer  # noqa: E402
from detection import Detector  # noqa: E402
from mediamtx import CameraManager, MediaMTX  # noqa: E402
from recording import Recorder  # noqa: E402
import export  # noqa: E402
from stats import Stats  # noqa: E402
from settings import SettingsError, SettingsStore  # noqa: E402
from species import GROUPS, REFERENCE_SPECIES, SpeciesError, SpeciesStore  # noqa: E402
from storage import NasTimeout, Storage  # noqa: E402

__version__ = "7.5.0"

log = logging.getLogger("rtsp-web")
ID_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
BATCH_MAX = 500              # passages au plus par action groupée
DOWNLOAD_TTL = 30 * 60       # durée de vie d'une archive préparée (s)
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
EVENT_RE = re.compile(r"^[a-z0-9_-]{1,32}_\d{8}-\d{6}_\d{3}(-\d+)?$")


# --------------------------------------------------------------------- Web
def create_app(ctx: dict) -> Flask:
    app = Flask(__name__)
    cfg = ctx["cfg"]
    manager, settings, storage = ctx["manager"], ctx["settings"], ctx["storage"]
    detectors = ctx["detectors"]
    recorder = ctx["recorder"]
    stats = ctx["stats"]
    species, analyzer = ctx["species"], ctx["analyzer"]
    cameras = {c["id"]: c for c in cfg["cameras"]}
    mtx = cfg.get("mediamtx") or {}
    page = {
        "title": (cfg.get("server") or {}).get("title", "Caméras"),
        "version": __version__,
        "period": stats.period,              # « day » ou « night » : regroupement des passages
        "player": {"webrtcPort": int(mtx.get("webrtc_port", 8889)),
                   "hlsPort": int(mtx.get("hls_port", 8888))},
    }

    def camera_or_404(cid):
        if cid not in cameras:
            abort(404)
        return cameras[cid]

    def detector_or_404(cid):
        camera_or_404(cid)
        if cid not in detectors:
            abort(404, "La détection n'est pas activée pour cette caméra dans config.yaml.")
        return detectors[cid]

    @app.before_request
    def guard_writes():
        # Protection contre les requêtes envoyées par un autre site :
        # un en-tête personnalisé impose une vérification préalable du navigateur.
        if request.method in ("POST", "PUT", "DELETE") and \
                request.headers.get("X-Requested-With") != "rtsp-web":
            abort(403)

    def full_status():
        result = []
        for cam in manager.status():
            det = detectors.get(cam["id"])
            cam["detection"] = None
            if det:
                s = settings.get(cam["id"])
                cam["detection"] = {
                    "mode": s["mode"], **det.status(),
                    "video": s["video"],
                    "recording": s["mode"] == "record" and s["video"],
                    "buffer_mb": round(recorder.buffer_bytes(cam["id"]) / 1e6),
                }
            result.append(cam)
        return result

    # ---------------------------------------------------------------- pages
    @app.get("/")
    def direct():
        return render_template("direct.html", page=page, nav="direct",
                               cameras=full_status())

    @app.get("/passages")
    def passages():
        return render_template("passages.html", page=page, nav="passages",
                               cameras=[{"id": c["id"], "name": c.get("name", c["id"])}
                                        for c in cfg["cameras"]])

    @app.get("/reglages")
    def settings_index():
        if detectors:
            return redirect(url_for("settings_page", cid=next(iter(detectors))))
        return render_template("settings.html", page=page, nav="reglages", camera=None,
                               cameras=full_status(), storage_info=ctx["storage_info"])

    @app.get("/reglages/<cid>")
    def settings_page(cid):
        cam = camera_or_404(cid)
        if cid not in detectors:
            abort(404)
        return render_template("settings.html", page=page, nav="reglages",
                               camera={"id": cid, "name": cam.get("name", cid)},
                               cameras=full_status(), settings=settings.get(cid),
                               defaults=settings.defaults, storage_info=ctx["storage_info"])

    # ------------------------------------------------------------------ API
    @app.get("/api/status")
    def api_status():
        return jsonify({"cameras": full_status(), "storage": storage.status(),
                        "video": {"pending": recorder.pending(), "error": recorder.last_error},
                        "stats": stats.status(), "ai": analyzer.status()})

    @app.get("/api/cameras")
    def api_cameras():                 # compatibilité avec la version 2
        return jsonify(manager.status())

    @app.route("/api/cameras/<cid>/settings", methods=["GET", "PUT"])
    def api_settings(cid):
        detector_or_404(cid)
        if request.method == "GET":
            return jsonify(settings.get(cid))
        try:
            return jsonify(settings.update(cid, request.get_json(force=True, silent=True) or {}))
        except SettingsError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/cameras/<cid>/settings/reset")
    def api_settings_reset(cid):
        detector_or_404(cid)
        return jsonify(settings.reset_thresholds(cid))

    @app.get("/api/cameras/<cid>/detections")
    def api_detections(cid):
        return jsonify(detector_or_404(cid).detections())

    @app.get("/api/cameras/<cid>/mask.png")
    def api_mask(cid):
        png = detector_or_404(cid).mask_png()
        if png is None:
            return Response(status=204)
        return Response(png, mimetype="image/png", headers={"Cache-Control": "no-store"})

    @app.get("/api/events")
    def api_events():
        camera = request.args.get("camera") or None
        if camera:
            camera_or_404(camera)
        tag = request.args.get("tag") or None
        if tag == "none":
            tag = ""                              # passages non marqués
        elif tag == "notfalse":
            tag = "!false"                        # tout sauf les fausses alertes
        elif tag == "review":
            tag = "?review"                       # à vérifier (identification auto)
        elif tag is not None and not species.valid_tag(tag):
            abort(400)
        try:
            events = storage.list_events(camera=camera, before=request.args.get("before"),
                                         limit=min(int(request.args.get("limit", 200)), 1000),
                                         tag=tag)
        except ValueError:
            abort(400)
        names = {c["id"]: c.get("name", c["id"]) for c in cfg["cameras"]}
        roots = {}
        for ev in events:
            ev["camera_name"] = names.get(ev["camera"], ev["camera"])
            if ev["continues"]:
                # Début de la présence dont ce passage est la suite (6.4)
                if ev["continues"] not in roots:
                    root = storage.get_event(ev["continues"])
                    roots[ev["continues"]] = root["start"] if root else None
                ev["continues_start"] = roots[ev["continues"]]
        return jsonify(events)

    def event_or_404(eid):
        if not EVENT_RE.match(eid):
            abort(404)
        event = storage.get_event(eid)
        if event is None or event["deleted"]:
            abort(404)
        return event

    @app.put("/api/events/<eid>/tag")
    def api_tag(eid):
        event_or_404(eid)
        tag = (request.get_json(force=True, silent=True) or {}).get("tag")
        if not species.valid_tag(tag):
            return jsonify({"error": "espèce inconnue"}), 400
        tagged = storage.tag_by_user(eid, tag)
        return jsonify({"ok": True, "tag": tag, "tagged": tagged})

    # ------------------------------------------- tri des passages anciens
    @app.post("/api/ai/backfill")
    def api_ai_backfill():
        action = (request.get_json(force=True, silent=True) or {}).get("action")
        if action == "start":
            if not analyzer.start_backfill():
                return jsonify({"error": "tri automatique indisponible ou déjà en cours"}), 409
        elif action == "stop":
            analyzer.stop_backfill()
        else:
            abort(400)
        return jsonify(analyzer.status()["backfill"])

    # ------------------------------------------------------------- espèces
    @app.get("/api/species")
    def api_species():
        # Groupes en liste : l'ordre (oiseaux, mammifères, autres) est conservé.
        # reference : espèces que l'identification peut proposer hors de la liste
        listed = {s["key"] for s in species.list()}
        reference = [{"key": k, "name": n, "group": g, "latin": lat}
                     for k, n, g, lat, _en in REFERENCE_SPECIES if k not in listed]
        return jsonify({"species": species.list(), "groups": list(GROUPS.items()),
                        "reference": reference,
                        "threshold": analyzer.sp_threshold})

    @app.post("/api/species")
    def api_species_add():
        body = request.get_json(force=True, silent=True) or {}
        try:
            # reference : espèce proposée par l'identification, reprise telle quelle
            added = species.add(body.get("name"), body.get("group", "oiseau"),
                                latin=body.get("latin") or "",
                                reference=body.get("reference") or "")
        except SpeciesError as exc:
            return jsonify({"error": str(exc)}), 400
        analyzer.species_changed()
        return jsonify(added)

    @app.put("/api/species/<key>")
    def api_species_update(key):
        if not species.exists(key):
            abort(404)
        body = request.get_json(force=True, silent=True) or {}
        try:
            updated = species.set_latin(key, body.get("latin") or "")
        except SpeciesError as exc:
            return jsonify({"error": str(exc)}), 400
        analyzer.species_changed()
        return jsonify(updated)

    @app.delete("/api/species/<key>")
    def api_species_delete(key):
        if not species.exists(key):
            abort(404)
        try:
            species.delete(key)
        except SpeciesError as exc:
            return jsonify({"error": str(exc)}), 409
        analyzer.species_changed()
        return jsonify({"ok": True})

    # ------------------------------------------------------ export des données
    def export_filters(dates=None):
        """Filtres communs aux exports : jours (ou nuits) « depuis » et « jusqu »
        (inclus ; pour les nuits, date du soir), caméra, passages retenus :
        « tous » (hors fausses alertes), « identifies » ou la clé d'une espèce."""
        hour = 12 if stats.period == "night" else 0

        def noon(name, extra_days=0):
            value = dates[name] if dates is not None else request.args.get(name)
            if not value:
                return None
            try:
                day = dt.date.fromisoformat(value) + dt.timedelta(days=extra_days)
                return stats.boundary(day, hour)
            except (ValueError, OverflowError):
                abort(400, f"date invalide pour « {name} » (attendu : AAAA-MM-JJ)")
        camera = request.args.get("camera") or None
        if camera:
            camera_or_404(camera)
        kept = request.args.get("retenus", "tous")
        if kept == "tous":
            kept = None
        elif kept == "identifies":
            kept = "*"
        elif not species.exists(kept):
            abort(400, f"espèce inconnue : {kept}")
        gap = request.args.get("delai", "0")
        if not re.fullmatch(r"[0-9]{1,9}", gap):
            abort(400, "Le délai doit être un nombre entier positif ou nul de minutes.")
        return {"since": noon("depuis"), "until": noon("jusqu", 1), "camera": camera,
                "species": kept, "gap": int(gap)}

    @app.get("/statistiques")
    def statistiques():
        today = stats._unit_start(time.time()).date()
        dates = {"depuis": (today - dt.timedelta(days=29)).isoformat(), "jusqu": today.isoformat()}
        for key in dates:
            dates[key] = request.args.get(key) or dates[key]
        filters = export_filters(dates)
        error = None
        if filters["since"] >= filters["until"]:
            error = "La date de début doit précéder ou égaler la date de fin."
        elif filters["until"] > stats.boundary(today + dt.timedelta(days=1),
                                               12 if stats.period == "night" else 0):
            error = "La date de fin dépasse la période en cours."
        query = dict(dates, camera=filters["camera"] or "",
                     retenus=request.args.get("retenus", "tous"))
        if filters["gap"]:
            query["delai"] = filters["gap"]
        return render_template("statistiques.html", page=page, nav="statistiques",
                               cameras=stats.names, choices=species.list(), query=query,
                               today=today.isoformat(), error=error, unit=stats.unit_name,
                               data=None if error else stats.dashboard(**filters))

    @app.get("/api/export")
    def api_export():
        filters = export_filters()
        stamp = dt.datetime.now(stats.site.zone).date().isoformat()
        if request.args.get("format", "ods") == "csv":
            data, mime, name = (export.csv_zip(stats, **filters), "application/zip",
                                f"donnees-activite_{stamp}.zip")
        else:
            data, mime, name = (export.ods_bytes(stats, **filters),
                                "application/vnd.oasis.opendocument.spreadsheet",
                                f"donnees-activite_{stamp}.ods")
        return Response(data, mimetype=mime, headers={
            "Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})

    @app.get("/api/export.csv")
    def api_export_csv():
        """Accès direct pour les scripts : ?table=passages|heures|jours|nuits|journees_solaires|nuits_solaires&depuis=AAAA-MM-JJ…"""
        filters = export_filters()
        return Response(export.single_csv(stats, request.args.get("table"), **filters),
                        mimetype="text/csv; charset=utf-8", headers={"Cache-Control": "no-store"})

    @app.get("/api/events/<eid>/thumb")
    def api_thumb(eid):
        event_or_404(eid)
        path = storage.thumb_path(eid)
        if not os.path.exists(path):
            abort(404)
        return send_file(path, mimetype="image/jpeg", max_age=86400)

    @app.get("/api/events/<eid>/photo")
    def api_photo(eid):
        event = event_or_404(eid)
        try:
            data = storage.read_photo(event)
        except NasTimeout:
            return Response("Le NAS ne répond pas.", status=504)
        except OSError:
            abort(404)
        headers = {"Cache-Control": "max-age=86400"}
        if request.args.get("download"):
            name = event["camera"] + "_" + os.path.basename(event["file"])
            headers["Content-Disposition"] = f'attachment; filename="{name}"'
        return Response(data, mimetype="image/jpeg", headers=headers)

    @app.get("/api/events/<eid>/clip")
    def api_clip(eid):
        event = event_or_404(eid)
        if event["clip_state"] != "ok":
            abort(404)
        try:
            data = storage.read_clip(event)
        except NasTimeout:
            return Response("Le NAS ne répond pas.", status=504)
        except OSError:
            abort(404)
        resp = Response(data, mimetype="video/mp4")
        if request.args.get("download"):
            name = event["camera"] + "_" + os.path.basename(event["clip"])
            resp.headers["Content-Disposition"] = f'attachment; filename="{name}"'
        resp.headers["Cache-Control"] = "max-age=86400"
        # Lecture par morceaux (requêtes Range), indispensable à Safari
        return resp.make_conditional(request, accept_ranges=True, complete_length=len(data))

    @app.delete("/api/events/<eid>")
    def api_delete(eid):
        event = event_or_404(eid)
        try:
            storage.delete_event(event)
        except NasTimeout:
            return jsonify({"error": "Le NAS ne répond pas."}), 504
        except OSError as exc:
            return jsonify({"error": str(exc)}), 500
        return jsonify({"ok": True})

    # ------------------------------------------------------ actions groupées
    downloads_dir = os.path.join(os.path.dirname(storage.thumb_dir), "downloads")
    os.makedirs(downloads_dir, exist_ok=True)
    downloads = {}                   # jeton -> {"path", "name", "created"}
    downloads_lock = threading.Lock()

    def purge_downloads():
        now = time.time()
        with downloads_lock:
            for token, d in list(downloads.items()):
                if now - d["created"] > DOWNLOAD_TTL:
                    downloads.pop(token)
                    try:
                        os.remove(d["path"])
                    except OSError:
                        pass
        for name in os.listdir(downloads_dir):          # restes d'un arrêt du service
            path = os.path.join(downloads_dir, name)
            try:
                if now - os.path.getmtime(path) > DOWNLOAD_TTL:
                    os.remove(path)
            except OSError:
                pass

    def batch_events():
        body = request.get_json(force=True, silent=True) or {}
        ids = body.get("ids")
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
            abort(400, "liste de passages attendue")
        if len(ids) > BATCH_MAX:
            abort(400, f"au plus {BATCH_MAX} passages à la fois")
        events = []
        for eid in dict.fromkeys(ids):                  # sans doublons, ordre conservé
            if EVENT_RE.match(eid):
                event = storage.get_event(eid)
                if event and not event["deleted"]:
                    events.append(event)
        return events, body

    @app.post("/api/events/delete")
    def api_batch_delete():
        events, _ = batch_events()
        deleted, failed = [], []
        for i, event in enumerate(events):
            try:
                storage.delete_event(event)
                deleted.append(event["id"])
            except NasTimeout:
                # NAS muet : inutile d'attendre pour chacun des suivants
                failed += [{"id": e["id"], "error": "Le NAS ne répond pas."} for e in events[i:]]
                break
            except OSError as exc:
                failed.append({"id": event["id"], "error": str(exc)})
        if deleted:
            log.info("suppression groupée : %d passage(s)", len(deleted))
        return jsonify({"deleted": deleted, "failed": failed})

    @app.post("/api/events/tag")
    def api_batch_tag():
        events, body = batch_events()
        tag = body.get("tag")
        if not species.valid_tag(tag):
            return jsonify({"error": "espèce inconnue"}), 400
        tagged = {}
        for event in events:
            tagged.update(dict.fromkeys(storage.tag_by_user(event["id"], tag)))
        log.info("marquage groupé : %d passage(s) → %s", len(tagged), tag or "non marqué")
        return jsonify({"tagged": list(tagged), "tag": tag})

    @app.post("/api/events/archive")
    def api_batch_archive():
        """Prépare une archive ZIP des passages choisis ; renvoie l'adresse de téléchargement."""
        events, body = batch_events()
        if not events:
            abort(404)
        with_videos = bool(body.get("videos", True))
        purge_downloads()
        token = secrets.token_urlsafe(18)
        path = os.path.join(downloads_dir, token + ".zip")
        added, missing = 0, []
        nas_down = False
        # Photos et vidéos sont déjà compressées : archive sans recompression
        with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as zf:
            for event in sorted(events, key=lambda e: e["start"]):
                base = event["file"][:-4]               # terrier/2026-11-12/02-14-37
                parts = [(event["file"], storage.read_photo), (base + ".json", None)]
                if with_videos and event["clip_state"] == "ok":
                    parts.append((event["clip"], storage.read_clip))
                for rel, reader in parts:
                    if nas_down and event["location"] != "pending":
                        missing.append(rel)
                        continue
                    try:
                        data = reader(event) if reader else storage._read(event, rel)
                    except NasTimeout:
                        nas_down = True
                        missing.append(rel)
                        continue
                    except OSError:
                        missing.append(rel)
                        continue
                    zf.writestr(rel, data)
                    added += 1
            if missing:
                zf.writestr("FICHIERS-MANQUANTS.txt",
                            "Fichiers introuvables ou NAS injoignable lors de la préparation :\n"
                            + "\n".join(missing) + "\n")
        if not added:
            os.remove(path)
            return jsonify({"error": "Aucun fichier n'a pu être lu"
                                     + (" : le NAS ne répond pas." if nas_down else ".")}), 504
        stamp = time.strftime("%Y-%m-%d_%H-%M")
        name = f"passages_{len(events)}_{stamp}.zip"
        with downloads_lock:
            downloads[token] = {"path": path, "name": name, "created": time.time()}
        return jsonify({"url": f"/api/downloads/{token}", "name": name,
                        "files": added, "missing": len(missing),
                        "size": os.path.getsize(path)})

    @app.get("/api/downloads/<token>")
    def api_download(token):
        if not TOKEN_RE.match(token):
            abort(404)
        with downloads_lock:
            d = downloads.get(token)
        if d is None or not os.path.exists(d["path"]):
            abort(404, "Archive expirée : relancez le téléchargement.")
        return send_file(d["path"], mimetype="application/zip", as_attachment=True,
                         download_name=d["name"], max_age=0)

    # ------------------------------------- application installée (PWA, 6.3)
    @app.get("/manifest.webmanifest")
    def manifest():
        title = page["title"]
        icon = lambda name, size, purpose="any": {  # noqa: E731
            "src": url_for("static", filename=name), "sizes": size,
            "type": "image/svg+xml" if name.endswith(".svg") else "image/png",
            "purpose": purpose}
        data = {
            "id": "/", "name": title, "short_name": title[:12], "lang": "fr", "dir": "ltr",
            "description": "Piège photographique : passages, photos et extraits vidéo.",
            # Ouverture sur les passages : le direct ne passe pas par « tailscale serve »
            "start_url": "/passages", "scope": "/", "display": "standalone",
            "background_color": "#18202b", "theme_color": "#1b222c",
            "icons": [icon("icon-192.png", "192x192"), icon("icon-512.png", "512x512"),
                      icon("icon-maskable-512.png", "512x512", "maskable"),
                      icon("icon.svg", "any")],
            "shortcuts": [{"name": "Passages", "url": "/passages"},
                          {"name": "Direct", "url": "/"}],
        }
        resp = jsonify(data)
        resp.mimetype = "application/manifest+json"
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.get("/sw.js")
    def service_worker():
        # Servi à la racine pour que le service worker couvre tout le site
        resp = send_from_directory(app.static_folder, "sw.js", mimetype="text/javascript",
                                   max_age=0)
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.get("/hors-connexion")
    def offline():
        return render_template("offline.html", page=page)

    @app.get("/healthz")
    def healthz():
        cams = manager.status()
        return {"ok": all(c["state"] != "error" for c in cams), "version": __version__,
                "online": sum(c["state"] == "online" for c in cams), "total": len(cams),
                "storage": storage.status()["state"]}

    return app


# -------------------------------------------------------------------- Main
def load_config(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh) or {}
    cameras = cfg.get("cameras") or cfg.get("streams") or []   # « streams » : version 1
    if not cameras:
        sys.exit(f"{path} : aucune caméra définie dans « cameras ».")
    seen = set()
    for cam in cameras:
        sid = cam.get("id", "")
        if not ID_RE.match(sid):
            sys.exit(f"{path} : identifiant invalide « {sid} » "
                     "(minuscules, chiffres, - et _ ; 32 caractères max).")
        if sid in seen:
            sys.exit(f"{path} : identifiant en double « {sid} ».")
        if not str(cam.get("url", "")).startswith(("rtsp://", "rtsps://")):
            sys.exit(f"{path} : la caméra « {sid} » doit avoir une URL rtsp://")
        seen.add(sid)
    cfg["cameras"] = cameras
    return cfg


def main():
    parser = argparse.ArgumentParser(description="Interface web de visionnage de caméras")
    parser.add_argument("-c", "--config", default="config.yaml")
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("--version", action="version", version=f"rtsp-web {__version__}")
    args = parser.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    cfg = load_config(args.config)
    mtx = cfg.get("mediamtx") or {}
    st = cfg.get("storage") or {}
    state_dir = st.get("state_dir", "/var/lib/rtsp-web")
    os.makedirs(state_dir, exist_ok=True)

    storage = Storage(nas_dir=st.get("nas_dir"),
                      local_dir=st.get("local_dir", os.path.join(state_dir, "pending")),
                      state_dir=state_dir, keep_days=st.get("keep_days", 0))
    detect_ids = [c["id"] for c in cfg["cameras"] if c.get("detection")]
    settings = SettingsStore(os.path.join(state_dir, "settings.json"), detect_ids,
                             cfg.get("detection_defaults"))
    species = SpeciesStore(storage)
    analyzer = Analyzer(cfg.get("ai"), storage, state_dir, species=species)
    rtsp_port = int(mtx.get("rtsp_port", 8554))
    video = cfg.get("video") or {}
    recorder = Recorder(storage,
                        playback_url=mtx.get("playback", "http://127.0.0.1:9996"),
                        recordings_dir=video.get("recordings_dir", "/var/lib/mediamtx/recordings"),
                        buffer_minutes=video.get("buffer_minutes", 30))
    detectors = {cid: Detector(cid, f"rtsp://127.0.0.1:{rtsp_port}/{cid}", settings, storage,
                               recorder, analyzer)
                 for cid in detect_ids}

    def record_for(cid):
        # Enregistrement continu seulement en position Enregistrement avec vidéo
        if cid not in detectors:
            return recorder.record_config(False)
        s = settings.get(cid)
        return recorder.record_config(s["mode"] == "record" and s["video"])

    manager = CameraManager(cfg["cameras"], MediaMTX(mtx.get("api", "http://127.0.0.1:9997")),
                            record_config=record_for)
    settings.subscribe(lambda _cid: manager.request_sync())

    manager.start()
    storage.start()
    recorder.start()
    analyzer.start()
    stats = Stats(storage, settings, detectors,
                  {c["id"]: c.get("name", c["id"]) for c in cfg["cameras"]},
                  site=cfg.get("site"), weather=cfg.get("weather"),
                  period=(cfg.get("activity") or {}).get("period", "day"), species=species)
    stats.start()
    for det in detectors.values():
        det.start()

    def shutdown(signum, _frame):
        log.info("arrêt demandé (signal %d)", signum)
        for det in detectors.values():
            det.stop()
        for det in detectors.values():
            det.join(timeout=5)
        stats.surveillance.close()
        sys.exit(0)

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    ctx = {"cfg": cfg, "manager": manager, "settings": settings, "storage": storage,
           "detectors": detectors, "recorder": recorder, "stats": stats,
           "species": species, "analyzer": analyzer,
           "storage_info": {"nas_dir": storage.nas_dir, "config": os.path.abspath(args.config)}}
    app = create_app(ctx)
    server = cfg.get("server") or {}
    host, port = server.get("host", "0.0.0.0"), int(server.get("port", 8080))
    log.info("rtsp-web %s — interface web sur http://%s:%d/", __version__, host, port)
    try:
        from waitress import serve
        serve(app, host=host, port=port, threads=12, ident="rtsp-web")
    except ImportError:
        log.warning("waitress absent : utilisation du serveur de développement Flask")
        app.run(host=host, port=port, threaded=True)


if __name__ == "__main__":
    main()
