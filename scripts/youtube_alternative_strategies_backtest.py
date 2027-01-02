"""Research-only backtests for three strategies reconstructed from supplied YouTube-summary screenshots.

Operational assumptions are explicit because the screenshots omit some exact settings:
- EMA/Stochastic: stochastic (14,3,3); crossover on signal candle; pullback touches EMA15 or EMA30 and closes back across EMA15.
- CCI: CCI(20), canonical default; bullish reversal is tested as described. Bearish mirror is exploratory, not confirmed by the screenshot.
- Triple RSI: RSI(5/14/21); all three above 50 and rising for BUY, below 50 and falling for SELL. This is a conservative operationalization, not a verified exact rule.
All signals use completed candles, enter next candle open, and settle at expiry candle close.
"""
from __future__ import annotations
import argparse, json, math
from pathlib import Path
import numpy as np
import pandas as pd

WARMUP=100
EXPIRIES=(1,2,3)
PAYOUTS=(70,80,90,95)

def validate(payload):
    if payload.get("timeframe")!="1m" or not isinstance(payload.get("candles"),list):
        raise ValueError("Expected 1m candles list")
    f=pd.DataFrame(payload["candles"]).copy()
    if "time" not in f and "timestamp" in f: f["time"]=f["timestamp"]
    cols=["time","open","high","low","close"]
    if not set(cols).issubset(f.columns) or len(f)<WARMUP+5: raise ValueError("Missing fields or insufficient history")
    for c in cols: f[c]=pd.to_numeric(f[c],errors="coerce")
    if not np.isfinite(f[cols].to_numpy()).all(): raise ValueError("Non-finite candle data")
    f["time"]=f["time"].astype("int64")
    if (f.time<=0).any() or (f.time%60!=0).any(): raise ValueError("Timestamps must align to minute boundaries")
    if f.time.duplicated().any() or not f.time.is_monotonic_increasing or (f.time.diff().dropna()!=60).any(): raise ValueError("Duplicate, unsorted or gapped candles")
    if (f[["open","high","low","close"]]<=0).any().any() or (f.high<f[["open","low","close"]].max(axis=1)).any() or (f.low>f[["open","high","close"]].min(axis=1)).any(): raise ValueError("Invalid OHLC")
    return f.reset_index(drop=True)

def rsi(s,n):
    d=s.diff(); g=d.clip(lower=0).ewm(alpha=1/n,adjust=False,min_periods=n).mean()
    l=(-d.clip(upper=0)).ewm(alpha=1/n,adjust=False,min_periods=n).mean()
    z=100-100/(1+g/l.replace(0,np.nan))
    z=z.mask((l==0)&(g>0),100).mask((g==0)&(l>0),0).mask((g==0)&(l==0),50)
    return z

def indicators(f):
    c=f.close; out=pd.DataFrame(index=f.index)
    for n in (15,30,60): out[f"ema{n}"]=c.ewm(span=n,adjust=False).mean()
    # Stochastic fast %K smoothed to slow %K, then %D: (14,3,3).
    lo=f.low.rolling(14,min_periods=14).min(); hi=f.high.rolling(14,min_periods=14).max()
    fast=100*(c-lo)/(hi-lo).replace(0,np.nan)
    out["stoch_k"]=fast.rolling(3,min_periods=3).mean()
    out["stoch_d"]=out.stoch_k.rolling(3,min_periods=3).mean()
    for n in (5,14,21): out[f"rsi{n}"]=rsi(c,n)
    tp=(f.high+f.low+c)/3; sma=tp.rolling(20,min_periods=20).mean()
    mad=tp.rolling(20,min_periods=20).apply(lambda x: np.mean(np.abs(x-np.mean(x))),raw=True)
    out["cci"]=(tp-sma)/(0.015*mad.replace(0,np.nan))
    return out

def signals(f,ind):
    e15,e30,e60=(ind[f"ema{x}"] for x in (15,30,60))
    k,d=ind.stoch_k,ind.stoch_d
    uptrend=(e15>e30)&(e30>e60); downtrend=(e15<e30)&(e30<e60)
    # Touch of either fast/medium EMA in prior bar, then close back across EMA15.
    pull_buy=((f.low<=e15)|(f.low<=e30))&(f.close>e15)&(f.close>f.open)
    pull_sell=((f.high>=e15)|(f.high>=e30))&(f.close<e15)&(f.close<f.open)
    k_up=(k>d)&(k.shift(1)<=d.shift(1)); k_dn=(k<d)&(k.shift(1)>=d.shift(1))
    ema_buy=uptrend&pull_buy&k_up; ema_sell=downtrend&pull_sell&k_dn

    # CCI reversal around -100/+100. BUY is directly described; SELL is mirrored exploratory.
    cci=ind.cci
    cci_buy=(cci.shift(1)<=-100)&(cci>-100)
    cci_sell=(cci.shift(1)>=100)&(cci<100)
    # The summary says seek a trend + dip/reversal; use EMA15>EMA60 / inverse as transparent trend proxy.
    cci_buy &= e15>e60
    cci_sell &= e15<e60

    rsis=[ind[f"rsi{x}"] for x in (5,14,21)]
    rsi_buy=pd.concat([x>50 for x in rsis],axis=1).all(axis=1)&pd.concat([x>x.shift(1) for x in rsis],axis=1).all(axis=1)&(e15>e60)
    rsi_sell=pd.concat([x<50 for x in rsis],axis=1).all(axis=1)&pd.concat([x<x.shift(1) for x in rsis],axis=1).all(axis=1)&(e15<e60)
    return {
      "triple_ema_stochastic":np.where(ema_buy,"BUY",np.where(ema_sell,"SELL","")),
      "cci_reversal":np.where(cci_buy,"BUY",np.where(cci_sell,"SELL","")),
      "triple_rsi":np.where(rsi_buy,"BUY",np.where(rsi_sell,"SELL","")),
    }

def outcome(direction,entry,exitp):
    if entry==exitp:return "PUSH"
    return "WIN" if ((exitp>entry)==(direction=="BUY")) else "LOSS"

def summarize(trades):
    w=sum(t=="WIN" for t in trades); l=sum(t=="LOSS" for t in trades); p=sum(t=="PUSH" for t in trades); n=w+l
    return {"signals":len(trades),"wins":w,"losses":l,"pushes":p,"decisive_trades":n,
      "win_rate_excluding_pushes_percent":round(100*w/n,4) if n else None,
      "break_even_payout_percent":round(100*l/w,4) if w else None,
      "hypothetical_roi_percent_by_payout":{str(x):round((w*x-100*l)/n,4) if n else None for x in PAYOUTS}}

def eval_segment(f, sigs, start, end, stated_exp):
    # Outcomes must finish before segment boundary; next-bar-open entry.
    results={}
    counts={}
    for exp in sorted(set(EXPIRIES+(stated_exp,))):
        # Require both next-open entry and expiry close to remain inside this segment.
        valid=[i for i in range(max(start,WARMUP),min(end-exp,len(f)-exp)) if sigs[i]]
        ts=[]
        for i in valid:
            entry=float(f.open.iloc[i+1]); exitp=float(f.close.iloc[i+exp])
            ts.append(outcome(sigs[i],entry,exitp))
        counts[str(exp)]=len(valid)
        results[str(exp)]=summarize(ts)
    return {"candidate_signal_counts_by_expiry":counts,"expiration_results_minutes":results}

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--input-dir",required=True); ap.add_argument("--output",required=True); ap.add_argument("--minimum-candles",type=int,default=1000); a=ap.parse_args()
    assets=[]; rejected=[]
    for p in sorted(Path(a.input_dir).glob("*.json")):
      try:
        payload=json.loads(p.read_text(encoding="utf-8")); f=validate(payload)
        if len(f)<a.minimum_candles: raise ValueError(f"Only {len(f)} candles; minimum {a.minimum_candles}")
        ind=indicators(f); allsig=signals(f,ind); split=int(len(f)*.70); row={"symbol":payload.get("symbol",p.stem),"market":str(payload.get("market","UNKNOWN")).upper(),"candles":len(f),"split_timestamp":int(f.time.iloc[split])}
        for name,sig in allsig.items():
          stated={"triple_ema_stochastic":3,"cci_reversal":1,"triple_rsi":2}[name]
          row[name]={"development":eval_segment(f,sig, WARMUP,split,stated),"unseen_holdout":eval_segment(f,sig,split,len(f),stated)}
        assets.append(row)
      except (ValueError,KeyError,json.JSONDecodeError) as e: rejected.append({"file":p.name,"reason":str(e)})
    summary={}
    for name,stated in (("triple_ema_stochastic",3),("cci_reversal",1),("triple_rsi",2)):
      summary[name]={}
      for period in ("development","unseen_holdout"):
        summary[name][period]={}
        for exp in sorted(set(EXPIRIES+(stated,))):
          agg=[]
          for asset in assets:
            m=asset[name][period]["expiration_results_minutes"][str(exp)]
            agg.extend(["WIN"]*m["wins"]+["LOSS"]*m["losses"]+["PUSH"]*m["pushes"])
          summary[name][period][str(exp)] = summarize(agg)
    report={"application":"SPECTRA-AI","experiment":"three_youtube_reconstructed_strategies","assets_processed":len(assets),"assets_rejected":len(rejected),"total_candles":sum(x["candles"] for x in assets),"split":"chronological 70/30 per asset; no signal outcome crosses split","aggregate_results":summary,"asset_results":assets,"rejected_assets":rejected,
      "fixed_operational_assumptions":{"timeframe":"1m","triple_ema_stochastic":{"ema":[15,30,60],"stochastic":[14,3,3],"entry":"trend stack + pullback touch EMA15/30 + bullish/bearish close back across EMA15 + K/D crossover on signal candle","stated_expiry_minutes":3},"cci_reversal":{"cci_period":20,"entry":"CCI crosses back above -100 in EMA15>EMA60 context; mirrored bearish +100 cross is exploratory, not established by screenshot","stated_expiry_minutes":1},"triple_rsi":{"periods":[5,14,21],"levels":[80,50,20],"operational_entry":"all three RSI above 50 and rising for BUY; all below 50 and falling for SELL, plus EMA15/60 trend alignment","stated_expiry_minutes":2}},
      "limitations":["Screenshots are AI-generated summaries, not full transcripts; exact rules may differ.","Stochastic parameters (14,3,3), CCI period 20, CCI bearish mirror, and triple-RSI entry alignment are explicit assumptions, not verified creator instructions.","OHLC proxy: completed signal candle, entry next candle open, expiry candle close.","No historical payout, settlement rules, latency, slippage or execution data.","Signals overlap and cross-asset observations are correlated; confidence intervals are descriptive only."],
      "research_only":True,"trading_enabled":False,"orders_placed":False}
    out=Path(a.output); out.parent.mkdir(parents=True,exist_ok=True); out.write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(f"Assets {len(assets)} | rejected {len(rejected)} | candles {report['total_candles']}")
    for name,period in [(n,"unseen_holdout") for n in summary]:
      print(name)
      for exp,m in summary[name][period].items(): print(f"  {exp}m: signals={m['signals']} W/L/P={m['wins']}/{m['losses']}/{m['pushes']} win_rate={m['win_rate_excluding_pushes_percent']}% BE_payout={m['break_even_payout_percent']}% ROI90={m['hypothetical_roi_percent_by_payout']['90']}%")
    print("Research only: true | Trading enabled: false | Orders placed: false")
if __name__=="__main__": main()
