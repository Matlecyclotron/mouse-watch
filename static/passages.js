/* SPDX-License-Identifier: GPL-3.0-or-later
   Copyright (C) 2026 Les contributeurs de rtsp-web */
/* Page Passages : photos classées par jour (ou par nuit), marquage par espèce. */
(() => {
  const PAGE = 200;
  const nightsBox = document.getElementById("nights");
  const filter = document.getElementById("camera-filter");
  const tagFilter = document.getElementById("tag-filter");
  const SPECIAL = { "": "Non marqué", false: "Fausse alerte" };
  const AI_TEXT = { animal: "animal", person: "personne", vehicle: "véhicule", empty: "rien vu" };
  const pct = v => `${Math.round(v * 100)} %`;
  let species = [];                        // [{key, name, group, latin, count}]
  let groups = [];                         // [[clé de groupe, intitulé], …]
  let names = { ...SPECIAL };              // clé -> nom affiché
  let latins = {};                         // clé -> nom latin (liste et référence)
  let reference = {};                      // espèces proposables hors de la liste
  let quick = [];                          // espèces des touches 1 à 6
  const moreBtn = document.getElementById("more");
  const dialog = document.getElementById("viewer");
  const video = document.getElementById("viewer-video");
  const photo = document.getElementById("viewer-img");
  const switcher = document.getElementById("viewer-switch");
  const BATCH_MAX = 500;
  let events = [];
  let loaded = false;
  let current = null;
  let selecting = false;
  const selected = new Set();
  let lastClicked = null;                  // pour la sélection d'une plage (Maj + clic)

  function card(ev) {
    const fig = document.createElement("figure");
    fig.className = "thumb";
    fig.id = ev.id;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.setAttribute("aria-label", `Passage de ${RW.fmtTime(ev.start)}`);
    if (selecting) btn.setAttribute("aria-pressed", String(selected.has(ev.id)));
    if (selected.has(ev.id)) fig.classList.add("selected");
    const media = document.createElement("span");
    media.className = "media";
    const img = document.createElement("img");
    img.loading = "lazy";
    img.src = `/api/events/${ev.id}/thumb`;
    img.alt = "";
    media.append(img);
    const sp = ev.species || {};
    if (ev.tag) {
      const tag = document.createElement("span");
      tag.className = "tag-badge" + (ev.tag_source === "ai" ? " ai" : "");
      const auto = ev.tag_source === "ai" && sp.key === ev.tag && sp.state === "done"
        ? ` (auto, ${pct(sp.conf)})` : ev.tag_source === "ai" ? " (auto)" : "";
      tag.textContent = (names[ev.tag] || ev.tag) + auto;
      if (auto) tag.title = `Marqué automatiquement : ${tag.textContent}`;
      media.append(tag);
    } else if (sp.state === "done" && sp.top?.length) {
      // Proposition de l'identification, non marquée : à vérifier
      const tag = document.createElement("span");
      tag.className = "tag-badge proposal";
      tag.textContent = `${spName(sp.key)} ? ${pct(sp.conf)}`;
      tag.title = "Proposition de l'identification automatique, à confirmer";
      media.append(tag);
    } else if (ev.ai.state === "pending") {
      const tag = document.createElement("span");
      tag.className = "ai-badge";
      tag.textContent = "analyse…";
      media.append(tag);
    }
    if (ev.clip_state === "ok") {
      const badge = document.createElement("span");
      badge.className = "clip-badge";
      badge.textContent = "▶ vidéo";
      media.append(badge);
    }
    const check = document.createElement("span");
    check.className = "check";
    check.setAttribute("aria-hidden", "true");
    check.textContent = selected.has(ev.id) ? "✓" : "";
    media.append(check);
    btn.append(media);
    btn.addEventListener("click", e => (selecting ? toggle(ev, e.shiftKey) : open(ev)));
    const cap = document.createElement("figcaption");
    const a = document.createElement("span");
    a.textContent = filter.value ? RW.fmtTime(ev.start) : `${ev.camera_name} · ${RW.fmtTime(ev.start)}`;
    const b = document.createElement("span");
    b.className = "muted";
    b.textContent = `${RW.fmtNumber(ev.duration)} s`;
    if (ev.continues) {
      // Morceau d'une présence plus longue que la durée maximale d'un passage
      b.textContent += " · suite";
      b.title = ev.continues_start ? `Suite du passage de ${RW.fmtTime(ev.continues_start)}` : "Suite d'un passage";
    }
    cap.append(a, b);
    fig.append(btn, cap);
    return fig;
  }

  function render() {
    const groups = new Map();
    for (const ev of events) {
      const key = RW.groupKey(ev.start);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(ev);
    }
    nightsBox.replaceChildren(...[...groups].map(([key, list]) => {
      const section = document.createElement("section");
      section.className = "stack";
      section.style.gap = ".6rem";
      const head = document.createElement("div");
      head.className = "row";
      const h2 = document.createElement("h2");
      h2.textContent = RW.groupLabel(key);
      const count = document.createElement("span");
      count.className = "muted small";
      count.textContent = `${list.length} passage${list.length > 1 ? "s" : ""}`;
      const nightLabel = document.createElement("label");
      nightLabel.className = "night-check";
      const nightBox = document.createElement("input");
      nightBox.type = "checkbox";
      const inNight = list.filter(ev => selected.has(ev.id)).length;
      nightBox.checked = inNight === list.length;
      nightBox.indeterminate = inNight > 0 && inNight < list.length;
      nightBox.addEventListener("change", () => {
        list.forEach(ev => (nightBox.checked ? selected.add(ev.id) : selected.delete(ev.id)));
        refreshSelection();
      });
      nightLabel.append(nightBox, RW.unitWord() === "nuit" ? "Toute la nuit" : "Toute la journée");
      head.append(h2, count, nightLabel);
      const grid = document.createElement("div");
      grid.className = "thumbs";
      grid.append(...list.map(card));
      section.append(head, grid);
      return section;
    }));
    document.getElementById("empty").hidden = events.length > 0;
    nightsBox.classList.toggle("selecting", selecting);
    updateBar();
  }

  /* ---------- Sélection et actions groupées ---------- */
  const bar = document.getElementById("selbar");
  const status = document.getElementById("sel-status");
  const plural = (n, word) => `${n} ${word}${n > 1 ? "s" : ""}`;

  function toggle(ev, range) {
    if (range && lastClicked && lastClicked !== ev.id) {
      const a = events.findIndex(e => e.id === lastClicked), b = events.indexOf(ev);
      if (a >= 0) {
        const add = !selected.has(ev.id);
        events.slice(Math.min(a, b), Math.max(a, b) + 1).forEach(e => (add ? selected.add(e.id) : selected.delete(e.id)));
      }
    } else if (selected.has(ev.id)) {
      selected.delete(ev.id);
    } else {
      selected.add(ev.id);
    }
    lastClicked = ev.id;
    refreshSelection();
  }

  function refreshSelection() {
    const y = window.scrollY;
    render();
    window.scrollTo(0, y);
  }

  function updateBar() {
    // Les passages qui ne sont plus affichés (filtre, suppression) quittent la sélection
    const shown = new Set(events.map(e => e.id));
    [...selected].forEach(id => { if (!shown.has(id)) selected.delete(id); });
    bar.hidden = !selecting;
    const n = selected.size;
    const withClip = events.filter(e => selected.has(e.id) && e.clip_state === "ok").length;
    document.getElementById("sel-count").textContent =
      n ? `${plural(n, "passage")} sélectionné${n > 1 ? "s" : ""}` + (withClip ? ` (dont ${withClip} avec vidéo)` : "")
        : "Aucun passage sélectionné";
    const tooMany = n > BATCH_MAX;
    document.getElementById("sel-download").disabled = !n || tooMany;
    document.getElementById("sel-delete").disabled = !n || tooMany;
    document.getElementById("sel-tag").disabled = !n || tooMany;
    document.getElementById("sel-none").disabled = !n;
    if (tooMany) status.textContent = `Au plus ${BATCH_MAX} passages par action : réduisez la sélection.`;
  }

  function setSelecting(on) {
    selecting = on;
    if (!on) { selected.clear(); lastClicked = null; status.textContent = ""; }
    document.getElementById("select-toggle").setAttribute("aria-pressed", String(on));
    document.getElementById("select-toggle").textContent = on ? "Terminer la sélection" : "Sélectionner";
    refreshSelection();
  }

  function busy(on) {
    bar.querySelectorAll("button, select").forEach(el => { el.disabled = on; });
    if (!on) updateBar();
  }

  const fmtSize = bytes => bytes >= 1e9 ? `${RW.fmtNumber(bytes / 1e9)} Go` : `${RW.fmtNumber(bytes / 1e6)} Mo`;

  async function downloadSelection() {
    const ids = [...selected];
    const videos = document.getElementById("sel-content").value === "all";
    busy(true);
    status.textContent = `Préparation de l'archive (${plural(ids.length, "passage")})…`;
    try {
      const res = await RW.api("/api/events/archive", { method: "POST", body: { ids, videos } });
      const a = document.createElement("a");
      a.href = res.url;
      a.download = res.name;
      document.body.append(a); a.click(); a.remove();
      status.textContent = `Archive prête : ${plural(res.files, "fichier")}, ${fmtSize(res.size)}.` +
        (res.missing ? ` ${plural(res.missing, "fichier")} n'a pu être lu (liste dans l'archive).` : "");
    } catch (err) {
      status.textContent = `Téléchargement impossible : ${err.message}`;
    } finally {
      busy(false);
    }
  }

  async function deleteSelection() {
    const ids = [...selected];
    const withClip = events.filter(e => selected.has(e.id) && e.clip_state === "ok").length;
    const what = withClip ? "les photos et les vidéos" : "les photos";
    if (!confirm(`Supprimer définitivement ${what} de ${plural(ids.length, "passage")} ?\n` +
                 "Cette action est irréversible. Les passages resteront comptés dans les données d'activité, " +
                 "sauf ceux marqués « fausse alerte ».")) return;
    busy(true);
    status.textContent = "Suppression en cours…";
    try {
      const res = await RW.api("/api/events/delete", { method: "POST", body: { ids } });
      const gone = new Set(res.deleted);
      events = events.filter(e => !gone.has(e.id));
      gone.forEach(id => selected.delete(id));
      status.textContent = `${plural(res.deleted.length, "passage")} supprimé${res.deleted.length > 1 ? "s" : ""}.` +
        (res.failed.length ? ` ${plural(res.failed.length, "échec")} : ${res.failed[0].error} Les passages concernés restent sélectionnés.` : "");
      refreshSelection();
    } catch (err) {
      status.textContent = `Suppression impossible : ${err.message}`;
    } finally {
      busy(false);
    }
  }

  function confirmFalseAlarm(count) {
    return confirm(`Classer ${plural(count, "passage")} en fausse alerte ?\n` +
      "Les vidéos des passages marqués, y compris les segments associés, seront supprimées définitivement. Les photos seront conservées.");
  }

  function applyUserTag(ev, tag) {
    ev.tag = tag;
    ev.tag_source = tag ? "user" : "";
    ev.clip_due = null;
    if (tag === "false") ev.clip_state = "none";
  }

  async function tagSelection(choice) {
    const ids = [...selected];
    if (choice === "false" && !confirmFalseAlarm(ids.length)) return;
    const tag = choice === "none" ? "" : choice;
    busy(true);
    status.textContent = "Marquage en cours…";
    try {
      const res = await RW.api("/api/events/tag", { method: "POST", body: { ids, tag } });
      const done = new Set(res.tagged);
      events.forEach(e => { if (done.has(e.id)) applyUserTag(e, tag); });
      // Avec un filtre de marquage actif, les passages qui n'y répondent plus disparaissent
      events = events.filter(matchesFilter);
      status.textContent = `${plural(res.tagged.length, "passage")} marqué${res.tagged.length > 1 ? "s" : ""} « ${(names[tag] || tag).toLowerCase()} ».`;
      loadSpecies();
      refreshSelection();
    } catch (err) {
      status.textContent = `Marquage impossible : ${err.message}`;
    } finally {
      busy(false);
    }
  }
  const tagSelect = document.getElementById("sel-tag");
  tagSelect.addEventListener("change", () => {
    const choice = tagSelect.value;
    tagSelect.selectedIndex = 0;            // revient sur « Choisir… »
    if (choice && selected.size) tagSelection(choice);
  });

  document.getElementById("select-toggle").addEventListener("click", () => setSelecting(!selecting));
  document.getElementById("sel-done").addEventListener("click", () => setSelecting(false));
  document.getElementById("sel-all").addEventListener("click", () => {
    events.forEach(e => selected.add(e.id));
    refreshSelection();
  });
  document.getElementById("sel-none").addEventListener("click", () => { selected.clear(); refreshSelection(); });
  document.getElementById("sel-download").addEventListener("click", downloadSelection);
  document.getElementById("sel-delete").addEventListener("click", deleteSelection);
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && selecting && !dialog.open) setSelecting(false);
  });


  async function load(reset = true) {
    const params = new URLSearchParams({ limit: PAGE });
    if (filter.value) params.set("camera", filter.value);
    if (tagFilter.value) params.set("tag", tagFilter.value);
    if (!reset && events.length) params.set("before", events[events.length - 1].start);
    const batch = await RW.api(`/api/events?${params}`);
    events = reset ? batch : events.concat(batch);
    loaded = true;
    moreBtn.hidden = batch.length < PAGE;
    render();
    // Extraits ou analyses en cours : rafraîchir la liste un peu plus tard
    clearTimeout(refreshTimer);
    if (events.some(ev => ev.clip_state === "pending" || ev.ai.state === "pending")) {
      refreshTimer = setTimeout(() => { if (!dialog.open && !selecting) load(); }, 8000);
    }
  }
  let refreshTimer = null;

  function show(which) {
    const hasClip = current?.clip_state === "ok";
    which = hasClip ? which : "photo";
    video.hidden = which !== "video";
    photoWrap.hidden = which !== "photo";
    drawBoxes();
    if (which === "video") video.play().catch(() => {}); else video.pause();
    switcher.querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.show === which)));
  }

  function showInfo(ev) {
    const clipNote = ev.clip_state === "ok" && ev.clip_due
      ? " · suppression vidéo prévue le " + new Date(ev.clip_due * 1000).toLocaleString("fr-FR")
      : { pending: " · extrait vidéo en préparation", failed: " · vidéo indisponible" }[ev.clip_state] || "";
    document.getElementById("viewer-info").textContent =
      `Durée ${RW.fmtNumber(ev.duration)} s · taille ${RW.fmtNumber(ev.size)} % de l'image` +
      (ev.continues ? ` · suite du passage de ${ev.continues_start ? RW.fmtTime(ev.continues_start) : "—"}` : "") +
      clipNote + (ev.location === "pending" ? " · en attente de copie sur le NAS" : "");
  }

  function open(ev) {
    current = ev;
    const d = new Date(ev.start * 1000);
    const hasClip = ev.clip_state === "ok";
    photo.src = `/api/events/${ev.id}/photo`;
    photo.alt = `Photo du passage, ${ev.camera_name}`;
    video.removeAttribute("src");
    if (hasClip) video.src = `/api/events/${ev.id}/clip`;
    video.load();
    switcher.hidden = !hasClip;
    closeDownloads();
    document.getElementById("viewer-dl-clip-item").hidden = !hasClip;
    document.getElementById("viewer-download-clip").href = `/api/events/${ev.id}/clip?download=1`;
    document.getElementById("viewer-dl-photo-info").textContent = "JPEG";
    document.getElementById("viewer-title").textContent =
      `${ev.camera_name} · ${d.toLocaleDateString("fr-FR", { day: "numeric", month: "long" })} à ${RW.fmtTime(ev.start)}`;
    showInfo(ev);
    showAi(ev);
    document.getElementById("viewer-download").href = `/api/events/${ev.id}/photo?download=1`;
    showTag();
    const i = events.indexOf(ev);
    document.getElementById("viewer-prev").disabled = i <= 0;
    document.getElementById("viewer-next").disabled = i < 0 || i >= events.length - 1;
    document.getElementById("viewer-pos").textContent = i < 0 ? "" : `${i + 1} / ${events.length}`;
    if (!dialog.open) dialog.showModal();
    show(hasClip ? "video" : "photo");
  }

  /* ---------- Espèces ---------- */
  const quickBox = document.getElementById("viewer-quick");
  const speciesSelect = document.getElementById("viewer-species");
  const tagButtons = document.querySelectorAll("#viewer-tags button");
  const newForm = document.getElementById("new-species");

  function optgroups(select, { keep }) {
    // Conserve les options fixes (les « keep » premières), remplace les groupes d'espèces
    while (select.children.length > keep) select.lastElementChild.remove();
    for (const [g, label] of groups) {
      const list = species.filter(sp => sp.group === g);
      if (!list.length) continue;
      const og = document.createElement("optgroup");
      og.label = label;
      list.forEach(sp => og.append(new Option(sp.name, sp.key)));
      select.append(og);
    }
  }

  async function loadSpecies() {
    const data = await RW.api("/api/species");
    species = data.species;
    groups = data.groups;
    names = { ...SPECIAL };
    latins = {};
    reference = {};
    (data.reference || []).forEach(sp => { reference[sp.key] = sp; latins[sp.key] = sp.latin; });
    species.forEach(sp => { names[sp.key] = sp.name; if (sp.latin) latins[sp.key] = sp.latin; });
    // Touches 1 à 6 : les espèces les plus marquées, complétées par l'ordre de la liste
    quick = [...species].sort((a, b) => b.count - a.count || a.rank - b.rank)
      .filter(sp => sp.count > 0).slice(0, 6);
    for (const sp of [...species].sort((a, b) => a.rank - b.rank)) {
      if (quick.length >= 6) break;
      if (!quick.includes(sp)) quick.push(sp);
    }
    const filterValue = tagFilter.value;
    optgroups(tagFilter, { keep: 5 });
    tagFilter.value = filterValue;
    optgroups(document.getElementById("sel-tag"), { keep: 3 });
    speciesSelect.replaceChildren(new Option("Autre espèce…", ""));
    optgroups(speciesSelect, { keep: 1 });
    speciesSelect.append(new Option("＋ Nouvelle espèce…", "__new"));
    quickBox.replaceChildren(...quick.map((sp, i) => {
      const b = document.createElement("button");
      b.type = "button";
      b.dataset.tag = sp.key;
      b.title = `Touche ${i + 1}`;
      b.append(sp.name);
      const k = document.createElement("span");
      k.className = "key";
      k.textContent = i + 1;
      b.append(k);
      b.addEventListener("click", () => setTag(sp.key));
      return b;
    }));
    const keep = document.getElementById("ex-keep");
    const keepValue = keep.value;
    optgroups(keep, { keep: 2 });
    keep.value = keepValue;
    if (current) showTag();
    if (loaded) render();
  }

  function showTag() {
    const tag = current?.tag || "";
    tagButtons.forEach(b => b.setAttribute("aria-pressed", String(b.dataset.tag === tag)));
    quickBox.querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.tag === tag)));
    speciesSelect.value = quick.some(sp => sp.key === tag) || tag in SPECIAL ? "" : tag;
    showSpecies();
  }

  /* ---------- Identification de l'espèce (BioCLIP 2) ---------- */
  const spBar = document.getElementById("viewer-sp");
  const spProps = document.getElementById("viewer-sp-props");
  const spNote = document.getElementById("viewer-sp-note");
  const confirmBtn = document.getElementById("viewer-confirm");
  const spName = key => names[key] || reference[key]?.name || key;

  function showSpecies() {
    const sp = current?.species || {};
    const top = sp.state === "done" ? sp.top || [] : [];
    spProps.replaceChildren(...top.map(item => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "sp-prop";
      b.setAttribute("aria-pressed", String(current.tag === item.key));
      const name = document.createElement("span");
      name.textContent = spName(item.key);
      b.append(name);
      if (latins[item.key]) {
        const lat = document.createElement("i");
        lat.className = "latin";
        lat.textContent = latins[item.key];
        b.append(lat);
      }
      const score = document.createElement("span");
      score.className = "score";
      score.textContent = pct(item.score);
      b.append(score);
      const outside = !names[item.key];
      if (outside) {
        b.classList.add("outside");
        b.title = "Espèce absente de votre liste : un clic l'y ajoute et marque le passage";
      } else {
        b.title = "Marquer le passage de cette espèce";
      }
      b.addEventListener("click", () => chooseProposal(item.key));
      return b;
    }));
    const autoTag = current && current.tag_source === "ai" && current.tag && current.tag !== "false";
    confirmBtn.hidden = !autoTag;
    if (autoTag) {
      const key = document.createElement("span");
      key.className = "key";
      key.textContent = "C";
      confirmBtn.replaceChildren(`Confirmer « ${spName(current.tag)} »`, key);
    }
    spNote.textContent =
      sp.state === "pending" || (current?.ai.state === "pending" && sp.state !== "done") ? "identification en cours…" :
      sp.state === "failed" ? "identification impossible" :
      autoTag ? "marqué automatiquement : confirmez ou choisissez une autre espèce" :
      current?.tag_source === "user" && top.length ? "votre marquage prime sur les propositions" : "";
    spBar.hidden = !top.length && !spNote.textContent;
  }

  async function chooseProposal(key) {
    if (!names[key]) {
      // Espèce de référence : ajoutée à la liste, avec son nom latin
      try {
        await RW.api("/api/species", { method: "POST", body: { reference: key } });
        await loadSpecies();
      } catch (err) {
        alert(`Ajout de l'espèce impossible : ${err.message}`);
        return;
      }
    }
    await setTag(key);
  }
  confirmBtn.addEventListener("click", () => { if (current?.tag) setTag(current.tag); });

  const matchesFilter = ev => {
    const f = tagFilter.value;
    if (!f) return true;
    if (f === "notfalse") return ev.tag !== "false";
    if (f === "review") return (ev.tag_source === "ai" && ev.tag !== "false") ||
                               (!ev.tag && ev.species?.state === "done");
    return ev.tag === (f === "none" ? "" : f);
  };

  async function setTag(tag) {
    if (!current || (tag === "false" && !confirmFalseAlarm(1))) return;
    const target = current;
    try {
      const res = await RW.api(`/api/events/${target.id}/tag`, { method: "PUT", body: { tag } });
      // Le marquage s'étend aux autres morceaux de la même présence
      const done = new Set(res.tagged || [target.id]);
      for (const e of [target, ...events]) {
        if (done.has(e.id)) applyUserTag(e, tag);
      }
      if (current && done.has(current.id) && dialog.open && tag === "false") open(current);
      else {
        showTag();
        if (current) showInfo(current);
      }
      render();
    } catch (err) {
      alert(`Marquage impossible : ${err.message}`);
    }
  }
  tagButtons.forEach(b => b.addEventListener("click", () => setTag(b.dataset.tag)));
  speciesSelect.addEventListener("change", () => {
    const v = speciesSelect.value;
    if (v === "__new") {
      newForm.hidden = false;
      document.getElementById("new-species-status").textContent = "";
      document.getElementById("new-species-name").focus();
      showTag();
    } else if (v) {
      setTag(v);
    }
  });
  newForm.addEventListener("submit", async e => {
    e.preventDefault();
    const name = document.getElementById("new-species-name").value.trim();
    const group = document.getElementById("new-species-group").value;
    try {
      const sp = await RW.api("/api/species", { method: "POST", body: { name, group } });
      newForm.hidden = true;
      document.getElementById("new-species-name").value = "";
      await loadSpecies();
      await setTag(sp.key);
      loadSpecies();
    } catch (err) {
      document.getElementById("new-species-status").textContent = err.message;
    }
  });
  document.getElementById("new-species-cancel").addEventListener("click", () => { newForm.hidden = true; });

  /* ---------- Verdict du détecteur automatique (MegaDetector) ---------- */
  const photoWrap = document.getElementById("viewer-photo");
  const boxesEl = document.getElementById("viewer-boxes");
  const boxesToggle = document.getElementById("viewer-boxes-toggle");

  function showAi(ev) {
    const chip = document.getElementById("viewer-ai");
    const ai = ev.ai;
    chip.className = "ai-chip";
    if (ai.state === "pending") {
      chip.textContent = "Détecteur : analyse en cours…";
    } else if (ai.state === "failed") {
      chip.textContent = "Détecteur : analyse impossible";
    } else if (ai.state === "done") {
      chip.classList.add(ai.label);
      chip.textContent = ai.label === "empty"
        ? "Détecteur : rien vu"
        : `Détecteur : ${AI_TEXT[ai.label]} (${pct(ai.conf)})`;
      if (ev.tag_source === "ai" && ev.tag === "false") chip.textContent += " → classé fausse alerte";
    }
    chip.hidden = !ai.state || ai.state === "off";
    boxesToggle.hidden = !(ai.detections || []).length;
    drawBoxes();
  }

  function drawBoxes() {
    const dets = current?.ai?.detections || [];
    boxesEl.hidden = boxesToggle.getAttribute("aria-pressed") !== "true" || photoWrap.hidden;
    if (!dets.length || !photo.naturalWidth) { boxesEl.replaceChildren(); return; }
    // Zone réellement occupée par l'image (object-fit: contain)
    const W = photo.clientWidth, H = photo.clientHeight;
    const scale = Math.min(W / photo.naturalWidth, H / photo.naturalHeight);
    const w = photo.naturalWidth * scale, h = photo.naturalHeight * scale;
    const ox = (W - w) / 2, oy = (H - h) / 2;
    boxesEl.replaceChildren(...dets.map(d => {
      const [x, y, bw, bh] = d.bbox;
      const box = document.createElement("div");
      box.className = `box ${d.category}`;
      Object.assign(box.style, { left: `${ox + x * w}px`, top: `${oy + y * h}px`,
                                 width: `${bw * w}px`, height: `${bh * h}px` });
      const label = document.createElement("span");
      label.textContent = `${AI_TEXT[d.category] || d.category} ${pct(d.conf)}`;
      box.append(label);
      return box;
    }));
  }
  photo.addEventListener("load", () => {
    drawBoxes();
    document.getElementById("viewer-dl-photo-info").textContent =
      `JPEG · ${photo.naturalWidth} × ${photo.naturalHeight}`;
  });
  window.addEventListener("resize", drawBoxes);
  boxesToggle.addEventListener("click", () => {
    boxesToggle.setAttribute("aria-pressed", String(boxesToggle.getAttribute("aria-pressed") !== "true"));
    drawBoxes();
  });

  function step(delta) {
    const i = events.indexOf(current) + delta;
    if (current && i >= 0 && i < events.length) open(events[i]);
  }
  document.getElementById("viewer-prev").addEventListener("click", () => step(-1));
  document.getElementById("viewer-next").addEventListener("click", () => step(1));
  // Clavier : flèches pour passer d'un passage à l'autre ; 1 à 6 : espèces
  // fréquentes, X : fausse alerte, 0 : non marqué, C : confirmer le marquage auto
  dialog.addEventListener("keydown", e => {
    if (e.key === "Escape" && !dlList.hidden) {
      // Échap ferme d'abord le menu « Télécharger », pas la fenêtre
      closeDownloads(true);
      e.preventDefault();
      return;
    }
    if (e.target.closest("video, input, select")) return;
    const n = Number(e.key);
    if (e.key === "ArrowLeft") { step(-1); e.preventDefault(); }
    else if (e.key === "ArrowRight") { step(1); e.preventDefault(); }
    else if (e.key === "x" || e.key === "X") { setTag("false"); e.preventDefault(); }
    else if (e.key === "0") { setTag(""); e.preventDefault(); }
    else if ((e.key === "c" || e.key === "C") && !confirmBtn.hidden) { confirmBtn.click(); e.preventDefault(); }
    else if (n >= 1 && n <= quick.length) { setTag(quick[n - 1].key); e.preventDefault(); }
  });

  switcher.querySelectorAll("button").forEach(b => b.addEventListener("click", () => show(b.dataset.show)));
  /* ---------- Menu « Télécharger » ---------- */
  const dlToggle = document.getElementById("viewer-dl-toggle");
  const dlList = document.getElementById("viewer-dl-list");
  function closeDownloads(focus = false) {
    dlList.hidden = true;
    dlToggle.setAttribute("aria-expanded", "false");
    if (focus) dlToggle.focus();
  }
  dlToggle.addEventListener("click", () => {
    const open = dlList.hidden;
    dlList.hidden = !open;
    dlToggle.setAttribute("aria-expanded", String(open));
    if (open) dlList.querySelector("li:not([hidden]) a")?.focus();
  });
  dlList.addEventListener("click", e => { if (e.target.closest("a")) closeDownloads(); });
  dialog.addEventListener("click", e => { if (!e.target.closest(".dl-menu")) closeDownloads(); });
  dlList.addEventListener("focusout", e => {
    if (!e.relatedTarget || !e.relatedTarget.closest(".dl-menu")) closeDownloads();
  });

  dialog.addEventListener("close", () => {
    closeDownloads();
    video.pause();
    newForm.hidden = true;
    // Les passages qui ne répondent plus au filtre disparaissent à la fermeture
    events = events.filter(matchesFilter);
    render();
  });

  document.getElementById("viewer-close").addEventListener("click", () => dialog.close());
  document.getElementById("viewer-delete").addEventListener("click", async () => {
    if (!current || !confirm("Supprimer ce passage (photo et vidéo) ?")) return;
    try {
      await RW.api(`/api/events/${current.id}`, { method: "DELETE" });
      events = events.filter(ev => ev.id !== current.id);
      selected.delete(current.id);
      dialog.close();
      render();
    } catch (err) {
      alert(`Suppression impossible : ${err.message}`);
    }
  });
  filter.addEventListener("change", () => load());
  tagFilter.addEventListener("change", () => load());

  /* ---------- Export des données ---------- */
  const exportDialog = document.getElementById("export-dialog");
  const $ex = id => document.getElementById(id);
  const isoDay = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  function exportUrl() {
    const params = new URLSearchParams();
    const period = $ex("ex-period").value;
    $ex("ex-dates").hidden = period !== "custom";
    if (period === "custom") {
      if ($ex("ex-from").value) params.set("depuis", $ex("ex-from").value);
      if ($ex("ex-to").value) params.set("jusqu", $ex("ex-to").value);
    } else if (period !== "all") {
      const d = new Date();
      d.setDate(d.getDate() - Number(period));
      params.set("depuis", isoDay(d));
    }
    if ($ex("ex-camera").value) params.set("camera", $ex("ex-camera").value);
    params.set("retenus", $ex("ex-keep").value);
    params.set("format", document.querySelector('input[name="ex-format"]:checked').value);
    $ex("ex-download").href = `/api/export?${params}`;
  }
  exportDialog.addEventListener("change", exportUrl);
  const night = RW.unitWord() === "nuit";
  document.querySelectorAll(".unit-word").forEach(el => { el.textContent = RW.unitWord(); });
  document.querySelectorAll(".unit-sheet").forEach(el => { el.textContent = night ? "Nuits civiles" : "Jours"; });
  if (night) {
    $ex("ex-period").options[0].text = "7 dernières nuits";
    $ex("ex-period").options[1].text = "30 dernières nuits";
    $ex("ex-from-label").textContent = "Nuit du";
    $ex("ex-to-label").textContent = "à la nuit du";
  }
  $ex("export-open").addEventListener("click", async () => {
    exportUrl();
    exportDialog.showModal();
    try {
      const st = (await RW.api("/api/status")).stats;
      $ex("ex-status").textContent =
        !st.site ? "Coordonnées du site absentes de config.yaml : les colonnes soleil, lune et météo resteront vides." :
        !st.weather.enabled ? "Météo désactivée dans config.yaml : les colonnes météo resteront vides." :
        st.weather.error ? `Attention, ${st.weather.error}` :
        st.weather.last ? `Météo à jour au ${new Date(st.weather.last * 1000).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" })} (Open-Meteo).` :
        "Météo en cours de récupération.";
    } catch { $ex("ex-status").textContent = ""; }
  });
  $ex("ex-close").addEventListener("click", () => exportDialog.close());
  moreBtn.addEventListener("click", () => load(false));

  // Note sur le tri automatique
  RW.api("/api/status").then(st => {
    const note = document.getElementById("ai-note");
    if (st.ai.enabled && st.ai.state === "error") {
      note.textContent = `Tri automatique indisponible : ${st.ai.error}`;
      note.hidden = false;
    } else if (st.ai.enabled) {
      note.textContent = "Le tri automatique masque les fausses alertes. Dans « Marquage », choisissez « Fausses alertes » pour vérifier les vidéos avant leur suppression au bout de sept jours.";
      note.hidden = st.ai.on_empty !== "hide";
    }
  }).catch(() => {});

  loadSpecies().catch(() => {}).then(() => load()).then(() => {
    const id = location.hash.slice(1);
    const ev = id && events.find(e => e.id === id);
    if (ev) open(ev);
  }).catch(err => {
    nightsBox.textContent = `Chargement impossible : ${err.message}`;
  });
})();
