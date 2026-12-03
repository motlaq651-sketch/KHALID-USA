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
    page_title="منصة الرادار والشارت الاحترافية",
    page_icon="📡",
    layout="wide",
    initial_sidebar_state="expanded"
)

st.markdown("""
<style>
.stApp { background-color: #070b14; color: #f8fafc; font-family: 'Tahoma', 'Segoe UI', sans-serif; }
div[data-testid="stSidebar"] { background-color: #0b1120; border-left: 1px solid #1e293b; direction: rtl; }
.main .block-container { padding-top: 1rem; padding-bottom: 2rem; max-width: 98%; direction: rtl; }
div[data-testid="stMetric"] { background-color: #111827; border: 1px solid #1e293b; padding: 10px 12px; border-radius: 10px; text-align: center; }
div[data-testid="stMetricLabel"] { justify-content: center; color: #94a3b8 !important; font-size: 12px !important; }
div[data-testid="stMetricValue"] { color: #f8fafc !important; font-size: 18px !important; font-weight: bold !important; }
div[data-testid="stMetricDelta"] { justify-content: center; font-size: 11.5px !important; }
h1, h2, h3, h4, p, label, .stMarkdown { direction: rtl; text-align: right; }
</style>
""", unsafe_allow_html=True)

BASE_WATCHLIST = [
    "OMH", "SOUN", "BBAI", "KULR", "GYGY", "DAIC", "LGCL",
    "VNRX", "BTCT", "SLGB", "DGNX", "EHGO", "MTEN", "WLDS", "TGHL", "DSY"
]

TIMEFRAME_LABELS = {
    "1m": "دقيقة واحدة (1m - سكالبينج)",
    "5m": "5 دقائق (5m - مضاربة سريعة)",
    "15m": "15 دقيقة (15m - تتبع الهيكل)",
    "1h": "ساعة (1h - اتجاه الجلسة)",
    "1d": "يومي (1d - سوينج وتاريخي)"
}

PERIOD_LABELS = {
    "5d": "5 أيام (للمضاربة اللحظية)",
    "1mo": "شهر واحد",
    "3mo": "3 شهور",
    "6mo": "6 شهور (تتطلب فريم 1h أو 1d)",
    "1y": "سنة واحدة"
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

def get_riyadh_session_info(override_mode="AUTO"):
    tz = pytz.timezone('Asia/Riyadh')
    now_riyadh = datetime.now(tz)
    weekday = now_riyadh.weekday()
    time_dec = now_riyadh.hour + (now_riyadh.minute / 60.0)
    time_str = now_riyadh.strftime("%I:%M:%S %p")
    days_ar = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
    day_name = days_ar[weekday]

    if override_mode != "AUTO":
        session_code = override_mode
        auto_note = " (فلتر يدوي نشط)"
    else:
        if (weekday == 5 and time_dec >= 4.0) or weekday == 6 or (weekday == 0 and time_dec < 12.0):
            session_code = "LIVE_MARKET"
            auto_note = " (عطلة نهاية الأسبوع)"
        elif 12.0 <= time_dec < 17.5:
            session_code = "PRE_MARKET"
            auto_note = " (تلقائي)"
        elif 17.5 <= time_dec <= 23.999:
            session_code = "LIVE_MARKET"
            auto_note = " (تلقائي)"
        elif 0.0 <= time_dec < 4.0:
            session_code = "AFTER_HOURS"
            auto_note = " (تلقائي)"
        else:
            session_code = "LIVE_MARKET"
            auto_note = " (إغلاق السوق)"

    if session_code == "PRE_MARKET":
        return {"code": "PRE_MARKET", "title": f"🌅 فلتر ما قبل الافتتاح{auto_note}", "min_candle_vol": 5000, "min_target_session_vol": 15000, "min_rvol": 1.5, "time_str": f"{day_name} {time_str}"}
    elif session_code == "AFTER_HOURS":
        return {"code": "AFTER_HOURS", "title": f"🌙 فلتر ما بعد الإغلاق{auto_note}", "min_candle_vol": 3000, "min_target_session_vol": 10000, "min_rvol": 1.2, "time_str": f"{day_name} {time_str}"}
    else:
        return {"code": "LIVE_MARKET", "title": f"🔥 فلتر السوق الرسمي{auto_note}", "min_candle_vol": 40000, "min_target_session_vol": 100000, "min_rvol": 1.8, "time_str": f"{day_name} {time_str}"}

def discover_market_movers(min_p, max_p, max_float_m):
    discovered = []
    try:
        url = "https://scanner.tradingview.com/america/scan"
        payload = {
            "filter": [{"left": "close", "operation": "in_range", "right": [min_p, max_p]},
                       {"left": "volume", "operation": "greater", "right": 50000},
                       {"left": "is_primary", "operation": "equal", "right": True}],
            "options": {"lang": "en"}, "markets": ["america"],
            "symbols": {"query": {"types": ["stock"]}, "tickers": []},
            "columns": ["name", "close", "volume", "float_shares_outstanding"],
            "sort": {"sortBy": "relative_volume_10d_calc", "sortOrder": "desc"},
            "range": [0, 20]
        }
        resp = requests.post(url, json=payload, headers={"User-Agent": "Mozilla/5.0"}, timeout=4)
        if resp.status_code == 200:
            for item in resp.json().get("data", []):
                d = item.get("d", [])
                if len(d) >= 4:
                    sym = str(d[0])
                    fl_shares = d[3]
                    fl_m = round(fl_shares / 1e6, 2) if fl_shares else 8.5
                    if fl_m <= max_float_m:
                        st.session_state.float_cache[sym] = fl_m
                        discovered.append(sym)
    except Exception:
        pass
    combined = []
    for s in discovered + BASE_WATCHLIST:
        if s not in combined: combined.append(s)
    return combined[:15]

def get_float_millions(symbol):
    return st.session_state.float_cache.get(symbol, 8.5)

def get_stock_data(symbol, interval, period):
    if interval == "1m" and period not in ["1d", "5d"]:
        period = "5d"
    elif interval in ["5m", "15m"] and period in ["3mo", "6mo", "1y"]:
        period = "1mo"
        
    try:
        df = yf.download(symbol, period=period, interval=interval, prepost=True, progress=False)
        if isinstance(df.columns, pd.MultiIndex):
            df = df.xs(symbol, level=1, axis=1)
        if not df.empty and len(df) >= 20:
            return df.copy()
    except Exception:
        pass
    return pd.DataFrame()

def evaluate_stock_for_session(symbol, df_full, session_info, interval):
    if df_full.empty or len(df_full) < 20: return None
    try:
        df_et = df_full.tz_convert('America/New_York') if df_full.index.tz else df_full.tz_localize('UTC').tz_convert('America/New_York')
    except:
        df_et = df_full.copy()

    nonzero_df = df_et[df_et['Volume'] > 0]
    if nonzero_df.empty: return None

    df_chart = nonzero_df.copy()
    
    latest_date = nonzero_df.index[-1].date()
    day_df = df_et[df_et.index.date == latest_date]
    times = day_df.index.time

    if interval != "1d":
        pre_market_vol = int(day_df.loc[times < dtime(9, 30), 'Volume'].sum())
        regular_market_vol = int(day_df.loc[(times >= dtime(9, 30)) & (times < dtime(16, 0)), 'Volume'].sum())
        after_hours_vol = int(day_df.loc[times >= dtime(16, 0), 'Volume'].sum())
    else:
        pre_market_vol = 0
        regular_market_vol = int(day_df['Volume'].sum())
        after_hours_vol = 0
        
    total_day_vol = pre_market_vol + regular_market_vol + after_hours_vol

    df_chart['EMA9'] = df_chart['Close'].ewm(span=9, adjust=False).mean()
    df_chart['EMA20'] = df_chart['Close'].ewm(span=20, adjust=False).mean()
    df_chart['EMA50'] = df_chart['Close'].ewm(span=50, adjust=False).mean()
    df_chart['EMA200'] = df_chart['Close'].ewm(span=200, adjust=False).mean()

    tp = (df_chart['High'] + df_chart['Low'] + df_chart['Close']) / 3.0
    pv = tp * df_chart['Volume']
    df_chart['VWAP'] = pv.groupby(df_chart.index.date).cumsum() / df_chart['Volume'].replace(0, 1).groupby(df_chart.index.date).cumsum()
    df_chart['Vol_MA'] = df_chart['Volume'].rolling(window=10, min_periods=1).mean()

    delta = df_chart['Close'].diff()
    gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
    loss = (-1 * delta.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
    df_chart['RSI'] = (100 - (100 / (1 + gain / loss.replace(0, 1e-9)))).fillna(50.0)

    tp_diff = tp.diff()
    pos_mf = pd.Series(np.where(tp_diff > 0, pv, 0.0), index=df_chart.index).rolling(14).sum()
    neg_mf = pd.Series(np.where(tp_diff < 0, pv, 0.0), index=df_chart.index).rolling(14).sum()
    df_chart['MFI'] = (100 - (100 / (1 + pos_mf / neg_mf.replace(0, 1e-9)))).fillna(50.0)

    obv_dir = np.where(df_chart['Close'] > df_chart['Close'].shift(1), 1, np.where(df_chart['Close'] < df_chart['Close'].shift(1), -1, 0))
    df_chart['OBV'] = (obv_dir * df_chart['Volume']).cumsum()
    df_chart['OBV_EMA'] = df_chart['OBV'].ewm(span=10, adjust=False).mean()

    low_14 = df_chart['Low'].rolling(window=14).min()
    high_14 = df_chart['High'].rolling(window=14).max()
    df_chart['Stoch_K'] = (100 * ((df_chart['Close'] - low_14) / (high_14 - low_14).replace(0, 1e-9))).rolling(3).mean().fillna(50)
    df_chart['Stoch_D'] = df_chart['Stoch_K'].rolling(3).mean().fillna(50)

    candle_range = (df_chart['High'] - df_chart['Low']).replace(0, 1e-9)
    close_pos = (df_chart['Close'] - df_chart['Low']) / candle_range
    vol_ratio = df_chart['Volume'] / df_chart['Vol_MA'].replace(0, 1.0)
    
    rolling_high_15 = df_chart['High'].shift(1).rolling(15).max()
    rolling_low_15 = df_chart['Low'].shift(1).rolling(15).min()
    
    sweep_down = (df_chart['Low'] < rolling_low_15) & (close_pos >= 0.45) & (vol_ratio >= 1.25)
    sweep_up = (df_chart['High'] > rolling_high_15) & (close_pos <= 0.55) & (vol_ratio >= 1.25)
    df_chart['Sweep_Signal'] = np.where(sweep_down, 1, np.where(sweep_up, -1, 0))

    inst_weight = np.clip((((df_chart['Close']-df_chart['Low'])-(df_chart['High']-df_chart['Close']))/candle_range) + np.where(df_chart['Close']>=df_chart['VWAP'], 0.22, -0.22), -1.0, 1.0)
    df_chart['Inst_Flow'] = ((inst_weight * df_chart['Volume']).rolling(14).sum() / df_chart['Volume'].rolling(14).sum().replace(0, 1e-9)).fillna(0) * 100

    df_chart['MACD'] = df_chart['Close'].ewm(span=12).mean() - df_chart['Close'].ewm(span=26).mean()
    df_chart['Signal'] = df_chart['MACD'].ewm(span=9).mean()
    df_chart['Hist'] = df_chart['MACD'] - df_chart['Signal']

    scode = session_info['code']
    if scode == "PRE_MARKET": target_session_vol = pre_market_vol
    elif scode == "AFTER_HOURS": target_session_vol = after_hours_vol
    else: target_session_vol = regular_market_vol

    last_vol = int(nonzero_df['Volume'].iloc[-1])
    vol_ma_now = max(float(nonzero_df['Volume'].tail(11).iloc[:-1].mean()), 1.0)
    rvol = round(last_vol / vol_ma_now, 2)
    
    entry1 = float(df_chart['Close'].iloc[-1])
    change_pct = round(((entry1 - float(df_chart['Open'].iloc[0])) / max(float(df_chart['Open'].iloc[0]), 0.0001)) * 100, 2)
    
    score = (target_session_vol / 100000.0) + (rvol * 2.0)
    
    return {
        "symbol": symbol, "df": df_chart, "score": round(score, 2),
        "entry1": round(entry1, 4), "s1": round(entry1 * 0.96, 4), "r1": round(entry1 * 1.05, 4),
        "last_vol": last_vol, "last_vol_fmt": format_vol(last_vol),
        "vol_ma_fmt": format_vol(vol_ma_now), "rvol": rvol, "rvol_pct": int(rvol*100),
        "pre_vol": pre_market_vol, "pre_vol_fmt": format_vol(pre_market_vol),
        "reg_vol": regular_market_vol, "reg_vol_fmt": format_vol(regular_market_vol),
        "post_vol": after_hours_vol, "post_vol_fmt": format_vol(after_hours_vol),
        "total_vol": total_day_vol, "total_vol_fmt": format_vol(total_day_vol),
        "float_m": get_float_millions(symbol), "vwap": round(float(df_chart['VWAP'].iloc[-1]), 4),
        "ema9": round(float(df_chart['EMA9'].iloc[-1]), 4), "ema20": round(float(df_chart['EMA20'].iloc[-1]), 4),
        "ema50": round(float(df_chart['EMA50'].iloc[-1]), 4), "ema200": round(float(df_chart['EMA200'].iloc[-1]), 4),
        "rsi": round(float(df_chart['RSI'].iloc[-1]), 1), "mfi": round(float(df_chart['MFI'].iloc[-1]), 1),
        "obv": float(df_chart['OBV'].iloc[-1]), "obv_fmt": format_vol(float(df_chart['OBV'].iloc[-1])),
        "stoch_k": round(float(df_chart['Stoch_K'].iloc[-1]), 1), "stoch_d": round(float(df_chart['Stoch_D'].iloc[-1]), 1),
        "inst_flow": round(float(df_chart['Inst_Flow'].iloc[-1]), 1), "sweep_status": "محايد", "dist_pct": 0, "dist_status": "آمن",
        "signal_status": "تحت المراقبة", "alert_level": 1 if rvol > 2 else 0
    }

with st.sidebar:
    st.markdown("### ⚙️ إعدادات البحث والرادار")
    custom_symbol = st.text_input("🔍 بحث سهم خاص:", value="").strip().upper()
    col_p1, col_p2 = st.columns(2)
    with col_p1: min_price = st.number_input("أقل سعر ($):", value=0.40)
    with col_p2: max_price = st.number_input("أعلى سعر ($):", value=20.0)
    max_float = st.number_input("🪶 أقصى فلوت (مليون سهم):", value=20.0)
    discover_all = st.checkbox("🌎 فحص السوق الأمريكي بالكامل", value=True)
    st.markdown("---")
    auto_refresh = st.checkbox("⚡ التحديث التلقائي (Auto-Pilot)", value=True)
    refresh_sec = st.selectbox("⏱️ سرعة التحديث:", options=[15, 30, 60], index=1)
    
top_c1, top_c2, top_c3, top_c4 = st.columns([1.2, 1.2, 1.5, 1.0])
with top_c1:
    interval = st.selectbox("⏱️ الفريم الزمني:", options=list(TIMEFRAME_LABELS.keys()), index=1, format_func=lambda x: TIMEFRAME_LABELS[x])
with top_c2:
    active_period = st.selectbox("📅 نطاق البيانات (التاريخ):", options=list(PERIOD_LABELS.keys()), index=1, format_func=lambda x: PERIOD_LABELS[x])
with top_c3:
    session_mode = st.selectbox("🕒 فلترة الجلسة:", ["AUTO", "PRE_MARKET", "LIVE_MARKET", "AFTER_HOURS"], index=0)
with top_c4:
    st.write("")
    manual_refresh = st.button("📡 تحديث الأسعار الآن", type="primary", use_container_width=True)

if interval == "1m" and active_period not in ["1d", "5d"]:
    st.warning("⚠️ تنبيه: فريم 1 دقيقة يدعم بيانات حتى 5 أيام فقط (قيد من ياهو فاينانس)، سيتم ضبطه مؤقتاً لـ 5 أيام.")
elif interval in ["5m", "15m"] and active_period in ["3mo", "6mo", "1y"]:
    st.warning(f"⚠️ تنبيه: فريم {interval} يدعم بيانات حتى شهرين كحد أقصى للبيانات التاريخية.")

refresh_tick = st_autorefresh(interval=refresh_sec * 1000, key="live_radar_autorefresh") if auto_refresh and HAS_AUTOREFRESH else 0
session_info = get_riyadh_session_info(session_mode)

current_fetch_key = (interval, active_period, min_price, max_price, max_float, discover_all, custom_symbol)
need_fresh_network_fetch = (manual_refresh or not st.session_state.raw_market_data or st.session_state.last_fetch_key != current_fetch_key or (auto_refresh and refresh_tick != st.session_state.last_refresh_tick))

if need_fresh_network_fetch:
    with st.spinner(f"📡 جاري التحديث اللحظي..."):
        symbols = discover_market_movers(min_price, max_price, max_float) if discover_all else list(BASE_WATCHLIST)
        if custom_symbol and custom_symbol not in symbols: symbols.insert(0, custom_symbol)
        raw_dict = {sym: get_stock_data(sym, interval, active_period) for sym in symbols if not get_stock_data(sym, interval, active_period).empty}
        st.session_state.raw_market_data = raw_dict
        st.session_state.last_update_time = datetime.now(pytz.timezone('Asia/Riyadh')).strftime("%I:%M:%S %p")
    st.session_state.last_fetch_key = current_fetch_key
    st.session_state.last_refresh_tick = refresh_tick

results_raw = [evaluate_stock_for_session(sym, df_raw, session_info, interval) for sym, df_raw in st.session_state.raw_market_data.items()]
results = []
for r in results_raw:
    if r:
        if r['symbol'] == custom_symbol or (min_price <= r['entry1'] <= max_price and r['float_m'] <= max_float):
            results.append(r)
            
results.sort(key=lambda x: (1 if x['symbol'] == custom_symbol else 0, x['score']), reverse=True)

if results:
    st.session_state.selected_symbol = custom_symbol if custom_symbol and any(r['symbol'] == custom_symbol for r in results) else (st.session_state.selected_symbol if any(r['symbol'] == st.session_state.selected_symbol for r in results) else results[0]['symbol'])
    active_res = next((r for r in results if r['symbol'] == st.session_state.selected_symbol), results[0])
    
    st.markdown(f"#### 📈 الشارت التفاعلي اللحظي ({active_res['symbol']}) — الفريم: `{TIMEFRAME_LABELS[interval]}`")
    df_c = active_res['df']
    
    if len(df_c) > 1000: df_c = df_c.tail(1000) 
    x_labels = [ts.strftime("%Y-%m-%d %H:%M") for ts in df_c.index]
    
    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, row_heights=[0.6, 0.2, 0.2], vertical_spacing=0.03)
    fig.add_trace(go.Candlestick(x=x_labels, open=df_c['Open'], high=df_c['High'], low=df_c['Low'], close=df_c['Close'], name="السعر"), row=1, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['VWAP'], line=dict(color='white', width=1.5), name="VWAP"), row=1, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['EMA20'], line=dict(color='cyan', width=1.5), name="EMA 20"), row=1, col=1)
    
    fig.add_trace(go.Bar(x=x_labels, y=df_c['Volume'], marker_color=['#10b981' if c >= o else '#ef4444' for c, o in zip(df_c['Close'], df_c['Open'])], name="السيولة"), row=2, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['RSI'], line=dict(color='#a855f7'), name="RSI"), row=3, col=1)
    
    fig.update_layout(
        uirevision='constant',
        template="plotly_dark", height=800, xaxis_rangeslider_visible=False,
        paper_bgcolor="#0b1120", plot_bgcolor="#0b1120", margin=dict(l=10, r=40, t=10, b=10)
    )
    st.plotly_chart(fig, use_container_width=True)
else:
    st.warning("⚠️ لا توجد بيانات. تأكد من إعدادات البحث أو حالة اتصالك بالإنترنت.")import streamlit as st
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
    page_title="منصة الرادار والشارت الاحترافية",
    page_icon="📡",
    layout="wide",
    initial_sidebar_state="expanded"
)

st.markdown("""
<style>
.stApp { background-color: #070b14; color: #f8fafc; font-family: 'Tahoma', 'Segoe UI', sans-serif; }
div[data-testid="stSidebar"] { background-color: #0b1120; border-left: 1px solid #1e293b; direction: rtl; }
.main .block-container { padding-top: 1rem; padding-bottom: 2rem; max-width: 98%; direction: rtl; }
div[data-testid="stMetric"] { background-color: #111827; border: 1px solid #1e293b; padding: 10px 12px; border-radius: 10px; text-align: center; }
div[data-testid="stMetricLabel"] { justify-content: center; color: #94a3b8 !important; font-size: 12px !important; }
div[data-testid="stMetricValue"] { color: #f8fafc !important; font-size: 18px !important; font-weight: bold !important; }
div[data-testid="stMetricDelta"] { justify-content: center; font-size: 11.5px !important; }
h1, h2, h3, h4, p, label, .stMarkdown { direction: rtl; text-align: right; }
</style>
""", unsafe_allow_html=True)

BASE_WATCHLIST = [
    "OMH", "SOUN", "BBAI", "KULR", "GYGY", "DAIC", "LGCL",
    "VNRX", "BTCT", "SLGB", "DGNX", "EHGO", "MTEN", "WLDS", "TGHL", "DSY"
]

TIMEFRAME_LABELS = {
    "1m": "دقيقة واحدة (1m - سكالبينج)",
    "5m": "5 دقائق (5m - مضاربة سريعة)",
    "15m": "15 دقيقة (15m - تتبع الهيكل)",
    "1h": "ساعة (1h - اتجاه الجلسة)",
    "1d": "يومي (1d - سوينج وتاريخي)"
}

PERIOD_LABELS = {
    "5d": "5 أيام (للمضاربة اللحظية)",
    "1mo": "شهر واحد",
    "3mo": "3 شهور",
    "6mo": "6 شهور (تتطلب فريم 1h أو 1d)",
    "1y": "سنة واحدة"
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

def get_riyadh_session_info(override_mode="AUTO"):
    tz = pytz.timezone('Asia/Riyadh')
    now_riyadh = datetime.now(tz)
    weekday = now_riyadh.weekday()
    time_dec = now_riyadh.hour + (now_riyadh.minute / 60.0)
    time_str = now_riyadh.strftime("%I:%M:%S %p")
    days_ar = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
    day_name = days_ar[weekday]

    if override_mode != "AUTO":
        session_code = override_mode
        auto_note = " (فلتر يدوي نشط)"
    else:
        if (weekday == 5 and time_dec >= 4.0) or weekday == 6 or (weekday == 0 and time_dec < 12.0):
            session_code = "LIVE_MARKET"
            auto_note = " (عطلة نهاية الأسبوع)"
        elif 12.0 <= time_dec < 17.5:
            session_code = "PRE_MARKET"
            auto_note = " (تلقائي)"
        elif 17.5 <= time_dec <= 23.999:
            session_code = "LIVE_MARKET"
            auto_note = " (تلقائي)"
        elif 0.0 <= time_dec < 4.0:
            session_code = "AFTER_HOURS"
            auto_note = " (تلقائي)"
        else:
            session_code = "LIVE_MARKET"
            auto_note = " (إغلاق السوق)"

    if session_code == "PRE_MARKET":
        return {"code": "PRE_MARKET", "title": f"🌅 فلتر ما قبل الافتتاح{auto_note}", "min_candle_vol": 5000, "min_target_session_vol": 15000, "min_rvol": 1.5, "time_str": f"{day_name} {time_str}"}
    elif session_code == "AFTER_HOURS":
        return {"code": "AFTER_HOURS", "title": f"🌙 فلتر ما بعد الإغلاق{auto_note}", "min_candle_vol": 3000, "min_target_session_vol": 10000, "min_rvol": 1.2, "time_str": f"{day_name} {time_str}"}
    else:
        return {"code": "LIVE_MARKET", "title": f"🔥 فلتر السوق الرسمي{auto_note}", "min_candle_vol": 40000, "min_target_session_vol": 100000, "min_rvol": 1.8, "time_str": f"{day_name} {time_str}"}

def discover_market_movers(min_p, max_p, max_float_m):
    discovered = []
    try:
        url = "https://scanner.tradingview.com/america/scan"
        payload = {
            "filter": [{"left": "close", "operation": "in_range", "right": [min_p, max_p]},
                       {"left": "volume", "operation": "greater", "right": 50000},
                       {"left": "is_primary", "operation": "equal", "right": True}],
            "options": {"lang": "en"}, "markets": ["america"],
            "symbols": {"query": {"types": ["stock"]}, "tickers": []},
            "columns": ["name", "close", "volume", "float_shares_outstanding"],
            "sort": {"sortBy": "relative_volume_10d_calc", "sortOrder": "desc"},
            "range": [0, 20]
        }
        resp = requests.post(url, json=payload, headers={"User-Agent": "Mozilla/5.0"}, timeout=4)
        if resp.status_code == 200:
            for item in resp.json().get("data", []):
                d = item.get("d", [])
                if len(d) >= 4:
                    sym = str(d[0])
                    fl_shares = d[3]
                    fl_m = round(fl_shares / 1e6, 2) if fl_shares else 8.5
                    if fl_m <= max_float_m:
                        st.session_state.float_cache[sym] = fl_m
                        discovered.append(sym)
    except Exception:
        pass
    combined = []
    for s in discovered + BASE_WATCHLIST:
        if s not in combined: combined.append(s)
    return combined[:15]

def get_float_millions(symbol):
    return st.session_state.float_cache.get(symbol, 8.5)

def get_stock_data(symbol, interval, period):
    if interval == "1m" and period not in ["1d", "5d"]:
        period = "5d"
    elif interval in ["5m", "15m"] and period in ["3mo", "6mo", "1y"]:
        period = "1mo"
        
    try:
        df = yf.download(symbol, period=period, interval=interval, prepost=True, progress=False)
        if isinstance(df.columns, pd.MultiIndex):
            df = df.xs(symbol, level=1, axis=1)
        if not df.empty and len(df) >= 20:
            return df.copy()
    except Exception:
        pass
    return pd.DataFrame()

def evaluate_stock_for_session(symbol, df_full, session_info, interval):
    if df_full.empty or len(df_full) < 20: return None
    try:
        df_et = df_full.tz_convert('America/New_York') if df_full.index.tz else df_full.tz_localize('UTC').tz_convert('America/New_York')
    except:
        df_et = df_full.copy()

    nonzero_df = df_et[df_et['Volume'] > 0]
    if nonzero_df.empty: return None

    df_chart = nonzero_df.copy()
    
    latest_date = nonzero_df.index[-1].date()
    day_df = df_et[df_et.index.date == latest_date]
    times = day_df.index.time

    if interval != "1d":
        pre_market_vol = int(day_df.loc[times < dtime(9, 30), 'Volume'].sum())
        regular_market_vol = int(day_df.loc[(times >= dtime(9, 30)) & (times < dtime(16, 0)), 'Volume'].sum())
        after_hours_vol = int(day_df.loc[times >= dtime(16, 0), 'Volume'].sum())
    else:
        pre_market_vol = 0
        regular_market_vol = int(day_df['Volume'].sum())
        after_hours_vol = 0
        
    total_day_vol = pre_market_vol + regular_market_vol + after_hours_vol

    df_chart['EMA9'] = df_chart['Close'].ewm(span=9, adjust=False).mean()
    df_chart['EMA20'] = df_chart['Close'].ewm(span=20, adjust=False).mean()
    df_chart['EMA50'] = df_chart['Close'].ewm(span=50, adjust=False).mean()
    df_chart['EMA200'] = df_chart['Close'].ewm(span=200, adjust=False).mean()

    tp = (df_chart['High'] + df_chart['Low'] + df_chart['Close']) / 3.0
    pv = tp * df_chart['Volume']
    df_chart['VWAP'] = pv.groupby(df_chart.index.date).cumsum() / df_chart['Volume'].replace(0, 1).groupby(df_chart.index.date).cumsum()
    df_chart['Vol_MA'] = df_chart['Volume'].rolling(window=10, min_periods=1).mean()

    delta = df_chart['Close'].diff()
    gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
    loss = (-1 * delta.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
    df_chart['RSI'] = (100 - (100 / (1 + gain / loss.replace(0, 1e-9)))).fillna(50.0)

    tp_diff = tp.diff()
    pos_mf = pd.Series(np.where(tp_diff > 0, pv, 0.0), index=df_chart.index).rolling(14).sum()
    neg_mf = pd.Series(np.where(tp_diff < 0, pv, 0.0), index=df_chart.index).rolling(14).sum()
    df_chart['MFI'] = (100 - (100 / (1 + pos_mf / neg_mf.replace(0, 1e-9)))).fillna(50.0)

    obv_dir = np.where(df_chart['Close'] > df_chart['Close'].shift(1), 1, np.where(df_chart['Close'] < df_chart['Close'].shift(1), -1, 0))
    df_chart['OBV'] = (obv_dir * df_chart['Volume']).cumsum()
    df_chart['OBV_EMA'] = df_chart['OBV'].ewm(span=10, adjust=False).mean()

    low_14 = df_chart['Low'].rolling(window=14).min()
    high_14 = df_chart['High'].rolling(window=14).max()
    df_chart['Stoch_K'] = (100 * ((df_chart['Close'] - low_14) / (high_14 - low_14).replace(0, 1e-9))).rolling(3).mean().fillna(50)
    df_chart['Stoch_D'] = df_chart['Stoch_K'].rolling(3).mean().fillna(50)

    candle_range = (df_chart['High'] - df_chart['Low']).replace(0, 1e-9)
    close_pos = (df_chart['Close'] - df_chart['Low']) / candle_range
    vol_ratio = df_chart['Volume'] / df_chart['Vol_MA'].replace(0, 1.0)
    
    rolling_high_15 = df_chart['High'].shift(1).rolling(15).max()
    rolling_low_15 = df_chart['Low'].shift(1).rolling(15).min()
    
    sweep_down = (df_chart['Low'] < rolling_low_15) & (close_pos >= 0.45) & (vol_ratio >= 1.25)
    sweep_up = (df_chart['High'] > rolling_high_15) & (close_pos <= 0.55) & (vol_ratio >= 1.25)
    df_chart['Sweep_Signal'] = np.where(sweep_down, 1, np.where(sweep_up, -1, 0))

    inst_weight = np.clip((((df_chart['Close']-df_chart['Low'])-(df_chart['High']-df_chart['Close']))/candle_range) + np.where(df_chart['Close']>=df_chart['VWAP'], 0.22, -0.22), -1.0, 1.0)
    df_chart['Inst_Flow'] = ((inst_weight * df_chart['Volume']).rolling(14).sum() / df_chart['Volume'].rolling(14).sum().replace(0, 1e-9)).fillna(0) * 100

    df_chart['MACD'] = df_chart['Close'].ewm(span=12).mean() - df_chart['Close'].ewm(span=26).mean()
    df_chart['Signal'] = df_chart['MACD'].ewm(span=9).mean()
    df_chart['Hist'] = df_chart['MACD'] - df_chart['Signal']

    scode = session_info['code']
    if scode == "PRE_MARKET": target_session_vol = pre_market_vol
    elif scode == "AFTER_HOURS": target_session_vol = after_hours_vol
    else: target_session_vol = regular_market_vol

    last_vol = int(nonzero_df['Volume'].iloc[-1])
    vol_ma_now = max(float(nonzero_df['Volume'].tail(11).iloc[:-1].mean()), 1.0)
    rvol = round(last_vol / vol_ma_now, 2)
    
    entry1 = float(df_chart['Close'].iloc[-1])
    change_pct = round(((entry1 - float(df_chart['Open'].iloc[0])) / max(float(df_chart['Open'].iloc[0]), 0.0001)) * 100, 2)
    
    score = (target_session_vol / 100000.0) + (rvol * 2.0)
    
    return {
        "symbol": symbol, "df": df_chart, "score": round(score, 2),
        "entry1": round(entry1, 4), "s1": round(entry1 * 0.96, 4), "r1": round(entry1 * 1.05, 4),
        "last_vol": last_vol, "last_vol_fmt": format_vol(last_vol),
        "vol_ma_fmt": format_vol(vol_ma_now), "rvol": rvol, "rvol_pct": int(rvol*100),
        "pre_vol": pre_market_vol, "pre_vol_fmt": format_vol(pre_market_vol),
        "reg_vol": regular_market_vol, "reg_vol_fmt": format_vol(regular_market_vol),
        "post_vol": after_hours_vol, "post_vol_fmt": format_vol(after_hours_vol),
        "total_vol": total_day_vol, "total_vol_fmt": format_vol(total_day_vol),
        "float_m": get_float_millions(symbol), "vwap": round(float(df_chart['VWAP'].iloc[-1]), 4),
        "ema9": round(float(df_chart['EMA9'].iloc[-1]), 4), "ema20": round(float(df_chart['EMA20'].iloc[-1]), 4),
        "ema50": round(float(df_chart['EMA50'].iloc[-1]), 4), "ema200": round(float(df_chart['EMA200'].iloc[-1]), 4),
        "rsi": round(float(df_chart['RSI'].iloc[-1]), 1), "mfi": round(float(df_chart['MFI'].iloc[-1]), 1),
        "obv": float(df_chart['OBV'].iloc[-1]), "obv_fmt": format_vol(float(df_chart['OBV'].iloc[-1])),
        "stoch_k": round(float(df_chart['Stoch_K'].iloc[-1]), 1), "stoch_d": round(float(df_chart['Stoch_D'].iloc[-1]), 1),
        "inst_flow": round(float(df_chart['Inst_Flow'].iloc[-1]), 1), "sweep_status": "محايد", "dist_pct": 0, "dist_status": "آمن",
        "signal_status": "تحت المراقبة", "alert_level": 1 if rvol > 2 else 0
    }

with st.sidebar:
    st.markdown("### ⚙️ إعدادات البحث والرادار")
    custom_symbol = st.text_input("🔍 بحث سهم خاص:", value="").strip().upper()
    col_p1, col_p2 = st.columns(2)
    with col_p1: min_price = st.number_input("أقل سعر ($):", value=0.40)
    with col_p2: max_price = st.number_input("أعلى سعر ($):", value=20.0)
    max_float = st.number_input("🪶 أقصى فلوت (مليون سهم):", value=20.0)
    discover_all = st.checkbox("🌎 فحص السوق الأمريكي بالكامل", value=True)
    st.markdown("---")
    auto_refresh = st.checkbox("⚡ التحديث التلقائي (Auto-Pilot)", value=True)
    refresh_sec = st.selectbox("⏱️ سرعة التحديث:", options=[15, 30, 60], index=1)
    
top_c1, top_c2, top_c3, top_c4 = st.columns([1.2, 1.2, 1.5, 1.0])
with top_c1:
    interval = st.selectbox("⏱️ الفريم الزمني:", options=list(TIMEFRAME_LABELS.keys()), index=1, format_func=lambda x: TIMEFRAME_LABELS[x])
with top_c2:
    active_period = st.selectbox("📅 نطاق البيانات (التاريخ):", options=list(PERIOD_LABELS.keys()), index=1, format_func=lambda x: PERIOD_LABELS[x])
with top_c3:
    session_mode = st.selectbox("🕒 فلترة الجلسة:", ["AUTO", "PRE_MARKET", "LIVE_MARKET", "AFTER_HOURS"], index=0)
with top_c4:
    st.write("")
    manual_refresh = st.button("📡 تحديث الأسعار الآن", type="primary", use_container_width=True)

if interval == "1m" and active_period not in ["1d", "5d"]:
    st.warning("⚠️ تنبيه: فريم 1 دقيقة يدعم بيانات حتى 5 أيام فقط (قيد من ياهو فاينانس)، سيتم ضبطه مؤقتاً لـ 5 أيام.")
elif interval in ["5m", "15m"] and active_period in ["3mo", "6mo", "1y"]:
    st.warning(f"⚠️ تنبيه: فريم {interval} يدعم بيانات حتى شهرين كحد أقصى للبيانات التاريخية.")

refresh_tick = st_autorefresh(interval=refresh_sec * 1000, key="live_radar_autorefresh") if auto_refresh and HAS_AUTOREFRESH else 0
session_info = get_riyadh_session_info(session_mode)

current_fetch_key = (interval, active_period, min_price, max_price, max_float, discover_all, custom_symbol)
need_fresh_network_fetch = (manual_refresh or not st.session_state.raw_market_data or st.session_state.last_fetch_key != current_fetch_key or (auto_refresh and refresh_tick != st.session_state.last_refresh_tick))

if need_fresh_network_fetch:
    with st.spinner(f"📡 جاري التحديث اللحظي..."):
        symbols = discover_market_movers(min_price, max_price, max_float) if discover_all else list(BASE_WATCHLIST)
        if custom_symbol and custom_symbol not in symbols: symbols.insert(0, custom_symbol)
        raw_dict = {sym: get_stock_data(sym, interval, active_period) for sym in symbols if not get_stock_data(sym, interval, active_period).empty}
        st.session_state.raw_market_data = raw_dict
        st.session_state.last_update_time = datetime.now(pytz.timezone('Asia/Riyadh')).strftime("%I:%M:%S %p")
    st.session_state.last_fetch_key = current_fetch_key
    st.session_state.last_refresh_tick = refresh_tick

results_raw = [evaluate_stock_for_session(sym, df_raw, session_info, interval) for sym, df_raw in st.session_state.raw_market_data.items()]
results = []
for r in results_raw:
    if r:
        if r['symbol'] == custom_symbol or (min_price <= r['entry1'] <= max_price and r['float_m'] <= max_float):
            results.append(r)
            
results.sort(key=lambda x: (1 if x['symbol'] == custom_symbol else 0, x['score']), reverse=True)

if results:
    st.session_state.selected_symbol = custom_symbol if custom_symbol and any(r['symbol'] == custom_symbol for r in results) else (st.session_state.selected_symbol if any(r['symbol'] == st.session_state.selected_symbol for r in results) else results[0]['symbol'])
    active_res = next((r for r in results if r['symbol'] == st.session_state.selected_symbol), results[0])
    
    st.markdown(f"#### 📈 الشارت التفاعلي اللحظي ({active_res['symbol']}) — الفريم: `{TIMEFRAME_LABELS[interval]}`")
    df_c = active_res['df']
    
    if len(df_c) > 1000: df_c = df_c.tail(1000) 
    x_labels = [ts.strftime("%Y-%m-%d %H:%M") for ts in df_c.index]
    
    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, row_heights=[0.6, 0.2, 0.2], vertical_spacing=0.03)
    fig.add_trace(go.Candlestick(x=x_labels, open=df_c['Open'], high=df_c['High'], low=df_c['Low'], close=df_c['Close'], name="السعر"), row=1, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['VWAP'], line=dict(color='white', width=1.5), name="VWAP"), row=1, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['EMA20'], line=dict(color='cyan', width=1.5), name="EMA 20"), row=1, col=1)
    
    fig.add_trace(go.Bar(x=x_labels, y=df_c['Volume'], marker_color=['#10b981' if c >= o else '#ef4444' for c, o in zip(df_c['Close'], df_c['Open'])], name="السيولة"), row=2, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['RSI'], line=dict(color='#a855f7'), name="RSI"), row=3, col=1)
    
    fig.update_layout(
        uirevision='constant',
        template="plotly_dark", height=800, xaxis_rangeslider_visible=False,
        paper_bgcolor="#0b1120", plot_bgcolor="#0b1120", margin=dict(l=10, r=40, t=10, b=10)
    )
    st.plotly_chart(fig, use_container_width=True)
else:
    st.warning("⚠️ لا توجد بيانات. تأكد من إعدادات البحث أو حالة اتصالك بالإنترنت.")
