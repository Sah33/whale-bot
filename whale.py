import os
import time
import threading
import requests
import pandas as pd
from flask import Flask
from ta.momentum import RSIIndicator
from ta.trend import EMAIndicator
from ta.volatility import AverageTrueRange

# ==========================
# CONFIG (Sabhi keys set hain)
# ==========================
TELEGRAM_BOT_TOKEN = "9254901517:AAFcDAytJyiaX8MwGOj7ZmKJcHJZafoIjTQ"
TELEGRAM_CHAT_ID = "5962414385"
ETHERSCAN_API_KEY = "YV62Q79376VQMD6T61TBPWS2ER2A2UNH52"

SYMBOLS = ["ETHUSDT", "BTCUSDT", "SOLUSDT", "LINKUSDT", "UNIUSDT"]
DEFAULT_TIMEFRAME = "1h"
SCAN_INTERVAL_SECONDS = 300
MIN_ETH_TRANSFER = 100.0
TOP_COINS_LIMIT = 40

EXCHANGE_WALLETS = [
    "0x28c6c06298d514db089934071355e5743bf21d60",  # Binance 14
]
VALID_TIMEFRAMES = {"1m", "5m", "15m", "30m", "1h", "2h", "4h", "1d"}

app = Flask(__name__)

@app.route("/")
def home():
    return "Whale Bot is LIVE!"


def get_top_usdt_symbols(limit: int = TOP_COINS_LIMIT):
    try:
        url = "https://fapi.binance.com/fapi/v1/ticker/24hr"
        data = requests.get(url, timeout=10).json()
        if not isinstance(data, list):
            return SYMBOLS
        usdt_pairs = [d for d in data if isinstance(d, dict) and d.get("symbol", "").endswith("USDT")]
        usdt_pairs.sort(key=lambda x: float(x.get("quoteVolume", 0)), reverse=True)
        top_list = [d["symbol"] for d in usdt_pairs[:limit]]
        return list(dict.fromkeys(top_list + SYMBOLS))
    except Exception as e:
        print(f"Top Symbols Error: {e}")
        return SYMBOLS


def send_telegram_alert(message: str, chat_id: str = None):
    target_id = chat_id if chat_id else TELEGRAM_CHAT_ID
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {"chat_id": target_id, "text": message, "parse_mode": "Markdown"}
    try:
        requests.post(url, json=payload, timeout=10)
    except Exception as e:
        print(f"Telegram Error: {e}")


def get_multi_exchange_klines(symbol: str, interval: str = "1h", limit: int = 100):
    base = symbol.replace("USDT", "")
    bybit_tf_map = {"1m": "1", "5m": "5", "15m": "15", "30m": "30", "1h": "60", "2h": "120", "4h": "240", "1d": "D"}
    okx_tf_map = {"1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m", "1h": "1H", "2h": "2H", "4h": "4H", "1d": "1D"}
    gate_tf_map = {"1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m", "1h": "1h", "2h": "2h", "4h": "4h", "1d": "1d"}

    def build_df(rows, reverse=False):
        df = pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"]).astype(float)
        if reverse:
            df = df.iloc[::-1].reset_index(drop=True)
        return df if len(df) >= 55 else None

    for url in [
        f"https://api.binance.com/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}",
        f"https://fapi.binance.com/fapi/v1/klines?symbol={symbol}&interval={interval}&limit={limit}",
    ]:
        try:
            res = requests.get(url, timeout=8).json()
            if isinstance(res, list) and len(res) >= 55:
                return build_df([[r[1], r[2], r[3], r[4], r[5]] for r in res]), "Binance"
        except Exception:
            pass

    btf = bybit_tf_map.get(interval, "60")
    for category in ["linear", "spot"]:
        try:
            url = f"https://api.bybit.com/v5/market/kline?category={category}&symbol={symbol}&interval={btf}&limit={limit}"
            data = requests.get(url, timeout=8).json().get("result", {}).get("list", [])
            if len(data) >= 55:
                return build_df([[r[1], r[2], r[3], r[4], r[5]] for r in data], reverse=True), f"Bybit ({category.title()})"
        except Exception:
            pass

    try:
        res = requests.get(f"https://api.mexc.com/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}", timeout=8).json()
        if isinstance(res, list) and len(res) >= 55:
            return build_df([[r[1], r[2], r[3], r[4], r[5]] for r in res]), "MEXC"
    except Exception:
        pass

    gtf = gate_tf_map.get(interval, "1h")
    try:
        res = requests.get(f"https://api.gateio.ws/api/v4/spot/candlesticks?currency_pair={base}_USDT&interval={gtf}&limit={limit}", timeout=8).json()
        if isinstance(res, list) and len(res) >= 55:
            return build_df([[r[5], r[3], r[4], r[2], r[1]] for r in res]), "Gate.io"
    except Exception:
        pass

    otf = okx_tf_map.get(interval, "1H")
    for inst_id in [f"{base}-USDT-SWAP", f"{base}-USDT"]:
        try:
            data = requests.get(f"https://www.okx.com/api/v5/market/candles?instId={inst_id}&bar={otf}&limit={limit}", timeout=8).json().get("data", [])
            if len(data) >= 55:
                return build_df([[r[1], r[2], r[3], r[4], r[5]] for r in data], reverse=True), "OKX"
        except Exception:
            pass

    return None, "Not Found"


def check_eth_exchange_flow(min_eth: float = MIN_ETH_TRANSFER):
    inflow, outflow = 0.0, 0.0
    for wallet in EXCHANGE_WALLETS:
        url = (
            f"https://api.etherscan.io/api?module=account&action=txlist"
            f"&address={wallet}&startblock=0&endblock=99999999&page=1&offset=25"
            f"&sort=desc&apikey={ETHERSCAN_API_KEY}"
        )
        try:
            result = requests.get(url, timeout=10).json().get("result", [])
            if not isinstance(result, list):
                continue
            for tx in result:
                eth_val = int(tx.get("value", 0)) / 1e18
                if eth_val < min_eth:
                    continue
                if tx.get("to", "").lower() == wallet.lower():
                    inflow += eth_val
                elif tx.get("from", "").lower() == wallet.lower():
                    outflow += eth_val
        except Exception as e:
            print(f"Etherscan Error: {e}")

    if outflow > inflow * 1.25 and outflow > 0:
        return "BULLISH_OUTFLOW", outflow
    elif inflow > outflow * 1.25 and inflow > 0:
        return "BEARISH_INFLOW", inflow
    return "NEUTRAL", 0.0


def analyze_symbol_snapshot(symbol: str, timeframe: str, eth_bias: str, eth_amount: float):
    df, exchange_name = get_multi_exchange_klines(symbol, timeframe)
    if df is None:
        return f"⚠️ `{symbol}` ({timeframe}) Binance, Bybit, MEXC, Gate.io, ya OKX par nahi mila."

    close = df["close"]
    ema20 = EMAIndicator(close, window=20).ema_indicator().iloc[-1]
    ema50 = EMAIndicator(close, window=50).ema_indicator().iloc[-1]
    rsi = RSIIndicator(close, window=14).rsi().iloc[-1]
    atr = AverageTrueRange(df["high"], df["low"], close, window=14).average_true_range().iloc[-1]
    price = close.iloc[-1]

    trend = "Bullish 🟢" if price > ema20 > ema50 else ("Bearish 🔴" if price < ema20 < ema50 else "Sideways 🟡")

    if price > ema20 > ema50 and 40 <= rsi <= 62 and eth_bias == "BULLISH_OUTFLOW":
        signal = "🟢 *LONG (BUY)*"
        sl_tp_line = f"• SL / TP: `${price - 1.5 * atr:.4f}` / `${price + 3.0 * atr:.4f}`"
    elif price < ema20 < ema50 and 38 <= rsi <= 60 and eth_bias == "BEARISH_INFLOW":
        signal = "🔴 *SHORT (SELL)*"
        sl_tp_line = f"• SL / TP: `${price + 1.5 * atr:.4f}` / `${price - 3.0 * atr:.4f}`"
    elif price > ema20 > ema50 and 40 <= rsi <= 65:
        signal = "🟡 *WAIT / Weak Long* (Whale confirmation pending)"
        sl_tp_line = f"• Ref SL / TP (Long): `${price - 1.5 * atr:.4f}` / `${price + 3.0 * atr:.4f}`"
    elif price < ema20 < ema50 and 35 <= rsi <= 60:
        signal = "🟡 *WAIT / Weak Short* (Whale confirmation pending)"
        sl_tp_line = f"• Ref SL / TP (Short): `${price + 1.5 * atr:.4f}` / `${price - 3.0 * atr:.4f}`"
    else:
        signal = "⚪ *NO TRADE / WAIT*"
        sl_tp_line = "• SL / TP: Setup confirm hone par"

    return (
        f"📊 *LIVE ANALYSIS: {symbol}* ({timeframe}) | _{exchange_name}_\n"
        f"• *Signal:* {signal}\n"
        f"• Entry / Price: `${price:.4f}`\n"
        f"• Trend (EMA 20/50): *{trend}*\n"
        f"• RSI (14): `{rsi:.1f}`\n"
        f"• ATR (14): `{atr:.4f}`\n"
        f"{sl_tp_line}\n"
        f"• 🐋 ETH Whale Bias: `{eth_bias}` (`{eth_amount:.1f} ETH`)"
    )


def auto_scanner_loop():
    while True:
        try:
            eth_bias, eth_amount = check_eth_exchange_flow()
            active_symbols = get_top_usdt_symbols(limit=TOP_COINS_LIMIT)
            for sym in active_symbols:
                df, exchange_name = get_multi_exchange_klines(sym, DEFAULT_TIMEFRAME)
                if df is None:
                    continue
                close = df["close"]
                ema20 = EMAIndicator(close, window=20).ema_indicator().iloc[-1]
                ema50 = EMAIndicator(close, window=50).ema_indicator().iloc[-1]
                rsi = RSIIndicator(close, window=14).rsi().iloc[-1]
                atr = AverageTrueRange(df["high"], df["low"], close, window=14).average_true_range().iloc[-1]
                price = close.iloc[-1]

                if price > ema20 > ema50 and 40 <= rsi <= 62 and eth_bias == "BULLISH_OUTFLOW":
                    send_telegram_alert(
                        f"🟢 *AUTO LONG: {sym}* ({DEFAULT_TIMEFRAME}) | _{exchange_name}_\n"
                        f"• Entry: `${price:.4f}`\n• SL (ATR): `${price - 1.5 * atr:.4f}`\n"
                        f"• TP (1:2): `${price + 3.0 * atr:.4f}`\n• RSI: `{rsi:.1f}` | 🐋 `{eth_amount:.1f} ETH` Outflow"
                    )
                elif price < ema20 < ema50 and 38 <= rsi <= 60 and eth_bias == "BEARISH_INFLOW":
                    send_telegram_alert(
                        f"🔴 *AUTO SHORT: {sym}* ({DEFAULT_TIMEFRAME}) | _{exchange_name}_\n"
                        f"• Entry: `${price:.4f}`\n• SL (ATR): `${price + 1.5 * atr:.4f}`\n"
                        f"• TP (1:2): `${price - 3.0 * atr:.4f}`\n• RSI: `{rsi:.1f}` | 🐋 `{eth_amount:.1f} ETH` Inflow"
                    )
                time.sleep(0.5)
        except Exception as e:
            print(f"Auto-Scan Error: {e}")
        time.sleep(SCAN_INTERVAL_SECONDS)


def telegram_reply_loop():
    offset = 0
    while True:
        try:
            url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getUpdates?timeout=20&offset={offset}"
            data = requests.get(url, timeout=25).json()
            for update in data.get("result", []):
                offset = update["update_id"] + 1
                msg = update.get("message", {})
                text = msg.get("text", "").strip()
                chat_id = str(msg.get("chat", {}).get("id", ""))
                if not text or not chat_id:
                    continue
                if text.lower() in ("/start", "/help", "hi", "hello"):
                    send_telegram_alert(
                        "🤖 *Multi-Exchange Whale Bot Live Hai!*\n\n"
                        "• Har 5 minute mein top 40 coins auto-scan.\n"
                        "• Check karne ke liye bhejein: `BTC 1h` | `STRK 15m`",
                        chat_id
                    )
                else:
                    parts = text.split()
                    symbol = parts[0].upper() if parts[0].upper().endswith("USDT") else f"{parts[0].upper()}USDT"
                    tf = parts[1].lower() if len(parts) > 1 and parts[1].lower() in VALID_TIMEFRAMES else DEFAULT_TIMEFRAME
                    eth_bias, eth_amount = check_eth_exchange_flow()
                    send_telegram_alert(analyze_symbol_snapshot(symbol, tf, eth_bias, eth_amount), chat_id)
        except Exception as e:
            print(f"Reply Loop Error: {e}")
            time.sleep(3)


def start_bot():
    send_telegram_alert("🤖 *Whale Bot Cloud par 24/7 LIVE hai!*")
    threading.Thread(target=auto_scanner_loop, daemon=True).start()
    threading.Thread(target=telegram_reply_loop, daemon=True).start()


start_bot()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
