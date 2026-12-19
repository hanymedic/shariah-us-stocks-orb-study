/* The running-total sparkline, checked without a browser.
 *
 * The card drew the series at equal spacing per point, so the 11:42 -> 16:00 close (four hours
 * eighteen) took the same width as a twenty-minute step and the line ended in a vertical spike at
 * the right edge. The x axis now follows the clock when the caller supplies the times.
 *
 *     node tests/spark_check.js
 */
"use strict";
const path = require("path");
const fs = require("fs");
const assert = require("assert");

global.window = {};
require(path.join(__dirname, "..", "web", "charts.js"));
const Charts = global.window.Charts;
assert.strictEqual(typeof Charts.spark, "function", "Charts.spark is not exported");

const vals = [4.77, -25.06, 45.12, -0.39, 46.79, 59.92, 11.52, 53.01, 797.61];
const times = ["09:31", "09:50", "10:10", "10:30", "10:50", "11:10", "11:30", "11:42", "16:00"];

function points(svg) {
  const m = svg.match(/<polyline points="([^"]+)"/);
  assert.ok(m, "no polyline in the sparkline");
  return m[1].split(" ").map(function (s) {
    const q = s.split(",");
    return { x: Number(q[0]), y: Number(q[1]) };
  });
}

const byClock = points(Charts.spark(vals, { width: 400, height: 40, times: times }));
assert.ok(byClock[byClock.length - 1].x > 395, "the line does not reach the right edge: " + byClock[byClock.length - 1].x);
assert.ok(byClock[0].x < 5, "the line does not start at the left edge: " + byClock[0].x);
const closeGap = byClock[8].x - byClock[7].x;      // 11:42 -> 16:00, 258 minutes
const earlyGap = byClock[6].x - byClock[5].x;      // 11:10 -> 11:30, 20 minutes
assert.ok(closeGap > earlyGap * 5, "the close is not wider than a short step: " + closeGap + " vs " + earlyGap);

// without times the old equal-step spacing stands, for every other caller
const byIndex = points(Charts.spark(vals, { width: 400, height: 40 }));
const steps = byIndex.slice(1).map(function (p, i) { return p.x - byIndex[i].x; });
steps.forEach(function (s) {
  assert.ok(Math.abs(s - steps[0]) < 0.2, "equal steps became uneven without times: " + steps.join(","));
});

// two points in the same minute must not divide by zero
const same = points(Charts.spark([1, 2], { width: 400, height: 40, times: ["10:00", "10:00"] }));
assert.ok(same.every(function (p) { return isFinite(p.x) && isFinite(p.y); }), "a same-minute pair produced a non-finite point");

// the stroke keeps its width when the viewBox is stretched to the card
assert.ok(Charts.spark(vals, { width: 400, height: 40, times: times }).indexOf("non-scaling-stroke") > -1,
  "the polyline stroke will thicken when the chart is stretched");

// the card hands the clock to the chart and prints the last value under it
const app = fs.readFileSync(path.join(__dirname, "..", "web", "app.js"), "utf8");
assert.ok(/times: d\.series\.map/.test(app), "the books card does not pass the point times to the sparkline");
assert.ok(/moneySigned\(lastPoint\.total\)/.test(app), "the books card does not label the last value");

console.log("spark ok: clock spacing, last value labelled");
