"use strict";
(() => {
  // Progressive enhancement: open account edit drawers in place without leaving the dashboard.
  function closeAddDrawer() {
    const add = document.getElementById("add-drawer");
    if (add) add.hidden = true;
    document.querySelectorAll("a.add-trigger").forEach(link => link.setAttribute("aria-expanded", "false"));
  }

  function closeAll(exceptId) {
    if (exceptId) closeAddDrawer();
    document.querySelectorAll("tr.edit-drawer:not([hidden])").forEach(row => {
      if (row.id !== exceptId) row.hidden = true;
    });
    document.querySelectorAll("a.edit-trigger[aria-expanded='true']").forEach(link => {
      if ("edit-row-" + link.dataset.edit !== exceptId) link.setAttribute("aria-expanded", "false");
    });
  }

  document.addEventListener("click", event => {
    const addTrigger = event.target.closest("a.add-trigger");
    if (addTrigger && !event.metaKey && !event.ctrlKey && !event.shiftKey) {
      const addDrawer = document.getElementById("add-drawer");
      if (addDrawer) {
        event.preventDefault();
        const opening = addDrawer.hidden;
        closeAll(null);
        addDrawer.hidden = !opening;
        addTrigger.setAttribute("aria-expanded", opening ? "true" : "false");
        if (opening) addDrawer.querySelector("input[name='nickname']")?.focus();
      }
      return;
    }
    const trigger = event.target.closest("a.edit-trigger[data-edit]");
    if (trigger && !event.metaKey && !event.ctrlKey && !event.shiftKey) {
      const drawer = document.getElementById("edit-row-" + trigger.dataset.edit);
      if (drawer) {
        event.preventDefault();
        const opening = drawer.hidden;
        closeAll(opening ? drawer.id : null);
        drawer.hidden = !opening;
        trigger.setAttribute("aria-expanded", opening ? "true" : "false");
        if (opening) {
          const input = drawer.querySelector("input[name='nickname']");
          if (input) input.focus();
        }
      }
      return;
    }
    const cancel = event.target.closest("button.drawer-cancel");
    if (cancel && cancel.closest("#add-drawer")) {
      closeAddDrawer();
      document.querySelector("a.add-trigger")?.focus();
      return;
    }
    if (cancel) {
      const drawer = cancel.closest("tr.edit-drawer");
      if (drawer) {
        drawer.hidden = true;
        const link = document.querySelector(`a.edit-trigger[data-edit="${drawer.dataset.id}"]`);
        if (link) {
          link.setAttribute("aria-expanded", "false");
          link.focus();
        }
      }
    }
  });

  // Close other inline <details> popovers when opening a new one so the table stays clean.
  document.addEventListener("toggle", event => {
    const opened = event.target;
    if (opened.matches("details.inline-pop") && opened.open) {
      document.querySelectorAll("details.inline-pop[open]").forEach(other => {
        if (other !== opened) other.open = false;
      });
    }
  }, true);

  document.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      const addOpen = document.getElementById("add-drawer");
      if (addOpen && !addOpen.hidden) {
        closeAddDrawer();
        document.querySelector("a.add-trigger")?.focus();
      }
      const openDrawer = document.querySelector("tr.edit-drawer:not([hidden])");
      if (openDrawer) {
        openDrawer.hidden = true;
        const link = document.querySelector(`a.edit-trigger[data-edit="${openDrawer.dataset.id}"]`);
        if (link) {
          link.setAttribute("aria-expanded", "false");
          link.focus();
        }
      }
      document.querySelectorAll("details.inline-pop[open]").forEach(d => { d.open = false; });
    }
  });
})();

// Accounts and Transactions: a click on a tab/chip/button or a form that reloads the page keeps the scroll position, so
// the thing you just used stays where it was instead of jumping to the top of the window (or to a #fragment).
(() => {
  const KEY = "acctScroll", kept = () => location.pathname === "/" || location.pathname === "/transactions";
  const save = () => {
    if (kept()) sessionStorage.setItem(KEY, JSON.stringify({y: window.scrollY, t: Date.now(), p: location.pathname}));
  };
  document.addEventListener("submit", save, true);
  document.addEventListener("click", event => {
    const link = event.target.closest(".owner-tabs a[href], .nw-tabs a[href], .nw-chips a[href], a.tx-leg[href], "
                                      + "a.tx-sum-item[href], .tx-confirm a[href], a.filter-chip[href], .filter-chip a[href], "
                                      + ".nw-acct-filter a[href]");
    if (link && !event.metaKey && !event.ctrlKey && !event.shiftKey) save();
  }, true);
  let saved = null;
  try { saved = JSON.parse(sessionStorage.getItem(KEY) || "null"); } catch (e) { saved = null; }
  sessionStorage.removeItem(KEY);
  if (saved && kept() && saved.p === location.pathname && Date.now() - saved.t < 15000 && !location.hash) {
    if ("scrollRestoration" in history) history.scrollRestoration = "manual";
    const go = () => window.scrollTo(0, saved.y);
    go();
    document.addEventListener("DOMContentLoaded", go, {once: true});
    window.addEventListener("load", go, {once: true});
  }
})();

// Transactions: filters apply as they change (no submit button). Without JS a noscript button appears.
(() => {
  const form = document.querySelector("form[data-autofilter]");
  if (!form) return;
  let timer = 0;
  const go = () => { window.clearTimeout(timer); form.requestSubmit(); };
  form.addEventListener("change", event => {
    if (event.target.matches("input[type=search], input[name=q]")) return; // q applies on input
    go();
  });
  const find = form.querySelector("input[name=q]");
  if (find) {
    find.addEventListener("input", () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => { sessionStorage.setItem("txFocus", "q"); form.requestSubmit(); }, 350);
    });
    if (sessionStorage.getItem("txFocus") === "q") {
      sessionStorage.removeItem("txFocus");
      find.focus();
      find.setSelectionRange(find.value.length, find.value.length);
    }
  }
})();

// L26 Transactions: a row's category chip opens a menu like the Accounts section chip. The menu is cloned from
// one <template> when first opened (a menu per row would triple the page). Without JS the Edit drawer still works.
(() => {
  const template = document.getElementById("tx-pick-tpl");
  if (!template) return;
  document.addEventListener("toggle", event => {
    const pop = event.target;
    if (!(pop instanceof HTMLDetailsElement) || !pop.matches("details.tx-pick") || !pop.open) return;
    let menu = pop.querySelector(".sec-menu");
    if (!menu) {
      menu = template.content.firstElementChild.cloneNode(true);
      menu.querySelector("input[name=row]").value = pop.dataset.row;
      menu.querySelector(".tx-apply-who")?.replaceChildren(document.createTextNode(pop.dataset.who));
      if (pop.dataset.rule !== "1") menu.querySelector(".tx-apply")?.remove();
      menu.querySelectorAll("button[name=pick]").forEach(b => {
        if (b.value === pop.dataset.cat) b.classList.add("active");
      });
      pop.appendChild(menu);
    }
    // Open downward unless that runs past the window and there is room above. Where both fit, the server's hint
    // (data-up: the last rows) wins, so the page itself never grows a scrollbar under the final rows.
    pop.classList.remove("up");
    const room = menu.getBoundingClientRect(), chip = pop.querySelector("summary").getBoundingClientRect();
    const below = room.bottom <= window.innerHeight, above = chip.top - room.height >= 0;
    pop.classList.toggle("up", below && above ? pop.dataset.up === "1" : !below && above ? true : below ? false
                                                                                           : pop.dataset.up === "1");
    menu.querySelector("button.sec-opt")?.focus({preventScroll: true});
  }, true);
  document.addEventListener("click", event => {      // a click anywhere else closes an open category menu
    document.querySelectorAll("details.tx-pick[open]").forEach(d => { if (!d.contains(event.target)) d.open = false; });
  });
})();

// L26 Transactions: the "✨ Auto-categorize with AI" checkbox saves as it changes (a plain form submit without JS).
(() => {
  document.querySelectorAll("form[data-autosubmit] input[type=checkbox]").forEach(box => {
    box.addEventListener("change", () => box.form.requestSubmit());
  });
})();

// L32 Projection chart: a crosshair and tooltip that snap to a year (mouse, touch, or the arrow keys).
// The numbers come from the server's preformatted data; everything shown is set with textContent.
(() => {
  const stackHidden = new Set();      // series hidden through the legend (Scenarios); kept across slider updates
  const setup = chart => {
    let data;
    try { data = JSON.parse(chart.dataset.chart); } catch (e) { return; }
    const plot = chart.querySelector(".stack-plot"), cross = chart.querySelector(".stack-cross"),
          tip = chart.querySelector(".stack-tip"), live = chart.querySelector(".stack-live"),
          col = chart.querySelector(".stack-plotcol");
    if (!plot || !cross || !tip || !col || !data.years) return;
    let current = data.years;
    // History: samples sit on real dates, so the crosshair uses their own x positions (index = nearest sample).
    const snap = !!(data.snap && data.plot && data.plot.x.length === data.rows.length);
    const at = i => snap ? data.plot.x[i] : 1000 * i / data.years;
    const row = (cls, name, value, strong) => {
      const line = document.createElement("div"), label = document.createElement("span"), figure = document.createElement("strong");
      line.className = "stack-tip-row";
      const mark = document.createElement("i");
      mark.className = cls;
      label.textContent = name;
      figure.textContent = value;
      line.append(mark, label, figure);
      return line;
    };
    function show(year) {
      year = Math.max(0, Math.min(data.years, year));
      current = year;
      const entry = data.rows[year];
      if (!entry) return;
      cross.setAttribute("d", "M" + at(year) + " 0V1000");
      cross.removeAttribute("hidden");
      const head = document.createElement("div");
      head.className = "stack-tip-head";
      head.textContent = entry.when;
      tip.replaceChildren(head);
      const filtered = data.plot && data.plot.series.some(s => stackHidden.has(s.k));
      if (!stackHidden.has("net") && !filtered) tip.append(row("stack-tline", "Net worth", entry.net));
      entry.parts.filter(p => !stackHidden.has(p[2])).forEach(([name, value, key]) => {
        tip.append(row("stack-tkey" + (/^[a-z][a-z0-9]*$/.test(key) ? " stack-c-" + key : ""), name, value));
      });
      tip.hidden = false;
      const width = col.getBoundingClientRect().width, x = width * at(year) / 1000, w = tip.offsetWidth;
      tip.style.left = Math.max(0, Math.min(width - w, x > width / 2 ? x - w - 12 : x + 12)) + "px";
      live.textContent = entry.when + (stackHidden.has("net") || filtered ? ": " : ": net worth " + entry.net + ". ") + entry.parts.filter(p => !stackHidden.has(p[2])).map(p => p[0] + " " + p[1]).join(", ") + ".";
    }
    const hide = () => { cross.setAttribute("hidden", ""); tip.hidden = true; };
    // Legend filter: refit the axis to what is still shown. Every sample of every series came with the page (data.plot),
    // so this redraws the bands, net line, gridlines, axis labels and end labels the way the server first drew them.
    const SVG = "http://www.w3.org/2000/svg", pd = data.plot;
    const make = (tag, attrs, text) => {
      const el = document.createElementNS(SVG, tag);
      Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, v));
      if (text !== undefined) el.textContent = text;
      return el;
    };
    const niceStep = span => {
      const raw = span / 4, power = Math.pow(10, Math.floor(Math.log10(raw)));
      for (const f of [1, 2, 2.5, 5, 10]) if (raw <= f * power) return f * power;
      return 10 * power;
    };
    const compact = v => {
      const a = Math.abs(v), sign = v < 0 ? "-" : "";
      const g = x => String(Number(x.toPrecision(6)));
      return sign + pd.sym + (a >= 1e6 ? g(a / 1e6) + "M" : a >= 1e4 ? g(a / 1e3) + "K" : Math.round(a).toLocaleString("en-US"));
    };
    const redraw = () => {
      if (!pd) return;
      const n = pd.x.length, showNet = !stackHidden.has("net"), s0 = pd.start || 0;
      let up = new Array(n).fill(0), down = new Array(n).fill(0);
      const shown = [];
      pd.series.filter(s => !stackHidden.has(s.k)).forEach(s => {
        const lower = s.d === "up" ? up : down;
        const upper = lower.map((r, i) => r + (s.d === "up" ? s.v[i] : -s.v[i]));
        shown.push({s, lower, upper});
        if (s.d === "up") up = upper; else down = upper;
      });
      // With everything shown the line is the server's net worth. With a series hidden it is the sum of the series
      // still shown (bands above zero minus debt/shortfall below), so it follows the filter instead of staying put.
      const filtered = pd.series.some(s => stackHidden.has(s.k));
      const net = filtered ? up.map((u, i) => u + down[i]) : pd.net;
      let top = Math.max(0, ...up), bottom = Math.min(0, ...down);
      if (showNet) { const seen = filtered ? net.slice(s0) : net; top = Math.max(top, ...seen); bottom = Math.min(bottom, ...seen); }
      const grid = plot.querySelectorAll(".stack-grid"), yaxis = chart.querySelector(".stack-yaxis"),
            ends = chart.querySelector(".stack-ends"), over = chart.querySelector(".scn-over");
      grid.forEach(g => g.remove());
      yaxis.replaceChildren();
      ends.replaceChildren();
      if (over) over.classList.toggle("stack-off", ["cash", "short", "debt"].some(k => stackHidden.has(k)));
      if (top === 0 && bottom === 0) return;
      const step = niceStep(top - bottom || 1), pad = (top - bottom) * 0.04, axisTop = top + pad,
            axisBottom = bottom < 0 ? bottom - pad : 0, span = axisTop - axisBottom || 1;
      const y = v => ((axisTop - v) / span * 1000).toFixed(1), px = v => (axisTop - v) / span * pd.h;
      const pts = (xs, vs) => xs.map((x, i) => x + "," + y(vs[i]));
      shown.forEach(({s, lower, upper}) => {
        const poly = plot.querySelector('polygon[data-series="' + s.k + '"]');
        if (poly) poly.setAttribute("points", pts(pd.x.slice(s0), upper.slice(s0)).concat(pts(pd.x.slice(s0), lower.slice(s0)).reverse()).join(" "));
        const lo = Math.min(lower[n - 1], upper[n - 1]), hi = Math.max(lower[n - 1], upper[n - 1]);
        if ((hi - lo) / span * pd.h >= 16) {
          const mid = px((lo + hi) / 2), g = make("g", {"class": "stack-end", "data-series": s.k});
          g.append(make("circle", {"class": "stack-c-" + s.k, cx: 6, cy: mid.toFixed(1), r: 4}),
                   make("text", {x: 16, y: (mid + 4).toFixed(1)}, s.l));
          ends.append(g);
        }
      });
      const line = plot.querySelector(".stack-net");
      const from = filtered ? s0 : Math.max(s0 - 1, 0);
      if (line) line.setAttribute("points", pts(pd.x.slice(from), net.slice(from)).join(" "));
      const rough = plot.querySelector(".hist-rough");
      if (rough) { rough.setAttribute("points", pts(pd.x.slice(0, s0 + 1), net.slice(0, s0 + 1)).join(" ")); rough.classList.toggle("stack-off", filtered); }
      const before = plot.querySelector(".stack-band") || line;
      for (let t = Math.ceil(axisBottom / step - 1e-9) * step; t <= axisTop + 1e-9; t += step) {
        plot.insertBefore(make("path", {"class": "stack-grid" + (Math.abs(t) < 1e-9 ? " stack-zero" : ""),
                                        "vector-effect": "non-scaling-stroke", d: "M0 " + y(t) + "H1000"}), before);
        yaxis.append(make("text", {x: "100%", dx: -4, y: Math.min(px(t) + 4, pd.h - 3).toFixed(1), "text-anchor": "end"}, compact(t)));
      }
      const dot = chart.querySelector(".scn-low"), dotText = chart.querySelector(".scn-low-text");
      if (dot && pd.low) {
        const cy = px(pd.low.level);
        dot.setAttribute("cy", cy.toFixed(1));
        if (dotText) dotText.setAttribute("y", Math.max(14, cy - 9).toFixed(1));
      }
    };
    const apply = () => {
      chart.querySelectorAll("[data-series]").forEach(el => {
        const key = el.dataset.series, off = stackHidden.has(key);
        if (el.classList.contains("stack-lkey")) el.setAttribute("aria-pressed", String(!off));
        else el.classList.toggle("stack-off", off);
      });
    };
    // Click hides or shows one series; Option-click shows only that one (Option-click it again to show all).
    chart.querySelectorAll(".stack-lkey").forEach(button => button.addEventListener("click", event => {
      const key = button.dataset.series;
      if (event.altKey) {
        const all = Array.from(chart.querySelectorAll(".stack-lkey")).map(b => b.dataset.series);
        const alone = all.every(k => (k === key) !== stackHidden.has(k));
        stackHidden.clear();
        if (!alone) all.forEach(k => { if (k !== key) stackHidden.add(k); });
      } else if (stackHidden.has(key)) stackHidden.delete(key);
      else stackHidden.add(key);
      apply();
      redraw();
      hide();
    }));
    apply();
    if (stackHidden.size) redraw();
    const year = e => {
      const r = plot.getBoundingClientRect(), frac = (e.clientX - r.left) / r.width;
      if (!snap) return Math.round(data.years * frac);
      const xs = data.plot.x, target = 1000 * frac;
      let best = 0;
      for (let i = 1; i < xs.length; i++) if (Math.abs(xs[i] - target) < Math.abs(xs[best] - target)) best = i;
      return best;
    };
    plot.addEventListener("pointermove", e => show(year(e)));
    plot.addEventListener("pointerdown", e => show(year(e)));
    plot.addEventListener("pointerleave", hide);
    plot.addEventListener("focus", () => show(current));
    plot.addEventListener("blur", hide);
    plot.addEventListener("keydown", e => {
      const step = {ArrowLeft: -1, ArrowRight: 1, Home: -data.years, End: data.years}[e.key];
      if (step === undefined) return;
      e.preventDefault();
      show(current + step);
    });
  };
  document.querySelectorAll(".stack-chart[data-chart]").forEach(setup);
  window.stackChartSetup = setup;     // L33: the Scenarios tab re-wires the chart it swaps in
})();

// L33 Scenarios: moving a slider re-renders only the result area (verdict, tiles, chart, table). The browser fetches the
// SAME URL the form would open plus fragment=1; the server answers with trusted, escaped HTML that is adopted node by
// node (no innerHTML). The sliders are never replaced, so a drag is never interrupted. Without this script the
// "Update" button submits the form to the same URL.
(() => {
  const root = document.getElementById("scn");
  const form = document.getElementById("scn-form");
  const out = document.getElementById("scn-out");
  const save = document.getElementById("scn-save");
  if (!root || !form || !out || !save) return;
  root.classList.add("scn-js");
  const symbol = root.dataset.symbol || "$";
  const money = v => (v < 0 ? "-" : "") + symbol + Math.round(Math.abs(v)).toLocaleString("en-US");
  const plural = (n, word) => n + " " + word + (n === 1 ? "" : "s");
  const inText = m => m === 0 ? "now" : m % 12 === 0 ? "in " + plural(m / 12, "year") : m < 12 ? "in " + plural(m, "month")
    : "in " + (Math.round(m / 12 * 10) / 10) + " years";
  const span = m => m === 0 ? "for good" : m % 12 === 0 ? plural(m / 12, "year") : plural(m, "month");
  const format = (label, v) => {
    switch (label.dataset.kind) {
      case "money": return money(v);
      case "months": return ["gap", "jobdur", "job2dur"].includes(label.dataset.id) ? span(v) : inText(v);
      case "count": return v + (v === 1 ? " child" : " children");
      case "pct": return v.toFixed(1) + "%";
      case "pct0": return v.toFixed(0) + "%";
      case "pct3": return v.toFixed(3) + "%";
      case "plain1": return "$" + v.toFixed(1);
      default: return String(v);
    }
  };
  const copy = (name, value) => {
    const hidden = save.querySelector('input[data-copy="' + name + '"]') || save.querySelector('input[name="' + name + '"]');
    if (hidden) hidden.value = value;
  };
  let timer = 0, controller = null;
  const refresh = () => {
    const params = new URLSearchParams(new FormData(form));
    params.set("fragment", "1");
    if (controller) controller.abort();
    controller = new AbortController();
    root.classList.add("scn-loading");
    fetch("/?" + params.toString(), { credentials: "same-origin", signal: controller.signal, headers: { Accept: "text/html" } })
      .then(r => { if (!r.ok) throw new Error(r.status); return r.text(); })
      .then(html => {
        const doc = new DOMParser().parseFromString(html, "text/html");
        out.replaceChildren(...Array.from(doc.body.childNodes).map(n => document.adoptNode(n)));
        out.querySelectorAll(".stack-chart[data-chart]").forEach(c => window.stackChartSetup && window.stackChartSetup(c));
        root.classList.remove("scn-loading");
      })
      .catch(e => {
        if (e.name === "AbortError") return;
        root.classList.remove("scn-loading", "scn-js");      // fall back to the Update button
      });
  };
  root.addEventListener("input", e => {
    const el = e.target;
    if (el.form !== form || !el.name || el.name === "f") return;
    if (el.type === "range") {
      const label = el.closest(".scn-field"), output = label && label.querySelector(".scn-val");
      if (output) output.textContent = format(label, parseFloat(el.value));
    }
    copy(el.name, el.type === "checkbox" ? (el.checked ? "1" : "0") : el.value);
    clearTimeout(timer);
    timer = setTimeout(refresh, 150);
  });
  form.addEventListener("submit", e => { if (root.classList.contains("scn-js")) { e.preventDefault(); clearTimeout(timer); refresh(); } });
})();

// Transactions: category chips are a multi-select (a click adds or removes one, via the link, at once). A double-click/
// double-tap shows only that category (again = all); Option-click shows every category but that one (again = all).
// The first click of a double-click has already started loading; its second click either lands on this page (detail 2)
// or, on a fast reload, on the new one: the old chip's "only this one" link is remembered for half a second for that case.
// Cmd/Ctrl/Shift-click keeps the browser's own behaviour (new tab, etc.).
(() => {
  const KEY = "txChipClick", DOUBLE_MS = 500;
  const name = chip => chip.textContent.replace(/\s+\S+\s*·.*$/, "").trim();
  let last = null;
  try { last = JSON.parse(sessionStorage.getItem(KEY) || "null"); } catch (e) { last = null; }
  sessionStorage.removeItem(KEY);
  document.addEventListener("click", event => {
    const chip = event.target.closest("a.tx-leg[data-solo]");
    if (!chip || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    if (event.altKey && chip.dataset.except) { location.href = chip.dataset.except; return; }
    if (event.detail >= 2) { location.href = chip.dataset.solo; return; }
    if (last && last.n === name(chip) && Date.now() - last.t < DOUBLE_MS) { location.href = last.solo; return; }
    sessionStorage.setItem(KEY, JSON.stringify({n: name(chip), solo: chip.dataset.solo, t: Date.now()}));
    location.href = chip.href;
  });
})();

// Cash flows (Transactions): drag across the month columns to average just those months. The tiles and the dotted line
// recalculate as you drag; a plain click on one column is still a link to that month; Reset (or Escape) puts the open
// period's average back, and "Open these months" turns the drag into a real range filter. Without script (or pointer
// events) nothing changes: the server-rendered average for the open period stays.
(() => {
  const monthName = key => new Date(Date.UTC(+key.slice(0, 4), +key.slice(5, 7) - 1, 1))
    .toLocaleDateString("en-US", {month: "short", year: "numeric", timeZone: "UTC"});

  const setup = box => {
    const svg = box.querySelector(".sv-plot");
    if (!svg || !window.PointerEvent) return;
    const cols = Array.from(svg.querySelectorAll(".sv-col"));
    const tile = {in: box.querySelector('[data-avg="in"]'), out: box.querySelector('[data-avg="out"]'),
                  net: box.querySelector('[data-avg="net"]')};
    const caption = box.querySelector("[data-avg-caption]"), reset = box.querySelector("[data-avg-reset]");
    const open = box.querySelector("[data-avg-open]"), line = svg.querySelector(".sv-avg"), label = svg.querySelector(".sv-avgl");
    if (!cols.length || !tile.in || !tile.out || !tile.net || !caption || !reset || !open || !line || !label) return;
    const n = cols.length, left = +svg.dataset.left, slot = +svg.dataset.slot, y0 = +svg.dataset.y0, scale = +svg.dataset.scale;
    const symbol = svg.dataset.symbol, money = new Intl.NumberFormat("en-US", {style: "currency", currency: svg.dataset.currency});
    const original = {tiles: ["in", "out", "net"].map(k => [tile[k].textContent, tile[k].title]), caption: caption.textContent,
                      y: line.getAttribute("y1"), label: label.textContent, labelY: label.getAttribute("y")};
    const compact = v => {                      // the same short form as the server ($23.2k, -$850)
      const size = Math.round(Math.abs(v));
      return (v < 0 ? "-" : "") + symbol + (size >= 1000 ? (size / 1000).toFixed(1).replace(/\.0$/, "") + "k" : String(size));
    };
    let anchor = -1, last = -1, active = false, dragged = false, suppress = false;

    const indexAt = event => {
      const box = svg.getBoundingClientRect(), x = (event.clientX - box.left) / box.width * svg.viewBox.baseVal.width;
      return Math.max(0, Math.min(n - 1, Math.floor((x - left) / slot)));
    };
    const paint = (a, b) => cols.forEach((col, i) => col.classList.toggle("is-picked", a >= 0 && i >= Math.min(a, b) && i <= Math.max(a, b)));
    const restore = () => {
      ["in", "out", "net"].forEach((k, i) => { tile[k].textContent = original.tiles[i][0]; tile[k].title = original.tiles[i][1]; });
      caption.textContent = original.caption;
      line.setAttribute("y1", original.y); line.setAttribute("y2", original.y);
      label.textContent = original.label; label.setAttribute("y", original.labelY);
      paint(-1, -1);
      reset.hidden = open.hidden = true;
      anchor = last = -1;
    };
    const summarize = (a, b) => {
      const picked = cols.slice(Math.min(a, b), Math.max(a, b) + 1);
      const whole = picked.filter(col => !col.dataset.partial);        // the month in progress is never averaged
      if (!whole.length) return;
      const k = whole.length;
      const avgIn = whole.reduce((s, col) => s + +col.dataset.in, 0) / k, avgOut = whole.reduce((s, col) => s + +col.dataset.out, 0) / k;
      const net = avgIn - avgOut;
      [["in", avgIn], ["out", avgOut], ["net", net]].forEach(([key, value]) => {
        tile[key].textContent = compact(value);
        tile[key].title = money.format(value);
      });
      const y = (y0 - net * scale).toFixed(1);
      line.setAttribute("y1", y); line.setAttribute("y2", y);
      label.textContent = compact(net); label.setAttribute("y", (y0 - net * scale + 4).toFixed(1));
      const first = whole[0].dataset.month, end = whole[k - 1].dataset.month;
      caption.textContent = "Selected: " + monthName(first) + (k > 1 ? " to " + monthName(end) : "") + " · " + k + " month" + (k > 1 ? "s" : "");
      reset.hidden = open.hidden = false;
      open.href = svg.dataset.rangeHref.replace("FROMMONTH", first).replace("TOMONTH", end);
    };

    const move = event => {
      const i = indexAt(event);
      if (i === last) return;
      last = i; dragged = true;
      paint(anchor, last); summarize(anchor, last);
    };
    const finish = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", finish);
      window.removeEventListener("pointercancel", finish);
      active = false;
      suppress = dragged;                         // the click that follows a drag must not follow the link
      setTimeout(() => { suppress = false; }, 0);
    };
    svg.addEventListener("pointerdown", event => {
      if (event.button !== 0 || active) return;
      active = true; dragged = false; anchor = last = indexAt(event);
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", finish);
      window.addEventListener("pointercancel", finish);
    });
    svg.addEventListener("click", event => { if (suppress) { event.preventDefault(); event.stopPropagation(); } }, true);
    svg.addEventListener("dragstart", event => event.preventDefault());
    // A mouse press must not leave focus on the link under it (its hover card would stay open); the keyboard still reaches it.
    svg.addEventListener("mousedown", event => event.preventDefault());
    reset.addEventListener("click", restore);
    document.addEventListener("keydown", event => { if (event.key === "Escape" && !reset.hidden) restore(); });
  };
  document.querySelectorAll(".tx-saved").forEach(setup);
})();
