import time
import json
import os
import schedule
import numpy as np
import pandas as pd
import smtplib
import feedparser
import requests
from email.mime.text import MIMEText
from datetime import datetime
from zoneinfo import ZoneInfo
from urllib.parse import quote

ET = ZoneInfo("America/New_York")

GMAIL_ADDRESS  = "inspiration4leena@gmail.com"
GMAIL_PASSWORD = "pvrp ewep ckoa cdxc"
MY_SMS_EMAIL   = "4076901445@tmomail.net"

STARTING_CASH     = 100_000.00
STOP_LOSS_PCT     = 0.025
TAKE_PROFIT_PCT   = 0.04
MAX_POSITION_PCT  = 0.20
MAX_POSITIONS     = 4
MIN_TOTAL_SCORE   = 70
COOLDOWN_HOURS    = 4

RECENTLY_SOLD    = {}
SENTIMENT_CACHE  = {}

SMS_LOG          = []
MAX_SMS_PER_HOUR = 5

try:
    from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
    vader          = SentimentIntensityAnalyzer()
    VADER_AVAILABLE = True
except ImportError:
    VADER_AVAILABLE = False

UNIVERSE = [
    "AAPL","MSFT","NVDA","AMD","META","GOOGL","AMZN",
    "PLTR","ARM","SMCI","ADBE","CRM","ORCL","BBAI","SOUN","IREN","CORZ","WULF",
    "BTDR","CIFR","BTBT","ARBK",
    "MARA","RIOT","CLSK","HUT","MSTR","COIN","AFRM","UPST","DAVE","STEP",
    "CRSP","BEAM","NVAX","MRNA","HIMS","NUVL","RXRX","ACAD","SAGE","APGE","KROS","RDNT","VERV",
    "OXY","FSLR","ENPH","OKLO","SMR","NNE","BWXT","LEU","CCJ","UEC","DNN","UUUU",
    "GS","JPM","BAC","V","MA","XLF",
    "SPY","QQQ","IWM","SOXL","ARKK","XLK","XBI",
    "HOOD","SOFI","TSLA","NFLX","UBER","LUNR","ASTS","JOBY","LXFR",
    "RKLB","MNTS","PL","ACHR","LILM","RCAT","EDGW","KTOS","AVAV","CACI",
]

SECTOR_MAP = {
    "AAPL":"tech","MSFT":"tech","NVDA":"tech","AMD":"tech","META":"tech",
    "GOOGL":"tech","AMZN":"tech","PLTR":"tech","ARM":"tech","SMCI":"tech",
    "ADBE":"tech","CRM":"tech","ORCL":"tech","BBAI":"tech","SOUN":"tech",
    "MARA":"crypto","RIOT":"crypto","CLSK":"crypto","IREN":"crypto",
    "HUT":"crypto","MSTR":"crypto","COIN":"crypto","WULF":"crypto",
    "BTDR":"crypto","CIFR":"crypto","BTBT":"crypto","CORZ":"crypto",
    "CRSP":"biotech","BEAM":"biotech","NVAX":"biotech","MRNA":"biotech",
    "HIMS":"biotech","NUVL":"biotech","RXRX":"biotech","ACAD":"biotech",
    "SAGE":"biotech","APGE":"biotech","KROS":"biotech","RDNT":"biotech","VERV":"biotech",
    "OXY":"energy","FSLR":"energy","ENPH":"energy","OKLO":"energy",
    "SMR":"energy","NNE":"energy","BWXT":"energy","LEU":"energy",
    "CCJ":"energy","UEC":"energy","DNN":"energy","UUUU":"energy",
    "GS":"finance","JPM":"finance","BAC":"finance","V":"finance","MA":"finance","XLF":"finance",
    "SPY":"etf","QQQ":"etf","IWM":"etf","SOXL":"etf","ARKK":"etf","XLK":"etf","XBI":"etf",
    "HOOD":"misc","SOFI":"misc","TSLA":"misc","NFLX":"misc","UBER":"misc",
    "LUNR":"space","ASTS":"space","JOBY":"space","RKLB":"space","MNTS":"space",
    "PL":"space","ACHR":"space","LILM":"space","RCAT":"space","EDGW":"defense",
    "KTOS":"defense","AVAV":"defense","CACI":"defense","LXFR":"misc",
}

PORTFOLIO_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "portfolio.json")


def log(msg):
    ts = datetime.now(ET).strftime("%H:%M:%S")
    print(f"[{ts}] {msg}")


def send_sms(msg):
    global SMS_LOG
    now     = datetime.now(ET)
    SMS_LOG = [t for t in SMS_LOG if (now - t).total_seconds() < 3600]
    if len(SMS_LOG) >= MAX_SMS_PER_HOUR:
        log(f"SMS rate limit reached ({MAX_SMS_PER_HOUR}/hr) — skipping")
        return
    try:
        email = MIMEText(msg)
        email["From"]    = GMAIL_ADDRESS
        email["To"]      = MY_SMS_EMAIL
        email["Subject"] = ""
        server = smtplib.SMTP("smtp.gmail.com", 587)
        server.starttls()
        server.login(GMAIL_ADDRESS, GMAIL_PASSWORD)
        server.sendmail(GMAIL_ADDRESS, MY_SMS_EMAIL, email.as_string())
        server.quit()
        SMS_LOG.append(now)
        log("SMS sent")
    except Exception as e:
        log(f"SMS error: {e}")


def load_portfolio() -> dict:
    if os.path.exists(PORTFOLIO_FILE):
        try:
            with open(PORTFOLIO_FILE, "r") as f:
                return json.load(f)
        except:
            pass
    return {
        "cash":         STARTING_CASH,
        "positions":    {},
        "trades":       [],
        "recently_sold": {},
        "stats": {
            "total_trades":   0,
            "winning_trades": 0,
            "losing_trades":  0,
            "total_pnl":      0.0,
            "started":        datetime.now(ET).isoformat(),
        }
    }


def save_portfolio(portfolio: dict):
    with open(PORTFOLIO_FILE, "w") as f:
        json.dump(portfolio, f, indent=2)


def get_current_price(ticker: str) -> float:
    import yfinance as yf
    try:
        t     = yf.Ticker(ticker)
        price = t.fast_info.last_price
        if price and price > 0:
            return float(price)
        hist = t.history(period="1d")
        if not hist.empty:
            return float(hist["Close"].iloc[-1])
    except:
        pass
    return 0.0


def get_portfolio_value(portfolio: dict) -> float:
    total = portfolio["cash"]
    for ticker, pos in portfolio["positions"].items():
        price  = get_current_price(ticker)
        total += (price if price > 0 else pos["avg_price"]) * pos["shares"]
    return total


def print_portfolio(portfolio: dict):
    value   = get_portfolio_value(portfolio)
    pnl     = value - STARTING_CASH
    pnl_pct = pnl / STARTING_CASH * 100

    log(f"\n{'-'*55}")
    log(f"PORTFOLIO SUMMARY")
    log(f"{'-'*55}")
    log(f"  Starting cash:  ${STARTING_CASH:>12,.2f}")
    log(f"  Current value:  ${value:>12,.2f}")
    log(f"  Total P&L:      ${pnl:>+12,.2f} ({pnl_pct:+.2f}%)")
    log(f"  Cash available: ${portfolio['cash']:>12,.2f}")
    log(f"  Open positions: {len(portfolio['positions'])}")

    if portfolio["positions"]:
        log(f"\n  OPEN POSITIONS:")
        for ticker, pos in portfolio["positions"].items():
            price   = get_current_price(ticker)
            pnl_pos = ((price - pos["avg_price"]) / pos["avg_price"] * 100) if price > 0 else 0.0
            log(f"  {ticker:6s} | {pos['shares']}x @ ${pos['avg_price']:.2f} | "
                f"now ${price:.2f} | {pnl_pos:+.2f}% | "
                f"stop ${pos['stop']:.2f} | target ${pos['target']:.2f}")

    stats    = portfolio["stats"]
    win_rate = (stats["winning_trades"] / stats["total_trades"] * 100) if stats["total_trades"] > 0 else 0
    log(f"\n  TRADE STATS:")
    log(f"  Total trades: {stats['total_trades']}")
    log(f"  Winners:      {stats['winning_trades']}")
    log(f"  Losers:       {stats['losing_trades']}")
    log(f"  Win rate:     {win_rate:.1f}%")
    log(f"  Realized P&L: ${stats['total_pnl']:+,.2f}")
    log(f"{'-'*55}\n")


def score_structure(close: pd.Series) -> tuple[int, str]:
    if len(close) < 200:
        return 0, "insufficient history"
    price  = float(close.iloc[-1])
    ema20  = float(close.ewm(span=20,  adjust=False).mean().iloc[-1])
    ema50  = float(close.ewm(span=50,  adjust=False).mean().iloc[-1])
    ema200 = float(close.ewm(span=200, adjust=False).mean().iloc[-1])

    if price > ema20 and price > ema50 and price > ema200 and ema20 > ema50 and ema50 > ema200:
        return 25, f"full bull stack {price:.2f} > EMA20({ema20:.2f}) > EMA50({ema50:.2f}) > EMA200({ema200:.2f})"
    elif price > ema20 and price > ema50 and ema20 > ema50:
        return 18, f"short+mid uptrend: price > EMA20 > EMA50"
    elif price > ema20:
        return 10, f"short-term only: price > EMA20({ema20:.2f})"
    elif price > ema200:
        return 5,  f"above EMA200 only"
    else:
        return 0,  f"below all EMAs"


def calculate_rsi(close: pd.Series, period: int = 14) -> float:
    delta    = close.diff()
    gain     = delta.clip(lower=0)
    loss     = -delta.clip(upper=0)
    avg_gain = gain.ewm(com=period - 1, adjust=False).mean()
    avg_loss = loss.ewm(com=period - 1, adjust=False).mean()
    rs  = avg_gain / avg_loss.replace(0, 1e-10)
    rsi = 100 - (100 / (1 + rs))
    return float(rsi.iloc[-1])


def score_momentum(close: pd.Series) -> tuple[int, str]:
    if len(close) < 20:
        return 0, "insufficient history"
    rsi = calculate_rsi(close)
    if 55 <= rsi <= 70:
        return 25, f"RSI {rsi:.1f} momentum zone (55-70)"
    elif 45 <= rsi < 55:
        return 18, f"RSI {rsi:.1f} building (45-55)"
    elif 40 <= rsi < 45:
        return 10, f"RSI {rsi:.1f} recovering (40-45)"
    elif 70 < rsi <= 80:
        return 5,  f"RSI {rsi:.1f} strong but watch overbought"
    else:
        return 0,  f"RSI {rsi:.1f} {'overbought' if rsi > 80 else 'weak'}"


def score_liquidity(close: pd.Series, volume: pd.Series) -> tuple[int, str]:
    if len(volume) < 22:
        return 0, "insufficient history"
    vol_complete  = volume.iloc[:-1]
    avg_vol_20    = float(vol_complete.iloc[-20:].mean())
    cur_vol       = float(vol_complete.iloc[-1])
    vol_ratio     = cur_vol / avg_vol_20 if avg_vol_20 > 0 else 1.0
    vol_5d_recent = float(vol_complete.iloc[-5:].mean())
    vol_5d_prior  = float(vol_complete.iloc[-10:-5].mean())
    vol_trending  = vol_5d_recent > vol_5d_prior

    if vol_ratio >= 2.0 and vol_trending:
        return 20, f"volume {vol_ratio:.1f}x avg trending up"
    elif vol_ratio >= 2.0:
        return 15, f"volume {vol_ratio:.1f}x avg spike"
    elif vol_ratio >= 1.5:
        return 15, f"volume {vol_ratio:.1f}x avg elevated"
    elif vol_ratio >= 0.8:
        return 10, f"volume {vol_ratio:.1f}x avg normal"
    elif vol_trending:
        return 5,  f"volume {vol_ratio:.1f}x avg trending up"
    else:
        return 0,  f"volume {vol_ratio:.1f}x avg low participation"


MARKOV_STATES = ["Bear", "Sideways", "Bull"]


def label_regimes(close: pd.Series, window: int = 20, threshold: float = 0.02) -> pd.Series:
    rolling = close.pct_change(window)
    labels  = pd.Series(1, index=close.index, dtype=int)
    labels[rolling >  threshold] = 2
    labels[rolling < -threshold] = 0
    return labels.dropna()


def build_transition_matrix(labels: pd.Series) -> np.ndarray:
    counts = np.zeros((3, 3), dtype=float)
    arr    = labels.to_numpy()
    for i in range(len(arr) - 1):
        counts[arr[i], arr[i + 1]] += 1
    row_sums = counts.sum(axis=1, keepdims=True)
    row_sums[row_sums == 0] = 1.0
    return counts / row_sums


def stationary_distribution(P: np.ndarray) -> np.ndarray:
    eigvals, eigvecs = np.linalg.eig(P.T)
    idx = np.argmin(np.abs(eigvals - 1.0))
    vec = np.real(eigvecs[:, idx])
    vec = np.abs(vec)
    return vec / vec.sum()


def score_regime(close: pd.Series) -> tuple[int, str, dict]:
    if len(close) < 300:
        return 0, "insufficient history", {}
    labels = label_regimes(close)
    P      = build_transition_matrix(labels)
    pi     = stationary_distribution(P)

    current_state = int(labels.iloc[-1])
    bull_prob     = float(P[current_state, 2])
    bear_prob     = float(P[current_state, 0])
    signal        = bull_prob - bear_prob
    stat_bull     = float(pi[2])

    data = {
        "current_state": MARKOV_STATES[current_state],
        "signal":        signal,
        "bull_prob":     bull_prob,
        "bear_prob":     bear_prob,
        "stat_bull":     stat_bull,
    }

    if signal > 0.20 and stat_bull > 0.55:
        return 30, f"regime={MARKOV_STATES[current_state]} signal={signal:+.3f} stat_bull={stat_bull*100:.1f}% strong", data
    elif signal > 0.12 and stat_bull > 0.50:
        return 22, f"regime={MARKOV_STATES[current_state]} signal={signal:+.3f} stat_bull={stat_bull*100:.1f}%", data
    elif signal > 0.08:
        return 15, f"regime={MARKOV_STATES[current_state]} signal={signal:+.3f}", data
    elif signal > 0.04:
        return 8,  f"regime={MARKOV_STATES[current_state]} signal={signal:+.3f} marginal", data
    else:
        return 0,  f"regime={MARKOV_STATES[current_state]} signal={signal:+.3f} no edge", data


def fetch_sentiment(ticker: str, num_articles: int = 10) -> tuple[int, str, float]:
    if not VADER_AVAILABLE:
        return 0, "sentiment unavailable", 0.0

    if ticker in SENTIMENT_CACHE:
        c = SENTIMENT_CACHE[ticker]
        return c["score"], c["label"], c["compound"]

    try:
        query   = quote(f"{ticker} stock")
        rss_url = f"https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"
        feed    = feedparser.parse(rss_url)
        entries = feed.entries[:num_articles]

        if not entries:
            SENTIMENT_CACHE[ticker] = {"score": 0, "label": "no news", "compound": 0.0}
            return 0, "no news found", 0.0

        scores = [vader.polarity_scores(e.get("title", ""))["compound"] for e in entries]

        avg_compound = sum(scores) / len(scores)
        n_articles   = len(scores)
        n_positive   = sum(1 for s in scores if s > 0.05)
        n_negative   = sum(1 for s in scores if s < -0.05)

        if avg_compound >= 0.30:
            score = 15
            label = f"strongly positive ({n_positive}/{n_articles} bullish)"
        elif avg_compound >= 0.10:
            score = 10
            label = f"positive ({n_positive}/{n_articles} bullish)"
        elif avg_compound >= 0.00:
            score = 5
            label = f"neutral"
        elif avg_compound >= -0.20:
            score = 0
            label = f"negative ({n_negative}/{n_articles} bearish)"
        else:
            score = -10
            label = f"strongly negative ({n_negative}/{n_articles} bearish)"

        SENTIMENT_CACHE[ticker] = {
            "score":    score,
            "label":    label,
            "compound": avg_compound,
            "articles": n_articles,
        }
        return score, label, avg_compound

    except Exception as e:
        SENTIMENT_CACHE[ticker] = {"score": 0, "label": "error", "compound": 0.0}
        return 0, f"sentiment error: {e}", 0.0


def compute_signal(ticker: str, years: int = 3) -> dict | None:
    import yfinance as yf
    try:
        df = yf.download(ticker, period=f"{years}y", progress=False, auto_adjust=True)
        if df.empty or len(df) < 220:
            return None
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)

        close  = df["Close"].dropna()
        volume = df["Volume"].dropna()

        s_str,  r_str         = score_structure(close)
        s_mom,  r_mom         = score_momentum(close)
        s_liq,  r_liq         = score_liquidity(close, volume)
        s_reg,  r_reg, r_data = score_regime(close)
        s_sent, r_sent, compound = fetch_sentiment(ticker)

        total = s_str + s_mom + s_liq + s_reg + s_sent

        return {
            "ticker":             ticker,
            "price":              float(close.iloc[-1]),
            "total_score":        total,
            "score_structure":    s_str,
            "score_momentum":     s_mom,
            "score_liquidity":    s_liq,
            "score_regime":       s_reg,
            "score_sentiment":    s_sent,
            "reason_structure":   r_str,
            "reason_momentum":    r_mom,
            "reason_liquidity":   r_liq,
            "reason_regime":      r_reg,
            "reason_sentiment":   r_sent,
            "sentiment_compound": compound,
            "current_state":      r_data.get("current_state", "Unknown"),
            "bull_prob":          r_data.get("bull_prob", 0),
            "bear_prob":          r_data.get("bear_prob", 0),
            "regime_signal":      r_data.get("signal", 0),
            "stat_bull":          r_data.get("stat_bull", 0),
        }
    except Exception as e:
        log(f"  Signal error {ticker}: {e}")
        return None


def scan_universe() -> list[dict]:
    log(f"  Scanning {len(UNIVERSE)} tickers...")
    results = []
    for ticker in set(UNIVERSE):
        r = compute_signal(ticker)
        if r is None:
            continue
        score = r["total_score"]
        if score >= 40:
            log(
                f"  {ticker:6s} {score:3d}/100 | "
                f"STR={r['score_structure']:2d} "
                f"MOM={r['score_momentum']:2d} "
                f"LIQ={r['score_liquidity']:2d} "
                f"REG={r['score_regime']:2d} "
                f"SENT={r.get('score_sentiment', 0):+3d} | "
                f"{r['current_state']:8s} bull={r['bull_prob']*100:.1f}%"
            )
        if score >= MIN_TOTAL_SCORE:
            results.append(r)

    results.sort(key=lambda x: x["total_score"], reverse=True)
    log(f"  {len(results)} cleared {MIN_TOTAL_SCORE}/100")
    return results


def scan_sec_filings():
    log("  Scanning SEC filings...")
    try:
        url  = (
            "https://efts.sec.gov/LATEST/search-index?"
            "q=%22acquisition%22&dateRange=custom"
            f"&startdt={datetime.now(ET).strftime('%Y-%m-%d')}&forms=8-K"
        )
        resp = requests.get(
            url,
            headers={"User-Agent": "MarkovBot research@example.com"},
            timeout=10
        )
        hits         = resp.json().get("hits", {}).get("hits", [])
        universe_set = set(UNIVERSE)
        for h in hits[:20]:
            name = (h.get("_source", {}).get("entity_name") or "").upper()
            for ticker in universe_set:
                if ticker in name:
                    log(f"  SEC filing found: {ticker}")
    except Exception as e:
        log(f"  SEC error: {e}")


def buy(portfolio: dict, signal: dict) -> bool:
    ticker = signal["ticker"]
    price  = signal["price"]

    if ticker in portfolio["positions"]:
        log(f"  Already holding {ticker}")
        return False
    if len(portfolio["positions"]) >= MAX_POSITIONS:
        log(f"  Max positions reached")
        return False

    portfolio_value = get_portfolio_value(portfolio)
    budget  = portfolio_value * MAX_POSITION_PCT
    shares  = int(budget / price)

    if shares < 1 or portfolio["cash"] < shares * price:
        log(f"  Not enough cash for {ticker}")
        return False

    cost   = round(shares * price, 2)
    stop   = round(price * (1 - STOP_LOSS_PCT),  2)
    target = round(price * (1 + TAKE_PROFIT_PCT), 2)

    portfolio["cash"] -= cost
    portfolio["positions"][ticker] = {
        "shares":     shares,
        "avg_price":  price,
        "entry_date": datetime.now(ET).isoformat(),
        "stop":       stop,
        "target":     target,
        "score":      signal["total_score"],
        "regime":     signal["current_state"],
    }
    portfolio["trades"].append({
        "action":    "BUY",
        "ticker":    ticker,
        "shares":    shares,
        "price":     price,
        "cost":      cost,
        "stop":      stop,
        "target":    target,
        "score":     signal["total_score"],
        "timestamp": datetime.now(ET).isoformat(),
        "reason":    (
            f"STR={signal['score_structure']} MOM={signal['score_momentum']} "
            f"LIQ={signal['score_liquidity']} REG={signal['score_regime']} "
            f"SENT={signal.get('score_sentiment', 0)}"
        ),
    })
    portfolio["stats"]["total_trades"] += 1
    save_portfolio(portfolio)

    log(f"  BUY {shares}x {ticker} @ ${price:.2f} | cost ${cost:.2f} | stop ${stop} | target ${target}")
    log(f"     Score {signal['total_score']}/100 | {signal['current_state']} | bull {signal['bull_prob']*100:.1f}%")
    log(f"     Sentiment: {signal.get('reason_sentiment', 'n/a')} | Cash: ${portfolio['cash']:,.2f}")

    send_sms(
        f"Markov Bot BUY\n"
        f"{ticker} @ ${price:.2f}\n"
        f"Shares: {shares} | Cost: ${cost:.2f}\n"
        f"Score: {signal['total_score']}/100\n"
        f"STR={signal['score_structure']} MOM={signal['score_momentum']} "
        f"LIQ={signal['score_liquidity']} REG={signal['score_regime']} "
        f"SENT={signal.get('score_sentiment', 0)}\n"
        f"Regime: {signal['current_state']} | Bull: {signal['bull_prob']*100:.1f}%\n"
        f"Stop: ${stop} | Target: ${target}"
    )
    return True


def sell(portfolio: dict, ticker: str, reason: str) -> bool:
    if ticker not in portfolio["positions"]:
        return False

    pos   = portfolio["positions"][ticker]
    price = get_current_price(ticker)
    if price <= 0:
        price = pos["avg_price"]

    shares   = pos["shares"]
    proceeds = round(shares * price, 2)
    pnl      = round(proceeds - (shares * pos["avg_price"]), 2)
    pnl_pct  = round(pnl / (shares * pos["avg_price"]) * 100, 2)

    portfolio["cash"] += proceeds
    portfolio["stats"]["total_pnl"] += pnl
    if pnl >= 0:
        portfolio["stats"]["winning_trades"] += 1
    else:
        portfolio["stats"]["losing_trades"] += 1

    portfolio["trades"].append({
        "action":    "SELL",
        "ticker":    ticker,
        "shares":    shares,
        "price":     price,
        "proceeds":  proceeds,
        "pnl":       pnl,
        "pnl_pct":   pnl_pct,
        "reason":    reason,
        "timestamp": datetime.now(ET).isoformat(),
    })

    del portfolio["positions"][ticker]
    RECENTLY_SOLD[ticker]                   = datetime.now(ET)
    portfolio["recently_sold"][ticker]      = datetime.now(ET).isoformat()
    log(f"  {ticker} added to cooldown for {COOLDOWN_HOURS}h")
    save_portfolio(portfolio)

    now = datetime.now(ET)
    portfolio["recently_sold"] = {
        t: ts for t, ts in portfolio.get("recently_sold", {}).items()
        if (now - datetime.fromisoformat(ts).replace(tzinfo=ET)).total_seconds() / 3600 < COOLDOWN_HOURS
    }
    save_portfolio(portfolio)

    result = "WIN" if pnl >= 0 else "LOSS"
    log(f"  SELL {shares}x {ticker} @ ${price:.2f} | P&L ${pnl:+.2f} ({pnl_pct:+.2f}%) [{result}] | {reason}")

    send_sms(
        f"Markov Bot SELL\n"
        f"{ticker} @ ${price:.2f}\n"
        f"P&L: ${pnl:+.2f} ({pnl_pct:+.2f}%) [{result}]\n"
        f"Reason: {reason}"
    )
    return True


def monitor_and_exit(portfolio: dict):
    if not portfolio["positions"]:
        return

    now = datetime.now(ET)

    market_is_closing = (now.hour == 15 and now.minute >= 40) or now.hour >= 16
    if market_is_closing:
        log("  Market closing — force closing all positions")
        for ticker in list(portfolio["positions"].keys()):
            sell(portfolio, ticker, "EOD forced close")
            portfolio = load_portfolio()
        return

    log(f"  Monitoring {len(portfolio['positions'])} positions...")
    for ticker in list(portfolio["positions"].keys()):
        if ticker not in portfolio["positions"]:
            continue

        pos   = portfolio["positions"][ticker]
        price = get_current_price(ticker)
        if price <= 0:
            continue

        pnl_pct = (price - pos["avg_price"]) / pos["avg_price"] * 100
        log(f"  {ticker}: ${pos['avg_price']:.2f} -> ${price:.2f} | {pnl_pct:+.2f}%")

        if price <= pos["stop"]:
            sell(portfolio, ticker, f"Stop loss hit ${price:.2f} ({pnl_pct:.2f}%)")
            continue

        if price >= pos["target"]:
            sell(portfolio, ticker, f"Take profit hit ${price:.2f} ({pnl_pct:.2f}%)")
            continue

        sig = compute_signal(ticker)
        if sig and sig["total_score"] < 40:
            sell(portfolio, ticker,
                 f"Signal degraded {sig['total_score']}/100 "
                 f"(STR={sig['score_structure']} MOM={sig['score_momentum']} "
                 f"LIQ={sig['score_liquidity']} REG={sig['score_regime']})")


def monitor_tick():
    portfolio = load_portfolio()
    monitor_and_exit(portfolio)


def market_is_bullish() -> bool:
    import yfinance as yf
    try:
        df = yf.download("SPY", period="3mo", progress=False, auto_adjust=True)
        if df.empty:
            return True
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        close   = df["Close"].dropna()
        ema20   = float(close.ewm(span=20, adjust=False).mean().iloc[-1])
        price   = float(close.iloc[-1])
        bullish = price > ema20
        log(f"  Market filter: SPY ${price:.2f} vs EMA20 ${ema20:.2f} — {'BULLISH' if bullish else 'BEARISH'}")
        return bullish
    except:
        return True


def full_scan():
    now = datetime.now(ET)
    log(f"\n{'='*55}")
    log(f"MARKOV BOT — {now.strftime('%A %b %d %H:%M ET')}")
    log(f"EMA20/50/200 | RSI | Volume | Markov | Sentiment")
    log(f"{'='*55}")

    if now.weekday() >= 5:
        log("Weekend — skipping")
        return

    if now.hour >= 16 or now.hour < 9 or (now.hour == 9 and now.minute < 30):
        portfolio = load_portfolio()
        if portfolio["positions"]:
            log(f"Market closed — closing {len(portfolio['positions'])} positions")
            for ticker in list(portfolio["positions"].keys()):
                sell(portfolio, ticker, "Market closed EOD close")
                portfolio = load_portfolio()
        log(f"Market closed ({now.strftime('%H:%M')}) — skipping scan")
        return

    portfolio = load_portfolio()
    print_portfolio(portfolio)

    for ticker, sold_time in portfolio.get("recently_sold", {}).items():
        if ticker not in RECENTLY_SOLD:
            try:
                RECENTLY_SOLD[ticker] = datetime.fromisoformat(sold_time).replace(tzinfo=ET)
            except:
                pass

    monitor_and_exit(portfolio)
    portfolio = load_portfolio()

    now = datetime.now(ET)
    if (now.hour == 15 and now.minute >= 40) or now.hour >= 16:
        log("  Near close — skipping new buys")
        return

    if now.hour >= 13:
        log("  Past 1PM ET — monitoring only, no new entries")
        return

    scan_sec_filings()

    if now.hour == 9 and now.minute < 35:
        SENTIMENT_CACHE.clear()
        log("  Sentiment cache cleared for new day")

    signals = scan_universe()

    if not signals:
        log("No signals cleared threshold this scan")
        return

    log(f"\nTOP SIGNALS:")
    for i, s in enumerate(signals[:5]):
        log(f"  #{i+1} {s['ticker']:6s} {s['total_score']:3d}/100 | "
            f"STR={s['score_structure']:2d} MOM={s['score_momentum']:2d} "
            f"LIQ={s['score_liquidity']:2d} REG={s['score_regime']:2d} "
            f"SENT={s.get('score_sentiment', 0):+3d} | "
            f"{s['current_state']} bull={s['bull_prob']*100:.1f}%")
        log(f"      {s['reason_structure']}")
        log(f"      {s['reason_momentum']}")
        log(f"      {s['reason_liquidity']}")
        log(f"      {s['reason_regime']}")
        log(f"      sentiment: {s.get('reason_sentiment', 'n/a')}")

    slots = MAX_POSITIONS - len(portfolio["positions"])
    if slots <= 0:
        log(f"Max positions reached ({MAX_POSITIONS})")
        return

    if not market_is_bullish():
        log("  Market bearish — skipping all new entries")
        return

    sectors_held = {SECTOR_MAP.get(t, "misc") for t in portfolio["positions"]}

    placed = 0
    for signal in signals:
        if len(portfolio["positions"]) >= MAX_POSITIONS:
            break
        if signal["ticker"] in portfolio["positions"]:
            continue

        ticker_sector = SECTOR_MAP.get(signal["ticker"], "misc")
        if ticker_sector in sectors_held:
            log(f"  Skipping {signal['ticker']} — already holding {ticker_sector} sector")
            continue

        if signal["score_liquidity"] < 5:
            log(f"  Skipping {signal['ticker']} — low volume (LIQ={signal['score_liquidity']})")
            continue

        if signal.get("score_sentiment", 0) <= -10:
            log(f"  Skipping {signal['ticker']} — negative sentiment ({signal.get('reason_sentiment', '')})")
            continue

        if signal["ticker"] in RECENTLY_SOLD:
            sold_at     = RECENTLY_SOLD[signal["ticker"]]
            hours_since = (datetime.now(ET) - sold_at).total_seconds() / 3600
            if hours_since < COOLDOWN_HOURS:
                log(f"  Skipping {signal['ticker']} — sold {hours_since:.1f}h ago (cooldown)")
                continue
            else:
                del RECENTLY_SOLD[signal["ticker"]]

        success = buy(portfolio, signal)
        if success:
            placed += 1
            sectors_held.add(ticker_sector)
        portfolio = load_portfolio()

    log(f"\nDone | {placed} buys | {len(portfolio['positions'])}/{MAX_POSITIONS} positions")


def eod_close():
    now = datetime.now(ET)
    if now.weekday() >= 5:
        return
    log("END OF DAY — closing all positions")
    portfolio = load_portfolio()
    if not portfolio["positions"]:
        log("  No open positions to close")
        return
    tickers = list(portfolio["positions"].keys())
    for ticker in tickers:
        pos   = portfolio["positions"][ticker]
        price = get_current_price(ticker)
        if price <= 0:
            price = pos["avg_price"]
        shares   = pos["shares"]
        proceeds = round(shares * price, 2)
        pnl      = round(proceeds - (shares * pos["avg_price"]), 2)
        pnl_pct  = round(pnl / (shares * pos["avg_price"]) * 100, 2)
        portfolio["cash"]                          += proceeds
        portfolio["stats"]["total_pnl"]            += pnl
        if pnl >= 0:
            portfolio["stats"]["winning_trades"]   += 1
        else:
            portfolio["stats"]["losing_trades"]    += 1
        portfolio["trades"].append({
            "action": "SELL", "ticker": ticker, "shares": shares,
            "price": price, "proceeds": proceeds, "pnl": pnl,
            "pnl_pct": pnl_pct, "reason": "EOD close",
            "timestamp": datetime.now(ET).isoformat(),
        })
        RECENTLY_SOLD[ticker]              = datetime.now(ET)
        portfolio["recently_sold"][ticker] = datetime.now(ET).isoformat()
        del portfolio["positions"][ticker]
        log(f"  EOD closed {ticker} @ ${price:.2f} | P&L ${pnl:+.2f}")

    save_portfolio(portfolio)
    send_sms(
        f"EOD close — {len(tickers)} positions closed\n"
        f"Realized P&L: ${portfolio['stats']['total_pnl']:+,.2f}"
    )


def daily_summary():
    if datetime.now(ET).weekday() >= 5:
        return
    portfolio = load_portfolio()
    value     = get_portfolio_value(portfolio)
    pnl       = value - STARTING_CASH
    pnl_pct   = pnl / STARTING_CASH * 100
    stats     = portfolio["stats"]
    win_rate  = (stats["winning_trades"] / stats["total_trades"] * 100) if stats["total_trades"] > 0 else 0

    lines = [
        f"{t}: {((get_current_price(t) - p['avg_price']) / p['avg_price'] * 100):+.2f}%"
        for t, p in portfolio["positions"].items()
    ]

    msg = (
        f"Markov Bot Daily Summary\n"
        f"Portfolio: ${value:,.2f}\n"
        f"Total P&L: ${pnl:+,.2f} ({pnl_pct:+.2f}%)\n"
        f"Win rate: {win_rate:.1f}% ({stats['winning_trades']}W / {stats['losing_trades']}L)\n"
        f"Positions ({len(portfolio['positions'])}):\n" +
        ("\n".join(lines) if lines else "None")
    )
    log(msg)
    send_sms(msg)
    print_portfolio(portfolio)


def live_snapshot():
    portfolio = load_portfolio()
    value     = get_portfolio_value(portfolio)
    pnl       = value - STARTING_CASH
    pnl_pct   = pnl / STARTING_CASH * 100

    print(f"\n{'='*60}")
    print(f"LIVE SNAPSHOT — {datetime.now(ET).strftime('%b %d %H:%M:%S ET')}")
    print(f"{'='*60}")
    print(f"  Portfolio: ${value:,.2f} ({pnl:+,.2f} / {pnl_pct:+.2f}%)")
    print(f"  Cash:      ${portfolio['cash']:,.2f}")
    print()

    if portfolio["positions"]:
        print(f"  {'Ticker':<6} {'Shares':>6} {'Entry':>8} {'Live':>8} {'P&L%':>7} {'Stop':>8} {'Target':>8} {'Score':>6}")
        print(f"  {'-'*65}")
        for ticker, pos in portfolio["positions"].items():
            price   = get_current_price(ticker)
            pnl_pos = (price - pos["avg_price"]) / pos["avg_price"] * 100 if price > 0 else 0
            sig     = compute_signal(ticker)
            score   = sig["total_score"] if sig else 0
            status  = "+" if pnl_pos >= 0 else "-"
            print(f"  {ticker:<6} {pos['shares']:>6} "
                  f"${pos['avg_price']:>7.2f} ${price:>7.2f} "
                  f"{pnl_pos:>+6.2f}% "
                  f"${pos['stop']:>7.2f} ${pos['target']:>7.2f} "
                  f"{score:>5}/100 [{status}]")
    else:
        print("  No open positions")

    print()
    print(f"  {'Ticker':<6} {'Score':>5} {'STR':>4} {'MOM':>4} {'LIQ':>4} {'REG':>4} {'SENT':>5} {'Price':>8} {'Regime':<10} {'Bull%':>6}")
    print(f"  {'-'*65}")

    results = []
    for ticker in set(UNIVERSE):
        r = compute_signal(ticker)
        if r:
            results.append(r)
    results.sort(key=lambda x: x["total_score"], reverse=True)

    for r in results[:10]:
        held = "held" if r["ticker"] in portfolio["positions"] else ""
        print(f"  {r['ticker']:<6} {r['total_score']:>5} "
              f"{r['score_structure']:>4} {r['score_momentum']:>4} "
              f"{r['score_liquidity']:>4} {r['score_regime']:>4} "
              f"{r.get('score_sentiment', 0):>+5} "
              f"${r['price']:>7.2f} {r['current_state']:<10} "
              f"{r['bull_prob']*100:>5.1f}% {held}")

    print(f"{'='*60}\n")


def quick_pnl():
    portfolio      = load_portfolio()
    value          = get_portfolio_value(portfolio)
    pnl            = value - STARTING_CASH
    pnl_pct        = pnl / STARTING_CASH * 100

    print(f"\nQUICK P&L — {datetime.now(ET).strftime('%H:%M:%S ET')}")
    print(f"   Portfolio: ${value:,.2f} ({pnl:+,.2f} / {pnl_pct:+.2f}%)\n")

    if not portfolio["positions"]:
        print("   No open positions\n")
        return

    total_open_pnl = 0
    for ticker, pos in portfolio["positions"].items():
        price          = get_current_price(ticker)
        open_pnl       = (price - pos["avg_price"]) * pos["shares"]
        open_pnl_pct   = (price - pos["avg_price"]) / pos["avg_price"] * 100
        total_open_pnl += open_pnl
        status         = "+" if open_pnl >= 0 else "-"
        print(f"   [{status}] {ticker}: ${open_pnl:+,.2f} ({open_pnl_pct:+.2f}%)"
              f" — bought @ ${pos['avg_price']:.2f}, now ${price:.2f}")

    print(f"\n   Open P&L:     ${total_open_pnl:+,.2f}")
    print(f"   Realized P&L: ${portfolio['stats']['total_pnl']:+,.2f}\n")


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "snapshot":
        live_snapshot()
        sys.exit(0)

    if len(sys.argv) > 1 and sys.argv[1] == "pnl":
        quick_pnl()
        sys.exit(0)

    print(f"\n{'='*55}")
    print(f"MARKOV TRADING BOT")
    print(f"  Layers:        EMA20/50/200 | RSI | Volume | Markov | Sentiment")
    print(f"  Starting cash: ${STARTING_CASH:,.2f}")
    print(f"  Min score:     {MIN_TOTAL_SCORE}/100")
    print(f"  Max positions: {MAX_POSITIONS}")
    print(f"  Position size: {MAX_POSITION_PCT*100:.0f}%")
    print(f"  Stop loss:     {STOP_LOSS_PCT*100:.1f}%")
    print(f"  Take profit:   {TAKE_PROFIT_PCT*100:.1f}%")
    print(f"  Entry window:  9:30 AM - 1:00 PM ET")
    print(f"  EOD close:     3:44 PM ET")
    print(f"  Portfolio:     {PORTFOLIO_FILE}")
    print(f"{'='*55}\n")

    full_scan()

    schedule.every(30).minutes.do(full_scan)
    schedule.every().day.at("15:44").do(eod_close)
    schedule.every().day.at("15:55").do(daily_summary)
    schedule.every(5).minutes.do(monitor_tick)

    print(f"\nScheduled. Press Ctrl+C to stop.\n")

    while True:
        schedule.run_pending()
        time.sleep(10)
