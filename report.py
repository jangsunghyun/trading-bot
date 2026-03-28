import pandas as pd
import requests
from datetime import datetime

# =========================
# 텔레그램 설정
# =========================
TELEGRAM_ENABLED = True
TELEGRAM_BOT_TOKEN = "YOUR_NEW_TELEGRAM_BOT_TOKEN"
TELEGRAM_CHAT_ID = "5708645816"

TRADE_LOG_FILE = "trade_log.csv"
EQUITY_FILE = "equity_curve.csv"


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


def safe_read_csv(path: str):
    try:
        return pd.read_csv(path)
    except FileNotFoundError:
        print(f"파일 없음: {path}")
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
            "total_fee": 0.0,
            "total_slippage": 0.0,
        }

    exit_df = trade_df[trade_df["type"].isin(["EXIT_PAPER", "EXIT_LIVE"])].copy()

    if exit_df.empty:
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
            "total_fee": 0.0,
            "total_slippage": 0.0,
        }

    exit_df["result"] = pd.to_numeric(exit_df["result"], errors="coerce")
    exit_df["fee"] = pd.to_numeric(exit_df["fee"], errors="coerce")
    exit_df["slippage"] = pd.to_numeric(exit_df["slippage"], errors="coerce")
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

    total_fee = exit_df["fee"].fillna(0).sum()
    total_slippage = exit_df["slippage"].fillna(0).sum()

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
        "total_fee": float(total_fee),
        "total_slippage": float(total_slippage),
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


def build_recent_trades_text(trade_df: pd.DataFrame, limit: int = 5) -> str:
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


def build_report_message(trade_stats: dict, equity_stats: dict, recent_trades_text: str) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    return (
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
        f"최대 연속 손실: {trade_stats['max_consecutive_losses']}\n"
        f"총 수수료: {trade_stats['total_fee']:.4f}\n"
        f"총 슬리피지 비용: {trade_stats['total_slippage']:.4f}\n\n"
        f"[계좌 / 수익곡선]\n"
        f"시작 잔고: {equity_stats['start_balance']:.2f}\n"
        f"현재 잔고: {equity_stats['current_balance']:.2f}\n"
        f"최고 잔고: {equity_stats['peak_balance']:.2f}\n"
        f"MDD: {equity_stats['mdd']:.2f} USDT\n"
        f"MDD(%): {equity_stats['mdd_percent']:.2f}%"
        f"{recent_trades_text}"
    )


def print_report(trade_stats: dict, equity_stats: dict) -> None:
    print("========== 자동 리포트 ==========")
    print("총 수익:", round(trade_stats["total_profit"], 2), "USDT")
    print("총 거래:", trade_stats["trades"])
    print("승리:", trade_stats["wins"])
    print("패배:", trade_stats["losses"])
    print("승률:", round(trade_stats["win_rate"], 2), "%")
    print("평균 이익:", round(trade_stats["avg_win"], 2))
    print("평균 손실:", round(trade_stats["avg_loss"], 2))
    print("손익비:", round(trade_stats["rr"], 2))
    print("최대 연속 손실:", trade_stats["max_consecutive_losses"])
    print("총 수수료:", round(trade_stats["total_fee"], 4))
    print("총 슬리피지 비용:", round(trade_stats["total_slippage"], 4))
    print("--------------------------------")
    print("시작 잔고:", round(equity_stats["start_balance"], 2))
    print("현재 잔고:", round(equity_stats["current_balance"], 2))
    print("최고 잔고:", round(equity_stats["peak_balance"], 2))
    print("MDD:", round(equity_stats["mdd"], 2), "USDT")
    print("MDD(%):", round(equity_stats["mdd_percent"], 2), "%")
    print("================================")


if __name__ == "__main__":
    trade_df = safe_read_csv(TRADE_LOG_FILE)
    equity_df = safe_read_csv(EQUITY_FILE)

    trade_stats = calculate_trade_stats(trade_df)
    equity_stats = calculate_equity_stats(equity_df)
    recent_trades_text = build_recent_trades_text(trade_df, limit=5)

    print_report(trade_stats, equity_stats)

    report_message = build_report_message(trade_stats, equity_stats, recent_trades_text)
    send_telegram(report_message)
