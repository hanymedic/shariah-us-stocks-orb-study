/* charts-perf.js - the performance charts. Hand-drawn SVG, no library, no CDN, no font.
 *
 * They exist because the comparison is the point: eight curves on one set of axes, a drawdown
 * chart aligned under them, the selected book's daily bars, and the distribution of its trades in
 * R. Every mark is a published per-session figure; nothing is smoothed or interpolated between
 * sessions a source did not publish.
 *
 * Hover: Charts.mount() attaches one handler per chart. Charts sharing a group (the equity chart
 * and the drawdown chart) move together, so a dip in one is legible in the other.
 */
(function () {
  "use strict";

  var C = window.Charts;
  var REG = {}, GROUPS = {};

  function esc(s) { return C.esc(s); }
  function num(v) { return typeof v === "number" && isFinite(v); }

  function fmtMoneySigned(v) {
    if (!num(v)) return "--";
    if (v === 0) return "$0";
    return (v < 0 ? "-$" : "+$") + fmtMoney(Math.abs(v)).slice(1);
  }
  function fmtPct(v, dp) {
    if (!num(v)) return "--";
    return (v > 0 ? "+" : v < 0 ? "-" : "") + Math.abs(v).toFixed(dp == null ? 2 : dp) + "%";
  }
  function fmtMoney(v, dp) {
    if (!num(v)) return "--";
    var a = Math.abs(v), s;
    if (a >= 1000000) s = (a / 1000000).toFixed(1) + "M";
    else if (a >= 1000) s = (a / 1000).toFixed(a >= 10000 ? 0 : 1) + "k";
    else s = a.toFixed(dp == null ? 0 : dp);
    return (v < 0 ? "-$" : "$") + s;
  }

  function tk() {
    var cs = window.getComputedStyle(document.documentElement);
    var g = function (n, d) { var v = cs.getPropertyValue(n); return (v && v.trim()) || d; };
    return { grid: g("--grid", "#eceff4"), zero: g("--zero", "#cbd5e1"),
             cross: g("--cross", "#334155"), pos: g("--pos", "#0e9f6e"),
             neg: g("--neg", "#dc2626"), run: g("--text", "#0f172a"),
             muted: g("--muted", "#8a94a3") };
  }

  function paintTokens(s, T) {
    var q = function (v) { return '"' + v + '"'; };
    return s.replace(/T\.grid/g, q(T.grid)).replace(/T\.zero/g, q(T.zero))
      .replace(/T\.cross/g, q(T.cross)).replace(/T\.pos/g, q(T.pos))
      .replace(/T\.neg/g, q(T.neg)).replace(/T\.muted/g, q(T.muted))
      .replace(/T\.run/g, q(T.run));
  }

  function register(id, spec) {
    REG[id] = spec;
    if (spec.group) {
      GROUPS[spec.group] = GROUPS[spec.group] || [];
      if (GROUPS[spec.group].indexOf(id) < 0) GROUPS[spec.group].push(id);
    }
  }

  function geometry(narrow) {
    return {
      W: narrow ? 430 : 1040,
      left: narrow ? 48 : 62,
      right: narrow ? 12 : 18,
      top: 18,
    };
  }

  /* ------------------------------------------------------------------ shared hover */
  function valueAt(series, i, key) {
    var p = series.points[i];
    if (!p) return null;
    return key === "dd" ? p.dd_pct : (key === "ddabs" ? p.dd : p.pct);
  }

  function paint(group, i, clientY, rect, el) {
    var T = tk();
    var ids = GROUPS[group] || [];
    var tip = null;
    ids.forEach(function (id) {
      var s = REG[id];
      if (!s) return;
      var x = s.geom.left + (i * s.geom.plotW) / Math.max(1, s.n - 1);
      if (s.xh) s.xh.setAttribute("x1", x), s.xh.setAttribute("x2", x);
      (s.dots || []).forEach(function (d) { d.setAttribute("cx", x); });
      if (s.tip) tip = s;
    });
    if (!tip) return;
    var day = tip.days[i];
    if (!day) return;
    if (tip.bars) {
      var b = tip.bars[i];
      if (!b || !tip.tipEl) return;
      tip.tipEl.innerHTML = '<div class="tipdate">' + esc(day) + "</div>" +
        '<div class="tiprow near"><i style="background:' + (b.pnl >= 0 ? T.pos : T.neg) +
        '"></i><span class="n">day</span><b>' + esc(fmtMoneySigned(b.pnl)) + "</b></div>" +
        '<div class="tiprow"><i style="background:#e8ebf1"></i><span class="n">running</span><b>' +
        esc(fmtMoneySigned(b.cum)) + "</b></div>";
      tip.tipEl.style.display = "block";
      var fracB = tip.n > 1 ? i / (tip.n - 1) : 0;
      var pxB = tip.geom.left + fracB * tip.geom.plotW;
      var wB = tip.tipEl.offsetWidth || 200;
      var lB = (pxB / tip.geom.W) * (rect ? rect.width : tip.geom.W);
      var maxB = (rect ? rect.width : tip.geom.W) - wB - 6;
      tip.tipEl.style.left = Math.max(6, Math.min(maxB, lB + 14)) + "px";
      tip.tipEl.style.top = "10px";
      return;
    }
    var vbY = null;
    if (num(clientY) && rect && rect.height) {
      vbY = (clientY - rect.top) / rect.height * tip.geom.H;
    }
    var rows = [], nearest = null, best = 1e9;
    tip.series.forEach(function (sr) {
      var p = sr.points[i];
      if (!p) return;
      var v = tip.unit === "pct" ? p.pct : p.cum;
      if (!num(v)) return;
      var y = tip.geom.top + tip.geom.plotH -
        ((v - tip.lo) / (tip.hi - tip.lo)) * tip.geom.plotH;
      if (vbY !== null && Math.abs(y - vbY) < best) { best = Math.abs(y - vbY); nearest = sr.id; }
      rows.push({ id: sr.id, label: sr.label, color: sr.color, value: v, dd: p.dd_pct });
    });
    rows.sort(function (a, b) { return b.value - a.value; });
    var html = '<div class="tipdate">' + esc(day) + "</div>";
    rows.forEach(function (r) {
      html += '<div class="tiprow' + (r.id === nearest ? " near" : "") + '">' +
        '<i style="background:' + esc(r.color) + '"></i>' +
        '<span class="n">' + esc(r.label) + "</span>" +
        '<b>' + esc(tip.unit === "pct" ? fmtPct(r.value) : fmtMoney(r.value, 0)) + "</b>" +
        (num(r.dd) ? '<span class="dd">' + esc(fmtPct(r.dd)) + "</span>" : "") + "</div>";
    });
    var tipEl = tip.tipEl;
    if (tipEl) {
      tipEl.innerHTML = html;
      tipEl.style.display = "block";
      var frac = tip.n > 1 ? i / (tip.n - 1) : 0;
      var px = tip.geom.left + frac * tip.geom.plotW;
      var width = tipEl.offsetWidth || 220;
      var leftPx = (px / tip.geom.W) * (rect ? rect.width : tip.geom.W);
      var maxLeft = (rect ? rect.width : tip.geom.W) - width - 6;
      tipEl.style.left = Math.max(6, Math.min(maxLeft, leftPx + 14)) + "px";
      tipEl.style.top = "10px";
    }
  }

  function clear(group) {
    (GROUPS[group] || []).forEach(function (id) {
      var s = REG[id];
      if (s && s.tipEl) s.tipEl.style.display = "none";
    });
  }

  C.spec = function (id) { return REG[id]; };
  C._register = register;
  C.paint = paint;
  C.clear = clear;
  C.mount = function () {
    [].forEach.call(document.querySelectorAll("[data-cid]"), function (el) {
      var id = el.getAttribute("data-cid");
      var spec = REG[id];
      if (!spec) return;
      var svg = el.querySelector("svg");
      if (!svg) return;
      spec.tipEl = el.querySelector(".tip") || null;
      spec.xh = svg.querySelector(".xh") || null;
      el.addEventListener("mousemove", function (ev) {
        var rect = svg.getBoundingClientRect();
        var vb = (ev.clientX - rect.left) / rect.width * spec.geom.W;
        var frac = (vb - spec.geom.left) / spec.geom.plotW;
        var i = Math.round(frac * (spec.n - 1));
        if (i < 0 || i > spec.n - 1) return;
        paint(spec.group, i, ev.clientY, rect, el);
      });
      el.addEventListener("mouseleave", function () { clear(spec.group); });
    });
  };

  /* The x-axis is the range's sessions, including any the holdout withholds. Positioning by the
     points alone would draw the two sessions either side of a withheld window as neighbours, which
     is a line through days the page refused to draw. */
  function axisDays(d, series) {
    var days = (d.days && d.days.length > 1) ? d.days.slice() : [], seen = {};
    if (!days.length) {
      series.forEach(function (s) {
        s.points.forEach(function (p) { if (!seen[p.day]) { seen[p.day] = 1; days.push(p.day); } });
      });
      days.sort();
    }
    return days;
  }

  function heldSet(d) {
    var held = {};
    (d.withheld || []).forEach(function (day) { held[day] = 1; });
    return held;
  }

  /* One polyline per unbroken run: a withheld session between two points ends the run. */
  function runs(points, idx, days, held) {
    var out = [], cur = [];
    points.forEach(function (p) {
      if (idx[p.day] === undefined) return;
      if (cur.length) {
        var prev = idx[cur[cur.length - 1].day], cut = false;
        for (var i = prev + 1; i < idx[p.day]; i++) { if (held[days[i]]) { cut = true; break; } }
        if (cut) { if (cur.length > 1) out.push(cur); cur = []; }
      }
      cur.push(p);
    });
    if (cur.length > 1) out.push(cur);
    return out;
  }

  /* ------------------------------------------------------------------ equity curves */
  function equity(d) {
    var T = tk();
    var series = (d.series || []).filter(function (s) { return s.points && s.points.length; });
    if (!series.length) return "";
    var unit = d.unit === "pct" ? "pct" : "dollars";
    var days = axisDays(d, series), held = heldSet(d);
    if (days.length < 2) return "";
    var idx = {};
    days.forEach(function (day, i) { idx[day] = i; });
    var narrow = typeof window !== "undefined" && window.innerWidth && window.innerWidth < 780;
    var g = geometry(narrow);
    var H = narrow ? 380 : 430;
    g.H = H;
    g.plotW = g.W - g.left - g.right;
    g.plotH = H - g.top - (narrow ? 30 : 34);
    var val = function (p) { return unit === "pct" ? p.pct : p.cum; };
    var vals = [];
    series.forEach(function (s) {
      s.points.forEach(function (p) { var v = val(p); if (num(v)) vals.push(v); });
    });
    if (!vals.length) return "";
    var lo = Math.min(0, Math.min.apply(null, vals));
    var hi = Math.max(0, Math.max.apply(null, vals));
    if (lo === hi) { lo -= 1; hi += 1; }
    var pad = (hi - lo) * 0.08;
    lo = Math.min.apply(null, vals) >= 0 ? 0 : lo - pad;
    hi = Math.max.apply(null, vals) <= 0 ? 0 : hi + pad;
    var px = function (i) { return g.left + (i * g.plotW) / Math.max(1, days.length - 1); };
    var py = function (v) { return g.top + g.plotH - ((v - lo) / (hi - lo)) * g.plotH; };

    var out = '<svg class="chart eqchart" viewBox="0 0 ' + g.W + " " + H +
      '" preserveAspectRatio="none" role="img" aria-label="cumulative return per book">';
    // horizontal grid + y labels
    for (var t = 0; t <= 4; t++) {
      var v = lo + ((hi - lo) * t) / 4, y = py(v);
      out += '<line x1="' + g.left + '" x2="' + (g.W - g.right) + '" y1="' + y.toFixed(1) +
        '" y2="' + y.toFixed(1) + '" stroke=T.grid/>';
      out += '<text x="' + (g.left - 8) + '" y="' + (y + 3.5).toFixed(1) +
        '" class="axis" text-anchor="end">' +
        (unit === "pct" ? v.toFixed(1) + "%" : fmtMoney(v)) + "</text>";
    }
    if (lo < 0 && hi > 0) {
      out += '<line x1="' + g.left + '" x2="' + (g.W - g.right) + '" y1="' + py(0).toFixed(1) +
        '" y2="' + py(0).toFixed(1) + '" stroke=T.zero stroke-width="1" stroke-dasharray="4 4"/>';
    }
    // the focus line's worst drawdown, shaded on the equity chart too
    var dd = d.dd || {};
    if (dd && dd.peak && dd.trough && idx[dd.peak] !== undefined && idx[dd.trough] !== undefined) {
      var x0 = px(idx[dd.peak]), x1 = px(idx[dd.trough]);
      if (x1 > x0) {
        out += '<rect x="' + x0.toFixed(1) + '" y="' + g.top + '" width="' + (x1 - x0).toFixed(1) +
          '" height="' + g.plotH + '" fill=T.neg opacity="0.07"/>';
      }
    }
    // lines, focus last
    var ordered = series.slice().sort(function (a, b) {
      return (a.id === d.focus ? 1 : 0) - (b.id === d.focus ? 1 : 0);
    });
    ordered.forEach(function (s) {
      var focus = s.id === d.focus;
      runs(s.points.filter(function (p) { return num(val(p)); }), idx, days, held)
        .forEach(function (run) {
          var pts = run.map(function (p) {
            return px(idx[p.day]).toFixed(1) + "," + py(val(p)).toFixed(1);
          });
          out += '<polyline points="' + pts.join(" ") + '" fill="none" stroke="' + s.color +
            '" stroke-width="' + (focus ? 2.2 : 1.5) + '" stroke-linejoin="round" ' +
            'stroke-linecap="round" opacity="' + (focus ? 1 : 0.82) + '"/>';
        });
    });
    // x labels
    // no date labels here: the drawdown chart sits directly under this one on the same x-axis
    // and carries them, so the two rows of dates cannot collide.
    // the hover furniture
    out += '<line class="xh" x1="0" x2="0" y1="' + g.top + '" y2="' + (g.top + g.plotH) +
      '" stroke=T.cross stroke-width="0.8" stroke-dasharray="3 3" opacity="0"/>';
    out += "</svg>";
    out = paintTokens(out, T);

    register(d.id, {
      group: d.group || d.id, days: days, n: days.length, geom: g, lo: lo, hi: hi,
      unit: unit, series: series, tipEl: null, tip: true, xh: null
    });
    return '<div class="chartwrap" data-cid="' + esc(d.id) + '">' + out +
      '<div class="tip" id="tip-' + esc(d.id) + '"></div></div>';
  }

  C.equity = equity;
})();

/* ------------------------------------------------------------------ drawdown, bars, histogram */
(function () {
  "use strict";
  var C = window.Charts;

  function esc(s) { return C.esc(s); }
  function num(v) { return typeof v === "number" && isFinite(v); }
  function fmtMoney(v) {
    if (!num(v)) return "--";
    var a = Math.abs(v), s;
    if (a >= 1000000) s = (a / 1000000).toFixed(1) + "M";
    else if (a >= 1000) s = (a / 1000).toFixed(a >= 10000 ? 0 : 1) + "k";
    else s = a.toFixed(0);
    return (v < 0 ? "-$" : "$") + s;
  }
  function fmtPct(v, dp) {
    if (!num(v)) return "--";
    return (v > 0 ? "+" : v < 0 ? "-" : "") + Math.abs(v).toFixed(dp == null ? 2 : dp) + "%";
  }
  function tk() {
    var cs = window.getComputedStyle(document.documentElement);
    var g = function (n, d) { var v = cs.getPropertyValue(n); return (v && v.trim()) || d; };
    return { grid: g("--grid", "#eceff4"), zero: g("--zero", "#cbd5e1"),
             cross: g("--cross", "#334155"), pos: g("--pos", "#0e9f6e"),
             neg: g("--neg", "#dc2626"), run: g("--text", "#0f172a"),
             muted: g("--muted", "#8a94a3") };
  }

  function paintTokens(s, T) {
    var q = function (v) { return '"' + v + '"'; };
    return s.replace(/T\.grid/g, q(T.grid)).replace(/T\.zero/g, q(T.zero))
      .replace(/T\.cross/g, q(T.cross)).replace(/T\.pos/g, q(T.pos))
      .replace(/T\.neg/g, q(T.neg)).replace(/T\.muted/g, q(T.muted))
      .replace(/T\.run/g, q(T.run));
  }

  function reg(id, spec) { if (C._register) C._register(id, spec); }

  /* drawdown under the equity chart: same x-axis, same margins, so the dips line up */
  function drawdown(d) {
    var T = tk();
    var series = (d.series || []).filter(function (s) { return s.points && s.points.length; });
    if (!series.length) return "";
    var days = axisDays(d, series), held = heldSet(d);
    if (days.length < 2) return "";
    var idx = {};
    days.forEach(function (day, i) { idx[day] = i; });
    var narrow = typeof window !== "undefined" && window.innerWidth && window.innerWidth < 780;
    var W = narrow ? 430 : 1040, left = narrow ? 48 : 62, right = narrow ? 12 : 18;
    var H = narrow ? 150 : 160, top = 12, bottom = narrow ? 26 : 30;
    var plotW = W - left - right, plotH = H - top - bottom;
    var vals = [];
    series.forEach(function (s) {
      s.points.forEach(function (p) { if (num(p.dd_pct)) vals.push(p.dd_pct); });
    });
    if (!vals.length) return "";
    var lo = Math.min.apply(null, vals), hi = 0;
    if (lo === hi) lo = -1;
    var pad = (hi - lo) * 0.08;
    lo -= pad;
    var px = function (i) { return left + (i * plotW) / Math.max(1, days.length - 1); };
    var py = function (v) { return top + plotH - ((v - lo) / (hi - lo)) * plotH; };
    var out = '<svg class="chart ddchart" viewBox="0 0 ' + W + " " + H +
      '" preserveAspectRatio="none" role="img" aria-label="drawdown per book">';
    for (var t = 0; t <= 2; t++) {
      var v = lo + ((hi - lo) * t) / 2, y = py(v);
      out += '<line x1="' + left + '" x2="' + (W - right) + '" y1="' + y.toFixed(1) + '" y2="' +
        y.toFixed(1) + '" stroke=T.grid/>';
      out += '<text x="' + (left - 8) + '" y="' + (y + 3.5).toFixed(1) +
        '" class="axis" text-anchor="end">' + v.toFixed(1) + "%</text>";
    }
    out += '<line x1="' + left + '" x2="' + (W - right) + '" y1="' + py(0).toFixed(1) + '" y2="' +
      py(0).toFixed(1) + '" stroke=T.zero stroke-width="1"/>';
    var ordered = series.slice().sort(function (a, b) {
      return (a.id === d.focus ? 1 : 0) - (b.id === d.focus ? 1 : 0);
    });
    ordered.forEach(function (s) {
      var focus = s.id === d.focus;
      runs(s.points.filter(function (p) { return num(p.dd_pct); }), idx, days, held)
        .forEach(function (run) {
          var pts = run.map(function (p) {
            return px(idx[p.day]).toFixed(1) + "," + py(p.dd_pct).toFixed(1);
          });
          out += '<polyline points="' + pts.join(" ") + '" fill="none" stroke="' + s.color +
            '" stroke-width="' + (focus ? 1.8 : 1.1) + '" stroke-linejoin="round" opacity="' +
            (focus ? 0.95 : 0.6) + '"/>';
        });
    });
    var step = Math.max(1, Math.floor(days.length / (narrow ? 4 : 9)));
    days.forEach(function (day, i) {
      if (i % step !== 0) return;
      out += '<text x="' + px(i).toFixed(1) + '" y="' + (H - 8) + '" class="axis" ' +
        'text-anchor="middle">' + esc(day.slice(2)) + "</text>";
    });
    out += '<line class="xh" x1="0" x2="0" y1="' + top + '" y2="' + (top + plotH) +
      '" stroke=T.cross stroke-width="0.8" stroke-dasharray="3 3" opacity="0"/>';
    out += "</svg>";
    out = paintTokens(out, T);
    reg(d.id, {
      group: d.group || d.id, days: days, n: days.length,
      geom: { W: W, left: left, right: right, top: top, H: H, plotW: plotW, plotH: plotH },
      lo: lo, hi: hi, unit: "dd", series: series, tipEl: null, xh: null
    });
    return '<div class="chartwrap" data-cid="' + esc(d.id) + '">' + out + "</div>";
  }

  /* daily P&L bars with the running total on a second axis */
  function bars(d) {
    var T = tk();
    var rows = (d.rows || []).filter(function (r) { return num(r.pnl); });
    if (rows.length < 1) return "";
    var narrow = typeof window !== "undefined" && window.innerWidth && window.innerWidth < 780;
    var W = narrow ? 430 : 640, H = narrow ? 260 : 250;
    var left = narrow ? 44 : 56, right = narrow ? 40 : 52, top = 14, bottom = 26;
    var plotW = W - left - right, plotH = H - top - bottom;
    var pnls = rows.map(function (r) { return r.pnl; });
    var cums = rows.map(function (r) { return num(r.cum) ? r.cum : 0; });
    var lo = Math.min(0, Math.min.apply(null, pnls)), hi = Math.max(0, Math.max.apply(null, pnls));
    if (lo === hi) { lo -= 1; hi += 1; }
    var padL = (hi - lo) * 0.08;
    lo = Math.min.apply(null, pnls) >= 0 ? 0 : lo - padL;
    hi = Math.max.apply(null, pnls) <= 0 ? 0 : hi + padL;
    var clo = Math.min(0, Math.min.apply(null, cums)), chi = Math.max(0, Math.max.apply(null, cums));
    if (clo === chi) { clo -= 1; chi += 1; }
    var padR = (chi - clo) * 0.08;
    clo -= padR; chi += padR;
    var bw = plotW / rows.length;
    var barW = Math.max(1.5, Math.min(narrow ? 8 : 10, bw * 0.66));
    var px = function (i) { return left + i * bw + bw / 2; };
    var pyL = function (v) { return top + plotH - ((v - lo) / (hi - lo)) * plotH; };
    var pyR = function (v) { return top + plotH - ((v - clo) / (chi - clo)) * plotH; };
    var out = '<svg class="chart barchart" viewBox="0 0 ' + W + " " + H +
      '" preserveAspectRatio="none" role="img" aria-label="daily profit and loss with the running total">';
    [0, 0.5, 1].forEach(function (f) {
      var v = lo + (hi - lo) * f, y = pyL(v);
      out += '<line x1="' + left + '" x2="' + (W - right) + '" y1="' + y.toFixed(1) + '" y2="' +
        y.toFixed(1) + '" stroke=T.grid/>';
      out += '<text x="' + (left - 6) + '" y="' + (y + 3.5).toFixed(1) +
        '" class="axis" text-anchor="end">' + fmtMoney(v) + "</text>";
    });
    [0, 1].forEach(function (f) {
      var v = clo + (chi - clo) * f, y = pyR(v);
      out += '<text x="' + (W - right + 6) + '" y="' + (y + 3.5).toFixed(1) +
        '" class="axis" fill=T.muted>' + fmtMoney(v) + "</text>";
    });
    out += '<line x1="' + left + '" x2="' + (W - right) + '" y1="' + pyL(0).toFixed(1) + '" y2="' +
      pyL(0).toFixed(1) + '" stroke=T.zero/>';
    rows.forEach(function (r, i) {
      var y0 = pyL(0), y1 = pyL(r.pnl);
      var top_ = Math.min(y0, y1), h = Math.max(1, Math.abs(y1 - y0));
      out += '<rect x="' + (px(i) - barW / 2).toFixed(1) + '" y="' + top_.toFixed(1) + '" width="' +
        barW.toFixed(1) + '" height="' + h.toFixed(1) + '" fill="' +
        (r.pnl >= 0 ? T.pos : T.neg) + '" opacity="0.72"/>';
    });
    var pts = rows.map(function (r, i) { return px(i).toFixed(1) + "," + pyR(cums[i]).toFixed(1); });
    if (pts.length > 1) {
      out += '<polyline points="' + pts.join(" ") + '" fill="none" stroke="#0f172a" ' +
        'stroke-width="1.4" opacity="0.85"/>';
    }
    var step = Math.max(1, Math.floor(rows.length / (narrow ? 4 : 7)));
    rows.forEach(function (r, i) {
      if (i % step === 0 || i === rows.length - 1) {
        out += '<text x="' + px(i).toFixed(1) + '" y="' + (H - 8) + '" class="axis" ' +
          'text-anchor="middle">' + esc(r.day.slice(5)) + "</text>";
      }
    });
    out += '<line class="xh" x1="0" x2="0" y1="' + top + '" y2="' + (top + plotH) +
      '" stroke=T.cross stroke-width="0.8" stroke-dasharray="3 3" opacity="0"/>';
    out += "</svg>";
    out = paintTokens(out, T);
    reg(d.id, {
      group: d.group || d.id, days: rows.map(function (r) { return r.day; }), n: rows.length,
      geom: { W: W, left: left, right: right, top: top, H: H, plotW: plotW, plotH: plotH },
      lo: lo, hi: hi, unit: "dollars", series: [], tipEl: null, xh: null,
      bars: rows
    });
    return '<div class="chartwrap" data-cid="' + esc(d.id) + '">' + out +
      '<div class="tip" id="tip-' + esc(d.id) + '"></div></div>';
  }

  /* the distribution of trade outcomes in R */
  function hist(d) {
    var T = tk();
    var h = d.hist;
    if (!h || !h.counts || !h.counts.length) return "";
    var narrow = typeof window !== "undefined" && window.innerWidth && window.innerWidth < 780;
    var W = narrow ? 430 : 640, H = 220, left = 44, right = 12, top = 14, bottom = 30;
    var plotW = W - left - right, plotH = H - top - bottom;
    var max = Math.max.apply(null, h.counts);
    if (!max) return "";
    var bw = plotW / h.counts.length;
    var out = '<svg class="chart histchart" viewBox="0 0 ' + W + " " + H +
      '" preserveAspectRatio="none" role="img" aria-label="distribution of trade results in R">';
    out += '<line x1="' + left + '" x2="' + (W - right) + '" y1="' + (top + plotH) + '" y2="' +
      (top + plotH) + '" stroke=T.zero/>';
    h.counts.forEach(function (c, i) {
      var x = left + i * bw;
      var hgt = (c / max) * plotH;
      var mid = h.lo + (i + 0.5) * h.step;
      var colour = mid < 0 ? T.neg : T.pos;
      out += '<rect x="' + (x + bw * 0.12).toFixed(1) + '" y="' + (top + plotH - hgt).toFixed(1) +
        '" width="' + (bw * 0.76).toFixed(1) + '" height="' + Math.max(0.8, hgt).toFixed(1) +
        '" fill="' + colour + '" opacity="0.72"><title>' +
        esc((h.lo + i * h.step).toFixed(2) + " to " + (h.lo + (i + 1) * h.step).toFixed(2) +
            " R: " + c + (c === 1 ? " trade" : " trades")) + "</title></rect>";
    });
    // zero line where the sign flips
    var zeroX = left + ((0 - h.lo) / h.step) * bw;
    out += '<line x1="' + zeroX.toFixed(1) + '" x2="' + zeroX.toFixed(1) + '" y1="' + top +
      '" y2="' + (top + plotH) + '" stroke=T.cross stroke-width="0.9" stroke-dasharray="3 3" opacity="0.6"/>';
    [0, max].forEach(function (v, k) {
      var y = top + plotH - (v / max) * plotH;
      out += '<text x="' + (left - 6) + '" y="' + (y + (k ? 9 : 3)).toFixed(1) +
        '" class="axis" text-anchor="end">' + v + "</text>";
    });
    [-1.5, -1, -0.5, 0, 0.5, 1, 1.5, 2].forEach(function (tick) {
      var x = left + ((tick - h.lo) / h.step) * bw;
      out += '<text x="' + x.toFixed(1) + '" y="' + (H - 9) + '" class="axis" text-anchor="middle">' +
        (tick > 0 ? "+" : "") + tick + "R</text>";
    });
    out += "</svg>";
    return paintTokens(out, T);
  }

  C.drawdown = drawdown;
  C.bars = bars;
  C.hist = hist;
})();
