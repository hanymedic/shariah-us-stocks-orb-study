/* perf-view.js - the performance page, built as one surface rather than a grid of cards.
 *
 * The subject is the experiment: eight books leaving one point on one day and diverging. The
 * curves are the page; the ledger under them is annotation; the scrubber recomputes the whole page
 * at any date in the range, so "which book is best" visibly depends on when you ask.
 *
 * Rules kept from the rest of the portal: no number without a source, no line without data, an
 * empty range says so in words, a book with no row on a day is counted rather than zeroed, and a
 * synthetic run is marked. Everything below is a sum of the published per-day figures.
 */
(function () {
  "use strict";

  var MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace";

  /* One ramp, two tones: a book is identified by weight and dash as much as by hue, so the page
     survives a printer and a colour-blind reader. */
  var RAMP_LIGHT = {
    V0: { c: "#9aa3af", w: 1.1, d: "" }, V1: { c: "#1d4ed8", w: 1.5, d: "" },
    V2: { c: "#2563eb", w: 1.5, d: "7 4" }, V3: { c: "#3b82f6", w: 2.3, d: "" },
    V4: { c: "#60a5fa", w: 1.6, d: "2 3" }, V5: { c: "#1e3a8a", w: 1.5, d: "11 5" },
    V6a: { c: "#0f172a", w: 1.1, d: "" }, V6b: { c: "#64748b", w: 1.7, d: "4 4" },
    ALL: { c: "#111827", w: 1.8, d: "" }, ACCOUNT: { c: "#111827", w: 1.8, d: "" },
    A: { c: "#111827", w: 1.8, d: "" }, B: { c: "#b45309", w: 1.5, d: "6 3" }
  };
  var RAMP_DARK = {
    V0: { c: "#7b8494", w: 1.1, d: "" }, V1: { c: "#7aa2ff", w: 1.5, d: "" },
    V2: { c: "#9db8ff", w: 1.5, d: "7 4" }, V3: { c: "#c9d8ff", w: 2.3, d: "" },
    V4: { c: "#4d7fd6", w: 1.6, d: "2 3" }, V5: { c: "#e8eefc", w: 1.5, d: "11 5" },
    V6a: { c: "#aab3c2", w: 1.1, d: "" }, V6b: { c: "#5c6b82", w: 1.7, d: "4 4" },
    ALL: { c: "#eef1f6", w: 1.8, d: "" }, ACCOUNT: { c: "#eef1f6", w: 1.8, d: "" },
    A: { c: "#eef1f6", w: 1.8, d: "" }, B: { c: "#f5b942", w: 1.5, d: "6 3" }
  };

  var S = { data: null, k: 0, hover: null, opts: null, days: [], asked: null, req: 0,
            timer: null };

  function ramp(id) {
    var dark = document.documentElement.getAttribute("data-theme") === "dark";
    var table = dark ? RAMP_DARK : RAMP_LIGHT;
    return table[id] || { c: dark ? "#cbd5e1" : "#334155", w: 1.3, d: "" };
  }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c];
    });
  }
  function num(v) { return typeof v === "number" && isFinite(v); }
  function money(v, dp) {
    if (!num(v)) return null;
    var neg = v < 0, a = Math.abs(v);
    var s = a.toLocaleString("en-US", { minimumFractionDigits: dp == null ? 0 : dp,
      maximumFractionDigits: dp == null ? 0 : dp });
    return (neg ? "−$" : "$") + s;
  }
  function moneySigned(v, dp) {
    if (!num(v)) return null;
    if (v === 0) return money(0, dp);
    return (v < 0 ? "−$" : "+$") + Math.abs(v).toLocaleString("en-US",
      { minimumFractionDigits: dp == null ? 0 : dp, maximumFractionDigits: dp == null ? 0 : dp });
  }
  function pct(v, dp) {
    if (!num(v)) return null;
    return (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(dp == null ? 2 : dp) + "%";
  }
  function signed(v, dp) {
    if (!num(v)) return null;
    return (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(dp == null ? 2 : dp);
  }
  function cls(v) { return !num(v) ? "na" : v > 0 ? "up" : v < 0 ? "dn" : ""; }
  function miss(what) { return '<span class="na-mark" title="' + esc(what || "") + '">—</span>'; }

  /* ------------------------------------------------------------------ the figures
   * There is no arithmetic here. The total, the band, the t-statistic, the drawdown and the rank
   * are computed by the server over the range it was asked for, including the prefix a scrub lands
   * on ("upto"); this file draws what it is given. A second copy of that arithmetic in the browser
   * would be a copy nothing tests, and a copy is how a page and its report start to disagree.
   */
  function asofRows(p) {
    var a = (p && p.asof) || {};
    return (a.rows || []).slice();
  }

  /* ------------------------------------------------------------------ the hero chart */
  function hero(d, k) {
    var series = d.series || [], days = d.days || [];
    if (!series.length || days.length < 2) return "";
    var narrow = window.innerWidth < 760;
    var W = narrow ? 400 : 1180, H = narrow ? 340 : 520;
    var left = narrow ? 34 : 46, right = narrow ? 8 : 10, top = 14, bottom = narrow ? 22 : 26;
    var plotW = W - left - right, plotH = H - top - bottom;
    var lo = 0, hi = 0, i, j;
    for (i = 0; i < series.length; i++) {
      for (j = 0; j <= k; j++) {
        var v = series[i].cum[j];
        if (!num(v) || !series[i].start_equity) continue;
        var p = v / series[i].start_equity * 100;
        if (p < lo) lo = p;
        if (p > hi) hi = p;
      }
    }
    if (hi - lo < 1) { hi += 0.5; lo -= 0.5; }
    var pad = (hi - lo) * 0.1;
    lo = Math.min(0, lo - pad); hi = Math.max(0, hi + pad);
    var px = function (idx) { return left + (idx * plotW) / (days.length - 1); };
    var py = function (v) { return top + plotH - ((v - lo) / (hi - lo)) * plotH; };
    var out = '<svg class="hero-svg" viewBox="0 0 ' + W + " " + H +
      '" preserveAspectRatio="none" role="img" aria-label="cumulative return per book">';
    for (var t = 0; t <= 4; t++) {
      var gv = lo + ((hi - lo) * t) / 4, gy = py(gv);
      out += '<line class="grid" x1="' + left + '" x2="' + (W - right) + '" y1="' + gy.toFixed(1) +
        '" y2="' + gy.toFixed(1) + '"/>';
      out += '<text class="ax" x="' + (left - 6) + '" y="' + (gy + 3).toFixed(1) +
        '" text-anchor="end">' + gv.toFixed(1) + "%</text>";
    }
    out += '<line class="zero" x1="' + left + '" x2="' + (W - right) + '" y1="' + py(0).toFixed(1) +
      '" y2="' + py(0).toFixed(1) + '"/>';
    /* A withheld session gets its x-space and breaks the line. Connecting the sessions on either
       side of it would draw a figure for days the page refused to draw. */
    var held = {};
    (d.withheld || []).forEach(function (day) { held[day] = 1; });
    var broken = function (a, b) {
      for (var z = a + 1; z < b; z++) { if (held[days[z]]) return true; }
      return false;
    };
    // the withheld band, named, so the empty stretch has a reason on the chart itself
    var band = [];
    days.forEach(function (day, i) { if (held[day]) band.push(i); });
    if (band.length) {
      var bx = px(band[0]), bw = px(band[band.length - 1]) - bx;
      out += '<rect class="held-band" x="' + bx.toFixed(1) + '" y="' + top + '" width="' +
        Math.max(1, bw).toFixed(1) + '" height="' + plotH + '" fill="none" ' +
        'stroke-dasharray="2 4" stroke-width="1" opacity="0.5"/>';
      out += '<text class="ax held-band-t" x="' + (bx + bw / 2).toFixed(1) + '" y="' +
        (top + 14) + '" text-anchor="middle">holdout withheld · ' + band.length +
        (band.length === 1 ? " session" : " sessions") + "</text>";
    }
    series.forEach(function (s) {
      if (!s.start_equity) return;
      var segs = [], cur = null, lastQ = -1;
      for (var q = 0; q < days.length; q++) {
        if (!num(s.cum[q])) continue;
        if (cur && broken(lastQ, q)) { segs.push(cur); cur = null; }
        if (!cur) cur = { past: [], future: [] };
        var pt = px(q).toFixed(1) + "," + py(s.cum[q] / s.start_equity * 100).toFixed(1);
        if (q <= k) cur.past.push(pt); else cur.future.push(pt);
        lastQ = q;
      }
      if (cur) segs.push(cur);
      var style = ramp(s.id);
      segs.forEach(function (seg) {
        if (seg.future.length > 1) {
          out += '<polyline points="' + (seg.past.length ? seg.past[seg.past.length - 1] + " " : "") +
            seg.future.join(" ") + '" fill="none" stroke="' + style.c + '" stroke-width="' +
            style.w + '" stroke-dasharray="' + (style.d || "none") + '" opacity="0.16"/>';
        }
        if (seg.past.length > 1) {
          out += '<polyline points="' + seg.past.join(" ") + '" fill="none" stroke="' + style.c +
            '" stroke-width="' + style.w + '" stroke-dasharray="' + (style.d || "none") +
            '" stroke-linejoin="round"/>';
        }
      });
    });
    // the scrub position
    var sx = px(k);
    out += '<line class="scrub-line" x1="' + sx.toFixed(1) + '" x2="' + sx.toFixed(1) + '" y1="' +
      top + '" y2="' + (top + plotH) + '"/>';
    out += '<line class="hover-line" x1="0" x2="0" y1="' + top + '" y2="' + (top + plotH) + '"/>';
    var step = Math.max(1, Math.floor(days.length / (narrow ? 3 : 8)));
    for (var d2 = step; d2 < days.length; d2 += step) {
      if (held[days[d2]]) continue;      // no date label over a withheld session
      out += '<text class="ax" x="' + px(d2).toFixed(1) + '" y="' + (H - 8) +
        '" text-anchor="middle">' + esc(days[d2].slice(2)) + "</text>";
    }
    out += "</svg>";
    S.geom = { W: W, H: H, left: left, right: right, top: top, plotW: plotW, plotH: plotH,
               lo: lo, hi: hi };
    return out;
  }

  /* ------------------------------------------------------------------ the lede */
  /* The first sentence on the page, so it may never contain a placeholder. A book can have a total
     and no percentage (a live source with no published starting capital), and then the sentence has
     no parenthetical at all rather than "(null)" or "()". */
  function lede(rows, day) {
    var lead = rows && rows[0];
    if (!lead || !num(lead.pnl)) return "No figure to report at this date.";
    var out = "At " + esc(day) + ", " + esc(lead.label) + " leads at " + moneySigned(lead.pnl);
    var share = num(lead.pct) ? pct(lead.pct) : null;
    if (share) out += " (" + share + ")";
    if (lead.tied) {
      var tied = rows.filter(function (x) { return x.rank === lead.rank; }).length - 1;
      out += ", inside the 95% band of " + tied + (tied === 1 ? " other" : " others");
    }
    return out + ".";
  }

  /* An opened holdout is not a refusal: the seal permits looking once it has been opened. But a
     spent number must never read as an unspent one, so it is stated at the weight of a refusal. */
  /* One stamp for every date the header and the notices print, so two rows cannot disagree about
     the shape of the same instant: "2026-12-12 03:00", never a bare ISO string with a Z on it. */
  function stamp(v) {
    if (!v) return "";
    return String(v).replace("T", " ").replace(/\.\d+/, "").replace(/Z$/, "").slice(0, 16);
  }

  function openedNotice(ho, isLive) {
    if (!ho || !ho.unsealed) return "";
    var recs = ho.unseals || [];
    var first = recs[0] || {};
    // The opening date is the unseal record's own date. `sealed_at` is when the seal was written,
    // which is a different fact, and printing it under the word "opened" invents one.
    var when = stamp(first.at || "");
    var reasons = recs.map(function (r) { return r.reason ? String(r.reason) : ""; })
                      .filter(function (r) { return r; });
    var compared = !!ho.compared;
    var one = recs.length === 1;
    var body;
    if (compared && one && when) {
      body = "On " + esc(when) + " (rules frozen, looked once). The seal records one opening and " +
        "the rules this run used are the ones that were sealed, so this is the one out-of-sample " +
        "measurement this holdout can give. Any setting changed after that date makes every " +
        "figure from the boundary a backtest.";
    } else {
      var count = recs.length
        ? recs.length + " unseal record" + (recs.length === 1 ? "" : "s")
        : "no record of the opening";
      body = "The seal records the holdout as opened (" + count +
        (when ? ", the first on " + esc(when) : "") +
        (reasons.length ? ", reason" + (reasons.length === 1 ? " " : "s ") +
          reasons.map(function (r) { return '"' + esc(r) + '"'; }).join(" and ") : "") +
        "). This page cannot tell from here whether the rules the run used are the ones that " +
        "were sealed.";
      if (compared && one) {
        body += " The two hashes it holds agree, but the opening carries no date to say when.";
      }
    }
    if (isLive) {
      body += " This is the live forward test, not the measurement: the measurement is the " +
        "replay's, and this book's day is not it.";
    }
    return '<div class="void opened" id="holdout-opened">' +
      '<p class="void-t">The holdout was opened</p>' +
      "<p>" + body + "</p>" +
      '<p class="void-p">The page draws it because the seal permits one look, and it does not ' +
      "decide for you which of the two this number is.</p></div>";
  }

  /* ------------------------------------------------------------------ the ledger */
  var ROW = 40;

  function ledger(rows, days, k) {
    var html = '<div class="ledger" style="height:' + (rows.length * ROW) + 'px">';
    // bracket the tied groups so the eye sees which rows are one result
    var i = 0;
    while (i < rows.length) {
      var r = rows[i];
      if (!r.tied) { i++; continue; }
      var j = i;
      while (j < rows.length && rows[j].rank === r.rank) j++;
      html += '<div class="bracket" style="top:' + (i * ROW + 6) + "px;height:" +
        ((j - i) * ROW - 12) + 'px"></div>';
      i = j;
    }
    rows.forEach(function (r, idx) {
      var style = ramp(r.id);
      html += '<div class="lrow' + (r.id === S.subject ? " sel" : "") + '" data-id="' + esc(r.id) +
        '">' +
        '<span class="lrank">' + (r.rank == null ? "·" : r.rank) + "</span>" +
        '<span class="lname"><i class="sw" style="' + (style.d
          ? "background:repeating-linear-gradient(90deg," + style.c + " 0 4px,transparent 4px 7px)"
          : "background:" + style.c) + ";height:" + Math.max(2, style.w + 0.4) + 'px"></i>' +
        esc(r.label) + "</span>" +
        '<span class="lnum l-total ' + cls(r.pnl) + '">' + (num(r.pnl) ? moneySigned(r.pnl) : miss("no figure")) + "</span>" +
        '<span class="lnum l-pct ' + cls(r.pct) + '">' + (num(r.pct) ? pct(r.pct) : miss("no starting capital")) + "</span>" +
        '<span class="lnum band">' + (num(r.band) ? "±" + money(r.band) : miss("one session")) + "</span>" +
        '<span class="lnum">' + (num(r.t) ? r.t.toFixed(2) : miss("one session")) + "</span>" +
        '<span class="lnum">' + (num(r.trades) ? r.trades : miss("trades")) + "</span>" +
        '<span class="lnum">' + (num(r.winPct) ? r.winPct.toFixed(1) + "%" : miss("wins")) + "</span>" +
        '<span class="lnum">' + (num(r.r) ? signed(r.r, 2) : miss("R")) + "</span>" +
        '<span class="lnum">' + (num(r.riskMean) ? money(r.riskMean) : miss("risk")) + "</span>" +
        '<span class="lnum ' + cls(r.dd) + '">' + (num(r.dd) ? money(r.dd) : miss("pnl")) + "</span>" +
        '<span class="lnum sess">' + r.sessions + "/" + r.of + "</span></div>";
    });
    html += "</div>";
    return html;
  }

  function ledgerHead() {
    return '<div class="lhead">' +
      '<span class="lrank">#</span><span class="lname">book</span>' +
      '<span class="lnum">total</span><span class="lnum">%</span><span class="lnum band">±95%</span>' +
      '<span class="lnum">t</span><span class="lnum">trades</span><span class="lnum">win%</span>' +
      '<span class="lnum">R</span><span class="lnum">mean risk</span><span class="lnum">worst DD</span>' +
      '<span class="lnum sess">sessions</span></div>';
  }

  /* ------------------------------------------------------------------ screen */
  function screen(p, opts) {
    S.data = p;
    S.renderWidget = opts.renderWidget;
    S.opts = opts;
    var r = p.range || {}, src = p.source || {}, days = (p.screens.performance || [])
      .filter(function (w) { return w.id === "perf.chart"; })[0];
    var chart = days ? days.data : null;
    var dayList = (chart && chart.days) || [];
    if (!S.k || S.k > dayList.length - 1) S.k = dayList.length - 1;
    // The date the server summed to is the date the page shows. A link can carry the position, so
    // a view "as of" a date is shareable, and the payload's own asof settles it when both exist.
    var aq = (p.asof && p.asof.day) || (opts.query || {}).asof;
    if (aq) { var ai = dayList.indexOf(aq); if (ai >= 0) S.k = ai; }
    S.subject = p.selected;
    S.days = dayList;

    var out = '<div class="perf">';
    var ho = src.holdout || null;
    out += '<div class="perf-hd"><h1>Eight books, one starting line</h1>' +
      '<div class="perf-sub">' + esc(src.label || "") +
      (src.synthetic ? ' · <span class="flag">synthetic — not a result</span>' : "") +
      (ho && ho.start
        ? (ho.end
            ? " · holdout " + esc(ho.start) + " → " + esc(ho.end)
            : " · holdout from " + esc(ho.start) + " · open-ended") +
          (ho.rules_final
            ? (ho.unsealed
                ? ' · <span class="flag">holdout opened — ' +
                  (ho.compared && (ho.unseals || []).length === 1
                    ? "measured once" : "not verified") + '</span>'
                : ' · <span class="flag">rules final, holdout shown</span>')
            : (!ho.enforced
                ? ' · <span class="flag">holdout not enforced on a synthetic run</span>'
                : (ho.end
                    ? ' · <span class="flag">window withheld</span>'
                    : " · sealed off at " + esc(ho.last_allowed || "the boundary")))) +
          (ho.sealed_at ? " · seal " + esc(stamp(ho.sealed_at)) : " · seal undated") +
          (src.seal_file === false ? " · no " + esc(src.seal_name || "HOLDOUT-SEAL.json") : "")
        : (!src.seal_found && src.id === "live"
            ? ' · <span class="flag">no seal found — not holdout-protected</span>' : "")) +
      "</div></div>";
    // the range is the caller's: both ends selectable, and the count is the server's
    if (opts.rangeBar) out += opts.rangeBar;
    /* A withheld window is not the same thing as an unbounded seal. Say which one is being read,
       and say what happens on each side of it: before is development, after is the forward test. */
    if (ho && ho.start && !ho.rules_final && ho.enforced) {
      var held = ho.withheld ? (": " + ho.withheld + (ho.withheld === 1 ? " session" : " sessions") +
                                " inside it " + (ho.withheld === 1 ? "is" : "are") + " not drawn") : "";
      out += '<p class="note holdout-win" id="holdout-window">' +
        (ho.end
          ? "The holdout window " + esc(ho.start) + " to " + esc(ho.end) + " is withheld" + held +
            ", so the curve steps over it. Sessions before the window are development and draw. " +
            "Sessions after it are the live forward test, not the holdout, and they draw too."
          : "The holdout is open-ended from " + esc(ho.start) + ": the seal records no end, so " +
            "every session on or after it is withheld" + held + " while the seal does not say " +
            "the rules are final. This is the case the existing sealed runs carry.") +
        "</p>";
    }
    out += openedNotice(ho, src.id === "live");
    /* A page with no seal must not look like a page with one. The live source draws today, and
       today can be inside a holdout window; it stays open rather than going dark on a missing
       directory, and it says so here, in the same place the seal line would be. */
    if (!src.seal_found && src.id === "live") {
      out += '<p class="note seal-warn" id="seal-note">This page found no replay index to read a ' +
        "holdout seal from" + (src.seal_path ? " (looked in <code>" + esc(src.seal_path) +
        "</code>)" : "") + ", so it draws live sessions wherever they fall, including inside a " +
        "holdout. Point <code>--replay-dir</code> at the replay's output and the guard works: " +
        "while the seal says the rules are not final, the range stops at the boundary.</p>";
    }

    /* The holdout, when the server says the page may not draw. It says what was asked, where the
       boundary is and what to do, because a blank screen teaches nobody anything. */
    if (p.refused) {
      out += '<div class="void refused"><p class="void-t">Not drawn: the holdout</p>' +
        "<p>" + esc(p.refused.why || "") + "</p>" +
        (p.refused.last_allowed
          ? '<p class="void-p">' +
            (p.refused.window_end
              ? "The last session before the window this page will draw is " +
                esc(p.refused.last_allowed) + ". Sessions after " + esc(p.refused.window_end) +
                " draw: they are the forward test, not the holdout."
              : "The last session this page will draw is " + esc(p.refused.last_allowed) + ".") +
            "</p>" : "") +
        '<p class="void-p">docs/replay-index.md carries the fields: <code>holdout.start</code>, ' +
        "<code>holdout.end</code> (absent means open-ended) and <code>holdout.rules_final</code>." +
        "</p></div></div>";
      return out;
    }

    if (!src.present) {
      out += '<div class="void"><p class="void-t">Nothing to plot yet</p>' +
        "<p>" + esc(src.error || "no source") + "</p><p class=\"void-p\">" + esc(src.path || "") + "</p>" +
        "<p>The replay writes <code>index.json</code> beside its report (schema paperdesk.replay-index/1). " +
        "The page reads that file and nothing else from the replay.</p></div></div>";
      return out;
    }
    if (!chart || !dayList.length) {
      out += '<div class="void"><p class="void-t">No session in this range</p>' +
        "<p>Nothing is drawn rather than empty axes: a chart with no sessions would still read as one.</p>" +
        "</div></div>";
      return out;
    }

    var rows = asofRows(p);

    out += '<div class="scrub">' +
      '<div class="scrub-read"><span class="scrub-label">as of</span>' +
      '<span class="scrub-date" id="scrub-date">' + esc(dayList[S.k]) + "</span>" +
      '<span class="scrub-note">' + (S.k + 1) + " of " + dayList.length + " sessions</span></div>" +
      '<input id="scrub" type="range" min="0" max="' + (dayList.length - 1) + '" value="' + S.k +
      '" aria-label="scrub through the sessions">' +
      '<div class="scrub-ends"><span>' + esc(dayList[0]) + "</span><span>" +
      esc(dayList[dayList.length - 1]) + "</span></div></div>";

    out += '<div class="hero" id="hero">' + hero(chart, S.k) + '<div class="hero-tip" id="hero-tip"></div></div>';

    out += '<p class="lede" id="lede">' + lede(rows, dayList[S.k]) + "</p>";

    out += '<div class="ledger-wrap" id="ledger">' + ledgerHead() + ledger(rows, dayList, S.k) + "</div>";
    out += '<p class="note" id="ledger-note">The band is the 95% interval on the total, from the spread of the daily ' +
      "figures. Rows sharing a rank are bracketed because the difference between them is inside the " +
      "noise. The scrubber shows the same eight books at any earlier session.</p>";

    // the rest, in the same flat language
    var by = {};
    (p.screens.performance || []).forEach(function (w) { by[w.id] = w; });
    function block(id, title) {
      if (!by[id]) return "";
      return '<section class="block"><h2>' + esc(title) + "</h2>" +
        (opts.renderWidget ? opts.renderWidget(by[id]) : "") + "</section>";
    }
    out += '<div class="blocks">' + block("perf.days", "Session by session") +
      block("perf.subject", "The selected book") + block("perf.hist", "Shape of the edge, in R") +
      block("perf.gap", "Real account against V0") + block("perf.nearmiss", "Why we did not trade") +
      block("perf.quality", "The data behind each session") + "</div>";
    out += "</div>";
    return out;
  }

  /* ------------------------------------------------------------------ interaction */
  function drawRows(rows, k) {
    var days = S.days;
    var lw = document.getElementById("ledger");
    if (lw) {
      var before = {};
      [].forEach.call(lw.querySelectorAll(".lrow"), function (el) {
        before[el.getAttribute("data-id")] = el.getBoundingClientRect().top;
      });
      lw.innerHTML = ledgerHead() + ledger(rows, days, k);
      [].forEach.call(lw.querySelectorAll(".lrow"), function (el) {
        var old = before[el.getAttribute("data-id")];
        if (old == null) return;
        var now = el.getBoundingClientRect().top;
        var dy = old - now;
        if (!dy) return;
        el.style.transition = "none";
        el.style.transform = "translateY(" + dy + "px)";
        requestAnimationFrame(function () {
          el.style.transition = "transform 360ms cubic-bezier(.2,.7,.2,1)";
          el.style.transform = "";
        });
      });
    }
    var el = document.getElementById("lede");
    if (el) el.innerHTML = lede(rows, days[k]);
  }

  function setPending(on, message) {
    var lw = document.getElementById("ledger");
    if (lw) lw.className = "ledger-wrap" + (on ? " pending" : "");
    var note = document.getElementById("ledger-note");
    if (!note) return;
    if (message) { note.className = "note warn"; note.textContent = message; return; }
    note.className = "note";
    note.textContent = "The band is the 95% interval on the total, from the spread of the daily " +
      "figures. Rows sharing a rank are bracketed because the difference between them is inside " +
      "the noise. The scrubber shows the same eight books at any earlier session.";
  }

  /* The scrub asks the server for the sums up to the date it lands on. One implementation of the
     total, the band, the t-statistic and the rank, on the side that also reads the files; the
     browser draws. It costs a round trip per scrub, which is the price of one place to be wrong. */
  function requestStats(day) {
    var opts = S.opts || {};
    if (!opts.perfUrl) return;
    var url = opts.perfUrl(day);
    if (url === S.asked) return;
    S.asked = url;
    var token = ++S.req;
    setPending(true, "");
    fetch(url, { cache: "no-store" })
      .then(function (r) {
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      })
      .then(function (d) {
        if (token !== S.req) return;             // a later scrub already asked; this one is stale
        if (!d || d.error) throw new Error((d && d.error) || "no answer");
        var rows = asofRows(d);
        if (!rows.length) throw new Error("no figures");
        var at = S.days.indexOf(d.asof.day);
        if (at < 0) throw new Error("no such session");
        S.data = d;
        if (opts.setScrub) opts.setScrub(day);   // keeps the address bar, and the next poll, on this date
        setPending(false, "");
        drawRows(rows, at);                      // the ledger is labelled with the date it was summed to
      })
      .catch(function (e) {
        if (token !== S.req) return;
        setPending(false, "The figures at " + day + " could not be read (" + e.message +
          "). The table below is the last range the server sent: it is not a figure for this date.");
      });
  }

  function paint(k, immediate) {
    var p = S.data;
    var chart = (p.screens.performance || []).filter(function (w) { return w.id === "perf.chart"; })[0].data;
    var days = chart.days;
    S.k = Math.max(0, Math.min(days.length - 1, k));
    var heroEl = document.getElementById("hero");
    if (heroEl) {
      var tip = document.getElementById("hero-tip");
      heroEl.innerHTML = hero(chart, S.k) + '<div class="hero-tip" id="hero-tip"></div>';
      if (tip) tip.remove();
    }
    var sd = document.getElementById("scrub-date");
    if (sd) sd.textContent = days[S.k];
    var sn = document.querySelector(".scrub-note");
    if (sn) sn.textContent = (S.k + 1) + " of " + days.length + " sessions";
    mountHero();
    if (S.timer) clearTimeout(S.timer);
    S.timer = setTimeout(function () { requestStats(days[S.k]); }, immediate ? 0 : 140);
  }

  function mountHero() {
    var el = document.getElementById("hero");
    if (!el || !S.geom) return;
    var svg = el.querySelector("svg"), line = el.querySelector(".hover-line"),
        tip = el.querySelector(".hero-tip");
    if (!svg || !line) return;
    svg.addEventListener("mousemove", function (ev) {
      var p = S.data;
      var chart = (p.screens.performance || []).filter(function (w) { return w.id === "perf.chart"; })[0].data;
      var days = chart.days, g = S.geom;
      var rect = svg.getBoundingClientRect();
      var vx = (ev.clientX - rect.left) / rect.width * g.W;
      var i = Math.round((vx - g.left) / g.plotW * (days.length - 1));
      if (i < 0 || i > days.length - 1) return;
      var x = g.left + i * g.plotW / (days.length - 1);
      line.setAttribute("x1", x); line.setAttribute("x2", x);
      line.style.opacity = 0.5;
      var rows = [];
      (chart.series || []).forEach(function (s) {
        if (!num(s.cum[i]) || !s.start_equity) return;
        rows.push({ id: s.id, label: s.label, pct: s.cum[i] / s.start_equity * 100 });
      });
      rows.sort(function (a, b) { return b.pct - a.pct; });
      var html = '<div class="tip-d">' + esc(days[i]) + "</div>";
      rows.forEach(function (r) {
        html += '<div class="tip-r"><i style="border-color:' + ramp(r.id).c + '"></i>' +
          '<span>' + esc(r.label) + "</span><b>" + pct(r.pct) + "</b></div>";
      });
      tip.innerHTML = html;
      tip.style.display = "block";
      var leftPx = x / g.W * rect.width;
      var w = tip.offsetWidth || 180;
      tip.style.left = Math.max(4, Math.min(rect.width - w - 4, leftPx + 12)) + "px";
    });
    svg.addEventListener("mouseleave", function () {
      line.style.opacity = 0;
      if (tip) tip.style.display = "none";
    });
  }

  function mount() {
    var el = document.getElementById("scrub");
    if (el) {
      el.addEventListener("input", function () { paint(parseInt(el.value, 10), false); });
      el.addEventListener("change", function () { paint(parseInt(el.value, 10), true); });
    }
    var wrap = document.getElementById("ledger");
    if (wrap) {
      wrap.addEventListener("click", function (ev) {
        var row = ev.target.closest ? ev.target.closest(".lrow") : null;
        if (!row) return;
        var id = row.getAttribute("data-id");
        var q = {};
        Object.keys(S.query || {}).forEach(function (k) { q[k] = S.query[k]; });
        q.subject = id;
        if (S.go) S.go("performance", q);
      });
    }
    mountHero();
  }

  window.PerfView = {
    lede: lede,                       // exposed so a test can read the sentence without a browser
    openedNotice: openedNotice,
    screen: function (p, opts) { S.query = opts.query; S.go = opts.go; return screen(p, opts); },
    mount: mount,
    paint: paint
  };
})();
