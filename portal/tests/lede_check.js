/* The lede sentence, checked without a browser.
 *
 * The page's first line said "V3 leads at +$311 (null)" on a live session with one day in it: a
 * book can have a total and no percentage, and the percentage was concatenated unconditionally.
 * This loads the real perf-view.js, calls the real builder, and fails on a placeholder.
 *
 *     node tests/lede_check.js
 */
"use strict";
const path = require("path");
const assert = require("assert");

global.window = { innerWidth: 1200 };
global.document = { documentElement: { getAttribute: function () { return "light"; } } };
require(path.join(__dirname, "..", "web", "perf-view.js"));

const lede = global.window.PerfView.lede;
assert.strictEqual(typeof lede, "function", "PerfView.lede is not exported");

// a total and no percentage: the sentence must have no parenthetical at all
const noPct = lede([{ label: "V3", pnl: 311, pct: null, rank: null, tied: false }], "2026-12-14");
assert.strictEqual(noPct, "At 2026-12-14, V3 leads at +$311.");
assert.ok(noPct.indexOf("null") === -1, "the lede contains null: " + noPct);
assert.ok(noPct.indexOf("(") === -1, "the lede has an empty parenthetical: " + noPct);

// with a percentage it is there
const withPct = lede([{ label: "V3", pnl: 311, pct: 1.2, rank: 1, tied: false }], "2026-12-14");
assert.strictEqual(withPct, "At 2026-12-14, V3 leads at +$311 (+1.20%).");

// tied rows say how many share the rank, in the singular when it is one
const tiedOne = lede([{ label: "V3", pnl: 311, pct: 1.2, rank: 1, tied: true },
                      { label: "V4", pnl: 300, pct: 1.1, rank: 1, tied: true }], "2026-12-14");
assert.ok(tiedOne.indexOf("inside the 95% band of 1 other.") > -1, tiedOne);

// nothing to report is a sentence, not a placeholder
assert.strictEqual(lede([], "2026-12-14"), "No figure to report at this date.");
assert.strictEqual(lede([{ label: "V3", pnl: null, pct: null }], "2026-12-14"),
                   "No figure to report at this date.");

// the opened-holdout notice: absent when the holdout is intact, stated when it is not
const notice = global.window.PerfView.openedNotice;
assert.strictEqual(typeof notice, "function", "PerfView.openedNotice is not exported");
assert.strictEqual(notice(null), "");
assert.strictEqual(notice({ start: "2025-12-01", rules_final: true, unsealed: false }), "");
const opened = notice({ start: "2025-12-01", rules_final: true, unsealed: true, compared: true,
                        unseals: [{ at: "2026-12-12T03:00:00Z", reason: "rules frozen" }] });
assert.ok(opened.indexOf("The holdout was opened") > -1, opened);
assert.ok(opened.indexOf("2026-12-12 03:00") > -1, "the unseal date is missing: " + opened);
assert.ok(opened.indexOf("T03:00:00Z") === -1,
          "the unseal date is a raw ISO string, not the header's stamp: " + opened);
assert.ok(opened.indexOf("rules frozen") > -1, "the unseal reason is missing: " + opened);
assert.ok(opened.indexOf("the one out-of-sample measurement this holdout can give") > -1, opened);
assert.ok(opened.indexOf("Any setting changed after that date") > -1, opened);
assert.ok(opened.indexOf("not an out-of-sample result") === -1,
          "the page still claims the number is not a test: " + opened);
assert.ok(opened.indexOf("1 unseal record") > -1 || opened.indexOf("records one opening") > -1,
          "the record count is missing: " + opened);

// The full sentence is only true when something compared the run's rules to the sealed ones.
const uncompared = notice({ start: "2025-12-01", rules_final: true, unsealed: true, compared: false,
                            sealed_at: "2026-12-01T14:02:00Z",
                            unseals: [{ at: "2026-12-12T03:00:00Z", reason: "rules frozen" }] });
assert.ok(uncompared.indexOf("the one out-of-sample measurement") === -1,
          "the page claims a measurement it did not verify: " + uncompared);
assert.ok(uncompared.indexOf("cannot tell from here whether the rules the run used") > -1, uncompared);

// No unseal record at all: no invented date, and no claim of one opening.
const noRecords = notice({ start: "2025-12-01", rules_final: true, unsealed: true, compared: false,
                           sealed_at: "2026-12-01T14:02:00Z", unseals: [] });
assert.ok(noRecords.indexOf("no record of the opening") > -1, noRecords);
assert.ok(noRecords.indexOf("2026-12-01") === -1,
          "the seal's recorded date is printed as the opening date: " + noRecords);
assert.ok(noRecords.indexOf("records one opening") === -1, noRecords);

// Two records: the count is the real one and neither reason is dropped.
const twoRecords = notice({ start: "2025-12-01", rules_final: true, unsealed: true, compared: false,
                            unseals: [{ at: "2026-12-12T03:00:00Z", reason: "a" },
                                      { at: "2026-12-13T03:00:00Z", reason: "b" }] });
assert.ok(twoRecords.indexOf("2 unseal records") > -1, twoRecords);
assert.ok(twoRecords.indexOf('"a"') > -1 && twoRecords.indexOf('"b"') > -1, twoRecords);

// On the live source this is the forward test, not the measurement.
const live = notice({ start: "2025-12-01", rules_final: true, unsealed: true, compared: true,
                      unseals: [{ at: "2026-12-12T03:00:00Z", reason: "rules frozen" }] }, true);
assert.ok(live.indexOf("This is the live forward test, not the measurement") > -1, live);

// the notice has to be wired into the page, not merely callable. Deleting the call from screen()
// once left every test green while the page stopped showing the opened state: the unit was tested,
// the wiring was not. This renders a real payload through screen() and looks for the block.
function payload(unsealed) {
  return {
    source: { id: "live", label: "LIVE SESSIONS",
              holdout: { start: "2025-12-01", rules_final: true, unsealed: unsealed,
                         compared: true, enforced: true,
                         sealed_at: "2026-12-12T02:00:00Z",
                         unseals: unsealed ? [{ at: "2026-12-12T03:00:00Z", reason: "rules frozen" }] : [] } },
    range: { from: "2025-12-01", to: "2025-12-12", sessions: 10, available_from: "2025-12-01",
             available_to: "2025-12-12", is_everything: true },
    subjects: [], all_days: [], selected: null,
    asof: { day: null, sessions: 0, of: 0, whole_range: false, rows: [] },
    screens: { performance: [] }, gaps: [], notes: []
  };
}
function render(p) {
  return global.window.PerfView.screen(p, { rangeBar: "", query: {}, go: function () {},
                                            renderWidget: function () { return ""; } });
}
const openedPage = render(payload(true));
assert.ok(openedPage.indexOf('id="holdout-opened"') > -1,
          "screen() does not render the opened-holdout notice: the call is missing from the page");
assert.ok(openedPage.indexOf("the one out-of-sample measurement this holdout can give") > -1,
          openedPage);
assert.ok(openedPage.indexOf("holdout opened — measured once") > -1,
          "the header still calls an opened holdout final: " + openedPage);
const intactPage = render(payload(false));
assert.ok(intactPage.indexOf("holdout-opened") === -1,
          "an intact holdout renders the opened notice: " + intactPage);
assert.ok(intactPage.indexOf("rules final") > -1,
          "an intact holdout no longer says the rules are final: " + intactPage);

console.log("lede ok: " + noPct);
