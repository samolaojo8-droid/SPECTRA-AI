import numpy as np
from scripts import donchian_atr_breakout_backtest as exp

def rows(n=1100):
    out=[]; price=100.0
    for i in range(n):
        phase=i%80
        change=0.015*np.sin(i*.31) if phase<65 else (0.22 if phase<72 else -0.015*np.cos(i*.27))
        op=price; price=max(1.0,price+change)
        out.append({"time":1700000040+i*60,"open":op,"high":max(op,price)+.025,"low":min(op,price)-.025,"close":price})
    return out

def test_timestamp_schema_and_gap_validation():
    data=rows()
    payload={"timeframe":"1m","candles":[{"timestamp":r["time"],**{k:v for k,v in r.items() if k!="time"}} for r in data]}
    assert len(exp.validate_history(payload))==len(data)
    data.pop(20)
    try: exp.validate_history({"timeframe":"1m","candles":data})
    except ValueError as e: assert "Gapped" in str(e)
    else: raise AssertionError("gap accepted")

def test_future_rows_do_not_change_earlier_signals():
    data=rows(); before=exp.calculate_signals(data)
    changed=[dict(x) for x in data]
    for r in changed[900:]:
        for k in ("open","high","low","close"):r[k]+=500
    after=exp.calculate_signals(changed)
    assert [(x["signal_index"],x["direction"]) for x in before if x["signal_index"]<900]==[(x["signal_index"],x["direction"]) for x in after if x["signal_index"]<900]

def test_expiry_classification_and_period_boundaries():
    data=rows()
    sig=[{"signal_index":760,"signal_time":data[760]["time"],"direction":"BUY"},{"signal_index":767,"signal_time":data[767]["time"],"direction":"SELL"},{"signal_index":1096,"signal_time":data[1096]["time"],"direction":"BUY"}]
    assert exp.evaluate_period(data,sig,100,770)["paired_signals"]==1
    assert exp.evaluate_period(data,sig,770,len(data))["paired_signals"]==1
    assert exp.classify("BUY",10,11)=="WIN"
    assert exp.classify("SELL",10,11)=="LOSS"
    assert exp.classify("BUY",10,10)=="PUSH"

def test_minimum_history_gate():
    try: exp.evaluate_asset({"timeframe":"1m","candles":rows(500)},1000)
    except ValueError as e: assert "at least 1000" in str(e)
    else: raise AssertionError("short history accepted")
