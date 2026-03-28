import ccxt
import pandas as pd
import time
import csv
from datetime import datetime
import requests

# =========================
# 설정
# =========================
API_KEY = "7TGf42bzlNZBU06ubGcq6NS0vUBRpafUBjeM9aVL7aC3AaPUWT9MBe986Ta6yoaC"
SECRET_KEY = "oJELs8r1gxQeE46KR1G7ZW76IhsT6CLcEkHe0Z6zfp1UjPuwL55enF1l7TNO2okZ"


SYMBOL = "BTC/USDT"
TIMEFRAME = "15m"
LEVERAGE = 2

# 전략 고정값
RSI_LONG_MAX = 55
RSI_SHORT_MIN = 45
STOP_LOSS_PERCENT = 0.02
TAKE_PROFIT_PERCENT = 0.02
RISK_PERCENT = 0.01
MAX_DRAWDOWN_PERCENT = 0.10

# 현실 손익 반영
TAKER_FEE = 0.0005
SLIPPAGE = 0.0003

# 안전장치
LIVE_TRADING = False
ONE_TRADE_ONLY = True
MIN_ORDER_AMOUNT = 0.001

# 텔레그램
TELEGRAM_ENABLED = True
TELEGRAM_BOT_TOKEN = "8661213130:AAFWdD9FtPB0n9AiAp_G0dmqz0bSKiDROWg"
TELEGRAM_CHAT_ID = "5708645816"


STATUS_ALERT_INTERVAL = 300  # 5분

# =========================
# 거래소 연결
# =========================
exchange = ccxt.binance({
    "apiKey": API_KEY,
    "secret": SECRET_KEY,
    "enableRateLimit": True,
    "options": {
        "defaultType": "future",
        'adjustForTimeDifference': True
    }
})

exchange.load_time_difference()

# =========================
# 전역 상태
# =========================
last_candle_time = None
peak_balance = 0.0
trading_enabled = True
trade_executed = False
last_position = None

entry_price_global = None
entry_side_global = None
entry_amount_global = None
last_status_alert_time = 0

last_update_id = None

# =========================
# 텔레그램
# =========================
def send_telegram(message: str) -> None:
    if not TELEGRAM_ENABLED:
        return
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
    }

    try:
        requests.post(url, json=payload, timeout=10)
    except Exception as e:
        print("텔레그램 전송 오류:", e)

# =========================
# CSV
# =========================
def init_log_file() -> None:
    try:
        with open("trade_log.csv", "x", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow([
                "time",
                "type",
                "side",
                "price",
                "amount",
                "stop_loss",
                "take_profit",
                "fee",
                "slippage",
                "result"
            ])
    except FileExistsError:
        pass


def log_trade(
    trade_type: str,
    side: str,
    price: float,
    amount: float,
    sl: float,
    tp: float,
    fee: float = 0.0,
    slippage: float = 0.0,
    result: float = 0.0
) -> None:
    with open("trade_log.csv", "a", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow([
            datetime.now(),
            trade_type,
            side,
            price,
            amount,
            sl,
            tp,
            round(fee, 6),
            round(slippage, 6),
            round(result, 6)
        ])


def init_equity_file() -> None:
    try:
        with open("equity_curve.csv", "x", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["time", "balance"])
    except FileExistsError:
        pass


def log_equity(balance: float) -> None:
    with open("equity_curve.csv", "a", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow([datetime.now(), balance])

# =========================
# report용 함수 (/report 명령)
# =========================
def safe_read_csv(path: str):
    try:
        return pd.read_csv(path)
    except FileNotFoundError:
        return None
    except Exception as e:
        print(f"CSV 읽기 오류 ({path}):", e)
        return None


def calculate_trade_stats(trade_df: pd.DataFrame) -> dict:
    if trade_df is None or trade_df.empty:
        return {
            "total_profit": 0.0,
            "trades": 0,
            "wins": 0,
            "losses": 0,
            "win_rate": 0.0,
            "avg_win": 0.0,
            "avg_loss": 0.0,
            "rr": 0.0,
            "max_consecutive_losses": 0,
        }

    exit_df = trade_df[trade_df["type"].isin(["EXIT_PAPER", "EXIT_LIVE"])].copy()

    if exit_df.empty or "result" not in exit_df.columns:
        return {
            "total_profit": 0.0,
            "trades": 0,
            "wins": 0,
            "losses": 0,
            "win_rate": 0.0,
            "avg_win": 0.0,
            "avg_loss": 0.0,
            "rr": 0.0,
            "max_consecutive_losses": 0,
        }

    exit_df["result"] = pd.to_numeric(exit_df["result"], errors="coerce")
    exit_df = exit_df.dropna(subset=["result"])

    profits = exit_df["result"]
    total_profit = profits.sum()
    trades = len(profits)

    wins_series = profits[profits > 0]
    losses_series = profits[profits <= 0]

    wins = len(wins_series)
    losses = len(losses_series)
    win_rate = (wins / trades * 100) if trades > 0 else 0.0

    avg_win = wins_series.mean() if wins > 0 else 0.0
    avg_loss = losses_series.mean() if losses > 0 else 0.0
    rr = abs(avg_win / avg_loss) if avg_loss != 0 else 0.0

    max_consecutive_losses = 0
    current_losses = 0
    for value in profits:
        if value <= 0:
            current_losses += 1
            max_consecutive_losses = max(max_consecutive_losses, current_losses)
        else:
            current_losses = 0

    return {
        "total_profit": float(total_profit),
        "trades": int(trades),
        "wins": int(wins),
        "losses": int(losses),
        "win_rate": float(win_rate),
        "avg_win": float(avg_win) if pd.notna(avg_win) else 0.0,
        "avg_loss": float(avg_loss) if pd.notna(avg_loss) else 0.0,
        "rr": float(rr),
        "max_consecutive_losses": int(max_consecutive_losses),
    }


def calculate_equity_stats(equity_df: pd.DataFrame) -> dict:
    if equity_df is None or equity_df.empty or "balance" not in equity_df.columns:
        return {
            "start_balance": 0.0,
            "current_balance": 0.0,
            "peak_balance": 0.0,
            "mdd": 0.0,
            "mdd_percent": 0.0,
        }

    equity_df = equity_df.copy()
    equity_df["balance"] = pd.to_numeric(equity_df["balance"], errors="coerce")
    equity_df = equity_df.dropna(subset=["balance"])

    if equity_df.empty:
        return {
            "start_balance": 0.0,
            "current_balance": 0.0,
            "peak_balance": 0.0,
            "mdd": 0.0,
            "mdd_percent": 0.0,
        }

    balances = equity_df["balance"]
    peak = balances.cummax()
    drawdown = peak - balances
    drawdown_pct = (drawdown / peak.replace(0, pd.NA)) * 100

    start_balance = float(balances.iloc[0])
    current_balance = float(balances.iloc[-1])
    peak_balance = float(peak.max())
    mdd = float(drawdown.max()) if not drawdown.empty else 0.0
    mdd_percent = float(drawdown_pct.max()) if not drawdown_pct.empty else 0.0

    if pd.isna(mdd_percent):
        mdd_percent = 0.0

    return {
        "start_balance": start_balance,
        "current_balance": current_balance,
        "peak_balance": peak_balance,
        "mdd": mdd,
        "mdd_percent": mdd_percent,
    }


def build_recent_trades_text(limit: int = 5) -> str:
    trade_df = safe_read_csv("trade_log.csv")

    if trade_df is None or trade_df.empty:
        return "\n[최근 거래]\n거래 내역 없음"

    exit_df = trade_df[trade_df["type"].isin(["EXIT_PAPER", "EXIT_LIVE"])].copy()

    if exit_df.empty:
        return "\n[최근 거래]\nEXIT 거래 내역 없음"

    recent = exit_df.tail(limit)
    lines = ["\n[최근 거래 5건]"]

    for _, row in recent.iterrows():
        side = row.get("side", "unknown")
        price = row.get("price", "")
        amount = row.get("amount", "")
        result = row.get("result", "")
        fee = row.get("fee", "")
        slippage = row.get("slippage", "")
        time_value = row.get("time", "")

        lines.append(
            f"- {time_value}\n"
            f"  방향: {side}, 가격: {price}, 수량: {amount}\n"
            f"  손익: {result}, 수수료: {fee}, 슬리피지: {slippage}"
        )

    return "\n".join(lines)


def build_report_message() -> str:
    trade_df = safe_read_csv("trade_log.csv")
    equity_df = safe_read_csv("equity_curve.csv")

    trade_stats = calculate_trade_stats(trade_df)
    equity_stats = calculate_equity_stats(equity_df)

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    summary = (
        f"📘 자동 리포트\n"
        f"시간: {now}\n\n"
        f"[손익 통계]\n"
        f"총 수익: {trade_stats['total_profit']:.2f} USDT\n"
        f"총 거래: {trade_stats['trades']}\n"
        f"승리: {trade_stats['wins']}\n"
        f"패배: {trade_stats['losses']}\n"
        f"승률: {trade_stats['win_rate']:.2f}%\n"
        f"평균 이익: {trade_stats['avg_win']:.2f}\n"
        f"평균 손실: {trade_stats['avg_loss']:.2f}\n"
        f"손익비: {trade_stats['rr']:.2f}\n"
        f"최대 연속 손실: {trade_stats['max_consecutive_losses']}\n\n"
        f"[계좌 / 수익곡선]\n"
        f"시작 잔고: {equity_stats['start_balance']:.2f}\n"
        f"현재 잔고: {equity_stats['current_balance']:.2f}\n"
        f"최고 잔고: {equity_stats['peak_balance']:.2f}\n"
        f"MDD: {equity_stats['mdd']:.2f} USDT\n"
        f"MDD(%): {equity_stats['mdd_percent']:.2f}%"
    )

    return summary + build_recent_trades_text(limit=5)

# =========================
# Telegram 명령
# =========================
def check_telegram_commands():
    global trading_enabled, last_update_id

    if not TELEGRAM_ENABLED:
        return

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getUpdates"

    try:
        res = requests.get(url, timeout=5).json()
        if not res.get("ok"):
            return

        for update in res["result"]:
            update_id = update["update_id"]

            if last_update_id is not None and update_id <= last_update_id:
                continue

            last_update_id = update_id

            message = update.get("message")
            if not message:
                continue

            text = message.get("text", "")

            if text == "/status":
                try:
                    balance = get_usdt_balance()
                except Exception:
                    balance = 0.0

                pos = get_position()
                msg = f"📊 상태 확인\n잔고: {balance:.4f} USDT\n"

                if pos:
                    msg += f"포지션 있음\n계약수: {pos.get('contracts')}\n"
                else:
                    msg += "포지션 없음"

                send_telegram(msg)

            elif text == "/stop":
                trading_enabled = False
                send_telegram("⛔ 자동매매 중지됨")

            elif text == "/start":
                trading_enabled = True
                send_telegram("▶️ 자동매매 재시작")

            elif text == "/report":
                send_telegram(build_report_message())

    except Exception as e:
        print("텔레그램 명령 처리 오류:", e)

# =========================
# 거래소 설정
# =========================
def setup_exchange() -> None:
    exchange.load_markets()

    try:
        exchange.set_leverage(LEVERAGE, SYMBOL)
        print(f"레버리지 {LEVERAGE}배 설정 완료")
    except Exception as e:
        print("레버리지 설정 확인:", e)

    try:
        exchange.set_margin_mode("isolated", SYMBOL)
        print("ISOLATED 설정 완료")
    except Exception as e:
        print("ISOLATED 설정 실패 - 현재는 Cross로 진행:", e)

# =========================
# 보조 함수
# =========================
def get_usdt_balance() -> float:
    balance = exchange.fetch_balance()
    return float(balance["USDT"]["free"])


def get_position():
    try:
        positions = exchange.fetch_positions([SYMBOL])
        for p in positions:
            contracts = p.get("contracts", 0)
            if float(contracts) != 0:
                return p
    except Exception as e:
        print("포지션 조회 오류:", e)
    return None


def cancel_orders() -> None:
    try:
        orders = exchange.fetch_open_orders(SYMBOL)
        for order in orders:
            exchange.cancel_order(order["id"], SYMBOL)
    except Exception as e:
        print("주문 취소 오류:", e)


def normalize_amount(symbol: str, raw_amount: float, price: float):
    try:
        market = exchange.market(symbol)

        amount_str = exchange.amount_to_precision(symbol, raw_amount)
        amount = float(amount_str)

        min_qty = None
        if market.get("limits") and market["limits"].get("amount"):
            min_qty = market["limits"]["amount"].get("min")

        if min_qty is not None and amount < min_qty:
            return None

        min_notional = None
        if market.get("limits") and market["limits"].get("cost"):
            min_notional = market["limits"]["cost"].get("min")

        if min_notional is not None and amount * price < min_notional:
            return None

        return amount

    except Exception as e:
        print("수량 정리 오류:", e)
        return None


def can_place_order(amount) -> bool:
    if amount is None:
        return False
    if amount < MIN_ORDER_AMOUNT:
        return False
    return True

# =========================
# 리스크 관리
# =========================
def calculate_order_amount(balance: float, risk_percent: float,
                           stop_loss_percent: float, entry_price: float) -> float:
    risk_amount = balance * risk_percent
    position_size_usdt = risk_amount / stop_loss_percent
    amount = position_size_usdt / entry_price
    return amount


def check_mdd(balance: float) -> float:
    global peak_balance, trading_enabled

    if balance > peak_balance:
        peak_balance = balance

    if peak_balance == 0:
        return 0.0

    drawdown = (peak_balance - balance) / peak_balance

    print("현재 잔고:", balance)
    print("최고 잔고:", peak_balance)
    print("현재 낙폭:", round(drawdown * 100, 2), "%")

    if drawdown >= MAX_DRAWDOWN_PERCENT:
        trading_enabled = False
        print("⛔ MDD 한도 초과. 자동매매 중지")
        send_telegram(
            f"⛔ MDD 한도 초과\n"
            f"현재 잔고: {balance:.4f}\n"
            f"최고 잔고: {peak_balance:.4f}\n"
            f"낙폭: {drawdown*100:.2f}%"
        )

    return drawdown

# =========================
# 전략
# =========================
def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df["ma14"] = df["close"].rolling(14).mean()
    df["ma40"] = df["close"].rolling(40).mean()

    delta = df["close"].diff()
    gain = delta.where(delta > 0, 0).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    rs = gain / loss
    df["rsi"] = 100 - (100 / (1 + rs))

    return df


def get_signal(df: pd.DataFrame):
    price = df["close"].iloc[-2]
    ma_s = df["ma14"].iloc[-2]
    ma_l = df["ma40"].iloc[-2]
    rsi = df["rsi"].iloc[-2]

    if pd.isna(ma_s) or pd.isna(ma_l) or pd.isna(rsi):
        return None, price, ma_s, ma_l, rsi

    if ma_s > ma_l and price > ma_s and rsi < RSI_LONG_MAX:
        return "long", price, ma_s, ma_l, rsi

    elif ma_s < ma_l and price < ma_s and rsi > RSI_SHORT_MIN:
        return "short", price, ma_s, ma_l, rsi

    return None, price, ma_s, ma_l, rsi

# =========================
# 현실 손익 계산
# =========================
def calculate_real_trade_result(side: str, entry_price: float, exit_price: float, amount: float):
    if side == "long":
        real_entry = entry_price * (1 + SLIPPAGE)
        real_exit = exit_price * (1 - SLIPPAGE)
        gross_pnl = (real_exit - real_entry) * amount
        slippage_cost = ((real_entry - entry_price) + (exit_price - real_exit)) * amount

    elif side == "short":
        real_entry = entry_price * (1 - SLIPPAGE)
        real_exit = exit_price * (1 + SLIPPAGE)
        gross_pnl = (real_entry - real_exit) * amount
        slippage_cost = ((entry_price - real_entry) + (real_exit - exit_price)) * amount

    else:
        return 0.0, 0.0, 0.0

    entry_fee = real_entry * amount * TAKER_FEE
    exit_fee = real_exit * amount * TAKER_FEE
    total_fee = entry_fee + exit_fee

    net_pnl = gross_pnl - total_fee
    return net_pnl, total_fee, slippage_cost

# =========================
# 주문
# =========================
def place_long(price: float, amount: float) -> None:
    global trade_executed, entry_price_global, entry_side_global, entry_amount_global

    sl = round(price * (1 - STOP_LOSS_PERCENT), 2)
    tp = round(price * (1 + TAKE_PROFIT_PERCENT), 2)

    entry_price_global = price
    entry_side_global = "long"
    entry_amount_global = amount

    trade_type = "LONG_ENTRY_LIVE" if LIVE_TRADING else "LONG_ENTRY_PAPER"

    log_trade(
        trade_type,
        "long",
        price,
        amount,
        sl,
        tp,
        fee=0.0,
        slippage=0.0,
        result=0.0
    )

    if not LIVE_TRADING:
        print("🧪 [가짜주문] 롱 진입")
        print("주문 수량:", amount)
        print("손절:", sl, "익절:", tp)
        send_telegram(
            f"🧪 PAPER LONG ENTRY\n"
            f"심볼: {SYMBOL}\n"
            f"가격: {price}\n"
            f"수량: {amount}\n"
            f"SL: {sl}\n"
            f"TP: {tp}"
        )
        trade_executed = True
        return

    print("🔥 [실주문] 롱 진입")

    try:
        order = exchange.create_market_buy_order(SYMBOL, amount)

        exchange.create_order(
            SYMBOL, "STOP_MARKET", "sell", amount,
            params={"stopPrice": sl, "closePosition": True}
        )
        exchange.create_order(
            SYMBOL, "TAKE_PROFIT_MARKET", "sell", amount,
            params={"stopPrice": tp, "closePosition": True}
        )

        send_telegram(
            f"🔥 LIVE LONG ENTRY\n"
            f"심볼: {SYMBOL}\n"
            f"가격: {price}\n"
            f"수량: {amount}\n"
            f"SL: {sl}\n"
            f"TP: {tp}\n"
            f"주문ID: {order.get('id')}"
        )
        trade_executed = True

    except Exception as e:
        print("롱 주문 오류:", e)
        send_telegram(f"❌ LONG 주문 오류\n{e}")


def place_short(price: float, amount: float) -> None:
    global trade_executed, entry_price_global, entry_side_global, entry_amount_global

    sl = round(price * (1 + STOP_LOSS_PERCENT), 2)
    tp = round(price * (1 - TAKE_PROFIT_PERCENT), 2)

    entry_price_global = price
    entry_side_global = "short"
    entry_amount_global = amount

    trade_type = "SHORT_ENTRY_LIVE" if LIVE_TRADING else "SHORT_ENTRY_PAPER"

    log_trade(
        trade_type,
        "short",
        price,
        amount,
        sl,
        tp,
        fee=0.0,
        slippage=0.0,
        result=0.0
    )

    if not LIVE_TRADING:
        print("🧪 [가짜주문] 숏 진입")
        print("주문 수량:", amount)
        print("손절:", sl, "익절:", tp)
        send_telegram(
            f"🧪 PAPER SHORT ENTRY\n"
            f"심볼: {SYMBOL}\n"
            f"가격: {price}\n"
            f"수량: {amount}\n"
            f"SL: {sl}\n"
            f"TP: {tp}"
        )
        trade_executed = True
        return

    print("🔥 [실주문] 숏 진입")

    try:
        order = exchange.create_market_sell_order(SYMBOL, amount)

        exchange.create_order(
            SYMBOL, "STOP_MARKET", "buy", amount,
            params={"stopPrice": sl, "closePosition": True}
        )
        exchange.create_order(
            SYMBOL, "TAKE_PROFIT_MARKET", "buy", amount,
            params={"stopPrice": tp, "closePosition": True}
        )

        send_telegram(
            f"🔥 LIVE SHORT ENTRY\n"
            f"심볼: {SYMBOL}\n"
            f"가격: {price}\n"
            f"수량: {amount}\n"
            f"SL: {sl}\n"
            f"TP: {tp}\n"
            f"주문ID: {order.get('id')}"
        )
        trade_executed = True

    except Exception as e:
        print("숏 주문 오류:", e)
        send_telegram(f"❌ SHORT 주문 오류\n{e}")

# =========================
# 메인 루프
# =========================
def run() -> None:
    global last_candle_time, last_position, trading_enabled
    global entry_price_global, entry_side_global, entry_amount_global
    global last_status_alert_time

    while True:
        try:
            check_telegram_commands()

            candles = exchange.fetch_ohlcv(SYMBOL, TIMEFRAME, limit=100)
            df = pd.DataFrame(candles, columns=[
                "time", "open", "high", "low", "close", "volume"
            ])

            current_time = df["time"].iloc[-1]

            if last_candle_time == current_time:
                print("새 캔들 대기 중...")
                time.sleep(30)
                continue

            last_candle_time = current_time

            balance = get_usdt_balance()
            log_equity(balance)
            check_mdd(balance)

            if not trading_enabled:
                print("⛔ 거래 중지 상태")
                time.sleep(30)
                continue

            df = add_indicators(df)
            signal, price, ma_s, ma_l, rsi = get_signal(df)

            print("가격:", price, "MA14:", ma_s, "MA40:", ma_l, "RSI:", rsi)

            now_ts = time.time()
            if now_ts - last_status_alert_time >= STATUS_ALERT_INTERVAL:
                send_telegram(
                    f"📊 시장 상태\n"
                    f"심볼: {SYMBOL}\n"
                    f"가격: {round(price,2)}\n"
                    f"MA14: {round(ma_s,2)}\n"
                    f"MA40: {round(ma_l,2)}\n"
                    f"RSI: {round(rsi,2)}\n"
                    f"잔고: {round(balance,4)}"
                )
                last_status_alert_time = now_ts

            pos = get_position()

            if last_position is not None and pos is None:
                print("📉 포지션 종료 감지")

                pnl = 0.0
                total_fee = 0.0
                slippage_cost = 0.0

                if entry_price_global is not None and entry_amount_global is not None and entry_side_global is not None:
                    pnl, total_fee, slippage_cost = calculate_real_trade_result(
                        entry_side_global,
                        entry_price_global,
                        price,
                        entry_amount_global
                    )

                exit_type = "EXIT_LIVE" if LIVE_TRADING else "EXIT_PAPER"

                log_trade(
                    exit_type,
                    entry_side_global or "unknown",
                    price,
                    entry_amount_global or 0,
                    0,
                    0,
                    fee=total_fee,
                    slippage=slippage_cost,
                    result=pnl
                )

                send_telegram(
                    f"📉 포지션 종료\n"
                    f"심볼: {SYMBOL}\n"
                    f"방향: {entry_side_global}\n"
                    f"종료가격: {price}\n"
                    f"손익: {round(pnl,4)} USDT\n"
                    f"수수료: {round(total_fee,4)}\n"
                    f"슬리피지비용: {round(slippage_cost,4)}"
                )

                entry_price_global = None
                entry_side_global = None
                entry_amount_global = None

            last_position = pos

            if ONE_TRADE_ONLY and trade_executed and pos is None:
                print("⛔ 1회 진입 제한 활성화 - 추가 진입 금지")
                print("------------")
                time.sleep(30)
                continue

            if pos is None and signal is not None:
                raw_amount = calculate_order_amount(
                    balance, RISK_PERCENT, STOP_LOSS_PERCENT, price
                )
                amount = normalize_amount(SYMBOL, raw_amount, price)

                print("원시 수량:", raw_amount)
                print("정리된 수량:", amount)

                if not can_place_order(amount):
                    print("주문 안 함: 최소 주문 수량 또는 최소 주문 금액 미달")
                    send_telegram(
                        f"⚠️ 주문 안 함\n"
                        f"심볼: {SYMBOL}\n"
                        f"원시 수량: {raw_amount}\n"
                        f"정리 수량: {amount}\n"
                        f"가격: {price}"
                    )
                else:
                    cancel_orders()

                    if signal == "long":
                        place_long(price, amount)
                    elif signal == "short":
                        place_short(price, amount)

            elif pos is not None:
                print("포지션 보유 중")
            else:
                print("대기")

            print("------------")
            time.sleep(30)

        except Exception as e:
            print("에러:", e)
            send_telegram(f"❌ 봇 에러\n{e}")
            time.sleep(30)

# =========================
# 시작
# =========================
if __name__ == "__main__":
    print("=" * 50)
    print("LIVE_TRADING =", LIVE_TRADING)
    if LIVE_TRADING:
        print("🚨🚨🚨 실거래 모드 🚨🚨🚨")
        print("실제 돈이 사용됩니다!")
    else:
        print("🧪 테스트 모드")
    print("=" * 50)

    send_telegram(
        f"🤖 봇 시작\n"
        f"심볼: {SYMBOL}\n"
        f"타임프레임: {TIMEFRAME}\n"
        f"LIVE_TRADING: {LIVE_TRADING}"
    )

    init_log_file()
    init_equity_file()
    setup_exchange()
    run()
