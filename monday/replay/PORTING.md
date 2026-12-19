
## Where the port stands

19 of the 20 scenarios pass against the Monday engine, run by
`python3 -m monday.replay.port_scenarios --run`, which writes `out/port_scenarios.json`. Each one
is re-expressed in Monday's own events, not adapted from Friday's state.

The twentieth, `shadow_exit_quote_gate`, fails and names a defect: `monday/shadow.py::_valid_mark`
judges a quote by spread alone, so a crossed quote (bid above ask) reads as a negative spread
inside the cap and is stamped `quote_valid: True`. The engine's own `signals.quote_check` refuses
the same quote as `crossed_quote`. The shadow therefore exits a leg at a bid above the ask and
calls it valid, which flatters the shadow's exits against the books they are compared with. The
fix is theirs; the scenario stays red until it lands.

Two things the port found in the engine on the way, both since fixed by the live builder: B's
runner could never exit on EMA9, VWAP or the entry stop because `halves[2].at_target` was never
set, and `_record_fill` could record the same order twice across reconciles, inflating the
quantity and the weighted entry price.

The deployment cap needed a note too: at two slots and 20% size it does not bind at entry prices.
It bites only once an open position has appreciated enough that its marked value plus the next
20% would pass 40%. The port raises slots to three and pushes two winners past 20% each to put
the guard under test.
