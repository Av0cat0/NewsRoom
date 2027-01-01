"use strict";
/* The portfolio board. Every metric is a widget in WIDGETS; GridStack moves and resizes them, ECharts draws the charts.
   All text from outside (names, headlines) goes through textContent, in chart tooltips too. */
const $ = (id) => document.getElementById(id);
function el(tag, props, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (k === "class") e.className = v; else if (k === "text") e.textContent = v; else if (k === "style") e.style.cssText = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else if (v !== false && v != null) e.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(3)) if (kid != null && kid !== false) e.append(kid.nodeType ? kid : document.createTextNode(kid));
  return e;
}
let toastTimer;
function toast(msg) { const t = $("toast"); t.textContent = msg; t.classList.add("on"); clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove("on"), 3600); }
async function api(path, body) {
  const res = await fetch("/api/portfolio/" + path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
  const data = await res.json().catch(() => ({}));
  if (!res.ok) { const e = new Error(data.error || "Something went wrong. Try again."); e.known = !!data.error; throw e; }
  return data;
}
const failText = (e) => (e.known ? e.message : "Cannot reach the NewsRoom service. Is it running?");
const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : "#");

// ---- numbers and dates ---------------------------------------------------------------------------------
const missing = (v) => v == null || !isFinite(v);
function money(v, ccy, { sign = false, compact = false, digits } = {}) {
  if (missing(v)) return "-";
  const big = Math.abs(v) >= 1000;
  const o = { style: "currency", currency: ccy, currencyDisplay: "narrowSymbol", signDisplay: sign ? "exceptZero" : "auto" };
  if (compact && Math.abs(v) >= 10000) Object.assign(o, { notation: "compact", maximumFractionDigits: 1 });
  else { const d = digits ?? (big ? 0 : 2); Object.assign(o, { minimumFractionDigits: Math.min(d, 2), maximumFractionDigits: d }); }
  try { return new Intl.NumberFormat("en-US", o).format(v); } catch (e) { return v.toFixed(2) + " " + ccy; }
}
const price = (v, ccy) => money(v, ccy, { digits: Math.abs(v) < 10 ? 4 : 2 });
/** A price of one unit, v in shekels or the instrument's own currency. Where Tel Aviv quotes agorot (inst.agorot), it is
    shown and typed in agorot; what is sent to the server and every amount of money stay in shekels. */
const perUnit = (inst) => (inst.agorot ? 100 : 1);
const unitPrice = (v, inst) => (!inst.agorot ? price(v, inst.currency) : missing(v) ? "-" : num(v * 100, Math.abs(v) < .1 ? 4 : 2) + " ag");
function pct(v, { sign = true, digits = 1 } = {}) {
  if (missing(v)) return "-";
  return new Intl.NumberFormat("en-US", { style: "percent", minimumFractionDigits: digits, maximumFractionDigits: digits, signDisplay: sign ? "exceptZero" : "negative" }).format(v);
}
const num = (v, d = 2) => (missing(v) ? "-" : new Intl.NumberFormat("en-US", { maximumFractionDigits: d }).format(v));
const day = (iso) => (iso ? new Date(iso.slice(0, 10) + "T12:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "-");
const month = (ym) => new Date(ym + "-15T12:00:00").toLocaleDateString("en-GB", { month: "short", year: "2-digit" });
const tone = (v) => (missing(v) || Math.abs(v) < 1e-9 ? "" : v > 0 ? "pos" : "neg");
const signed = (v, text) => el("span", { class: tone(v) }, (tone(v) === "pos" ? "▲ " : tone(v) === "neg" ? "▼ " : "") + text);
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const series = (i) => css("--s" + (i + 1));

function mix(a, b, t) {
  const p = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16)), x = p(a), y = p(b);
  return "#" + x.map((v, i) => Math.round(v + (y[i] - v) * t).toString(16).padStart(2, "0")).join("");
}
/** Diverging colour: red below, grey at zero, blue above. full = the size at which the colour is strongest. */
const diverge = (v, full) => mix(css("--mid"), css(v < 0 ? "--down" : "--up"), Math.min(1, Math.abs(v) / full));
function inkOn(hex) {
  const l = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((c) => (c <= .03928 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4));
  return .2126 * l[0] + .7152 * l[1] + .0722 * l[2] > .3 ? "#0b0b0b" : "#ffffff";
}

// ---- state ------------------------------------------------------------------------------------------------
let D = null, grid = null, editing = false, quiet = false;     // quiet: the board is being filled by code, do not save
const charts = new Map(), asTable = new Set();
let sort = { key: "c_value", dir: -1 };
const M = (v, o) => money(v, D.ccy, o);
const rangeName = { "1m": "past month", "3m": "past 3 months", "6m": "past 6 months", ytd: "this year", "1y": "past year", "3y": "past 3 years", all: "since start" };
const benchName = () => D.benches.find((b) => b.key === D.bench).name;
const enough = (text) => el("p", { class: "empty", text });

// ---- building blocks -----------------------------------------------------------------------------------------
const big = (text, cls) => el("div", { class: "big " + (cls || ""), text });
const note = (...t) => el("p", { class: "note" }, ...t);
/** An amount of money: when it differs from the last one shown at this place, its new digits pop in. key: the place, "widget.part". */
const amount = (key, text, tag = "span", cls = "") => Interactions.popNumber(el(tag, { class: cls }), text, key);
const bigM = (key, v, o, cls) => amount(key, M(v, o), "div", "big " + (cls || ""));
function bars(items, { fmt, width, title, money } = {}) {        // [{name, v}]; money: the key when the values are amounts, and each item has an id; on one shared baseline, negative values to the left
  const vals = items.map((i) => i.v), hi = Math.max(0, ...vals), lo = Math.min(0, ...vals), span = width || hi - lo || 1, zero = -lo / span * 100;
  return el("div", { class: "bars" }, items.map((i) => el("div", { class: "b", title: (title ? title(i) : i.name + ": " + fmt(i.v)) },
    el("span", { class: "n", dir: "auto", text: i.name }),
    el("span", { class: "t" }, el("i", { class: i.v < 0 ? "neg" : "", style: `width:${Math.abs(i.v) / span * 100}%;left:${i.v < 0 ? zero - Math.abs(i.v) / span * 100 : zero}%` }),
      lo < 0 ? el("u", { style: `left:${zero}%` }) : null),
    money ? amount(`${money}.${i.id}`, fmt(i.v), "span", "v") : el("span", { class: "v", text: fmt(i.v) }))));
}
function split(items) {                                              // one whole, up to six parts
  const colour = (i) => (i < 6 ? series(i) : css("--rest"));
  return [el("div", { class: "split", role: "img", "aria-label": items.map((i) => `${i.name} ${pct(i.pct, { sign: false })}`).join(", ") },
    items.map((it, i) => el("span", { style: `flex:${it.pct} 1 0;background:${colour(i)};color:${inkOn(colour(i))};${it.pct < .1 ? "padding:0" : ""}`, title: `${it.name}: ${pct(it.pct, { sign: false })}` },
      it.pct >= .1 ? pct(it.pct, { sign: false, digits: 0 }) : ""))),
    el("div", { class: "legend" }, items.map((it, i) => el("span", {}, el("i", { style: "background:" + colour(i) }), it.name + (it.pct < .1 ? " " + pct(it.pct, { sign: false }) : ""))))];
}
/** A short list where one is chosen, with a pill that glides. Returns {root, value, set}. */
function options(label, items, now, onPick, root = el("div", { class: "seg" })) {
  const buttons = items.map(([v, l]) => el("button", { type: "button", "aria-pressed": String(v === now), onclick: () => { if (v !== o.value) { o.set(v); if (onPick) onPick(v); } } }, l));
  const o = { root, value: now, set(v) { o.value = v; buttons.forEach((b, i) => b.setAttribute("aria-pressed", String(items[i][0] === v))); } };
  root.setAttribute("role", "group"); root.setAttribute("aria-label", label); root.append(...buttons); Interactions.glide(root); return o;
}
function table(cols, rows, cls) {                                     // cols: [label, isNumber]
  return el("table", { class: cls || "" }, el("thead", {}, el("tr", {}, cols.map(([l, n]) => el("th", { class: n ? "num" : "", text: l })))),
    el("tbody", {}, rows.map((r) => el("tr", {}, r.map((c, i) => el("td", { class: cols[i][1] ? "num" : "", dir: cols[i][1] ? false : "auto" }, c))))));
}
function tip(head, rows) {                                             // chart tooltip, as DOM so that names stay text
  return el("div", { class: "tip" }, el("div", { text: head }), rows.map(([color, value, label]) =>
    el("div", {}, color ? el("i", { style: "background:" + color }) : null, el("b", { text: value + " " }), el("span", { dir: "auto", text: label }))));
}
const baseChart = () => ({
  animation: !matchMedia("(prefers-reduced-motion: reduce)").matches, animationDuration: 250,
  textStyle: { fontFamily: 'system-ui, "Segoe UI", sans-serif', color: css("--muted") },
  tooltip: { backgroundColor: css("--panel"), borderColor: css("--line"), textStyle: { color: css("--ink"), fontSize: 12 }, appendTo: "body", extraCssText: "z-index:35" },
});
const axisLook = () => ({ axisLine: { lineStyle: { color: css("--axis") } }, axisTick: { show: false }, axisLabel: { color: css("--muted"), hideOverlap: true }, splitLine: { show: false } });
const valueAxis = (fmt, more) => ({ type: "value", axisLabel: { color: css("--muted"), formatter: fmt }, splitLine: { lineStyle: { color: css("--grid") } }, splitNumber: 4, ...more });
/** Date labels: day and month for a short span; for a long one, one label at the start of every (few) months. */
function dateLabels(days) {
  const look = { color: css("--muted"), hideOverlap: true };
  if (new Date(days[days.length - 1]) - new Date(days[0]) < 270 * 864e5) return { ...look, formatter: (d) => day(d).slice(0, -5) };
  const starts = days.map((_, i) => i).filter((i) => i && days[i].slice(0, 7) !== days[i - 1].slice(0, 7)), step = Math.ceil(starts.length / 9), shown = new Set(starts.filter((_, k) => k % step === 0));
  return { ...look, interval: (i) => shown.has(i), formatter: (d) => month(d.slice(0, 7)) };
}
function lines(days, list, { fmt, axisFmt, scale = true, area = false, base, max } = {}) {   // list: [{name, data, color, dim}]
  const last = days.length - 1;
  return { ...baseChart(),
    grid: { left: 8, right: 26, top: list.length > 1 ? 30 : 12, bottom: 4, containLabel: true },
    legend: list.length > 1 ? { top: 2, left: 6, icon: "roundRect", itemWidth: 14, itemHeight: 3, textStyle: { color: css("--muted") } } : undefined,
    tooltip: { ...baseChart().tooltip, trigger: "axis", axisPointer: { type: "line", lineStyle: { color: css("--axis") } },
      formatter: (ps) => tip(day(days[ps[0].dataIndex]), ps.map((p) => [p.color, fmt(p.value), p.seriesName])) },
    xAxis: { type: "category", data: days, boundaryGap: false, ...axisLook(), axisLabel: dateLabels(days) },
    yAxis: valueAxis(axisFmt || fmt, { scale, max }),
    series: list.map((s, i) => ({ name: s.name, type: "line", data: s.data, showSymbol: last < 2, symbolSize: 8, lineStyle: { width: 2, color: s.color }, itemStyle: { color: s.color },
      areaStyle: area && i === 0 ? { color: s.color, opacity: .1, origin: "auto" } : undefined, z: list.length - i,
      markLine: base != null && i === 0 ? { silent: true, symbol: "none", label: { show: false }, lineStyle: { color: css("--axis"), type: "solid", width: 1 }, data: [{ yAxis: base }] } : undefined })) };
}
function columns(names, list, { fmt, axisFmt } = {}) {                  // list: [{name, data, color}]
  return { ...baseChart(), grid: { left: 8, right: 10, top: list.length > 1 ? 30 : 12, bottom: 4, containLabel: true },
    legend: list.length > 1 ? { top: 2, left: 6, icon: "roundRect", itemWidth: 10, itemHeight: 10, textStyle: { color: css("--muted") } } : undefined,
    tooltip: { ...baseChart().tooltip, trigger: "axis", axisPointer: { type: "shadow", shadowStyle: { opacity: .08 } },
      formatter: (ps) => tip(names[ps[0].dataIndex], ps.filter((p) => p.value != null).map((p) => [list[p.seriesIndex].color, fmt(p.value), p.seriesName])) },
    xAxis: { type: "category", data: names, ...axisLook() }, yAxis: valueAxis(axisFmt || fmt),
    series: list.map((s) => ({ name: s.name, type: "bar", barMaxWidth: 24, barGap: "10%", itemStyle: { color: s.color },
      data: s.data.map((v) => ({ value: v, itemStyle: { borderRadius: v < 0 ? [0, 0, 4, 4] : [4, 4, 0, 0] } })) })) };
}
const thin = (cols, days, rows) => {                                    // a long series as a readable table: month ends and the last day
  const keep = days.map((d, i) => i).filter((i) => i === days.length - 1 || days.length < 40 || days[i + 1].slice(0, 7) !== days[i].slice(0, 7)).reverse();
  return table(cols, keep.map((i) => rows(i)));
};

// ---- the widgets -----------------------------------------------------------------------------------------------
// draw(body) fills HTML; chart() returns ECharts options (or an element when there is nothing to draw) and table() its numbers.
// at: place in the starter board [x, y, w, h]; size: [w, h] when added later.
const P = () => D.performance, A = () => D.allocation, R = () => D.risk, I = () => D.income, H = () => D.headline;
const recordNote = () => `Needs ${R().needs_days} trading days of history. You have ${R().record_days}.`;
const windowNote = () => (R().window ? `Today's holdings over ${day(R().window[0])} to ${day(R().window[1])}` : "");
const leftOut = () => (R().left_out && R().left_out.length ? note("Left out, too little price history: " + R().left_out.join(", ")) : null);
const noRisk = "Needs at least a month of price history for something you hold.";
const WIDGETS = {
  value: { group: "Overview", title: "Total value", at: [0, 0, 3, 2], draw: () => [bigM("value.main", H().value), note(H().cash.total ? ["including ", amount("value.cash", M(H().cash.total)), " cash"] : `${D.holdings.length} holding${D.holdings.length === 1 ? "" : "s"}`)] },
  day: { group: "Overview", title: "Latest day", at: [3, 0, 3, 2], draw: () => [bigM("day.main", H().day.amount, { sign: true }, tone(H().day.amount)), note(signed(H().day.pct, pct(H().day.pct, { digits: 2 })))] },
  unrealized: { group: "Overview", title: "Gain on what you hold", at: [6, 0, 3, 2], draw: () => [bigM("unrealized.main", H().unrealized.amount, { sign: true }, tone(H().unrealized.amount)), note(signed(H().unrealized.pct, pct(H().unrealized.pct)), " of cost")] },
  total: { group: "Overview", title: "Total gain", at: [9, 0, 3, 2], draw: () => [bigM("total.main", H().total.amount, { sign: true }, tone(H().total.amount)),
    note(signed(H().total.pct, pct(H().total.pct)), " · sold ", amount("total.sold", M(H().total.realized, { sign: true, compact: true })), " · dividends ", amount("total.dividends", M(H().total.dividends, { compact: true })))] },
  cash: { group: "Overview", title: "Cash", size: [3, 2], draw: () => [bigM("cash.main", H().cash.total), note(H().value ? pct(H().cash.total / H().value, { sign: false }) + " of the total · " : "", el("button", { type: "button", class: "link", onclick: cashDialog }, "Change"))] },
  cost: { group: "Overview", title: "Cost", size: [3, 2], draw: () => [bigM("cost.main", H().cost), note("paid for what you still hold")] },
  contributions: { group: "Overview", title: "Net money in", size: [3, 2], draw: () => [bigM("contributions.main", H().contributions), note("bought ", amount("contributions.bought", M(H().bought, { compact: true })), " · sold ", amount("contributions.sold", M(H().sold, { compact: true })))] },

  history: { group: "Performance", title: "Value over time", at: [0, 2, 6, 6], range: true,
    chart: () => lines(P().days, [{ name: "Value", data: P().value, color: series(0) }, { name: "Money put in", data: P().invested, color: css("--rest") }], { fmt: M, axisFmt: (v) => M(v, { compact: true, digits: 0 }) }),
    table: () => thin([["Date"], ["Value", 1], ["Money put in", 1]], P().days, (i) => [day(P().days[i]), amount(`history.${P().days[i]}.value`, M(P().value[i])), amount(`history.${P().days[i]}.in`, M(P().invested[i]))]) },
  vsbench: { group: "Performance", title: "Compared with benchmark", at: [6, 2, 6, 6], range: true, sub: () => `start = 100, ${D.ccy}`,
    chart: () => lines(P().days, [{ name: "You", data: P().index, color: series(0) }, ...(P().bench_index ? [{ name: benchName(), data: P().bench_index, color: series(1) }] : [])], { fmt: (v) => num(v, 1), base: 100 }),
    table: () => thin([["Date"], ["You", 1], [benchName(), 1]], P().days, (i) => [day(P().days[i]), num(P().index[i], 1), num(P().bench_index && P().bench_index[i], 1)]) },
  twr: { group: "Performance", title: "Return", at: [0, 8, 3, 2], range: true, draw: () => [big(pct(P().twr), tone(P().twr)), note(P().twr_annual != null ? pct(P().twr_annual) + " per year · " : "", `${benchName()} ${pct(P().bench_return)}`)] },
  xirr: { group: "Performance", title: "Return on your money", size: [3, 2], range: true, draw: () => (P().xirr == null ? enough(P().length_days < 30 ? "Shown once the period is 30 days or longer." : "Cannot be calculated for this period.") : [big(pct(P().xirr), tone(P().xirr)), note("per year, with your timing")]) },
  excess: { group: "Performance", title: "Ahead or behind", size: [3, 2], range: true, draw: () => [big(missing(P().excess) ? "-" : pct(P().excess).replace("%", " pts"), tone(P().excess)), note("against " + benchName())] },
  periods: { group: "Performance", title: "Returns by period", size: [4, 6], draw: () => table([["Period"], ["You", 1], [benchName(), 1]], P().periods.map((p) => [p.label, el("span", { class: tone(p.portfolio), text: pct(p.portfolio) }), pct(p.benchmark)])) },
  heatmap: { group: "Performance", title: "Monthly returns", size: [7, 4], draw: () => {
    const m = Object.fromEntries(P().months), ys = [...new Set(P().months.map((x) => x[0].slice(0, 4)))].reverse();
    return el("table", { class: "heat" }, el("thead", {}, el("tr", {}, el("th"), [...Array(12).keys()].map((i) => el("th", { scope: "col", text: month(`2024-${String(i + 1).padStart(2, "0")}`).slice(0, 3) })))),
      el("tbody", {}, ys.map((y) => el("tr", {}, el("th", { scope: "row", text: y }), [...Array(12).keys()].map((i) => {
        const v = m[`${y}-${String(i + 1).padStart(2, "0")}`]; if (v == null) return el("td"); const c = diverge(v, .08);
        return el("td", { style: `background:${c};color:${inkOn(c)}`, text: pct(v) });
      })))));
  } },
  years: { group: "Performance", title: "Calendar years", size: [5, 5],
    chart: () => columns(P().years.map((y) => y.year), [{ name: "You", data: P().years.map((y) => y.portfolio), color: series(0) }, { name: benchName(), data: P().years.map((y) => y.benchmark), color: series(1) }], { fmt: (v) => pct(v), axisFmt: (v) => pct(v, { digits: 0, sign: false }) }),
    table: () => table([["Year"], ["You", 1], [benchName(), 1]], P().years.map((y) => [y.year, pct(y.portfolio), pct(y.benchmark)])) },
  contribution: { group: "Performance", title: "What made or lost money", size: [5, 5], range: true, draw: () => bars(P().contribution.map((c) => ({ id: c.id, name: c.name, v: c.amount })), { fmt: (v) => M(v, { sign: true, compact: true }), money: "contribution" }) },
  movers: { group: "Performance", title: "Best and worst holdings", size: [5, 5], draw: () => {
    const part = (label, key) => { const s = D.holdings.filter((h) => h[key] != null).sort((a, b) => b[key] - a[key]); const top = s.length > 6 ? [...s.slice(0, 3), ...s.slice(-3)] : s;
      return [note(label), bars(top.map((h) => ({ name: h.name, v: h[key] })), { fmt: (v) => pct(v) })]; };
    return [part("Latest day", "day_pct"), part("Since you bought", "gain_pct")];
  } },
  rolling: { group: "Performance", title: "Rolling one-year return", size: [6, 5], chart: () => (P().rolling.length ? lines(P().rolling.map((r) => r[0]), [{ name: "One-year return", data: P().rolling.map((r) => r[1]), color: series(0) }], { fmt: (v) => pct(v), axisFmt: (v) => pct(v, { digits: 0, sign: false }), base: 0 }) : enough("Needs more than a year of history.")),
    table: () => thin([["Year ending"], ["Return", 1]], P().rolling.map((r) => r[0]), (i) => [day(P().rolling[i][0]), pct(P().rolling[i][1])]) },

  alloc: { group: "Allocation", title: "By holding", at: [0, 13, 4, 6], chart: () => {
    const hs = D.holdings, top = hs.length > 7 ? hs.slice(0, 6) : hs, rest = hs.slice(top.length);
    const data = top.map((h, i) => ({ name: h.name, value: h.value, id: h.id, itemStyle: { color: series(i) } }));
    if (rest.length) data.push({ name: `Other (${rest.length})`, value: rest.reduce((a, h) => a + h.value, 0), itemStyle: { color: css("--rest") } });
    const total = hs.reduce((a, h) => a + h.value, 0), most = innerWidth < 760 ? 13 : 20,
      cut = (s) => "\u2068" + (s.length > most ? s.slice(0, most - 1) + "…" : s) + "\u2069";      // isolated, so a Hebrew name does not pull the percentage to its other side
    return { ...baseChart(), tooltip: { ...baseChart().tooltip, formatter: (p) => tip(pct(p.value / total, { sign: false }), [[p.color, M(p.value), p.name]]) },
      legend: { orient: "vertical", left: "52%", top: "middle", icon: "roundRect", itemWidth: 10, itemHeight: 10, textStyle: { color: css("--muted") }, formatter: (n) => { const d = data.find((x) => x.name === n); return cut(n) + "  " + pct(d.value / total, { sign: false, digits: 0 }); } },
      series: [{ type: "pie", radius: ["42%", "70%"], center: ["26%", "50%"], data, label: { show: false }, itemStyle: { borderColor: css("--panel"), borderWidth: 2 }, emphasis: { scaleSize: 4 } }] };
  }, table: () => table([["Holding"], ["Value", 1], ["Share", 1]], D.holdings.map((h) => [h.name, amount(`alloc.${h.id}`, M(h.value)), pct(h.weight, { sign: false })])) },
  types: { group: "Allocation", title: "Shares and index funds", at: [0, 10, 6, 3], draw: () => split(A().types) },
  sectors: { group: "Allocation", title: "By sector", at: [4, 13, 4, 6], draw: () => [bars(A().sectors.map((s) => ({ name: s.name, v: s.pct })), { fmt: (v) => pct(v, { sign: false }) }), A().proxied.length ? note("Estimated from a US ETF on the same index: " + A().proxied.join(", ")) : null] },
  regions: { group: "Allocation", title: "By country or region", size: [4, 5], draw: () => bars(A().regions.map((s) => ({ name: s.name, v: s.pct })), { fmt: (v) => pct(v, { sign: false }) }) },
  currencies: { group: "Allocation", title: "By currency", size: [4, 2], draw: () => split(A().currencies) },
  sizes: { group: "Allocation", title: "By company size", size: [4, 4], draw: () => bars(A().sizes.map((s) => ({ name: s.name, v: s.pct })), { fmt: (v) => pct(v, { sign: false }) }) },
  treemap: { group: "Allocation", title: "Map of holdings", size: [6, 6], sub: () => "size: value · colour: latest day", chart: () => ({ ...baseChart(),
    tooltip: { ...baseChart().tooltip, formatter: (p) => (p.data && p.data.h ? tip(p.data.h.name, [[null, M(p.data.h.value), "value"], [null, pct(p.data.h.day_pct, { digits: 2 }), "latest day"]]) : null) },
    series: [{ type: "treemap", roam: false, nodeClick: false, breadcrumb: { show: false }, left: 4, right: 4, top: 4, bottom: 4, itemStyle: { gapWidth: 2, borderWidth: 0 },
      data: D.holdings.map((h) => { const c = diverge(h.day_pct || 0, .03); return { name: h.symbol || h.name, value: h.value, h, itemStyle: { color: c }, label: { color: inkOn(c), formatter: `${h.symbol || h.name}\n${pct(h.day_pct)}` } }; }) }] }),
    table: () => table([["Holding"], ["Value", 1], ["Latest day", 1]], D.holdings.map((h) => [h.name, amount(`treemap.${h.id}`, M(h.value)), pct(h.day_pct, { digits: 2 })])) },
  targets: { group: "Allocation", title: "Target mix", size: [6, 6], draw: targetsWidget },
  lookthrough: { group: "Allocation", title: "Inside your funds", size: [6, 6], draw: () => [
    A().underlying.length ? bars(A().underlying.map((u) => ({ name: u.name, v: u.pct, via: u.via })), { fmt: (v) => pct(v, { sign: false }), title: (i) => `${i.name}: ${pct(i.v, { sign: false })}, through ${i.via.map((v) => (v === "direct" ? "a direct holding" : v)).join(", ")}` }) : enough("Nothing to look into yet."),
    A().overlap.length ? [note("Overlap between funds (top ten holdings)"), table([["Fund"], ["Fund"], ["In common", 1]], A().overlap.slice(0, 10).map((o) => [o.a, o.b, pct(o.pct, { sign: false })]))] : null,
    A().opaque.length ? note("No free list of holdings for: " + A().opaque.join(", ")) : null] },
  concentration: { group: "Allocation", title: "Concentration", size: [3, 4], draw: () => { const c = A().concentration; return c ? [big(num(c.effective, 1)), note(`equal-sized holdings, in effect (you have ${c.count})`), note(`Largest ${pct(c.largest, { sign: false })} · top five ${pct(c.top5, { sign: false })}`)] : enough("Nothing held."); } },

  drawdown: { group: "Risk", title: "Falls from the high", at: [6, 8, 6, 5], range: true, chart: () => lines(P().days, [{ name: "Below the high", data: P().drawdown, color: series(0) }], { fmt: (v) => pct(v), axisFmt: (v) => pct(v, { digits: 0, sign: false }), area: true, max: 0, scale: false }),
    sub: () => `deepest ${pct(Math.min(0, ...P().drawdown))}, now ${pct(P().drawdown.at(-1))}`, table: () => thin([["Date"], ["Below the high", 1]], P().days, (i) => [day(P().days[i]), pct(P().drawdown[i])]) },
  volatility: { group: "Risk", title: "Volatility", at: [3, 8, 3, 2], draw: () => (R().volatility == null ? enough(noRisk) : [big(pct(R().volatility, { sign: false })), note(`a year · ${benchName()} ${pct(R().bench_volatility, { sign: false })}`), leftOut()]) },
  sharpe: { group: "Risk", title: "Sharpe ratio", size: [3, 2], draw: () => (R().sharpe == null ? enough(recordNote()) : [big(num(R().sharpe)), note(`${benchName()} ${num(R().bench_sharpe)}`)]) },
  sortino: { group: "Risk", title: "Sortino ratio", size: [3, 2], draw: () => (R().sortino == null ? enough(recordNote()) : [big(num(R().sortino)), note(`${benchName()} ${num(R().bench_sortino)}`)]) },
  beta: { group: "Risk", title: "Beta", size: [3, 2], draw: () => (R().beta == null ? enough("Needs about three months of price history.") : [big(num(R().beta)), note("against " + benchName()), leftOut()]) },
  var: { group: "Risk", title: "A bad day", size: [3, 2], draw: () => (R().var_pct == null ? enough(noRisk) : [bigM("var.main", -R().var_amount), note(`${pct(-R().var_pct)} · worse on about 1 day in 20`), leftOut()]) },
  correlation: { group: "Risk", title: "Moving together", size: [6, 6], draw: () => { const c = R().correlation; if (!c || c.names.length < 2) return enough("Needs two holdings with about three months of price history.");
    return [el("table", { class: "heat" }, el("thead", {}, el("tr", {}, el("th"), c.names.map((n, i) => el("th", { scope: "col", title: n, text: i + 1 })))),
      el("tbody", {}, c.matrix.map((r, i) => el("tr", {}, el("th", { scope: "row", title: c.names[i], dir: "auto", text: `${i + 1}. ${c.names[i]}` }), r.map((v, j) => { if (v == null) return el("td", { text: "-" }); const k = diverge(v, 1);
        return el("td", { style: `background:${k};color:${inkOn(k)}`, title: `${c.names[i]} and ${c.names[j]}`, text: v.toFixed(2) }); }))))), leftOut()]; } },
  risk_share: { group: "Risk", title: "Where the risk comes from", size: [5, 5], draw: () => (!R().contribution ? enough("Needs about three months of price history.") : [table([["Holding"], ["Of the money", 1], ["Of the risk", 1]], R().contribution.slice().sort((a, b) => b.share - a.share).map((c) => [c.name, pct(c.weight, { sign: false }), pct(c.share, { sign: false })])), leftOut()]) },
  extremes: { group: "Risk", title: "Best and worst", size: [4, 4], draw: () => { const x = P().extremes; if (!x) return enough("No trading days yet.");
    const row = (l, [v, d]) => [l, d.length > 7 ? day(d) : month(d), el("span", { class: tone(v), text: pct(v) })];
    return table([[""], ["When"], ["Return", 1]], [row("Best day", x.best_day), row("Worst day", x.worst_day), row("Best month", x.best_month), row("Worst month", x.worst_month)]); } },
  stress: { group: "Risk", title: "If the market crashed", size: [5, 5], draw: () => (!R().stress ? enough("Needs about three months of price history.") : [table([["Scenario"], ["Market", 1], ["You", 1], ["Amount", 1]], R().stress.map((s) => [s.name, pct(s.market), pct(s.pct), amount("stress." + s.name, M(s.amount, { compact: true }))])), note(`Uses your beta to the S&P 500: ${num(R().stress_beta)}`)]) },

  dividends: { group: "Income", title: "Dividends received", at: [8, 13, 4, 6], sub: () => [amount("dividends.total", M(I().received_total)), " in all"], chart: () => {
    if (!I().received.length) return enough("No dividends so far.");
    const got = Object.fromEntries(I().received), names = [], end = D.today.slice(0, 7); let m = I().received[0][0];
    for (; m <= end; m = m.slice(5) === "12" ? `${+m.slice(0, 4) + 1}-01` : `${m.slice(0, 5)}${String(+m.slice(5) + 1).padStart(2, "0")}`) names.push(m);
    const by = names.length > 30 ? [...new Set(names.map((n) => n.slice(0, 4)))] : names;
    return columns(by.map((n) => (n.length === 4 ? n : month(n))), [{ name: "Dividends", color: series(0), data: by.map((n) => I().received.filter(([k]) => k.startsWith(n)).reduce((a, [, v]) => a + v, 0)) }], { fmt: M, axisFmt: (v) => M(v, { compact: true, digits: 0 }) });
  }, table: () => table([["Month"], ["Amount", 1]], I().received.slice().reverse().map(([m, v]) => [month(m), amount("dividends." + m, M(v))])) },
  calendar: { group: "Income", title: "Coming dividends", size: [5, 4], draw: () => (I().upcoming.length ? table([["Date"], ["Holding"], ["What"], ["About", 1]], I().upcoming.map((u) => [day(u.date), u.name, u.kind, amount(`calendar.${u.date}.${u.name}.${u.kind}`, M(u.estimate))])) : enough("No published dates ahead.")) },
  yield: { group: "Income", title: "Dividend yield", size: [3, 2], draw: () => [big(pct(I().yield, { sign: false, digits: 2 })), note(`${pct(I().yield_on_cost, { sign: false, digits: 2 })} of what you paid`)] },
  projected: { group: "Income", title: "Next 12 months of dividends", size: [5, 5], sub: () => ["about ", amount("projected.total", M(I().annual))], chart: () => (I().projected.length ? columns(I().projected.map(([m]) => month(m)), [{ name: "Expected", color: series(0), data: I().projected.map((x) => x[1]) }], { fmt: M, axisFmt: (v) => M(v, { compact: true, digits: 0 }) }) : enough("Your holdings paid no dividends in the past year.")),
    table: () => table([["Month"], ["Expected", 1]], I().projected.map(([m, v]) => [month(m), amount("projected." + m, M(v))])) },
  div_growth: { group: "Income", title: "Dividend growth", size: [5, 5], sub: () => (I().growth == null ? "" : pct(I().growth) + " per year"), chart: () => (I().years.length ? columns(I().years.map((y) => y.year), [{ name: "Paid by today's holdings", color: series(0), data: I().years.map((y) => y.amount) }], { fmt: M, axisFmt: (v) => M(v, { compact: true, digits: 0 }) }) : enough("No dividend history for what you hold.")),
    table: () => table([["Year"], ["Amount", 1]], I().years.map((y) => [y.year, amount("div_growth." + y.year, M(y.amount))])) },

  holdings: { group: "Holdings", title: "Holdings", at: [0, 19, 12, 9], draw: holdingsWidget, minW: 4 },
  news: { group: "Holdings", title: "News on your holdings", at: [0, 28, 12, 5], draw: () => (D.news.length ? el("div", { class: "news" }, D.news.map((n) => [el("h4", { dir: "auto", text: n.name }), el("ul", {}, n.items.map((a) => el("li", {},
    a.action ? el("span", { class: "badge " + a.action, title: a.headline, text: a.action }) : null, " ", el("a", { href: safeUrl(a.url), target: "_blank", rel: "noopener noreferrer", dir: "auto", text: a.title }),
    el("span", { class: "none", text: ` · ${a.source} · ${day(a.published)} · score ${a.score}` }))))])) : enough("No NewsRoom stories about your holdings yet. NewsRoom follows Israeli companies.")) },
};
const defaultLayout = () => Object.entries(WIDGETS).filter(([, w]) => w.at).map(([id, w]) => ({ id, x: w.at[0], y: w.at[1], w: w.at[2], h: w.at[3] }));

// ---- holdings table -----------------------------------------------------------------------------------------------
const spark = (pts) => { if (!pts.length) return "-"; const lo = Math.min(...pts), hi = Math.max(...pts), s = hi - lo || 1;
  const path = pts.map((p, i) => `${i ? "L" : "M"}${(i / (pts.length - 1) * 88 + 1).toFixed(1)},${(21 - (p - lo) / s * 18).toFixed(1)}`).join("");
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"), line = document.createElementNS(svg.namespaceURI, "path");
  svg.setAttribute("width", 90); svg.setAttribute("height", 24); svg.setAttribute("role", "img"); svg.setAttribute("aria-label", "Past year " + pct(pts.at(-1) / pts[0] - 1));
  line.setAttribute("d", path); line.setAttribute("fill", "none"); line.setAttribute("stroke", "var(--s1)"); line.setAttribute("stroke-width", "1.5"); svg.append(line); return svg; };
const heldFor = (d) => (d < 60 ? `${d} days` : d < 730 ? `${Math.round(d / 30.4)} months` : `${(d / 365.25).toFixed(1)} years`);
const cell = (h, part, text, tag) => amount(`holdings.${h.id}.${part}`, text, tag);
const COLUMNS = {   // id: [heading, sort value, cell, shown at first]
  c_qty: ["Quantity", (h) => h.qty, (h) => num(h.qty, 4), true],
  c_avg: ["Average cost", (h) => h.avg_cost, (h) => cell(h, "avg", unitPrice(h.avg_cost, h)), true],
  c_price: ["Price", (h) => h.price, (h) => [cell(h, "price", unitPrice(h.price, h)), el("small", { text: (h.stale ? "old: " : "") + day(h.price_date) })], true],
  c_value: ["Value", (h) => h.value, (h) => cell(h, "value", M(h.value)), true],
  c_weight: ["Weight", (h) => h.weight, (h) => pct(h.weight, { sign: false }), true],
  c_day: ["Latest day", (h) => h.day_pct, (h) => signed(h.day_pct, pct(h.day_pct, { digits: 2 })), true],
  c_gain: ["Gain", (h) => h.gain_pct, (h) => [signed(h.gain_pct, pct(h.gain_pct)), cell(h, "gain", money(h.gain_native, h.currency, { sign: true }), "small")], true],
  c_spark: ["Past year", (h) => (h.spark.length ? h.spark.at(-1) / h.spark[0] : null), (h) => spark(h.spark), true],
  c_range: ["52-week range", (h) => (h.high52 > h.low52 ? (h.price - h.low52) / (h.high52 - h.low52) : null), (h) => (h.high52 > h.low52 ? [el("span", { class: "range52", title: `${unitPrice(h.low52, h)} to ${unitPrice(h.high52, h)}` },
    el("i", { style: `left:${Math.min(100, Math.max(0, (h.price - h.low52) / (h.high52 - h.low52) * 100))}%` })), el("small", {}, cell(h, "low", unitPrice(h.low52, h)), " to ", cell(h, "high", unitPrice(h.high52, h)))] : "-"), false],
  c_held: ["Held for", (h) => h.held_days, (h) => heldFor(h.held_days), false],
  c_realized: ["Gain from sales", (h) => h.realized, (h) => cell(h, "realized", h.realized ? M(h.realized, { sign: true }) : "-"), false],
  c_divs: ["Dividends", (h) => h.dividends, (h) => cell(h, "dividends", h.dividends ? M(h.dividends) : "-"), false],
  c_expense: ["Fund fee", (h) => h.expense_ratio, (h) => pct(h.expense_ratio, { sign: false, digits: 2 }), false],
  c_fees: ["Trading fees", (h) => h.fees, (h) => cell(h, "fees", h.fees ? M(h.fees) : "-"), false],
  c_pe: ["P/E", (h) => h.pe, (h) => num(h.pe, 1), false],
  c_yield: ["Dividend yield", (h) => h.dividend_yield, (h) => pct(h.dividend_yield, { sign: false, digits: 2 }), false],
  c_cap: ["Company value", (h) => h.market_cap, (h) => cell(h, "cap", money(h.market_cap, h.currency, { compact: true })), false],
  c_target: ["Analyst target", (h) => h.target_upside, (h) => (h.target ? [cell(h, "target", unitPrice(h.target, h)), el("small", { text: pct(h.target_upside) })] : "-"), false],
  c_earnings: ["Next results", (h) => h.earnings_date, (h) => day(h.earnings_date), false],
};
const shownColumns = () => (D.columns || Object.keys(COLUMNS).filter((c) => COLUMNS[c][3])).filter((c) => COLUMNS[c]);
function holdingsWidget() {
  const cols = shownColumns(), val = sort.key === "name" ? (h) => h.name.toLowerCase() : (COLUMNS[sort.key] || COLUMNS.c_value)[1];
  const rows = D.holdings.slice().sort((a, b) => { const x = val(a), y = val(b); return x == null ? 1 : y == null ? -1 : (x > y ? 1 : x < y ? -1 : 0) * sort.dir; });     // empty values last
  const head = (key, label, isNum) => el("th", { class: isNum ? "num" : "", scope: "col", "aria-sort": sort.key === key ? (sort.dir > 0 ? "ascending" : "descending") : false },
    el("button", { type: "button", class: "s", "data-key": "sort:" + key, onclick: () => { sort = sort.key === key ? { key, dir: -sort.dir } : { key, dir: key === "name" ? 1 : -1 }; draw("holdings"); } }, label + (sort.key === key ? (sort.dir > 0 ? " ▲" : " ▼") : "")),
    HELP[key] ? helpButton(key, label) : null);
  return [el("div", { class: "w-foot", style: "margin:0 0 6px" }, el("button", { type: "button", class: "small", "data-key": "cols", onclick: (e) => columnsMenu(e.currentTarget) }, "Columns"),
    D.closed ? el("span", { class: "none", text: `${D.closed} sold holding${D.closed > 1 ? "s are" : " is"} not listed but counted in the gains.` }) : null),
    rows.length ? el("table", { class: "holdings" }, el("thead", {}, el("tr", {}, head("name", "Holding", false), cols.map((c) => head(c, COLUMNS[c][0], true)))),
      el("tbody", {}, rows.map((h) => el("tr", {}, el("td", {}, el("button", { type: "button", class: "link", dir: "auto", title: h.name, "data-key": "h:" + h.id, onclick: () => transactionsDialog(h.id) }, h.name), el("small", { text: [h.symbol, h.type === "stock" ? "" : h.type, h.currency].filter(Boolean).join(" · ") })),
        cols.map((c) => el("td", { class: "num" }, COLUMNS[c][2](h))))))) : enough("You sold everything. Your record stays in the performance widgets.")];
}
function columnsMenu(anchor) {
  const box = $("columns"), shown = new Set(shownColumns()); box.textContent = "";
  box.append(el("button", { type: "button", class: "x", "aria-label": "Close", onclick: () => closePop(box) }, "×"), el("h4", { text: "Columns" }), ...Object.entries(COLUMNS).map(([id, c]) =>
    el("label", {}, el("input", { type: "checkbox", class: "squash", checked: shown.has(id), onchange: (e) => {
      e.target.checked ? shown.add(id) : shown.delete(id); D.columns = Object.keys(COLUMNS).filter((k) => shown.has(k)); draw("holdings");
      api("columns", { columns: D.columns }).catch((x) => toast(failText(x)));
    } }), " " + c[0])));
  openPop(box, anchor);
}

function targetsWidget() {
  const rows = A().targets, inputs = new Map(), sum = el("span", { class: "none" }), err = el("p", { class: "err", role: "alert", hidden: true });
  const total = () => { const t = [...inputs.values()].reduce((a, i) => a + (parseFloat(i.value) || 0), 0); sum.textContent = `Targets add up to ${num(t, 1)}%`; };
  const body = rows.map((r) => { const i = el("input", { type: "number", min: 0, max: 100, step: "any", class: "target", value: r.target ? num(r.target * 100, 2) : null, "aria-label": "Target for " + r.name, oninput: total }); inputs.set(r.id, i);
    return [r.name, pct(r.actual, { sign: false }), el("span", {}, i, " %"), r.target ? pct(r.actual - r.target).replace("%", " pts") : "-", r.trade == null ? "-" : Math.abs(r.trade) < .01 ? "on target" : [r.trade > 0 ? "buy " : "sell ", amount("targets." + r.id, M(Math.abs(r.trade)))]]; });
  total();
  return [table([["Holding"], ["Now", 1], ["Target", 1], ["Drift", 1], ["To rebalance", 1]], body), err, el("div", { class: "w-foot" }, el("button", { type: "button", class: "small", onclick: async () => {
    try { await api("targets", { targets: Object.fromEntries([...inputs].map(([id, i]) => [id, (parseFloat(i.value) || 0) / 100])) }); document.activeElement.blur(); toast("Targets saved"); load(); }
    catch (e) { err.hidden = false; err.textContent = failText(e); }
  } }, "Save targets"), sum)];
}

// ---- pop-ups that can be ignored -------------------------------------------------------------------------------------
let popOwner = null;
function openPop(box, anchor) {
  const same = popOwner === anchor && !box.hidden;
  document.querySelectorAll(".pop").forEach((p) => closePop(p));
  if (same) return;
  popOwner = anchor; anchor.setAttribute("aria-expanded", "true"); box.hidden = false;
  const a = anchor.getBoundingClientRect(), b = box.getBoundingClientRect(), wide = document.documentElement.clientWidth;
  box.style.left = Math.max(10, Math.min(a.left - 20, wide - b.width - 10)) + scrollX + "px";
  box.style.top = (a.bottom + b.height + 8 > innerHeight && a.top > b.height + 8 ? a.top - b.height - 6 : a.bottom + 6) + scrollY + "px";
}
function closePop(box) { if (box.hidden) return; box.hidden = true; if (popOwner) popOwner.setAttribute("aria-expanded", "false"); if (popOwner && box.contains(document.activeElement)) popOwner.focus(); popOwner = null; }
function helpButton(id, title) {
  return el("button", { type: "button", class: "q", "data-key": "q:" + id, "aria-label": "What is " + title + "?", "aria-expanded": "false", onclick: (e) => {
    const h = HELP[id], box = $("help"); if (popOwner !== e.currentTarget) { box.textContent = "";
      box.append(el("button", { type: "button", class: "x", "aria-label": "Close", onclick: () => closePop(box) }, "×"), el("h4", { id: "help-title", text: title }), el("p", { text: h.what }),
        ...[["How to read it", h.read], ["How it is calculated", h.how]].filter((x) => x[1]).map(([k, t]) => el("p", {}, el("b", { text: k }), t))); }
    openPop(box, e.currentTarget);
  } }, "?");
}
document.addEventListener("pointerdown", (e) => { if (popOwner && !e.target.closest(".pop") && !popOwner.contains(e.target)) document.querySelectorAll(".pop").forEach(closePop); });
document.addEventListener("keydown", (e) => { if (e.key !== "Escape") return; document.querySelectorAll(".pop").forEach(closePop); if ($("menu").classList.contains("open")) setMenu(false); });

// ---- drawing ------------------------------------------------------------------------------------------------------------
const bodyOf = (id) => document.querySelector(`.grid-stack-item[gs-id="${id}"] .w-body`);
function draw(id) {
  const w = WIDGETS[id], body = bodyOf(id); if (!w || !body || !D || D.empty || !P()) return;
  if (body.contains(document.activeElement) && document.activeElement.matches("input")) return;      // do not wipe what is being typed
  const focus = body.contains(document.activeElement) ? document.activeElement.dataset.key : null;
  const sub = body.parentElement.querySelector(".sub"); const about = w.sub ? [w.sub()].flat().filter(Boolean) : [];
  sub.textContent = ""; sub.append(...(w.range ? [rangeName[D.range], about.length ? " · " : ""] : []), ...about);
  sub.title = sub.textContent;
  let content;
  try { content = w.chart && !asTable.has(id) ? w.chart() : w.chart ? w.table() : w.draw(); }
  catch (e) { console.error(id, e); content = enough("This widget could not be drawn."); }
  const isChart = content && !content.nodeType && !Array.isArray(content);
  body.classList.toggle("chart", isChart);
  if (!isChart) {
    if (charts.has(id)) { charts.get(id).dispose(); charts.delete(id); }
    const top = body.scrollTop, left = body.scrollLeft; body.textContent = ""; body.append(...[content].flat(3).filter(Boolean)); body.scrollTop = top; body.scrollLeft = left;
    if (focus) { const f = body.querySelector(`[data-key="${CSS.escape(focus)}"]`); if (f) f.focus(); }
    return;
  }
  let c = charts.get(id);
  if (!c) { body.textContent = ""; const box = el("div", { class: "canvas", role: "img", "aria-label": w.title + " chart. The table button shows the numbers." }); body.append(box); c = echarts.init(box); charts.set(id, c); }
  c.setOption(content, true);
}
const drawAll = () => { document.querySelectorAll(".grid-stack-item[gs-id]").forEach((n) => draw(n.getAttribute("gs-id"))); };
const sized = new ResizeObserver((list) => list.forEach((e) => { const c = charts.get(e.target.closest(".grid-stack-item").getAttribute("gs-id")); if (c && e.contentRect.width) c.resize(); }));

/** Favourites are kept in the database, apart from the layout: removing a widget or resetting the board does not forget them. */
let favourites = null;
function favouriteButton(id) {
  const h = Interactions.heartButton({ label: "Favourite: " + WIDGETS[id].title, pressed: favourites.has(id), onToggle: async (on) => {
    on ? favourites.add(id) : favourites.delete(id);
    try { await api("favourite", { id, on }); } catch (e) { on ? favourites.delete(id) : favourites.add(id); toast("The favourite was not saved. " + failText(e)); throw e; }
  } });
  h.button.title = "Favourite"; return h.button;
}
/** Edit mode: every heart, to press. Otherwise only the filled ones, as a mark. */
const showHeart = (id, b) => { b.disabled = !editing; b.hidden = !editing && !favourites.has(id); };

function shell(id) {
  const w = WIDGETS[id], heart = favouriteButton(id); showHeart(id, heart);
  const head = el("div", { class: "w-head" }, el("h3", { id: "t-" + id, text: w.title }), helpButton(id, w.title), el("span", { class: "sub" }), heart,
    w.chart ? el("button", { type: "button", class: "tbl squash", title: "Show the numbers", "aria-label": `Show ${w.title} as a table`, "aria-pressed": String(asTable.has(id)), onclick: (e) => { asTable.has(id) ? asTable.delete(id) : asTable.add(id); e.currentTarget.setAttribute("aria-pressed", String(asTable.has(id))); draw(id); } }, "≡") : null,
    el("button", { type: "button", class: "rm", hidden: !editing, "aria-label": `Remove ${w.title}`, title: "Remove from the board", onclick: () => removeWidget(id) }, "×"));
  head.addEventListener("keydown", (e) => nudge(e, id));
  return [head, el("div", { class: "w-body", role: "group", "aria-labelledby": "t-" + id })];
}
function place(item) {
  const w = WIDGETS[item.id]; if (!w || bodyOf(item.id)) return null;
  const node = grid.addWidget({ minW: w.minW || 2, minH: 2, ...item });
  node.querySelector(".grid-stack-item-content").append(...shell(item.id));
  sized.observe(node.querySelector(".w-body")); if (editing) node.querySelector(".w-head").tabIndex = 0;
  return node;
}
function removeWidget(id, quietly) {
  const node = document.querySelector(`.grid-stack-item[gs-id="${id}"]`); if (!node) return;
  if (charts.has(id)) { charts.get(id).dispose(); charts.delete(id); }
  sized.unobserve(node.querySelector(".w-body")); grid.removeWidget(node); boardState(); if (!quietly) toast(`${WIDGETS[id].title} removed. You can add it again from Add widget.`);
}
function nudge(e, id) {
  const step = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
  if (!editing || !step || e.target !== e.currentTarget) return;
  e.preventDefault(); const node = e.currentTarget.closest(".grid-stack-item"), n = node.gridstackNode;
  if (e.shiftKey) grid.update(node, { w: Math.max(n.minW || 1, Math.min(12 - n.x, n.w + step[0])), h: Math.max(n.minH || 1, n.h + step[1]) });
  else grid.update(node, { x: Math.max(0, Math.min(12 - n.w, n.x + step[0])), y: Math.max(0, n.y + step[1]) });
}
function fillBoard(layout) {
  quiet = true; for (const c of charts.values()) c.dispose(); charts.clear(); grid.removeAll();
  columns12 = grid.getColumn() === 12; $("customize").hidden = editing || !columns12;
  const inOrder = [...layout].sort((a, b) => a.y - b.y || a.x - b.x); let y = 0;
  grid.batchUpdate(); inOrder.forEach((i) => { place(columns12 ? i : { ...i, x: 0, w: 1, minW: 1, y }); y += i.h; }); grid.batchUpdate(false); quiet = false; boardState(); drawAll();
}
/** A narrow window shows the same widgets in one column, in reading order. Arranging them needs the full width. */
let columns12 = true;
function refit() {
  if (!grid || (grid.getColumn() === 12) === columns12) return;
  if (editing) setEditing(false); fillBoard(D.layout || defaultLayout());
}
addEventListener("resize", () => { clearTimeout(refit.timer); refit.timer = setTimeout(refit, 200); });
const boardState = () => { $("no-widgets").hidden = grid.engine.nodes.length > 0; };
let saveTimer;
function saveLayout() {
  if (quiet || grid.getColumn() !== 12) return;                          // the one-column phone view is not a layout of its own
  const layout = grid.engine.nodes.map((n) => ({ id: n.id, x: n.x, y: n.y, w: n.w, h: n.h })); D.layout = layout;
  clearTimeout(saveTimer); saveTimer = setTimeout(() => {
    api("layout", { layout }).catch((e) => toast("The layout was not saved. " + failText(e)));
  }, 400);
}
function startBoard() {
  grid = GridStack.init({ column: 12, cellHeight: 56, margin: 6, staticGrid: true, animate: true, alwaysShowResizeHandle: true, draggable: { handle: ".w-head", cancel: "button,input,a" }, resizable: { handles: "e,se,s,sw,w" },
    columnOpts: { breakpoints: [{ w: 760, c: 1 }], layout: "list" } }, $("grid"));
  fillBoard(D.layout || defaultLayout());
  grid.on("change added removed", saveLayout);
}
function setEditing(on) {
  editing = on; grid.setStatic(!on); document.body.classList.toggle("editing", on); $("editbar").hidden = !on; $("customize").hidden = on || !columns12;
  document.querySelectorAll(".w-head").forEach((h) => { h.querySelector(".rm").hidden = !on; showHeart(h.closest(".grid-stack-item").getAttribute("gs-id"), h.querySelector(".heart")); on ? (h.tabIndex = 0) : h.removeAttribute("tabindex"); });
}

// ---- dialogs -----------------------------------------------------------------------------------------------------------------
const dlg = $("dlg");
function openDialog(title, content) {
  dlg.textContent = "";
  dlg.append(el("div", { class: "dlg-head" }, el("h2", { dir: "auto", text: title }), el("button", { type: "button", class: "x", "aria-label": "Close", onclick: () => dlg.close() }, "×")), ...[content].flat());
  if (!dlg.open) dlg.showModal();
}
for (const d of [dlg, $("widgets")]) d.addEventListener("pointerdown", (e) => { if (e.target === d) { const r = d.getBoundingClientRect(); if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) d.close(); } });

const waiting = (text, more) => el("span", { class: "shimmer", text, ...more });     // text for a wait; the style adds the moving dots

/** The search bar: suggestions from the remembered list while typing, and a live look-up for anything not in it.
    onPick(instrument, options for tradeDialog): a suggestion is handed over at once, with find() to fetch its price. */
let pickers = 0;
function picker(onPick, inside) {                                     // inside: an expanding search to live in, instead of an open box
  const id = "opts" + ++pickers; let rows = [], at = -1, seq = 0, looking = 0, busy = false, timer;
  const input = inside ? inside.input : el("input", { type: "search", placeholder: "Paper number, ticker or name", "aria-label": "Search for an instrument" });
  for (const [k, v] of Object.entries({ role: "combobox", "aria-expanded": "false", "aria-controls": id, "aria-autocomplete": "list", autocomplete: "off", spellcheck: "false", dir: "auto" })) input.setAttribute(k, v);
  const list = el("ul", { class: "options", id, role: "listbox", "aria-label": "Instruments", hidden: true }), msg = el("div", { role: "status" });
  const box = inside ? inside.root : el("div", { class: "picker" }, input, list), root = inside ? inside.root : el("div", {}, box, msg);
  if (inside) root.append(el("div", { class: "drop" }, list, msg));
  list.addEventListener("mousedown", (e) => e.preventDefault());                    // choosing with the mouse must not take the focus, or the search closes first
  const show = (on) => { list.hidden = !on; input.setAttribute("aria-expanded", String(on)); };
  const mark = (i) => { at = i; [...list.children].forEach((li, k) => { li.setAttribute("aria-selected", String(k === i)); if (k === i) li.scrollIntoView({ block: "nearest" }); }); i >= 0 ? input.setAttribute("aria-activedescendant", `${id}-${i}`) : input.removeAttribute("aria-activedescendant"); };
  const say = (...t) => { msg.textContent = ""; if (t.length) msg.append(...t); };
  const kinds = { stock: "share", fund: "fund", bond: "bond", index: "index" };
  function fill(q) {
    list.textContent = ""; const typed = q.toLowerCase(), exact = rows.some((r) => [r.symbol, r.paper_no].some((c) => c && c.toLowerCase() === typed));
    rows.forEach((r, i) => list.append(el("li", { id: `${id}-${i}`, role: "option", onclick: () => choose(i), onpointermove: () => at !== i && mark(i) }, el("span", { class: "code", text: r.symbol || r.paper_no }),
      el("span", { class: "nm", dir: "auto", title: r.name, text: /[֐-׿]/.test(q) && r.name_he ? r.name_he : r.name }), el("span", { class: "meta", text: [r.held ? "you hold it" : "", kinds[r.type], r.market, r.currency].filter(Boolean).join(" · ") }))));
    if (!exact) { list.append(el("li", { id: `${id}-${rows.length}`, role: "option", onclick: () => choose(rows.length), onpointermove: () => at !== rows.length && mark(rows.length) }, el("span", { class: "look full", style: "grid-column:1/-1" }, "Look up \"", el("bdi", { text: q }), "\" online"))); }
    show(true); mark(rows.length ? 0 : -1);
  }
  async function search() {
    const q = input.value.trim(), mine = ++seq; if (!q) { rows = []; show(false); say(); return; }
    try { const r = await api("search?q=" + encodeURIComponent(q)); if (mine === seq) { rows = r.rows; fill(q); } } catch (e) { if (mine === seq) say(el("p", { class: "err", text: failText(e) })); }
  }
  async function choose(i) {
    const r = rows[i], q = input.value.trim(); if (busy || !q) return;
    seq++; show(false);
    if (r) { say(); onPick({ name: r.name, symbol: r.symbol, paper_no: r.paper_no, exchange: r.market, currency: r.currency, agorot: r.agorot, price: null }, { find: async () => (await api("find", { q: r.key })).instrument }); return; }
    const mine = ++looking; busy = true; say(el("p", { class: "hint" }, waiting("Looking it up")));     // not in the list: nothing to show in a window yet
    try {
      const { instrument } = await api("find", { q });
      if (mine !== looking) return;                                                  // typed on, or closed the search, meanwhile
      if (instrument) { say(); onPick(instrument); } else say(el("p", { class: "err" }, "Nothing found for \"", el("bdi", { text: input.value.trim() }), "\". Check the number, or ", el("button", { type: "button", class: "link", onclick: () => manualDialog(input.value.trim(), onPick) }, "add it yourself"), "."));
    } catch (e) { if (mine === looking) say(el("p", { class: "err" }, failText(e), " ", el("button", { type: "button", class: "link", onclick: () => choose(i) }, "Try again"))); }
    finally { if (mine === looking) busy = false; }
  }
  input.addEventListener("input", () => { looking++; busy = false; clearTimeout(timer); timer = setTimeout(search, 70); });
  input.addEventListener("focus", () => { if (input.value.trim() && list.children.length && !busy) show(true); });
  input.addEventListener("blur", () => setTimeout(() => { if (!box.contains(document.activeElement)) show(false); }, 150));
  input.addEventListener("keydown", (e) => {
    const n = list.children.length;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); if (list.hidden) { search(); return; } mark((at + (e.key === "ArrowDown" ? 1 : -1) + n) % n); }
    else if (e.key === "Enter") { e.preventDefault(); clearTimeout(timer); if (list.hidden || at < 0) choose(rows.length && !list.hidden ? 0 : rows.length); else choose(at); }
    else if (e.key === "Escape" && !list.hidden) { e.preventDefault(); e.stopPropagation(); show(false); }
  });
  return { root, input, fillWith: (t) => { input.value = t; input.focus(); search(); } };
}

const CURRENCIES = ["ILS", "USD", "EUR", "GBP"].map((c) => [c, c]);
/** Buy or sell form. tx: an existing transaction to change. find: fetches the instrument when only its row in the list is known yet;
    everything can be filled in meanwhile, and the price can be typed instead of waited for. */
let forms = 0;
function tradeForm(inst, { tx, done, find } = {}) {
  let kind = tx ? tx.kind : "buy", asked = 0, finding = null, wait = false, sending = false;
  const form = el("form"), place = "trade" + ++forms, today = D.today, box = (more) => el("input", { type: "number", min: 0, step: "any", ...more });
  const qty = box({ required: true, value: tx && tx.qty }), cost = box({ required: true, value: tx && (inst.agorot ? +(tx.price * 100).toFixed(6) : tx.price) }), fee = box({ value: tx && tx.fee ? tx.fee : null, placeholder: "0" }), date = el("input", { type: "date", max: today, required: true, value: tx ? tx.date : today });
  const sum = el("span", { class: "none" }), err = el("p", { class: "err", role: "alert", hidden: true }), hint = el("p", { class: "hint full", hidden: true, style: "margin:0" });
  const about = el("span"), costName = el("span", { class: "cap" }), feeName = el("span", { class: "cap" }), shimmer = waiting("Retrieving price", { hidden: true }), trouble = el("p", { class: "err", role: "status", style: "margin:0" });
  const seg = options("Buy or sell", [["buy", "Bought"], ["sell", "Sold"]], kind, (k) => { kind = k; update(); }).root; seg.classList.add("full"); seg.style.justifySelf = "start";
  const source = options("Where the price comes from", [["auto", "Retrieve price"], ["manual", "Enter manually"]], tx ? "manual" : "auto", (v) => {
    if (v === "auto") { retrieve(); return; }
    asked++; hold(false); trouble.textContent = ""; cost.focus(); cost.select();
  });
  const save = el("button", { type: "submit", class: "primary" });
  function lock() { save.disabled = wait || sending; save.textContent = sending ? (tx ? "Saving…" : "Adding…") : tx ? "Save" : "Add"; }
  function hold(on) { wait = on; cost.disabled = on; if (on) cost.value = ""; shimmer.hidden = !on; lock(); update(); }
  function describe() {
    about.textContent = ""; about.append([inst.symbol || inst.paper_no, inst.exchange, inst.currency && `priced in ${inst.agorot ? "agorot" : inst.currency}`].filter(Boolean).join(" · "));
    if (inst.price != null) about.append(" · latest ", amount(place + ".latest", unitPrice(inst.price, inst)), ` on ${day(inst.price_date)}`);
    const unit = inst.currency ? `, in ${inst.currency}` : ""; costName.textContent = "Price per unit" + (inst.agorot ? ", in agorot" : unit); feeName.textContent = `Fee${unit} (optional)`;
  }
  /** The stored instrument. One look-up at a time; after a failure the next call tries again. */
  function known() {
    if (inst.id) return Promise.resolve();
    return finding || (finding = find().then((found) => {
      if (!found) { const e = new Error("No price source knows this one."); e.known = e.missing = true; throw e; }
      inst = found; describe(); update();
    }).finally(() => { finding = null; }));
  }
  async function retrieve() {
    const mine = ++asked, on = date.value || today; trouble.textContent = "";
    const show = (p) => { hold(false); cost.value = +(p * perUnit(inst)).toFixed(4); update(); };
    if (inst.id && on === today && inst.price != null) { show(inst.price); return; }
    hold(true);
    try {
      await known(); if (mine !== asked) return;
      const p = on === today ? inst.price : (await api(`price?id=${inst.id}&date=${on}`)).price; if (mine !== asked) return;
      if (p == null) { const e = new Error("No price was found for this date."); e.known = true; throw e; }
      show(p);
    } catch (e) {
      if (mine !== asked && !e.missing) return;                                       // the owner is typing the price: a failure is told when it matters, on Add
      hold(false); source.set("manual"); trouble.textContent = "";
      trouble.append(failText(e).replace(" Try again in a moment.", "") + " ", e.missing ? el("button", { type: "button", class: "link", onclick: () => manualDialog(inst.name, tradeDialog) }, "Add it yourself")
        : ["Enter it yourself, or ", el("button", { type: "button", class: "link", onclick: () => { source.set("auto"); retrieve(); } }, "try again"), "."].reduce((f, x) => { f.append(x); return f; }, document.createDocumentFragment()));
    }
  }
  function update() {
    const q = parseFloat(qty.value), p = parseFloat(cost.value) / perUnit(inst), f = parseFloat(fee.value) || 0;     // p: in shekels, or the instrument's currency
    if (q > 0 && p > 0 && inst.currency) { if (!sum.children.length) sum.replaceChildren(el("span"), el("span")); sum.children[0].textContent = kind === "buy" ? "Total cost " : "You received "; Interactions.popNumber(sum.children[1], money(q * p + (kind === "buy" ? f : -f), inst.currency), place + ".sum"); }
    else sum.textContent = "";
    // a price some hundred times off the latest one was typed in the other unit
    const other = inst.currency === "ILS" && inst.price && p > 0 && (inst.agorot ? p < inst.price / 25 : p > inst.price * 25);
    hint.hidden = !other; hint.textContent = "";
    if (!other) return;
    const meant = inst.agorot ? p * 100 : p / 100;
    hint.append(inst.agorot ? "That looks like shekels. Prices here are in agorot. " : "That looks like agorot. Prices here are in shekels. ",
      el("button", { type: "button", class: "link", onclick: () => { cost.value = +(meant * perUnit(inst)).toFixed(4); update(); } }, `Use ${unitPrice(meant, inst)}`));
  }
  [qty, cost, fee].forEach((i) => i.addEventListener("input", update)); cost.addEventListener("input", () => { asked++; source.set("manual"); trouble.textContent = ""; });
  date.addEventListener("change", () => { if (source.value === "auto") retrieve(); });
  form.addEventListener("submit", async (e) => {
    e.preventDefault(); if (wait || sending) return; sending = true; err.hidden = true; lock();
    try {
      await known(); if (!form.isConnected || !dlg.open) return;                      // closed while waiting: nothing is added
      await api("transaction", { id: tx ? tx.id : undefined, instrument_id: inst.id, kind, date: date.value, qty: +qty.value, price: +(cost.value / perUnit(inst)).toFixed(8), fee: +fee.value || 0 }); toast(tx ? "Saved" : `${inst.name} added`); await load(); done ? done() : dlg.close(); soon();
    } catch (x) { err.hidden = false; err.textContent = failText(x); } finally { sending = false; lock(); }
  });
  form.append(el("div", { class: "chosen" }, el("b", { dir: "auto", text: inst.name }), about),
    el("div", { class: "form" }, seg, el("label", {}, "Quantity", qty), el("label", {}, "Date", date),
      el("div", { class: "price" }, el("label", {}, costName, el("span", { class: "wait" }, cost, el("span", { role: "status" }, shimmer))), source.root, trouble), el("label", {}, feeName, fee), hint),
    err, el("div", { class: "actions" }, sum, el("span", { class: "grow" }), done ? el("button", { type: "button", onclick: done }, "Back") : null, save));
  describe(); lock(); if (!tx) retrieve(); update(); setTimeout(() => qty.focus()); return form;
}
const tradeDialog = (inst, o) => openDialog(o && o.tx ? "Change transaction" : "Add to your portfolio", tradeForm(inst, o));
function manualDialog(name, onPick) {
  const n = el("input", { type: "text", required: true, maxlength: 120, value: name, dir: "auto" }), c = options("Currency", CURRENCIES, "ILS"), t = options("Type", [["stock", "Share"], ["fund", "Fund"], ["bond", "Bond"]], "stock"),
    p = el("input", { type: "number", min: 0, step: "any", required: true }), err = el("p", { class: "err", role: "alert", hidden: true });
  openDialog("Add it yourself", el("form", { onsubmit: async (e) => { e.preventDefault(); try { onPick((await api("manual", { name: n.value, currency: c.value, type: t.value, price: +p.value })).instrument); } catch (x) { err.hidden = false; err.textContent = failText(x); } } },
    el("p", { class: "hint", text: "For something no free source lists. You update its price yourself: click its name in Holdings." }),
    el("div", { class: "form" }, el("label", { class: "full" }, "Name", n), el("div", { class: "field" }, "Type", t.root), el("div", { class: "field" }, "Currency", c.root), el("label", {}, "Price now", p)), err, el("div", { class: "actions" }, el("button", { type: "submit", class: "primary" }, "Continue"))));
}
async function transactionsDialog(id) {
  let r; try { r = await api("transactions?id=" + id); } catch (e) { toast(failText(e)); return; }
  const inst = r.instrument, back = () => transactionsDialog(id), again = () => { D.holdings.some((h) => h.id === id) || r.rows.length > 1 ? back() : dlg.close(); };
  const del = (t) => { const b = el("button", { type: "button", "aria-label": `Hold to delete: ${t.kind === "buy" ? "bought" : "sold"} on ${day(t.date)}` }, "Hold to delete");
    Interactions.holdToConfirm(b, async () => { try { await api("transaction/delete", { id: t.id }); toast("Deleted"); await load(); D.empty ? dlg.close() : again(); } catch (e) { err.hidden = false; err.textContent = failText(e); } }); return b; };
  const err = el("p", { class: "err", role: "alert", hidden: true }), now = el("input", { type: "number", min: 0, step: "any", value: inst.price, "aria-label": "Price now" });
  openDialog(inst.name, [note([inst.symbol || inst.paper_no, inst.exchange, inst.currency].filter(Boolean).join(" · ")),
    r.rows.length ? table([["Date"], [""], ["Quantity", 1], ["Price", 1], ["Fee", 1], [""]], r.rows.slice().reverse().map((t) => [day(t.date), t.kind === "buy" ? "Bought" : "Sold", num(t.qty, 6), amount(`tx.${t.id}.price`, unitPrice(t.price, inst)), amount(`tx.${t.id}.fee`, t.fee ? money(t.fee, inst.currency) : "-"),
      el("span", {}, el("button", { type: "button", class: "link", onclick: () => tradeDialog(inst, { tx: t, done: back }) }, "Change"), " ", del(t))])) : enough("No transactions."), err,
    el("div", { class: "actions" }, inst.manual ? [now, el("button", { type: "button", onclick: async () => { try { await api("manual", { id, price: +now.value }); toast("Price updated"); await load(); back(); } catch (e) { err.hidden = false; err.textContent = failText(e); } } }, "Update price"), el("span", { class: "grow" })] : null,
      el("button", { type: "button", class: "primary", onclick: () => tradeDialog(inst, { done: back }) }, "+ Buy or sell"))]);
}
function cashDialog() {
  const items = H().cash.items, a = el("input", { type: "number", min: 0, step: "any" }), err = el("p", { class: "err", role: "alert", hidden: true });
  const show = (ccy) => { a.value = items[ccy] || ""; }, c = options("Currency", CURRENCIES, "ILS", show); show("ILS");
  openDialog("Cash in your account", el("form", { onsubmit: async (e) => { e.preventDefault(); try { await api("cash", { currency: c.value, amount: +a.value || 0 }); toast("Saved"); await load(); dlg.close(); } catch (x) { err.hidden = false; err.textContent = failText(x); } } },
    el("div", { class: "form" }, el("div", { class: "field" }, "Currency", c.root), el("label", {}, "Amount", a)), err, el("div", { class: "actions" }, el("button", { type: "submit", class: "primary" }, "Save"))));
}
function widgetsDialog() {
  const box = $("widgets"), groups = [...new Set(Object.values(WIDGETS).map((w) => w.group))], was = new Map(); box.textContent = "";     // was: where a widget stood, to put it back
  const flip = (id, w, on) => {
    if (!on) { const n = grid.engine.nodes.find((x) => x.id === id); if (n) was.set(id, { x: n.x, y: n.y, w: n.w, h: n.h }); removeWidget(id, true); return; }
    const [ww, hh] = w.size || w.at.slice(2), node = place({ id, ...(was.get(id) || { w: ww, h: hh, autoPosition: true }) }); draw(id); boardState();
    if (node) setTimeout(() => node.scrollIntoView({ block: "center", behavior: "smooth" }), 60);
  };
  box.append(el("div", { class: "dlg-head" }, el("h2", { id: "widgets-title", text: "Add widget" }), el("button", { type: "button", class: "x", "aria-label": "Close", onclick: () => box.close() }, "×")),
    el("p", { class: "hint", text: "Switch a widget on to put it on the board, off to take it away." }),
    el("div", { class: "catalog-list" }, groups.map((g) => [el("h3", { text: g }), Object.entries(WIDGETS).filter(([, w]) => w.group === g).map(([id, w]) =>
      el("label", { class: "row" }, el("div", {}, w.title, el("small", { text: HELP[id].what })),
        el("input", { type: "checkbox", role: "switch", class: "switch squash", "aria-label": w.title + " on the board", checked: !!bodyOf(id), onchange: (e) => flip(id, w, e.target.checked) })))])));
  box.showModal();
}

// ---- loading ---------------------------------------------------------------------------------------------------------------------
let firstPicker = null, loading = 0, periods = null, totals = null, choosing = 0;
const showView = () => { if (!choosing) { periods.set(D.range); totals.set(D.ccy); } };      // while a choice is on its way, an older answer must not move the pill back
async function load() {
  const mine = ++loading; let d; try { d = await api("summary"); } catch (e) { $("status").textContent = failText(e); return; }
  if (mine !== loading) return;                                             // a newer request is on its way
  D = d;
  $("first").hidden = !D.empty; $("board").hidden = D.empty;
  if (D.empty) {
    $("status").textContent = "";
    if (!firstPicker) { firstPicker = picker(tradeDialog); $("first-picker").append(firstPicker.root); firstPicker.input.focus(); }
    $("catalog-note").textContent = D.catalog < 1000 ? "Downloading the list of instruments. You can already look things up by number or ticker." : `${num(D.catalog)} shares and funds in the list.`;
    return;
  }
  if (!favourites) favourites = new Set(D.favourites);
  if (!periods) {
    periods = options("Period", [["1m", "1M"], ["3m", "3M"], ["6m", "6M"], ["ytd", "This year"], ["1y", "1Y"], ["3y", "3Y"], ["all", "All"]], D.range, (range) => setView({ range }), $("ranges"));
    totals = options("Currency of totals", [["ILS", "₪ ILS"], ["USD", "$ USD"]], D.ccy, (ccy) => setView({ ccy }), $("ccys"));
  }
  showView();
  if (document.activeElement !== $("bench") || !$("bench").length) { $("bench").textContent = ""; D.benches.forEach((b) => $("bench").append(el("option", { value: b.key, text: b.name }))); }
  $("bench").value = D.bench;
  $("status").textContent = (D.as_of ? "Prices checked " + new Date(D.as_of).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "") + (D.refreshing ? " · updating…" : "");
  $("warnings").hidden = !D.warnings.length; $("warnings").textContent = ""; D.warnings.forEach((w) => $("warnings").append(el("p", { dir: "auto", text: w })));
  if (!grid) startBoard(); else drawAll();
}
async function setView(v) { choosing++; $("grid").style.opacity = .6; try { await api("view", v); await load(); } catch (e) { toast(failText(e)); } finally { $("grid").style.opacity = ""; choosing--; showView(); } }
/** After a change the service fetches company data in the background: look again a few times instead of waiting a minute. */
function soon(times = 6) { if (times) setTimeout(async () => { await load(); if (D && D.refreshing) soon(times - 1); }, 2500); }

$("bench").addEventListener("change", (e) => setView({ bench: e.target.value }));
{
  const s = Interactions.expandingSearch({ label: "Add instrument", placeholder: "Paper number, ticker or name", width: 300 });
  picker((inst, o) => { s.clear(); s.close(true); tradeDialog(inst, o); }, s); $("add-instrument").replaceWith(s.root); s.root.id = "add-instrument";
}
$("add-widget").addEventListener("click", widgetsDialog);
$("customize").addEventListener("click", () => { setEditing(true); $("done").focus(); }); $("done").addEventListener("click", () => { setEditing(false); $("customize").focus(); });
Interactions.holdToConfirm($("reset"), () => { const old = D.layout; clearTimeout(saveTimer); fillBoard(defaultLayout()); setEditing(true); D.layout = null; api("layout", { layout: null }).then(() => toast(old ? "Back to the starter board" : "This is the starter board")).catch((e) => toast(failText(e))); });
document.querySelectorAll("[data-try]").forEach((b) => b.addEventListener("click", () => firstPicker && firstPicker.fillWith(b.dataset.try)));
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", drawAll);
function setMenu(open) {
  $("menu").classList.toggle("open", open); $("scrim").hidden = !open; $("menu-btn").setAttribute("aria-expanded", String(open)); $("menu-btn").setAttribute("aria-label", open ? "Close menu" : "Open menu"); (open ? $("menu-close") : $("menu-btn")).focus();
}
$("menu-btn").addEventListener("click", () => setMenu(!$("menu").classList.contains("open"))); $("menu-close").addEventListener("click", () => setMenu(false)); $("scrim").addEventListener("click", () => setMenu(false));
load().then(() => { if (D && D.empty && D.catalog < 1000) soon(12); });
setInterval(() => { if (!document.hidden) load(); }, 60000);
