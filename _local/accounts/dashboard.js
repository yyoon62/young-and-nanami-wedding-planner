"use strict";
(() => {
  // Progressive enhancement: open account edit drawers in place without leaving the dashboard.
  function closeAll(exceptId) {
    document.querySelectorAll("tr.edit-drawer:not([hidden])").forEach(row => {
      if (row.id !== exceptId) row.hidden = true;
    });
    document.querySelectorAll("a.edit-trigger[aria-expanded='true']").forEach(link => {
      if ("edit-row-" + link.dataset.edit !== exceptId) link.setAttribute("aria-expanded", "false");
    });
  }

  document.addEventListener("click", event => {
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
      cross.setAttribute("d", "M" + (1000 * year / data.years) + " 0V1000");
      cross.removeAttribute("hidden");
      const head = document.createElement("div");
      head.className = "stack-tip-head";
      head.textContent = entry.when;
      tip.replaceChildren(head, row("stack-tline", "Net worth", entry.net));
      entry.parts.filter(p => !stackHidden.has(p[2])).forEach(([name, value, key]) => {
        tip.append(row("stack-tkey" + (/^[a-z]+$/.test(key) ? " stack-c-" + key : ""), name, value));
      });
      tip.hidden = false;
      const width = col.getBoundingClientRect().width, x = width * year / data.years, w = tip.offsetWidth;
      tip.style.left = Math.max(0, Math.min(width - w, x > width / 2 ? x - w - 12 : x + 12)) + "px";
      live.textContent = entry.when + ": net worth " + entry.net + ". " + entry.parts.filter(p => !stackHidden.has(p[2])).map(p => p[0] + " " + p[1]).join(", ") + ".";
    }
    const hide = () => { cross.setAttribute("hidden", ""); tip.hidden = true; };
    const apply = () => {
      chart.querySelectorAll("[data-series]").forEach(el => {
        const key = el.dataset.series, off = stackHidden.has(key);
        if (el.classList.contains("stack-lkey")) el.setAttribute("aria-pressed", String(!off));
        else el.classList.toggle("stack-off", off);
      });
    };
    chart.querySelectorAll(".stack-lkey").forEach(button => button.addEventListener("click", () => {
      const key = button.dataset.series;
      if (stackHidden.has(key)) stackHidden.delete(key); else stackHidden.add(key);
      apply();
      hide();
    }));
    apply();
    const year = e => { const r = plot.getBoundingClientRect(); return Math.round(data.years * (e.clientX - r.left) / r.width); };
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
  let saved = null;
  try { saved = root.dataset.saved ? JSON.parse(root.dataset.saved) : null; } catch (e) { saved = null; }
  const mark = document.querySelector(".scn-unsaved");
  const money = v => (v < 0 ? "-" : "") + symbol + Math.round(Math.abs(v)).toLocaleString("en-US");
  const plural = (n, word) => n + " " + word + (n === 1 ? "" : "s");
  const inText = m => m === 0 ? "now" : m % 12 === 0 ? "in " + plural(m / 12, "year") : m < 12 ? "in " + plural(m, "month")
    : "in " + (Math.round(m / 12 * 10) / 10) + " years";
  const span = m => m % 12 === 0 ? plural(m / 12, "year") : plural(m, "month");
  const format = (label, v) => {
    switch (label.dataset.kind) {
      case "money": return money(v);
      case "months": return label.dataset.id === "gap" || label.dataset.id === "jobdur" ? span(v) : inText(v);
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
  const differs = () => {
    if (!saved || !mark) return;
    const changed = Object.keys(saved).some(k => {
      const el = form.elements[k];
      if (!el) return false;
      const v = el.type === "checkbox" ? (el.checked ? 1 : 0) : parseFloat(el.value);
      return Math.abs(v - saved[k]) > 1e-6;
    });
    mark.hidden = !changed;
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
    differs();
    clearTimeout(timer);
    timer = setTimeout(refresh, 150);
  });
  form.addEventListener("submit", e => { if (root.classList.contains("scn-js")) { e.preventDefault(); clearTimeout(timer); refresh(); } });
  differs();
})();
