/* app.js - the three screens, drawn from one snapshot the server builds out of the engine's files.
 *
 * Rules this file keeps:
 *   * no number without a time: every card carries its own timestamp, its own mode (minute-close
 *     or tick) and its own freshness, and every row that has a time of its own shows it.
 *   * no invented number: a field the payload does not carry is rendered as "missing", never 0.
 *   * no silent gap: a card whose data is absent says which payload field it needs.
 */
(function () {
  "use strict";

  /* The theme is a token set, chosen by him, remembered on this device, light by default. */
  var THEME = (function () {
    try { return localStorage.getItem("paperdesk.theme") === "dark" ? "dark" : "light"; }
    catch (e) { return "light"; }
  })();
  document.documentElement.setAttribute("data-theme", THEME);

  var S = { snap: null, error: null, route: "dashboard", timer: null, lastOk: null,
            query: {}, sort: { key: "pnl", dir: -1 }, dsort: { key: "day", dir: -1 } };
  var PERF = { data: null, error: null, key: "" };

  /* ------------------------------------------------------------------ formatting */
  function isNum(v) { return typeof v === "number" && isFinite(v); }
  function n(v, dp) {
    if (!isNum(v)) return null;
    return v.toLocaleString("en-US", { minimumFractionDigits: dp || 0, maximumFractionDigits: dp || 0 });
  }
  function money(v, dp) { var s = n(v, dp == null ? 2 : dp); return s === null ? null : "$" + s; }
  function pct(v, dp) {
    var s = n(v, dp == null ? 2 : dp);
    return s === null ? null : (v > 0 ? "+" : "") + s + "%";
  }
  function price(v) {
    if (!isNum(v)) return null;
    return v >= 1000 ? n(v, 1) : n(v, 2);
  }
  function signed(v, dp) {
    var s = n(v, dp == null ? 2 : dp);
    return s === null ? null : (v > 0 ? "+" : "") + s;
  }
  function cls(v) { return !isNum(v) ? "" : v > 0 ? "pos" : v < 0 ? "neg" : ""; }
  function esc(s) { return Charts.esc(s); }

  /* A gap names the thing that is absent, not just the fact of absence: "stop not published"
     says which number the engine did not send, where "missing" reads like an accident. */
  function fieldLabel(field) {
    if (!field) return "this figure";
    var last = String(field).split(".").pop();
    last = last.replace(/\[\]/g, "").replace(/_/g, " ");
    return last || "this figure";
  }
  function miss(field, label) {
    var t = field ? "payload field: " + field : "not in this payload";
    return '<span class="miss" title="' + esc(t) + '">' +
      esc(label || fieldLabel(field) + " not published") + "</span>";
  }
  function val(v, field, fmt) {
    if (v === null || v === undefined) return miss(field);
    var out = fmt ? fmt(v) : v;
    return out === null || out === undefined ? miss(field) : esc(out);
  }
  function numCell(v, dp, field, klass) {
    if (!isNum(v)) return miss(field);
    return '<span class="num ' + (klass || cls(v)) + '">' + n(v, dp == null ? 2 : dp) + "</span>";
  }
  function moneyCell(v, field, klass) {
    if (!isNum(v)) return miss(field);
    return '<span class="num ' + (klass || "") + '">' + money(v) + "</span>";
  }
  function ageText(sec) {
    if (!isNum(sec)) return null;
    var s = Math.abs(sec);
    if (s < 90) return Math.round(s) + " s";
    if (s < 5400) return Math.round(s / 60) + " min";
    if (s < 172800) return Math.round(s / 3600) + " h";
    return Math.round(s / 86400) + " d";
  }

  /* ------------------------------------------------------------------ card shell */
  function freshness(w) {
    var parts = [];
    if (w.mode === "range") {
      return '<span class="card-meta"><span class="mode range">date range</span>' +
        '<span class="fresh pinned" title="every figure on this card is summed over the sessions ' +
        'in the range above"><span class="dot"></span>the whole range</span></span>';
    }
    parts.push('<span class="mode ' + w.mode + '" title="' + esc(w.mode === "minute"
      ? "changes when a minute closes" : w.mode === "tick"
      ? "changes on every cycle" : "an event list; each row carries its own time") + '">' +
      esc(w.mode_label) + "</span>");
    if (w.mode === "event") {
      parts.push('<span class="fresh pinned" title="an event list: each row shows when it happened">' +
        '<span class="dot"></span>rows timed</span>');
      return '<span class="card-meta"><span title="' + esc("from " + w.asof_source) + '">' +
        (w.asof_label ? esc(w.asof_label) : "no card time") + "</span>" + parts.join("") + "</span>";
    }
    if (!w.asof_label) {
      parts.push('<span class="fresh unknown-time" title="no timestamp for this data"><span class="dot"></span>no timestamp</span>');
    } else {
      var age = ageText(w.age_sec);
      var label = w.pinned ? ("fixed" + (age ? " · " + age + " ago" : ""))
        : w.stale ? ("stale" + (age ? " · " + age : "")) : (age ? age : "now");
      var cls2 = w.pinned ? "pinned" : w.stale ? "stale" : "";
      var tip = w.pinned ? "a fact about the named minute, not about now; it is not meant to move"
        : w.stale ? "older than its mode allows" : "within its mode's window";
      parts.push('<span class="fresh ' + cls2 + '" title="' + esc(tip) +
        '"><span class="dot"></span>' + esc(label) + "</span>");
    }
    return '<span class="card-meta"><span title="' + esc("from " + w.asof_source) + '">' +
      (w.asof_label ? esc(w.asof_label) : "time unknown") + "</span>" + parts.join("") + "</span>";
  }

  function card(w, body, opts) {
    opts = opts || {};
    var sub = w.sub ? '<span class="card-sub">' + esc(w.sub) + "</span>" : "";
    var tip = (w.missing && w.missing.length)
      ? ' title="not in this payload: ' + esc(w.missing.map(function (m) { return m.field; }).join(", ")) + '"'
      : "";
    return '<section class="card" id="w-' + esc(w.id) + '">' +
      '<div class="card-h"><span class="card-t"' + tip + ">" + esc(w.title) + "</span>" + sub +
      freshness(w) + "</div>" + body + "</section>";
  }

  function missingBlock(w) {
    var items = (w.missing || []).map(function (m) {
      return "<li>" + esc(m.field) + (m.why ? " <span>- " + esc(m.why) + "</span>" : "") + "</li>";
    }).join("");
    var title = String(w.id || "").indexOf("perf.") === 0
      ? "Not in this source yet" : "Not published by the engine";
    return '<div class="missing-box"><div class="t">' + esc(title) + "</div>" +
      (w.note ? '<div class="why">' + esc(w.note) + "</div>" : "") +
      (items ? "<ul>" + items + "</ul>" : "") + "</div>";
  }

  function body(w, renderer) {
    if (w.shape === "missing") return missingBlock(w);
    var out;
    try {
      out = renderer(w);
    } catch (e) {
      return '<div class="err">This card failed to render: ' + esc(e.message) + "</div>";
    }
    /* A table wider than the card scrolls inside the card, never off the page. Wrapping here means
       every table on every screen is covered, including the ones whose renderer predates this. */
    if (out.indexOf("<table") === 0) out = '<div class="tablewrap">' + out + "</div>";
    // a partial card draws what it has; this says, in words, what it does not have and why
    var gaps = w.missing || [];
    if (gaps.length) {
      out += '<div class="gaps small">' + gaps.map(function (m) {
        return esc(m.field + (m.why ? " - " + m.why : " - not published"));
      }).join("<br>") + "</div>";
    }
    return out;
  }

  /* ------------------------------------------------------------------ widget renderers */
  var R = {};

  R.acct = function (w) {
    var d = w.data || {};
    var spark = (d.curve && d.curve.length > 1) ? Charts.spark(d.curve, { width: 300, height: 44}) : "";
    var body = '<div class="flex"><div class="big">' + (isNum(d.equity) ? money(d.equity) : miss("accounts.equity")) +
      "</div>" + (isNum(d.pct)
        ? '<span class="chip ' + (d.pct >= 0 ? "ok" : "bad") + '">' + pct(d.pct) + "</span>"
        : "") +
      '<div class="right small muted">' + esc(d.label || "") +
      (d.halted ? ' <span class="chip bad">halted</span>' : "") + "</div></div>";
    if (spark) body += spark;
    else if (d.curve && d.curve.length === 1) {
      body += '<div class="gaps">one point so far: the portal records this account\'s equity once a ' +
        'minute and draws the line from the second minute</div>';
    } else body += '<div class="gaps">no equity curve yet</div>';
    body += '<div class="statrow">' +
      '<div class="stat"><div class="lab">Cash</div><div class="val">' + (isNum(d.cash) ? money(d.cash) : miss("cash")) + "</div></div>" +
      '<div class="stat"><div class="lab">Realised, gross</div><div class="val">' + (isNum(d.realized_gross) ? money(d.realized_gross) : miss("realized")) + "</div></div>" +
      '<div class="stat"><div class="lab">Costs</div><div class="val">' + (isNum(d.costs_total) ? money(d.costs_total) : miss("costs.total")) + "</div></div>" +
      '<div class="stat"><div class="lab">Realised, net</div><div class="val ' + cls(d.realized_net) + '">' + (isNum(d.realized_net) ? money(d.realized_net) : miss("costs.net_realized")) + "</div></div>" +
      "</div>";
    var acct = String(w.id || "").split(".")[1] || "?";
    body += '<div class="subrow">' +
      "<span>deployed <b>" + (isNum(d.deployed_pct) ? n(d.deployed_pct, 1) + "%" : miss("accounts." + acct + ".deployed_pct", "deployed % not published")) + "</b></span>" +
      "<span>positions <b>" + (isNum(d.positions_open) ? d.positions_open : miss("accounts." + acct + ".positions", "open positions not published")) +
      (isNum(d.positions_max) ? " / " + d.positions_max : "") + "</b></span>" +
      "<span>executions <b>" + (isNum(d.exits) ? d.exits : miss("accounts." + acct + ".trades", "executions not published")) + "</b></span>" +
      "<span>unrealised <b>" + (isNum(d.unrealized) ? money(d.unrealized) : miss("accounts." + acct + ".positions[].unrealized_pl", "unrealised not published")) + "</b></span>" +
      (isNum(d.commission) ? "<span>commission <b>" + money(d.commission) + "</b></span>" : "") +
      (isNum(d.slippage) ? "<span>slippage <b>" + money(d.slippage) + "</b></span>" : "") +
      "</div>";
    return body;
  };

  R.positions = function (w) {
    var rows = (w.data && w.data.rows) || [];
    if (!rows.length) {
      return '<div class="flex"><span class="mid">0</span><span class="muted small">open positions</span></div>' +
        '<div class="gaps">' + esc(w.note || "flat") + "</div>";
    }
    var html = '<table><thead><tr><th>Symbol</th><th>Acct</th><th class="r">Qty</th><th class="r">Entry</th>' +
      '<th class="r">Mark</th><th class="r">Stop</th><th class="r">Target</th><th>Bracket against the mark</th>' +
      '<th class="r">Unrealised</th></tr></thead><tbody>';
    rows.forEach(function (p) {
      html += "<tr><td class=\"sym\">" + esc(p.symbol) + ' <span class="muted small">' +
        esc((p.side || "").toUpperCase()) + "</span></td>" +
        '<td class="muted">' + esc(p.account || "-") + "</td>" +
        '<td class="r num">' + val(p.qty, "positions[].qty", function (v) { return n(v, 0); }) + "</td>" +
        '<td class="r num">' + val(p.entry, "positions[].avg_entry_price", price) + "</td>" +
        '<td class="r num">' + val(p.mark, "positions[].current_price", price) + "</td>" +
        '<td class="r num neg">' + val(p.stop, "positions[].stop", price) + "</td>" +
        '<td class="r num pos">' + (!isNum(p.target) && p.runner
          ? miss("positions[].target", "runner, no target by design")
          : val(p.target, "positions[].target", price) +
            (isNum(p.target_qty) ? ' <span class="q">' + p.target_qty + " sh</span>" : "") +
            (isNum(p.runner_qty) ? ' <span class="q">' + p.runner_qty + " sh runner</span>" : "")) + "</td>" +
        '<td style="width:34%">' + Charts.ladder(p) + "</td>" +
        '<td class="r num ' + cls(p.unrealized) + '">' + val(p.unrealized, "positions[].unrealized_pl", money) + "</td></tr>";
    });
    html += "</tbody></table>";
    var d = w.data || {};
    if (d.levels_asof) {
      html += '<div class="why">Stop and target read from the broker\'s resting OCO legs at ' +
        esc(d.levels_asof) + ", not from the payload.</div>";
    }
    return html;
  };

  R.books = function (w) {
    var d = w.data || {};
    var rows = d.rows || [];
    var html = '<div class="model-tag">Model run · no orders are sent for these books · ' +
      'realised is what the model would have made, not money in either account</div>' +
      '<table><thead><tr><th>Book</th><th class="r">Entries</th><th class="r">Exits</th>' +
      '<th class="r">Realised</th></tr></thead><tbody>';
    rows.forEach(function (b) {
      html += '<tr><td class="sym">' + esc(b.book) + "</td>" +
        '<td class="r num">' + val(b.entries, "books[].entries", function (v) { return n(v, 0); }) + "</td>" +
        '<td class="r num">' + val(b.exits, "books[].exits", function (v) { return n(v, 0); }) + "</td>" +
        '<td class="r num ' + cls(b.realized) + '">' + val(b.realized, "books[].realized", moneySigned) + "</td></tr>";
    });
    // a book the payload has not published today has not traded: absent, not a zero
    (d.absent || []).forEach(function (name) {
      html += '<tr class="absent"><td class="sym">' + esc(name) + "</td>" +
        '<td class="r num na">—</td><td class="r num na">—</td>' +
        '<td class="r num na">no trades published</td></tr>';
    });
    // a book the engine publishes that the replay does not measure: drawn, never folded into the total
    (d.others || []).forEach(function (b) {
      html += '<tr class="other"><td class="sym">' + esc(b.book) + ' <span class="muted small">' +
        "not one of the eight</span></td>" +
        '<td class="r num">' + val(b.entries, "books[].entries", function (v) { return n(v, 0); }) + "</td>" +
        '<td class="r num">' + val(b.exits, "books[].exits", function (v) { return n(v, 0); }) + "</td>" +
        '<td class="r num ' + cls(b.realized) + '">' + val(b.realized, "books[].realized", moneySigned) + "</td></tr>";
    });
    if (d.total !== null && d.total !== undefined) {
      html += '<tr class="total"><td class="sym">' + "the eight measured books, total (simulated)" + "</td>" +
        '<td class="r num">' + "</td><td class=\"r num\">" + "</td>" +
        '<td class="r num ' + cls(d.total) + '">' + moneySigned(d.total) + "</td></tr>";
    }
    html += "</tbody></table>";
    if (d.settled) {
      html += '<div class="settle"><span class="k">Settled ' + esc(d.settled.day || "") +
        "</span><span class=\"v " + cls(d.settled.total) + "\">" + moneySigned(d.settled.total) +
        "</span><span class=\"small muted\">" + n(d.settled.books, 0) + " of " + n(d.settled.eight, 0) + " books published" +
        (d.settled.absent ? ", " + n(d.settled.absent, 0) + " with no trades" : "") +
        ", closed trades only" +
        (d.settled.close_text ? ", " + esc(d.settled.close_text) : "") +
        "</span></div>" +
        (d.settled.source ? '<div class="gaps small">' + esc(d.settled.source) + "</div>" : "");
    }
    if (w.note) html += '<div class="why">' + esc(w.note) + "</div>";
    if ((d.series || []).length > 1) {
      var vals = d.series.map(function (p) { return p.total; });
      var lastPoint = d.series[d.series.length - 1];
      html += '<div class="bookline">' +
        '<div class="bl-row"><span class="k">running total</span>' +
        '<span class="small muted">' + esc(d.series_from || "") + " to " + esc(lastPoint.t || "") +
        " ET · " + n(d.series.length, 0) + " points the portal recorded</span></div>" +
        Charts.spark(vals, { width: 412, height: 40, times: d.series.map(function (p) { return p.t; }) }) +
        '<div class="bl-row"><span class="small muted">' + esc(d.series_from || "") + " " +
        esc(moneySigned(vals[0])) + '</span><span class="small muted">' + esc(lastPoint.t || "") + " " +
        esc(moneySigned(lastPoint.total)) + "</span></div>" +
        "</div>";
    } else if (d.series_error) {
      html += '<div class="bookline"><div class="bl-row"><span class="k">running total</span>' +
        '<span class="small muted">not recorded</span></div>' +
        '<div class="why">The portal could not write its series file (' + esc(d.series_error) +
        "), so there is no line to draw. Set PORTAL_SERIES_DIR to a writable directory.</div></div>";
    }
    if (d.paired) {
      html += '<div class="hr"></div><div class="kv">' +
        '<span class="k">Paired ledger, B minus A</span><span class="v ' + cls(d.paired.b_minus_a) + '">' +
        val(d.paired.b_minus_a, "paired.b_minus_a", money) + "</span>" +
        '<span class="k">Pairs closed</span><span class="v">' + val(d.paired.closed, "paired.closed", function (v) { return n(v, 0); }) + "</span>" +
        "</div>";
    }
    return html;
  };

  R.funnel = function (w) {
    var d = w.data || {};
    var carried = d.carried || null;
    var carriedNote = "";
    if (carried) {
      carriedNote = carried.state === "never_published"
        ? '<div class="gaps small">' + esc(carried.note || "this session published no signals at all") + "</div>"
        : '<div class="gaps small"><b>the session\'s last published set</b>' +
          (carried.state ? " (" + esc(carried.state) + ")" : "") +
          ", as of " + esc(carried.label || carried.asof || "a time the engine did not record") +
          " &mdash; not this minute's list" +
          (carried.note ? "<br>" + esc(carried.note) : "") + "</div>";
    }
    var ladder = d.ladder || [];
    if (!ladder.length) {
      return carriedNote + '<div class="kv" style="grid-template-columns:1fr auto">' +
        '<span class="k">all seven at once</span><span class="v">' + val(d.all_seven, "funnel.all_seven", function (v) { return n(v, 0); }) + "</span>" +
        '<span class="k">minutes evaluated</span><span class="v">' + val(d.minutes, "funnel.minutes", function (v) { return n(v, 0); }) + "</span>" +
        "</div>";
    }
    var max = 1;
    ladder.forEach(function (s) { if (isNum(s.solo) && s.solo > max) max = s.solo; });
    var html = carriedNote + '<div class="flex"><span class="muted small">scored ' + esc(d.minute || "") + "</span>" +
      '<span class="right small"><b>' + n(d.scored, 0) + "</b> names · <b>" + n(d.in_play, 0) +
      "</b> with a live quote · <b>" + n(d.all_seven, 0) + "</b> at 7/7</span></div>" +
      '<div class="fladder"><div class="flad-h"><span class="id">#</span><span class="lab">condition</span>' +
      '<span class="track"></span><span class="val">passed</span><span class="val seq">still in</span></div>';
    ladder.forEach(function (s) {
      var solo = isNum(s.solo) ? s.solo : null;
      var width = solo === null ? 0 : Math.max(1.5, (solo / max) * 100);
      html += '<div class="flad' + (solo === 0 ? " zero" : "") + '">' +
        '<span class="id">' + esc(s.id) + "</span>" +
        '<span class="lab" title="' + esc(s.label) + '">' + esc(s.label) + "</span>" +
        '<span class="track"><span class="fill" style="width:' + width.toFixed(1) + '%"></span></span>' +
        '<span class="val">' + (solo === null ? "&mdash;" : n(solo, 0)) + "</span>" +
        '<span class="val seq" title="names that passed every condition up to and including this one">' +
        (s.of ? n(s.pass, 0) + "/" + n(s.of, 0) : "&mdash;") + "</span></div>";
    });
    html += "</div>";
    var gates = d.gates || [];
    if (gates.length) {
      html += '<div class="hr"></div><div class="gaps small">not judged, by gate: ' +
        gates.map(function (g) { return esc(g.id) + " " + n(g.count, 0); }).join(" · ") + "</div>";
    }
    var gl = d.gaps_logged || [];
    if (gl.length) {
      html += '<div class="hr"></div><div class="gaps small"><b>What the engine itself could not ' +
        "evaluate</b> (its own gap log): " +
        gl.map(function (g) {
          return esc(g.reason) + " " + n(g.names, 0) + " names" + (g.first ? " from " + esc(g.first) : "");
        }).join(" · ") + (gl[0].detail ? " — " + esc(gl[0].detail) : "") + "</div>";
    }
    var sess = d.session || {};
    if (sess.near_miss_names) {
      html += '<div class="hr"></div><div class="flex"><span class="muted small">closest this session</span>' +
        '<span class="right small">' + n(sess.near_miss_names, 0) + " name-minutes at 6 of 7 over " +
        n(sess.near_miss_minutes, 0) + " minutes</span></div>";
      var byc = (sess.by_condition || []).map(function (b) { return b.id + " " + n(b.count, 0); }).join(" · ");
      if (byc) html += '<div class="gaps small">the condition that stopped them: ' + esc(byc) + "</div>";
      var best = sess.best || [];
      if (best.length) {
        html += '<div class="list">';
        best.forEach(function (b) {
          html += '<div class="item"><div class="when">' + esc(b.minute || "") + " · " + esc(b.symbol) +
            " · 6/7, waiting on " + esc(b.failed || "") + "</div>" +
            '<div class="why">ask ' + (isNum(b.ask) ? price(b.ask) : "&mdash;") +
            (isNum(b.spread_pct) ? " · spread " + n(b.spread_pct, 3) + "%" : "") +
            (isNum(b.stock_gain) ? " · stock " + signed(b.stock_gain, 2) + "% vs QQQ " + signed(b.qqq_gain, 2) + "%" : "") +
            "</div></div>";
        });
        html += "</div>";
      }
    }
    return html;
  };

  R.rejections = function (w) {
    var d = w.data || {};
    var rows = (d.conditions || []).concat(d.gates || []);
    var max = 0;
    rows.forEach(function (r) { if (isNum(r.count) && r.count > max) max = r.count; });
    var html = '<div class="bars">';
    rows.forEach(function (r) {
      var width = isNum(r.count) && r.count > 0 && max ? Math.max(1.5, (r.count / max) * 100) : 0;
      var gate = !/^c[1-7]$/.test(r.label || "");
      var short = (r.label || "").replace(" (max_positions)", "").replace(" (no re-entry)", "")
        .replace("cooldown_30m", "cooldown").replace("slots full", "slots full").replace("after stop", "after stop");
      html += '<div class="bar-row' + (gate ? " wide" : "") + '"><span class="lab" title="' +
        esc(r.label) + '">' + esc(short) + "</span>" +
        '<span class="track"><svg class="track-svg" viewBox="0 0 100 9" preserveAspectRatio="none" aria-hidden="true">' +
        '<rect class="fill' + (gate ? " gate" : "") + '" x="0" y="0" width="' + width.toFixed(1) +
        '" height="9"></rect></svg></span>' +
        '<span class="val">' + (isNum(r.count) ? n(r.count, 0) : miss("rejections." + r.label)) + "</span></div>";
    });
    html += "</div>";
    if (isNum(d.total)) {
      html += '<div class="gaps">' + n(d.total, 0) + " rejections in total. " + esc(d.basis || "") + "</div>";
    }
    return html;
  };

  function eventList(rows, emptyText) {
    if (!rows || !rows.length) return '<div class="gaps">' + esc(emptyText || "none") + "</div>";
    var html = '<div class="list">';
    rows.forEach(function (r) {
      html += '<div class="item">' +
        (r.at ? '<div class="when">' + esc(r.at) + "</div>" : '<div class="when">time not given</div>') +
        '<div class="what">' + esc(r.text || r.what || "") + "</div>" +
        (r.why ? '<div class="why">' + esc(r.why) + "</div>" : "") +
        "</div>";
    });
    return html + "</div>";
  }

  R.divergences = function (w) {
    var rows = (w.data && w.data.rows) || [];
    return '<div class="flex"><span class="muted small">divergences today</span>' +
      '<span class="right mid">' + (isNum(rows.length) ? rows.length : "0") + "</span></div>" +
      eventList(rows, "No reconciliation divergences in this payload.");
  };

  R.refused_quotes = function (w) {
    var rows = (w.data && w.data.rows) || [];
    var html = '<div class="flex"><span class="muted small">refused quotes today</span>' +
      '<span class="right mid">' + rows.length + "</span></div>";
    if (!rows.length) return html + '<div class="gaps">No refused quote in this payload.</div>';
    html += '<div class="list">';
    rows.forEach(function (q) {
      html += '<div class="item"><div class="when">' + esc(q.at || q.ts_et || "time not given") +
        " · " + esc(q.symbol || "") + " · bid " + (isNum(q.bid) ? price(q.bid) : "missing") +
        " · ask " + (isNum(q.ask) ? price(q.ask) : "missing") + " · spread " +
        (isNum(q.spread_pct) ? n(q.spread_pct, 3) + "%" : "missing") + "</div>" +
        (q.against || q.level ? '<div class="why">' + esc(q.against || q.level) + "</div>" : "") +
        "</div>";
    });
    return html + "</div>";
  };

  R.changes = function (w) {
    return eventList((w.data && w.data.rows) || [], "No change recorded in this payload.");
  };

  R.stockHeader = function (w) {
    var d = w.data || {};
    return '<div class="flex"><span class="big">' + esc(d.symbol || "?") + "</span>" +
      '<span class="big">' + (isNum(d.last) ? price(d.last) : miss("stock.last")) + "</span>" +
      '<span class="chip ' + (isNum(d.change_pct) && d.change_pct >= 0 ? "ok" : "bad") + '">' +
      (isNum(d.change_pct) ? pct(d.change_pct) : "no change figure") + "</span>" +
      '<span class="right small muted">rank ' + (isNum(d.rank) ? d.rank : "missing") +
      " · spread " + (isNum(d.spread_pct) ? n(d.spread_pct, 3) + "%" : "missing") + "</span></div>" +
      '<div class="gaps">score ' + (isNum(d.score) ? d.score + "/7" : "missing") +
      " · failing " + (d.failed && d.failed.length ? esc(d.failed.join(", ")) : "none") + "</div>";
  };

  R.candles = function (w) {
    var d = w.data || {};
    var legend = '<div class="legend">' +
      (isNum(d.target) ? '<span class="g"><i></i>target</span>' : "") +
      (isNum(d.vwap) ? '<span class="b"><i></i>VWAP</span>' : "") +
      (isNum(d.ema9) ? '<span class="p"><i></i>EMA9</span>' : "") +
      (isNum(d.stop) ? '<span class="r"><i></i>stop</span>' : "") +
      (isNum(d.orh) ? '<span><i style="border-color:#4d8dff"></i>ORH</span>' : "") +
      "</div>";
    var html = Charts.candles({
      bars: d.bars,
      opening_range: d.opening_range,
      orh: d.orh,
      vwap: d.vwap,
      ema9: d.ema9,
      stop: d.stop,
      target: d.target,
      entry: d.entry,
      volume: d.volume
    });
    return html + legend;
  };

  R.conditions = function (w) {
    var d = w.data || {};
    var rows = d.rows || [];
    var html = '<div class="tablewrap"><table class="condtable"><thead><tr><th>#</th><th>Condition</th>' +
      '<th>What the engine published</th><th class="r">Result</th></tr></thead><tbody>';
    rows.forEach(function (r, i) {
      var ok = r.pass === true || r.ok === true;
      var cell = r.value == null
        ? '<span class="muted small">the verdict, not the value</span>' : esc(String(r.value));
      if (r.needs) cell += '<div class="small muted">needs ' + esc(r.needs) + "</div>";
      html += '<tr><td class="num muted">' + (i + 1) + "</td>" +
        '<td class="condname">' + esc(r.label || r.id || "") +
        ' <span class="chip ' + (ok ? "ok" : "bad") + '">' + (ok ? "pass" : "fail") + "</span></td>" +
        '<td class="num dim">' + cell + "</td>" +
        '<td class="r res"><span class="chip ' + (ok ? "ok" : "bad") + '">' + (ok ? "pass" : "fail") + "</span></td></tr>";
    });
    html += "</tbody></table></div>";
    if (d.at) html += '<div class="gaps small">scored on the ' + esc(d.at) + " candle</div>";
    if (d.next) html += '<div class="hr"></div><div class="kv"><span class="k">what happened next</span><span class="v">' + esc(d.next) + "</span></div>";
    return html;
  };

  R.volume = function (w) {
    var d = w.data || {};
    return Charts.volumePane(d) +
      '<div class="legend"><span class="warn"><i style="border-color:#f2b544"></i>' +
      (isNum(d.mult) ? esc(d.mult) + "x the same minute, prior 20 sessions" : "multiplier not given") +
      "</span></div>";
  };

  R.forming = function (w) {
    var d = w.data || {};
    var rows = [
      ["Last closed candle", d.last_closed ? (d.last_closed + "  " + (price(d.last_close) || "")) : null],
      ["Minute in progress", d.at || null],
      ["Closes in", isNum(d.closes_in_sec) ? d.closes_in_sec + " s" : null],
      ["Decision at", d.decision_at || null],
      ["Ticks in the last minute", isNum(d.ticks_last_minute) ? n(d.ticks_last_minute, 0) : null],
      ["Feed age", isNum(d.quote_age_sec) ? n(d.quote_age_sec, 1) + " s" : null]
    ];
    var html = '<div class="kv" style="grid-template-columns:1fr auto">';
    rows.forEach(function (r) {
      if (r[1] == null) return;
      html += '<span class="k">' + esc(r[0]) + '</span><span class="v">' + esc(r[1]) + "</span>";
    });
    return html + "</div>";
  };

  R.feedmap = function (w) {
    var rows = (w.data && w.data.rows) || [];
    var html = '<table><tbody>';
    rows.forEach(function (r) {
      html += "<tr><td>" + esc(r.what || r.label || "") +
        '</td><td class="r num dim" style="white-space:nowrap">' +
        esc(r.source || r.from || "") + "</td></tr>";
    });
    return html + "</tbody></table>";
  };

  R.names = function (w) {
    var d = w.data || {};
    var carried = d.carried || null;
    var carriedNote = "";
    if (carried) {
      carriedNote = carried.state === "never_published"
        ? '<div class="gaps small">' + esc(carried.note || "this session published no signals at all") + "</div>"
        : '<div class="gaps small"><b>the session\'s last published set</b>' +
          (carried.state ? " (" + esc(carried.state) + ")" : "") +
          ", as of " + esc(carried.label || carried.asof || "a time the engine did not record") +
          " &mdash; not this minute's list" +
          (carried.note ? "<br>" + esc(carried.note) : "") + "</div>";
    }
    var rows = d.rows || [];
    var limit = 25;
    var html = carriedNote + '<div class="tablewrap"><table><thead><tr><th>Symbol</th><th class="r">Last</th>' +
      '<th class="r">Score</th><th>Waiting on</th><th class="r">Entry</th><th class="r">Stop</th>' +
      '<th class="r">Target</th><th>Cannot buy</th></tr></thead><tbody>';
    rows.slice(0, limit).forEach(function (r) {
      var cool = (r.cooldown || []).map(function (c) {
        if (c.kind === "no_reentry") return c.account + ": no re-entry after a stop";
        return c.account + ": until " + (c.until || "?");
      }).join(" · ");
      html += '<tr' + (r.selected ? ' class="on"' : "") + '><td class="sym">' + esc(r.symbol) +
        (r.ready ? ' <span class="chip ok">ready</span>' : "") + "</td>" +
        '<td class="r num">' + (isNum(r.last) ? price(r.last) : "&mdash;") +
        (isNum(r.chg) ? '<div class="small ' + cls(r.chg) + '">' + signed(r.chg, 2) + "%</div>" : "") + "</td>" +
        '<td class="r num"><b>' + (isNum(r.score) ? r.score + "/7" : "&mdash;") + "</b></td>" +
        '<td class="small muted">' + esc(r.waiting || "&mdash;") + "</td>" +
        '<td class="r num">' + (isNum(r.entry) ? price(r.entry) : "&mdash;") + "</td>" +
        '<td class="r num neg">' + (isNum(r.stop) ? price(r.stop) : "&mdash;") + "</td>" +
        '<td class="r num pos">' + (isNum(r.target) ? price(r.target) : "&mdash;") + "</td>" +
        '<td class="small muted">' + (cool ? esc(cool) : "&mdash;") + "</td></tr>";
    });
    html += "</tbody></table></div>";
    if (rows.length > limit) {
      html += '<div class="gaps small">the nearest ' + limit + " of " + n(rows.length, 0) +
        " names, nearest first; the rest have a lower score</div>";
    }
    if (d.basis) html += '<div class="gaps small">' + esc(d.basis) + "</div>";
    return html;
  };

  R.market = function (w) {
    var d = w.data || {};
    var rows = [
      ["Opened", d.opened], ["Closed", d.closed], ["Flat confirmed", d.flat_confirmed],
      ["Positions / orders", (d.positions != null || d.orders != null)
        ? String(d.positions != null ? d.positions : "?") + " / " + String(d.orders != null ? d.orders : "?") : null],
      ["Minutes evaluated", d.minutes_evaluated]
    ];
    var status = (d.status || "").toUpperCase();
    var bad = status === "CLOSED" && d.close_confirmed === false;
    var html = '<div class="big ' + (status === "OPEN" ? "pos" : bad ? "neg" : "") + '">' +
      esc(status || "unknown") + "</div>";
    if (d.market_reason) html += '<div class="small muted">' + esc(d.market_reason) + "</div>";
    if (d.next_open_label || d.next_open) html += '<div class="small muted">next open ' +
      esc(d.next_open_label || d.next_open) + "</div>";
    html += '<div class="hr"></div><div class="kv">';
    rows.forEach(function (r) {
      var pending = r[1] == null && status === "OPEN" &&
        (r[0] === "Closed" || r[0] === "Flat confirmed");
      html += '<span class="k">' + esc(r[0]) + '</span><span class="v">' +
        (pending ? '<span class="muted small">not yet</span>'
          : r[1] == null ? miss("session." + r[0].toLowerCase().replace(/ /g, "_")) : esc(r[1])) + "</span>";
    });
    return html + "</div>";
  };

  R.source = function (w) {
    var d = w.data || {};
    var rows = [
      ["Entitlement", d.entitlement], ["Stream", d.stream], ["Symbols subscribed", d.symbols],
      ["Bars today", d.bars_today], ["Last message", d.last_message], ["Feed path", d.path],
      ["Feed age", isNum(d.feed_age_sec) ? n(d.feed_age_sec, 1) + " s" : null]
    ];
    var html = '<div class="mid">' + esc((d.feed || "unknown").toUpperCase()) + "</div>" +
      '<div class="kv mt8">';
    rows.forEach(function (r) {
      html += '<span class="k">' + esc(r[0]) + '</span><span class="v">' +
        (r[1] == null ? miss("data_source_info") : esc(r[1])) + "</span>";
    });
    return html + "</div>";
  };

  R.heartbeat = function (w) {
    var d = w.data || {};
    var age = d.age_sec;
    var bad = isNum(age) && age > (d.limit_sec || 120);
    var html = '<div class="big ' + (bad ? "neg" : isNum(age) ? "pos" : "") + '">' +
      (isNum(age) ? ageText(age) : "no heartbeat") + "</div>" +
      '<div class="small muted">' + (d.at ? "last " + esc(d.at) : "no time given") +
      (d.limit_sec ? " · limit " + d.limit_sec + " s" : "") + "</div>" +
      '<div class="hr"></div><div class="kv">';
    [["Cycles", d.cycle], ["Minute", d.minute], ["PID", d.pid], ["Single-instance lock", d.lock],
     ["Watchdog alerts", isNum(d.alerts) ? n(d.alerts, 0) + (d.last_alert ? " · last " + d.last_alert : "") : null],
     ["Feed age", isNum(d.feed_age_sec) ? n(d.feed_age_sec, 1) + " s" : null],
     ["Chain ok", d.chain_ok === true ? "yes" : d.chain_ok === false ? "no" : null],
     ["Records", d.records]].forEach(function (r) {
      html += '<span class="k">' + esc(r[0]) + '</span><span class="v">' +
        (r[1] == null ? '<span class="muted small">not recorded</span>' : esc(String(r[1]))) + "</span>";
    });
    return html + "</div>";
  };

  R.fingerprint = function (w) {
    var d = w.data || {};
    var fp = d.fingerprint || d.sha256 || null;
    var html = fp ? '<div class="num small" style="word-break:break-all">' + esc(fp) + "</div>" : "";
    html += '<div class="hr"></div><div class="kv">';
    [["Config", d.config_sha], ["Rules", d.rules_version], ["Code freeze", d.code_freeze],
     ["In-session changes", d.in_session_changes]].forEach(function (r) {
      html += '<span class="k">' + esc(r[0]) + '</span><span class="v">' +
        (r[1] == null ? miss("engine_fingerprint." + r[0].toLowerCase()) : esc(String(r[1]))) + "</span>";
    });
    return html + "</div>";
  };

  R.chain = function (w) {
    var d = w.data || {};
    var verified = d.verified === true;
    var html = '<div class="flex"><span class="muted small">head</span>' +
      '<span class="mid">' + (d.head ? esc(d.head) : miss("chain.head")) + "</span>" +
      '<span class="right">' + (d.verified == null ? miss("chain.verified")
        : '<span class="chip ' + (verified ? "ok" : "bad") + '">' + (verified ? "chain verifies" : "chain does not verify") + "</span>") +
      "</span></div>" +
      '<div class="gaps">' + (isNum(d.records) ? n(d.records, 0) + " records in the chain" : "record count missing") +
      (d.covers ? " · covers " + esc(d.covers) : "") +
      (isNum(d.in_head_chain) ? " · " + n(d.in_head_chain, 0) + " in the head chain" : "") + "</div>";
    if (d.files && d.files.length) {
      html += '<table class="mt10"><thead><tr><th>File</th><th class="r">Records</th><th class="r">Last hash</th>' +
        "</tr></thead><tbody>";
      d.files.forEach(function (f) {
        html += '<tr><td class="sym">' + esc(f.file) + '</td><td class="r num">' +
          (isNum(f.records) ? n(f.records, 0) : miss("head.json:files.count")) +
          '</td><td class="r num muted">' + (f.last ? esc(f.last) : miss("head.json:files.last")) + "</td></tr>";
      });
      html += "</tbody></table>";
    } else {
      html += '<div class="missing-box mt10"><div class="t">Per-file manifest not published</div>' +
        '<div class="why">The chain verifies as a whole, but this session\'s head.json carries the head ' +
        "and the file last written, not each file's record count and last hash, so the page cannot show " +
        "per-file counts.</div><ul><li>log/head.json <span>- files[].count, files[].last</span></li></ul></div>";
    }
    return html;
  };

  R.timers = function (w) {
    var rows = (w.data && w.data.rows) || [];
    if (!rows.length) return '<div class="gaps">no timer evidence in the engine files</div>';
    return eventList(rows.map(function (r) {
      return {at: r.at, text: r.what || r.text || r.job, why: r.why || r.result};
    }), "none");
  };

  R.latency = function (w) {
    var d = w.data || {};
    var per = d.per_minute || {};
    var html = Charts.latency(per);
    var overall = d.overall || {};
    html += '<div class="subrow">' +
      "<span>p50 <b>" + (isNum(overall.p50) ? n(overall.p50, 1) + " ms" : "missing") + "</b></span>" +
      "<span>p95 <b>" + (isNum(overall.p95) ? n(overall.p95, 1) + " ms" : "missing") + "</b></span>" +
      "<span>max <b>" + (isNum(overall.max) ? n(overall.max, 1) + " ms" : "missing") + "</b></span>" +
      "<span>warn over <b>" + (isNum(d.warn_ms) ? d.warn_ms + " ms" : "missing") + "</b></span>" +
      "<span>minutes over <b>" + ((d.minutes_over_warn || []).length) + "</b></span>" +
      "</div>";
    return html;
  };

  R.sessionRejections = function (w) {
    return R.rejections(w);
  };

  R.shadow = function (w) {
    var d = w.data || {};
    var rows = d.rows || [];
    if (!rows.length) return '<div class="gaps">the payload carries no shadow summary</div>';
    var html = '<div class="kv" style="grid-template-columns:1fr auto">';
    rows.forEach(function (r) {
      var v = r.v;
      var out = r.money && isNum(v) ? money(v) : (isNum(v) ? n(v, 0) : esc(String(v)));
      html += '<span class="k">' + esc(r.k) + '</span><span class="v ' +
        (r.money && isNum(v) ? cls(v) : "") + '">' + out + "</span>";
    });
    return html + "</div>";
  };

  function pair(a, b) {
    if (a == null && b == null) return null;
    return String(a == null ? "?" : a) + " / " + String(b == null ? "?" : b);
  }

  function moneySigned(v, dp) {
    if (!isNum(v)) return null;
    if (v === 0) return money(0, dp);
    return (v < 0 ? "-$" : "+$") + n(Math.abs(v), dp == null ? 2 : dp);
  }
  function pctSigned(v, dp) {
    if (!isNum(v)) return null;
    return (v > 0 ? "+" : v < 0 ? "-" : "") + n(Math.abs(v), dp == null ? 2 : dp) + "%";
  }

  /* ------------------------------------------------------------------ performance renderers */
  var P = {};

  P.compare = function (w) {
    var d = w.data || {};
    var rows = (d.rows || []).slice();
    var key = S.sort.key, dir = S.sort.dir;
    rows.sort(function (a, b) {
      var x = a[key], y = b[key];
      if (x === null || x === undefined) return 1;
      if (y === null || y === undefined) return -1;
      if (typeof x === "string" || typeof y === "string") {
        return dir * String(x).localeCompare(String(y));
      }
      return dir * (x - y);
    });
    function th(k, label, cls, title) {
      var on = key === k ? (dir < 0 ? " desc" : " asc") : "";
      return '<th class="' + (cls || "") + ' sortable' + on + '" data-sort="' + k + '"' +
        (title ? ' title="' + esc(title) + '"' : "") + ">" + label + "</th>";
    }
    var html = '<div class="scrollx"><table class="perftable"><thead><tr>' +
      '<th class="rankcol">#</th>' + th("label", "Book", "", "the baseline is V0") +
      th("start_equity", "Start", "r", "the published starting capital") +
      th("pnl", "Total $", "r", "sum of the daily net figures in this range") +
      th("pct", "Total %", "r") + th("band", "±95%", "r", "the 95% interval on the total") +
      th("t_stat", "t", "r", "mean daily result over its standard error") +
      th("trades", "Trades", "r") + th("win_rate_pct", "Win %", "r") +
      th("r_total", "R total", "r") + th("risk_mean", "Mean $ risk", "r") +
      th("worst_dd", "Worst DD", "r", "peak to trough of this range's own curve") +
      th("days_present", "Sessions", "r", "sessions with a published figure, of the sessions in range") +
      '<th class="sparkcol">Shape</th></tr></thead><tbody>';
    rows.forEach(function (r) {
      var chips = "";
      if (r.id === "V0") chips += ' <span class="chip grey">baseline</span>';
      if (r.kind === "account") chips += ' <span class="chip ok">real</span>';
      if (r.tied) chips += ' <span class="chip warn" title="the 95% band overlaps another row at this rank: not separated">tied</span>';
      var partial = r.days_present !== r.days_in_range;
      html += '<tr class="rowlink' + (r.id === (S.query.subject || "") ? " on" : "") +
        '" data-subject="' + esc(r.id) + '">' +
        '<td class="num muted rankcell" data-label="#" title="' + (r.rank === null
          ? "not ranked: this range has no band to separate the rows"
          : "rank within the 95% bands") + '">' + (r.rank === null ? "·" : r.rank) + "</td>" +
        '<td class="sym bookcell" data-label="">' + esc(r.label) + chips + "</td>" +
        '<td class="r num muted" data-label="Start">' + (isNum(r.start_equity) ? money(r.start_equity, 0) : miss("start_equity")) + "</td>" +
        '<td class="r num ' + cls(r.pnl) + '" data-label="Total $">' + (isNum(r.pnl) ? moneySigned(r.pnl) : miss("days[].books[].pnl")) + "</td>" +
        '<td class="r num ' + cls(r.pct) + '" data-label="Total %">' + (isNum(r.pct) ? pctSigned(r.pct) : miss("start_equity")) + "</td>" +
        '<td class="r num muted" data-label="±95%">' + (isNum(r.band) ? "±" + money(r.band, 0) : miss("two sessions")) +
        (isNum(r.band_pct) ? ' <span class="small">±' + n(r.band_pct, 2) + "%</span>" : "") + "</td>" +
        '<td class="r num" data-label="t">' + (isNum(r.t_stat) ? n(r.t_stat, 2) : miss("two sessions")) + "</td>" +
        '<td class="r num" data-label="Trades">' + (isNum(r.trades) ? n(r.trades, 0) : miss("trades")) + "</td>" +
        '<td class="r num" data-label="Win %">' + (isNum(r.win_rate_pct) ? n(r.win_rate_pct, 1) + "%" : miss("wins")) + "</td>" +
        '<td class="r num ' + cls(r.r_total) + '" data-label="R total">' + (isNum(r.r_total) ? signed(r.r_total, 3) : miss("r")) + "</td>" +
        '<td class="r num" data-label="Mean $ risk">' + (isNum(r.risk_mean) ? money(r.risk_mean) : miss("risk_sum")) + "</td>" +
        '<td class="r num ' + cls(r.worst_dd) + '" data-label="Worst DD">' + (isNum(r.worst_dd) ? money(r.worst_dd) : miss("pnl")) +
        (isNum(r.worst_dd_pct) ? ' <span class="small">' + n(r.worst_dd_pct, 2) + "%</span>" : "") + "</td>" +
        '<td class="r num' + (partial ? " warn" : "") + '" data-label="Sessions">' + (isNum(r.days_present) ? r.days_present : "?") +
        " / " + (isNum(r.days_in_range) ? r.days_in_range : "?") + "</td>" +
        '<td class="sparkcol" data-label="Shape">' +
        (r.spark && r.spark.length > 1
          ? Charts.spark(r.spark, { width: 110, height: 26, pos: colorFor("V2", 0), neg: colorFor("V5", 0) })
          : miss("two sessions")) + "</td></tr>";
    });
    html += "</tbody></table></div>";
    if (d.basis) html += '<div class="gaps">' + esc(d.basis) + "</div>";
    return html;
  };

  P.chart = function (w) {
    var d = w.data || {};
    var series = (d.series || []).map(function (s, i) {
      return { id: s.id, label: s.label, kind: s.kind, points: s.points,
               color: colorFor(s.id, i) };
    });
    var eq = Charts.equity({ id: "eq", group: "perf", series: series, unit: d.unit,
                             focus: d.focus, dd: d.dd });
    if (!eq) return '<div class="gaps">no curve: this range has fewer than two sessions.</div>';
    var ddChart = Charts.drawdown({ id: "dd", group: "perf", series: series, focus: d.focus });
    var legend = '<div class="legend wide">';
    series.forEach(function (s, i) {
      var last = s.points.length ? s.points[s.points.length - 1] : null;
      var val = last ? (isNum(last.pct) ? pctSigned(last.pct) : moneySigned(last.cum)) : null;
      legend += '<span class="lg' + (s.id === d.focus ? " on" : "") + '" data-subject="' + esc(s.id) + '">' +
        '<i style="border-color:' + colorFor(s.id, i) + '"></i>' + esc(s.label) +
        (val ? ' <b class="' + cls(last.pct != null ? last.pct : last.cum) + '">' + esc(val) + "</b>" : "") +
        "</span>";
    });
    legend += "</div>";
    var cap = d.unit === "pct"
      ? "cumulative, in percent of each book's own starting capital, so the lines compare like with like"
      : "cumulative dollars from the first session in the range";
    return eq + '<div class="subcap">drawdown from each book\'s own running peak, on the same sessions</div>' +
      ddChart + legend + '<div class="gaps">' + esc(cap) +
      (d.dd && d.dd.worst ? " · the shaded band is " + esc(d.dd.label) + "'s worst drawdown" : "") +
      " · hover a chart to read every book at that session</div>";
  };

  P.subject = function (w) {
    var d = w.data || {};
    var html = '<div class="flex"><div class="big ' + cls(d.pnl) + '">' +
      (isNum(d.pnl) ? moneySigned(d.pnl) : miss("days[].books[].pnl")) + "</div>" +
      (isNum(d.pct) ? '<span class="chip ' + (d.pct >= 0 ? "ok" : "bad") + '">' + pctSigned(d.pct) + "</span>" : "") +
      '<div class="right small muted">' + esc(d.label || "") + " · " +
      (isNum(d.days_present) ? d.days_present : "?") + " of " + (isNum(d.days_in_range) ? d.days_in_range : "?") +
      " sessions</div></div>";
    html += '<div class="gaps" style="border-top:0;padding-top:2px">' +
      (isNum(d.band) ? "±" + money(d.band, 0) + " at 95%" : "no band: fewer than two sessions") +
      (isNum(d.t_stat) ? " · t " + n(d.t_stat, 2) : "") +
      (isNum(d.mean_day) ? " · mean day " + moneySigned(d.mean_day) : "") + "</div>";
    var bars = Charts.bars({
      id: "bars", group: "bars", rows: (d.curve || []).map(function (p) {
        return { day: p.day, pnl: p.pnl, cum: p.cum };
      })
    });
    html += bars || "";
    html += '<div class="statrow">' +
      '<div class="stat"><div class="lab">Trades</div><div class="val">' + (isNum(d.trades) ? n(d.trades, 0) : "missing") + "</div></div>" +
      '<div class="stat"><div class="lab">Win rate</div><div class="val">' + (isNum(d.win_rate_pct) ? n(d.win_rate_pct, 1) + "%" : "missing") + "</div></div>" +
      '<div class="stat"><div class="lab">R total</div><div class="val">' + (isNum(d.r_total) ? signed(d.r_total, 3) : "missing") + "</div></div>" +
      '<div class="stat"><div class="lab">Worst drawdown</div><div class="val neg">' + (isNum(d.worst_dd) ? money(d.worst_dd) : "missing") + "</div></div>" +
      "</div>";
    html += '<div class="subrow">' +
      "<span>mean $ at risk <b>" + (isNum(d.risk_mean) ? money(d.risk_mean) : "missing") + "</b></span>" +
      "<span>mean R <b>" + (isNum(d.r_mean) ? signed(d.r_mean, 3) : "missing") + "</b></span>" +
      "<span>worst DD % <b>" + (isNum(d.worst_dd_pct) ? n(d.worst_dd_pct, 2) + "%" : "missing") + "</b></span>" +
      "<span>start <b>" + (isNum(d.start_equity) ? money(d.start_equity, 0) : "missing") + "</b></span>" +
      (d.dd_peak && d.dd_trough ? "<span>peak " + esc(d.dd_peak) + " → trough " + esc(d.dd_trough) + "</span>" : "") +
      "</div>";
    return html;
  };

  P.hist = function (w) {
    var d = w.data || {};
    var h = d.hist;
    if (!h) return '<div class="gaps">no distribution to draw.</div>';
    var html = Charts.hist({ hist: h });
    html += '<div class="subrow">' +
      "<span>trades <b>" + n(h.n, 0) + "</b></span>" +
      "<span>mean R <b>" + signed(h.mean, 3) + "</b></span>" +
      "<span>median R <b>" + signed(h.median, 3) + "</b></span>" +
      "<span>positive <b>" + n(h.share_positive_pct, 1) + "%</b></span>" +
      ((h.below || h.above) ? "<span>outside the range <b>" + (h.below + h.above) + "</b></span>" : "") +
      "</div>";
    html += '<div class="gaps">every trade of ' + esc(d.label || "") + " in this range, binned in R: " +
      "the bar height is how many trades landed there. The stop sits at -1R and the target near +1.7R, " +
      "so the shape is the edge.</div>";
    return html;
  };

  P.days = function (w) {
    var d = w.data || {};
    var rows = (d.rows || []).slice();
    var key = S.dsort.key, dir = S.dsort.dir;
    rows.sort(function (a, b) {
      var x = a[key], y = b[key];
      if (x === null || x === undefined) return 1;
      if (y === null || y === undefined) return -1;
      if (typeof x === "string") return dir * x.localeCompare(y);
      return dir * (x - y);
    });
    function th(k, label, cls) {
      return '<th class="' + (cls || "") + ' sortable' + (key === k ? (dir < 0 ? " desc" : " asc") : "") +
        '" data-dsort="' + k + '">' + label + "</th>";
    }
    var html = '<div class="scrollbox"><table><thead><tr>' + th("day", "Session") +
      th("pnl", "P&L $", "r") + th("r", "R", "r") + th("cum", "Running $", "r") +
      th("trades", "Trades", "r") + th("quality", "Data", "r") + "</tr></thead><tbody>";
    rows.forEach(function (r) {
      var q = r.quality === "bad" ? '<span class="chip bad">bad data</span>'
        : r.quality === "clean" ? '<span class="chip ok">ok</span>'
        : '<span class="chip grey" title="this session published no data-quality facts">unknown</span>';
      html += '<tr><td class="num">' + esc(r.day) + "</td>" +
        '<td class="r num ' + cls(r.pnl) + '" data-label="Total $">' + (isNum(r.pnl) ? moneySigned(r.pnl) :
          (r.present ? miss("pnl") : '<span class="miss" title="no row for this subject on this session">not run</span>')) + "</td>" +
        '<td class="r num ' + cls(r.r) + '">' + (isNum(r.r) ? signed(r.r, 3) : miss("r")) + "</td>" +
        '<td class="r num ' + cls(r.cum) + '">' + (isNum(r.cum) ? moneySigned(r.cum) : miss("pnl")) + "</td>" +
        '<td class="r num" data-label="Trades">' + (isNum(r.trades) ? n(r.trades, 0) : miss("trades")) + "</td>" +
        '<td class="r">' + q + "</td></tr>";
    });
    html += "</tbody></table></div>";
    html += '<div class="gaps">' + esc(d.rule ||
      "running total starts at zero on the first session in the range.") + "</div>";
    return html;
  };

  P.gap = function (w) {
    var d = w.data || {};
    var html = '<div class="flex"><div class="big ' + cls(d.gap_total) + '">' +
      (isNum(d.gap_total) ? moneySigned(d.gap_total) : miss("pnl")) + "</div>" +
      '<div class="right small muted">' + esc(d.account || "account") + " minus " + esc(d.book || "V0") + "</div></div>";
    html += '<div class="gaps" style="border-top:0;padding-top:2px">' +
      esc(d.account || "account") + " " + (isNum(d.account_total) ? moneySigned(d.account_total) : "missing") +
      " · " + esc(d.book || "V0") + " " + (isNum(d.book_total) ? moneySigned(d.book_total) : "missing") +
      (isNum(d.gap_band) ? " · band ±" + money(d.gap_band, 0) : "") + "</div>";
    var rows = d.rows || [];
    var spark = rows.length > 1 ? Charts.spark(rows.map(function (r) { return r.cum; }),
      { width: 300, height: 40 }) : "";
    if (spark) html += spark;
    if (!rows.length) return html + '<div class="gaps">no session in this range.</div>';
    var worst = d.worst || [];
    html += '<table><thead><tr><th>Session</th><th class="r">Account</th><th class="r">V0</th>' +
      '<th class="r">Gap</th><th class="r">Cumulative</th></tr></thead><tbody>';
    worst.forEach(function (r) {
      html += '<tr><td class="num">' + esc(r.day) + "</td>" +
        '<td class="r num ' + cls(r.account) + '">' + (isNum(r.account) ? moneySigned(r.account) : miss("pnl")) + "</td>" +
        '<td class="r num ' + cls(r.book) + '">' + (isNum(r.book) ? moneySigned(r.book) : miss("pnl")) + "</td>" +
        '<td class="r num ' + cls(r.gap) + '">' + (isNum(r.gap) ? moneySigned(r.gap) : miss("pnl")) + "</td>" +
        '<td class="r num ' + cls(r.cum) + '">' + (isNum(r.cum) ? moneySigned(r.cum) : miss("pnl")) + "</td></tr>";
    });
    html += "</tbody></table>";
    html += '<div class="gaps">the five sessions where the gap is widest. A gap that opens on one ' +
      "day points at an incident; a gap that widens every day points at a systematic difference.</div>";
    return html;
  };

  P.nearmiss = function (w) {
    var d = w.data || {};
    var html = '<div class="flex"><span class="big">' + (isNum(d.six_of_seven) ? n(d.six_of_seven, 0) : "?") +
      '</span><span class="muted small">names reached six of seven</span>' +
      '<span class="right small muted">' + (isNum(d.days_with) ? d.days_with : 0) + " of " +
      (isNum(d.days_in_range) ? d.days_in_range : 0) + " sessions carry near-miss records</span></div>";
    var cond = d.by_condition || {};
    var keys = Object.keys(cond);
    if (keys.length) {
      var max = 0;
      keys.forEach(function (k) { if (cond[k] > max) max = cond[k]; });
      html += '<div class="bars mt10">';
      keys.sort(function (a, b) { return cond[b] - cond[a]; }).forEach(function (k) {
        var width = max ? Math.max(1.5, (cond[k] / max) * 100) : 0;
        html += '<div class="bar-row wide"><span class="lab" title="' + esc(k) + '">' + esc(k) + "</span>" +
          '<span class="track"><span class="fill" style="width:' + width.toFixed(1) + '%"></span></span>' +
          '<span class="val">' + n(cond[k], 0) + "</span></div>";
      });
      html += "</div>";
    }
    var top = d.top || [];
    if (top.length) {
      html += '<table class="mt10"><thead><tr><th>Session</th><th>Symbol</th><th class="r">Rank</th>' +
        '<th class="r">Score</th><th>Failing</th></tr></thead><tbody>';
      top.forEach(function (r) {
        html += '<tr><td class="num muted">' + esc(r.day) + '</td><td class="sym">' + esc(r.symbol || "") + "</td>" +
          '<td class="r num">' + (isNum(r.rank) ? r.rank : miss("rank")) + "</td>" +
          '<td class="r num">' + (isNum(r.score) ? r.score + "/7" : miss("score")) + "</td>" +
          '<td class="muted small">' + esc(Array.isArray(r.failed) ? r.failed.join(" ") : (r.failed || "")) + "</td></tr>";
      });
      html += "</tbody></table>";
    }
    return html;
  };

  P.quality = function (w) {
    var d = w.data || {};
    var html = '<div class="flex" style="margin-bottom:8px"><span class="muted small">sessions with data published</span>' +
      '<span class="right">' + '<span class="chip ok">' + (d.clean || 0) + " clean</span> " +
      '<span class="chip bad">' + (d.bad || 0) + " bad</span> " +
      '<span class="chip grey">' + (d.unknown || 0) + " unknown</span></span></div>";
    var rows = d.rows || [];
    if (!rows.length) return html + '<div class="gaps">no session in this range.</div>';
    html += '<div class="scrollbox"><table><thead><tr><th>Session</th><th class="r">p95 ms</th>' +
      '<th class="r">untrusted min</th><th>Feed</th><th class="r">Chain</th><th class="r">Data</th>' +
      "</tr></thead><tbody>";
    rows.forEach(function (r) {
      var q = r.state === "bad" ? '<span class="chip bad">bad</span>'
        : r.state === "clean" ? '<span class="chip ok">ok</span>'
        : '<span class="chip grey">unknown</span>';
      html += '<tr' + (r.state === "bad" ? ' class="badrow"' : "") + '><td class="num">' + esc(r.day) + "</td>" +
        '<td class="r num">' + (isNum(r.p95_ms) ? n(r.p95_ms, 1) : miss("system.latency.p95")) + "</td>" +
        '<td class="r num">' + (isNum(r.minutes_untrusted) ? n(r.minutes_untrusted, 0) : miss("minutes_untrusted")) + "</td>" +
        '<td class="muted small">' + (r.feed ? esc(r.feed) : miss("data_source")) + "</td>" +
        '<td class="r">' + (r.chain_ok === true ? '<span class="chip ok">verifies</span>'
          : r.chain_ok === false ? '<span class="chip bad">does not</span>' : miss("chain.verified")) + "</td>" +
        '<td class="r">' + q + "</td></tr>";
    });
    html += "</tbody></table></div>";
    html += '<div class="gaps">a session is bad only on evidence: a chain that does not verify, ' +
      "or a minute the engine did not trust. A session that published no quality facts is unknown, " +
      "not clean.</div>";
    return html;
  };

  var RENDERERS = {
    "perf.compare": P.compare, "perf.chart": P.chart, "perf.subject": P.subject,
    "perf.days": P.days, "perf.gap": P.gap, "perf.nearmiss": P.nearmiss, "perf.quality": P.quality,
    "perf.hist": P.hist,
    "acct.A": R.acct, "acct.B": R.acct,
    "positions": R.positions, "books": R.books, "funnel": R.funnel, "rejections": R.rejections,
    "divergences": R.divergences, "refused_quotes": R.refused_quotes, "changes": R.changes,
    "stock.header": R.stockHeader, "stock.candles": R.candles, "stock.conditions": R.conditions,
    "stock.volume": R.volume, "stock.forming": R.forming, "stock.feedmap": R.feedmap,
    "stock.names": R.names,
    "sys.market": R.market, "sys.source": R.source, "sys.heartbeat": R.heartbeat,
    "sys.fingerprint": R.fingerprint, "sys.chain": R.chain, "sys.timers": R.timers,
    "sys.latency": R.latency, "sys.rejections": R.sessionRejections, "sys.shadow": R.shadow
  };

  function renderWidget(w, renderer) {
    return card(w, body(w, renderer || RENDERERS[w.id] || function (x) {
      return "<pre class=\"small muted\">" + esc(JSON.stringify(x.data, null, 1)) + "</pre>";
    }));
  }

  function byId(screen, id) {
    var list = (S.snap.screens[screen] || []);
    for (var i = 0; i < list.length; i++) if (list[i].id === id) return list[i];
    return null;
  }

  /* ------------------------------------------------------------------ chrome */
  function renderTopbar() {
    var s = S.snap;
    var h = s.header || {};
    var meff = h.market_effective || null;
    var market = String((meff && meff.word) || h.market || "").toUpperCase();
    var hb = byId("system", "sys.heartbeat");
    var hbAge = hb && hb.data ? hb.data.age_sec : null;
    var stopped = (s.banner && s.banner.level === "stopped");
    var tag = s.clock.fixture ? ["fixture", "FIXTURE"]
      : stopped ? ["fixture", "NOT LIVE"]
      : s.clock.mode === "pinned" ? ["replay", "REPLAY"] : ["live", "LIVE"];
    var html = '<div class="brand"><div class="brand-mark">II</div><div>' +
      '<div class="brand-name">Paper desk</div>' +
      '<div class="brand-sub">Sharia top-100 · opening-range breakout</div></div></div>' +
      '<div class="topbar-mid">' +
      '<span class="pill ' + (market === "OPEN" ? "open" : market ? "closed" : "") + '"' +
      (meff && meff.source ? ' title="' + esc(meff.source) + '"' : "") + '>' +
      '<span class="dot"></span>' + esc(market || "market unknown") +
      ' <span class="clock">' + esc(s.clock.label) + "</span></span>" +
      '<span class="pill">' + esc((h.feed || "feed unknown").toUpperCase()) +
      (isNum(h.cycle) ? " · cycle " + h.cycle : "") + "</span>" +
      '<span class="pill" title="heartbeat age">HB ' + (isNum(hbAge) ? ageText(hbAge) : "no heartbeat") + "</span>" +
      '<button type="button" class="themebtn" id="themebtn" title="switch theme; your choice is ' +
      'remembered on this device">' + (THEME === "dark" ? "Light" : "Dark") + "</button>" +
      '<span class="tag ' + tag[0] + '">' + tag[1] + "</span></div>";
    document.getElementById("topbar").innerHTML = html;
    var tb = document.getElementById("themebtn");
    if (tb) tb.addEventListener("click", function () {
      applyTheme(THEME === "dark" ? "light" : "dark", true);
      render();   // the charts are rebuilt from the new tokens, not restyled
    });
  }

  function renderBanner() {
    var b = S.snap.banner || {};
    var el = document.getElementById("banner");
    if (!b.level || b.level === "ok") { el.innerHTML = ""; return; }
    el.innerHTML = '<div class="banner ' + esc(b.level) + '">' +
      '<div class="headline">' + esc(b.headline || "") + "</div>" +
      (b.detail ? '<div class="detail">' + esc(b.detail) + "</div>" : "") + "</div>";
  }

  function renderTabs() {
    var tabs = [["dashboard", "Dashboard"], ["performance", "Performance"],
      ["stock", "Single stock"], ["system", "System &amp; integrity"]];
    var html = tabs.map(function (t) {
      return '<a class="tab' + (S.route === t[0] ? " on" : "") + '" href="#/' + t[0] + '">' + t[1] + "</a>";
    }).join("");
    document.getElementById("tabs").innerHTML = html;
  }

  function renderFooter() {
    var s = S.snap;
    var src = (s.sources || []).map(function (f) {
      return '<code class="' + (f.present ? "" : "absent") + '">' + esc(f.path) + "</code>" +
        (f.present ? "" : " (absent)");
    }).join(" · ");
    document.getElementById("footer").innerHTML =
      '<span>Every figure carries the timestamp in its card header. The page reads ' + src +
      " and opens no other connection.</span>" +
      '<span class="right">served ' + esc(s.clock.label) + " · poll " + (s.poll_ms || 5000) + " ms</span>";
  }

  /* ------------------------------------------------------------------ screens */
  function head(title, sub, right) {
    return '<div class="screen-head"><div><h1>' + title + '</h1>' +
      (sub ? '<div class="sub">' + sub + "</div>" : "") + "</div>" +
      (right ? '<div class="right">' + right + "</div>" : "") + "</div>";
  }

  function dashboard() {
    var s = S.snap;
    var h = s.header || {};
    var a = byId("dashboard", "acct.A"), b = byId("dashboard", "acct.B");
    var sub = (isNum(h.cycle) ? h.cycle + " cycles" : "cycle count missing") + " · feed " +
      esc((h.feed || "unknown").toUpperCase()) + " · payload as of " + esc(h.asof_label || "unknown time") +
      " · every card below carries its own time";
    var right = h.next_open_label ? "next open " + esc(h.next_open_label) : "";
    return head("Session: " + esc(h.session_label || "no session date"), sub, right) +
      '<div class="grid g2">' + (a ? renderWidget(a) : "") + (b ? renderWidget(b) : "") + "</div>" +
      '<div class="grid">' + renderWidget(byId("dashboard", "positions")) + "</div>" +
      '<div class="grid">' + renderWidget(byId("dashboard", "funnel")) + "</div>" +
      '<div class="grid g2">' + renderWidget(byId("dashboard", "rejections")) +
      renderWidget(byId("dashboard", "changes")) + "</div>" +
      '<div class="grid g2">' + renderWidget(byId("dashboard", "divergences")) +
      renderWidget(byId("dashboard", "refused_quotes")) + "</div>" +
      '<div class="model-zone"><div class="zone-h">' +
      "<span class=\"zone-t\">The model</span>" +
      '<span class="zone-s">simulated books, no orders sent, nothing here is money in an ' +
      "account</span></div>" +
      '<div class="grid">' + renderWidget(byId("dashboard", "books")) + "</div></div>";
  }

  function stock() {
    var hdr = byId("stock", "stock.header");
    var symbol = hdr && hdr.data ? hdr.data.symbol : null;
    var candles = byId("stock", "stock.candles");
    var minuteLog = candles ? Object.assign({}, candles, {
      id: "stock.minutelog", title: "Minute log · last six", sub: null
    }) : null;
    var sub = symbol ? "the symbol the payload carries detail for" : "this payload carries no per-symbol detail";
    return head(symbol ? (esc(symbol) + " · single stock") : "Single stock", sub,
      candles && candles.asof_label ? "last bar " + esc(candles.asof_label) : "") +
      (symbol ? "" : '<div class="grid">' + (hdr ? renderWidget(hdr) : "") + "</div>") +
      '<div class="grid">' + (candles ? renderWidget(candles) : "") + "</div>" +
      '<div class="grid g3s">' + renderWidget(byId("stock", "stock.conditions")) +
      renderWidget(byId("stock", "stock.forming")) + renderWidget(byId("stock", "stock.feedmap")) + "</div>" +
      '<div class="grid g2">' + renderWidget(byId("stock", "stock.volume")) +
      (minuteLog ? card(minuteLog, minuteLog.shape === "missing"
        ? '<div class="gaps">No minute rows: the payload carries no candles for any symbol.</div>'
        : minuteTable(minuteLog)) : "") +
      "</div>" +
      '<div class="grid">' + renderWidget(byId("stock", "stock.names")) + "</div>";
  }

  function minuteTable(w) {
    var bars = (w.data && w.data.minute_log) || [];
    if (!bars.length) return '<div class="gaps">no minute rows in this payload</div>';
    var html = '<table><thead><tr><th>Time</th><th class="r">Open</th><th class="r">High</th><th class="r">Low</th>' +
      '<th class="r">Close</th><th class="r">Volume</th><th class="r">Bar</th></tr></thead><tbody>';
    bars.forEach(function (b) {
      html += '<tr><td class="num muted">' + esc(b.at) + "</td>" +
        '<td class="r num">' + val(b.o, "stock.candles[].o", price) + "</td>" +
        '<td class="r num">' + val(b.h, "stock.candles[].h", price) + "</td>" +
        '<td class="r num">' + val(b.l, "stock.candles[].l", price) + "</td>" +
        '<td class="r num">' + val(b.c, "stock.candles[].c", price) + "</td>" +
        '<td class="r num">' + val(b.v, "stock.candles[].v", function (v) { return Charts.fmtInt(v); }) + "</td>" +
        '<td class="r"><span class="chip ' + (b.c >= b.o ? "ok" : "bad") + '">' +
        (b.c >= b.o ? "green" : "red") + "</span></td></tr>";
    });
    return html + "</tbody></table>";
  }

  function system() {
    var h = S.snap.header || {};
    var chain = byId("system", "sys.chain");
    return head("System and integrity",
      "market, feed, heartbeat, chain, fingerprint, timers and the counters",
      "Session " + esc(h.session_label || "unknown") + (chain && chain.data && chain.data.records
        ? " · " + n(chain.data.records, 0) + " records" : "")) +
      '<div class="grid g4">' + renderWidget(byId("system", "sys.market")) +
      renderWidget(byId("system", "sys.source")) + renderWidget(byId("system", "sys.heartbeat")) +
      renderWidget(byId("system", "sys.fingerprint")) + "</div>" +
      '<div class="grid g21">' + renderWidget(byId("system", "sys.chain")) +
      renderWidget(byId("system", "sys.timers")) + "</div>" +
      '<div class="grid g21">' + renderWidget(byId("system", "sys.rejections")) +
      renderWidget(byId("system", "sys.shadow")) + "</div>" +
      '<div class="grid">' + renderWidget(byId("system", "sys.latency")) + "</div>";
  }

  /* ------------------------------------------------------------------ performance */
  /* The performance view reads a second endpoint, because its range is the caller's: the page asks
   * for one source and one date range and the server does every sum over that range. The page
   * filters nothing and totals nothing; it sorts rows for reading and draws the curves it is given. */

  /* The eight book colours, tuned for a light ground and reused on every chart, table row and
     legend, so a colour means one book everywhere. */
  /* The eight book colours, in two tuned sets with the same mapping, so a book keeps its identity
     when the theme changes. Reused on every chart, row and legend. */
  var PCOL_LIGHT = { V0: "#64748b", V1: "#2563eb", V2: "#0e9f6e", V3: "#d97706", V4: "#7c3aed",
    V5: "#dc2626", V6a: "#0891b2", V6b: "#db2777", ALL: "#0f172a", ACCOUNT: "#0f172a",
    A: "#0f172a", B: "#b45309" };
  var PCOL_DARK = { V0: "#94a3b8", V1: "#60a5fa", V2: "#34d399", V3: "#fbbf24", V4: "#a78bfa",
    V5: "#f87171", V6a: "#22d3ee", V6b: "#f472b6", ALL: "#eef1f6", ACCOUNT: "#eef1f6",
    A: "#eef1f6", B: "#fbbf24" };
  var PCOL = THEME === "dark" ? PCOL_DARK : PCOL_LIGHT;
  var PCYCLE_LIGHT = ["#2563eb", "#0e9f6e", "#d97706", "#7c3aed", "#dc2626", "#0891b2",
    "#db2777", "#475569"];
  var PCYCLE_DARK = ["#60a5fa", "#34d399", "#fbbf24", "#a78bfa", "#f87171", "#22d3ee",
    "#f472b6", "#cbd5e1"];

  function applyTheme(t, persist) {
    THEME = t === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", THEME);
    PCOL = THEME === "dark" ? PCOL_DARK : PCOL_LIGHT;
    PCYCLE = THEME === "dark" ? PCYCLE_DARK : PCYCLE_LIGHT;
    if (persist) { try { localStorage.setItem("paperdesk.theme", THEME); } catch (e) {} }
  }
  var PCYCLE = THEME === "dark"
    ? ["#60a5fa", "#34d399", "#fbbf24", "#a78bfa", "#f87171", "#22d3ee", "#f472b6", "#cbd5e1"]
    : ["#2563eb", "#0e9f6e", "#d97706", "#7c3aed", "#dc2626", "#0891b2", "#db2777", "#475569"];

  function colorFor(id, i) { return PCOL[id] || PCYCLE[i % PCYCLE.length]; }

  function perfUrl(upto) {
    var q = S.query;
    var u = upto || q.asof;              // the scrub position: the server sums the prefix to here
    return "/api/performance?source=" + encodeURIComponent(q.source || "live") +
      (q.from ? "&from=" + encodeURIComponent(q.from) : "") +
      (q.to ? "&to=" + encodeURIComponent(q.to) : "") +
      (q.subject ? "&subject=" + encodeURIComponent(q.subject) : "") +
      (u ? "&upto=" + encodeURIComponent(u) : "");
  }

  /* The scrub writes the date into the address bar without a hashchange, so a scrubbed view is
     still a shareable link and the next poll asks the server for the same prefix. */
  function setScrub(day) {
    S.query.asof = day;
    var parts = [];
    Object.keys(S.query).forEach(function (k) {
      if (S.query[k] !== "" && S.query[k] != null) {
        parts.push(encodeURIComponent(k) + "=" + encodeURIComponent(S.query[k]));
      }
    });
    try {
      history.replaceState(null, "", "#/performance" + (parts.length ? "?" + parts.join("&") : ""));
    } catch (e) { /* an old browser: the page still works, the link just does not carry the date */ }
  }

  function loadPerf(force) {
    if (S.route !== "performance") return;
    var url = perfUrl();
    if (!force && url === PERF.key && PERF.data) return;
    PERF.key = url;
    fetch(url, { cache: "no-store" })
      .then(function (r) {
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      })
      .then(function (d) {
        if (d && d.error) throw new Error(d.error);
        PERF.data = d;
        PERF.error = null;
        render();
      })
      .catch(function (e) {
        PERF.error = e.message;
        render();
      });
  }

  function rangeBar(p) {
    var r = p.range || {};
    var isReplay = (S.query.source || "live") === "replay";
    var days = p.all_days || [];
    function preset(n, label) {
      return '<button type="button" class="preset" data-preset="' + n + '">' + label + "</button>";
    }
    var attrs = function (v) {
      return (r.available_from ? ' min="' + esc(r.available_from) + '"' : "") +
        (r.available_to ? ' max="' + esc(r.available_to) + '"' : "") +
        ' value="' + esc(v || "") + '"';
    };
    var sessions = isDay(r.sessions) ? r.sessions : null;
    /* "on file" is every session the source has, not every session the page may draw: when the
       holdout seals the tail off, the difference is the point and it has to be visible. */
    var onFile = (p.source && isDay(p.source.sessions)) ? p.source.sessions : days.length;
    var count = p.refused ? "not drawn · " + n(onFile, 0) + " on file" :
      sessions === null ? "no sessions" :
      n(sessions, 0) + (sessions === 1 ? " session" : " sessions") +
      (onFile ? " · " + n(onFile, 0) + " on file" : "");
    return '<div class="rangebar">' +
      '<label class="datewrap">from <input type="date" id="perf-from"' + attrs(r.from) + "></label>" +
      '<label class="datewrap">to <input type="date" id="perf-to"' + attrs(r.to) + "></label>" +
      '<span class="presets">' + preset(0, "everything") + preset(20, "last 20") +
      preset(60, "last 60") + preset(250, "last 250") + "</span>" +
      '<span class="right small muted">' + esc(count) + "</span></div>";
  }

  function isDay(v) { return typeof v === "number" && isFinite(v); }

  function wirePerf() {
    var f = document.getElementById("perf-from"), t = document.getElementById("perf-to");
    function apply() {
      var q = { source: S.query.source || "live" };
      if (f && f.value) q.from = f.value;
      if (t && t.value) q.to = t.value;
      if (S.query.subject) q.subject = S.query.subject;
      go("performance", q);
    }
    if (f) f.addEventListener("change", apply);
    if (t) t.addEventListener("change", apply);
    [].forEach.call(document.querySelectorAll("[data-preset]"), function (el) {
      el.addEventListener("click", function () {
        var count = parseInt(el.getAttribute("data-preset"), 10);
        var days = (PERF.data && PERF.data.all_days) || [];
        var q = { source: S.query.source || "live" };
        if (count && days.length) {
          q.from = days[Math.max(0, days.length - count)];
          q.to = days[days.length - 1];
        }
        if (S.query.subject) q.subject = S.query.subject;
        go("performance", q);
      });
    });
    [].forEach.call(document.querySelectorAll("[data-subject]"), function (el) {
      el.addEventListener("click", function () {
        var q = {};
        Object.keys(S.query).forEach(function (k) { q[k] = S.query[k]; });
        q.subject = el.getAttribute("data-subject");
        go("performance", q);
      });
    });
    [].forEach.call(document.querySelectorAll("[data-sort]"), function (el) {
      el.addEventListener("click", function () {
        var k = el.getAttribute("data-sort");
        if (S.sort.key === k) S.sort.dir = -S.sort.dir;
        else S.sort = { key: k, dir: (k === "label" || k === "id") ? 1 : -1 };
        render();
      });
    });
    [].forEach.call(document.querySelectorAll("[data-dsort]"), function (el) {
      el.addEventListener("click", function () {
        var k = el.getAttribute("data-dsort");
        if (S.dsort.key === k) S.dsort.dir = -S.dsort.dir;
        else S.dsort = { key: k, dir: k === "day" ? -1 : -1 };
        render();
      });
    });
  }

  function performanceScreen() {
    var p = PERF.data;
    var sub = "over a date range, what the account and every book made or lost";
    if (PERF.error) {
      return head("Performance", sub, "") +
        '<div class="err">The page cannot read the performance figures from its own server: ' +
        esc(PERF.error) + ". Nothing is drawn rather than a number from an older read.</div>";
    }
    if (!p) return head("Performance", sub, "") + '<div class="gaps">reading the figures…</div>';
    return PerfView.screen(p, {
      renderWidget: renderWidget, query: S.query, go: go,
      perfUrl: perfUrl, setScrub: setScrub, rangeBar: rangeBar(p)
    });
  }

  /* ------------------------------------------------------------------ boot */
  function render() {
    if (S.error) {
      document.getElementById("screen").innerHTML =
        '<div class="err">The page cannot read the snapshot from its own server: ' +
        esc(S.error) + ". The last figures it did show are gone; nothing is shown rather than a stale " +
        "number presented as current.</div>";
      return;
    }
    if (!S.snap) {
      document.getElementById("screen").innerHTML = '<div class="gaps">reading the snapshot…</div>';
      return;
    }
    renderTopbar();
    renderBanner();
    renderTabs();
    renderFooter();
    document.getElementById("screen").innerHTML =
      S.route === "stock" ? stock() : S.route === "system" ? system()
        : S.route === "performance" ? performanceScreen() : dashboard();
    if (S.route === "performance") {
      wirePerf();
      if (window.PerfView) PerfView.mount();
      Charts.mount();
      loadPerf(false);
    }
  }

  function route() {
    var h = (location.hash || "").replace(/^#\/?/, "");
    var qi = h.indexOf("?");
    var path = qi < 0 ? h : h.slice(0, qi);
    var qs = qi < 0 ? "" : h.slice(qi + 1);
    S.query = {};
    qs.split("&").forEach(function (kv) {
      if (!kv) return;
      var i = kv.indexOf("=");
      var k = i < 0 ? kv : kv.slice(0, i);
      var v = i < 0 ? "" : kv.slice(i + 1);
      S.query[decodeURIComponent(k)] = decodeURIComponent(v);
    });
    S.route = (path === "stock" || path === "system" || path === "performance")
      ? path : "dashboard";
  }

  function go(route, query) {
    var parts = [];
    Object.keys(query || {}).forEach(function (k) {
      if (query[k] !== "" && query[k] !== null && query[k] !== undefined) {
        parts.push(encodeURIComponent(k) + "=" + encodeURIComponent(query[k]));
      }
    });
    location.hash = "#/" + route + (parts.length ? "?" + parts.join("&") : "");
  }

  function poll() {
    fetch("/api/snapshot", { cache: "no-store" })
      .then(function (r) {
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      })
      .then(function (snap) {
        if (snap && snap.error) throw new Error(snap.error);
        S.snap = snap;
        S.error = null;
        render();
        if (S.route === "performance") loadPerf(true);
        if (S.timer) clearTimeout(S.timer);
        S.timer = setTimeout(poll, snap.poll_ms || 5000);
      })
      .catch(function (e) {
        S.error = e.message;
        render();
        if (S.timer) clearTimeout(S.timer);
        S.timer = setTimeout(poll, 5000);
      });
  }

  window.addEventListener("hashchange", function () { route(); render(); });
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden) { if (S.timer) clearTimeout(S.timer); poll(); }
  });
  route();
  if (S.query.theme) applyTheme(S.query.theme, true);   // a link can carry the theme too
  poll();
})();
