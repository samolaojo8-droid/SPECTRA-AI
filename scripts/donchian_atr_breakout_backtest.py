"""Research-only Donchian/ATR/ADX volatility breakout backtest."""
from __future__ import annotations
import argparse, json, math, sys
from pathlib import Path
from typing import Any
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path: sys.path.insert(0,str(ROOT))
WARMUP=100
EXPIRIES=(1,2,3)
PAYOUTS=(70,80,90,95)

def validate_history(payload:dict[str,Any])->list[dict[str,Any]]:
    if not isinstance(payload,dict) or payload.get("timeframe")!="1m": raise ValueError("Input must contain 1-minute candles.")
    source=payload.get("candles")
    if not isinstance(source,list) or len(source)<400: raise ValueError("At least 400 candles are required.")
    rows=[]
    for raw in source:
        if not isinstance(raw,dict): raise ValueError("Invalid candle row.")
        key="time" if "time" in raw else "timestamp"
        try:
            row={k:float(raw[k]) for k in ("open","high","low","close")}
            row["time"]=int(float(raw[key]))
        except (KeyError,TypeError,ValueError,OverflowError) as exc: raise ValueError("Invalid candle fields.") from exc
        if any(not math.isfinite(row[k]) or row[k]<=0 for k in ("open","high","low","close")): raise ValueError("Prices must be finite and positive.")
        if row["time"]<=0 or row["time"]%60: raise ValueError("Timestamps must align to minute boundaries.")
        if row["high"]<max(row["open"],row["close"],row["low"]) or row["low"]>min(row["open"],row["close"],row["high"]): raise ValueError("Invalid OHLC range.")
        rows.append(row)
    ts=[r["time"] for r in rows]
    if ts!=sorted(ts) or len(ts)!=len(set(ts)): raise ValueError("Timestamps must be unique and ascending.")
    if any(b-a!=60 for a,b in zip(ts,ts[1:])): raise ValueError("Gapped history is not eligible.")
    return rows

def build_indicators(rows):
    f=pd.DataFrame(rows); pc=f.close.shift(1)
    tr=pd.concat([f.high-f.low,(f.high-pc).abs(),(f.low-pc).abs()],axis=1).max(axis=1)
    atr=tr.ewm(alpha=1/14,adjust=False,min_periods=14).mean()
    up=f.high.diff(); down=-f.low.diff()
    pdm=up.where((up>down)&(up>0),0.0); mdm=down.where((down>up)&(down>0),0.0)
    pdi=100*pdm.ewm(alpha=1/14,adjust=False,min_periods=14).mean()/atr.replace(0,np.nan)
    mdi=100*mdm.ewm(alpha=1/14,adjust=False,min_periods=14).mean()/atr.replace(0,np.nan)
    dx=100*(pdi-mdi).abs()/(pdi+mdi).replace(0,np.nan)
    f["atr"]=atr; f["atr_ref"]=atr.shift(1).rolling(20,min_periods=20).median()
    f["adx"]=dx.ewm(alpha=1/14,adjust=False,min_periods=14).mean()
    f["channel_high"]=f.high.shift(1).rolling(20,min_periods=20).max()
    f["channel_low"]=f.low.shift(1).rolling(20,min_periods=20).min()
    return f

def calculate_signals(rows):
    f=build_indicators(rows); out=[]
    for i in range(WARMUP,len(f)-max(EXPIRIES)):
        r=f.iloc[i]
        if not all(np.isfinite(float(r[k])) for k in ("atr","atr_ref","adx","channel_high","channel_low")): continue
        if r.atr<=r.atr_ref or r.adx<20: continue
        buy=r.close>r.channel_high; sell=r.close<r.channel_low
        if buy or sell:
            out.append({"signal_index":i,"signal_time":int(r.time),"direction":"BUY" if buy else "SELL","atr":float(r.atr),"adx":float(r.adx),"breakout_level":float(r.channel_high if buy else r.channel_low)})
    return out

def classify(direction,entry,exit_price):
    if entry==exit_price:return "PUSH"
    return "WIN" if ((exit_price>entry)==(direction=="BUY")) else "LOSS"

def summarize(trades):
    w=sum(t["outcome"]=="WIN" for t in trades); l=sum(t["outcome"]=="LOSS" for t in trades); p=sum(t["outcome"]=="PUSH" for t in trades); d=w+l
    return {"signals":len(trades),"wins":w,"losses":l,"pushes":p,"win_rate_excluding_pushes_percent":round(100*w/d,4) if d else None,"break_even_payout_percent":round(100*l/w,4) if w else None,"hypothetical_roi_percent_by_payout":{str(x):round((w*x-l*100)/d,4) if d else None for x in PAYOUTS}}

def evaluate_period(rows,signals,start,end):
    eligible=[s for s in signals if s["signal_index"]>=max(start,WARMUP) and s["signal_index"]+max(EXPIRIES)<end]
    results={}
    for exp in EXPIRIES:
        trades=[]
        for s in eligible:
            i=s["signal_index"]; entry=float(rows[i+1]["open"]); close=float(rows[i+exp]["close"])
            trades.append({**s,"entry_price":entry,"expiry_price":close,"outcome":classify(s["direction"],entry,close)})
        results[str(exp)]=summarize(trades)
    return {"paired_signals":len(eligible),"expiration_results_minutes":results}

def evaluate_asset(payload,minimum_candles=1000):
    rows=validate_history(payload)
    if len(rows)<minimum_candles: raise ValueError(f"History has {len(rows)} candles; at least {minimum_candles} are required.")
    split=int(len(rows)*.70); sig=calculate_signals(rows)
    return {"symbol":payload.get("symbol","UNKNOWN"),"market":str(payload.get("market","UNKNOWN")).upper(),"total_candles":len(rows),"split_timestamp":rows[split]["time"],"development":evaluate_period(rows,sig,WARMUP,split),"unseen_holdout":evaluate_period(rows,sig,split,len(rows))}

def aggregate(assets,period):
    result={"paired_signals":sum(a[period]["paired_signals"] for a in assets),"expiration_results_minutes":{}}
    for exp in EXPIRIES:
        trades=[]
        for a in assets:
            m=a[period]["expiration_results_minutes"][str(exp)]
            trades += [{"outcome":"WIN"}]*m["wins"]+[{"outcome":"LOSS"}]*m["losses"]+[{"outcome":"PUSH"}]*m["pushes"]
        result["expiration_results_minutes"][str(exp)]=summarize(trades)
    return result

def run_directory(directory:Path,minimum_candles=1000):
    assets=[]; rejected=[]
    for path in sorted(directory.glob("*.json")):
        try: assets.append(evaluate_asset(json.loads(path.read_text(encoding="utf-8")),minimum_candles))
        except (ValueError,json.JSONDecodeError) as exc: rejected.append({"file":path.name,"reason":str(exc)})
    return {"application":"SPECTRA-AI","experiment":"donchian_atr_adx_volatility_breakout","assets_processed":len(assets),"assets_rejected":len(rejected),"total_candles":sum(a["total_candles"] for a in assets),"minimum_candles_required":minimum_candles,"development":aggregate(assets,"development"),"unseen_holdout":aggregate(assets,"unseen_holdout"),"asset_results":assets,"rejected_assets":rejected,"fixed_parameters":{"timeframe":"1m","donchian_lookback":20,"atr_period":14,"atr_expansion":"current ATR > median of preceding 20 ATR values","adx_period":14,"minimum_adx":20,"expirations_minutes":list(EXPIRIES),"entry":"next candle open after completed breakout candle"},"holdout_used_for_tuning":False,"research_only":True,"trading_enabled":False,"orders_placed":False,"limitations":"Bar-based entry/expiry approximation; no intrabar path, latency, slippage, fees or historical payout. Cross-asset and overlapping outcomes are correlated."}

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument("--input-dir",required=True); p.add_argument("--minimum-candles",type=int,default=1000); p.add_argument("--output",default="artifacts/donchian-breakout/report.json"); a=p.parse_args()
    if a.minimum_candles<400:p.error("--minimum-candles must be at least 400.")
    report=run_directory(Path(a.input_dir),a.minimum_candles); out=Path(a.output); out.parent.mkdir(parents=True,exist_ok=True); out.write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(f"Assets processed: {report['assets_processed']} | rejected: {report['assets_rejected']}")
    print(f"Total candles: {report['total_candles']} | development signals: {report['development']['paired_signals']} | holdout signals: {report['unseen_holdout']['paired_signals']}")
    for exp,m in report["unseen_holdout"]["expiration_results_minutes"].items(): print(f"Holdout {exp}m: {m['signals']} signals | W/L/P {m['wins']}/{m['losses']}/{m['pushes']} | win rate {m['win_rate_excluding_pushes_percent']}")
    print("Research only: true | Trading enabled: false | Orders placed: false")
if __name__=="__main__": raise SystemExit(main())
