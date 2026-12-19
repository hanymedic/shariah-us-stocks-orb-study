#!/usr/bin/env python3
"""Offline adversarial trading-logic diagnostics: no broker, no actual market backtest.
Reads Friday artefacts from the provided archive extracted in the same directory.
All price-path and friction cases below are explicitly hypothetical.
"""
import csv, json, math
from pathlib import Path
ROOT=Path(__file__).resolve().parent
SESSION=ROOT/'PAPER-TRADING-2026-12-11'/'05-Friday-Session'/'Paper-Session-2026-12-11-audited'
D=json.loads((SESSION/'reports'/'summary.json').read_text())
entries=[json.loads(l) for l in (SESSION/'log'/'decisions.jsonl').open() if '"kind":"entry"' in l]
rejects=[json.loads(l) for l in (SESSION/'log'/'rejections.jsonl').open() if '"failed"' in l]
results=[]
def prove(key,condition,observed,interpretation,kind):
    assert condition, f'FAIL {key}: {observed}'
    results.append({'id':key,'status':'PASS','evidence_type':kind,'observed':observed,'conclusion':interpretation})

def breakeven(stop=0.0065,target=0.0130,roundtrip_cost=0):
    return (stop+roundtrip_cost)/(target+stop)

# Facts from recorded Friday (IEX/10-stock sample, not SIP 100-stock Monday agent).
prove('F1_friday_entries',len(entries)==4,f'{len(entries)} Friday entries','Archive holds four entry decisions only; no historical edge inferred.','archived_fact')
extensions=[{'symbol':r['symbol'],'extension_pct':round((r['decision_price']/r['orh']-1)*100,4),'rel_strength_pp':r['rel_strength'],'spread_pct':r['spread_pct'],'time_et':r['ts_et']} for r in entries]
avgo=next(x for x in extensions if x['symbol']=='AVGO')
prove('F2_avgo_extension',3.8<avgo['extension_pct']<4.0, avgo,
      'A 7/7 entry occurred nearly 3.9% beyond the opening-range high. This is not proof it was bad.','archived_fact')
prove('F3_spread_accepted',next(x for x in extensions if x['symbol']=='MSFT')['spread_pct']>0.2,
      next(x for x in extensions if x['symbol']=='MSFT'),
      'A spread above 0.20% was accepted within the current 0.30% ceiling.','archived_fact')
prove('F4_source_rejections',len(rejects)==842,f'{len(rejects)} recorded rejection rows',
      'Rows are repeated minute/symbol checks, not 842 independent trades.','archived_fact')

N=len(rejects)
a=[int('c1' in row['failed']) for row in rejects]
b=[int('c6' in row['failed']) for row in rejects]
na=sum(a);nb=sum(b);nab=sum(x*y for x,y in zip(a,b))
phi=(nab*N-na*nb)/math.sqrt(na*(N-na)*nb*(N-nb))
prove('F5_c1_c6_corr',phi>0.70,
      {'n':N,'c1_failed':na,'c6_failed':nb,'both_failed':nab,'phi':round(phi,4)},
      'Opening-breakout and relative-strength failures co-occurred strongly on Friday. Association does not prove redundancy/forecastability.','archived_fact')

# Hypotheticals: math and counterexamples prove limitation, NOT win-rate or improvement.
prove('H1_gross_required_winrate',abs(breakeven()-1/3)<1e-10,
      {'gross_break_even_winrate_pct':round(breakeven()*100,2)},
      'The nominal 2:1 stop/target is 33.33% break-even before costs if all trades hit exactly one barrier.','hypothetical')
for cost_bps in [5,20,35]:
    rate=breakeven(roundtrip_cost=cost_bps/10000)
    prove(f'H2_costs_{cost_bps}bps',rate>1/3,
          {'roundtrip_cost_bps':cost_bps,'breakeven_winrate_pct':round(rate*100,2)},
          'Transaction friction pushes the required win-rate up (binary win/loss illustration only).','hypothetical')
ask,fill,stop,target=100.0,100.35,100*(1-.0065),100*(1+.013)
real_r=(target-fill)/(fill-stop)
prove('H3_ask_fill_skew',real_r<1,
      {'ask':ask,'fill':fill,'stop':stop,'target':target,'effective_R':round(real_r,3)},
      'An adverse fill changes a planned 2R setup to below 1R when levels stay anchored to decision ask.','hypothetical')
prove('H4_spread_stop_size',.30/.65>0.46,
      {'allowed_quote_spread_pct':0.30,'planned_stop_pct':0.65,'ratio':round(.30/.65,4)},
      'A full 0.30% spread is 46% of the nominal stop width; not equivalent to actual round-trip trading cost.','hypothetical')

stock,qqq=.10,-2.0
prove('H5_relative_weak_market',stock>qqq,
      {'stock_return_open_pct':stock,'qqq_return_open_pct':qqq,'relative_pp':stock-qqq},
      'Relative strength alone does not establish strength of the broad market. Other 6 gates still required.','hypothetical')
strong,market=2.01,2.00
prove('H6_tiny_relative_edge',strong>market,
      {'stock_return_open_pct':strong,'qqq_return_open_pct':market,'relative_pp':round(strong-market,3)},
      'The relative strength gate accepts even a +0.01 percentage-point margin.','hypothetical')

notional=20_000.0
runner_checks=[]
for runner_ret in [0.0,.005,.013,.02]:
    a=notional*.013
    bb=(notional/2)*.013+(notional/2)*runner_ret
    runner_checks.append({'runner_exit_pct':round(100*runner_ret,2),'A_profit_usd':round(a,2),'B_profit_usd':round(bb,2),'B_minus_A_usd':round(bb-a,2)})
prove('H7_runner_break_even',runner_checks[2]['B_minus_A_usd']==0 and runner_checks[0]['B_minus_A_usd']==-130,
      runner_checks,
      'Once 1.30% has been touched, B only beats A on the SAME ENTRY if the runner exits above +1.30% (before extra costs).','hypothetical')

prove('H8_correlated_exposure',abs(2*notional*.0065-260)<1e-8,
      {'two_positions_notional_usd':40_000,'planned_joint_stop_loss_usd':260},
      'Two fully correlated positions can hit planned stops together; actual gap/slippage may exceed this.','hypothetical')
prove('H9_late_entry_window',((15*60+50)-(15*60+29))==21,
      {'last_candidate_entry':'15:29 ET','forced_flat':'15:50 ET','time_remaining_min':21},
      'A very late new entry may have 21 minutes or less to reach the full target.','hypothetical')

# Evidence boundaries: impossible to backtest from four recorded trades.
prove('LIMIT_no_reliable_edge_test',len(entries)<30,
      {'historical_SIP_sessions_in_zip':0,'friday_records':len(entries),'Monday_SIP_engine_in_archive':False},
      'Not a genuine multi-session backtest; win rates, actual strategy edge, ATR and correlations cannot be established.','evidence_limit')

OUT=ROOT/'red_team_logic_test_results.json'
OUT.write_text(json.dumps({'summary':{'total':len(results),'passed':len(results),
                                 'archived_fact_count':sum(r['evidence_type']=='archived_fact' for r in results),
                                 'hypothetical_count':sum(r['evidence_type']=='hypothetical' for r in results),
                                 'limitation_count':sum(r['evidence_type']=='evidence_limit' for r in results)},
                           'results':results},ensure_ascii=False,indent=2)+'\n')
with (ROOT/'friday_entry_geometry.csv').open('w',newline='') as f:
    w=csv.DictWriter(f,fieldnames=extensions[0].keys());w.writeheader();w.writerows(extensions)
print(f'PASS {len(results)}/{len(results)} deterministic checks; {len(entries)} archived entries; phi(c1,c6)={phi:.3f}; synthetic mathematics is NOT a market backtest.')
