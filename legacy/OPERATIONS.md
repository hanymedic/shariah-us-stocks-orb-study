# Operations

Running a paper session with this engine. Paper only: the trading endpoint is hard-coded to `https://paper-api.alpaca.markets`.

## 1. Prepare a session directory

```bash
export PT_HOME=$PWD/sessions/2026-12-14
mkdir -p $PT_HOME/log
cp engine/config.json $PT_HOME/
```

Credentials go in `$PT_HOME/creds.json`. **Never commit this file**; `.gitignore` already excludes it.

```json
{"username": "<paper key id>", "password": "<paper secret>"}
```

Edit `$PT_HOME/config.json` before the open:

| Key | Set to |
|---|---|
| `watchlist` | the names to score, e.g. from `universe/universe_v02_top100.csv` |
| `data_feed` | `sip` once the Algo Trader Plus subscription is active, else `iex` |
| `flat_by`, `entry_window_start`, `entry_window_end` | leave at 15:50, 09:39, 15:30 unless the rules change |

## 2. Schedule one cycle a minute

```cron
# m h dom mon dow   (the server clock in America/New_York)
* 9-15 * * 1-5  cd /opt/paper-trading-orb/engine && PT_HOME=/opt/sessions/current python3 engine.py >> /opt/sessions/current/cron.out 2>&1
0 16   * * 1-5  cd /opt/paper-trading-orb/engine && PT_HOME=/opt/sessions/current python3 engine.py >> /opt/sessions/current/cron.out 2>&1
```

Some things to know about how the engine behaves on this schedule:
- **Overlapping starts:** a second start while one is still running exits at once and notes it in `lock_skips.log`.
- **Before the open:** the engine reconciles and marks, but does not enter.
- **Volume baseline:** the first cycle of the day builds it (20 sessions × every name); with 100+ names that takes a while. Run one cycle at about 09:25 so the 09:39 cycle does not pay for it.

## 3. During the session

```bash
python3 engine/engine.py verify --log $PT_HOME/log          # at any time; exit code 2 if broken
tail -f $PT_HOME/log/decisions.jsonl
grep -c bars_page_failed $PT_HOME/log/system.jsonl          # should be 0
grep -c '"data_stale"' $PT_HOME/log/rejections.jsonl        # names refused for stale candles
```

| What you see | What it means and what to do |
|---|---|
| `bars_page_failed` | a bars page failed. The names it would have carried are refused as `data_stale`; nothing trades on old candles. If it repeats, check the data subscription. |
| `order_status_unavailable` | the broker did not answer a status read. The order stays pending and is read again next cycle. |
| `cancel_unconfirmed` | a cancel was not confirmed within about 6 s. The order stays pending. Check it in the Alpaca dashboard. |
| `cycle_error` | the cycle raised. The traceback is in `system.jsonl`; the next start runs normally. |
| halted in `state.json` | the daily stop fired. No entries for the rest of the day. |

## 4. After the close

```bash
python3 engine/engine.py verify --log $PT_HOME/log
python3 engine/report.py --home $PT_HOME --out $PT_HOME/reports
```

Then commit the session directory, without `creds.json`, `engine.lock` or `vol_base.json`; `.gitignore` excludes them. The log is append-only: never edit a record. A correction is a new record that names the one it corrects, as on 11 Dec 13:34 ET (`no_reentry_removed_invalid_stop`).

## 5. Changing the code

Any new code path gets a replay scenario in `engine/harness/` first. Then all three of these must pass:

```bash
python3 -m pytest
python3 engine/harness/run_all.py
python3 engine/engine.py verify --log sessions/2026-12-11/log
```

During a session, a code change is itself logged in `system.jsonl` with the engine's sha256 before and after, as the 11 Dec session did.
