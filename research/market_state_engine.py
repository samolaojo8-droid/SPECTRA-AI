"""Research-only multi-dimensional market-state engine for SPECTRA-AI.

This is a market classifier/context layer, not a standalone buy/sell signal.
It describes trend, volatility, momentum, candle/structure quality and data
quality, then recommends which research strategy families are eligible to
evaluate. It never places orders and is not wired into production.
"""
from __future__ import annotations
import numpy as np
import pandas as pd

REQUIRED=("open","high","low","close")

def _rsi(close, period=14):
    d=close.diff()
    gain=d.clip(lower=0).ewm(alpha=1/period,adjust=False,min_periods=period).mean()
    loss=(-d.clip(upper=0)).ewm(alpha=1/period,adjust=False,min_periods=period).mean()
    rs=gain/loss.replace(0,np.nan)
    return (100-100/(1+rs)).mask((loss==0)&(gain>0),100).mask((gain==0)&(loss>0),0)

def _adx(frame, period=14):
    up=frame.high.diff(); down=-frame.low.diff()
    plus=up.where((up>down)&(up>0),0.0); minus=down.where((down>up)&(down>0),0.0)
    tr=pd.concat([frame.high-frame.low,(frame.high-frame.close.shift()).abs(),
                  (frame.low-frame.close.shift()).abs()],axis=1).max(axis=1)
    atr=tr.ewm(alpha=1/period,adjust=False,min_periods=period).mean()
    pdi=100*plus.ewm(alpha=1/period,adjust=False,min_periods=period).mean()/atr.replace(0,np.nan)
    mdi=100*minus.ewm(alpha=1/period,adjust=False,min_periods=period).mean()/atr.replace(0,np.nan)
    dx=100*(pdi-mdi).abs()/(pdi+mdi).replace(0,np.nan)
    return dx.ewm(alpha=1/period,adjust=False,min_periods=period).mean(),pdi,mdi,atr

def analyze_market_state(candles: pd.DataFrame) -> dict:
    """Return latest fully closed candle's multidimensional market state."""
    missing=set(REQUIRED)-set(candles.columns)
    if missing: raise ValueError(f"Missing OHLC columns: {sorted(missing)}")
    f=candles.copy().reset_index(drop=True)
    for col in REQUIRED: f[col]=pd.to_numeric(f[col],errors="coerce")
    if len(f)<250 or not np.isfinite(f[list(REQUIRED)].to_numpy()).all():
        raise ValueError("At least 250 valid finite OHLC candles are required")
    if (f[list(REQUIRED)]<=0).any().any() or (f.high<f[["open","low","close"]].max(axis=1)).any() or (f.low>f[["open","high","close"]].min(axis=1)).any():
        raise ValueError("Invalid OHLC geometry")
    close=f.close
    ema20=close.ewm(span=20,adjust=False).mean()
    ema50=close.ewm(span=50,adjust=False).mean()
    ema200=close.ewm(span=200,adjust=False).mean()
    adx,pdi,mdi,atr=_adx(f)
    rsi=_rsi(close)
    tr=pd.concat([f.high-f.low,(f.high-f.close.shift()).abs(),(f.low-f.close.shift()).abs()],axis=1).max(axis=1)
    atr_pct=100*atr/close
    atr_ref=atr_pct.rolling(100,min_periods=50).median()
    vol_ratio=atr_pct/atr_ref.replace(0,np.nan)
    # Kaufman-style directional efficiency: net movement / total path length.
    net=(close-close.shift(20)).abs()
    path=close.diff().abs().rolling(20,min_periods=20).sum()
    efficiency=net/path.replace(0,np.nan)
    candle_range=(f.high-f.low).replace(0,np.nan)
    body=(f.close-f.open).abs()/candle_range
    upper=(f.high-f[["open","close"]].max(axis=1))/candle_range
    lower=(f[["open","close"]].min(axis=1)-f.low)/candle_range
    # Swing structure uses confirmed rolling extrema, not unconfirmed future pivots.
    hh=f.high.rolling(5,min_periods=5).max()
    ll=f.low.rolling(5,min_periods=5).min()
    breakout_up=close>hh.shift(1)
    breakout_down=close<ll.shift(1)
    vals=lambda s: float(s.iloc[-1]) if pd.notna(s.iloc[-1]) else None
    e20,e50,e200=vals(ema20),vals(ema50),vals(ema200)
    a,r,vr,er=vals(adx),vals(rsi),vals(vol_ratio),vals(efficiency)
    if any(x is None for x in (e20,e50,a,r,vr,er)):
        raise ValueError("Insufficient valid indicator warmup")
    if close.iloc[-1]>e20>e50 and e50>e200: trend="strong_bullish_alignment"
    elif close.iloc[-1]<e20<e50 and e50<e200: trend="strong_bearish_alignment"
    elif e20>e50: trend="weak_bullish"
    elif e20<e50: trend="weak_bearish"
    else: trend="neutral"
    trend_strength="strong" if a>=25 and er>=0.30 else ("weak" if a<18 or er<0.20 else "moderate")
    volatility="high" if vr>=1.5 else ("low" if vr<=0.70 else "normal")
    momentum="bullish" if r>=55 else ("bearish" if r<=45 else "neutral")
    body_v, upper_v, lower_v = vals(body), vals(upper), vals(lower)
    if body_v is None or upper_v is None or lower_v is None:
        candle_quality="unclassified"
    else:
        candle_quality="directional" if body_v>=0.60 else ("wick_dominated" if max(upper_v,lower_v)>=0.55 else "mixed")
    structure="breakout_up" if bool(breakout_up.iloc[-1]) else ("breakout_down" if bool(breakout_down.iloc[-1]) else "inside_recent_range")
    eligible=[]
    if trend in ("strong_bullish_alignment","strong_bearish_alignment") and a>=18 and volatility!="high":
        eligible.extend(["trend_pullback","triple_ema_stochastic"])
    if structure in ("breakout_up","breakout_down") and volatility in ("normal","high"):
        eligible.extend(["breakout_retest","donchian_atr_breakout"])
    if trend=="neutral" and a<20 and volatility=="normal":
        eligible.extend(["range_reversion","cci_reversal"])
    if momentum in ("bullish","bearish") and trend_strength in ("moderate","strong"):
        eligible.extend(["triple_rsi","volatility_momentum","price_action_momentum"])
    if not eligible: eligible=["WAIT_FOR_CLEARER_REGIME"]
    return {
      "engine":"market_state_context_v1","signal_generated":False,"order_authorized":False,
      "trend":{"classification":trend,"strength":trend_strength,"ema20":e20,"ema50":e50,"ema200":e200,"adx14":a,"directional_efficiency_20":er},
      "volatility":{"classification":volatility,"atr_percent":vals(atr_pct),"atr_percent_vs_100bar_median":vr},
      "momentum":{"classification":momentum,"rsi14":r},
      "price_action":{"candle_quality":candle_quality,"body_to_range":vals(body),"upper_wick_to_range":vals(upper),"lower_wick_to_range":vals(lower),"structure":structure},
      "eligible_research_families":sorted(set(eligible)),
      "interpretation":"Context and strategy-routing hints only. Eligibility is not a trade signal; each strategy must independently pass its own entry rules and validation.",
      "research_only":True,"trading_enabled":False
    }
