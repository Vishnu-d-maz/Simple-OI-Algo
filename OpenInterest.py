import pandas as pd
import streamlit as st
from datetime import datetime, timedelta, time as dtime
from kiteconnect import KiteConnect
from streamlit_autorefresh import st_autorefresh

# ==========================================================
# CONFIG
# ==========================================================

API_KEY = "0x1niqzaa6tvxuid"
API_SECRET = "974md4plu221gr0xislzf3h4f9v15t1e"

REFRESH_SECONDS = 3
INITIAL_CAPITAL = 100000
TARGET_PERCENT = 5
STOPLOSS_PERCENT = 5

# ==========================================================
# PAGE
# ==========================================================

st.set_page_config(page_title="5-Min OI Paper Trader", layout="wide")
st.title("📊 5-Min Closed Candle OI PAPER Trading")

st_autorefresh(interval=REFRESH_SECONDS * 1000, key="refresh")

# ==========================================================
# LOGIN
# ==========================================================

def kite_login():
    if "kite" in st.session_state:
        return st.session_state.kite

    kite = KiteConnect(api_key=API_KEY)
    params = st.query_params

    if "request_token" in params:
        session = kite.generate_session(
            params["request_token"],
            api_secret=API_SECRET
        )
        kite.set_access_token(session["access_token"])
        st.session_state.kite = kite
        return kite

    login_url = kite.login_url()
    st.warning("Login Required")
    st.markdown(f"[CLICK HERE TO LOGIN]({login_url})")
    st.stop()

kite = kite_login()

# ==========================================================
# SESSION STATE
# ==========================================================

if "capital" not in st.session_state:
    st.session_state.capital = INITIAL_CAPITAL

if "open_trade" not in st.session_state:
    st.session_state.open_trade = None

if "trade_logs" not in st.session_state:
    st.session_state.trade_logs = []

if "last_candle_time" not in st.session_state:
    st.session_state.last_candle_time = ""

if "confirm_count" not in st.session_state:
    st.session_state.confirm_count = 0

if "last_signal" not in st.session_state:
    st.session_state.last_signal = ""

if "instruments" not in st.session_state:
    st.session_state.instruments = pd.DataFrame(kite.instruments("NFO"))

# ==========================================================
# HELPERS
# ==========================================================

def market_open():
    now = datetime.now().time()
    return dtime(9,15) <= now <= dtime(15,30)

def get_ltp(symbol):
    try:
        quote = kite.ltp(symbol)
        return quote[symbol]["last_price"]
    except:
        return None

def get_spot(index):
    symbol = "NSE:NIFTY 50" if index == "NIFTY" else "NSE:NIFTY BANK"
    return get_ltp(symbol)

# ==========================================================
# STRIKE SELECTION
# ==========================================================

def get_strikes(index):
    df = st.session_state.instruments.copy()
    df = df[df["name"] == index].copy()
    df["expiry"] = pd.to_datetime(df["expiry"])
    nearest_expiry = df["expiry"].min()
    df = df[df["expiry"] == nearest_expiry].copy()

    spot = get_spot(index)
    if spot is None:
        return None

    df = df[abs(df["strike"] - spot) <= 300].copy()
    return df

# ==========================================================
# OI CHANGE
# ==========================================================

def get_oi_change(token):
    try:
        to_date = datetime.now()
        from_date = to_date - timedelta(minutes=30)

        data = kite.historical_data(
            token,
            from_date,
            to_date,
            interval="5minute",
            oi=True
        )

        if len(data) < 3:
            return None, None

        prev_closed = data[-3]
        last_closed = data[-2]

        oi_change = last_closed["oi"] - prev_closed["oi"]
        candle_time = last_closed["date"]

        return oi_change, candle_time

    except:
        return None, None

# ==========================================================
# ENTRY (PAPER)
# ==========================================================

def execute_trade(signal, call_changes, put_changes, quantity, index_name):

    if st.session_state.open_trade is not None:
        return

    if signal == "CALL":
        if not call_changes:
            return
        symbol = max(call_changes, key=call_changes.get)
    else:
        if not put_changes:
            return
        symbol = max(put_changes, key=put_changes.get)

    entry = get_ltp(f"NFO:{symbol}")
    if entry is None:
        return

    entry_time = datetime.now().strftime("%H:%M:%S")

    st.session_state.open_trade = {
        "symbol": symbol,
        "entry": entry,
        "target": round(entry * (1 + TARGET_PERCENT/100), 2),
        "sl": round(entry * (1 - STOPLOSS_PERCENT/100), 2),
        "qty": quantity,
        "index": index_name
    }

    # Log BUY (PnL must be numeric-safe)
    st.session_state.trade_logs.append({
        "Time": entry_time,
        "Index": index_name,
        "Action": "BUY",
        "Symbol": f"NFO:{symbol}",
        "Price": float(entry),
        "PnL": None
    })

# ==========================================================
# EXIT (PAPER)
# ==========================================================

def check_exit():

    trade = st.session_state.open_trade
    if not trade:
        return

    price = get_ltp(f"NFO:{trade['symbol']}")
    if price is None:
        return

    exit_time = datetime.now().strftime("%H:%M:%S")

    if price >= trade["target"] or price <= trade["sl"]:

        pnl = (price - trade["entry"]) * trade["qty"]
        st.session_state.capital += pnl

        action_type = "SELL (TARGET)" if price >= trade["target"] else "SELL (SL)"

        st.session_state.trade_logs.append({
            "Time": exit_time,
            "Index": trade["index"],
            "Action": action_type,
            "Symbol": f"NFO:{trade['symbol']}",
            "Price": float(price),
            "PnL": float(round(pnl, 2))
        })

        st.session_state.open_trade = None

# ==========================================================
# STRATEGY
# ==========================================================

def run_strategy(index, quantity):

    df = get_strikes(index)
    if df is None or df.empty:
        return

    total_call = 0
    total_put = 0
    call_changes = {}
    put_changes = {}
    latest_candle_time = None

    for _, row in df.iterrows():

        change, candle_time = get_oi_change(row["instrument_token"])
        if change is None:
            continue

        latest_candle_time = candle_time

        if row["instrument_type"] == "CE":
            total_call += change
            call_changes[row["tradingsymbol"]] = change
        else:
            total_put += change
            put_changes[row["tradingsymbol"]] = change

    if latest_candle_time is None:
        return

    candle_str = latest_candle_time.strftime("%Y-%m-%d %H:%M")

    if candle_str == st.session_state.last_candle_time:
        return

    signal = ""
    if total_call > total_put:
        signal = "CALL"
    elif total_put > total_call:
        signal = "PUT"

    if signal == st.session_state.last_signal and signal != "":
        st.session_state.confirm_count += 1
    else:
        st.session_state.confirm_count = 1 if signal != "" else 0

    st.session_state.last_signal = signal
    st.session_state.last_candle_time = candle_str

    if (
        st.session_state.confirm_count >= 2
        and signal != ""
        and st.session_state.open_trade is None
    ):
        execute_trade(signal, call_changes, put_changes, quantity, index)
        st.session_state.confirm_count = 0

# ==========================================================
# MAIN
# ==========================================================

index_choice = st.sidebar.selectbox("Index", ["NIFTY", "BANKNIFTY"])
quantity = st.sidebar.number_input("Quantity", min_value=1, value=50)

if market_open():
    run_strategy(index_choice, quantity)
    check_exit()

st.sidebar.write(f"💰 Capital: ₹{round(st.session_state.capital,2)}")

# ==========================================================
# DISPLAY TRADE LOGS
# ==========================================================

st.subheader("📜 Trade Logs")

if st.session_state.trade_logs:

    df_logs = pd.DataFrame(st.session_state.trade_logs)

    # Ensure numeric consistency
    df_logs["Price"] = pd.to_numeric(df_logs["Price"], errors="coerce")
    df_logs["PnL"] = pd.to_numeric(df_logs["PnL"], errors="coerce")

    st.dataframe(df_logs, use_container_width=True)

else:
    st.info("No trades yet.")
