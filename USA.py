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

ET_TZ = pytz.timezone('America/New_York')
RIYADH_TZ = pytz.timezone('Asia/Riyadh')
CHART_BARS = {"1m": 150, "5m": 120, "15m": 100, "1h": 85}
RESAMPLE_RULE = {"1m": None, "5m": "5min", "15m": "15min"}
HAS_FRAGMENT = hasattr(st, "fragment")

TIMEFRAME_LABELS = {
    "1m": "دقيقة واحدة (1m - سكالبينج لحظي)",
    "5m": "5 دقائق (5m - مضاربة سريعة)",
    "15m": "15 دقيقة (15m - تتبع الهيكل)",
    "1h": "ساعة (1h - اتجاه الجلسة)"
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
if "tv_ext_cache" not in st.session_state:
    st.session_state.tv_ext_cache = {}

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

def _et_clock_in_riyadh(h, m):
    """يحول توقيت نيويورك إلى توقيت الرياض لليوم الحالي (يراعي التوقيت الصيفي تلقائياً)"""
    now_et = datetime.now(ET_TZ)
    dt = ET_TZ.localize(datetime(now_et.year, now_et.month, now_et.day, h, m))
    r = dt.astimezone(RIYADH_TZ)
    hh = r.hour % 12 or 12
    suffix = "ص" if r.hour < 12 else "م"
    return f"{hh}:{r.minute:02d}{suffix}"

def bar_session(ts):
    t = ts.time()
    if t < dtime(9, 30):
        return "PRE"
    if t < dtime(16, 0):
        return "REG"
    return "POST"

def get_riyadh_session_info(override_mode="AUTO"):
    now_et = datetime.now(ET_TZ)
    now_riyadh = now_et.astimezone(RIYADH_TZ)
    t_et = now_et.time()
    time_str = now_riyadh.strftime("%I:%M:%S %p")
    days_ar = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
    day_name = days_ar[now_riyadh.weekday()]

    # الجلسة الفعلية الآن حسب توقيت نيويورك
    if now_et.weekday() >= 5:
        actual = "CLOSED_WEEKEND"
    elif dtime(4, 0) <= t_et < dtime(9, 30):
        actual = "PRE_MARKET"
    elif dtime(9, 30) <= t_et < dtime(16, 0):
        actual = "LIVE_MARKET"
    elif dtime(16, 0) <= t_et < dtime(20, 0):
        actual = "AFTER_HOURS"
    else:
        actual = "CLOSED_NIGHT"

    if override_mode != "AUTO":
        session_code = override_mode
        auto_note = " (فلتر يدوي نشط" + (" - مباشر الآن)" if override_mode == actual else ")")
    elif actual == "CLOSED_WEEKEND":
        session_code = "LIVE_MARKET"
        auto_note = " (عطلة نهاية الأسبوع - يعرض آخر جلسة رسمية)"
    elif actual == "CLOSED_NIGHT":
        session_code = "AFTER_HOURS"
        auto_note = " (السوق مغلق - يعرض آخر جلسة بعد الإغلاق)"
    else:
        session_code = actual
        auto_note = " (تلقائي - مباشر الآن)"

    is_live = (session_code == actual)
    pre_s, reg_s, post_s, post_e = (_et_clock_in_riyadh(4, 0), _et_clock_in_riyadh(9, 30),
                                    _et_clock_in_riyadh(16, 0), _et_clock_in_riyadh(20, 0))
    common = {"time_str": f"{day_name} {time_str}", "is_live": is_live,
              "today_et": now_et.date(), "actual": actual}

    if session_code == "PRE_MARKET":
        return {**common,
            "code": "PRE_MARKET",
            "title": f"🌅 فلتر ما قبل الافتتاح ({pre_s} - {reg_s}){auto_note}",
            "rule_desc": "يرتب الأسهم حسب سيولة Pre-Market فقط + شذوذ فوليوم الشمعة (RVol ≥ 1.8x) + التداول فوق VWAP و EMA 9",
            "color": "#f59e0b",
            "min_candle_vol": 8000,
            "min_target_session_vol": 25000,
            "min_rvol": 1.8,
        }
    elif session_code == "AFTER_HOURS":
        return {**common,
            "code": "AFTER_HOURS",
            "title": f"🌙 فلتر ما بعد الإغلاق ({post_s} - {post_e}){auto_note}",
            "rule_desc": "يرتب الأسهم حسب سيولة After-Hours الليلية فقط + الثبات فوق VWAP و EMA 20 (الأسهم ذات السيولة الليلية 0 تُستبعد لأسفل الجدول)",
            "color": "#818cf8",
            "min_candle_vol": 5000,
            "min_target_session_vol": 20000,
            "min_rvol": 1.5,
        }
    else:
        return {**common,
            "code": "LIVE_MARKET",
            "title": f"🔥 فلتر السوق الرسمي ({reg_s} - {post_s}){auto_note}",
            "rule_desc": "يرتب الأسهم حسب سيولة السوق الرسمي (Regular ≥ 100K) + فوليوم الشمعة (≥ 40K) + ترتيب EMA 9 > EMA 20 > VWAP وزخم MACD",
            "color": "#10b981",
            "min_candle_vol": 40000,
            "min_target_session_vol": 100000,
            "min_rvol": 1.8,
        }

TV_EXT_COLUMNS = ["name", "close", "change", "volume", "relative_volume_10d_calc", "float_shares_outstanding",
                  "premarket_volume", "postmarket_volume"]

def _tv_scan(filters, sort_by, limit=30):
    url = "https://scanner.tradingview.com/america/scan"
    payload = {
        "filter": filters,
        "options": {"lang": "en"},
        "markets": ["america"],
        "symbols": {"query": {"types": ["stock"]}, "tickers": []},
        "columns": TV_EXT_COLUMNS,
        "sort": {"sortBy": sort_by, "sortOrder": "desc"},
        "range": [0, limit]
    }
    resp = requests.post(url, json=payload, headers={"User-Agent": "Mozilla/5.0"}, timeout=6)
    if resp.status_code != 200:
        return []
    return resp.json().get("data", [])

def _store_tv_row(d):
    sym = str(d[0])
    st.session_state.tv_ext_cache[sym] = {
        "pre": int(d[6] or 0) if len(d) > 6 else 0,
        "post": int(d[7] or 0) if len(d) > 7 else 0,
    }
    return sym

def discover_market_movers(min_p, max_p, max_float_m, scode="LIVE_MARKET"):
    discovered = []
    base_filters = [
        {"left": "close", "operation": "in_range", "right": [min_p, max_p]},
        {"left": "exchange", "operation": "in_range", "right": ["AMEX", "NASDAQ", "NYSE"]},
        {"left": "is_primary", "operation": "equal", "right": True}
    ]
    # الإصلاح: قبل/بعد السوق نستخدم سيولة الجلسة الممتدة بدل فوليوم اليوم (اللي يكون صفر قبل الافتتاح)
    if scode == "PRE_MARKET":
        filters = base_filters + [{"left": "premarket_volume", "operation": "greater", "right": 20000}]
        sort_by = "premarket_volume"
    elif scode == "AFTER_HOURS":
        filters = base_filters + [{"left": "postmarket_volume", "operation": "greater", "right": 10000}]
        sort_by = "postmarket_volume"
    else:
        filters = base_filters + [{"left": "volume", "operation": "greater", "right": 50000}]
        sort_by = "relative_volume_10d_calc"
    try:
        rows = _tv_scan(filters, sort_by)
        if not rows and scode != "LIVE_MARKET":
            rows = _tv_scan(base_filters + [{"left": "volume", "operation": "greater", "right": 50000}],
                            "relative_volume_10d_calc")
        for item in rows:
            d = item.get("d", [])
            if len(d) >= 6:
                sym = str(d[0])
                if not sym.isalpha() or len(sym) > 5:
                    continue
                _store_tv_row(d)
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

def fetch_tv_extended(symbols):
    """يجلب سيولة ما قبل/بعد السوق من TradingView كبديل احتياطي لو ياهو رجّع فوليوم 0"""
    if not symbols:
        return
    try:
        rows = _tv_scan([
            {"left": "name", "operation": "in_range", "right": list(symbols)},
            {"left": "exchange", "operation": "in_range", "right": ["AMEX", "NASDAQ", "NYSE"]},
        ], "volume", limit=len(symbols) + 5)
        for item in rows:
            d = item.get("d", [])
            if len(d) >= 8:
                _store_tv_row(d)
    except Exception:
        pass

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

def _to_et(df):
    df = df.copy()
    if df.index.tz is None:
        df.index = df.index.tz_localize('UTC')
    df.index = df.index.tz_convert(ET_TZ)
    return df

def _clean_ohlcv(df):
    cols = [c for c in ["Open", "High", "Low", "Close", "Volume"] if c in df.columns]
    if len(cols) < 5:
        return pd.DataFrame()
    df = df[cols].dropna(subset=["Open", "High", "Low", "Close"]).copy()
    df["Volume"] = df["Volume"].fillna(0)
    return _to_et(df) if not df.empty else df

def _download(symbols, interval, period):
    out = {}
    try:
        raw = yf.download(symbols, period=period, interval=interval, prepost=True, group_by="ticker",
                          threads=True, progress=False, auto_adjust=False)
    except Exception:
        raw = pd.DataFrame()
    for sym in symbols:
        df = pd.DataFrame()
        try:
            if raw is not None and not raw.empty:
                if isinstance(raw.columns, pd.MultiIndex):
                    if sym in raw.columns.get_level_values(0):
                        df = raw[sym]
                    elif sym in raw.columns.get_level_values(1):
                        df = raw.xs(sym, axis=1, level=1)
                elif len(symbols) == 1:
                    df = raw
            df = _clean_ohlcv(df) if not df.empty else df
        except Exception:
            df = pd.DataFrame()
        if df.empty:
            try:
                df = _clean_ohlcv(yf.Ticker(sym).history(period=period, interval=interval, prepost=True))
            except Exception:
                df = pd.DataFrame()
        if not df.empty:
            out[sym] = df
    return out

def resample_ohlcv(df, rule, offset=None):
    if df.empty or not rule:
        return df
    agg = {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
    out = df.resample(rule, offset=offset, label="left", closed="left").agg(agg)
    return out.dropna(subset=["Open", "High", "Low", "Close"])

def get_market_data(symbols, interval):
    """
    الإصلاح الأساسي لما قبل/بعد السوق:
    ياهو كثيراً يرجّع شموع الجلسات الممتدة بفوليوم 0 على فريمات 5m/15m/1h،
    فنسحب فريم 1m مع prepost (فيه الفوليوم الحقيقي) ونجمّعه للفريم المطلوب.
    """
    symbols = [s for s in symbols if s]
    if not symbols:
        return {}
    fine = _download(symbols, "1m", "5d")
    native = _download(symbols, "60m", "2mo") if interval == "1h" else {}
    out = {}
    for sym in symbols:
        df1 = fine.get(sym, pd.DataFrame())
        if interval == "1h":
            df_n = native.get(sym, pd.DataFrame())
            if not df1.empty:
                rs = resample_ohlcv(df1, "60min", offset="30min")
                df = pd.concat([df_n[df_n.index < rs.index[0]], rs]) if not df_n.empty else rs
            else:
                df = df_n
        else:
            df = resample_ohlcv(df1, RESAMPLE_RULE[interval])
        if df is not None and len(df) >= 20:
            out[sym] = df
    return out

@st.cache_data(ttl=2, show_spinner=False)
def fetch_symbol_live(symbol, interval):
    return get_market_data([symbol], interval).get(symbol, pd.DataFrame())

def evaluate_stock_for_session(symbol, df_full, session_info, interval="5m"):
    if df_full is None or df_full.empty or len(df_full) < 20:
        return None

    try:
        df_et = _to_et(df_full)
    except Exception:
        df_et = df_full.copy()

    nonzero_df = df_et[df_et['Volume'] > 0]
    if nonzero_df.empty:
        nonzero_df = df_et

    # الإصلاح: اليوم المستهدف = آخر شمعة فعلية (حتى لو فوليومها 0)،
    # وإذا الجلسة شغالة الآن ولا يوجد تداول اليوم بعد → سيولة اليوم = 0 بدل عرض بيانات أمس
    today_et = session_info.get('today_et')
    latest_date = df_et.index[-1].date()
    is_stale = bool(session_info.get('is_live') and today_et and latest_date < today_et)
    target_date = today_et if is_stale else latest_date
    day_df = df_et[df_et.index.date == target_date]
    times = day_df.index.time

    pre_market_vol = int(day_df.loc[times < dtime(9, 30), 'Volume'].sum())
    regular_market_vol = int(day_df.loc[(times >= dtime(9, 30)) & (times < dtime(16, 0)), 'Volume'].sum())
    after_hours_vol = int(day_df.loc[times >= dtime(16, 0), 'Volume'].sum())
    # بديل احتياطي: لو ياهو رجّع فوليوم 0 للجلسة الممتدة الحالية نستخدم رقم TradingView
    tv_ext = st.session_state.get("tv_ext_cache", {}).get(symbol, {})
    if session_info.get('is_live'):
        if session_info['code'] == "PRE_MARKET" and pre_market_vol == 0 and tv_ext.get("pre"):
            pre_market_vol = int(tv_ext["pre"])
        elif session_info['code'] == "AFTER_HOURS" and after_hours_vol == 0 and tv_ext.get("post"):
            after_hours_vol = int(tv_ext["post"])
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

    # الإصلاح: لا نحذف شموع ما قبل/بعد السوق من الشارت حتى لو فوليومها صغير/صفر
    df_chart = df_et.tail(CHART_BARS.get(interval, 120)).copy()

    scode = session_info['code']
    if scode == "PRE_MARKET":
        session_candles = day_df.loc[(times < dtime(9, 30)) & (day_df['Volume'] > 0)]
        target_session_vol = pre_market_vol
        session_label_short = "ما قبل السوق"
    elif scode == "AFTER_HOURS":
        session_candles = day_df.loc[(times >= dtime(16, 0)) & (day_df['Volume'] > 0)]
        target_session_vol = after_hours_vol
        session_label_short = "ما بعد الإغلاق"
    else:
        session_candles = day_df.loc[(times >= dtime(9, 30)) & (times < dtime(16, 0)) & (day_df['Volume'] > 0)]
        target_session_vol = regular_market_vol
        session_label_short = "السوق الرسمي"

    if not session_candles.empty:
        last_vol = int(session_candles['Volume'].iloc[-1])
        prev_10 = session_candles['Volume'].tail(11).iloc[:-1]
        vol_ma_now = float(prev_10.mean()) if not prev_10.empty else float(nonzero_df['Volume'].tail(10).mean())
    elif session_info.get('is_live'):
        last_vol = 0
        vol_ma_now = float(nonzero_df['Volume'].tail(10).mean())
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
    # الإصلاح: التغير يُحسب من إغلاق الجلسة الرسمية السابقة (مثل منصات التداول) وليس من أول شمعة ما قبل السوق
    all_times = df_et.index.time
    reg_mask_all = (all_times >= dtime(9, 30)) & (all_times < dtime(16, 0))
    prior_reg = df_et[reg_mask_all & (df_et.index.date < target_date)]
    if not prior_reg.empty:
        prev_close = float(prior_reg['Close'].iloc[-1])
    elif not day_df.empty:
        prev_close = float(day_df['Open'].iloc[0])
    else:
        prev_close = float(df_chart['Open'].iloc[0])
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
        inst_status_desc = "🏦 تجميع مؤسساتي كثيف (شراء صناديق قوي)"
    elif inst_flow_now >= 10:
        inst_status_desc = "🏛️ دخول سيولة مؤسسات إيجابي (دعم شرائي)"
    elif inst_flow_now <= -25:
        inst_status_desc = "🔻 تخارج مؤسساتي حاد (بيع صناديق كثيف)"
    elif inst_flow_now <= -10:
        inst_status_desc = "⚠️ ضغط بيعي مؤسساتي (تخفيف مراكز)"
    else:
        inst_status_desc = "⚖️ سيولة مؤسسات محايدة (ترقب وتوازن)"

    if sweep_now == 1:
        sweep_status_desc = "🎯 سحب سيولة شرائي الآن (كسر قاع وارتداد)"
        sweep_effective = 1
    elif 1 in recent_sweeps[:-1] and entry1 >= s1:
        sweep_status_desc = "🟢 ارتداد نشط بعد سحب سيولة سفلي (تأكيد دخول)"
        sweep_effective = 1
    elif sweep_now == -1:
        sweep_status_desc = "⚠️ سحب سيولة علوي الآن (مصيدة قمة ورفض)"
        sweep_effective = -1
    elif -1 in recent_sweeps[:-1]:
        sweep_status_desc = "🔻 ضغط سلبي بعد سحب سيولة علوي (رفض قمة)"
        sweep_effective = -1
    else:
        sweep_status_desc = "⚖️ مسار طبيعي (لا يوجد كسر وهمي حالي)"
        sweep_effective = 0

    if dist_press_now >= 55:
        dist_status_desc = "🚨 تصريف حاد وخطير (بيع كثيف ورفض علوي)"
    elif dist_press_now >= 35:
        dist_status_desc = "⚠️ بداية تصريف وضغط بيعي (انتبه للذيول)"
    elif dist_press_now >= 18:
        dist_status_desc = "🟡 جني أرباح طبيعي (تهدئة مقبولة)"
    else:
        dist_status_desc = "🟢 آمن — لا يوجد تصريف (تمسك شرائي)"

    smart_money_summary = (
        f"**تحليل السيولة الذكية (Smart Money):** "
        f"تدفق المؤسسات يسجل **{inst_flow_now:+.1f}%** ({inst_status_desc})، "
        f"ومعدل ضغط التصريف بآخر 10 شمعات عند **{dist_press_now:.1f}%** ({dist_status_desc})، "
        f"بينما حالة صانع السوق تشير إلى: **{sweep_status_desc}**."
    )

    if scode == "PRE_MARKET":
        if pre_market_vol == 0:
            signal_status = "💤 لا توجد سيولة ما قبل السوق (0 سهم)"
            signal_color, alert_level = "#64748b", 0
            score = -50.0 + (total_day_vol / 1_000_000.0)
        elif pre_market_vol >= session_info['min_target_session_vol'] and rvol >= session_info['min_rvol'] and above_vwap and above_ema9:
            signal_status = "🌅🚀 اختراق ما قبل السوق (Pre-Market Breakout)"
            signal_color, alert_level = "#10b981", 2
            score = 150.0 + (pre_market_vol / 10000.0) + (rvol * 10.0) + change_pct
        elif pre_market_vol >= 10000 and above_vwap:
            signal_status = "🌅⚡ تجميع مبكر قبل الافتتاح (فوق VWAP)"
            signal_color, alert_level = "#38bdf8", 1
            score = 90.0 + (pre_market_vol / 10000.0) + (rvol * 5.0)
        else:
            signal_status = f"🌅⏳ سيولة صباحية ضعيفة ({format_vol(pre_market_vol)})"
            signal_color, alert_level = "#f59e0b", 0
            score = 20.0 + (pre_market_vol / 10000.0) + rvol

    elif scode == "AFTER_HOURS":
        if after_hours_vol == 0:
            signal_status = "💤 خامل بعد الإغلاق (سيولة الجلسة 0)"
            signal_color, alert_level = "#64748b", 0
            score = -50.0 + (regular_market_vol / 1_000_000.0)
        elif after_hours_vol >= session_info['min_target_session_vol'] and rvol >= session_info['min_rvol'] and above_vwap and above_ema20:
            signal_status = "🌙🚀 انفجار ما بعد الإغلاق (After-Hours Runner)"
            signal_color, alert_level = "#10b981", 2
            score = 150.0 + (after_hours_vol / 10000.0) + (rvol * 10.0) + change_pct
        elif after_hours_vol >= 5000 and above_vwap:
            signal_status = "🌙⚡ نشاط ليلي إيجابي فوق VWAP"
            signal_color, alert_level = "#818cf8", 1
            score = 90.0 + (after_hours_vol / 10000.0) + (rvol * 5.0)
        else:
            signal_status = f"🌙⏳ تداول ليلي محدود ({format_vol(after_hours_vol)})"
            signal_color, alert_level = "#94a3b8", 0
            score = 20.0 + (after_hours_vol / 10000.0) + rvol

    else:
        if regular_market_vol >= session_info['min_target_session_vol'] and last_vol >= session_info['min_candle_vol'] and rvol >= session_info['min_rvol'] and above_vwap:
            if above_ema9 and above_ema20 and rsi_safe and macd_hist_now >= 0:
                signal_status = "🔥🚀 دخول فوري (سيولة رسمية + فوق VWAP & EMA 9/20)"
                signal_color, alert_level = "#10b981", 2
                score = 150.0 + (regular_market_vol / 100000.0) + (rvol * 8.0) + change_pct + (inst_flow_now * 0.2)
            elif not rsi_safe:
                signal_status = f"⚠️ تشبع شرائي (RSI={rsi_now}) انتظر التهدئة"
                signal_color, alert_level = "#fbbf24", 1
                score = 85.0 + (regular_market_vol / 200000.0) + rvol
            else:
                signal_status = "⚠️ تهدئة مؤقتة (راقب ارتداد EMA 20)"
                signal_color, alert_level = "#fbbf24", 1
                score = 80.0 + (regular_market_vol / 200000.0) + rvol
        elif regular_market_vol >= 80000 and above_vwap and above_ema20:
            signal_status = "⚡ صيد مبكر بالسوق الرسمي (فوق VWAP & EMA20)"
            signal_color, alert_level = "#38bdf8", 1
            score = 95.0 + (regular_market_vol / 150000.0) + (rvol * 4.0)
        else:
            signal_status = "⏳ تحت المراقبة (بانتظار دخول سيولة رسمية)"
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
        "alert_level": alert_level,
        "last_bar_time": df_et.index[-1], "is_stale": is_stale,
        "prev_close": round(prev_close, 4)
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
        return "❌ لا ينصح للشراء (خارج نطاق السعر/الفلوت المحدد)"
    if plan['total_shares'] <= 0:
        return "❌ لا ينصح للشراء (رأس المال/المخاطرة لا تكفي)"
    if res['inst_flow'] < -20 or res['dist_pct'] >= 55:
        return "❌ لا ينصح للشراء (مرصود تصريف مؤسسي واضح)"
    if res['sweep_val'] == -1 and res['dist_pct'] >= 35:
        return "⚠️ احذر الشراء الآن (مصيدة قمة وسحب سيولة علوي)"
    if res['alert_level'] == 2:
        return "✅ ينصح للشراء الآن (مطابق لشروط المؤسسات)"
    elif res['alert_level'] == 1:
        if res['rsi'] > 75 or res['mfi'] > 80:
            return "⚠️ لا ينصح للشراء الفوري (انتظر تهدئة RSI/MFI)"
        return "✅ ينصح للشراء التدريجي (دعم مؤسسي نشط)"
    else:
        if res['sweep_val'] == 1 and res['inst_flow'] >= 10:
            return "✅ فرصة ارتداد بعد سحب سيولة سفلي ودعم مؤسسي"
        return "❌ لا ينصح للشراء حالياً (ضعف السيولة)"

# ===================== تاريخ السهم (فترات طويلة) =====================
HIST_PERIODS = {
    "1mo": "شهر",
    "3mo": "3 شهور",
    "6mo": "6 شهور",
    "1y": "سنة",
    "2y": "سنتين",
    "5y": "5 سنوات",
    "max": "أقصى حد متاح (منذ الإدراج)",
}
HIST_INTERVAL_LABELS = {"1h": "شموع ساعة", "1d": "شموع يومية", "1wk": "شموع أسبوعية", "1mo": "شموع شهرية"}

def allowed_hist_intervals(period):
    # حدود ياهو: فريم الساعة متاح لآخر سنتين تقريباً فقط
    if period == "1mo":
        return ["1h", "1d"]
    if period in ("3mo", "6mo", "1y"):
        return ["1d", "1h", "1wk"]
    if period == "2y":
        return ["1d", "1wk"]
    if period == "5y":
        return ["1d", "1wk", "1mo"]
    return ["1wk", "1d", "1mo"]

@st.cache_data(ttl=600, show_spinner=False)
def fetch_history(symbol, period, interval):
    try:
        df = yf.Ticker(symbol).history(period=period, interval=interval, auto_adjust=True, prepost=False)
    except Exception:
        return pd.DataFrame()
    if df is None or df.empty:
        return pd.DataFrame()
    return df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"])

def render_history_chart(symbol):
    hc1, hc2 = st.columns(2)
    with hc1:
        period = st.selectbox("📅 الفترة التاريخية:", options=list(HIST_PERIODS.keys()), index=3,
                              format_func=lambda x: HIST_PERIODS[x], key="hist_period")
    with hc2:
        opts = allowed_hist_intervals(period)
        h_interval = st.selectbox("🕯️ نوع الشموع:", options=opts, index=0,
                                  format_func=lambda x: HIST_INTERVAL_LABELS[x], key=f"hist_interval_{period}")

    with st.spinner(f"📜 جاري تحميل تاريخ {symbol}..."):
        dfh = fetch_history(symbol, period, h_interval)
    if dfh.empty or len(dfh) < 3:
        st.warning("⚠️ لا توجد بيانات تاريخية كافية لهذا السهم في الفترة المختارة.")
        return

    dfh = dfh.copy()
    close = dfh['Close']
    dfh['EMA20'] = close.ewm(span=20, adjust=False).mean()
    dfh['EMA50'] = close.ewm(span=50, adjust=False).mean()
    dfh['EMA200'] = close.ewm(span=200, adjust=False).mean()
    dfh['Vol_MA'] = dfh['Volume'].rolling(20, min_periods=1).mean()
    delta = close.diff()
    avg_gain = delta.clip(lower=0).ewm(alpha=1/14, min_periods=14, adjust=False).mean()
    avg_loss = (-delta.clip(upper=0)).ewm(alpha=1/14, min_periods=14, adjust=False).mean()
    dfh['RSI'] = (100 - 100 / (1 + avg_gain / avg_loss.replace(0, 1e-9))).fillna(50.0)
    macd = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
    dfh['MACD'] = macd
    dfh['Signal'] = macd.ewm(span=9, adjust=False).mean()
    dfh['Hist'] = dfh['MACD'] - dfh['Signal']

    # إحصائيات الفترة
    first_c, last_c = float(close.iloc[0]), float(close.iloc[-1])
    hi_idx, lo_idx = dfh['High'].idxmax(), dfh['Low'].idxmin()
    period_high, period_low = float(dfh['High'].max()), float(dfh['Low'].min())
    chg = (last_c - first_c) / max(first_c, 1e-9) * 100
    from_high = (last_c - period_high) / max(period_high, 1e-9) * 100
    from_low = (last_c - period_low) / max(period_low, 1e-9) * 100
    date_fmt = "%Y-%m-%d %H:%M" if h_interval == "1h" else "%Y-%m-%d"

    s1, s2, s3, s4, s5 = st.columns(5)
    with s1:
        st.metric("📈 أداء الفترة", f"{chg:+.1f}%", delta=f"من ${first_c:.4f} إلى ${last_c:.4f}", delta_color="off")
    with s2:
        st.metric("🔺 أعلى سعر بالفترة", f"${period_high:.4f}", delta=f"{from_high:+.1f}% عن السعر الحالي — {hi_idx.strftime(date_fmt)}", delta_color="off")
    with s3:
        st.metric("🔻 أقل سعر بالفترة", f"${period_low:.4f}", delta=f"{from_low:+.1f}% فوقه — {lo_idx.strftime(date_fmt)}", delta_color="off")
    with s4:
        st.metric("📊 متوسط الفوليوم", format_vol(dfh['Volume'].mean()), delta=f"أعلى فوليوم: {format_vol(dfh['Volume'].max())}", delta_color="off")
    with s5:
        st.metric("📅 بداية البيانات", dfh.index[0].strftime("%Y-%m-%d"), delta=f"{len(dfh):,} شمعة", delta_color="off")

    x_labels = [ts.strftime(date_fmt) for ts in dfh.index]
    fig = make_subplots(
        rows=4, cols=1, shared_xaxes=True, vertical_spacing=0.03,
        row_heights=[0.55, 0.15, 0.15, 0.15],
        subplot_titles=(
            f"تاريخ سهم {symbol} — {HIST_PERIODS[period]} ({HIST_INTERVAL_LABELS[h_interval]}) + EMA 20/50/200",
            "الفوليوم + متوسط 20", "RSI (14)", "MACD"
        )
    )
    fig.add_trace(go.Candlestick(x=x_labels, open=dfh['Open'], high=dfh['High'], low=dfh['Low'], close=dfh['Close'],
                                 name="السعر", increasing_line_color='#10b981', decreasing_line_color='#ef4444'), row=1, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=dfh['EMA20'], name='EMA 20', line=dict(color='#06b6d4', width=1.6)), row=1, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=dfh['EMA50'], name='EMA 50', line=dict(color='#f59e0b', width=1.6)), row=1, col=1)
    if len(dfh) >= 60:
        fig.add_trace(go.Scatter(x=x_labels, y=dfh['EMA200'], name='EMA 200', line=dict(color='#a855f7', width=2.0)), row=1, col=1)
    fig.add_hline(y=period_high, line_dash="dot", line_color="#ef4444", annotation_text=f"أعلى: ${period_high:.4f}", annotation_position="top left", row=1, col=1)
    fig.add_hline(y=period_low, line_dash="dot", line_color="#10b981", annotation_text=f"أدنى: ${period_low:.4f}", annotation_position="bottom left", row=1, col=1)

    vol_colors = ['#10b981' if c >= o else '#ef4444' for c, o in zip(dfh['Close'], dfh['Open'])]
    fig.add_trace(go.Bar(x=x_labels, y=dfh['Volume'], name="الفوليوم", marker_color=vol_colors), row=2, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=dfh['Vol_MA'], name="Vol MA 20", line=dict(color='#facc15', width=1.5)), row=2, col=1)

    fig.add_trace(go.Scatter(x=x_labels, y=dfh['RSI'], name='RSI', line=dict(color='#a855f7', width=1.8)), row=3, col=1)
    fig.add_hline(y=70, line_dash="dash", line_color="#ef4444", row=3, col=1)
    fig.add_hline(y=30, line_dash="dash", line_color="#10b981", row=3, col=1)
    fig.update_yaxes(range=[0, 100], row=3, col=1)

    fig.add_trace(go.Bar(x=x_labels, y=dfh['Hist'], name="MACD Hist",
                         marker_color=['#ef4444' if v < 0 else '#10b981' for v in dfh['Hist']]), row=4, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=dfh['MACD'], name="MACD", line=dict(color='#3b82f6', width=1.4)), row=4, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=dfh['Signal'], name="Signal", line=dict(color='#f97316', width=1.4)), row=4, col=1)

    for annotation in fig['layout']['annotations']:
        annotation['font'] = dict(size=12, color='#38bdf8', family='Tahoma')
    fig.update_xaxes(type='category', nticks=14, gridcolor='#1e293b')
    fig.update_yaxes(gridcolor='#1e293b', side='right')
    if st.session_state.get("hist_log"):
        fig.update_yaxes(type="log", row=1, col=1)
    fig.update_layout(
        template="plotly_dark", height=1000, xaxis_rangeslider_visible=False,
        paper_bgcolor="#0b1120", plot_bgcolor="#0b1120", dragmode="pan",
        uirevision=f"hist-{symbol}-{period}-{h_interval}",
        margin=dict(l=25, r=60, t=80, b=35),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5,
                    bgcolor="rgba(15, 23, 42, 0.85)", font=dict(size=11))
    )
    st.plotly_chart(fig, use_container_width=True, key=f"hist_chart_{symbol}",
                    config={"scrollZoom": True})
    st.checkbox("📐 مقياس لوغاريتمي (أوضح للأسهم اللي تحركت بقوة)", key="hist_log")
    st.caption("💡 الأسعار معدّلة حسب التجزئة والدمج العكسي (Reverse Split)، فالأسعار القديمة قد تظهر أعلى بكثير من سعر التداول وقتها. "
               "اسحب الشارت للتنقل، وعجلة الماوس للتكبير.")

SESSION_AR = {"PRE": "🌅 ما قبل السوق", "REG": "🔥 السوق الرسمي", "POST": "🌙 ما بعد الإغلاق"}

def build_chart(active_res, plan, interval, split_e1):
    df_c = active_res['df']
    x_labels = [ts.astimezone(RIYADH_TZ).strftime("%m/%d %H:%M") for ts in df_c.index]
    sym = active_res['symbol']

    fig = make_subplots(
        rows=8, cols=1, shared_xaxes=True, vertical_spacing=0.028,
        row_heights=[0.32, 0.09, 0.10, 0.10, 0.10, 0.10, 0.09, 0.10],
        subplot_titles=(
            f"حركة السعر ({sym} - فريم {interval}) + VWAP + المتوسطات + سحب السيولة",
            "فوليوم الشمعة النشطة + متوسط السيولة (Vol MA 10)",
            "دخول المؤسسات والسيولة الكبرى (Inst Flow %) + خط ضغط التصريف (Dist %)",
            "مؤشر تدفق السيولة (MFI 14 — خطوط 80 و 20)",
            "مؤشر التوازن الحجمي للسيولة (OBV + OBV EMA 10)",
            "مؤشر ستوكاستيك (Stochastic 14, 3, 3 — %K و %D)",
            "مؤشر القوة النسبية (RSI 14 — خط 70 و 30)",
            "مؤشر الزخم والاتجاه (MACD)"
        )
    )

    fig.add_trace(go.Candlestick(
        x=x_labels, open=df_c['Open'], high=df_c['High'], low=df_c['Low'], close=df_c['Close'],
        name="السعر", increasing_line_color='#10b981', decreasing_line_color='#ef4444'
    ), row=1, col=1)

    fig.add_trace(go.Scatter(x=x_labels, y=df_c['VWAP'], mode='lines', name='VWAP (أبيض)', line=dict(color='#ffffff', width=2.2)), row=1, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['EMA9'], mode='lines', name='EMA 9 (وردي)', line=dict(color='#ec4899', width=1.6, dash='dot')), row=1, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['EMA20'], mode='lines', name='EMA 20 (سماوي)', line=dict(color='#06b6d4', width=2.0)), row=1, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['EMA50'], mode='lines', name='EMA 50 (برتقالي)', line=dict(color='#f59e0b', width=1.8)), row=1, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['EMA200'], mode='lines', name='EMA 200 (بنفسجي)', line=dict(color='#a855f7', width=2.4)), row=1, col=1)

    bull_sweep_mask = df_c['Sweep_Signal'] == 1
    bear_sweep_mask = df_c['Sweep_Signal'] == -1
    if bull_sweep_mask.any():
        fig.add_trace(go.Scatter(
            x=[x_labels[i] for i, m in enumerate(bull_sweep_mask) if m],
            y=(df_c.loc[bull_sweep_mask, 'Low'] * 0.994),
            mode='markers', name='سحب سيولة شرائي (قاع)',
            marker=dict(symbol='triangle-up', size=11, color='#22c55e', line=dict(width=1, color='#ffffff'))
        ), row=1, col=1)
    if bear_sweep_mask.any():
        fig.add_trace(go.Scatter(
            x=[x_labels[i] for i, m in enumerate(bear_sweep_mask) if m],
            y=(df_c.loc[bear_sweep_mask, 'High'] * 1.006),
            mode='markers', name='سحب سيولة بيعي (مصيدة قمة)',
            marker=dict(symbol='triangle-down', size=11, color='#ef4444', line=dict(width=1, color='#ffffff'))
        ), row=1, col=1)

    fig.add_hrect(
        y0=plan['safe_stop'], y1=active_res['s1'], fillcolor="rgba(239, 68, 68, 0.18)",
        line_width=0, annotation_text="منطقة التلاعب (Stop Hunting / Liquidity Pool)",
        annotation_position="bottom left", annotation_font_color="#fca5a5", row=1, col=1
    )
    fig.add_hline(y=active_res['s1'], line_dash="dot", line_width=1.5, line_color="#fbbf24", annotation_text=f"الدعم: ${active_res['s1']:.4f}", annotation_position="top right", row=1, col=1)
    fig.add_hline(y=active_res['r1'], line_dash="dot", line_width=1.5, line_color="#c084fc", annotation_text=f"المقاومة: ${active_res['r1']:.4f}", annotation_position="bottom right", row=1, col=1)
    fig.add_hline(y=active_res['entry1'], line_dash="solid", line_width=1.4, line_color="#38bdf8", annotation_text=f"السعر الحالي / الدخول 1: ${active_res['entry1']:.4f}", annotation_position="top left", row=1, col=1)
    if split_e1 < 100:
        fig.add_hline(y=plan['entry2'], line_dash="dot", line_width=1.4, line_color="#a5b4fc", annotation_text=f"الدخول 2: ${plan['entry2']:.4f}", annotation_position="bottom left", row=1, col=1)
    fig.add_hline(y=plan['safe_stop'], line_width=2.2, line_color="#ef4444", annotation_text=f"✖ الوقف: ${plan['safe_stop']:.4f}", annotation_position="bottom left", row=1, col=1)
    fig.add_hline(y=plan['target1'], line_dash="dash", line_color="#10b981", annotation_text=f"الهدف 1: ${plan['target1']:.4f}", annotation_position="top left", row=1, col=1)

    vol_colors = ['#10b981' if c >= o else '#ef4444' for c, o in zip(df_c['Close'], df_c['Open'])]
    fig.add_trace(go.Bar(x=x_labels, y=df_c['Volume'], name="السيولة (Volume)", marker_color=vol_colors), row=2, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['Vol_MA'], name="Vol MA 10", line=dict(color='#facc15', width=1.8)), row=2, col=1)

    inst_colors = ['#10b981' if v >= 0 else '#ef4444' for v in df_c['Inst_Flow']]
    fig.add_trace(go.Bar(x=x_labels, y=df_c['Inst_Flow'], name="دخول المؤسسات (%)", marker_color=inst_colors), row=3, col=1)
    fig.add_trace(go.Scatter(x=x_labels, y=df_c['Distribution_Pressure'], mode='lines', name="ضغط التصريف (%)", line=dict(color='#fbbf24', width=1.8, dash='dot')), row=3, col=1)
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

    # تظليل شموع ما قبل السوق (برتقالي) وما بعد الإغلاق (بنفسجي) حتى تميزها على الشارت
    sess_tags = [bar_session(ts) for ts in df_c.index]
    seg_start = 0
    for i in range(1, len(sess_tags) + 1):
        if i == len(sess_tags) or sess_tags[i] != sess_tags[seg_start]:
            tag = sess_tags[seg_start]
            if tag != "REG":
                fig.add_vrect(
                    x0=x_labels[seg_start], x1=x_labels[i - 1],
                    fillcolor="#f59e0b" if tag == "PRE" else "#818cf8",
                    opacity=0.10, line_width=0, layer="below", row="all", col=1
                )
            seg_start = i

    for annotation in fig['layout']['annotations']:
        annotation['font'] = dict(size=12, color='#38bdf8', family='Tahoma')

    fig.update_xaxes(type='category', nticks=16, gridcolor='#1e293b')
    fig.update_yaxes(gridcolor='#1e293b', side='right')
    fig.update_layout(
        template="plotly_dark",
        height=1520,
        uirevision=f"{sym}-{interval}",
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

    return fig

def render_live_chart(base_res, interval, session_info, capital, risk_pct, buffer_pct, split_e1, live_on):
    """يُعاد تشغيله تلقائياً كل X ثواني (st.fragment) فيتحرك الشارت بدون إعادة تحميل الصفحة"""
    active_res = base_res
    if live_on:
        try:
            df_live = fetch_symbol_live(base_res['symbol'], interval)
            if df_live is not None and not df_live.empty:
                fresh = evaluate_stock_for_session(base_res['symbol'], df_live, session_info, interval)
                if fresh:
                    active_res = fresh
        except Exception:
            pass
    plan = compute_trade_plan(active_res, capital, risk_pct, buffer_pct, split_e1)

    last_ts = active_res['last_bar_time']
    lc1, lc2, lc3, lc4 = st.columns(4)
    with lc1:
        st.metric("💲 السعر اللحظي", f"${active_res['entry1']:.4f}",
                  delta=f"{active_res['change_pct']:+.2f}% من إغلاق أمس (${active_res['prev_close']:.4f})")
    with lc2:
        st.metric("🕯️ جلسة آخر شمعة", SESSION_AR[bar_session(last_ts)])
    with lc3:
        st.metric("⏱️ وقت آخر شمعة (الرياض)", last_ts.astimezone(RIYADH_TZ).strftime("%I:%M %p"))
    with lc4:
        st.metric("🔄 آخر تحديث للشارت", datetime.now(RIYADH_TZ).strftime("%I:%M:%S %p"))
    if active_res.get('is_stale'):
        st.warning("⚠️ الجلسة شغالة الآن لكن لا توجد صفقات لهذا السهم اليوم بعد — الشارت يعرض آخر شموع متاحة.")

    fig = build_chart(active_res, plan, interval, split_e1)
    st.plotly_chart(fig, use_container_width=True, key=f"live_chart_{active_res['symbol']}_{interval}")


with st.sidebar:
    st.markdown("### ⚙️ إعدادات البحث والرادار")
    custom_symbol = st.text_input("🔍 بحث سهم خاص (يُضاف للرادار فوراً):", value="", placeholder="مثال: SOUN أو OMH").strip().upper()

    col_p1, col_p2 = st.columns(2)
    with col_p1:
        min_price = st.number_input("أقل سعر ($):", value=0.40, step=0.10, min_value=0.05)
    with col_p2:
        max_price = st.number_input("أعلى سعر ($):", value=20.0, step=1.0, min_value=1.0)

    max_float = st.number_input("🪶 أقصى فلوت (مليون سهم):", value=20.0, step=1.0, min_value=1.0)
    discover_all = st.checkbox("🌎 فحص السوق الأمريكي بالكامل", value=True)
    audio_enabled = st.checkbox("🔊 تفعيل الإنذار الصوتي للفرص", value=True)

    st.markdown("---")
    st.markdown("### 🤖 التحديث التلقائي الحقيقي (Auto-Pilot)")
    auto_refresh = st.checkbox("⚡ تفعيل التحديث التلقائي المباشر", value=True)
    refresh_sec = st.selectbox("⏱️ سرعة تحديث البيانات:", options=[20, 30, 60], index=1, format_func=lambda x: f"كل {x} ثانية")
    live_chart_on = st.checkbox("📈 شارت لحظي (يتحرك بدون تحديث الصفحة)", value=True)
    live_chart_sec = st.selectbox("⏱️ سرعة تحديث الشارت اللحظي:", options=[3, 5, 10, 15], index=1, format_func=lambda x: f"كل {x} ثواني")
    if not HAS_FRAGMENT:
        st.caption("⚠️ الشارت اللحظي يحتاج Streamlit 1.37 أو أحدث: pip install -U streamlit")

    st.markdown("---")
    st.markdown("### 💰 إدارة رأس المال والخطة")
    capital = st.number_input("رأس المال ($):", value=5000.0, step=500.0, min_value=100.0)
    risk_pct = st.slider("نسبة المخاطرة (%):", min_value=0.5, max_value=5.0, value=2.0, step=0.5)
    buffer_pct = st.slider("هامش أمان الوقف (% تحت الدعم):", min_value=0.5, max_value=6.0, value=2.0, step=0.5)
    split_e1 = st.slider("نسبة الدخول الأول (%):", min_value=20, max_value=100, value=60, step=10)

    if st.button("🔊 تجربة صوت الإنذار الجديد الآن", use_container_width=True):
        trigger_sound_alert("buy")

top_c1, top_c2, top_c3 = st.columns([1.4, 1.8, 1.0])
with top_c1:
    interval = st.selectbox("⏱️ اختر الفريم الزمني للرادار والشارت:", options=["1m", "5m", "15m", "1h"], index=1, format_func=lambda x: TIMEFRAME_LABELS[x])
with top_c2:
    session_mode = st.selectbox(
        "🕒 اختر نظام فلترة الجلسة (يغيّر الترتيب والشروط فوراً):",
        options=["AUTO", "PRE_MARKET", "LIVE_MARKET", "AFTER_HOURS"],
        index=0,
        format_func=lambda x: {
            "AUTO": "🤖 تلقائي ذكي (حسب توقيت الرياض)",
            "PRE_MARKET": "🌅 فلتر ما قبل السوق (يركز على سيولة Pre-Market)",
            "LIVE_MARKET": "🔥 فلتر السوق الرسمي (يركز على سيولة Regular)",
            "AFTER_HOURS": "🌙 فلتر ما بعد الإغلاق (يركز على سيولة After-Hours)"
        }[x]
    )
with top_c3:
    st.write("")
    manual_refresh = st.button("📡 فحص وتحديث الأسعار الآن", type="primary", use_container_width=True)

refresh_tick = 0
if auto_refresh and HAS_AUTOREFRESH:
    refresh_tick = st_autorefresh(interval=refresh_sec * 1000, key="live_radar_autorefresh")

session_info = get_riyadh_session_info(session_mode)

def fetch_fresh_market_data():
    with st.spinner(f"📡 جاري سحب أحدث الشموع والسيولة على فريم ({interval})..."):
        symbols = discover_market_movers(min_price, max_price, max_float, session_info['code']) if discover_all else list(BASE_WATCHLIST)
        if custom_symbol and custom_symbol not in symbols:
            symbols.insert(0, custom_symbol)

        fetch_tv_extended(symbols)
        st.session_state.raw_market_data = get_market_data(symbols, interval)
        tz = pytz.timezone('Asia/Riyadh')
        st.session_state.last_update_time = datetime.now(tz).strftime("%I:%M:%S %p")

current_fetch_key = (interval, min_price, max_price, max_float, discover_all, custom_symbol, session_info['code'])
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
    res = evaluate_stock_for_session(sym, df_raw, session_info, interval)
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
        toast_msg = f"🔔 السهم: {item['symbol']} (${item['price']:.4f})\n{item['advice']}"
        st.toast(toast_msg, icon=toast_icon)

with st.container(border=True):
    b_col1, b_col2, b_col3 = st.columns([2.2, 1.3, 1.2])
    with b_col1:
        st.markdown(f"**{session_info['title']}**")
        st.caption(f"💡 آلية الفلتر النشط: {session_info['rule_desc']}")
    with b_col2:
        st.markdown(f"**⏱️ الفريم النشط:** `{TIMEFRAME_LABELS[interval]}`")
        st.caption(f"🕒 توقيت الرياض: {session_info['time_str']}")
    with b_col3:
        auto_status_txt = f"نشط (كل {refresh_sec} ثانية)" if auto_refresh else "متوقف (يدوي)"
        st.markdown(f"**🔄 آخر تحديث فعلي:** `{st.session_state.last_update_time}`")
        st.caption(f"🤖 التحديث التلقائي: {auto_status_txt}")

if changed_or_alerted_stocks:
    with st.container(border=True):
        st.markdown("#### 🔔 إشعارات التنبيه المباشرة للأسهم النشطة والمتغيرة")
        alert_cols = st.columns(min(len(changed_or_alerted_stocks), 4))
        for idx_a, item in enumerate(changed_or_alerted_stocks[:4]):
            with alert_cols[idx_a]:
                badge = "🔄 تغيرت حالته الآن" if item['changed'] else "📡 تنبيه رادار نشط"
                st.markdown(f"**🔔 السهم: `{item['symbol']}` (${item['price']:.4f})** — *{badge}*")
                alert_box_text = f"**{item['advice']}**  \n{item['signal']}"
                if "✅" in item['advice']:
                    st.success(alert_box_text)
                elif "⚠️" in item['advice']:
                    st.warning(alert_box_text)
                else:
                    st.error(alert_box_text)

if not results:
    st.warning("⚠️ لم يتم العثور على أسهم مطابقة للشروط الحالية. جرب توسيع نطاق السعر أو الفلوت من القائمة الجانبية.")
else:
    table_rows = []
    for idx, r in enumerate(results):
        plan = compute_trade_plan(r, capital, risk_pct, buffer_pct, split_e1)
        entry_advice = get_entry_recommendation(r, plan, min_price, max_price, max_float)
        table_rows.append({
            "الترتيب": idx + 1,
            "السهم": r['symbol'],
            "السعر ($)": round(r['entry1'], 4),
            "التغير (%)": f"{r['change_pct']:+}%",
            "دخول المؤسسات": f"{r['inst_flow']:+.1f}% ({r['inst_status']})",
            "سحب السيولة": r['sweep_status'],
            "التصريف والضغط": f"{r['dist_pct']:.1f}% ({r['dist_status']})",
            "الدعم ($)": round(r['s1'], 4),
            "المقاومة ($)": round(r['r1'], 4),
            "الوقف الآمن ($)": plan['safe_stop'],
            "ينصح بالدخول؟ (حسب بياناتك)": entry_advice,
            "الفلوت": f"{r['float_m']}M",
            "فوليوم الشمعة النشطة": f"{r['last_vol_fmt']} (متوسط {r['vol_ma_fmt']})",
            "الفوليوم النسبي (RVol)": f"{r['rvol']}x ({r['rvol_pct']}%)",
            "🌅 ما قبل السوق": r['pre_vol_fmt'],
            "🔥 السوق الرسمي": r['reg_vol_fmt'],
            "🌙 ما بعد السوق": r['post_vol_fmt'],
            "💎 السيولة الكلية": r['total_vol_fmt'],
            "MFI (14)": r['mfi'],
            "OBV": r['obv_fmt'],
            "Stoch (%K/%D)": f"{r['stoch_k']}/{r['stoch_d']}",
            "RSI (14)": r['rsi'],
            "VWAP": round(r['vwap'], 4),
            "EMA 9": round(r['ema9'], 4),
            "EMA 20": round(r['ema20'], 4),
            "EMA 50": round(r['ema50'], 4),
            "EMA 200": round(r['ema200'], 4),
            "قرار الرادار (حسب الجلسة)": r['signal_status']
        })

    df_display = pd.DataFrame(table_rows)

    st.markdown("#### 📋 جدول الرادار التفاعلي (اضغط على مربع الاختيار بجانب السهم أو اختره من الشريط بالأسفل لعرض شارته وغرفة عملياته فوراً)")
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
        "🎯 تنقل سريع بين الأسهم (يعرض غرفة العمليات والشارت بالأسفل فوراً):",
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
            st.subheader(f"🎯 غرفة العمليات وتفصيل السيولة والمؤسسات لسهم ({active_res['symbol']}) — فريم {interval}")
        with head_c2:
            st.info(f"**قرار الرادار:** {active_res['signal_status']}")
        with head_c3:
            if "✅" in active_advice:
                st.success(f"**التوصية:** {active_advice}")
            elif "⚠️" in active_advice:
                st.warning(f"**التوصية:** {active_advice}")
            else:
                st.error(f"**التوصية:** {active_advice}")

        st.markdown("##### 🏛️ 1. رصد المؤسسات، سحب السيولة، والتصريف")
        inst_cols = st.columns(3)
        with inst_cols[0]:
            st.metric("دخول الصناديق والمؤسسات (Inst Flow)", f"{active_res['inst_flow']:+.1f}%", delta=active_res['inst_status'], delta_color="normal" if active_res['inst_flow'] >= 0 else "inverse")
        with inst_cols[1]:
            st.metric("حالة سحب السيولة (Liquidity Sweep)", active_res['sweep_status'], delta="رصد مصائد صانع السوق (آخر 3 شمعات)", delta_color="off")
        with inst_cols[2]:
            st.metric("تدفق السيولة MFI (14)", f"{active_res['mfi']}", delta="مؤشر السيولة اللحظية", delta_color="off")

        st.caption(f"💡 {active_res['smart_money_summary']}")

        st.markdown("##### 📊 2. تفصيل السيولة (فوليوم الشمعة النسبي + ما قبل السوق + السوق الرسمي + ما بعد السوق + الكلي)")
        v_cols = st.columns(5)
        with v_cols[0]:
            st.metric(
                label="⚡ فوليوم الشمعة النشطة (النسبي)",
                value=f"{active_res['last_vol_fmt']} ({active_res['rvol']}x)",
                delta=f"{active_res['rvol_pct']}% من المتوسط ({active_res['vol_ma_fmt']})"
            )
        with v_cols[1]:
            st.metric(
                label="🌅 سيولة ما قبل السوق (Pre-Market)",
                value=active_res['pre_vol_fmt'],
                delta=f"{active_res['pre_vol']:,} سهم"
            )
        with v_cols[2]:
            st.metric(
                label="🔥 سيولة السوق الرسمي (Regular)",
                value=active_res['reg_vol_fmt'],
                delta=f"{active_res['reg_vol']:,} سهم"
            )
        with v_cols[3]:
            st.metric(
                label="🌙 سيولة ما بعد السوق (After-Hours)",
                value=active_res['post_vol_fmt'],
                delta=f"{active_res['post_vol']:,} سهم"
            )
        with v_cols[4]:
            st.metric(
                label="💎 السيولة الكلية لليوم (Total)",
                value=active_res['total_vol_fmt'],
                delta=f"{active_res['total_vol']:,} سهم"
            )

        st.markdown("##### 📈 3. قراءات المتوسطات
