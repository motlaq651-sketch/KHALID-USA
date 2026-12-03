import streamlit as st
import yfinance as yf
import pandas as pd
import numpy as np
import requests
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from datetime import datetime, time as dtime
import pytz
import streamlit.components.v1 as components

try:
    from streamlit_autorefresh import st_autorefresh
    HAS_AUTOREFRESH = True
except ImportError:
    HAS_AUTOREFRESH = False

st.set_page_config(
    page_title="Pro Radar & Charting Platform",
    page_icon="📡",
    layout="wide",
    initial_sidebar_state="expanded"
)

st.markdown("""
<style>
.stApp { background-color: #070b14; color: #f8fafc; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; }
div[data-testid="stSidebar"] { background-color: #0b1120; border-right: 1px solid #1e293b; }
.main .block-container { padding-top: 1rem; padding-bottom: 2rem; max-width: 98%; }
div[data-testid="stMetric"] { background-color: #111827; border: 1px solid #1e293b; padding: 10px 12px; border-radius: 10px; text-align: center; }
div[data-testid="stMetricLabel"] { justify-content: center; color: #94a3b8 !important; font-size: 12px !important; }
div[data-testid="stMetricValue"] { color: #f8fafc !important; font-size: 18px !important; font-weight: bold !important; }
div[data-testid="stMetricDelta"] { justify-content: center; font-size: 11.5px !important; }
</style>
""", unsafe_allow_html=True)

BASE_WATCHLIST = [
    "OMH", "SOUN", "BBAI", "KULR", "GYGY", "DAIC", "LGCL",
    "VNRX", "BTCT", "SLGB", "DGNX", "EHGO", "MTEN", "WLDS", "TGHL", "DSY"
]

TIMEFRAME_LABELS = {
    "1m": "1 Minute (1m - Scalping)",
    "5m": "5 Minutes (5m - Day Trading)",
    "15m": "15 Minutes (15m - Structure)",
    "1h": "1 Hour (1h - Session Trend)"
}

if "float_cache" not in st.session_state:
    st.session_state.float_cache = {}
if "selected_symbol" not in st.session_state:
    st.session_state.selected_symbol = "OMH"
if "raw_market_data" not in st.session_state:
    st.session_state.raw_market_data = {}
if "last_fetch_key" not in st.session_state:
    st.session_state.last_fetch_key = None
if "last_refresh_tick" not in st.session_state:
    st.session_state.last_refresh_tick = -1
if "last_update_time" not in st.session_state:
    st.session_state.last_update_time = "--:--:--"
if "prev_signal_map" not in st.session_state:
    st.session_state.prev_signal_map = {}

def format_vol(num):
    num = float(num or 0)
    sign = "-" if num < 0 else ""
    num_abs = abs(num)
    if num_abs >= 1_000_000:
        return f"{sign}{num_abs/1_000_000:.2f}M"
    elif num_abs >= 1_000:
        return f"{sign}{num_abs/1_000:.1f}K"
    return f"{sign}{int(num_abs):,}"

def trigger_sound_alert(alert_type="buy"):
    if alert_type == "buy":
        notes = "[523.25, 659.25, 783.99, 1046.50, 783.99, 1046.50, 1318.51, 1567.98]"
        wave_type = "triangle"
        step_dur = 0.14
    else:
        notes = "[440.0, 554.37, 659.25, 554.37]"
        wave_type = "sine"
        step_dur = 0.18

    js = f"""<script>
    (function() {{
        try {{
            const ctx = new (window.AudioContext || window.webkitAudioContext)();
            const freqs = {notes};
            freqs.forEach((f, idx) => {{
                const osc = ctx.createOscillator();
                const gain = ctx.createGain();
                osc.type = '{wave_type}';
                const startT = ctx.currentTime + (idx * {step_dur});
                osc.frequency.setValueAtTime(f, startT);
                gain.gain.setValueAtTime(0.65, startT);
                gain.gain.exponentialRampToValueAtTime(0.008, startT + {step_dur} - 0.02);
                osc.connect(gain);
                gain.connect(ctx.destination);
                osc.start(startT);
                osc.stop(startT + {step_dur});
            }});
        }} catch(e) {{ console.log(e); }}
    }})();
    </script>"""
    components.html(js, height=0, width=0)

def get_riyadh_session_info(override_mode="AUTO"):
    tz = pytz.timezone('Asia/Riyadh')
    now_riyadh = datetime.now(tz)
    weekday = now_riyadh.weekday()
    time_dec = now_riyadh.hour + (now_riyadh.minute / 60.0)
    time_str = now_riyadh.strftime("%I:%M:%S %p")
    days_en = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    day_name = days_en[weekday]

    if override_mode != "AUTO":
        session_code = override_mode
    else:
        if (weekday == 5 and time_dec >= 4.0) or weekday == 6 or (weekday == 0 and time_dec < 12.0):
            session_code = "LIVE_MARKET"
            auto_note = " (Weekend - Shows Regular Session)"
        elif 12.0 <= time_dec < 17.5:
            session_code = "PRE_MARKET"
            auto_note = " (Auto)"
        elif 17.5 <= time_dec <= 23.999:
            session_code = "LIVE_MARKET"
            auto_note = " (Auto)"
        elif 0.0 <= time_dec < 4.0:
            session_code = "AFTER_HOURS"
            auto_note = " (Auto)"
        else:
            session_code = "LIVE_MARKET"
            auto_note = " (Market Closed - Shows Regular Session)"
    if override_mode != "AUTO":
        auto_note = " (Manual Filter Active)"

    if session_code == "PRE_MARKET":
        return {
            "code": "PRE_MARKET",
            "title": f"🌅 Pre-Market Filter (12:00 PM - 5:30 PM){auto_note}",
            "rule_desc": "Sorts stocks by Pre-Market Volume + Candle Volume Anomaly (RVol ≥ 1.8x) + Trading Above VWAP & EMA 9",
            "color": "#f59e0b",
            "min_candle_vol": 8000,
            "min_target_session_vol": 25000,
            "min_rvol": 1.8,
            "time_str": f"{day_name} {time_str}"
        }
    elif session_code == "AFTER_HOURS":
        return {
            "code": "AFTER_HOURS",
            "title": f"🌙 After-Hours Filter (12:00 AM - 4:00 AM){auto_note}",
            "rule_desc": "Sorts stocks by After-Hours Volume + Above VWAP & EMA 20 (0 Volume After-Hours excluded)",
            "color": "#818cf8",
            "min_candle_vol": 5000,
            "min_target_session_vol": 20000,
            "min_rvol": 1.5,
            "time_str": f"{day_name} {time_str}"
        }
    else:
        return {
            "code": "LIVE_MARKET",
            "title": f"🔥 Regular Market Filter (5:30 PM - 12:00 AM){auto_note}",
            "rule_desc": "Sorts stocks by Regular Market Vol (≥ 100K) + Candle Vol (≥ 40K) + EMA 9 > EMA 20 > VWAP & MACD Momentum",
            "color": "#10b981",
            "min_candle_vol": 40000,
            "min_target_session_vol": 100000,
            "min_rvol": 1.8,
            "time_str": f"{day_name} {time_str}"
        }

def discover_market_movers(min_p, max_p, max_float_m):
    discovered = []
    try:
        url = "https://scanner.tradingview.com/america/scan"
        payload = {
            "filter": [
                {"left": "close", "operation": "in_range", "right": [min_p, max_p]},
                {"left": "volume", "operation": "greater", "right": 50000},
                {"left": "exchange", "operation": "in_range", "right": ["AMEX", "NASDAQ", "NYSE"]},
                {"left": "is_primary", "operation": "equal", "right": True}
            ],
            "options": {"lang": "en"},
            "markets": ["america"],
            "symbols": {"query": {"types": ["stock"]}, "tickers": []},
            "columns": ["name", "close", "change", "volume", "relative_volume_10d_calc", "float_shares_outstanding"],
            "sort": {"sortBy": "relative_volume_10d_calc", "sortOrder": "desc"},
            "range": [0, 30]
        }
        resp = requests.post(url, json=payload, headers={"User-Agent": "Mozilla/5.0"}, timeout=5)
        if resp.status_code == 200:
            for item in resp.json().get("data", []):
                d = item.get("d", [])
                if len(d) >= 6:
                    sym = str(d[0])
                    if not sym.isalpha() or len(sym) > 5:
                        continue
                    fl_shares = d[5]
                    fl_m = round(fl_shares / 1e6, 2) if fl_shares and fl_shares > 0 else 8.5
                    if fl_m <= max_float_m:
                        st.session_state.float_cache[sym] = fl_m
                        discovered.append(sym)
                        if len(discovered) >= 12:
                            break
    except Exception:
        pass
    combined = []
    for s in discovered + BASE_WATCHLIST:
        if s not in combined:
            combined.append(s)
    return combined[:18]

def get_float_millions(symbol):
    if symbol in st.session_state.float_cache:
        return st.session_state.float_cache[symbol]
    try:
        info = yf.Ticker(symbol).info
        fl = info.get('floatShares') or info.get('sharesOutstanding')
        if fl and fl > 0:
            val = round(fl / 1e6, 2)
            st.session_state.float_cache[symbol] = val
            return val
    except Exception:
        pass
    st.session_state.float_cache[symbol] = 8.5
    return 8.5

def get_stock_data(symbol, interval):
    if interval == "1m":
        period = "5d"
    elif interval in ["5m", "15m"]:
        period = "10d"
    else:
        period = "2mo"
    try:
        df = yf.Ticker(symbol).history(period=period, interval=interval, prepost=True)
        if not df.empty and len(df) >= 20:
            return df.copy()
    except Exception:
        pass
    return pd.DataFrame()

def evaluate_stock_for_session(symbol, df_full, session_info):
    if df_full.empty or len(df_full) < 20:
        return None

    try:
        if df_full.index.tz is None:
            df_et = df_full.tz_localize('UTC').tz_convert('America/New_York')
        else:
            df_et = df_full.tz_convert('America/New_York')
    except Exception:
        df_et = df_full.copy()

    nonzero_df = df_et[df_et['Volume'] > 0]
    if nonzero_df.empty:
        return None

    latest_date = nonzero_df.index[-1].date()
    day_df = df_et[df_et.index.date == latest_date]
    times = day_df.index.time

    pre_market_vol = int(day_df.loc[times < dtime(9, 30), 'Volume'].sum())
    regular_market_vol = int(day_df.loc[(times >= dtime(9, 30)) & (times < dtime(16, 0)), 'Volume'].sum())
    after_hours_vol = int(day_df.loc[times >= dtime(16, 0), 'Volume'].sum())
    total_day_vol = pre_market_vol + regular_market_vol + after_hours_vol

    df_et['EMA9'] = df_et['Close'].ewm(span=9, adjust=False).mean()
    df_et['EMA20'] = df_et['Close'].ewm(span=20, adjust=False).mean()
    df_et['EMA50'] = df_et['Close'].ewm(span=50, adjust=False).mean()
    df_et['EMA200'] = df_et['Close'].ewm(span=200, adjust=False).mean()

    tp = (df_et['High'] + df_et['Low'] + df_et['Close']) / 3.0
    pv = tp * df_et['Volume']
    df_et['VWAP'] = pv.groupby(df_et.index.date).cumsum() / df_et['Volume'].replace(0, 1).groupby(df_et.index.date).cumsum()

    active_vols = df_et['Volume'].replace(0, np.nan).ffill().fillna(1.0)
    df_et['Vol_MA'] = active_vols.rolling(window=10, min_periods=1).mean()

    delta = df_et['Close'].diff()
    gain = delta.clip(lower=0)
    loss = -1 * delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1/14, min_periods=14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1/14, min_periods=14, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, 1e-9)
    df_et['RSI'] = (100 - (100 / (1 + rs))).fillna(50.0)

    tp_diff = tp.diff()
    pos_mf = pd.Series(np.where(tp_diff > 0, pv, 0.0), index=df_et.index)
    neg_mf = pd.Series(np.where(tp_diff < 0, pv, 0.0), index=df_et.index)
    pos_mf_14 = pos_mf.rolling(window=14, min_periods=1).sum()
    neg_mf_14 = neg_mf.rolling(window=14, min_periods=1).sum()
    mfr = pos_mf_14 / neg_mf_14.replace(0, 1e-9)
    df_et['MFI'] = (100 - (100 / (1 + mfr))).fillna(50.0)

    obv_dir = np.where(df_et['Close'] > df_et['Close'].shift(1), 1, np.where(df_et['Close'] < df_et['Close'].shift(1), -1, 0))
    df_et['OBV'] = (obv_dir * df_et['Volume']).cumsum()
    df_et['OBV_EMA'] = df_et['OBV'].ewm(span=10, adjust=False).mean()

    low_14 = df_et['Low'].rolling(window=14, min_periods=1).min()
    high_14 = df_et['High'].rolling(window=14, min_periods=1).max()
    stoch_denom = (high_14 - low_14).replace(0, 1e-9)
    stoch_k_raw = 100.0 * ((df_et['Close'] - low_14) / stoch_denom)
    df_et['Stoch_K'] = stoch_k_raw.rolling(window=3, min_periods=1).mean().fillna(50.0)
    df_et['Stoch_D'] = df_et['Stoch_K'].rolling(window=3, min_periods=1).mean().fillna(50.0)

    candle_range = (df_et['High'] - df_et['Low']).replace(0, 1e-9)
    close_pos = (df_et['Close'] - df_et['Low']) / candle_range
    upper_wick_ratio = (df_et['High'] - df_et[['Open', 'Close']].max(axis=1)) / candle_range
    lower_wick_ratio = (df_et[['Open', 'Close']].min(axis=1) - df_et['Low']) / candle_range
    vol_ratio = df_et['Volume'] / df_et['Vol_MA'].replace(0, 1.0)

    rolling_high_15 = df_et['High'].shift(1).rolling(window=15, min_periods=5).max()
    rolling_low_15 = df_et['Low'].shift(1).rolling(window=15, min_periods=5).min()

    sweep_down = (
        (df_et['Low'] < rolling_low_15) &
        ((df_et['Close'] > rolling_low_15) | (lower_wick_ratio >= 0.40)) &
        (close_pos >= 0.45) &
        (vol_ratio >= 1.25)
    )
    sweep_up = (
        (df_et['High'] > rolling_high_15) &
        ((df_et['Close'] < rolling_high_15) | (upper_wick_ratio >= 0.40)) &
        (close_pos <= 0.55) &
        (vol_ratio >= 1.25)
    )
    df_et['Sweep_Signal'] = np.where(sweep_down, 1, np.where(sweep_up, -1, 0))

    mf_multiplier = ((df_et['Close'] - df_et['Low']) - (df_et['High'] - df_et['Close'])) / candle_range
    vwap_bias = np.where(df_et['Close'] >= df_et['VWAP'], 0.22, -0.22)
    inst_weight = np.clip(mf_multiplier + vwap_bias, -1.0, 1.0)
    mf_volume = inst_weight * df_et['Volume']
    df_et['Inst_Flow'] = (
        mf_volume.rolling(window=14, min_periods=3).sum() /
        df_et['Volume'].rolling(window=14, min_periods=3).sum().replace(0, 1e-9)
    ).fillna(0.0) * 100.0

    direct_dist_vol = np.where(
        (df_et['Close'] < df_et['Open']) & (close_pos <= 0.45) & (vol_ratio >= 1.15),
        df_et['Volume'], 0.0
    )
    hidden_dist_vol = np.where(
        (upper_wick_ratio >= 0.42) & (vol_ratio >= 1.30),
        df_et['Volume'] * upper_wick_ratio, 0.0
    )
    total_dist_vol = pd.Series(np.maximum(direct_dist_vol, hidden_dist_vol), index=df_et.index)
    df_et['Distribution_Pressure'] = (
        (total_dist_vol.rolling(window=10, min_periods=2).sum() /
         df_et['Volume'].rolling(window=10, min_periods=2).sum().replace(0, 1e-9)) * 100.0
    ).clip(0.0, 100.0).fillna(0.0)

    ema12 = df_et['Close'].ewm(span=12, adjust=False).mean()
    ema26 = df_et['Close'].ewm(span=26, adjust=False).mean()
    df_et['MACD'] = ema12 - ema26
    df_et['Signal'] = df_et['MACD'].ewm(span=9, adjust=False).mean()
    df_et['Hist'] = df_et['MACD'] - df_et['Signal']

    df_chart = df_et[df_et['Volume'] > 0].tail(85).copy()
    if len(df_chart) < 15:
        df_chart = df_et.tail(85).copy()

    scode = session_info['code']
    if scode == "PRE_MARKET":
        session_candles = day_df.loc[(times < dtime(9, 30)) & (day_df['Volume'] > 0)]
        target_session_vol = pre_market_vol
        session_label_short = "Pre-Market"
    elif scode == "AFTER_HOURS":
        session_candles = day_df.loc[(times >= dtime(16, 0)) & (day_df['Volume'] > 0)]
        target_session_vol = after_hours_vol
        session_label_short = "After-Hours"
    else:
        session_candles = day_df.loc[(times >= dtime(9, 30)) & (times < dtime(16, 0)) & (day_df['Volume'] > 0)]
        target_session_vol = regular_market_vol
        session_label_short = "Regular Market"

    if not session_candles.empty:
        last_vol = int(session_candles['Volume'].iloc[-1])
        prev_10 = session_candles['Volume'].tail(11).iloc[:-1]
        vol_ma_now = float(prev_10.mean()) if not prev_10.empty else float(nonzero_df['Volume'].tail(10).mean())
    else:
        last_vol = int(nonzero_df['Volume'].iloc[-1])
        prev_10 = nonzero_df['Volume'].tail(11).iloc[:-1]
        vol_ma_now = float(prev_10.mean()) if not prev_10.empty else max(float(last_vol), 1.0)

    vol_ma_now = max(vol_ma_now, 1.0)
    rvol = round(last_vol / vol_ma_now, 2)
    rvol_pct = int(round(rvol * 100))

    entry1 = float(df_et['Close'].iloc[-1])
    vwap_now = float(df_et['VWAP'].iloc[-1])
    ema9_now = float(df_et['EMA9'].iloc[-1])
    ema20_now = float(df_et['EMA20'].iloc[-1])
    ema50_now = float(df_et['EMA50'].iloc[-1])
    ema200_now = float(df_et['EMA200'].iloc[-1])
    rsi_now = round(float(df_et['RSI'].iloc[-1]), 1)
    mfi_now = round(float(df_et['MFI'].iloc[-1]), 1)
    obv_now = float(df_et['OBV'].iloc[-1])
    stoch_k_now = round(float(df_et['Stoch_K'].iloc[-1]), 1)
    stoch_d_now = round(float(df_et['Stoch_D'].iloc[-1]), 1)
    inst_flow_now = round(float(df_et['Inst_Flow'].iloc[-1]), 1)
    dist_press_now = round(float(df_et['Distribution_Pressure'].iloc[-1]), 1)
    sweep_now = int(df_et['Sweep_Signal'].iloc[-1])
    recent_sweeps = list(df_et['Sweep_Signal'].tail(3).values)
    macd_hist_now = float(df_et['Hist'].iloc[-1])

    float_m = get_float_millions(symbol)
    prev_close = float(day_df['Open'].iloc[0]) if not day_df.empty else float(df_chart['Open'].iloc[0])
    change_pct = round(((entry1 - prev_close) / max(prev_close, 0.0001)) * 100, 2)

    recent = df_chart.tail(30)
    lows_below = recent['Low'][recent['Low'] < entry1 * 0.998]
    s1 = float(lows_below.min()) if not lows_below.empty else round(entry1 * 0.96, 4)

    highs_above = recent['High'][recent['High'] > entry1 * 1.002]
    r1 = float(highs_above.max()) if not highs_above.empty else round(entry1 * 1.05, 4)

    above_vwap = (entry1 >= vwap_now * 0.995)
    above_ema9 = (entry1 >= ema9_now * 0.998)
    above_ema20 = (entry1 >= ema20_now * 0.998)
    rsi_safe = (rsi_now <= 75.0)

    if inst_flow_now >= 25:
        inst_status_desc = "🏦 Heavy Institutional Accumulation"
    elif inst_flow_now >= 10:
        inst_status_desc = "🏛️ Positive Institutional Flow"
    elif inst_flow_now <= -25:
        inst_status_desc = "🔻 Heavy Institutional Distribution"
    elif inst_flow_now <= -10:
        inst_status_desc = "⚠️ Institutional Selling Pressure"
    else:
        inst_status_desc = "⚖️ Neutral Institutional Flow"

    if sweep_now == 1:
        sweep_status_desc = "🎯 Bullish Liquidity Sweep Now (Bottom Rejection)"
        sweep_effective = 1
    elif 1 in recent_sweeps[:-1] and entry1 >= s1:
        sweep_status_desc = "🟢 Active Bounce after Bottom Sweep (Confirmed)"
        sweep_effective = 1
    elif sweep_now == -1:
        sweep_status_desc = "⚠️ Bearish Liquidity Sweep Now (Top Trap)"
        sweep_effective = -1
    elif -1 in recent_sweeps[:-1]:
        sweep_status_desc = "🔻 Negative Pressure after Top Sweep (Rejection)"
        sweep_effective = -1
    else:
        sweep_status_desc = "⚖️ Normal Price Action (No Sweep Detected)"
        sweep_effective = 0

    if dist_press_now >= 55:
        dist_status_desc = "🚨 Severe Distribution (Heavy Selling)"
    elif dist_press_now >= 35:
        dist_status_desc = "⚠️ Early Distribution (Watch upper wicks)"
    elif dist_press_now >= 18:
        dist_status_desc = "🟡 Normal Profit Taking"
    else:
        dist_status_desc = "🟢 Safe — No Distribution Detected"

    smart_money_summary = (
        f"**Smart Money Analysis:** "
        f"Institutional flow is **{inst_flow_now:+.1f}%** ({inst_status_desc}), "
        f"Distribution pressure in last 10 candles is **{dist_press_now:.1f}%** ({dist_status_desc}), "
        f"Market Maker status: **{sweep_status_desc}**."
    )

    if scode == "PRE_MARKET":
        if pre_market_vol == 0:
            signal_status = "💤 No Pre-Market Volume"
            signal_color, alert_level = "#64748b", 0
            score = -50.0 + (total_day_vol / 1_000_000.0)
        elif pre_market_vol >= session_info['min_target_session_vol'] and rvol >= session_info['min_rvol'] and above_vwap and above_ema9:
            signal_status = "🌅🚀 Pre-Market Breakout"
            signal_color, alert_level = "#10b981", 2
            score = 150.0 + (pre_market_vol / 10000.0) + (rvol * 10.0) + change_pct
        elif pre_market_vol >= 10000 and above_vwap:
            signal_status = "🌅⚡ Early Pre-Market Accumulation (Above VWAP)"
            signal_color, alert_level = "#38bdf8", 1
            score = 90.0 + (pre_market_vol / 10000.0) + (rvol * 5.0)
        else:
            signal_status = f"🌅⏳ Weak Pre-Market Volume ({format_vol(pre_market_vol)})"
            signal_color, alert_level = "#f59e0b", 0
            score = 20.0 + (pre_market_vol / 10000.0) + rvol

    elif scode == "AFTER_HOURS":
        if after_hours_vol == 0:
            signal_status = "💤 Inactive After-Hours"
            signal_color, alert_level = "#64748b", 0
            score = -50.0 + (regular_market_vol / 1_000_000.0)
        elif after_hours_vol >= session_info['min_target_session_vol'] and rvol >= session_info['min_rvol'] and above_vwap and above_ema20:
            signal_status = "🌙🚀 After-Hours Runner"
            signal_color, alert_level = "#10b981", 2
            score = 150.0 + (after_hours_vol / 10000.0) + (rvol * 10.0) + change_pct
        elif after_hours_vol >= 5000 and above_vwap:
            signal_status = "🌙⚡ Positive After-Hours Activity (Above VWAP)"
            signal_color, alert_level = "#818cf8", 1
            score = 90.0 + (after_hours_vol / 10000.0) + (rvol * 5.0)
        else:
            signal_status = f"🌙⏳ Low After-Hours Volume ({format_vol(after_hours_vol)})"
            signal_color, alert_level = "#94a3b8", 0
            score = 20.0 + (after_hours_vol / 10000.0) + rvol

    else:
        if regular_market_vol >= session_info['min_target_session_vol'] and last_vol >= session_info['min_candle_vol'] and rvol >= session_info['min_rvol'] and above_vwap:
            if above_ema9 and above_ema20 and rsi_safe and macd_hist_now >= 0:
                signal_status = "🔥🚀 Immediate Entry (Regular Volume + Above VWAP & EMA 9/20)"
                signal_color, alert_level = "#10b981", 2
                score = 150.0 + (regular_market_vol / 100000.0) + (rvol * 8.0) + change_pct + (inst_flow_now * 0.2)
            elif not rsi_safe:
                signal_status = f"⚠️ Overbought (RSI={rsi_now}) Wait for pullback"
                signal_color, alert_level = "#fbbf24", 1
                score = 85.0 + (regular_market_vol / 200000.0) + rvol
            else:
                signal_status = "⚠️ Temporary Pullback (Watch for EMA 20 bounce)"
                signal_color, alert_level = "#fbbf24", 1
                score = 80.0 + (regular_market_vol / 200000.0) + rvol
        elif regular_market_vol >= 80000 and above_vwap and above_ema20:
            signal_status = "⚡ Early Regular Session Setup (Above VWAP & EMA20)"
            signal_color, alert_level = "#38bdf8", 1
            score = 95.0 + (regular_market_vol / 150000.0) + (rvol * 4.0)
        else:
            signal_status = "⏳ Monitoring (Waiting for Regular Volume)"
            signal_color, alert_level = "#94a3b8", 0
            score = (regular_market_vol / 200000.0) + rvol

    return {
        "symbol": symbol, "df": df_chart, "score": round(score, 2),
        "entry1": round(entry1, 4), "s1": round(s1, 4), "r1": round(r1, 4),
        "last_vol": last_vol, "last_vol_fmt": format_vol(last_vol),
        "vol_ma_fmt": format_vol(vol_ma_now), "rvol": rvol, "rvol_pct": rvol_pct,
        "pre_vol": pre_market_vol, "pre_vol_fmt": format_vol(pre_market_vol),
        "reg_vol": regular_market_vol, "reg_vol_fmt": format_vol(regular_market_vol),
        "post_vol": after_hours_vol, "post_vol_fmt": format_vol(after_hours_vol),
        "total_vol": total_day_vol, "total_vol_fmt": format_vol(total_day_vol),
        "target_session_vol_fmt": format_vol(target_session_vol),
        "session_label_short": session_label_short,
        "float_m": float_m, "vwap": round(vwap_now, 4),
        "ema9": round(ema9_now, 4), "ema20": round(ema20_now, 4),
        "ema50": round(ema50_now, 4), "ema200": round(ema200_now, 4),
        "rsi": rsi_now, "mfi": mfi_now,
        "obv": obv_now, "obv_fmt": format_vol(obv_now),
        "stoch_k": stoch_k_now, "stoch_d": stoch_d_now,
        "inst_flow": inst_flow_now, "inst_status": inst_status_desc,
        "dist_pct": dist_press_now, "dist_status": dist_status_desc,
        "sweep_status": sweep_status_desc, "sweep_val": sweep_effective,
        "smart_money_summary": smart_money_summary,
        "change_pct": change_pct,
        "signal_status": signal_status, "signal_color": signal_color,
        "alert_level": alert_level
    }

def compute_trade_plan(res, capital, risk_pct, buffer_pct, split_e1):
    entry1 = res['entry1']
    s1 = res['s1']
    entry2 = round(s1 + (entry1 - s1) * 0.20, 4)
    safe_stop = round(s1 * (1 - (buffer_pct / 100.0)), 4)

    w1 = split_e1 / 100.0
    w2 = 1.0 - w1
    avg_entry = round((entry1 * w1) + (entry2 * w2), 4) if w2 > 0 else entry1
    risk_per_share = max(avg_entry - safe_stop, 0.0001)

    total_shares = int((capital * (risk_pct / 100.0)) / risk_per_share)
    if total_shares * avg_entry > capital:
        total_shares = int(capital / max(avg_entry, 0.0001))

    shares_e1 = int(total_shares * w1)
    shares_e2 = total_shares - shares_e1
    actual_loss_usd = round(total_shares * risk_per_share, 2)
    target1 = round(avg_entry + (risk_per_share * 1.5), 4)
    target2 = round(avg_entry + (risk_per_share * 2.5), 4)
    profit_t1 = round(total_shares * (target1 - avg_entry), 2)
    stop_pct = round(((avg_entry - safe_stop) / max(avg_entry, 0.0001)) * 100, 2)

    return {
        "entry2": entry2, "safe_stop": safe_stop, "avg_entry": avg_entry,
        "shares_e1": shares_e1, "shares_e2": shares_e2, "total_shares": total_shares,
        "actual_loss_usd": actual_loss_usd, "target1": target1, "target2": target2,
        "profit_t1": profit_t1, "stop_pct": stop_pct
    }

def get_entry_recommendation(res, plan, min_p, max_p, max_fl):
    matches_user_filters = (min_p <= res['entry1'] <= max_p) and (res['float_m'] <= max_fl)
    if not matches_user_filters:
        return "❌ Not Recommended (Outside Price/Float Filters)"
    if plan['total_shares'] <= 0:
        return "❌ Not Recommended (Insufficient Capital/Risk)"
    if res['inst_flow'] < -20 or res['dist_pct'] >= 55:
        return "❌ Not Recommended (Heavy Institutional Distribution)"
    if res['sweep_val'] == -1 and res['dist_pct'] >= 35:
        return "⚠️ Caution (Top Trap & Liquidity Sweep Detected)"
    if res['alert_level'] == 2:
        return "✅ Recommended to Buy (Meets Institutional Criteria)"
    elif res['alert_level'] == 1:
        if res['rsi'] > 75 or res['mfi'] > 80:
            return "⚠️ Delay Entry (Wait for RSI/MFI Cooldown)"
        return "✅ Accumulate Gradually (Active Institutional Support)"
    else:
        if res['sweep_val'] == 1 and res['inst_flow'] >= 10:
            return "✅ Bounce Setup (After Bottom Sweep with Institutional Support)"
        return "❌ Not Recommended Now (Weak Volume)"

with st.sidebar:
    st.markdown("### ⚙️ Radar Settings & Filters")
    custom_symbol = st.text_input("🔍 Custom Symbol (Adds immediately):", value="", placeholder="e.g., SOUN or OMH").strip().upper()

    col_p1, col_p2 = st.columns(2)
    with col_p1:
        min_price = st.number_input("Min Price ($):", value=0.40, step=0.10, min_value=0.05)
    with col_p2:
        max_price = st.number_input("Max Price ($):", value=20.0, step=1.0, min_value=1.0)

    max_float = st.number_input("🪶 Max Float (M):", value=20.0, step=1.0, min_value=1.0)
    discover_all = st.checkbox("🌎 Full US Market Scan", value=True)
    audio_enabled = st.checkbox("🔊 Enable Sound Alerts", value=True)

    st.markdown("---")
    st.markdown("### 🤖 Auto-Pilot (Live Refresh)")
    auto_refresh = st.checkbox("⚡ Enable Auto-Refresh", value=True)
    refresh_sec = st.selectbox("⏱️ Refresh Speed:", options=[20, 30, 60], index=1, format_func=lambda x: f"Every {x} seconds")

    st.markdown("---")
    st.markdown("### 💰 Risk & Trade Plan Management")
    capital = st.number_input("Account Capital ($):", value=5000.0, step=500.0, min_value=100.0)
    risk_pct = st.slider("Risk per Trade (%):", min_value=0.5, max_value=5.0, value=2.0, step=0.5)
    buffer_pct = st.slider("Stop-Loss Buffer (Below Support %):", min_value=0.5, max_value=6.0, value=2.0, step=0.5)
    split_e1 = st.slider("Entry 1 Size (%):", min_value=20, max_value=100, value=60, step=10)

    if st.button("🔊 Test Sound Alert Now", use_container_width=True):
        trigger_sound_alert("buy")

top_c1, top_c2, top_c3 = st.columns([1.4, 1.8, 1.0])
with top_c1:
    interval = st.selectbox("⏱️ Select Timeframe:", options=["1m", "5m", "15m", "1h"], index=1, format_func=lambda x: TIMEFRAME_LABELS[x])
with top_c2:
    session_mode = st.selectbox(
        "🕒 Select Session Filter (Updates Conditions Instantly):",
        options=["AUTO", "PRE_MARKET", "LIVE_MARKET", "AFTER_HOURS"],
        index=0,
        format_func=lambda x: {
            "AUTO": "🤖 Smart Auto (Riyadh Timezone)",
            "PRE_MARKET": "🌅 Pre-Market (Focus: Pre-Market Vol)",
            "LIVE_MARKET": "🔥 Regular Session (Focus: Regular Vol)",
            "AFTER_HOURS": "🌙 After-Hours (Focus: After-Hours Vol)"
        }[x]
    )
with top_c3:
    st.write("")
    manual_refresh = st.button("📡 Force Data Refresh Now", type="primary", use_container_width=True)

refresh_tick = 0
if auto_refresh and HAS_AUTOREFRESH:
    refresh_tick = st_autorefresh(interval=refresh_sec * 1000, key="live_radar_autorefresh")

session_info = get_riyadh_session_info(session_mode)

def fetch_fresh_market_data():
    with st.spinner(f"📡 Fetching latest candles and volume for ({interval}) timeframe..."):
        symbols = discover_market_movers(min_price, max_price, max_float) if discover_all else list(BASE_WATCHLIST)
        if custom_symbol and custom_symbol not in symbols:
            symbols.insert(0, custom_symbol)

        raw_dict = {}
        for sym in symbols:
            df = get_stock_data(sym, interval)
            if not df.empty:
                raw_dict[sym] = df

        st.session_state.raw_market_data = raw_dict
        tz = pytz.timezone('Asia/Riyadh')
        st.session_state.last_update_time = datetime.now(tz).strftime("%I:%M:%S %p")

current_fetch_key = (interval, min_price, max_price, max_float, discover_all, custom_symbol)
need_fresh_network_fetch = (
    manual_refresh
    or not st.session_state.raw_market_data
    or st.session_state.last_fetch_key != current_fetch_key
    or (auto_refresh and refresh_tick != st.session_state.last_refresh_tick)
)

if need_fresh_network_fetch:
    fetch_fresh_market_data()
    st.session_state.last_fetch_key = current_fetch_key
    st.session_state.last_refresh_tick = refresh_tick

results = []
for sym, df_raw in st.session_state.raw_market_data.items():
    res = evaluate_stock_for_session(sym, df_raw, session_info)
    if res:
        if sym == custom_symbol or (min_price <= res['entry1'] <= max_price and res['float_m'] <= max_float):
            results.append(res)

results.sort(key=lambda x: (1 if x['symbol'] == custom_symbol else 0, x['score']), reverse=True)

if custom_symbol and any(r['symbol'] == custom_symbol for r in results):
    st.session_state.selected_symbol = custom_symbol
elif results and not any(r['symbol'] == st.session_state.selected_symbol for r in results):
    st.session_state.selected_symbol = results[0]['symbol']

changed_or_alerted_stocks = []
for r in results:
    sym = r['symbol']
    plan_tmp = compute_trade_plan(r, capital, risk_pct, buffer_pct, split_e1)
    buy_advice_tmp = get_entry_recommendation(r, plan_tmp, min_price, max_price, max_float)
    prev_status = st.session_state.prev_signal_map.get(sym)

    if (prev_status is not None and prev_status != r['signal_status']) or r['alert_level'] >= 1:
        changed_or_alerted_stocks.append({
            "symbol": sym,
            "price": r['entry1'],
            "signal": r['signal_status'],
            "advice": buy_advice_tmp,
            "level": r['alert_level'],
            "changed": (prev_status is not None and prev_status != r['signal_status'])
        })
    st.session_state.prev_signal_map[sym] = r['signal_status']

if need_fresh_network_fetch and results:
    if audio_enabled:
        if any(r['alert_level'] == 2 for r in results):
            trigger_sound_alert("buy")
        elif any(r['alert_level'] == 1 for r in results):
            trigger_sound_alert("early")

    for item in changed_or_alerted_stocks[:4]:
        toast_icon = "🚀" if item['level'] == 2 else ("⚡" if item['level'] == 1 else "🔔")
        toast_msg = f"🔔 Symbol: {item['symbol']} (${item['price']:.4f})\n{item['advice']}"
        st.toast(toast_msg, icon=toast_icon)

with st.container(border=True):
    b_col1, b_col2, b_col3 = st.columns([2.2, 1.3, 1.2])
    with b_col1:
        st.markdown(f"**{session_info['title']}**")
        st.caption(f"💡 Active Filter Rules: {session_info['rule_desc']}")
    with b_col2:
        st.markdown(f"**⏱️ Active Timeframe:** `{TIMEFRAME_LABELS[interval]}`")
        st.caption(f"🕒 Riyadh Time: {session_info['time_str']}")
    with b_col3:
        auto_status_txt = f"Active (Every {refresh_sec}s)" if auto_refresh else "Paused (Manual)"
        st.markdown(f"**🔄 Last Updated:** `{st.session_state.last_update_time}`")
        st.caption(f"🤖 Auto-Pilot: {auto_status_txt}")

if changed_or_alerted_stocks:
    with st.container(border=True):
        st.markdown("#### 🔔 Live Alerts for Active/Changed Setups")
        alert_cols = st.columns(min(len(changed_or_alerted_stocks), 4))
        for idx_a, item in enumerate(changed_or_alerted_stocks[:4]):
            with alert_cols[idx_a]:
                badge = "🔄 Status Changed Now" if item['changed'] else "📡 Active Radar Alert"
                st.markdown(f"**🔔 {item['symbol']} (${item['price']:.4f})** — *{badge}*")
                alert_box_text = f"**{item['advice']}**  \n{item['signal']}"
                if "✅" in item['advice']:
                    st.success(alert_box_text)
                elif "⚠️" in item['advice']:
                    st.warning(alert_box_text)
                else:
                    st.error(alert_box_text)

if not results:
    st.warning("⚠️ No stocks matching current conditions found. Try adjusting Price/Float range in the sidebar.")
else:
    table_rows = []
    for idx, r in enumerate(results):
        plan = compute_trade_plan(r, capital, risk_pct, buffer_pct, split_e1)
        entry_advice = get_entry_recommendation(r, plan, min_price, max_price, max_float)
        table_rows.append({
            "Rank": idx + 1,
            "Symbol": r['symbol'],
            "Price ($)": round(r['entry1'], 4),
            "Change (%)": f"{r['change_pct']:+}%",
            "Inst Flow": f"{r['inst_flow']:+.1f}% ({r['inst_status']})",
            "Liq Sweep": r['sweep_status'],
            "Dist Pressure": f"{r['dist_pct']:.1f}% ({r['dist_status']})",
            "Support ($)": round(r['s1'], 4),
            "Resistance ($)": round(r['r1'], 4),
            "Safe Stop ($)": plan['safe_stop'],
            "Recommendation": entry_advice,
            "Float": f"{r['float_m']}M",
            "Active Candle Vol": f"{r['last_vol_fmt']} (Avg {r['vol_ma_fmt']})",
            "Rel Vol (RVol)": f"{r['rvol']}x ({r['rvol_pct']}%)",
            "🌅 Pre-Market": r['pre_vol_fmt'],
            "🔥 Reg Session": r['reg_vol_fmt'],
            "🌙 After-Hours": r['post_vol_fmt'],
            "💎 Total Day Vol": r['total_vol_fmt'],
            "MFI (14)": r['mfi'],
            "OBV": r['obv_fmt'],
            "Stoch (%K/%D)": f"{r['stoch_k']}/{r['stoch_d']}",
            "RSI (14)": r['rsi'],
            "VWAP": round(r['vwap'], 4),
            "EMA 9": round(r['ema9'], 4),
            "EMA 20": round(r['ema20'], 4),
            "EMA 50": round(r['ema50'], 4),
            "EMA 200": round(r['ema200'], 4),
            "Radar Signal": r['signal_status']
        })

    df_display = pd.DataFrame(table_rows)

    st.markdown("#### 📋 Interactive Radar Table (Select a row or radio button below to load chart/ops room)")
    event = st.dataframe(
        df_display,
        use_container_width=True,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        height=340
    )

    if event and event.selection and event.selection.rows:
        sel_idx = event.selection.rows[0]
        if 0 <= sel_idx < len(results):
            st.session_state.selected_symbol = results[sel_idx]['symbol']

    symbols_list = [r['symbol'] for r in results]
    current_idx = symbols_list.index(st.session_state.selected_symbol) if st.session_state.selected_symbol in symbols_list else 0
    picked_sym = st.radio(
        "🎯 Quick Navigate (Updates Ops Room & Chart instantly):",
        options=symbols_list,
        index=current_idx,
        horizontal=True
    )
    st.session_state.selected_symbol = picked_sym

    active_res = next((r for r in results if r['symbol'] == st.session_state.selected_symbol), results[0])
    plan = compute_trade_plan(active_res, capital, risk_pct, buffer_pct, split_e1)
    active_advice = get_entry_recommendation(active_res, plan, min_price, max_price, max_float)

    with st.container(border=True):
        head_c1, head_c2, head_c3 = st.columns([1.8, 1.1, 1.1])
        with head_c1:
            st.subheader(f"🎯 Ops Room & Liquidity Breakdown ({active_res['symbol']}) — {interval} TF")
        with head_c2:
            st.info(f"**Radar Decision:** {active_res['signal_status']}")
        with head_c3:
            if "✅" in active_advice:
                st.success(f"**Verdict:** {active_advice}")
            elif "⚠️" in active_advice:
                st.warning(f"**Verdict:** {active_advice}")
            else:
                st.error(f"**Verdict:** {active_advice}")

        st.markdown("##### 🏛️ 1. Institutional Tracking, Sweeps & Distribution")
        inst_cols = st.columns(3)
        with inst_cols[0]:
            st.metric("Institutional Flow", f"{active_res['inst_flow']:+.1f}%", delta=active_res['inst_status'], delta_color="normal" if active_res['inst_flow'] >= 0 else "inverse")
        with inst_cols[1]:
            st.metric("Liquidity Sweep Status", active_res['sweep_status'], delta="Market Maker Traps (Last 3 Candles)", delta_color="off")
        with inst_cols[2]:
            st.metric("Money Flow Index MFI (14)", f"{active_res['mfi']}", delta="Intraday Liquidity Index", delta_color="off")

        st.caption(f"💡 {active_res['smart_money_summary']}")

        st.markdown("##### 📊 2. Volume Breakdown (Candle + Pre-Market + Regular + After-Hours + Total)")
        v_cols = st.columns(5)
        with v_cols[0]:
            st.metric(
                label="⚡ Active Candle Vol (RVol)",
                value=f"{active_res['last_vol_fmt']} ({active_res['rvol']}x)",
                delta=f"{active_res['rvol_pct']}% of Avg ({active_res['vol_ma_fmt']})"
            )
        with v_cols[1]:
            st.metric(
                label="🌅 Pre-Market Volume",
                value=active_res['pre_vol_fmt'],
                delta=f"{active_res['pre_vol']:,} shares"
            )
        with v_cols[2]:
            st.metric(
                label="🔥 Regular Session Volume",
                value=active_res['reg_vol_fmt'],
                delta=f"{active_res['reg_vol']:,} shares"
            )
        with v_cols[3]:
            st.metric(
                label="🌙 After-Hours Volume",
                value=active_res['post_vol_fmt'],
                delta=f"{active_res['post_vol']:,} shares"
            )
        with v_cols[4]:
            st.metric(
                label="💎 Total Day Volume",
                value=active_res['total_vol_fmt'],
                delta=f"{active_res['total_vol']:,} shares"
            )

        st.markdown(f"##### 📈 3. Averages & Technical Indicators ({interval} Timeframe)")
        m_cols = st.columns(6)
        with m_cols[0]:
            st.metric("VWAP (White)", f"${active_res['vwap']:.4f}", delta="Above VWAP" if active_res['entry1'] >= active_res['vwap'] else "Below VWAP", delta_color="normal" if active_res['entry1'] >= active_res['vwap'] else "inverse")
        with m_cols[1]:
            st.metric("EMA 9 | EMA 20", f"${active_res['ema9']:.4f} | ${active_res['ema20']:.4f}", delta="Above EMAs" if active_res['entry1'] >= active_res['ema20'] else "Below EMAs", delta_color="normal" if active_res['entry1'] >= active_res['ema20'] else "inverse")
        with m_cols[2]:
            st.metric("EMA 50 | EMA 200", f"${active_res['ema50']:.4f} | ${active_res['ema200']:.4f}")
        with m_cols[3]:
            st.metric("OBV | Stoch K", f"{active_res['obv_fmt']} | {active_res['stoch_k']}%", delta=f"Stoch D: {active_res['stoch_d']}%", delta_color="off")
        with m_cols[4]:
            rsi_state = "Overbought ⚠️" if active_res['rsi'] >= 70 else ("Oversold 🟢" if active_res['rsi'] <= 35 else "Safe Zone ✔️")
            st.metric("RSI (14)", f"{active_res['rsi']}", delta=rsi_state, delta_color="off")
        with m_cols[5]:
            st.metric("Distribution Pressure", f"{active_res['dist_pct']:.1f}%", delta=active_res['dist_status'], delta_color="inverse" if active_res['dist_pct'] >= 35 else "normal")

        st.markdown("##### 🛡️ 4. Support/Resistance & Risk Management Plan")
        p_cols = st.columns(6)
        with p_cols[0]:
            st.metric("🧱 Support | Resistance", f"${active_res['s1']:.4f} | ${active_res['r1']:.4f}", delta="Current Levels", delta_color="off")
        with p_cols[1]:
            st.metric(f"1️⃣ Entry 1 ({split_e1}%)", f"${active_res['entry1']:.4f}", delta=f"Qty: {plan['shares_e1']:,} sh", delta_color="off")
        with p_cols[2]:
            st.metric(f"2️⃣ Entry 2 ({100-split_e1}%)", f"${plan['entry2']:.4f}", delta=f"Qty: {plan['shares_e2']:,} sh", delta_color="off")
        with p_cols[3]:
            st.metric("⚖️ Avg Price (Breakeven)", f"${plan['avg_entry']:.4f}", delta=f"Total: {plan['total_shares']:,} sh", delta_color="off")
        with p_cols[4]:
            st.metric(f"🛑 Safe Stop (-{plan['stop_pct']}%)", f"${plan['safe_stop']:.4f}", delta=f"Max Risk: -${plan['actual_loss_usd']:,.1f}", delta_color="inverse")
        with p_cols[5]:
            st.metric("🎯 Target 1 (1.5R) | Target 2", f"${plan['target1']:.4f} | ${plan['target2']:.4f}", delta=f"T1 Profit: +${plan['profit_t1']:,.1f}", delta_color="normal")

    st.markdown(f"#### 📈 Live Interactive Chart ({active_res['symbol']}) — Timeframe: `{TIMEFRAME_LABELS[interval]}`")

    df_c = active_res['df']
    x_labels = [ts.strftime("%m/%d %H:%M") for ts in df_c.index]
    sym = active_res['symbol']

    fig = make_subplots(
        rows=8, cols=1, shared_xaxes=True, vertical_spacing=0.028,
        row_heights=[0.32, 0.09, 0.10, 0.10, 0.10, 0.10, 0.09, 0.10],
        subplot_titles=(
            f"Price Action ({sym} - {interval} TF) + VWAP + EMAs + Liquidity Sweeps",
            "Candle Volume + Volume MA 10",
            "Institutional Flow % + Distribution Pressure %",
            "Money Flow Index (MFI 14 — 80/20 zones)",
            "On-Balance Volume (OBV + OBV EMA 10)",
            "Stochastic Oscillator (14, 3, 3 — %K and %D)",
            "Relative Strength Index (RSI 14 — 70/30 zones)",
            "MACD Momentum"
        )
    )

    fig.add_trace(go.Candlestick(
        x=x_labels, open=df_c['Open'], high=df_c['High'], low=df_c['Low'], close=df_c['Close'],
        name="Price", increasing_line_color='#10b981', decreasing_line_color='#ef4444'
    ), row=1, col=1)

    fig.add_trace(go.Scatter(x=x_labels, y=df_c['VWAP'], mode='lines', name='VWAP (White)', line=dict(color='#ffffff', width=2.2)), row=1, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['EMA9'], mode='lines', name='EMA 9 (Pink)', line=dict(color='#ec4899', width=1.6, dash='dot')), row=1, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['EMA20'], mode='lines', name='EMA 20 (Cyan)', line=dict(color='#06b6d4', width=2.0)), row=1, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['EMA50'], mode='lines', name='EMA 50 (Orange)', line=dict(color='#f59e0b', width=1.8)), row=1, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['EMA200'], mode='lines', name='EMA 200 (Purple)', line=dict(color='#a855f7', width=2.4)), row=1, col=1)

    bull_sweep_mask = df_c['Sweep_Signal'] == 1
    bear_sweep_mask = df_c['Sweep_Signal'] == -1
    if bull_sweep_mask.any():
        fig.add_trace(go.Scatter(
            x=[x_labels[i] for i, m in enumerate(bull_sweep_mask) if m],
            y=(df_c.loc[bull_sweep_mask, 'Low'] * 0.994),
            mode='markers', name='Bullish Sweep (Bottom)',
            marker=dict(symbol='triangle-up', size=11, color='#22c55e', line=dict(width=1, color='#ffffff'))
        ), row=1, col=1)
    if bear_sweep_mask.any():
        fig.add_trace(go.Scatter(
            x=[x_labels[i] for i, m in enumerate(bear_sweep_mask) if m],
            y=(df_c.loc[bear_sweep_mask, 'High'] * 1.006),
            mode='markers', name='Bearish Sweep (Top Trap)',
            marker=dict(symbol='triangle-down', size=11, color='#ef4444', line=dict(width=1, color='#ffffff'))
        ), row=1, col=1)

    fig.add_hrect(
        y0=plan['safe_stop'], y1=active_res['s1'], fillcolor="rgba(239, 68, 68, 0.18)",
        line_width=0, annotation_text="Stop Hunting / Liquidity Pool Zone",
        annotation_position="bottom left", annotation_font_color="#fca5a5", row=1, col=1
    )
    fig.add_hline(y=active_res['s1'], line_dash="dot", line_width=1.5, line_color="#fbbf24", annotation_text=f"Support: ${active_res['s1']:.4f}", annotation_position="top right", row=1, col=1)
    fig.add_hline(y=active_res['r1'], line_dash="dot", line_width=1.5, line_color="#c084fc", annotation_text=f"Resistance: ${active_res['r1']:.4f}", annotation_position="bottom right", row=1, col=1)
    fig.add_hline(y=active_res['entry1'], line_dash="solid", line_width=1.4, line_color="#38bdf8", annotation_text=f"Entry 1: ${active_res['entry1']:.4f}", annotation_position="top left", row=1, col=1)
    if split_e1 < 100:
        fig.add_hline(y=plan['entry2'], line_dash="dot", line_width=1.4, line_color="#a5b4fc", annotation_text=f"Entry 2: ${plan['entry2']:.4f}", annotation_position="bottom left", row=1, col=1)
    fig.add_hline(y=plan['safe_stop'], line_width=2.2, line_color="#ef4444", annotation_text=f"✖ Stop: ${plan['safe_stop']:.4f}", annotation_position="bottom left", row=1, col=1)
    fig.add_hline(y=plan['target1'], line_dash="dash", line_color="#10b981", annotation_text=f"Target 1: ${plan['target1']:.4f}", annotation_position="top left", row=1, col=1)

    vol_colors = ['#10b981' if c >= o else '#ef4444' for c, o in zip(df_c['Close'], df_c['Open'])]
    fig.add_trace(go.Bar(x=x_labels, y=df_c['Volume'], name="Volume", marker_color=vol_colors), row=2, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['Vol_MA'], name="Vol MA 10", line=dict(color='#facc15', width=1.8)), row=2, col=1)

    inst_colors = ['#10b981' if v >= 0 else '#ef4444' for v in df_c['Inst_Flow']]
    fig.add_trace(go.Bar(x=x_labels, y=df_c['Inst_Flow'], name="Inst Flow (%)", marker_color=inst_colors), row=3, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['Distribution_Pressure'], mode='lines', name="Dist Pressure (%)", line=dict(color='#fbbf24', width=1.8, dash='dot')), row=3, col=1)
    fig.add_hline(y=0, line_dash="solid", line_color="#64748b", line_width=1.0, row=3, col=1)

    fig.add_trace(go.Scatter(x=x_labels, y=df_c['MFI'], mode='lines', name='MFI (14)', line=dict(color='#22c55e', width=2.0)), row=4, col=1)
    fig.add_hline(y=80, line_dash="dash", line_color="#ef4444", line_width=1.2, row=4, col=1)
    fig.add_hline(y=50, line_dash="dot", line_color="#64748b", line_width=1.0, row=4, col=1)
    fig.add_hline(y=20, line_dash="dash", line_color="#10b981", line_width=1.2, row=4, col=1)
    fig.update_yaxes(range=[0, 100], row=4, col=1)

    fig.add_trace(go.Scatter(x=x_labels, y=df_c['OBV'], mode='lines', name='OBV', line=dict(color='#38bdf8', width=2.0)), row=5, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['OBV_EMA'], mode='lines', name='OBV EMA 10', line=dict(color='#f59e0b', width=1.6, dash='dot')), row=5, col=1)

    fig.add_trace(go.Scatter(x=x_labels, y=df_c['Stoch_K'], mode='lines', name='Stoch %K', line=dict(color='#38bdf8', width=1.8)), row=6, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['Stoch_D'], mode='lines', name='Stoch %D', line=dict(color='#f97316', width=1.6, dash='dot')), row=6, col=1)
    fig.add_hline(y=80, line_dash="dash", line_color="#ef4444", line_width=1.1, row=6, col=1)
    fig.add_hline(y=20, line_dash="dash", line_color="#10b981", line_width=1.1, row=6, col=1)
    fig.update_yaxes(range=[0, 100], row=6, col=1)

    fig.add_trace(go.Scatter(x=x_labels, y=df_c['RSI'], mode='lines', name='RSI (14)', line=dict(color='#a855f7', width=2.0)), row=7, col=1)
    fig.add_hline(y=70, line_dash="dash", line_color="#ef4444", line_width=1.2, row=7, col=1)
    fig.add_hline(y=50, line_dash="dot", line_color="#64748b", line_width=1.0, row=7, col=1)
    fig.add_hline(y=30, line_dash="dash", line_color="#10b981", line_width=1.2, row=7, col=1)
    fig.update_yaxes(range=[10, 90], row=7, col=1)

    hist_colors = ['#ef4444' if v < 0 else '#10b981' for v in df_c['Hist']]
    fig.add_trace(go.Bar(x=x_labels, y=df_c['Hist'], name="MACD Hist", marker_color=hist_colors), row=8, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['MACD'], name="MACD", line=dict(color='#3b82f6', width=1.5)), row=8, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['Signal'], name="Signal", line=dict(color='#f97316', width=1.5)), row=8, col=1)

    for annotation in fig['layout']['annotations']:
        annotation['font'] = dict(size=12, color='#38bdf8', family='Segoe UI')

    fig.update_xaxes(type='category', nticks=16, gridcolor='#1e293b')
    fig.update_yaxes(gridcolor='#1e293b', side='right')
    fig.update_layout(
        uirevision='constant',
        template="plotly_dark",
        height=1520,
        xaxis_rangeslider_visible=False,
        paper_bgcolor="#0b1120",
        plot_bgcolor="#0b1120",
        margin=dict(l=25, r=60, t=90, b=35),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.02,
            xanchor="center",
            x=0.5,
            bgcolor="rgba(15, 23, 42, 0.85)",
            bordercolor="#1e293b",
            borderwidth=1,
            font=dict(size=11.0)
        )
    )

    st.plotly_chart(fig, use_container_width=True)
