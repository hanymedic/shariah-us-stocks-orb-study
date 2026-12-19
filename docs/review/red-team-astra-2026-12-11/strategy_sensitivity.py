"""Deterministic payoff sensitivity, NOT market backtest.
Rules sourced from v01-spec-2026-12-11.pdf.
No external connections, broker interactions or price-history reads.
"""
import csv
from pathlib import Path
OUT=Path(__file__).parent
CAPITAL=100_000.0
POSITION_WEIGHT=0.20
STOP=0.0065
TARGET=0.0130
NOTIONAL=CAPITAL*POSITION_WEIGHT
P=[0.30,0.35,0.36,0.40,0.45,0.50,0.55,0.60]
FRICTION=[0.0005,0.0010,0.0020,0.0035,0.0050]
rows=[]
for cost in FRICTION:
    gain=NOTIONAL*(TARGET-cost)
    loss=NOTIONAL*(STOP+cost)
    breakeven=loss/(gain+loss)
    for p in P:
        exp=p*gain-(1-p)*loss
        rows.append({'win_rate_pct':p*100,'roundtrip_cost_bps':cost*10_000,
                     'net_win_usd':round(gain,2),'net_loss_usd':round(-loss,2),
                     'breakeven_winrate_pct':round(breakeven*100,3),
                     'expectancy_usd_per_trade':round(exp,2),
                     'expectancy_bps_on_equity':round(exp/CAPITAL*10000,4)})
with open(OUT/'strategy_sensitivity.csv','w',newline='') as f:
    w=csv.DictWriter(f,fieldnames=rows[0]); w.writeheader(); w.writerows(rows)
exit_rows=[]
for pct in [-0.65,0.0,0.50,1.3,2.0,3.0]:
    a=NOTIONAL*TARGET
    b=NOTIONAL*(TARGET/2+(pct/100)/2)
    exit_rows.append({'runner_exit_pct_from_entry':pct,
                      'account_A_gross_usd':round(a,2),
                      'account_B_gross_usd':round(b,2),
                      'B_minus_A_usd':round(b-a,2),
                      'condition':'Target 1.30% already hit; hypothetical runner exit, before costs'})
with open(OUT/'paired_exit_payoffs.csv','w',newline='') as f:
    w=csv.DictWriter(f,fieldnames=exit_rows[0]); w.writeheader(); w.writerows(exit_rows)
# 18 assertions checking mechanics and insights of the payoff model itself; not live strategy execution.
checks={
 'position_20pct': NOTIONAL==20000,
 'planned_loss_130': abs(NOTIONAL*STOP-130)<1e-9,
 'planned_gain_260': abs(NOTIONAL*TARGET-260)<1e-9,
 'target_R_2': abs(TARGET/STOP-2)<1e-9,
 'gross_break_even_one_third': abs(STOP/(TARGET+STOP)-1/3)<1e-9,
 'break_even_5bps': abs((STOP+0.0005)/(TARGET+STOP)-0.358974358974)<1e-9,
 'break_even_35bps': abs((STOP+0.0035)/(TARGET+STOP)-0.512820512821)<1e-9,
 'at_40pct_win_5bps_positive': rows[3]['expectancy_usd_per_trade']==16,
 'at_40pct_win_20bps_negative': rows[2*len(P)+3]['expectancy_usd_per_trade']==-14,
 'at_40pct_win_35bps_negative': rows[3*len(P)+3]['expectancy_usd_per_trade']==-44,
 'A_proceeds_win_260': all(a['account_A_gross_usd']==260 for a in exit_rows),
 'B_runner_0_yields_half_A': exit_rows[1]['account_B_gross_usd']==130,
 'B_runner_0_behind_A': exit_rows[1]['B_minus_A_usd']==-130,
 'B_runner_1p3_equals_A': exit_rows[3]['B_minus_A_usd']==0,
 'B_runner_2_outperforms_A': exit_rows[4]['B_minus_A_usd']==70,
 'B_runner_3_outperforms_A': exit_rows[5]['B_minus_A_usd']==170,
 'two_at_stop_loss_260': 2*NOTIONAL*STOP==260,
 'two_at_target_profit_520': 2*NOTIONAL*TARGET==520,
}
for name, val in checks.items():
    assert val,name
print(f'PASS {len(checks)}/{len(checks)} payoff-model checks; output two CSVs. Not historical backtest.')
