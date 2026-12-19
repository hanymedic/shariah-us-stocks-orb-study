/* charts.js - SVG drawn by hand. No library, no CDN, no font: the page loads nothing but itself.
 *
 * Every function takes published numbers and returns markup. Nothing here computes an indicator:
 * a level is where the engine put it, and the only arithmetic is where to put the ink.
 */
(function () {
  "use strict";

  var NS = "http://www.w3.org/2000/svg";

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c];
    });
  }

  function extent(values) {
    var lo = Infinity, hi = -Infinity;
    values.forEach(function (v) {
      if (typeof v === "number" && isFinite(v)) { if (v < lo) lo = v; if (v > hi) hi = v; }
    });
    if (!isFinite(lo) || !isFinite(hi)) return null;
    if (lo === hi) { lo -= 1; hi += 1; }
    return [lo, hi];
  }

  function fmtPrice(v) {
    if (typeof v !== "number") return "--";
    return v >= 1000 ? v.toFixed(1) : v.toFixed(2);
  }

  /* ------------------------------------------------------------------ sparkline */
  function spark(values, opts) {
    opts = opts || {};
    var w = opts.width || 260, h = opts.height || 46, pad = 3;
    if (!values || values.length < 2) return "";
    var ex = extent(values);
    if (!ex) return "";
    var lo = ex[0], hi = ex[1];
    /* x by clock when the caller supplies the times, so a long gap between two
       points reads as a long gap instead of one more equal step. */
    var byClock = null;
    if (opts.times && opts.times.length === values.length) {
      var mins = opts.times.map(function (t) {
        var q = String(t).split(":");
        return (parseInt(q[0], 10) || 0) * 60 + (parseInt(q[1], 10) || 0);
      });
      var t0 = Math.min.apply(null, mins), t1 = Math.max.apply(null, mins);
      if (t1 > t0) byClock = function (i) { return (mins[i] - t0) / (t1 - t0); };
    }
    var x = byClock
      ? function (i) { return pad + byClock(i) * (w - 2 * pad); }
      : function (i) { return pad + (i * (w - 2 * pad)) / (values.length - 1); };
    var y = function (v) { return h - pad - ((v - lo) / (hi - lo)) * (h - 2 * pad); };
    var pts = values.map(function (v, i) { return x(i).toFixed(1) + "," + y(v).toFixed(1); });
    var first = values[0];
    var last = values[values.length - 1];
    var colour = last >= first ? (opts.pos || "#0e9f6e") : (opts.neg || "#dc2626");
    var area = "M" + x(0).toFixed(1) + "," + (h - pad) + " L" + pts.join(" L") +
      " L" + x(values.length - 1).toFixed(1) + "," + (h - pad) + " Z";
    return '<svg class="chart spark" viewBox="0 0 ' + w + " " + h + '" preserveAspectRatio="none" ' +
      'height="' + h + '">' +
      '<path d="' + area + '" fill="' + colour + '" opacity="0.08"/>' +
      '<polyline points="' + pts.join(" ") + '" fill="none" stroke="' + colour +
      '" stroke-width="1.4" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>' +
      '<line x1="' + pad + '" x2="' + (w - pad) + '" y1="' + y(first).toFixed(1) + '" y2="' +
      y(first).toFixed(1) + '" stroke="#4a5468" stroke-width="0.7" stroke-dasharray="3 3"/>' +
      "</svg>";
  }

  /* ------------------------------------------------------------------ bracket ladder */
  function ladder(pos) {
    var w = 320, h = 44, pad = 26;
    var marks = [];
    if (typeof pos.stop === "number") marks.push({ v: pos.stop, k: "stop" });
    if (typeof pos.mark === "number") marks.push({ v: pos.mark, k: "mark" });
    if (typeof pos.target === "number") marks.push({ v: pos.target, k: "target" });
    if (marks.length < 2) {
      return '<svg class="ladder" viewBox="0 0 ' + w + " " + h + '"><text x="0" y="20" ' +
        'class="axis">no level pair to draw</text></svg>';
    }
    var ex = extent(marks.map(function (m) { return m.v; }));
    var lo = ex[0] - (ex[1] - ex[0]) * 0.18, hi = ex[1] + (ex[1] - ex[0]) * 0.18;
    var x = function (v) { return pad + ((v - lo) / (hi - lo)) * (w - 2 * pad); };
    var out = '<svg class="ladder" viewBox="0 0 ' + w + " " + h +
      '" preserveAspectRatio="none">';
    out += '<line x1="' + pad + '" x2="' + (w - pad) + '" y1="22" y2="22" stroke="#262c38" stroke-width="1"/>';
    marks.forEach(function (m) {
      var colour = m.k === "stop" ? "#ff5a5a" : m.k === "target" ? "#2ee06a" : "#e8ebf1";
      var cx = x(m.v);
      out += '<line x1="' + cx.toFixed(1) + '" x2="' + cx.toFixed(1) + '" y1="13" y2="31" stroke="' +
        colour + '" stroke-width="1.4"/>';
      if (m.k === "mark") {
        out += '<circle cx="' + cx.toFixed(1) + '" cy="22" r="3.4" fill="' + colour + '"/>';
      } else {
        out += '<circle cx="' + cx.toFixed(1) + '" cy="22" r="2.4" fill="none" stroke="' + colour +
          '" stroke-width="1.4"/>';
      }
    });
    return out + "</svg>";
  }

  /* ------------------------------------------------------------------ candles */
  function candles(d) {
    var bars = d.bars || [];
    if (!bars.length) return "";
    var W = 1000, priceH = 380, gap = 26, volH = 104, left = 48, right = 84, top = 12;
    var H = top + priceH + gap + volH + 24;
    var plotW = W - left - right;

    var lows = bars.map(function (b) { return b.l; });
    var highs = bars.map(function (b) { return b.h; });
    var lines = [], seriesList = [];
    if (typeof d.orh === "number") lines.push({ v: d.orh, k: "orh" });
    if (typeof d.stop === "number") lines.push({ v: d.stop, k: "stop" });
    if (typeof d.target === "number") lines.push({ v: d.target, k: "target" });
    noteSeries(d.vwap, "vwap", lines, seriesList);
    noteSeries(d.ema9, "ema9", lines, seriesList);
    var seriesValues = [];
    seriesList.forEach(function (s) {
      s.series.forEach(function (pt) {
        var v = (pt && typeof pt === "object") ? pt.v : pt;
        if (typeof v === "number") seriesValues.push(v);
      });
    });
    var ex = extent(lows.concat(highs).concat(seriesValues)
      .concat(lines.map(function (l) { return l.v; })));
    if (!ex) return "";
    var padV = (ex[1] - ex[0]) * 0.06;
    var lo = ex[0] - padV, hi = ex[1] + padV;
    var n = bars.length;
    var bw = plotW / n;
    var bodyW = Math.max(2, Math.min(11, bw * 0.62));

    function px(i) { return left + i * bw + bw / 2; }
    function py(v) { return top + priceH - ((v - lo) / (hi - lo)) * priceH; }

    var out = '<svg class="chart" viewBox="0 0 ' + W + " " + H + '" preserveAspectRatio="xMidYMid meet">';

    // opening range band
    var orr = d.opening_range;
    if (orr && typeof orr.high === "number" && typeof orr.low === "number") {
      var i0 = indexOfTime(bars, orr.from);
      var i1 = indexOfTime(bars, orr.to);
      if (i0 < 0) i0 = 0;
      if (i1 < 0) i1 = Math.min(n - 1, 4);
      var x0 = left + i0 * bw, x1 = left + (i1 + 1) * bw;
      out += '<rect x="' + x0.toFixed(1) + '" y="' + py(orr.high).toFixed(1) + '" width="' +
        Math.max(2, x1 - x0).toFixed(1) + '" height="' +
        Math.abs(py(orr.low) - py(orr.high)).toFixed(1) + '" fill="#2f4a7a" opacity="0.16"/>';
      var cap = "opening range " + esc(orr.from) + "-" + esc(orr.to);
      out += '<rect x="' + (x0 + 1).toFixed(1) + '" y="' + (py(orr.high) - 16).toFixed(1) +
        '" width="' + (cap.length * 5.4 + 8).toFixed(1) + '" height="13" fill="#0b0d12" opacity="0.9"/>';
      out += '<text x="' + (x0 + 6).toFixed(1) + '" y="' + (py(orr.high) - 6).toFixed(1) +
        '" class="axis">' + cap + "</text>";
    }

    // horizontal levels
    lines.forEach(function (l) {
      var colour = l.k === "stop" ? "#ff5a5a" : l.k === "target" ? "#2ee06a"
        : l.k === "ema9" ? "#b07dff" : "#4d8dff";
      var y = py(l.v);
      out += '<line x1="' + left + '" x2="' + (W - right) + '" y1="' + y.toFixed(1) + '" y2="' +
        y.toFixed(1) + '" stroke="' + colour + '" stroke-width="1" stroke-dasharray="5 4" opacity="0.85"/>';
      var name = l.k === "orh" ? "ORH" : l.k === "ema9" ? "EMA9" : l.k === "vwap" ? "VWAP"
        : l.k.toUpperCase();
      out += '<rect x="' + (W - right + 4) + '" y="' + (y - 8).toFixed(1) +
        '" width="72" height="16" rx="3" fill="#0b0d12" stroke="' + colour + '" opacity="0.9"/>';
      out += '<text x="' + (W - right + 9) + '" y="' + (y + 3.6).toFixed(1) +
        '" class="axis" fill="' + colour + '">' + name + " " + fmtPrice(l.v) + "</text>";
    });

    // candles
    bars.forEach(function (b, i) {
      var up = b.c >= b.o;
      var colour = up ? "#2ee06a" : "#ff5a5a";
      var cx = px(i);
      out += '<line x1="' + cx.toFixed(1) + '" x2="' + cx.toFixed(1) + '" y1="' + py(b.h).toFixed(1) +
        '" y2="' + py(b.l).toFixed(1) + '" stroke="' + colour + '" stroke-width="1"/>';
      var yTop = py(Math.max(b.o, b.c));
      var hBody = Math.max(1, Math.abs(py(b.o) - py(b.c)));
      out += '<rect x="' + (cx - bodyW / 2).toFixed(1) + '" y="' + yTop.toFixed(1) + '" width="' +
        bodyW.toFixed(1) + '" height="' + hBody.toFixed(1) + '" fill="' + colour + '"/>';
    });

    // indicator series, drawn point by point
    seriesList.forEach(function (s) {
      var colour = s.kind === "ema9" ? "#b07dff" : "#4d8dff";
      var pts = [];
      s.series.forEach(function (pt) {
        var v = (pt && typeof pt === "object") ? pt.v : pt;
        var at = (pt && typeof pt === "object") ? pt.at : null;
        var i = at ? indexOfTime(bars, at) : -1;
        if (i < 0 || typeof v !== "number") return;
        pts.push(px(i).toFixed(1) + "," + py(v).toFixed(1));
      });
      if (pts.length > 1) {
        out += '<polyline points="' + pts.join(" ") + '" fill="none" stroke="' + colour +
          '" stroke-width="1.3" stroke-linejoin="round" opacity="0.95"/>';
      }
    });

    // entry marker
    if (d.entry && typeof d.entry.px === "number") {
      var ie = indexOfTime(bars, d.entry.at);
      if (ie >= 0) {
        var ex_ = px(ie);
        out += '<line x1="' + ex_.toFixed(1) + '" x2="' + ex_.toFixed(1) + '" y1="' + top +
          '" y2="' + (top + priceH) + '" stroke="#e8ebf1" stroke-width="0.8" stroke-dasharray="2 3" opacity="0.6"/>';
        var label = "ENTRY " + fmtPrice(d.entry.px) +
          (d.entry.qty != null ? "  " + d.entry.qty + " sh" : "") +
          (d.entry.at ? "  " + d.entry.at : "");
        var lw = label.length * 6.1 + 16;
        out += '<rect x="' + (ex_ - lw / 2).toFixed(1) + '" y="' + (top + 2) + '" width="' +
          lw.toFixed(1) + '" height="18" rx="3" fill="#0b0d12" stroke="#3a445c"/>';
        out += '<text x="' + ex_.toFixed(1) + '" y="' + (top + 15) +
          '" class="axis" text-anchor="middle" fill="#e8ebf1">' + esc(label) + "</text>";
      }
    }

    // volume pane
    var volTop = top + priceH + gap;
    var vmax = 0;
    bars.forEach(function (b) { if (b.v > vmax) vmax = b.v; });
    var vline = (d.volume && typeof d.volume.baseline === "number" && d.volume.mult)
      ? d.volume.baseline * d.volume.mult : null;
    if (vline) vmax = Math.max(vmax, vline * 1.08);
    if (vmax <= 0) vmax = 1;
    out += '<line x1="' + left + '" x2="' + (W - right) + '" y1="' + volTop + '" y2="' + volTop +
      '" stroke="#1e232d"/>';
    bars.forEach(function (b, i) {
      var hgt = (b.v / vmax) * volH;
      var up = b.c >= b.o;
      out += '<rect x="' + (px(i) - bodyW / 2).toFixed(1) + '" y="' + (volTop + volH - hgt).toFixed(1) +
        '" width="' + bodyW.toFixed(1) + '" height="' + Math.max(0.6, hgt).toFixed(1) +
        '" fill="' + (up ? "#2ee06a" : "#ff5a5a") + '" opacity="0.55"/>';
    });
    var vcap = [];
    if (vline) {
      var vy = volTop + volH - (vline / vmax) * volH;
      out += '<line x1="' + left + '" x2="' + (W - right) + '" y1="' + vy.toFixed(1) + '" y2="' +
        vy.toFixed(1) + '" stroke="#f2b544" stroke-width="1" stroke-dasharray="5 4"/>';
      vcap.push(esc(d.volume.mult) + "x = " + fmtInt(vline));
    }
    if (d.volume && typeof d.volume.baseline === "number") {
      var by = volTop + volH - (d.volume.baseline / vmax) * volH;
      out += '<line x1="' + left + '" x2="' + (W - right) + '" y1="' + by.toFixed(1) + '" y2="' +
        by.toFixed(1) + '" stroke="#4a5468" stroke-width="1" stroke-dasharray="3 3"/>';
      vcap.push("20-session average " + fmtInt(d.volume.baseline));
    }
    if (vcap.length) {
      out += '<text x="' + (W - right) + '" y="' + (volTop + 10).toFixed(1) +
        '" class="axis" text-anchor="end" fill="#8b93a3">' + vcap.join("  ·  ") + "</text>";
    }

    // price axis
    for (var t = 0; t <= 4; t++) {
      var val = lo + ((hi - lo) * t) / 4;
      var yy = py(val);
      out += '<text x="' + (left - 7) + '" y="' + (yy + 3).toFixed(1) +
        '" class="axis" text-anchor="end">' + fmtPrice(val) + "</text>";
      out += '<line x1="' + left + '" x2="' + (W - right) + '" y1="' + yy.toFixed(1) + '" y2="' +
        yy.toFixed(1) + '" stroke="#141821"/>';
    }

    // time axis
    var step = Math.max(1, Math.floor(n / 9));
    bars.forEach(function (b, i) {
      if (i % step === 0 || i === n - 1) {
        out += '<text x="' + px(i).toFixed(1) + '" y="' + (H - 6) +
          '" class="axis" text-anchor="middle">' + esc(b.at) + "</text>";
      }
    });
    return out + "</svg>";
  }

  function noteSeries(series, kind, lines, list) {
    if (typeof series === "number") { lines.push({ v: series, k: kind }); return; }
    if (Array.isArray(series) && series.length) list.push({ series: series, kind: kind });
  }

  function indexOfTime(bars, at) {
    if (!at) return -1;
    for (var i = 0; i < bars.length; i++) if (bars[i].at === at) return i;
    return -1;
  }

  function fmtInt(v) {
    if (typeof v !== "number") return "--";
    return Math.round(v).toLocaleString("en-US");
  }

  /* ------------------------------------------------------------------ volume pane only */
  function volumePane(d) {
    var bars = d.bars || [];
    if (!bars.length) return "";
    var W = 640, H = 130, left = 8, right = 10, top = 8, bottom = 18;
    var n = bars.length, bw = (W - left - right) / n;
    var vmax = 0;
    bars.forEach(function (b) { if (b.v > vmax) vmax = b.v; });
    var line = (typeof d.baseline === "number" && d.mult) ? d.baseline * d.mult : null;
    if (line) vmax = Math.max(vmax, line * 1.08);
    if (vmax <= 0) vmax = 1;
    var out = '<svg class="chart" viewBox="0 0 ' + W + " " + H + '">';
    bars.forEach(function (b, i) {
      var hgt = (b.v / vmax) * (H - top - bottom);
      out += '<rect x="' + (left + i * bw + bw * 0.18).toFixed(1) + '" y="' +
        (H - bottom - hgt).toFixed(1) + '" width="' + (bw * 0.64).toFixed(1) + '" height="' +
        Math.max(0.6, hgt).toFixed(1) + '" fill="' + (b.c >= b.o ? "#2ee06a" : "#ff5a5a") +
        '" opacity="0.6"/>';
    });
    var caps = [];
    if (line) {
      var y = H - bottom - (line / vmax) * (H - top - bottom);
      out += '<line x1="' + left + '" x2="' + (W - right) + '" y1="' + y.toFixed(1) + '" y2="' +
        y.toFixed(1) + '" stroke="#f2b544" stroke-dasharray="5 4"/>';
      caps.push(esc(d.mult) + "x = " + fmtInt(line));
    }
    if (typeof d.baseline === "number") {
      var by = H - bottom - (d.baseline / vmax) * (H - top - bottom);
      out += '<line x1="' + left + '" x2="' + (W - right) + '" y1="' + by.toFixed(1) + '" y2="' +
        by.toFixed(1) + '" stroke="#4a5468" stroke-dasharray="3 3"/>';
      caps.push("average " + fmtInt(d.baseline));
    }
    if (caps.length) {
      out += '<text x="' + (W - right) + '" y="' + (top + 8) +
        '" class="axis" text-anchor="end" fill="#8b93a3">' + caps.join("  ·  ") + "</text>";
    }
    return out + "</svg>";
  }

  /* ------------------------------------------------------------------ latency bars */
  function latency(perMinute) {
    var rows = Object.keys(perMinute || {}).map(function (k) {
      return { minute: k, p95: perMinute[k].p95 };
    }).filter(function (r) { return typeof r.p95 === "number"; });
    if (!rows.length) return "";
    var max = Math.max.apply(null, rows.map(function (r) { return r.p95; }));
    var W = 620, H = 104, bw = (W - 20) / rows.length;
    var barW = Math.max(4, Math.min(22, bw * 0.62));
    var out = '<svg class="chart" viewBox="0 0 ' + W + " " + H + '">';
    rows.forEach(function (r, i) {
      var h = (r.p95 / max) * (H - 34);
      var cx = 10 + i * bw + bw / 2;
      out += '<rect x="' + (cx - barW / 2).toFixed(1) + '" y="' + (H - 22 - h).toFixed(1) +
        '" width="' + barW.toFixed(1) + '" height="' + Math.max(0.8, h).toFixed(1) +
        '" fill="#4d8dff" opacity="0.75"/>';
      if (rows.length <= 24) {
        out += '<text x="' + cx.toFixed(1) + '" y="' + (H - 8) +
          '" class="axis" text-anchor="middle">' + esc(r.minute) + "</text>";
      }
    });
    out += '<text x="10" y="12" class="axis">p95 per minute, max ' + Math.round(max) + " ms</text>";
    return out + "</svg>";
  }


  /* ------------------------------------------------------------------ overlay curves */
  /* Several subjects on one set of axes: the point is the divergence between them, so they share
   * a y-scale and a zero line. Each point is a published per-day figure; nothing is interpolated
   * between sessions that a source did not publish. */
  var PALS = ["#4d8dff", "#2ee06a", "#f2b544", "#b07dff", "#ff5a5a", "#35c9d0", "#ff8ad4", "#9dc0ff"];

  function overlay(d) {
    var series = (d.series || []).filter(function (s) { return s.points && s.points.length; });
    if (!series.length) return "";
    var unit = d.unit === "pct" ? "pct" : "dollars";
    var days = [], seen = {};
    series.forEach(function (s) {
      s.points.forEach(function (p) { if (!seen[p.day]) { seen[p.day] = 1; days.push(p.day); } });
    });
    days.sort();
    if (days.length < 2) return "";
    var idx = {};
    days.forEach(function (day, i) { idx[day] = i; });
    // A 1000-unit viewBox scaled onto a phone renders its labels at 4 px. The narrow box keeps the
    // type legible instead of shrinking the whole drawing.
    var narrow = typeof window !== "undefined" && window.innerWidth && window.innerWidth < 780;
    var W = narrow ? 420 : 1000, H = narrow ? 420 : 340;
    var left = narrow ? 46 : 58, right = narrow ? 10 : 16, top = 16, bottom = narrow ? 26 : 30;
    var plotW = W - left - right, plotH = H - top - bottom;
    function val(p) { return unit === "pct" ? p.pct : p.cum; }
    var vals = [];
    series.forEach(function (s) {
      s.points.forEach(function (p) { var v = val(p); if (typeof v === "number") vals.push(v); });
    });
    if (!vals.length) return "";
    var ex = extent(vals);
    var lo = Math.min(0, ex[0]), hi = Math.max(0, ex[1]);
    if (lo === hi) { lo -= 1; hi += 1; }
    var padV = (hi - lo) * 0.07;
    // Pad away from the data, never across zero: an all-positive curve does not get a negative
    // axis floor, which would suggest it went under water when it did not.
    lo = ex[0] >= 0 ? 0 : lo - padV;
    hi = ex[1] <= 0 ? 0 : hi + padV;
    function px(i) { return left + (i * plotW) / (days.length - 1); }
    function py(v) { return top + plotH - ((v - lo) / (hi - lo)) * plotH; }

    var out = '<svg class="chart" viewBox="0 0 ' + W + " " + H + '" preserveAspectRatio="xMidYMid meet">';

    // y grid
    for (var t = 0; t <= 4; t++) {
      var v = lo + ((hi - lo) * t) / 4;
      var y = py(v);
      out += '<line x1="' + left + '" x2="' + (W - right) + '" y1="' + y.toFixed(1) + '" y2="' +
        y.toFixed(1) + '" stroke="#141821"/>';
      out += '<text x="' + (left - 7) + '" y="' + (y + 3).toFixed(1) + '" class="axis" ' +
        'text-anchor="end">' + (unit === "pct" ? v.toFixed(1) + "%" : fmtMoney(v)) + "</text>";
    }

    // the zero line: where a book is level with its own starting capital
    if (lo < 0 && hi > 0) {
      out += '<line x1="' + left + '" x2="' + (W - right) + '" y1="' + py(0).toFixed(1) + '" y2="' +
        py(0).toFixed(1) + '" stroke="#4a5468" stroke-width="1" stroke-dasharray="4 4"/>';
    }

    // the focused subject's worst drawdown, shaded between its peak and its trough
    var dd = d.dd || {};
    if (dd && dd.peak && dd.trough && idx[dd.peak] !== undefined && idx[dd.trough] !== undefined) {
      var x0 = px(idx[dd.peak]), x1 = px(idx[dd.trough]);
      if (x1 > x0) {
        out += '<rect x="' + x0.toFixed(1) + '" y="' + top + '" width="' + (x1 - x0).toFixed(1) +
          '" height="' + plotH + '" fill="#ff5a5a" opacity="0.09"/>';
        out += '<line x1="' + x0.toFixed(1) + '" x2="' + x0.toFixed(1) + '" y1="' + top + '" y2="' +
          (top + plotH) + '" stroke="#ff5a5a" stroke-width="0.8" stroke-dasharray="3 3" opacity="0.55"/>';
        out += '<line x1="' + x1.toFixed(1) + '" x2="' + x1.toFixed(1) + '" y1="' + top + '" y2="' +
          (top + plotH) + '" stroke="#ff5a5a" stroke-width="0.8" stroke-dasharray="3 3" opacity="0.55"/>';
        if (typeof dd.worst === "number") {
          var cap = "worst drawdown " + fmtMoney(dd.worst) +
            (typeof dd.pct === "number" ? "  " + dd.pct.toFixed(2) + "%" : "");
          var cx = Math.min(W - right - 4, Math.max(left + 4, (x0 + x1) / 2));
          out += '<text x="' + cx.toFixed(1) + '" y="' + (top + 11) + '" class="axis" ' +
            'text-anchor="middle" fill="#ff9b9b">' + esc(cap) + "</text>";
        }
      }
    }

    // lines: every subject but the focus first, the focus on top
    var ordered = series.slice().sort(function (a, b) {
      return (a.id === d.focus ? 1 : 0) - (b.id === d.focus ? 1 : 0);
    });
    ordered.forEach(function (s) {
      var i = series.indexOf(s);
      var colour = s.color || PALS[i % PALS.length];
      var focus = s.id === d.focus;
      var pts = [];
      s.points.forEach(function (p) {
        var v = val(p);
        if (typeof v !== "number" || idx[p.day] === undefined) return;
        pts.push(px(idx[p.day]).toFixed(1) + "," + py(v).toFixed(1));
      });
      if (pts.length > 1) {
        out += '<polyline points="' + pts.join(" ") + '" fill="none" stroke="' + colour +
          '" stroke-width="' + (focus ? 2 : 1.3) + '" stroke-linejoin="round" ' +
          'opacity="' + (focus ? 1 : 0.8) + '"/>';
      }
    });

    // x labels
    var step = Math.max(1, Math.floor(days.length / (narrow ? 4 : 8)));
    days.forEach(function (day, i) {
      if (i % step === 0 || i === days.length - 1) {
        out += '<text x="' + px(i).toFixed(1) + '" y="' + (H - 8) + '" class="axis" ' +
          'text-anchor="middle">' + esc(day.slice(2)) + "</text>";
      }
    });
    return out + "</svg>";
  }

  function fmtMoney(v) {
    if (typeof v !== "number") return "--";
    var a = Math.abs(v), s;
    if (a >= 1000000) s = (a / 1000000).toFixed(1) + "M";
    else if (a >= 1000) s = (a / 1000).toFixed(a >= 10000 ? 0 : 1) + "k";
    else s = a.toFixed(0);
    return (v < 0 ? "-$" : "$") + s;
  }

  window.Charts = { spark: spark, ladder: ladder, candles: candles, volumePane: volumePane,
                    latency: latency, overlay: overlay, esc: esc, fmtInt: fmtInt };
})();
