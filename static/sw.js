/* SPDX-License-Identifier: GPL-3.0-or-later
   Copyright (C) 2026 Les contributeurs de rtsp-web */
/* Service worker de l'application installée sur le téléphone (version 6.3).

   Il ne garde en cache que la page « hors connexion » et ce qu'elle affiche :
   les passages, photos et extraits viennent toujours du serveur, pour ne
   jamais montrer un marquage périmé ni remplir la mémoire du téléphone.
   Servi à la racine (/sw.js) pour couvrir tout le site ; le numéro de
   version, passé dans l'adresse, renouvelle le cache à chaque mise à jour. */
const VERSION = new URL(self.location.href).searchParams.get("v") || "0";
const CACHE = `rtsp-web-${VERSION}`;
const OFFLINE = "/hors-connexion";
const PRECACHE = [OFFLINE, `/static/app.css?v=${VERSION}`, "/static/icon.svg"];

self.addEventListener("install", event => {
  event.waitUntil(caches.open(CACHE)
    .then(cache => cache.addAll(PRECACHE.map(url => new Request(url, { cache: "reload" }))))
    .then(() => self.skipWaiting()));
});

self.addEventListener("activate", event => {
  event.waitUntil(caches.keys()
    .then(keys => Promise.all(keys.filter(k => k.startsWith("rtsp-web-") && k !== CACHE)
                                  .map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", event => {
  const req = event.request;
  if (req.method !== "GET") return;                     // écritures : jamais interceptées
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  if (req.mode === "navigate") {
    // Serveur injoignable (Tailscale coupé) ou relais sans réponse (502-504) :
    // page « hors connexion » plutôt qu'une erreur du navigateur.
    event.respondWith(fetch(req)
      .then(res => (res.status >= 502 && res.status <= 504 ? offline() : res))
      .catch(offline));
  } else if (url.pathname.startsWith("/static/")) {
    event.respondWith(fetch(req).catch(() => caches.match(req)
      .then(hit => hit || Response.error())));
  }
  // API, photos et extraits : réseau uniquement, sans passer par le cache.
});

async function offline() {
  return (await caches.match(OFFLINE)) ||
    new Response("Serveur injoignable.", { status: 503, headers: { "Content-Type": "text/plain; charset=utf-8" } });
}
