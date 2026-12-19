"""B2 (SPEC §11.5): the seal is one file at the data root. `trades_sample pick` reads the store, so
it must hold the sealed days back without being told where the seal is."""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import holdout, trades_sample  # noqa: E402


def test_pick_holds_back_the_days_the_store_seal_holds_back(tmp_path):
    store = tmp_path / "store"
    store.mkdir()
    days = ["2025-12-%02d" % d for d in range(1, 13)] + ["2025-12-15", "2025-12-16"]
    (store / "days.json").write_text(json.dumps(days))
    (store / holdout.SEAL_NAME).write_text(json.dumps({"holdout_start": "2025-12-12",
                                                        "rules_sha256": "0" * 64}))
    out = tmp_path / "out"
    trades_sample.main(["pick", "--store", str(store), "--out", str(out), "--n", "50"])
    picked = json.load(open(out / "trades-sample-days.json"))
    assert picked, "nothing was picked"
    assert all(d < "2025-12-12" for d in picked), picked
