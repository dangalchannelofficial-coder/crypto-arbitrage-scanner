import time
from datetime import datetime, timezone

import ccxt
import pandas as pd
import streamlit as st

st.set_page_config(page_title="Crypto Arbitrage Live", page_icon="₿", layout="wide")
st.title("₿ Crypto Arbitrage Live Scanner")
st.caption("Mobile-friendly spot price comparison • Read-only • No exchange API keys needed")

EXCHANGE_OPTIONS = ["binance", "bybit", "okx", "kucoin", "kraken", "gateio", "bitget", "mexc", "coinbase"]
DEFAULT_SYMBOLS = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT"]

with st.sidebar:
    st.header("Scanner settings")
    exchanges = st.multiselect(
        "Exchanges (select 2 or more)",
        EXCHANGE_OPTIONS,
        default=["binance", "okx", "bybit"],
    )
    symbols_raw = st.text_area("Trading pairs (one per line)", "\n".join(DEFAULT_SYMBOLS))
    buy_fee_pct = st.number_input("Buy fee (%)", min_value=0.0, max_value=5.0, value=0.10, step=0.01)
    sell_fee_pct = st.number_input("Sell fee (%)", min_value=0.0, max_value=5.0, value=0.10, step=0.01)
    threshold = st.number_input("Show net spread from (%)", min_value=-10.0, max_value=50.0, value=0.20, step=0.05)
    refresh_seconds = st.select_slider("Auto-refresh interval", options=[15, 30, 60, 120], value=30)
    auto_refresh = st.toggle("Auto-refresh live prices", value=False)
    run_scan = st.button("Scan now", type="primary", use_container_width=True)

st.info(
    "₹5,000 starter mode: test first and account for minimum order sizes. This scanner only estimates spreads. "
    "It does not trade, and displayed spreads are not guaranteed profit."
)

def get_exchange(exchange_id):
    klass = getattr(ccxt, exchange_id)
    return klass({"enableRateLimit": True, "timeout": 15000, "options": {"defaultType": "spot"}})

def fetch_quote(exchange, symbol):
    try:
        if not exchange.markets:
            exchange.load_markets()
        if symbol not in exchange.markets:
            return None, "Pair not listed"
        ob = exchange.fetch_order_book(symbol, limit=5)
        bids, asks = ob.get("bids") or [], ob.get("asks") or []
        if not bids or not asks:
            return None, "No order-book data"
        return {"bid": float(bids[0][0]), "bid_qty": float(bids[0][1]),
                "ask": float(asks[0][0]), "ask_qty": float(asks[0][1])}, None
    except Exception as exc:
        return None, str(exc)[:160]

def scan(exchanges, symbols, buy_fee_pct, sell_fee_pct, threshold):
    objects, errors, quotes = {}, {}, {}
    for exid in exchanges:
        try:
            objects[exid] = get_exchange(exid)
            objects[exid].load_markets()
        except Exception as exc:
            errors[exid] = str(exc)[:160]

    total = max(1, len(objects) * len(symbols))
    progress = st.progress(0, text="Fetching public order books…")
    done = 0
    for exid, exchange in objects.items():
        for symbol in symbols:
            quote, err = fetch_quote(exchange, symbol)
            if quote:
                quotes[(symbol, exid)] = quote
            elif err:
                errors[f"{exid} / {symbol}"] = err
            done += 1
            progress.progress(done / total, text=f"Scanning {symbol} on {exid}")
    progress.empty()

    buy_fee, sell_fee = buy_fee_pct / 100, sell_fee_pct / 100
    rows = []
    for symbol in symbols:
        available = [(exid, quotes[(symbol, exid)]) for exid in objects if (symbol, exid) in quotes]
        for buy_ex, bq in available:
            for sell_ex, sq in available:
                if buy_ex == sell_ex:
                    continue
                buy_price, sell_price = bq["ask"], sq["bid"]
                effective_cost = buy_price * (1 + buy_fee)
                effective_proceeds = sell_price * (1 - sell_fee)
                net = ((effective_proceeds / effective_cost) - 1) * 100 if effective_cost else -100
                if net >= threshold:
                    rows.append({
                        "Pair": symbol,
                        "Buy at": buy_ex,
                        "Buy ask": buy_price,
                        "Sell at": sell_ex,
                        "Sell bid": sell_price,
                        "Gross %": ((sell_price / buy_price) - 1) * 100,
                        "Est. net %": net,
                        "Buy top size": bq["ask_qty"],
                        "Sell top size": sq["bid_qty"],
                    })
    return pd.DataFrame(rows), errors, len(quotes)

symbols = list(dict.fromkeys(line.strip().upper() for line in symbols_raw.splitlines() if line.strip()))
if "last_scan_ts" not in st.session_state:
    st.session_state.last_scan_ts = None
if "scan_rows" not in st.session_state:
    st.session_state.scan_rows = pd.DataFrame()
if "scan_errors" not in st.session_state:
    st.session_state.scan_errors = {}
if "quote_count" not in st.session_state:
    st.session_state.quote_count = 0

should_scan = run_scan or (auto_refresh and st.session_state.last_scan_ts is None)
if auto_refresh:
    try:
        from streamlit_autorefresh import st_autorefresh
        st_autorefresh(interval=refresh_seconds * 1000, key="live_refresh")
        should_scan = True
    except ImportError:
        st.warning("Auto-refresh package missing. Install requirements.txt, then restart the app.")

if should_scan:
    if len(exchanges) < 2:
        st.error("Please select at least two exchanges.")
    elif not symbols:
        st.error("Enter at least one trading pair.")
    else:
        with st.spinner("Comparing current order-book prices…"):
            rows, errors, quote_count = scan(exchanges, symbols, buy_fee_pct, sell_fee_pct, threshold)
            st.session_state.scan_rows = rows
            st.session_state.scan_errors = errors
            st.session_state.quote_count = quote_count
            st.session_state.last_scan_ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

if st.session_state.last_scan_ts:
    a, b, c = st.columns(3)
    a.metric("Pairs / exchange quotes", st.session_state.quote_count)
    b.metric("Potential spreads", len(st.session_state.scan_rows))
    c.metric("Last updated", st.session_state.last_scan_ts)
    rows = st.session_state.scan_rows
    if not rows.empty:
        rows = rows.sort_values("Est. net %", ascending=False)
        st.subheader("Potential arbitrage spreads")
        st.dataframe(
            rows.style.format({
                "Buy ask": "{:.8g}", "Sell bid": "{:.8g}", "Gross %": "{:.3f}%",
                "Est. net %": "{:.3f}%", "Buy top size": "{:.6g}", "Sell top size": "{:.6g}"
            }),
            use_container_width=True,
            hide_index=True,
        )
        st.download_button("Download CSV", rows.to_csv(index=False).encode("utf-8"),
                           "crypto_arbitrage_opportunities.csv", "text/csv")
    else:
        st.warning("No spreads passed your minimum net-spread threshold on this scan.")

    if st.session_state.scan_errors:
        with st.expander(f"Exchange / pair issues ({len(st.session_state.scan_errors)})"):
            for label, message in st.session_state.scan_errors.items():
                st.write(f"**{label}:** {message}")
else:
    st.markdown("### Quick start")
    st.markdown(
        "- Select exchanges and pairs in the sidebar.\n"
        "- Set fees to match your actual account fees.\n"
        "- Tap **Scan now**. Enable auto-refresh for repeated scans.\n"
        "- On Android, open the deployed app in Chrome and optionally choose **Add to Home screen**."
    )

with st.expander("What the scanner does not include"):
    st.markdown(
        "- Withdrawal/network fees, taxes, and deposit/withdrawal availability.\n"
        "- Slippage beyond the best visible order-book level or order-book changes after scanning.\n"
        "- Exchange minimum order values, regional restrictions, or transfer time.\n"
        "- It does not place orders or promise profits. Verify every price on the exchange before acting."
    )
st.caption("Educational tool only. Crypto trading can result in loss. Start with paper testing.")
