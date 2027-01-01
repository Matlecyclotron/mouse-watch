/* SPDX-License-Identifier: GPL-3.0-or-later
   Actogramme en heure locale. Les nuits portent la date du soir. */
(() => {
  const get = id => document.getElementById(id);
  const rows = JSON.parse(get("actogram-data").textContent);
  if (!rows.length) return;
  const plot = get("actogram-plot");
  const section = plot.closest("section");
  const origin = Number(plot.dataset.origin);
  const pageSize = 31, left = 54, top = 27, height = 18;
  const last = rows.length - 1;
  let index = last, visit = 0, width, first, end, stripe, marker;
  const date = i => rows[i].date.split("-").reverse().join("/");
  const y = i => top + (i - first + .5) * height;
  const x = time => {
    const [h, m, s] = time.split(":").map(Number);
    return left + ((h - origin + 24) % 24 + m / 60 + s / 3600) * width / 24;
  };

  function shape(name, attrs, text) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", name);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    if (text !== undefined) el.textContent = text;
    plot.append(el);
    return el;
  }

  function show() {
    const row = rows[index], item = row.visits[visit];
    stripe.setAttribute("y", y(index) - height / 2);
    marker.setAttribute("visibility", item ? "visible" : "hidden");
    const detail = [date(index), row.site];
    if (item) {
      marker.setAttribute("cx", x(item.time));
      marker.setAttribute("cy", y(index));
      detail.push(`Présence ${visit + 1}/${row.visits.length}`, item.time + " UTC" + item.offset,
                  item.label, item.camera);
      if (item.members > 1) detail.push(item.members + " présences regroupées");
    } else detail.push("Aucune présence enregistrée");
    if (!row.observed) detail.push("Surveillance nulle ou inconnue");
    if (row.rise) detail.push("Lever " + row.rise.slice(0, 5));
    if (row.setting) detail.push("Coucher " + row.setting.slice(0, 5));
    get("actogram-reading").textContent = detail.join(" · ");
    plot.setAttribute("aria-valuenow", index + 1);
    plot.setAttribute("aria-valuetext", detail.join(", "));
    get("visit-prev").disabled = visit === 0;
    get("visit-next").disabled = visit + 1 >= row.visits.length;
  }

  function draw() {
    // Former les pages à partir de la date la plus récente.
    end = rows.length - Math.floor((last - index) / pageSize) * pageSize;
    first = Math.max(0, end - pageSize);
    width = plot.clientWidth - left - 18;
    const bottom = top + height * (end - first);
    plot.setAttribute("height", bottom + 6);
    plot.replaceChildren();
    get("actogram-prev").disabled = first === 0;
    get("actogram-next").disabled = end === rows.length;
    get("actogram-dates").textContent = first === end - 1 ? date(first) : date(first) + " – " + date(end - 1);
    const step = width < 400 ? 6 : width < 720 ? 3 : 2;
    for (let h = 0; h <= 24; h += step) {
      const px = left + h * width / 24;
      shape("line", { x1: px, x2: px, y1: top, y2: bottom, stroke: "var(--line-2)" });
      shape("text", { x: px, y: 16, "text-anchor": "middle" }, ((origin + h) % 24) + " h");
    }
    stripe = shape("rect", { width: plot.clientWidth, height, fill: "var(--selected)" });
    for (let i = first; i < end; i++) {
      const row = rows[i], py = y(i);
      if (row.rise && row.setting) {
        const a = x(row.rise), b = x(row.setting);
        const bands = a < b ? [[a, b]] : [[left, b], [a, left + width]];
        for (const [start, stop] of bands) {
          shape("rect", { x: start, y: py - height / 2, width: stop - start, height,
                          fill: "var(--warn)", opacity: .09 });
        }
      }
      shape("text", { x: left - 8, y: py + 4, "text-anchor": "end" }, date(i).slice(0, 5));
      shape("line", { x1: left, x2: left + width, y1: py, y2: py, stroke: "var(--line)" });
    }
    for (const key of ["rise", "setting"]) {
      let path = "";
      for (let i = first; i < end; i++) {
        const row = rows[i], prev = rows[i - 1];
        if (!row[key]) continue;
        const connected = i > first && prev[key] && prev.site_id === row.site_id;
        const px = x(row[key]);
        path += (connected ? "L" : "M") + px + " " + y(i);
        if (!connected) shape("circle", { cx: px, cy: y(i), r: 2, class: key });
      }
      if (path) shape("path", { d: path, class: key, fill: "none", "stroke-width": 2 });
    }
    for (let i = first; i < end; i++) {
      for (const item of rows[i].visits) {
        shape("circle", { cx: x(item.time), cy: y(i), r: 3, fill: "var(--accent)", stroke: "var(--screen)" });
      }
    }
    marker = shape("circle", { r: 6, fill: "none", stroke: "var(--text)", "stroke-width": 1.5 });
    show();
  }

  function select(i, n = 0) {
    index = Math.max(0, Math.min(last, i));
    visit = Math.max(0, Math.min(rows[index].visits.length - 1, n));
    if (index < first || index >= end) draw();
    else show();
  }
  get("actogram-prev").onclick = () => select(first - 1);
  get("actogram-next").onclick = () => select(end);
  get("visit-prev").onclick = () => select(index, visit - 1);
  get("visit-next").onclick = () => select(index, visit + 1);
  plot.addEventListener("keydown", event => {
    const keys = { ArrowUp: [index - 1], ArrowDown: [index + 1],
      ArrowLeft: [index, visit - 1], ArrowRight: [index, visit + 1],
      Home: [0], End: [last], PageUp: [index - pageSize], PageDown: [index + pageSize] };
    if (Object.hasOwn(keys, event.key)) {
      event.preventDefault();
      select(...keys[event.key]);
    }
  });
  plot.addEventListener("click", event => {
    const box = plot.getBoundingClientRect();
    const i = first + Math.floor((event.clientY - box.top - top) / height);
    if (i < first || i >= end) return;
    let nearest = 0, distance = Infinity;
    rows[i].visits.forEach((v, n) => {
      const d = Math.abs(x(v.time) - (event.clientX - box.left));
      if (d < distance) { distance = d; nearest = n; }
    });
    select(i, nearest);
  });
  section.hidden = false;
  get("actogram-sun-note").hidden = rows.every(r => r.rise && r.setting);
  draw();
  let measured = plot.clientWidth;
  new ResizeObserver(() => {
    if (plot.clientWidth !== measured) { measured = plot.clientWidth; draw(); }
  }).observe(plot);
})();
