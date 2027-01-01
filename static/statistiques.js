/* SPDX-License-Identifier: GPL-3.0-or-later
   Graphique d’activité local, sans dépendance réseau. */
(() => {
  const plot = document.getElementById("activity-plot");
  const points = JSON.parse(document.getElementById("activity-data").textContent);
  if (!points.length) return;
  const reading = document.getElementById("activity-reading");
  const meanLabel = document.getElementById("activity-average").textContent;
  const buttons = document.querySelectorAll(".activity-chart [data-metric]");
  const labels = points.map(p => p.date.split("-").reverse().join("/"));
  const format = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 2 });
  const number = n => n === null ? "—" : format.format(n);
  const last = points.length - 1;
  let index = last, metric = "rate", average = "trend";
  let left, step, cursor;
  const x = i => left + (i + .5) * step;

  function shape(name, attributes, text) {
    const node = document.createElementNS("http://www.w3.org/2000/svg", name);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
    if (text !== undefined) node.textContent = text;
    plot.append(node);
    return node;
  }

  function select(i) {
    index = Math.max(0, Math.min(last, i));
    const p = points[index];
    cursor.setAttribute("x", x(index) - Math.max(2, step) / 2);
    const notes = [labels[index], number(p.count) + (p.count === 1 ? " présence" : " présences"),
      p.seconds === null ? "Durée inconnue" : number(p.seconds / 3600) + " h surveillées",
      p.rate === null ? "Taux indisponible" : number(p.rate) + " pour 100 h",
      p[average] === null ? meanLabel + " indisponible" :
        meanLabel + " de " + number(p[average]) + (metric === "rate" ? " pour 100 h" : "")];
    if (!p.finished) notes.push("Période en cours");
    if (p.historical) notes.push("Durée estimée");
    reading.textContent = notes.join(" · ");
    plot.setAttribute("aria-valuenow", index + 1);
    plot.setAttribute("aria-valuetext", reading.textContent);
  }

  function draw() {
    plot.replaceChildren();
    const width = plot.clientWidth, bottom = plot.clientHeight - 28;
    const max = points.reduce((m, p) => Math.max(m, p[metric] || 0, p[average] || 0), 0);
    const scale = 10 ** Math.floor(Math.log10((max || 4) / 4));
    const tick = Math.max(metric === "count" ? 1 : .01, Math.ceil(max / 4 / scale) * scale);
    const y = value => bottom - value * (bottom - 12) / (tick * 4);
    left = Math.max(36, number(tick * 4).length * 8 + 10);
    step = (width - left - 22) / points.length;
    if (step <= 0) return;
    cursor = shape("rect", { y: 6, width: Math.max(step, 2), height: bottom - 6, fill: "var(--selected)" });
    for (let k = 0; k <= 4; k++) {
      const row = y(k * tick);
      shape("line", { x1: left, x2: width - 12, y1: row, y2: row, stroke: "var(--line-2)" });
      shape("text", { x: left - 8, y: row + 4, "text-anchor": "end" }, number(k * tick));
    }
    const bar = Math.min(52, step * .7);
    let path = "", connected = false;
    points.forEach((p, i) => {
      const value = p[metric], mean = p[average];
      if (value !== null) {
        shape("rect", { x: x(i) - bar / 2, y: Math.min(bottom - 2, y(value)), width: bar,
          height: Math.max(2, bottom - y(value)), rx: Math.min(bar / 3, 3), fill: "var(--accent)" });
      } else if (step > 12 || i === 0 || points[i - 1][metric] !== null || i % Math.ceil(12 / step) === 0) {
        shape("text", { x: x(i), y: bottom - 5, "text-anchor": "middle" }, "×");
      }
      if (mean !== null) {
        path += (connected ? "L" : "M") + x(i) + " " + y(mean);
        if (!connected || step > 30) shape("circle", { cx: x(i), cy: y(mean), r: 3, fill: "var(--warn)" });
      }
      connected = mean !== null;
    });
    if (path) shape("path", { d: path, fill: "none", stroke: "var(--warn)", "stroke-width": 2.5 });
    const intervals = Math.min(last, Math.max(1, Math.floor((width - left - 22) / 68)));
    for (let j = 0; j <= intervals; j++) {
      const i = intervals ? Math.round(j * last / intervals) : 0;
      shape("text", { x: x(i), y: bottom + 21, "text-anchor": "middle" }, labels[i].slice(0, 5));
    }
    select(index);
  }

  buttons.forEach(button => button.addEventListener("click", () => {
    metric = button.dataset.metric;
    average = metric === "rate" ? "trend" : "mean";
    buttons.forEach(b => b.setAttribute("aria-pressed", String(b === button)));
    document.getElementById("activity-measure").textContent =
      metric === "rate" ? "Présences pour 100 h" : "Nombre de présences";
    draw();
  }));
  plot.addEventListener("keydown", event => {
    const keys = { ArrowLeft: index - 1, ArrowDown: index - 1, ArrowRight: index + 1,
      ArrowUp: index + 1, Home: 0, End: last };
    if (Object.hasOwn(keys, event.key)) {
      event.preventDefault();
      select(keys[event.key]);
    }
  });
  function inspect(event) {
    const i = Math.floor((event.clientX - plot.getBoundingClientRect().left - left) / step);
    if (i !== index) select(i);
  }
  plot.addEventListener("pointerdown", inspect);
  plot.addEventListener("pointermove", inspect);
  plot.closest("section").hidden = false;
  draw();
  new ResizeObserver(draw).observe(plot);
})();
