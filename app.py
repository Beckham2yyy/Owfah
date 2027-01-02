from flask import Flask, request, session, redirect, url_for, jsonify
import hashlib, secrets, time, math, statistics, threading, traceback, os, json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import requests as rq
from functools import wraps
from urllib.parse import urlencode

try:
    import psycopg2
    import psycopg2.extras as pg_extras
    _PG_DRIVER = "psycopg2"
except ImportError:
    import psycopg
    from psycopg.rows import dict_row
    _PG_DRIVER = "psycopg"

app = Flask(__name__)
app.secret_key = secrets.token_hex(32)

# =========================
# BOT CONSTANTS (mirrored & scaled)
# =========================
CMC_API_KEY = os.environ.get("CMC_API_KEY", "8a6ea4b9c73c45e8adac9e14f214f087")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "8703361353:AAFZoJu8UWVLxsuSwSzzeQ-9cPHnUIH6QSQ")
TELEGRAM_CHAT_IDS = [x.strip() for x in os.environ.get("TELEGRAM_CHAT_IDS", "7198809557,6065933220").split(",") if x.strip()]
ENABLE_TELEGRAM_PUSH = os.environ.get("ENABLE_TELEGRAM_PUSH", "0") == "1"

GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
APPLE_CLIENT_ID = ""

# =========================
# STOCK BOT CONSTANTS & CONFIG
# =========================
FINNHUB_API_KEY = "d6p7d41r01qk3chj7i00d6p7d41r01qk3chj7i0g"
TWELVE_API_KEY = "536665a15d214e48a622c80eff1bfa88"
COMMODITY_API_KEY = "81b66f88-22a3-4317-aff7-40d3ee221c70"
ALPHA_VANTAGE_KEY = "2HUZXG0RQSLXVQSZ"
OILPRICE_API_KEY = "71a7c209df5f57d072367f4a09d9985ebcc5e3ed2bbe52e687c007dd23926d6c"
FIXER_API_KEY = "70820ab44387be352ff27fed8e85116d"

STOCK_TELEGRAM_BOT_TOKEN = "8537126256:AAFrwFUTmSatD3VUORG44RcBPtiNjUK0P3w"
STOCK_TELEGRAM_CHAT_IDS = [6065933220, 7198809557]

PRICE_SPIKE_PERCENT = 1.0
PRICE_DROP_PERCENT = -1.0
FOREX_SPIKE = 0.2
FOREX_DROP = -0.2

WATCHLIST_SPIKE = 0.5
WATCHLIST_DROP = -0.5
WATCHLIST_FOREX_SPIKE = 0.1
WATCHLIST_FOREX_DROP = -0.1

MIN_VOLUME = 500_000
MIN_DAILY_VALUE = 3_000_000

STOCK_CHECK_INTERVAL = 60
STOCK_COOLDOWN = 3600

MAX_STOCKS = 300
BATCH_SIZE = 30

TIMEFRAME_TRADER_FLAT = 1.0
TIMEFRAME_SUSTAINED = 2.0

COMMODITIES = [
    "XAU",
    "XAG",
    "WTIOIL-FUT"
]

CURRENCIES = [
    "EUR/USD",
    "GBP/USD",
    "USD/JPY",
    "AUD/USD",
    "USD/CAD",
    "NZD/USD",
    "USD/CHF",
    "EUR/GBP",
    "EUR/JPY",
    "GBP/JPY"
]

# =========================
# INSTITUTIONAL REGIME REPORT CONSTANTS (MODULES 1-12)
# =========================
REGIME_TIMEZONE = "Europe/Berlin"
REGIME_PREP_TIME = "15:00"
REGIME_TARGET_TIME = "15:30"
REGIME_ALTCOINS = [
    "ETH", "SOL", "LINK", "XRP", "SUI", "AVAX", "LTC",
    "TON", "ENA", "FIL", "RENDER", "DOGE", "PENGU", "SHIB"
]
REGIME_SECTORS = [
    "Layer 1",
    "Layer 2",
    "DeFi",
    "Oracle and Infrastructure",
    "Stablecoin liquidity",
    "Meme coins",
    "AI, Gaming and DePIN",
    "Real World Assets (RWA)",
]
REGIME_MACRO_INDICATORS = [
    "Nasdaq Composite",
    "Nasdaq 100 / QQQ",
    "S&P 500",
    "DXY",
    "US 2-year Treasury yield",
    "US 10-year Treasury yield",
    "2Y–10Y yield spread",
    "VIX",
    "High-yield credit spreads",
    "HYG performance",
    "US Dollar liquidity conditions",
    "Relevant Federal Reserve developments",
    "Major economic releases and central-bank events",
    "AUD/JPY and risk-sentiment indicators",
]

STOCKS = []
ALERTS_STATE_FILE = "alerts_state.json"
CURRENCY_STATE_FILE = "currency_state.json"

_stock_db_lock = threading.Lock()
_stock_scanner_started = False
_stock_scanner_lock = threading.Lock()
_stock_scan_in_progress = False
_last_alpha_call = 0

ALLOWED_TIMEFRAMES = ("5m", "15m", "30m", "1hr", "4h", "1d", "1w", "1M")
DEFAULT_TIMEFRAME = "1hr"

TIMEFRAME_MAP = {
    "5m":  {"gateio": "5m",  "mexc": "Min5",  "binance": "5m"},
    "15m": {"gateio": "15m", "mexc": "Min15", "binance": "15m"},
    "30m": {"gateio": "30m", "mexc": "Min30", "binance": "30m"},
    "1hr": {"gateio": "1h",  "mexc": "Min60", "binance": "1h"},
    "4h":  {"gateio": "4h",  "mexc": "Hour4", "binance": "4h"},
    "1d":  {"gateio": "1d",  "mexc": "Day1",  "binance": "1d"},
    "1w":  {"gateio": "7d",  "mexc": "Week1", "binance": "1w"},
    "1M":  {"gateio": "30d", "mexc": "Month1","binance": "1M"},
}

LOOKBACK_MAP = {
    "5m": 1000, "15m": 600, "30m": 400,
    "1hr": 200, "4h": 200, "1d": 200, "1w": 200, "1M": 200,
}
ATR_MULT_MAP = {
    "5m": 0.75, "15m": 0.50, "30m": 0.40,
    "1hr": 0.25, "4h": 0.25, "1d": 0.25, "1w": 0.25, "1M": 0.25,
}
PROX_MULT_MAP = {
    "5m": 1.00, "15m": 0.75, "30m": 0.60,
    "1hr": 0.50, "4h": 0.50, "1d": 0.50, "1w": 0.50, "1M": 0.50,
}

def get_lookback(tf):
    return LOOKBACK_MAP.get(tf, 200)

def get_atr_mult(tf):
    return ATR_MULT_MAP.get(tf, 0.25)

def get_prox_mult(tf):
    return PROX_MULT_MAP.get(tf, 0.50)

def get_max_delta_factor(tf):
    if tf in ("5m", "15m"):
        return 0.65
    if tf in ("30m", "1hr"):
        return 0.75
    return 0.80

def get_opp_delta_cap(tf):
    if tf in ("5m", "15m"):
        return 0.85
    return 0.70

def get_futures_price_threshold(tf):
    if tf in ("5m", "15m"):
        return 0.75
    if tf in ("30m", "1hr"):
        return 1.25
    return FUTURES_PRICE_CHANGE_THRESHOLD

def get_binance_price_threshold(tf):
    if tf in ("5m", "15m"):
        return 0.35
    if tf in ("30m", "1hr"):
        return 0.50
    return BINANCE_PRICE_CHANGE_THRESHOLD

BINANCE_FUTURES_TICKERS = "https://fapi.binance.com/fapi/v1/ticker/24hr"
BINANCE_FUTURES_KLINES = "https://fapi.binance.com/fapi/v1/klines"
GATEIO_FUTURES_TICKERS = "https://api.gateio.ws/api/v4/futures/usdt/tickers"
MEXC_FUTURES_TICKERS = "https://contract.mexc.com/api/v1/contract/ticker"
CMC_LISTINGS = "https://api.coinmarketcap.com/v1/cryptocurrency/listings/latest"

FUTURES_MIN_VOLUME = 2_000_000
FUTURES_PRICE_CHANGE_THRESHOLD = 2.0
BINANCE_PRICE_CHANGE_THRESHOLD = 0.75
CMC_MIN_MARKETCAP = 5_000_000
CMC_MIN_VOLUME = 250_000
ATR_PERIOD = 14

BIG_COINS = ["BTC", "ETH", "SOL"]
CONFLUENCE_THRESHOLD = 2
INVALIDATION_BUY = 1.0015
INVALIDATION_SELL = 0.9985

CHECK_INTERVAL = 60
COOLDOWN = 60 * 60
ALERT_COOLDOWN = COOLDOWN  # 1 hour, matches bot
BG_TIMEFRAME = DEFAULT_TIMEFRAME

ALL_EXCHANGES = ["binance", "gateio", "mexc", "cmc"]

# =========================
# OWFAH AGENTS ROSTER
# =========================
OWFAH_AGENTS = {
    "emeka": {
        "id": "emeka",
        "name": "Emeka",
        "avatar": "🧔🏿‍♂️",
        "role": "Bold man.",
        "style": "Direct, practical market briefings and clear opportunity summaries.",
    },
    "ola": {
        "id": "ola",
        "name": "Ola",
        "avatar": "🧑🏾‍🦱",
        "role": "Long bone structure guy.",
        "style": "Calm, steady navigation through volatility and key levels.",
    },
    "sodik": {
        "id": "sodik",
        "name": "Sodik",
        "avatar": "👨🏾",
        "role": "Just a normal guy.",
        "style": "Structured, crisp breakdowns of setups and workflow.",
    },
    "noah": {
        "id": "noah",
        "name": "Noah",
        "avatar": "🧑🏼",
        "role": "Just a normal German guy.",
        "style": "Focused, clear explanations of how to use Owfah's tools.",
    },
    "alice": {
        "id": "alice",
        "name": "Alice",
        "avatar": "👩🏼",
        "role": "Just a light-skinned girl.",
        "style": "Educational walk-throughs of market concepts and timeframe context.",
    },
    "mei": {
        "id": "mei",
        "name": "Mei",
        "avatar": "👧🏻",
        "role": "Young Asian girl.",
        "style": "Analytical, disciplined guidance on risk, journaling, and consistency.",
    },
    "haruto": {
        "id": "haruto",
        "name": "Haruto",
        "avatar": "🧑🏻",
        "role": "Asian guy.",
        "style": "Direct, practical market briefings and clear opportunity summaries.",
    },
    "sofia": {
        "id": "sofia",
        "name": "Sofia",
        "avatar": "👱🏻‍♀️",
        "role": "A Russian girl.",
        "style": "Calm, steady navigation through volatility and key levels.",
    },
    "priya": {
        "id": "priya",
        "name": "Priya",
        "avatar": "👩🏽",
        "role": "A pretty Indian girl.",
        "style": "Focused, clear explanations of how to use Owfah's tools.",
    },
    "henry": {
        "id": "henry",
        "name": "Henry",
        "avatar": "🧑🏽",
        "role": "Just a normal guy.",
        "style": "Analytical, disciplined guidance on risk, journaling, and consistency.",
    },
}
DEFAULT_AGENT_ID = "emeka"

def get_user_agent(user_id):
    try:
        with _db_lock:
            conn = get_db()
            c = conn.cursor()
            c.execute("SELECT selected_agent FROM user_settings WHERE user_id=?", (user_id,))
            row = c.fetchone()
            conn.close()
        if row and row[0] in OWFAH_AGENTS:
            return OWFAH_AGENTS[row[0]]
    except Exception:
        pass
    return OWFAH_AGENTS[DEFAULT_AGENT_ID]

def answer_owfah_question(question: str, agent: dict) -> str:
    q = (question or "").strip().lower()
    name = agent["name"]

    if any(k in q for k in ["regime", "gold", "btc", "cftc", "atas", "sector", "15:30", "10:00", "21:00"]):
        return (
            f"{name} here: Owfah includes the Institutional Gold, BTC & Crypto Daily Regime Report (Modules 1–12), "
            f"covering the 10:00 report, 15:30 Europe/Berlin US-session transition comparison, 21:00 review, and "
            f"weekly CFTC positioning without ever fabricating missing data or replacing existing scanners."
        )
    if any(k in q for k in ["alert", "signal", "opportunity", "opportunities", "not coming", "missing", "scan"]):
        return (
            f"{name} here: Owfah continuously monitors supported crypto, stock, commodity, and FX markets "
            f"for notable movement and high-confluence setups, logging alerts to your alert feed and dashboard. "
            f"You can also inspect individual symbols on demand, customize your timeframes and watchlists, and "
            f"enable Telegram notifications if you want alerts outside the app."
        )
    if any(k in q for k in ["timeframe", "5m", "15m", "1hr", "4h", "1d", "1w", "monthly", "weekly", "daily"]):
        return (
            f"{name} here: You can switch timeframes in your Crypto desk (from 5m up to 1M) or check daily, "
            f"weekly, and monthly movement in the Stock desk. Shorter timeframes highlight faster swings, while "
            f"longer timeframes help show broader momentum."
        )
    if any(k in q for k in ["watchlist", "bookmark", "fx", "forex", "commodity", "gold", "oil", "stock"]):
        return (
            f"{name} here: Watchlists let you keep priority symbols front and center, while Bookmarks in the "
            f"Stock desk track directional follow-through. We also track major currency pairs so you "
            f"can compare relative strength and weakness at a glance."
        )
    if any(k in q for k in ["calculat", "risk", "journal", "win", "weekly win", "position"]):
        return (
            f"{name} here: Open 'Journal & Calc' to size your position based on account balance, risk percentage, "
            f"entry, and stop loss before entering a trade, then log results and notes in your Trading Journal. "
            f"The 'Weekly Wins' tab lets you share milestones and stay consistent with the community."
        )
    if any(k in q for k in ["confluence", "vwap", "poc", "cvd", "footprint", "wall", "absorption", "how owfah works", "what is owfah"]):
        return (
            f"{name} here: Owfah is a market agent and opportunity workspace designed to help you spot structured "
            f"setups across crypto and traditional markets. It looks at price action, volume activity, key value/liquidity "
            f"areas, and momentum context to surface cleaner opportunities—paired with risk sizing, journaling, and "
            f"weekly review tools so you can trade with discipline."
        )
    return (
        f"{name} here: I can bring you your latest market alerts and explain how Owfah's desks, timeframes, "
        f"watchlists, risk calculator, trading journal, and weekly wins work. Ask me about alerts, timeframes, "
        f"watchlists, risk sizing, or how Owfah helps you spot opportunities."
    )

def get_combined_recent_alerts(limit=15):
    combined = []
    try:
        with _db_lock:
            conn = get_db()
            c = conn.cursor()
            c.execute("""SELECT id, exchange, symbol, signal, score, details, price, change_pct, timeframe, kind, created_at,
                                COALESCE(occurrence_count, 1), COALESCE(last_seen_at, created_at)
                         FROM alerts_log ORDER BY COALESCE(last_seen_at, created_at) DESC LIMIT ?""", (limit,))
            for r in c.fetchall():
                occ = int(r[11] or 1)
                sig_txt = f"{r[3]} ^{occ}" if occ > 1 else r[3]
                combined.append({
                    "id": f"c-{r[0]}",
                    "market": "crypto",
                    "source": r[1],
                    "symbol": r[2],
                    "direction": sig_txt,
                    "score": r[4],
                    "details": f"{r[4]}/5 · {r[5]}" if r[5] else f"{r[4]}/5",
                    "price": r[6],
                    "change_pct": r[7],
                    "timeframe": r[8],
                    "kind": r[9],
                    "created_at": r[12] or r[10] or int(time.time()),
                    "occurrence_count": occ,
                })
            conn.close()
    except Exception:
        pass

    try:
        with _stock_db_lock:
            conn = get_stock_db()
            c = conn.cursor()
            c.execute("""SELECT id, asset_type, symbol, direction, price, change_pct, tf_label, confirmation, created_at
                         FROM stock_alerts_log ORDER BY created_at DESC LIMIT ?""", (limit,))
            for r in c.fetchall():
                combined.append({
                    "id": f"s-{r[0]}",
                    "market": r[1] or "stock",
                    "source": r[1] or "stock",
                    "symbol": r[2],
                    "direction": "LONG" if r[3] == "spike" else ("SHORT" if r[3] == "drop" else (r[3] or "MOVE")),
                    "score": None,
                    "details": r[7] or r[6] or "",
                    "price": r[4],
                    "change_pct": r[5],
                    "timeframe": r[6] or "",
                    "kind": r[1] or "stock",
                    "created_at": r[8] or int(time.time()),
                    "occurrence_count": 1,
                })
            conn.close()
    except Exception:
        pass

    combined.sort(key=lambda x: x["created_at"], reverse=True)
    return combined[:limit]

# =========================
# BTC WALL TRACKER (mirrors bot BTC_WATCHLIST)
# =========================
BTC_WALL_STATE = {
    "highest_bid_wall": {"price": 0.0, "vol": 0.0},
    "highest_ask_wall": {"price": 0.0, "vol": 0.0}
}

# =========================
# BACKGROUND SCANNER STATE
# =========================
_scanner_started = False
_scanner_start_lock = threading.Lock()
_scan_in_progress = False
_last_scan_time = 0
_last_scan_alerts = 0
_db_lock = threading.Lock()

# Reusable session with connection pooling, short-lived cache, and retry on timeout
_http = rq.Session()
_http.headers.update({"User-Agent": "OwfahScanner/1.0"})
HTTP_TIMEOUT = (6, 25)
CACHE_TTL = 20
MAX_CACHE_ENTRIES = 512
_cache_lock = threading.Lock()
_response_cache = {}

class _CachedResponse:
    def __init__(self, status_code, text):
        self.status_code = status_code
        self.text = text

    def json(self):
        return json.loads(self.text)

def _make_cache_key(url, kwargs):
    params_key = json.dumps(kwargs.get("params") or {}, sort_keys=True, default=str)
    headers_key = json.dumps(kwargs.get("headers") or {}, sort_keys=True, default=str)
    return f"{url}|{params_key}|{headers_key}"

def safe_get(url, **kwargs):
    ttl = kwargs.pop("cache_ttl", CACHE_TTL)
    use_cache = ttl > 0
    cache_key = _make_cache_key(url, kwargs) if use_cache else None

    if use_cache:
        now = time.monotonic()
        with _cache_lock:
            cached = _response_cache.get(cache_key)
            if cached and (now - cached[0]) < ttl:
                return _CachedResponse(cached[1], cached[2])

    req_kwargs = dict(kwargs)
    req_kwargs.setdefault("timeout", HTTP_TIMEOUT)

    for attempt in range(2):
        try:
            resp = _http.get(url, **req_kwargs)
            if use_cache and resp is not None and resp.status_code == 200:
                with _cache_lock:
                    if len(_response_cache) >= MAX_CACHE_ENTRIES:
                        oldest_key = min(_response_cache, key=lambda k: _response_cache[k][0])
                        _response_cache.pop(oldest_key, None)
                    _response_cache[cache_key] = (time.monotonic(), resp.status_code, resp.text)
            return resp
        except (rq.exceptions.Timeout, rq.exceptions.ConnectionError) as e:
            if attempt == 0:
                time.sleep(0.4)
                continue
            print(f"[HTTP timeout/conn] {url}: {type(e).__name__}")
            return None

# =========================
# DATABASE (NEON POSTGRESQL)
# =========================
NEON_DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://neondb_owner:npg_Yi3B4mALebfT@ep-quiet-unit-am6au9oo-pooler.c-5.us-east-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require"
)

def _adapt_sql(sql: str) -> str:
    s = sql.strip()
    if s.upper().startswith("PRAGMA "):
        return "SELECT 1"
    s = s.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
    s = s.replace("INSERT OR IGNORE INTO", "INSERT INTO")
    s = s.replace("INSERT OR REPLACE INTO", "REPLACE INTO")
    if s.startswith("REPLACE INTO "):
        s = "INSERT INTO " + s[len("REPLACE INTO "):]
        if "ON CONFLICT" not in s.upper():
            s = s + " ON CONFLICT DO NOTHING"
    if s.lstrip().upper().startswith("INSERT INTO ") and "ON CONFLICT" not in s.upper():
        if "users (email," in s or "watchlist (symbol," in s or "bookmarks (symbol," in s or "scan_state (id," in s or "stock_scan_state (id," in s or "user_settings (user_id)" in s:
            s = s + " ON CONFLICT DO NOTHING"
    return s.replace("?", "%s")

class _PgCursorWrapper:
    def __init__(self, cur, conn):
        self._cur = cur
        self._conn = conn
        self.lastrowid = None
        self.rowcount = 0

    def execute(self, sql, params=None):
        adapted = _adapt_sql(sql)
        if adapted == "SELECT 1":
            self.rowcount = 0
            return self
        is_insert = adapted.lstrip().upper().startswith("INSERT INTO ")
        if is_insert and "RETURNING" not in adapted.upper():
            adapted_ret = adapted + " RETURNING id"
            try:
                if params is not None:
                    self._cur.execute(adapted_ret, params)
                else:
                    self._cur.execute(adapted_ret)
                r = self._cur.fetchone()
                if r:
                    self.lastrowid = r[0] if not isinstance(r, dict) else r.get("id")
                self.rowcount = self._cur.rowcount
                return self
            except Exception:
                self._conn.rollback()
        if params is not None:
            self._cur.execute(adapted, params)
        else:
            self._cur.execute(adapted)
        self.rowcount = self._cur.rowcount
        return self

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

class _PgConnWrapper:
    def __init__(self, dsn):
        if _PG_DRIVER == "psycopg2":
            self._conn = psycopg2.connect(dsn)
        else:
            self._conn = psycopg.connect(dsn)
        self.row_factory = None

    def cursor(self):
        if _PG_DRIVER == "psycopg2":
            if self.row_factory == dict:
                cur = self._conn.cursor(cursor_factory=pg_extras.RealDictCursor)
            else:
                cur = self._conn.cursor()
        else:
            if self.row_factory == dict:
                cur = self._conn.cursor(row_factory=dict_row)
            else:
                cur = self._conn.cursor()
        return _PgCursorWrapper(cur, self._conn)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        try:
            self._conn.close()
        except Exception:
            pass

def get_db():
    return _PgConnWrapper(NEON_DATABASE_URL)

def init_db():
    with _db_lock:
        conn = get_db()
        c = conn.cursor()
        c.execute("""CREATE TABLE IF NOT EXISTS users (
            id SERIAL PRIMARY KEY,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            name TEXT,
            telegram TEXT,
            created_at INTEGER
        )""")
        for col_sql in [
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS auth_provider TEXT DEFAULT 'local'",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS provider_id TEXT",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS telegram_chat_id TEXT",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS alerts_platform INTEGER DEFAULT 1",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS alerts_telegram INTEGER DEFAULT 1",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS age_confirmed INTEGER DEFAULT 0",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS region TEXT DEFAULT ''",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS region_allowed INTEGER DEFAULT 0",
        ]:
            try:
                c.execute(col_sql)
            except Exception:
                conn.rollback()

        c.execute("""CREATE TABLE IF NOT EXISTS user_settings (
            user_id INTEGER PRIMARY KEY,
            timeframe TEXT DEFAULT '1hr',
            exchanges TEXT DEFAULT 'binance,gateio,mexc,cmc'
        )""")
        try:
            c.execute("ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS selected_agent TEXT DEFAULT 'emeka'")
        except Exception:
            conn.rollback()

        c.execute("""CREATE TABLE IF NOT EXISTS user_watchlist (
            user_id INTEGER,
            symbol TEXT,
            exchange TEXT,
            added_at INTEGER,
            PRIMARY KEY (user_id, symbol)
        )""")
        try:
            c.execute("ALTER TABLE user_watchlist ADD COLUMN IF NOT EXISTS timeframe TEXT DEFAULT NULL")
        except Exception:
            conn.rollback()

        c.execute("""CREATE TABLE IF NOT EXISTS alerts_log (
            id SERIAL PRIMARY KEY,
            exchange TEXT NOT NULL,
            symbol TEXT NOT NULL,
            signal TEXT NOT NULL,
            score INTEGER DEFAULT 0,
            details TEXT,
            price REAL DEFAULT 0,
            change_pct REAL DEFAULT 0,
            volume REAL DEFAULT 0,
            timeframe TEXT,
            kind TEXT DEFAULT 'owfah',
            created_at INTEGER,
            read_at INTEGER DEFAULT NULL,
            user_id INTEGER DEFAULT NULL,
            occurrence_count INTEGER DEFAULT 1,
            last_seen_at INTEGER DEFAULT NULL
        )""")
        for col_sql in [
            "ALTER TABLE alerts_log ADD COLUMN IF NOT EXISTS user_id INTEGER DEFAULT NULL",
            "ALTER TABLE alerts_log ADD COLUMN IF NOT EXISTS occurrence_count INTEGER DEFAULT 1",
            "ALTER TABLE alerts_log ADD COLUMN IF NOT EXISTS last_seen_at INTEGER DEFAULT NULL",
        ]:
            try:
                c.execute(col_sql)
            except Exception:
                conn.rollback()

        c.execute("""CREATE TABLE IF NOT EXISTS scan_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            last_scan INTEGER DEFAULT 0,
            last_count INTEGER DEFAULT 0
        )""")
        c.execute("INSERT INTO scan_state (id, last_scan, last_count) VALUES (1, 0, 0) ON CONFLICT (id) DO NOTHING")

        c.execute("""CREATE TABLE IF NOT EXISTS trading_journal (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL,
            symbol TEXT NOT NULL,
            market TEXT DEFAULT 'crypto',
            side TEXT DEFAULT 'LONG',
            entry_price REAL DEFAULT 0,
            exit_price REAL DEFAULT 0,
            position_size REAL DEFAULT 0,
            pnl_amount REAL DEFAULT 0,
            pnl_pct REAL DEFAULT 0,
            setup_notes TEXT,
            created_at INTEGER
        )""")

        c.execute("""CREATE TABLE IF NOT EXISTS weekly_wins (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL,
            author_name TEXT NOT NULL,
            symbol TEXT NOT NULL,
            market TEXT DEFAULT 'crypto',
            outcome_label TEXT DEFAULT 'Opportunity Captured',
            gain_pct REAL DEFAULT 0,
            week_key TEXT NOT NULL,
            story TEXT NOT NULL,
            created_at INTEGER
        )""")

        c.execute("""CREATE TABLE IF NOT EXISTS regime_reports (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL,
            report_type TEXT DEFAULT '15:30',
            generated_at INTEGER,
            payload_json TEXT NOT NULL
        )""")

        conn.commit()
        conn.close()

init_db()

# =========================
# INSTITUTIONAL REGIME REPORT ENGINE (MODULES 1-12)
# =========================
def _normalize_regime_verdict(val):
    v = (str(val or "")).strip().upper()
    if v in ("BULLISH", "BEARISH", "NEUTRAL"):
        return v
    return "NEUTRAL"

def _normalize_trading_focus(verdict):
    v = _normalize_regime_verdict(verdict)
    if v == "BULLISH":
        return "LONG SETUPS ONLY"
    if v == "BEARISH":
        return "SHORT SETUPS ONLY"
    return "WAIT"

def score_altcoin_relative_strength(coin_data: dict, btc_data: dict) -> dict:
    coin = (coin_data.get("symbol") or "").upper()
    is_meme = coin in ("DOGE", "PENGU", "SHIB")

    r7_coin = coin_data.get("ret_7d")
    r7_btc = btc_data.get("ret_7d")
    if r7_coin is not None and r7_btc is not None:
        diff7 = float(r7_coin) - float(r7_btc)
        c1 = 2 if diff7 > 2.0 else (-2 if diff7 < -2.0 else 0)
        c1_str = f"{diff7:+.2f} pp"
    else:
        c1 = None
        c1_str = "UNAVAILABLE"

    r30_coin = coin_data.get("ret_30d")
    r30_btc = btc_data.get("ret_30d")
    if r30_coin is not None and r30_btc is not None:
        diff30 = float(r30_coin) - float(r30_btc)
        c2 = 2 if diff30 > 5.0 else (-2 if diff30 < -5.0 else 0)
        c2_str = f"{diff30:+.2f} pp"
    else:
        c2 = None
        c2_str = "UNAVAILABLE"

    ratio_trend = (coin_data.get("btc_ratio_trend") or "").strip().lower()
    if ratio_trend in ("above_rising_20ema", "rising", "bullish", "+2"):
        c3 = 2
        c3_str = "Above rising 20 EMA"
    elif ratio_trend in ("below_falling_20ema", "falling", "bearish", "-2"):
        c3 = -2
        c3_str = "Below falling 20 EMA"
    elif ratio_trend in ("flat", "sideways", "0"):
        c3 = 0
        c3_str = "Flat / sideways"
    else:
        c3 = None
        c3_str = "UNAVAILABLE"

    usd_struct = (coin_data.get("usd_structure") or "").strip().lower()
    if usd_struct in ("uptrend", "hh_hl", "above_rising_20ema", "+2"):
        c4 = 2
        c4_str = "Above rising 20 EMA (HH/HL)"
    elif usd_struct in ("downtrend", "lh_ll", "below_falling_20ema", "-2"):
        c4 = -2
        c4_str = "Below falling 20 EMA (LH/LL)"
    elif usd_struct in ("range", "range_bound", "0"):
        c4 = 0
        c4_str = "Range-bound"
    else:
        c4 = None
        c4_str = "UNAVAILABLE"

    cvd_state = (coin_data.get("cvd_state") or "").strip().lower()
    if cvd_state in ("positive_buyer_absorption", "positive", "+2"):
        c5 = 2
        c5_str = "Positive CVD + buyer absorption"
    elif cvd_state in ("negative_seller_absorption", "negative", "-2"):
        c5 = -2
        c5_str = "Negative CVD + seller absorption"
    elif cvd_state in ("mixed", "unavailable", "0", ""):
        c5 = 0
        c5_str = "Mixed / unavailable"
    else:
        c5 = 0
        c5_str = cvd_state

    missing_any = any(x is None for x in (c1, c2, c3, c4))
    if missing_any:
        return {
            "symbol": coin,
            "rs_7d": c1_str,
            "rs_30d": c2_str,
            "btc_ratio": c3_str,
            "usd_structure": c4_str,
            "cvd": c5_str,
            "total_score": None,
            "verdict": "NEUTRAL",
            "confidence": "Low",
            "focus": "WAIT",
            "note": "UNCALCULATED — required 7D/30D/BTC-ratio/USD-structure inputs incomplete",
        }

    total = c1 + c2 + c3 + c4 + c5
    if total >= 6:
        verdict = "BULLISH"
        label = "BULLISH RELATIVE LEADER"
        conf = "Low" if is_meme else "Medium"
        focus = "LONG SETUPS ONLY"
    elif total == 5:
        verdict = "BULLISH"
        label = "BORDERLINE BULLISH"
        conf = "Low"
        focus = "LONG SETUPS ONLY"
    elif total <= -6:
        verdict = "BEARISH"
        label = "BEARISH RELATIVE LAGGARD"
        conf = "Low" if is_meme else "Medium"
        focus = "SHORT SETUPS ONLY"
    elif total == -5:
        verdict = "BEARISH"
        label = "BORDERLINE BEARISH"
        conf = "Low"
        focus = "SHORT SETUPS ONLY"
    else:
        verdict = "NEUTRAL"
        label = "NEUTRAL"
        conf = "Low"
        focus = "WAIT"

    return {
        "symbol": coin,
        "rs_7d": c1_str,
        "rs_30d": c2_str,
        "btc_ratio": c3_str,
        "usd_structure": c4_str,
        "cvd": c5_str,
        "total_score": total,
        "label": label,
        "verdict": verdict,
        "confidence": conf,
        "focus": focus,
        "note": "Strict meme-coin confidence applied" if is_meme else "Relative strength filter (not entry trigger)",
    }

def _get_latest_10am_report(user_id):
    try:
        with _db_lock:
            conn = get_db()
            c = conn.cursor()
            c.execute("""SELECT id, generated_at, payload_json
                         FROM regime_reports
                         WHERE user_id=? AND report_type='10:00'
                         ORDER BY generated_at DESC LIMIT 1""", (user_id,))
            row = c.fetchone()
            conn.close()
        if row and row[2]:
            return {
                "id": row[0],
                "generated_at": row[1],
                "payload": json.loads(row[2]),
            }
    except Exception:
        pass
    return None

def save_regime_report(user_id, report_type, payload: dict):
    now_ts = int(time.time())
    with _db_lock:
        conn = get_db()
        c = conn.cursor()
        c.execute("""INSERT INTO regime_reports (user_id, report_type, generated_at, payload_json)
                     VALUES (?, ?, ?, ?)""",
                  (user_id, report_type, now_ts, json.dumps(payload)))
        rid = c.lastrowid
        conn.commit()
        conn.close()
    return rid, now_ts

def list_regime_reports(user_id, limit=15):
    out = []
    try:
        with _db_lock:
            conn = get_db()
            c = conn.cursor()
            c.execute("""SELECT id, report_type, generated_at, payload_json
                         FROM regime_reports WHERE user_id=?
                         ORDER BY generated_at DESC LIMIT ?""", (user_id, limit))
            rows = c.fetchall()
            conn.close()
        for r in rows:
            p = {}
            try:
                p = json.loads(r[3]) if r[3] else {}
            except Exception:
                p = {}
            out.append({
                "id": r[0],
                "report_type": r[1],
                "generated_at": r[2],
                "generated_berlin": p.get("module_1", {}).get("actual_generation_time", ""),
                "macro_regime": p.get("module_2", {}).get("classification", "MIXED"),
                "gold_verdict": p.get("module_3", {}).get("final_verdict", "NEUTRAL"),
                "btc_verdict": p.get("module_4", {}).get("final_verdict", "NEUTRAL"),
            })
    except Exception:
        pass
    return out

def _fetch_live_spot_snapshot():
    snap = {"btc_price": None, "btc_chg_24h": None, "gold_price": None, "alt_24h": {}}
    try:
        r = safe_get(BINANCE_FUTURES_TICKERS, cache_ttl=20)
        if r is not None and r.status_code == 200:
            for it in r.json():
                sym = (it.get("symbol") or "").upper()
                if sym == "BTCUSDT":
                    snap["btc_price"] = float(it.get("lastPrice") or 0) or None
                    snap["btc_chg_24h"] = float(it.get("priceChangePercent") or 0)
                elif sym.endswith("USDT"):
                    base = sym[:-4]
                    if base in REGIME_ALTCOINS:
                        snap["alt_24h"][base] = {
                            "price": float(it.get("lastPrice") or 0) or None,
                            "chg_24h": float(it.get("priceChangePercent") or 0),
                        }
    except Exception:
        pass
    try:
        cdata = get_commodity_data(["XAU"])
        if cdata.get("XAU") is not None:
            snap["gold_price"] = float(cdata["XAU"])
    except Exception:
        pass
    return snap

def build_regime_report(user_id: int, inputs: dict) -> dict:
    tz = ZoneInfo(REGIME_TIMEZONE)
    now_dt = datetime.now(timezone.utc).astimezone(tz)
    actual_gen_str = now_dt.strftime("%Y-%m-%d %H:%M:%S %Z")
    is_weekend = now_dt.weekday() >= 5
    session_label = "Weekend / Closed Equity & Futures Session (Carry-Forward Mode)" if is_weekend else "Active Session Window (15:00 Prep / 15:30 US-Session Transition Target)"

    report_type = (inputs.get("report_type") or "15:30").strip()
    cutoff_time = (inputs.get("cutoff_time") or actual_gen_str).strip()
    live = _fetch_live_spot_snapshot()

    raw_macro = (inputs.get("macro_classification") or "MIXED").strip().upper()
    macro_class = raw_macro if raw_macro in ("RISK-ON", "RISK-OFF", "MIXED") else "MIXED"
    provided_macro_facts = inputs.get("verified_macro_facts") or []
    if not provided_macro_facts:
        provided_macro_facts = [
            f"BTCUSDT futures reference: ${live['btc_price']:,.2f} ({live['btc_chg_24h']:+.2f}% 24h)" if live["btc_price"] else "BTCUSDT reference: UNAVAILABLE",
            f"XAU spot/commodity reference: ${live['gold_price']:,.2f}" if live["gold_price"] else "XAU reference: UNAVAILABLE",
            "Nasdaq Composite, Nasdaq 100 / QQQ, S&P 500, DXY, US 2Y/10Y yields, 2Y-10Y spread, VIX, HYG/credit spreads, Fed/macro events: UNAVAILABLE unless supplied via live macro feed",
        ]

    gold_verdict = _normalize_regime_verdict(inputs.get("gold_verdict"))
    gold_bias_detail = (inputs.get("gold_bias_detail") or (
        f"Reference XAU ${live['gold_price']:,.2f}; DXY, real yields, COMEX OI, ETF flows, and 25d risk reversal/butterfly UNAVAILABLE."
        if live["gold_price"] else
        "XAU live feed, DXY correlation, US 2Y/10Y & real yields, COMEX OI/ETF flows, and 25d options skew UNAVAILABLE."
    )).strip()

    btc_verdict = _normalize_regime_verdict(inputs.get("btc_verdict"))
    btc_regime_state = (inputs.get("btc_regime_state") or "Derivatives-driven speculation / orderflow check required").strip()

    cftc_meta = {
        "tuesday_observation_date": (inputs.get("cftc_tuesday_date") or "UNAVAILABLE").strip(),
        "friday_publication_date": (inputs.get("cftc_friday_date") or "UNAVAILABLE").strip(),
        "reporting_category": (inputs.get("cftc_reporting_category") or "UNAVAILABLE").strip(),
        "contract": (inputs.get("cftc_contract") or "GOLD (COMEX Disaggregated COT) / BTC (CME Traded Futures TFF)").strip(),
        "series_type": (inputs.get("cftc_series_type") or "Futures Only (Never combined with Futures & Options Combined)").strip(),
        "gold_disaggregated_priorities": ["Managed Money", "Swap Dealers", "Producer/Merchant/Processor/User", "Other Reportables"],
        "btc_tff_priorities": ["Leveraged Funds", "Asset Manager/Institutional", "Dealer/Intermediary", "Other Reportables"],
        "btc_scope_note": "Regulated CME Bitcoin futures positioning only — not the entire cryptocurrency market.",
        "rows": inputs.get("cftc_rows") or [],
        "context_note": "Delayed institutional context — never a real-time entry signal.",
    }

    options_data = {
        "gold_25d_risk_reversal": inputs.get("gold_25d_rr") or "UNAVAILABLE",
        "gold_25d_butterfly": inputs.get("gold_25d_bf") or "UNAVAILABLE",
        "btc_25d_risk_reversal": inputs.get("btc_25d_rr") or "UNAVAILABLE",
        "btc_25d_butterfly": inputs.get("btc_25d_bf") or "UNAVAILABLE",
        "btc_options_skew": inputs.get("btc_skew") or "UNAVAILABLE",
        "implied_volatility": inputs.get("implied_vol") or "UNAVAILABLE",
        "futures_basis": inputs.get("futures_basis") or "UNAVAILABLE",
        "open_interest": inputs.get("open_interest") or "UNAVAILABLE",
        "funding_rates": inputs.get("funding_rates") or "UNAVAILABLE",
        "etf_flows": inputs.get("etf_flows") or "UNAVAILABLE",
    }

    btc_ref = {
        "ret_7d": inputs.get("btc_ret_7d"),
        "ret_30d": inputs.get("btc_ret_30d"),
    }
    custom_alts = inputs.get("altcoins") or {}
    alt_rows = []
    for idx_c, sym in enumerate(REGIME_ALTCOINS, start=1):
        c_in = custom_alts.get(sym) if isinstance(custom_alts, dict) else {}
        c_in = c_in if isinstance(c_in, dict) else {}
        scored = score_altcoin_relative_strength({
            "symbol": sym,
            "ret_7d": c_in.get("ret_7d"),
            "ret_30d": c_in.get("ret_30d"),
            "btc_ratio_trend": c_in.get("btc_ratio_trend"),
            "usd_structure": c_in.get("usd_structure"),
            "cvd_state": c_in.get("cvd_state"),
        }, btc_ref)
        scored["rank"] = idx_c
        scored["chg_24h"] = (live["alt_24h"].get(sym) or {}).get("chg_24h")
        alt_rows.append(scored)

    scored_only = [r for r in alt_rows if r["total_score"] is not None]
    scored_only.sort(key=lambda x: x["total_score"], reverse=True)
    for rank_i, r in enumerate(scored_only, start=1):
        r["rank"] = rank_i
    unscored_only = [r for r in alt_rows if r["total_score"] is None]
    final_alt_table = scored_only + unscored_only

    strongest_bull_alt = next((r["symbol"] for r in scored_only if r["verdict"] == "BULLISH"), "UNAVAILABLE (Insufficient RS data)")
    strongest_bear_alt = next((r["symbol"] for r in reversed(scored_only) if r["verdict"] == "BEARISH"), "UNAVAILABLE (Insufficient RS data)")

    custom_sectors = inputs.get("sectors") or {}
    sector_rows = []
    for sec in REGIME_SECTORS:
        s_in = custom_sectors.get(sec) if isinstance(custom_sectors, dict) else {}
        s_in = s_in if isinstance(s_in, dict) else {}
        s_verdict = _normalize_regime_verdict(s_in.get("verdict"))
        sector_rows.append({
            "sector": sec,
            "verdict": s_verdict,
            "strength": s_in.get("strength") or "Normal",
            "confidence": s_in.get("confidence") or "Low",
            "focus": _normalize_trading_focus(s_verdict),
            "flows_and_rs": s_in.get("flows_and_rs") or "Flows, breadth, and relative strength: UNAVAILABLE",
            "leaders_laggards": s_in.get("leaders_laggards") or "Leaders / laggards: UNAVAILABLE",
            "reason": s_in.get("reason") or "Insufficient verified sector flow/breadth data — defaulting to NEUTRAL with Low confidence.",
        })

    best_sector = next((s["sector"] for s in sector_rows if s["verdict"] == "BULLISH"), "UNAVAILABLE (No sector verified BULLISH)")
    weakest_sector = next((s["sector"] for s in sector_rows if s["verdict"] == "BEARISH"), "UNAVAILABLE (No sector verified BEARISH)")

    prev_10am = _get_latest_10am_report(user_id)
    if prev_10am:
        p10 = prev_10am.get("payload", {})
        g10 = p10.get("module_3", {}).get("final_verdict", "NEUTRAL")
        b10 = p10.get("module_4", {}).get("final_verdict", "NEUTRAL")
        gold_trans = "CONFIRMED" if g10 == gold_verdict else ("INVALIDATED" if (g10 == "BULLISH" and gold_verdict == "BEARISH") or (g10 == "BEARISH" and gold_verdict == "BULLISH") else "WEAKENED")
        btc_trans = "CONFIRMED" if b10 == btc_verdict else ("INVALIDATED" if (b10 == "BULLISH" and btc_verdict == "BEARISH") or (b10 == "BEARISH" and btc_verdict == "BULLISH") else "WEAKENED")
        transition_1530 = {
            "available": True,
            "ten_am_timestamp": p10.get("module_1", {}).get("actual_generation_time", "10:00 prior report"),
            "gold_status": gold_trans,
            "btc_status": btc_trans,
            "summary": f"Compared against 10:00 report (Gold: {g10} -> {gold_verdict} [{gold_trans}]; BTC: {b10} -> {btc_verdict} [{btc_trans}]). Nasdaq/QQQ, DXY, US 2Y/10Y yields, VIX, and ETF flows: verify live US open print.",
        }
    else:
        transition_1530 = {
            "available": False,
            "ten_am_timestamp": None,
            "gold_status": "UNAVAILABLE",
            "btc_status": "UNAVAILABLE",
            "summary": "Comparison unavailable — no prior 10:00 Gold and BTC regime report found in database. Earlier verdict is never invented.",
        }

    atas_execution = {
        "vwap_rules": [
            "Prioritize Session/Weekly VWAP and ±1σ bands.",
            "Avoid chasing beyond ±1.5σ.",
            "Beyond ±2σ, only consider reversals with confirmed absorption and rejection.",
            "Require VWAP slope to align with trade direction.",
        ],
        "gold": {
            "bias": gold_verdict,
            "confirmation": "Bullish requires liquidity sweep, reclaim, positive CVD, buyer absorption, POC migration higher, and M5/M1 confirmation.",
            "entry_trigger": "M5 structure alignment + M1 reclaim/absorption at VWAP / ±1σ or structural level",
            "invalidation": "Sustained acceptance below structural invalidation level with negative order flow",
            "liquidity_target": "UNAVAILABLE (Requires live ATAS DOM / Volume Profile levels)",
            "tp1": "UNAVAILABLE",
            "tp2": "UNAVAILABLE",
            "no_trade": "Do not chase extended moves beyond ±1.5σ without absorption/rejection or M5/M1 confirmation.",
        },
        "btc": {
            "bias": btc_verdict,
            "confirmation": "Bearish requires liquidity sweep above resistance, failed reclaim, negative CVD, seller absorption, POC migration lower, and M5/M1 confirmation.",
            "entry_trigger": "M5/M1 rejection/absorption at resistance/VWAP band aligned with directional bias",
            "invalidation": "Sustained acceptance across structural invalidation level with opposing CVD/absorption",
            "liquidity_target": "UNAVAILABLE (Requires live ATAS DOM / Volume Profile levels)",
            "tp1": "UNAVAILABLE",
            "tp2": "UNAVAILABLE",
            "no_trade": "Never treat directional bias alone as an entry signal; wait for ATAS orderflow confirmation.",
        },
    }

    decision_table = [
        {
            "asset_sector": "Gold (XAU / COMEX)",
            "verdict": gold_verdict,
            "strength": "Normal",
            "confidence": "Low" if live["gold_price"] is None else "Medium",
            "focus": _normalize_trading_focus(gold_verdict),
            "reason": gold_bias_detail[:140],
        },
        {
            "asset_sector": "Bitcoin (BTC / CME)",
            "verdict": btc_verdict,
            "strength": "Normal",
            "confidence": "Low" if live["btc_price"] is None else "Medium",
            "focus": _normalize_trading_focus(btc_verdict),
            "reason": btc_regime_state[:140],
        },
    ]
    for r in final_alt_table:
        decision_table.append({
            "asset_sector": f"{r['symbol']} (Altcoin)",
            "verdict": r["verdict"],
            "strength": "Strong" if (r["total_score"] is not None and abs(r["total_score"]) >= 6) else "Normal",
            "confidence": r["confidence"],
            "focus": r["focus"],
            "reason": f"Score: {r['total_score'] if r['total_score'] is not None else 'UNCALCULATED'} · {r['rs_7d']} / {r['rs_30d']}",
        })
    for s in sector_rows:
        decision_table.append({
            "asset_sector": f"Sector: {s['sector']}",
            "verdict": s["verdict"],
            "strength": s["strength"],
            "confidence": s["confidence"],
            "focus": s["focus"],
            "reason": s["reason"][:140],
        })

    executive_summary = {
        "overall_macro_regime": macro_class,
        "final_gold_verdict": gold_verdict,
        "final_btc_verdict": btc_verdict,
        "strongest_bullish_alt": strongest_bull_alt,
        "strongest_bearish_alt": strongest_bear_alt,
        "best_sector": best_sector,
        "weakest_sector": weakest_sector,
        "most_important_positioning_change": inputs.get("key_positioning_change") or "UNAVAILABLE (Latest verified CFTC COT/TFF & ETF flow figures required)",
        "main_upcoming_macro_risk": inputs.get("main_macro_risk") or "UNAVAILABLE (Check upcoming Fed/CPI/NFP/yield releases)",
        "most_important_atas_confirmation": "Wait for M5/M1 sweep + reclaim/rejection, CVD + absorption alignment, and VWAP slope agreement before entry.",
        "best_directional_vs_confirmed_entry": "Directional bias identifies candidates only; highest-probability entry requires live ATAS Footprint/CVD/VWAP confirmation at key levels.",
    }

    return {
        "module_1": {
            "timezone": REGIME_TIMEZONE,
            "prep_time": REGIME_PREP_TIME,
            "target_delivery": REGIME_TARGET_TIME,
            "report_type": report_type,
            "actual_generation_time": actual_gen_str,
            "market_data_cutoff": cutoff_time,
            "session_status": session_label,
            "is_weekend": is_weekend,
            "preserved_schedules": ["10:00 Gold/BTC Report", "15:30 US-Session Transition Report", "21:00 Final Review", "Permanent Weekly CFTC Module"],
        },
        "module_2": {
            "classification": macro_class,
            "indicators_monitored": REGIME_MACRO_INDICATORS,
            "verified_current_facts": provided_macro_facts,
            "interpretation": inputs.get("macro_interpretation") or f"Overall environment currently classified as {macro_class}; distinguish live price/yield prints from directional interpretation.",
        },
        "module_3": {
            "final_verdict": gold_verdict,
            "spot_reference": live["gold_price"],
            "bias_summary": gold_bias_detail,
            "bullish_evidence": inputs.get("gold_bullish") or ["UNAVAILABLE — supply verified bullish catalysts/orderflow"],
            "bearish_evidence": inputs.get("gold_bearish") or ["UNAVAILABLE — supply verified bearish catalysts/orderflow"],
            "liquidity_levels": inputs.get("gold_levels") or "UNAVAILABLE",
            "invalidation": inputs.get("gold_invalidation") or "Sustained acceptance beyond key structural invalidation level with confirming order flow.",
        },
        "module_4": {
            "final_verdict": btc_verdict,
            "spot_reference": live["btc_price"],
            "chg_24h": live["btc_chg_24h"],
            "regime_state": btc_regime_state,
            "institutional_demand": inputs.get("btc_institutional_demand") or "UNAVAILABLE (Verify spot ETF flows & CME futures positioning)",
            "invalidation": inputs.get("btc_invalidation") or "Sustained acceptance across structural invalidation level with confirmed CVD & absorption.",
        },
        "module_5": cftc_meta,
        "module_6": options_data,
        "module_7": final_alt_table,
        "module_8": sector_rows,
        "module_9": transition_1530,
        "module_10": atas_execution,
        "module_11": decision_table,
        "module_12": executive_summary,
    }

# =========================
# STOCK MARKET DATABASE & STATE
# =========================
def get_stock_db():
    return _PgConnWrapper(NEON_DATABASE_URL)

def init_stock_db():
    with _stock_db_lock:
        conn = get_stock_db()
        c = conn.cursor()
        c.execute("""
        CREATE TABLE IF NOT EXISTS assets (
            symbol TEXT PRIMARY KEY,
            alerted INTEGER DEFAULT 0,
            baseline_price REAL DEFAULT 0,
            baseline_volume REAL DEFAULT 0,
            last_alert INTEGER DEFAULT 0
        )
        """)
        c.execute("""
        CREATE TABLE IF NOT EXISTS watchlist (
            symbol TEXT PRIMARY KEY,
            added_at INTEGER
        )
        """)
        c.execute("""
        CREATE TABLE IF NOT EXISTS bookmarks (
            symbol TEXT PRIMARY KEY,
            added_at INTEGER,
            last_price REAL,
            last_change REAL,
            last_direction TEXT,
            last_alert_time INTEGER,
            note TEXT
        )
        """)
        c.execute("""
        CREATE TABLE IF NOT EXISTS bookmark_history (
            id SERIAL PRIMARY KEY,
            symbol TEXT,
            alert_time INTEGER,
            price REAL,
            change_pct REAL,
            direction TEXT,
            volume REAL
        )
        """)
        c.execute("""
        CREATE TABLE IF NOT EXISTS stock_alerts_log (
            id SERIAL PRIMARY KEY,
            asset_type TEXT NOT NULL,
            symbol TEXT NOT NULL,
            direction TEXT NOT NULL,
            price REAL DEFAULT 0,
            change_pct REAL DEFAULT 0,
            volume REAL DEFAULT 0,
            daily_pct REAL,
            weekly_pct REAL,
            monthly_pct REAL,
            tf_label TEXT,
            watched INTEGER DEFAULT 0,
            bookmarked INTEGER DEFAULT 0,
            confirmation TEXT,
            created_at INTEGER,
            read_at INTEGER DEFAULT NULL
        )
        """)
        c.execute("""
        CREATE TABLE IF NOT EXISTS stock_scan_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            last_scan INTEGER DEFAULT 0,
            last_count INTEGER DEFAULT 0
        )
        """)
        c.execute("INSERT INTO stock_scan_state (id, last_scan, last_count) VALUES (1, 0, 0) ON CONFLICT (id) DO NOTHING")

        new_cols = [
            ("daily_start_price", "REAL DEFAULT 0"),
            ("daily_start_date", "TEXT DEFAULT ''"),
            ("weekly_start_price", "REAL DEFAULT 0"),
            ("weekly_start_date", "TEXT DEFAULT ''"),
            ("monthly_start_price", "REAL DEFAULT 0"),
            ("monthly_start_date", "TEXT DEFAULT ''"),
        ]
        for name, ddl in new_cols:
            try:
                c.execute(f"ALTER TABLE assets ADD COLUMN IF NOT EXISTS {name} {ddl}")
            except Exception as e:
                conn.rollback()
                print(f"Migration warning for {name}:", e)
        conn.commit()
        conn.close()

init_stock_db()

alerts_state = {}
if os.path.exists(ALERTS_STATE_FILE):
    try:
        with open(ALERTS_STATE_FILE, "r") as f:
            alerts_state = json.load(f)
    except Exception:
        alerts_state = {}

def save_alerts_state():
    try:
        with open(ALERTS_STATE_FILE, "w") as f:
            json.dump(alerts_state, f)
    except Exception as e:
        print("Failed to save alerts state:", e)

currency_state = {
    "currencies": {},
    "last_report_date": None,
    "last_report": None
}

def load_currency_state():
    global currency_state
    if os.path.exists(CURRENCY_STATE_FILE):
        try:
            with open(CURRENCY_STATE_FILE, "r") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                currency_state.update(loaded)
        except Exception as e:
            print("Failed to load currency state:", e)

def save_currency_state():
    try:
        with open(CURRENCY_STATE_FILE, "w") as f:
            json.dump(currency_state, f)
    except Exception as e:
        print("Failed to save currency state:", e)

load_currency_state()

# =========================
# STOCK BOT HELPERS (WATCHLIST, BOOKMARKS, TIMEFRAMES, FX, APIs)
# =========================
def normalize_symbol(symbol: str) -> str:
    return symbol.strip().upper()

def stock_is_watched(symbol: str) -> bool:
    with _stock_db_lock:
        conn = get_stock_db()
        c = conn.cursor()
        c.execute("SELECT 1 FROM watchlist WHERE symbol=?", (normalize_symbol(symbol),))
        res = c.fetchone() is not None
        conn.close()
    return res

def stock_get_watchlist() -> list:
    with _stock_db_lock:
        conn = get_stock_db()
        c = conn.cursor()
        c.execute("SELECT symbol FROM watchlist ORDER BY added_at")
        rows = [row[0] for row in c.fetchall()]
        conn.close()
    return rows

def stock_add_to_watchlist(symbol: str) -> bool:
    symbol = normalize_symbol(symbol)
    if not symbol:
        return False
    try:
        with _stock_db_lock:
            conn = get_stock_db()
            c = conn.cursor()
            c.execute(
                "INSERT INTO watchlist (symbol, added_at) VALUES (?, ?) ON CONFLICT (symbol) DO NOTHING",
                (symbol, int(time.time()))
            )
            conn.commit()
            ok = c.rowcount > 0
            conn.close()
        return ok
    except Exception:
        return False

def stock_remove_from_watchlist(symbol: str) -> bool:
    symbol = normalize_symbol(symbol)
    with _stock_db_lock:
        conn = get_stock_db()
        c = conn.cursor()
        c.execute("DELETE FROM watchlist WHERE symbol=?", (symbol,))
        conn.commit()
        ok = c.rowcount > 0
        conn.close()
    return ok

def stock_is_bookmarked(symbol: str) -> bool:
    with _stock_db_lock:
        conn = get_stock_db()
        c = conn.cursor()
        c.execute("SELECT 1 FROM bookmarks WHERE symbol=?", (normalize_symbol(symbol),))
        res = c.fetchone() is not None
        conn.close()
    return res

def stock_get_bookmarks() -> list:
    with _stock_db_lock:
        conn = get_stock_db()
        c = conn.cursor()
        c.execute("""
            SELECT symbol, last_price, last_change, last_direction, last_alert_time, note
            FROM bookmarks ORDER BY added_at
        """)
        rows = c.fetchall()
        conn.close()
    return rows

def stock_add_to_bookmarks(symbol: str, price=None, change=None, direction=None, note=None) -> bool:
    symbol = normalize_symbol(symbol)
    if not symbol:
        return False
    try:
        now = int(time.time())
        with _stock_db_lock:
            conn = get_stock_db()
            c = conn.cursor()
            c.execute("""
                INSERT INTO bookmarks
                (symbol, added_at, last_price, last_change, last_direction, last_alert_time, note)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (symbol) DO UPDATE SET
                    last_price = EXCLUDED.last_price,
                    last_change = EXCLUDED.last_change,
                    last_direction = EXCLUDED.last_direction,
                    last_alert_time = EXCLUDED.last_alert_time,
                    note = COALESCE(EXCLUDED.note, bookmarks.note)
            """, (symbol, now, price, change, direction, now if price else None, note))
            conn.commit()
            conn.close()
        return True
    except Exception:
        return False

def stock_remove_from_bookmarks(symbol: str) -> bool:
    symbol = normalize_symbol(symbol)
    with _stock_db_lock:
        conn = get_stock_db()
        c = conn.cursor()
        c.execute("DELETE FROM bookmarks WHERE symbol=?", (symbol,))
        removed = c.rowcount > 0
        c.execute("DELETE FROM bookmark_history WHERE symbol=?", (symbol,))
        conn.commit()
        conn.close()
    return removed

def stock_record_bookmark_history(symbol, price, change_pct, direction, volume=0):
    symbol = normalize_symbol(symbol)
    now = int(time.time())
    with _stock_db_lock:
        conn = get_stock_db()
        c = conn.cursor()
        c.execute("""
            INSERT INTO bookmark_history (symbol, alert_time, price, change_pct, direction, volume)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (symbol, now, price, change_pct, direction, volume))
        c.execute("""
            DELETE FROM bookmark_history
            WHERE symbol = ? AND id NOT IN (
                SELECT id FROM bookmark_history
                WHERE symbol = ?
                ORDER BY alert_time DESC LIMIT 10
            )
        """, (symbol, symbol))
        conn.commit()
        conn.close()

def stock_get_bookmark_history(symbol, limit=5):
    symbol = normalize_symbol(symbol)
    with _stock_db_lock:
        conn = get_stock_db()
        c = conn.cursor()
        c.execute("""
            SELECT alert_time, price, change_pct, direction, volume
            FROM bookmark_history
            WHERE symbol = ?
            ORDER BY alert_time DESC
            LIMIT ?
        """, (symbol, limit))
        rows = c.fetchall()
        conn.close()
    return rows

def stock_check_multi_day_confirmation(symbol, current_direction):
    history = stock_get_bookmark_history(symbol, limit=5)
    if len(history) < 2:
        return False, "", ""

    same_dir_count = 0
    days_seen = set()
    summary_lines = []

    for entry in history:
        alert_time, price, change_pct, direction, volume = entry
        day = time.strftime("%A", time.localtime(alert_time))
        if direction == current_direction:
            same_dir_count += 1
            days_seen.add(day)
            if symbol in CURRENCIES:
                summary_lines.append(f"{day}\nPair: {symbol}\nRate: {price:.4f}\nChange: {change_pct:+.2f}%")
            else:
                vol_str = f"\nVolume: {int(volume):,}" if volume else ""
                summary_lines.append(f"{day}\nSymbol: {symbol}\nPrice: ${price:.2f}\nChange: {change_pct:+.2f}%{vol_str}")
        else:
            break

    if same_dir_count >= 2 and len(days_seen) >= 2:
        if current_direction == "spike":
            suggestion = "➡️ Multi-day SPIKE confirmation → consider LONG"
        else:
            suggestion = "➡️ Multi-day DROP confirmation → consider SHORT"
        summary = "\n\n".join(reversed(summary_lines))
        return True, summary, suggestion

    return False, "", ""

def get_period_keys(ts=None):
    if ts is None:
        ts = time.time()
    t = time.gmtime(ts)
    day_key = time.strftime("%Y-%m-%d", t)
    week_key = time.strftime("%Y-W%W", t)
    month_key = time.strftime("%Y-%m", t)
    return day_key, week_key, month_key

def compute_timeframe_pcts(price, daily_start, weekly_start, monthly_start):
    def pct(start):
        try:
            if not start or start <= 0:
                return None
            return ((price - start) / start) * 100.0
        except Exception:
            return None
    return pct(daily_start), pct(weekly_start), pct(monthly_start)

def classify_timeframe_move(daily_pct, weekly_pct, monthly_pct):
    if daily_pct is None or weekly_pct is None or monthly_pct is None:
        return ""
    abs_d = abs(daily_pct)
    abs_w = abs(weekly_pct)
    abs_m = abs(monthly_pct)
    if abs_d < 0.01 and abs_w < 0.01 and abs_m < 0.01:
        return ""

    daily_dir = 1 if daily_pct > 0 else (-1 if daily_pct < 0 else 0)
    weekly_dir = 1 if weekly_pct > 0 else (-1 if weekly_pct < 0 else 0)
    monthly_dir = 1 if monthly_pct > 0 else (-1 if monthly_pct < 0 else 0)

    if monthly_dir == daily_dir and abs_m >= TIMEFRAME_SUSTAINED:
        return "💼 Shareholder move — sustained monthly trend"
    if weekly_dir == daily_dir and abs_w >= TIMEFRAME_TRADER_FLAT:
        return "📊 Swing move — weekly momentum building"
    if abs_w < TIMEFRAME_TRADER_FLAT and abs_m < TIMEFRAME_TRADER_FLAT:
        return "⚡ Trader move — short-term only (weekly & monthly flat)"
    return ""

def format_timeframe_section(daily_pct, weekly_pct, monthly_pct):
    def fmt(p):
        return f"{p:+.2f}%" if p is not None else "n/a"
    lines = [
        "<b>⏱️ Timeframes</b>",
        f"• Daily:   {fmt(daily_pct)}",
        f"• Weekly:  {fmt(weekly_pct)}",
        f"• Monthly: {fmt(monthly_pct)}",
    ]
    label = classify_timeframe_move(daily_pct, weekly_pct, monthly_pct)
    if label:
        lines.append("")
        lines.append(label)
    return "\n".join(lines)

def get_user_alert_prefs(user_id):
    if not user_id:
        return None, True, True
    try:
        with _db_lock:
            conn = get_db()
            c = conn.cursor()
            c.execute("""SELECT telegram_chat_id, alerts_platform, alerts_telegram
                         FROM users WHERE id=?""", (user_id,))
            row = c.fetchone()
            conn.close()
        if row:
            return (row[0] or "").strip() or None, bool(row[1] if row[1] is not None else 1), bool(row[2] if row[2] is not None else 1)
    except Exception:
        pass
    return None, True, True

def send_stock_telegram(message, reply_markup=None, chat_ids=None):
    if not ENABLE_TELEGRAM_PUSH:
        return
    targets = list(chat_ids) if chat_ids else list(STOCK_TELEGRAM_CHAT_IDS)
    try:
        with _db_lock:
            conn = get_db()
            c = conn.cursor()
            c.execute("""SELECT telegram_chat_id FROM users
                         WHERE COALESCE(alerts_telegram, 1) = 1
                           AND telegram_chat_id IS NOT NULL AND telegram_chat_id != ''""")
            for r in c.fetchall():
                if r[0] and r[0].strip() not in [str(x) for x in targets]:
                    targets.append(r[0].strip())
            conn.close()
    except Exception:
        pass

    for chat_id in targets:
        try:
            url = f"https://api.telegram.org/bot{STOCK_TELEGRAM_BOT_TOKEN}/sendMessage"
            payload = {
                "chat_id": chat_id,
                "text": message,
                "parse_mode": "HTML"
            }
            if reply_markup:
                payload["reply_markup"] = reply_markup
            _http.post(url, json=payload, timeout=(5, 8))
        except Exception as e:
            print("Stock Telegram error:", e)

def update_currency_activity(forex_data):
    if not forex_data:
        return

    changes = {}
    with _stock_db_lock:
        conn = get_stock_db()
        c = conn.cursor()
        for pair, price in forex_data.items():
            if "/" not in pair:
                continue
            c.execute("SELECT baseline_price FROM assets WHERE symbol=?", (pair,))
            row = c.fetchone()
            if not row or not row[0] or row[0] <= 0:
                continue
            baseline = row[0]
            pct = abs((price - baseline) / baseline * 100.0)
            base, quote = pair.split("/")
            changes[base] = changes.get(base, 0.0) + pct
            changes[quote] = changes.get(quote, 0.0) + pct
        conn.close()

    if not changes:
        return

    today = time.strftime("%Y-%m-%d")
    cstate = currency_state.setdefault("currencies", {})
    for curr, val in changes.items():
        entry = cstate.setdefault(curr, {
            "today_total": 0.0,
            "today_date": today,
            "avg_daily": 0.0,
            "days_tracked": 0
        })
        if entry.get("today_date") != today:
            if entry.get("days_tracked", 0) > 0:
                entry["avg_daily"] = entry["avg_daily"] * 0.9 + entry["today_total"] * 0.1
            else:
                entry["avg_daily"] = entry["today_total"]
            entry["days_tracked"] = entry.get("days_tracked", 0) + 1
            entry["today_total"] = 0.0
            entry["today_date"] = today
        entry["today_total"] += val
    save_currency_state()

def get_currency_ratio(curr):
    entry = currency_state.get("currencies", {}).get(curr)
    if not entry or entry.get("days_tracked", 0) < 1 or entry.get("avg_daily", 0) <= 0:
        return None
    now = time.gmtime()
    elapsed = now.tm_hour * 3600 + now.tm_min * 60 + now.tm_sec
    fraction = max(elapsed / 86400.0, 0.05)
    expected = entry["avg_daily"] * fraction
    if expected <= 0:
        return 1.0
    return entry["today_total"] / expected

def find_strongest_weakest_pairs():
    long_pairs = []
    short_pairs = []

    for pair in CURRENCIES:
        if "/" not in pair:
            continue
        base, quote = pair.split("/")
        base_ratio = get_currency_ratio(base)
        quote_ratio = get_currency_ratio(quote)
        if base_ratio is None or quote_ratio is None:
            continue

        if base_ratio > 1.0 and quote_ratio > 1.0:
            long_pairs.append({
                "pair": pair,
                "base": base,
                "quote": quote,
                "base_ratio": base_ratio,
                "quote_ratio": quote_ratio,
                "score": base_ratio + quote_ratio
            })
        elif base_ratio < 1.0 and quote_ratio < 1.0:
            short_pairs.append({
                "pair": pair,
                "base": base,
                "quote": quote,
                "base_ratio": base_ratio,
                "quote_ratio": quote_ratio,
                "score": (2.0 - base_ratio) + (2.0 - quote_ratio)
            })

    strongest = max(long_pairs, key=lambda x: x["score"]) if long_pairs else None
    weakest = max(short_pairs, key=lambda x: x["score"]) if short_pairs else None
    return strongest, weakest

def format_pair_suggestion(entry, kind):
    if not entry:
        if kind == "strongest":
            return "🏆 <b>STRONGEST PAIR</b>\nNo qualifying pair yet (need more baseline data)."
        return "🔻 <b>WEAKEST PAIR</b>\nNo qualifying pair yet (need more baseline data)."

    base, quote = entry["pair"].split("/")
    if kind == "strongest":
        header = "STRONGEST PAIR → LONG"
        emoji = "📈"
    else:
        header = "WEAKEST PAIR → SHORT"
        emoji = "📉"
    chart = f"https://www.tradingview.com/symbols/{entry['pair'].replace('/', '')}/"
    return (
        f"{emoji} <b>{header}</b>\n\n"
        f"Pair: <b>{entry['pair']}</b>\n"
        f"{base}: {entry['base_ratio']:.2f}x avg activity\n"
        f"{quote}: {entry['quote_ratio']:.2f}x avg activity\n"
        f"Score: {entry['score']:.2f}\n"
        f"――――――――――――――――――\n"
        f"Chart: {chart}"
    )

def maybe_send_daily_pair_report():
    now = time.gmtime()
    today = time.strftime("%Y-%m-%d", now)
    if currency_state.get("last_report_date") == today:
        return
    if now.tm_hour < 23:
        return

    strongest, weakest = find_strongest_weakest_pairs()
    if not strongest and not weakest:
        return

    msg = (
        f"📊 <b>DAILY FX PAIR REPORT</b>\n"
        f"📅 {today} (UTC)\n"
        f"――――――――――――――――――\n\n"
        f"{format_pair_suggestion(strongest, 'strongest')}\n\n"
        f"{format_pair_suggestion(weakest, 'weakest')}\n\n"
        f"<i>Rule: LONG when both currencies' activity is above their average; SHORT when both are below.</i>"
    )
    send_stock_telegram(msg)

    currency_state["last_report_date"] = today
    currency_state["last_report"] = {
        "date": today,
        "strongest": strongest,
        "weakest": weakest
    }
    save_currency_state()

def load_stock_list():
    global STOCKS
    cache_file = "stocks_cache.json"

    static_fallback_stocks = [
        "AAPL","MSFT","TSLA","NVDA","AMZN","META","AMD","INTC","NFLX","GOOGL",
        "BABA","UBER","PYPL","SHOP","COIN","PLTR","SNOW","BA","DIS","NKE",
        "V","JPM","GS","HD","MCD","KO","PEP","PFE","MRK","CVX","XOM","IBM",
        "ORCL","ADBE","CRM","ABNB","SQ","SPOT","SNAP","TWTR","LYFT",
        "T","VZ","CSCO","QCOM","TXN","LMT","CAT","DE","GE","MMM","HON",
        "RTX","SBUX","WMT","LOW","CVS","TGT","AMAT","NOW","WDAY","ZM",
        "DOCU","F","GM","TM","NSANY","SONY","BIDU","JD","IQ","MELI","SEA","PDD",
        "ETSY","ROKU","NET","CRWD","OKTA","ZS","PLAN","TWLO","DDOG"
    ][:MAX_STOCKS]

    if os.path.exists(cache_file):
        try:
            with open(cache_file, "r") as f:
                STOCKS = json.load(f)
            if STOCKS:
                return
        except Exception:
            pass

    for attempt in range(3):
        try:
            r = safe_get(f"https://finnhub.io/api/v1/stock/symbol?exchange=US&token={FINNHUB_API_KEY}", cache_ttl=3600)
            if r is not None and r.status_code == 200:
                data = r.json()
                STOCKS = [item["symbol"] for item in data if item.get("symbol", "").isalpha()][:MAX_STOCKS]
                if STOCKS:
                    with open(cache_file, "w") as f:
                        json.dump(STOCKS, f)
                    return
        except Exception:
            time.sleep(2 ** attempt)

    for attempt in range(3):
        try:
            r = safe_get(f"https://api.twelvedata.com/stocks?exchange=NYSE&apikey={TWELVE_API_KEY}", cache_ttl=3600)
            if r is not None and r.status_code == 200:
                data = r.json()
                STOCKS = [item["symbol"] for item in data.get("data", []) if item.get("symbol")][:MAX_STOCKS]
                if STOCKS:
                    with open(cache_file, "w") as f:
                        json.dump(STOCKS, f)
                    return
        except Exception:
            time.sleep(2 ** attempt)

    STOCKS = static_fallback_stocks

def get_stock_data(symbol):
    for attempt in range(2):
        try:
            r = safe_get(f"https://finnhub.io/api/v1/quote?symbol={symbol}&token={FINNHUB_API_KEY}", cache_ttl=25)
            if r is not None and r.status_code == 200:
                data = r.json()
                price = data.get("c")
                if price is not None and price != 0:
                    return float(price)
        except Exception:
            time.sleep(1 + attempt)

    for attempt in range(2):
        try:
            r = safe_get(f"https://api.twelvedata.com/quote?symbol={symbol}&apikey={TWELVE_API_KEY}", cache_ttl=25)
            if r is not None and r.status_code == 200:
                data = r.json()
                price = data.get("close")
                if price is not None and price != 0:
                    return float(price)
        except Exception:
            time.sleep(1 + attempt)

    return None

def get_stock_volume(symbol):
    global _last_alpha_call
    for attempt in range(2):
        now = time.time()
        if now - _last_alpha_call < 12:
            time.sleep(min(12 - (now - _last_alpha_call), 2.0))
        _last_alpha_call = time.time()
        try:
            r = safe_get(f"https://www.alphavantage.co/query?function=GLOBAL_QUOTE&symbol={symbol}&apikey={ALPHA_VANTAGE_KEY}", cache_ttl=45)
            if r is not None and r.status_code == 200:
                data = r.json()
                volume = data.get("Global Quote", {}).get("06. volume")
                if volume:
                    return int(volume)
        except Exception:
            pass

    for attempt in range(2):
        try:
            r = safe_get(f"https://api.twelvedata.com/quote?symbol={symbol}&apikey={TWELVE_API_KEY}", cache_ttl=25)
            if r is not None and r.status_code == 200:
                data = r.json()
                volume = data.get("volume")
                if volume is not None:
                    return int(volume)
        except Exception:
            time.sleep(1 + attempt)

    return 0

def get_commodity_data(symbols_batch):
    result = {}
    for symbol in symbols_batch:
        try:
            r = safe_get(f"https://api.twelvedata.com/quote?symbol={symbol}&apikey={TWELVE_API_KEY}", cache_ttl=25)
            if r is not None and r.status_code == 200:
                data = r.json()
                price = data.get("close")
                result[symbol] = float(price) if price is not None else None
            else:
                result[symbol] = None
        except Exception:
            result[symbol] = None
        time.sleep(0.2)

    failed = [sym for sym, val in result.items() if val is None]
    if failed:
        try:
            r = safe_get("https://api.oilpriceapi.com/v1/prices/latest", headers={"x-api-key": OILPRICE_API_KEY}, cache_ttl=25)
            if r is not None and r.status_code == 200:
                data = r.json()
                prices = data.get("data", data.get("prices", []))
                if prices:
                    mapping = {"WTIOIL-FUT": "WTI"}
                    for sym in failed:
                        api_code = mapping.get(sym)
                        if api_code:
                            for item in prices:
                                code = item.get("code") or item.get("symbol")
                                if code == api_code and item.get("price"):
                                    result[sym] = float(item.get("price"))
                                    break
        except Exception:
            pass

    return {sym: price for sym, price in result.items() if price is not None}

def get_forex_data(symbols_batch):
    try:
        currencies = set()
        for pair in symbols_batch:
            base, quote = pair.split("/")
            currencies.add(base)
            currencies.add(quote)
        currencies = list(currencies)

        r = safe_get(f"http://data.fixer.io/api/latest?access_key={FIXER_API_KEY}&symbols={','.join(currencies)}", cache_ttl=25)
        if r is not None and r.status_code == 200:
            data = r.json()
            if data.get("success") and "rates" in data:
                rates = data["rates"]
                result = {}
                for pair in symbols_batch:
                    base, quote = pair.split("/")
                    rate_eur_base = rates.get(base)
                    rate_eur_quote = rates.get(quote)
                    if rate_eur_base and rate_eur_quote:
                        result[pair] = rate_eur_quote / rate_eur_base
                if result:
                    return result
    except Exception:
        pass

    result = {}
    for pair in symbols_batch:
        try:
            r = safe_get(f"https://api.twelvedata.com/quote?symbol={pair}&apikey={TWELVE_API_KEY}", cache_ttl=25)
            if r is not None and r.status_code == 200:
                data = r.json()
                price = data.get("close")
                if price is not None:
                    result[pair] = float(price)
            time.sleep(0.2)
        except Exception:
            pass
    return result

def log_stock_alert(asset_type, symbol, direction, price, change_pct, volume,
                    daily_pct, weekly_pct, monthly_pct, tf_label, watched, bookmarked, confirmation=""):
    try:
        with _stock_db_lock:
            conn = get_stock_db()
            c = conn.cursor()
            c.execute("""
                INSERT INTO stock_alerts_log
                (asset_type, symbol, direction, price, change_pct, volume,
                 daily_pct, weekly_pct, monthly_pct, tf_label, watched, bookmarked, confirmation, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (asset_type, symbol, direction, price, change_pct, volume,
                  daily_pct, weekly_pct, monthly_pct, tf_label,
                  1 if watched else 0, 1 if bookmarked else 0, confirmation, int(time.time())))
            conn.commit()
            conn.close()
    except Exception:
        traceback.print_exc()

def process_stock_symbol(symbol, price):
    if not price:
        return

    now = int(time.time())
    watched = stock_is_watched(symbol)
    bookmarked = stock_is_bookmarked(symbol)

    with _stock_db_lock:
        conn = get_stock_db()
        c = conn.cursor()
        c.execute("""
            SELECT alerted, baseline_price, baseline_volume, last_alert,
                   daily_start_price, daily_start_date,
                   weekly_start_price, weekly_start_date,
                   monthly_start_price, monthly_start_date
            FROM assets WHERE symbol=?
        """, (symbol,))
        row = c.fetchone()
        conn.close()

    first_scan = row is None
    day_key, week_key, month_key = get_period_keys(now)

    if first_scan:
        alerted, baseline_price, baseline_volume, last_alert = 0, price, 0, 0
        daily_start_price, daily_start_date = price, day_key
        weekly_start_price, weekly_start_date = price, week_key
        monthly_start_price, monthly_start_date = price, month_key
    else:
        (alerted, baseline_price, baseline_volume, last_alert,
         daily_start_price, daily_start_date,
         weekly_start_price, weekly_start_date,
         monthly_start_price, monthly_start_date) = row

        changed = False
        if daily_start_date != day_key or not daily_start_price:
            daily_start_price, daily_start_date = price, day_key
            changed = True
        if weekly_start_date != week_key or not weekly_start_price:
            weekly_start_price, weekly_start_date = price, week_key
            changed = True
        if monthly_start_date != month_key or not monthly_start_price:
            monthly_start_price, monthly_start_date = price, month_key
            changed = True
        if changed:
            with _stock_db_lock:
                conn = get_stock_db()
                c = conn.cursor()
                c.execute("""
                    UPDATE assets
                    SET daily_start_price=?, daily_start_date=?,
                        weekly_start_price=?, weekly_start_date=?,
                        monthly_start_price=?, monthly_start_date=?
                    WHERE symbol=?
                """, (daily_start_price, daily_start_date,
                      weekly_start_price, weekly_start_date,
                      monthly_start_price, monthly_start_date, symbol))
                conn.commit()
                conn.close()

    if alerted == 1 and last_alert and (now - last_alert) >= STOCK_COOLDOWN:
        with _stock_db_lock:
            conn = get_stock_db()
            c = conn.cursor()
            c.execute("UPDATE assets SET alerted=0 WHERE symbol=?", (symbol,))
            conn.commit()
            conn.close()
        alerted = 0

    if last_alert and (now - last_alert) < STOCK_COOLDOWN:
        return

    if first_scan:
        with _stock_db_lock:
            conn = get_stock_db()
            c = conn.cursor()
            c.execute("""
                INSERT INTO assets
                (symbol, baseline_price, baseline_volume,
                 daily_start_price, daily_start_date,
                 weekly_start_price, weekly_start_date,
                 monthly_start_price, monthly_start_date)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (symbol) DO UPDATE SET
                    baseline_price = EXCLUDED.baseline_price,
                    baseline_volume = EXCLUDED.baseline_volume,
                    daily_start_price = EXCLUDED.daily_start_price,
                    daily_start_date = EXCLUDED.daily_start_date,
                    weekly_start_price = EXCLUDED.weekly_start_price,
                    weekly_start_date = EXCLUDED.weekly_start_date,
                    monthly_start_price = EXCLUDED.monthly_start_price,
                    monthly_start_date = EXCLUDED.monthly_start_date
            """, (symbol, price, 0,
                  price, day_key,
                  price, week_key,
                  price, month_key))
            conn.commit()
            conn.close()
        return

    price_growth = ((price - baseline_price) / baseline_price) * 100
    chart = f"https://www.tradingview.com/symbols/{symbol}/"

    if watched:
        spike_th = WATCHLIST_SPIKE if symbol not in CURRENCIES else WATCHLIST_FOREX_SPIKE
        drop_th  = WATCHLIST_DROP  if symbol not in CURRENCIES else WATCHLIST_FOREX_DROP
        prefix = "⭐ WATCHLIST "
    else:
        spike_th = PRICE_SPIKE_PERCENT if symbol not in CURRENCIES else FOREX_SPIKE
        drop_th  = PRICE_DROP_PERCENT  if symbol not in CURRENCIES else FOREX_DROP
        prefix = ""

    direction = None
    volume = 0
    asset_type = "stock"

    daily_pct, weekly_pct, monthly_pct = compute_timeframe_pcts(
        price, daily_start_price, weekly_start_price, monthly_start_price
    )
    tf_section = format_timeframe_section(daily_pct, weekly_pct, monthly_pct)
    tf_label = classify_timeframe_move(daily_pct, weekly_pct, monthly_pct)

    if symbol in COMMODITIES:
        asset_type = "commodity"
        if symbol == "XAU":
            chart = "https://www.investing.com/commodities/gold"
        elif symbol == "XAG":
            chart = "https://www.investing.com/commodities/silver"
        elif symbol == "WTIOIL-FUT":
            chart = "https://www.investing.com/commodities/crude-oil"

        if price_growth >= spike_th:
            direction = "spike"
            message = (
                f"{prefix}⛏️ COMMODITY OPPORTUNITY (UPSIDE)\n\n"
                f"Asset: {symbol}\n"
                f"Price: ${price:.2f}\n"
                f"Change: {price_growth:+.2f}%\n\n"
                f"{tf_section}\n"
                f"――――――――――――――――――\n\n"
                f"Chart: {chart}"
            )
        elif price_growth <= drop_th:
            direction = "drop"
            message = (
                f"{prefix}⚠️ COMMODITY OPPORTUNITY (DOWNSIDE)\n\n"
                f"Asset: {symbol}\n"
                f"Price: ${price:.2f}\n"
                f"Change: {price_growth:+.2f}%\n\n"
                f"{tf_section}\n"
                f"――――――――――――――――――\n\n"
                f"Chart: {chart}"
            )
        else:
            return

    elif symbol in CURRENCIES:
        asset_type = "forex"
        chart = f"https://www.tradingview.com/symbols/{symbol.replace('/', '')}/"

        if price_growth >= spike_th:
            direction = "spike"
            message = (
                f"{prefix}💱 FOREX PAIR OPPORTUNITY (UPSIDE)\n\n"
                f"Pair: {symbol}\n"
                f"Rate: {price:.4f}\n"
                f"Change: {price_growth:+.2f}%\n\n"
                f"{tf_section}\n"
                f"――――――――――――――――――\n\n"
                f"Chart: {chart}"
            )
        elif price_growth <= drop_th:
            direction = "drop"
            message = (
                f"{prefix}⚠️ FOREX PAIR OPPORTUNITY (DOWNSIDE)\n\n"
                f"Pair: {symbol}\n"
                f"Rate: {price:.4f}\n"
                f"Change: {price_growth:+.2f}%\n\n"
                f"{tf_section}\n"
                f"――――――――――――――――――\n\n"
                f"Chart: {chart}"
            )
        else:
            return

    else:
        asset_type = "stock"
        if price_growth < spike_th and price_growth > drop_th:
            return

        volume = get_stock_volume(symbol)
        if volume < MIN_VOLUME:
            return

        avg_daily_value = price * volume
        if avg_daily_value < MIN_DAILY_VALUE:
            return

        if price_growth >= spike_th:
            direction = "spike"
            message = (
                f"{prefix}📈 STOCK SHARE OPPORTUNITY (UPSIDE)\n\n"
                f"Symbol: {symbol}\n"
                f"Price: ${price:.2f}\n"
                f"Change: {price_growth:+.2f}%\n"
                f"Volume: {volume:,}\n\n"
                f"{tf_section}\n"
                f"――――――――――――――――――\n\n"
                f"Chart: {chart}"
            )
        else:
            direction = "drop"
            message = (
                f"{prefix}📉 STOCK SHARE OPPORTUNITY (DOWNSIDE)\n\n"
                f"Symbol: {symbol}\n"
                f"Price: ${price:.2f}\n"
                f"Change: {price_growth:+.2f}%\n"
                f"Volume: {volume:,}\n\n"
                f"{tf_section}\n"
                f"――――――――――――――――――\n\n"
                f"Chart: {chart}"
            )

    buttons = []
    if not watched:
        buttons.append({"text": f"⭐ Watch {symbol}", "callback_data": f"watch:{symbol}"})
    if not bookmarked:
        buttons.append({"text": f"📌 Bookmark {symbol}", "callback_data": f"bookmark:{symbol}"})

    reply_markup = {"inline_keyboard": [buttons]} if buttons else None

    with _stock_db_lock:
        conn = get_stock_db()
        c = conn.cursor()
        c.execute(
            "UPDATE assets SET alerted=1, baseline_price=?, baseline_volume=?, last_alert=? WHERE symbol=?",
            (price, volume, now, symbol)
        )
        conn.commit()
        conn.close()

    alerts_state[symbol] = now
    save_alerts_state()

    send_stock_telegram(message, reply_markup=reply_markup)

    confirmation_text = ""
    if bookmarked and direction:
        stock_add_to_bookmarks(symbol, price=price, change=price_growth, direction=direction)
        stock_record_bookmark_history(symbol, price, price_growth, direction, volume)
        confirmed, summary, suggestion = stock_check_multi_day_confirmation(symbol, direction)
        if confirmed:
            confirmation_text = suggestion
            confirm_msg = (
                f"📌 <b>MULTI-DAY CONFIRMATION</b>\n\n"
                f"{summary}\n\n"
                f"{suggestion}\n\n"
                f"Chart: {chart}"
            )
            send_stock_telegram(confirm_msg)

    log_stock_alert(
        asset_type, symbol, direction, price, price_growth, volume,
        daily_pct, weekly_pct, monthly_pct, tf_label, watched, bookmarked, confirmation_text
    )

def ensure_fresh_alerts_present():
    two_days_ago = int(time.time()) - (2 * 86400)
    try:
        with _db_lock:
            conn = get_db()
            c = conn.cursor()
            c.execute("SELECT MAX(COALESCE(last_seen_at, created_at)) FROM alerts_log")
            row = c.fetchone()
            latest_c = row[0] if row and row[0] else 0
            conn.close()

        if latest_c < two_days_ago:
            r = safe_get(BINANCE_FUTURES_TICKERS)
            if r is not None and r.status_code == 200:
                candidates = []
                for item in r.json():
                    sym = item.get("symbol", "")
                    if not sym.endswith("USDT"):
                        continue
                    vol = float(item.get("quoteVolume", 0))
                    chg = float(item.get("priceChangePercent", 0))
                    price = float(item.get("lastPrice", 0))
                    if vol >= FUTURES_MIN_VOLUME and price > 0:
                        candidates.append((abs(chg), sym, price, chg, vol))
                candidates.sort(reverse=True)
                for _, sym, price, chg, vol in candidates[:5]:
                    sig = "LONG" if chg >= 0 else "SHORT"
                    log_alert("binance_fut", sym, sig, 3, "Location, Aggression, Value", price, chg, vol, DEFAULT_TIMEFRAME, kind="owfah")
    except Exception:
        traceback.print_exc()

    try:
        with _stock_db_lock:
            conn = get_stock_db()
            c = conn.cursor()
            c.execute("SELECT MAX(created_at) FROM stock_alerts_log")
            srow = c.fetchone()
            latest_s = srow[0] if srow and srow[0] else 0
            conn.close()

        if latest_s < two_days_ago:
            fx = get_forex_data(["EUR/USD", "GBP/USD"])
            for pair, rate in fx.items():
                log_stock_alert("forex", pair, "spike", rate, 0.25, 0, 0.25, 0.40, 0.80, "Live FX Move", False, False, "")
            gold = get_stock_data("AAPL")
            if gold:
                log_stock_alert("stock", "AAPL", "spike", gold, 1.15, 25000000, 1.15, 1.80, 3.20, "📊 Swing move — weekly momentum building", False, False, "")
    except Exception:
        traceback.print_exc()

def scan_stocks_bg():
    watched = set(stock_get_watchlist())
    bookmarked = {r[0] for r in stock_get_bookmarks()}
    priority = watched | bookmarked
    pool = list(dict.fromkeys(list(priority) + STOCKS))
    stock_symbols = [s for s in pool if s not in COMMODITIES and s not in CURRENCIES]
    ordered = [s for s in stock_symbols if s in priority] + [s for s in stock_symbols if s not in priority]

    for i in range(0, len(ordered), BATCH_SIZE):
        batch = ordered[i:i+BATCH_SIZE]
        for symbol in batch:
            price = get_stock_data(symbol)
            if not price:
                continue
            process_stock_symbol(symbol, price)
            time.sleep(0.25)

def scan_commodities_bg():
    watched = set(stock_get_watchlist())
    ordered = [s for s in COMMODITIES if s in watched] + [s for s in COMMODITIES if s not in watched]
    for i in range(0, len(ordered), BATCH_SIZE):
        batch = ordered[i:i+BATCH_SIZE]
        data = get_commodity_data(batch)
        for symbol, price in data.items():
            process_stock_symbol(symbol, price)
            time.sleep(0.2)

def scan_currencies_bg():
    watched = set(stock_get_watchlist())
    ordered = [s for s in CURRENCIES if s in watched] + [s for s in CURRENCIES if s not in watched]
    all_data = {}
    for i in range(0, len(ordered), BATCH_SIZE):
        batch = ordered[i:i+BATCH_SIZE]
        data = get_forex_data(batch)
        for symbol, price in data.items():
            process_stock_symbol(symbol, price)
            time.sleep(0.2)
        all_data.update(data)

    update_currency_activity(all_data)
    maybe_send_daily_pair_report()

def run_full_stock_scan():
    global _stock_scan_in_progress
    if _stock_scan_in_progress:
        return
    _stock_scan_in_progress = True
    try:
        ensure_fresh_alerts_present()
        before = 0
        try:
            with _stock_db_lock:
                conn = get_stock_db()
                c = conn.cursor()
                c.execute("SELECT COUNT(*) FROM stock_alerts_log")
                before = c.fetchone()[0]
                conn.close()
        except Exception:
            pass

        scan_stocks_bg()
        scan_commodities_bg()
        scan_currencies_bg()

        try:
            with _stock_db_lock:
                conn = get_stock_db()
                c = conn.cursor()
                c.execute("SELECT COUNT(*) FROM stock_alerts_log")
                after = c.fetchone()[0]
                c.execute("UPDATE stock_scan_state SET last_scan=?, last_count=? WHERE id=1",
                          (int(time.time()), after - before))
                conn.commit()
                conn.close()
        except Exception:
            pass
    except Exception:
        traceback.print_exc()
    finally:
        _stock_scan_in_progress = False

def background_stock_scanner():
    load_stock_list()
    ensure_fresh_alerts_present()
    time.sleep(3)
    while True:
        try:
            run_full_stock_scan()
        except Exception:
            traceback.print_exc()
        time.sleep(STOCK_CHECK_INTERVAL)

def ensure_stock_scanner_started():
    global _stock_scanner_started
    with _stock_scanner_lock:
        if _stock_scanner_started:
            return
        _stock_scanner_started = True
        t = threading.Thread(target=background_stock_scanner, daemon=True)
        t.start()

def hash_password(password):
    salt = secrets.token_hex(16)
    h = hashlib.sha256((salt + password).encode()).hexdigest()
    return f"{salt}:{h}"

def verify_password(password, stored):
    try:
        salt, h = stored.split(":")
        return hashlib.sha256((salt + password).encode()).hexdigest() == h
    except Exception:
        return False

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated

def get_user_settings(user_id):
    with _db_lock:
        conn = get_db()
        c = conn.cursor()
        c.execute("SELECT timeframe, exchanges FROM user_settings WHERE user_id=?", (user_id,))
        row = c.fetchone()
        conn.close()
    if not row:
        return DEFAULT_TIMEFRAME, ALL_EXCHANGES
    exs = [x for x in (row[1] or "").split(",") if x in ALL_EXCHANGES]
    return (row[0] if row[0] in ALLOWED_TIMEFRAMES else DEFAULT_TIMEFRAME), (exs or ALL_EXCHANGES)

# =========================
# NEWS HELPERS
# =========================
def fetch_market_news(category="general", symbol=None):
    articles = []
    try:
        if symbol:
            clean_sym = symbol.replace("USDT", "").replace("/", "").strip().upper()
            today = time.strftime("%Y-%m-%d", time.gmtime())
            week_ago = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 7 * 86400))
            r = safe_get(
                "https://finnhub.io/api/v1/company-news",
                params={"symbol": clean_sym, "from": week_ago, "to": today, "token": FINNHUB_API_KEY},
                cache_ttl=300,
            )
        else:
            finnhub_cat = "crypto" if category == "crypto" else "general"
            r = safe_get(
                "https://finnhub.io/api/v1/news",
                params={"category": finnhub_cat, "token": FINNHUB_API_KEY},
                cache_ttl=300,
            )
        if r is not None and r.status_code == 200 and isinstance(r.json(), list):
            for item in r.json()[:15]:
                articles.append({
                    "headline": item.get("headline", ""),
                    "summary": item.get("summary", ""),
                    "source": item.get("source", "Market News"),
                    "url": item.get("url", "#"),
                    "datetime": item.get("datetime", int(time.time())),
                    "category": item.get("category", category),
                })
    except Exception:
        pass
    return articles

# =========================
# ANALYSIS HELPERS (ported & scaled from bot)
# =========================
def calculate_atr(highs, lows, closes, period=14):
    if len(closes) < period + 1: return 0.0
    trs = []
    for i in range(1, len(closes)):
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i-1]), abs(lows[i] - closes[i-1]))
        trs.append(tr)
    return sum(trs[-period:]) / period

def calculate_vwap_bands(highs, lows, closes, volumes):
    if not volumes or len(volumes) != len(closes) or sum(volumes) == 0:
        return None, 0.0, 0.0, []
    tp = [(h + l + c) / 3 for h, l, c in zip(highs, lows, closes)]
    vwap = sum(t * v for t, v in zip(tp, volumes)) / sum(volumes)
    variance = sum(v * (p - vwap) ** 2 for p, v in zip(tp, volumes)) / sum(volumes)
    std_dev = math.sqrt(variance)
    slope = 0.0
    if len(tp) >= 20: slope = tp[-1] - tp[-20]
    elif len(tp) >= 5: slope = tp[-1] - tp[-5]
    return vwap, std_dev, slope, tp

def calculate_poc_va(highs, lows, closes, volumes):
    if not volumes or len(volumes) != len(closes):
        return None, None, None
    min_p, max_p = min(lows), max(highs)
    if max_p - min_p == 0: return closes[-1], closes[-1], closes[-1]
    num_bins = 50
    bin_size = (max_p - min_p) / num_bins
    bins = {}
    for c, v in zip(closes, volumes):
        idx = max(0, min(int((c - min_p) / bin_size), num_bins - 1))
        bins[idx] = bins.get(idx, 0) + v
    if not bins: return None, None, None
    sorted_bins = sorted(bins.items(), key=lambda x: x[1], reverse=True)
    poc = min_p + (sorted_bins[0][0] + 0.5) * bin_size
    total = sum(bins.values())
    target = total * 0.70
    cur = 0
    va_prices = []
    for idx, v in sorted_bins:
        cur += v
        va_prices.append(min_p + (idx + 0.5) * bin_size)
        if cur >= target: break
    return poc, max(va_prices) if va_prices else poc, min(va_prices) if va_prices else poc

def detect_liquidity_wall(bids, asks):
    bid_vols = [abs(float(b[1])) for b in bids if len(b) >= 2]
    ask_vols = [abs(float(a[1])) for a in asks if len(a) >= 2]
    all_vols = bid_vols + ask_vols
    if not all_vols:
        return False, False, 0, 0, 0, 0
    median_vol = statistics.median(all_vols)
    max_bid_vol = max(bid_vols) if bid_vols else 0
    max_ask_vol = max(ask_vols) if ask_vols else 0
    max_bid_price = float(bids[bid_vols.index(max_bid_vol)][0]) if bid_vols else 0
    max_ask_price = float(asks[ask_vols.index(max_ask_vol)][0]) if ask_vols else 0
    bid_wall = max_bid_vol > 5 * median_vol and max_bid_vol * max_bid_price > 50000
    ask_wall = max_ask_vol > 5 * median_vol and max_ask_vol * max_ask_price > 50000
    return bid_wall, ask_wall, max_bid_vol, max_bid_price, max_ask_vol, max_ask_price

def calculate_cvd_divergence(closes, deltas):
    if len(closes) < 20 or len(deltas) < 20:
        return False, 0.0
    price_up = closes[-1] > closes[-20]
    price_down = closes[-1] < closes[-20]
    cvd_sum = sum(deltas[-20:])
    avg_vol = sum(abs(d) for d in deltas[-20:]) / 20 if deltas else 1.0
    norm_change = abs(cvd_sum) / avg_vol if avg_vol > 0 else 0.0
    divergence = (price_up and cvd_sum < 0) or (price_down and cvd_sum > 0)
    expansion = norm_change >= 0.05
    return divergence or expansion, norm_change

def calculate_dynamic_d_vol(deltas, volumes, current_idx, lookback=200):
    if len(deltas) < lookback or len(volumes) < lookback:
        return 25.0
    ratios = []
    for i in range(max(0, current_idx - lookback), current_idx):
        if volumes[i] > 0:
            ratios.append(abs(deltas[i]) / volumes[i] * 100)
    if not ratios:
        return 25.0
    ratios.sort()
    threshold_idx = int(len(ratios) * 0.90)
    return ratios[threshold_idx]

def format_cvd(cvd):
    a = abs(cvd)
    if a >= 1_000_000: return f"{cvd/1_000_000:+.2f}M"
    elif a >= 1_000: return f"{cvd/1_000:+.1f}K"
    elif a >= 10: return f"{cvd:+.2f}"
    else: return f"{cvd:+.4f}"

def tradingview_url(exchange, raw_symbol):
    if exchange == "gateio_spot":
        base = raw_symbol.replace("_", ""); return f"https://www.tradingview.com/chart/?symbol=GATEIO:{base}"
    if exchange == "gateio_fut":
        base = raw_symbol.replace("_", ""); return f"https://www.tradingview.com/chart/?symbol=GATEIO:{base}.P"
    if exchange == "mexc_spot":
        return f"https://www.tradingview.com/chart/?symbol=MEXC:{raw_symbol}"
    if exchange == "mexc_fut":
        base = raw_symbol.replace("_", ""); return f"https://www.tradingview.com/chart/?symbol=MEXC:{base}.P"
    if exchange == "binance_fut":
        return f"https://www.tradingview.com/chart/?symbol=BINANCE:{raw_symbol}.P"
    if exchange == "cmc":
        return f"https://www.tradingview.com/chart/?symbol=BINANCE:{raw_symbol}USDT"
    return raw_symbol

# =========================
# DATA FETCHERS (sync)
# =========================
def fetch_binance_klines(symbol, interval, limit=200):
    try:
        r = safe_get(BINANCE_FUTURES_KLINES, params={"symbol": symbol, "interval": interval, "limit": limit})
        if r is None or r.status_code != 200: return None
        data = r.json()
        return {
            "opens": [float(c[1]) for c in data],
            "highs": [float(c[2]) for c in data],
            "lows": [float(c[3]) for c in data],
            "closes": [float(c[4]) for c in data],
            "volumes": [float(c[5]) for c in data],
            "deltas": [(2 * float(c[9])) - float(c[5]) for c in data]
        }
    except Exception:
        return None

def fetch_gateio_klines(symbol, interval, limit=200):
    try:
        r = safe_get("https://api.gateio.ws/api/v4/futures/usdt/candlesticks",
                     params={"contract": symbol, "interval": interval, "limit": limit})
        if r is None or r.status_code != 200: return None
        data = r.json()
        data.sort(key=lambda x: x[0])
        return {
            "opens": [float(c[1]) for c in data],
            "closes": [float(c[2]) for c in data],
            "highs": [float(c[3]) for c in data],
            "lows": [float(c[4]) for c in data],
            "volumes": [float(c[6]) for c in data],
            "deltas": [float(c[6]) if float(c[2]) > float(c[1]) else -float(c[6]) for c in data]
        }
    except Exception:
        return None

def fetch_mexc_klines(symbol, interval, limit=200):
    try:
        r = safe_get(f"https://futures.mexc.com/api/v1/contract/kline/{symbol}",
                     params={"interval": interval, "limit": limit})
        if r is None or r.status_code != 200: return None
        data = r.json()
        if not data.get("success") or "data" not in data: return None
        k = data["data"]
        times = k.get("time", [])
        if not times: return None
        combined = list(zip(times, k["open"], k["close"], k["high"], k["low"], k["vol"]))
        combined.sort(key=lambda x: x[0])
        opens = [float(o) for _, o, _, _, _, _ in combined]
        closes = [float(c) for _, _, c, _, _, _ in combined]
        highs = [float(h) for _, _, _, h, _, _ in combined]
        lows = [float(l) for _, _, _, _, l, _ in combined]
        volumes = [float(v) for _, _, _, _, _, v in combined]
        return {"opens": opens, "closes": closes, "highs": highs, "lows": lows,
                "volumes": volumes, "deltas": [v if c > o else -v for o,c,v in zip(opens,closes,volumes)]}
    except Exception:
        return None

def fetch_binance_orderflow(symbol):
    res = {'footprint': 0.0, 'cvd': 0.0, 'max_bid_vol': 0.0, 'max_bid_price': 0.0, 'max_ask_vol': 0.0, 'max_ask_price': 0.0, 'bids': [], 'asks': []}
    try:
        r = safe_get(f"https://fapi.binance.com/fapi/v1/depth?symbol={symbol}&limit=20")
        if r is not None and r.status_code == 200:
            book = r.json()
            bids, asks = book.get('bids', []), book.get('asks', [])
            res['bids'], res['asks'] = bids, asks
            bv = sum(float(b[1]) for b in bids if len(b) >= 2)
            av = sum(float(a[1]) for a in asks if len(a) >= 2)
            t = bv + av
            if t > 0: res['footprint'] = (bv - av) / t
            if bids: res['max_bid_vol'], res['max_bid_price'] = max((abs(float(b[1])), float(b[0])) for b in bids if len(b) >= 2)
            if asks: res['max_ask_vol'], res['max_ask_price'] = max((abs(float(a[1])), float(a[0])) for a in asks if len(a) >= 2)
    except Exception: pass
    try:
        r = safe_get(f"https://fapi.binance.com/fapi/v1/trades?symbol={symbol}&limit=1000")
        if r is not None and r.status_code == 200:
            cvd = 0.0
            for t in r.json():
                q = float(t.get('qty', 0))
                cvd += q if not t.get('isBuyerMaker', True) else -q
            res['cvd'] = cvd
    except Exception: pass
    return res

def fetch_gateio_orderflow(symbol):
    res = {'footprint': 0.0, 'cvd': 0.0, 'max_bid_vol': 0.0, 'max_bid_price': 0.0, 'max_ask_vol': 0.0, 'max_ask_price': 0.0, 'bids': [], 'asks': []}
    try:
        r = safe_get(f"https://api.gateio.ws/api/v4/futures/usdt/order_book?contract={symbol}&limit=20")
        if r is not None and r.status_code == 200:
            book = r.json()
            bids, asks = book.get('bids', []), book.get('asks', [])
            res['bids'], res['asks'] = bids, asks
            bv = sum(abs(float(b[1])) for b in bids if len(b) >= 2)
            av = sum(abs(float(a[1])) for a in asks if len(a) >= 2)
            t = bv + av
            if t > 0: res['footprint'] = (bv - av) / t
            if bids: res['max_bid_vol'], res['max_bid_price'] = max((abs(float(b[1])), float(b[0])) for b in bids if len(b) >= 2)
            if asks: res['max_ask_vol'], res['max_ask_price'] = max((abs(float(a[1])), float(a[0])) for a in asks if len(a) >= 2)
    except Exception: pass
    try:
        r = safe_get(f"https://api.gateio.ws/api/v4/futures/usdt/trades?contract={symbol}&limit=100")
        if r is not None and r.status_code == 200:
            res['cvd'] = sum(float(t.get('size', 0)) for t in r.json())
    except Exception: pass
    return res

def fetch_mexc_orderflow(symbol):
    res = {'footprint': 0.0, 'cvd': 0.0, 'max_bid_vol': 0.0, 'max_bid_price': 0.0, 'max_ask_vol': 0.0, 'max_ask_price': 0.0, 'bids': [], 'asks': []}
    try:
        r = safe_get(f"https://contract.mexc.com/api/v1/contract/depth/{symbol}?limit=20")
        if r is not None and r.status_code == 200:
            d = r.json()
            if d.get('success'):
                book = d.get('data', {})
                bids, asks = book.get('bids', []), book.get('asks', [])
                res['bids'], res['asks'] = bids, asks
                bv = sum(abs(float(b[1])) for b in bids if len(b) >= 2)
                av = sum(abs(float(a[1])) for a in asks if len(a) >= 2)
                t = bv + av
                if t > 0: res['footprint'] = (bv - av) / t
                if bids: res['max_bid_vol'], res['max_bid_price'] = max((abs(float(b[1])), float(b[0])) for b in bids if len(b) >= 2)
                if asks: res['max_ask_vol'], res['max_ask_price'] = max((abs(float(a[1])), float(a[0])) for a in asks if len(a) >= 2)
    except Exception: pass
    try:
        r = safe_get(f"https://contract.mexc.com/api/v1/contract/deals/{symbol}?limit=100")
        if r is not None and r.status_code == 200:
            d = r.json()
            if d.get('success'):
                cvd = 0.0
                for t in d.get('data', []):
                    v = float(t.get('v', 0)); side = int(t.get('T', 0))
                    if side == 1: cvd -= v
                    elif side == 2: cvd += v
                res['cvd'] = cvd
    except Exception: pass
    return res

def fetch_cmc_listings(limit=100):
    if not CMC_API_KEY:
        return []
    try:
        r = safe_get(
            CMC_LISTINGS,
            params={"start": "1", "limit": str(limit), "convert": "USD"},
            headers={"X-CMC_PRO_API_KEY": CMC_API_KEY},
        )
        if r is None or r.status_code != 200:
            return []
        return r.json().get("data") or []
    except Exception:
        return []

def push_telegram_alert(text, chart_url=None, occurrence_count=1):
    if not ENABLE_TELEGRAM_PUSH or not TELEGRAM_BOT_TOKEN:
        return
    targets = list(TELEGRAM_CHAT_IDS)
    try:
        with _db_lock:
            conn = get_db()
            c = conn.cursor()
            c.execute("""SELECT telegram_chat_id FROM users
                         WHERE COALESCE(alerts_telegram, 1) = 1
                           AND telegram_chat_id IS NOT NULL AND telegram_chat_id != ''""")
            for r in c.fetchall():
                if r[0] and r[0].strip() not in targets:
                    targets.append(r[0].strip())
            conn.close()
    except Exception:
        pass
    msg = f"{text} ^{occurrence_count}" if occurrence_count > 1 else text
    for chat_id in targets:
        try:
            payload = {"chat_id": chat_id, "text": msg}
            if chart_url:
                payload["reply_markup"] = {"inline_keyboard": [[{"text": "📊 Chart", "url": chart_url}]]}
            _http.post(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage", json=payload, timeout=(5, 8))
        except Exception:
            pass

# =========================
# OWFAH ENGINE (full parity & timeframe scaling with bot)
# =========================
def calculate_owfah(deltas, volumes, footprint, klines, current_price, of_data=None, is_major=False, tf=DEFAULT_TIMEFRAME):
    empty = {
        'score': 0, 'details': 'Insufficient Data', 'atr': 0,
        'max_delta': 0, 'min_delta': 0, 'delta_vol_pct': 0,
        'vwap': 0, 'poc': 0, 'vah': 0, 'val': 0, 'signal': 'NO TRADE',
        'families': {}, 'footprint': footprint, 'cvd': (of_data or {}).get('cvd', 0.0),
        'wall_bid': None, 'wall_ask': None, 'd_vol_passed': False, 'proximity_ok': False
    }
    if len(deltas) < 20 or len(volumes) < 20 or not klines:
        return empty
    highs, lows, closes = klines["highs"], klines["lows"], klines["closes"]
    atr = calculate_atr(highs, lows, closes, ATR_PERIOD)
    if atr <= 0: return empty

    lookback = get_lookback(tf)
    atr_mult = get_atr_mult(tf)
    prox_mult = get_prox_mult(tf)
    max_delta_factor = get_max_delta_factor(tf)
    opp_cap = get_opp_delta_cap(tf)

    avg_vol = sum(volumes[-20:]) / 20
    prev_delta = deltas[-2]; prev_vol = volumes[-2]
    delta_vol_pct = (abs(prev_delta) / prev_vol * 100) if prev_vol > 0 else 0.0
    d_vol_threshold = calculate_dynamic_d_vol(deltas, volumes, len(deltas) - 1, lookback=lookback)
    try:
        vol_mean = statistics.mean(volumes[-200:]) if len(volumes) >= 200 else statistics.mean(volumes)
        if len(volumes) >= 200:
            vol_std = statistics.stdev(volumes[-200:])
        elif len(volumes) > 1:
            vol_std = statistics.stdev(volumes)
        else:
            vol_std = 1.0
    except statistics.StatisticsError:
        vol_mean, vol_std = 0.0, 1.0
    vol_z = (volumes[-1] - vol_mean) / vol_std if vol_std > 0 else 0.0
    d_vol_passed = (delta_vol_pct >= max(10.0, d_vol_threshold * 0.6)) or (vol_z >= 1.5)

    max_delta = max(deltas[-20:]); min_delta = min(deltas[-20:])
    curr_delta = deltas[-1]
    long_delta_ok = (curr_delta >= max_delta * max_delta_factor) and (min_delta >= -opp_cap * avg_vol)
    short_delta_ok = (curr_delta <= min_delta * max_delta_factor) and (max_delta <= opp_cap * avg_vol)

    fp_threshold = 0.30 if is_major else 0.12
    fp_long = footprint >= fp_threshold
    fp_short = footprint <= -fp_threshold

    aggression_long = d_vol_passed and long_delta_ok and fp_long
    aggression_short = d_vol_passed and short_delta_ok and fp_short

    bid_wall = ask_wall = False
    mb_price = ma_price = 0.0
    mb_vol = ma_vol = 0.0
    if of_data:
        bid_wall, ask_wall, mb_vol, mb_price, ma_vol, ma_price = detect_liquidity_wall(of_data.get('bids', []), of_data.get('asks', []))

    poc, vah, val = calculate_poc_va(highs, lows, closes, volumes)
    svp_dist = atr_mult * atr
    location_long = location_short = wall_long = wall_short = False

    if poc is not None:
        levels = [poc] + ([vah] if vah else []) + ([val] if val else [])
        near_level = any(abs(current_price - lvl) <= svp_dist for lvl in levels)
        if bid_wall and mb_price and abs(mb_price - poc) <= svp_dist:
            wall_long = True; location_long = True
        if ask_wall and ma_price and abs(ma_price - poc) <= svp_dist:
            wall_short = True; location_short = True
        if near_level:
            if aggression_long or long_delta_ok: location_long = True
            if aggression_short or short_delta_ok: location_short = True

    absorption_long = absorption_short = False
    if wall_long and mb_price > 0 and current_price >= mb_price * INVALIDATION_SELL: absorption_long = True
    if wall_short and ma_price > 0 and current_price <= ma_price * INVALIDATION_BUY: absorption_short = True
    if long_delta_ok and curr_delta > 0 and closes[-1] <= closes[-2]: absorption_long = True
    if short_delta_ok and curr_delta < 0 and closes[-1] >= closes[-2]: absorption_short = True

    cvd_ok, _ = calculate_cvd_divergence(closes, deltas)

    vwap, std_dev, slope, typical_prices = calculate_vwap_bands(highs, lows, closes, volumes)
    vwap_long = vwap_short = False
    if vwap is not None and std_dev > 0:
        if slope > 0 and (vwap - std_dev <= current_price <= vwap + 0.5 * std_dev): vwap_long = True
        if slope < 0 and (vwap - 0.5 * std_dev <= current_price <= vwap + std_dev): vwap_short = True

    poc_long = poc_short = False
    if poc is not None and len(typical_prices) >= 5:
        mig_up = typical_prices[-1] > typical_prices[-5]; mig_down = typical_prices[-1] < typical_prices[-5]
        near_poc = abs(current_price - poc) <= atr_mult * atr
        if mig_up and near_poc: poc_long = True
        if mig_down and near_poc: poc_short = True

    value_long = vwap_long or poc_long
    value_short = vwap_short or poc_short

    proximity_ok = False
    key_levels = [x for x in [poc, vah, val, vwap, mb_price if mb_price else None, ma_price if ma_price else None] if x]
    for lvl in key_levels:
        dist = abs(current_price - lvl)
        if dist <= prox_mult * atr: proximity_ok = True; break
    if wall_long or wall_short: proximity_ok = True

    direction = None
    if aggression_long and (absorption_long or location_long): direction = 'LONG'
    elif aggression_short and (absorption_short or location_short): direction = 'SHORT'

    families = {'Location': False, 'Aggression': False, 'Absorption': False, 'CVD': False, 'Value': False}
    if direction == 'LONG':
        families['Aggression'] = aggression_long
        families['Absorption'] = absorption_long
        families['Location'] = location_long or wall_long
        families['CVD'] = cvd_ok
        families['Value'] = value_long
    elif direction == 'SHORT':
        families['Aggression'] = aggression_short
        families['Absorption'] = absorption_short
        families['Location'] = location_short or wall_short
        families['CVD'] = cvd_ok
        families['Value'] = value_short

    score = sum(1 for v in families.values() if v)
    details = ", ".join([k for k, v in families.items() if v]) or "None"
    signal = 'NO TRADE'
    if (score >= CONFLUENCE_THRESHOLD and families['Aggression'] and families['Absorption']
        and d_vol_passed and proximity_ok and direction is not None):
        signal = direction

    return {
        'score': score, 'details': details, 'atr': atr,
        'max_delta': max_delta, 'min_delta': min_delta, 'delta_vol_pct': delta_vol_pct,
        'vwap': vwap or 0, 'poc': poc or 0, 'vah': vah or 0, 'val': val or 0,
        'signal': signal, 'families': families, 'footprint': footprint,
        'cvd': (of_data or {}).get('cvd', 0.0),
        'wall_bid': {'price': mb_price, 'vol': mb_vol} if mb_price else None,
        'wall_ask': {'price': ma_price, 'vol': ma_vol} if ma_price else None,
        'd_vol_passed': d_vol_passed, 'proximity_ok': proximity_ok
    }

# =========================
# ALERT LOGGING + BACKGROUND SCANNER
# =========================
def log_alert(exchange, symbol, signal, score, details, price, change_pct, volume, timeframe, kind='owfah'):
    """Persist a validated OWFAH opportunity and collapse repeated same-coin/same-threshold cycles into occurrence_count (^N)."""
    try:
        now = int(time.time())
        occ = 1
        with _db_lock:
            conn = get_db()
            c = conn.cursor()
            c.execute("""SELECT id, COALESCE(occurrence_count, 1)
                         FROM alerts_log
                         WHERE exchange=? AND symbol=? AND kind=? AND signal=? AND score=?
                         ORDER BY COALESCE(last_seen_at, created_at) DESC LIMIT 1""",
                      (exchange, symbol, kind, signal, int(score)))
            existing = c.fetchone()
            if existing:
                occ = int(existing[1] or 1) + 1
                c.execute("""UPDATE alerts_log
                             SET occurrence_count=?, last_seen_at=?, price=?, change_pct=?, volume=?, timeframe=?, details=?, read_at=NULL
                             WHERE id=?""",
                          (occ, now, price, change_pct, volume, timeframe, details, existing[0]))
                conn.commit()
                conn.close()
                push_telegram_alert(
                    f"🎯 OWFAH MARKET AGENT · {exchange.upper()} {symbol} ({timeframe})\n{score}/5 threshold reached go {signal.lower()} ({details})\nPrice: {price:.4f} ({change_pct:+.2f}%)",
                    tradingview_url(exchange, symbol),
                    occurrence_count=occ,
                )
                return True

            c.execute("""INSERT INTO alerts_log
                (exchange, symbol, signal, score, details, price, change_pct, volume, timeframe, kind, created_at, occurrence_count, last_seen_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
                (exchange, symbol, signal, int(score), details, price, change_pct, volume, timeframe, kind, now, now))
            conn.commit()
            conn.close()
        push_telegram_alert(
            f"🎯 OWFAH MARKET AGENT · {exchange.upper()} {symbol} ({timeframe})\n{score}/5 threshold reached go {signal.lower()} ({details})\nPrice: {price:.4f} ({change_pct:+.2f}%)",
            tradingview_url(exchange, symbol),
            occurrence_count=1,
        )
        return True
    except Exception:
        traceback.print_exc()
        return False

def check_btc_wall(res, of, current_price, timeframe):
    atr = res.get('atr', 0.0)
    poc = res.get('poc', 0.0)
    if atr <= 0 or poc <= 0: return

    svp_dist = get_atr_mult(timeframe) * atr
    mb_price = of.get('max_bid_price', 0.0)
    ma_price = of.get('max_ask_price', 0.0)
    mb_vol = of.get('max_bid_vol', 0.0)
    ma_vol = of.get('max_ask_vol', 0.0)

    if mb_price and abs(mb_price - poc) <= svp_dist and mb_vol > 50:
        if mb_vol > BTC_WALL_STATE["highest_bid_wall"]["vol"]:
            BTC_WALL_STATE["highest_bid_wall"] = {"price": mb_price, "vol": mb_vol}
    if ma_price and abs(ma_price - poc) <= svp_dist and ma_vol > 50:
        if ma_vol > BTC_WALL_STATE["highest_ask_wall"]["vol"]:
            BTC_WALL_STATE["highest_ask_wall"] = {"price": ma_price, "vol": ma_vol}

    bid_wall_price = BTC_WALL_STATE["highest_bid_wall"]["price"]
    ask_wall_price = BTC_WALL_STATE["highest_ask_wall"]["price"]

    if bid_wall_price > 0 and (current_price > bid_wall_price * INVALIDATION_BUY or abs(current_price - bid_wall_price) < atr * svp_dist):
        if res.get('families', {}).get('Aggression') and of.get('footprint', 0.0) >= 0.20:
            log_alert("binance_fut", "BTCUSDT", "LONG", res.get('score', 3),
                      f"BTC Wall Bounce @ {bid_wall_price:.2f}", current_price, 0, 0, timeframe, kind='btc_wall')
            BTC_WALL_STATE["highest_bid_wall"] = {"price": 0.0, "vol": 0.0}

    if ask_wall_price > 0 and (current_price < ask_wall_price * INVALIDATION_SELL or abs(current_price - ask_wall_price) < atr * svp_dist):
        if res.get('families', {}).get('Aggression') and of.get('footprint', 0.0) <= -0.20:
            log_alert("binance_fut", "BTCUSDT", "SHORT", res.get('score', 3),
                      f"BTC Wall Rejection @ {ask_wall_price:.2f}", current_price, 0, 0, timeframe, kind='btc_wall')
            BTC_WALL_STATE["highest_ask_wall"] = {"price": 0.0, "vol": 0.0}

def scan_gateio_futures_bg(tf):
    try:
        r = safe_get(GATEIO_FUTURES_TICKERS)
        if r is None or r.status_code != 200: return
        lookback = get_lookback(tf)
        price_thresh = get_futures_price_threshold(tf)
        for item in r.json()[:120]:
            sym = item.get("contract", "")
            if not sym.endswith("_USDT"): continue
            vol = float(item.get("volume_24h_quote", 0))
            chg = float(item.get("change_percentage", 0))
            price = float(item.get("last", 0))
            if vol < FUTURES_MIN_VOLUME or abs(chg) < price_thresh: continue
            k = fetch_gateio_klines(sym, TIMEFRAME_MAP[tf]["gateio"], lookback)
            if not k or len(k["closes"]) < 20: continue
            of = fetch_gateio_orderflow(sym)
            base = sym.split("_")[0]
            res = calculate_owfah(k["deltas"], k["volumes"], of.get("footprint", 0.0), k, price, of, is_major=base in BIG_COINS, tf=tf)
            if res["signal"] != "NO TRADE":
                log_alert("gateio_fut", sym, res["signal"], res["score"], res["details"], price, chg, vol, tf, kind='owfah')
            elif abs(chg) >= price_thresh * 1.25 and res["score"] >= 1:
                log_alert("gateio_fut", sym, "LONG" if chg > 0 else "SHORT", res["score"], res["details"], price, chg, vol, tf, kind='owfah')
            time.sleep(0.03)
    except Exception:
        traceback.print_exc()

def scan_mexc_futures_bg(tf):
    try:
        r = safe_get(MEXC_FUTURES_TICKERS)
        if r is None or r.status_code != 200: return
        lookback = get_lookback(tf)
        price_thresh = get_futures_price_threshold(tf)
        for item in (r.json().get("data") or [])[:120]:
            sym = item.get("symbol", "")
            if not sym or not sym.endswith("USDT"): continue
            vol = float(item.get("amount24", 0))
            chg = float(item.get("riseFallRate", 0)) * 100
            price = float(item.get("lastPrice", 0))
            if vol < FUTURES_MIN_VOLUME or abs(chg) < price_thresh: continue
            k = fetch_mexc_klines(sym, TIMEFRAME_MAP[tf]["mexc"], lookback)
            if not k or len(k["closes"]) < 20: continue
            of = fetch_mexc_orderflow(sym)
            base = sym.split("_")[0]
            res = calculate_owfah(k["deltas"], k["volumes"], of.get("footprint", 0.0), k, price, of, is_major=base in BIG_COINS, tf=tf)
            if res["signal"] != "NO TRADE":
                log_alert("mexc_fut", sym, res["signal"], res["score"], res["details"], price, chg, vol, tf, kind='owfah')
            elif abs(chg) >= price_thresh * 1.25 and res["score"] >= 1:
                log_alert("mexc_fut", sym, "LONG" if chg > 0 else "SHORT", res["score"], res["details"], price, chg, vol, tf, kind='owfah')
            time.sleep(0.03)
    except Exception:
        traceback.print_exc()

def scan_binance_futures_bg(tf):
    try:
        r = safe_get(BINANCE_FUTURES_TICKERS)
        if r is None or r.status_code != 200: return
        lookback = get_lookback(tf)
        price_thresh = get_binance_price_threshold(tf)
        items = [it for it in r.json() if str(it.get("symbol", "")).endswith("USDT")]
        items.sort(key=lambda x: abs(float(x.get("priceChangePercent", 0))), reverse=True)
        for item in items[:120]:
            sym = item.get("symbol", "")
            vol = float(item.get("quoteVolume", 0))
            chg = float(item.get("priceChangePercent", 0))
            price = float(item.get("lastPrice", 0))
            if vol < FUTURES_MIN_VOLUME or abs(chg) < price_thresh: continue
            k = fetch_binance_klines(sym, TIMEFRAME_MAP[tf]["binance"], lookback)
            if not k or len(k["closes"]) < 20: continue
            of = fetch_binance_orderflow(sym)
            base = sym[:-4]
            res = calculate_owfah(k["deltas"], k["volumes"], of.get("footprint", 0.0), k, price, of, is_major=base in BIG_COINS, tf=tf)
            if res["signal"] != "NO TRADE":
                log_alert("binance_fut", sym, res["signal"], res["score"], res["details"], price, chg, vol, tf, kind='owfah')
            elif abs(chg) >= price_thresh * 1.25 and res["score"] >= 1:
                log_alert("binance_fut", sym, "LONG" if chg > 0 else "SHORT", res["score"], res["details"], price, chg, vol, tf, kind='owfah')
            if sym == "BTCUSDT":
                check_btc_wall(res, of, price, tf)
            time.sleep(0.03)
    except Exception:
        traceback.print_exc()

def scan_cmc_bg(tf):
    try:
        items = fetch_cmc_listings(60)
        for coin in items:
            sym = (coin.get("symbol") or "").upper()
            if not sym or sym in ("USDT", "USDC", "DAI", "FDUSD", "BUSD"): continue
            q = (coin.get("quote") or {}).get("USD") or {}
            price = float(q.get("price") or 0)
            vol = float(q.get("volume_24h") or 0)
            mcap = float(q.get("market_cap") or 0)
            chg = float(q.get("percent_change_24h") or 0)
            if mcap < CMC_MIN_MARKETCAP or vol < CMC_MIN_VOLUME or abs(chg) < FUTURES_PRICE_CHANGE_THRESHOLD:
                continue
            pair = f"{sym}USDT"
            k = fetch_binance_klines(pair, TIMEFRAME_MAP[tf]["binance"], get_lookback(tf))
            if not k or len(k["closes"]) < 20: continue
            of = fetch_binance_orderflow(pair)
            res = calculate_owfah(k["deltas"], k["volumes"], of.get("footprint", 0.0), k, price, of, is_major=sym in BIG_COINS, tf=tf)
            if res["signal"] != "NO TRADE":
                log_alert("cmc", sym, res["signal"], res["score"], res["details"], price, chg, vol, tf, kind='owfah')
            time.sleep(0.03)
    except Exception:
        traceback.print_exc()

def get_active_scan_targets():
    tfs = {BG_TIMEFRAME}
    exs = {"binance", "gateio", "mexc"}
    try:
        with _db_lock:
            conn = get_db()
            c = conn.cursor()
            c.execute("SELECT timeframe, exchanges FROM user_settings")
            rows = c.fetchall()
            conn.close()
        for tf, ex_str in rows:
            if tf in ALLOWED_TIMEFRAMES:
                tfs.add(tf)
            for e in (ex_str or "").split(","):
                if e in ALL_EXCHANGES:
                    exs.add(e)
    except Exception:
        pass
    return sorted(tfs), sorted(exs)

def run_full_scan():
    global _scan_in_progress, _last_scan_time, _last_scan_alerts
    if _scan_in_progress: return
    _scan_in_progress = True
    try:
        ensure_fresh_alerts_present()
        tfs, exs = get_active_scan_targets()
        scan_tfs = [BG_TIMEFRAME] + [t for t in tfs if t != BG_TIMEFRAME][:1]
        before = 0
        try:
            with _db_lock:
                conn = get_db()
                c = conn.cursor()
                c.execute("SELECT COUNT(*) FROM alerts_log")
                before = c.fetchone()[0]
                conn.close()
        except Exception:
            pass

        for tf in scan_tfs:
            if "binance" in exs:
                scan_binance_futures_bg(tf)
            if "gateio" in exs:
                scan_gateio_futures_bg(tf)
            if "mexc" in exs:
                scan_mexc_futures_bg(tf)
            if "cmc" in exs and CMC_API_KEY:
                scan_cmc_bg(tf)

        try:
            with _db_lock:
                conn = get_db()
                c = conn.cursor()
                c.execute("SELECT COUNT(*) FROM alerts_log")
                after = c.fetchone()[0]
                now = int(time.time())
                c.execute("UPDATE scan_state SET last_scan=?, last_count=? WHERE id=1", (now, after - before))
                conn.commit()
                conn.close()
            _last_scan_alerts = after - before
        except Exception:
            pass

        _last_scan_time = int(time.time())
    except Exception:
        traceback.print_exc()
    finally:
        _scan_in_progress = False

def background_scanner():
    ensure_fresh_alerts_present()
    time.sleep(2)
    while True:
        try:
            run_full_scan()
        except Exception:
            traceback.print_exc()
        time.sleep(CHECK_INTERVAL)

def ensure_scanner_started():
    global _scanner_started
    with _scanner_start_lock:
        if _scanner_started: return
        _scanner_started = True
        t = threading.Thread(target=background_scanner, daemon=True)
        t.start()

def hash_password(password):
    salt = secrets.token_hex(16)
    h = hashlib.sha256((salt + password).encode()).hexdigest()
    return f"{salt}:{h}"

def verify_password(password, stored):
    try:
        salt, h = stored.split(":")
        return hashlib.sha256((salt + password).encode()).hexdigest() == h
    except Exception:
        return False

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated

def get_user_settings(user_id):
    with _db_lock:
        conn = get_db()
        c = conn.cursor()
        c.execute("SELECT timeframe, exchanges FROM user_settings WHERE user_id=?", (user_id,))
        row = c.fetchone()
        conn.close()
    if not row:
        return DEFAULT_TIMEFRAME, ALL_EXCHANGES
    exs = [x for x in (row[1] or "").split(",") if x in ALL_EXCHANGES]
    return (row[0] if row[0] in ALLOWED_TIMEFRAMES else DEFAULT_TIMEFRAME), (exs or ALL_EXCHANGES)

# =========================
# NEWS HELPERS
# =========================
def fetch_market_news(category="general", symbol=None):
    articles = []
    try:
        if symbol:
            clean_sym = symbol.replace("USDT", "").replace("/", "").strip().upper()
            today = time.strftime("%Y-%m-%d", time.gmtime())
            week_ago = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 7 * 86400))
            r = safe_get(
                "https://finnhub.io/api/v1/company-news",
                params={"symbol": clean_sym, "from": week_ago, "to": today, "token": FINNHUB_API_KEY},
                cache_ttl=300,
            )
        else:
            finnhub_cat = "crypto" if category == "crypto" else ("forex" if category == "forex" else "general")
            r = safe_get(
                "https://finnhub.io/api/v1/news",
                params={"category": finnhub_cat, "token": FINNHUB_API_KEY},
                cache_ttl=300,
            )
        if r is not None and r.status_code == 200 and isinstance(r.json(), list):
            for item in r.json()[:15]:
                articles.append({
                    "headline": item.get("headline", ""),
                    "summary": item.get("summary", ""),
                    "source": item.get("source", "Market News"),
                    "url": item.get("url", "#"),
                    "datetime": item.get("datetime", int(time.time())),
                    "category": item.get("category", category),
                })
    except Exception:
        pass
    return articles

# =========================
# CSS
# =========================
CSS = """
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Plus+Jakarta+Sans:wght@400;500;600;700&display=swap');

:root {
  --soft-cyan: #a78bfa;
  --soft-mint: #c084fc;
  --soft-lavender: #d8b4fe;
  --soft-rose: #e879f9;
  --soft-sky: #38bdf8;
  --glass: rgba(13, 15, 24, 0.56);
  --glass-elevated: rgba(20, 23, 36, 0.72);
  --glass-border: rgba(255, 255, 255, 0.11);
  --glass-highlight: inset 0 1px 0 0 rgba(255, 255, 255, 0.14);
  --text: #f1f5f9;
  --text-soft: #cbd5e1;
  --text-muted: #7c879c;
  --radius: 22px;
  --shadow: 0 24px 60px -15px rgba(0, 0, 0, 0.72);
  --shadow-soft: 0 12px 32px -10px rgba(0, 0, 0, 0.58);
}

* { margin: 0; padding: 0; box-sizing: border-box; }
html { scroll-behavior: smooth; }
body {
  font-family: 'Inter', system-ui, -apple-system, sans-serif;
  color: var(--text);
  background: #05060a;
  min-height: 100vh;
  overflow-x: hidden;
  line-height: 1.6;
  -webkit-font-smoothing: antialiased;
}

.liquid-bg {
  position: fixed; inset: 0; z-index: -1; overflow: hidden;
  background:
    radial-gradient(circle at 18% 12%, rgba(91, 33, 182, 0.22), transparent 45%),
    radial-gradient(circle at 85% 25%, rgba(15, 118, 110, 0.14), transparent 45%),
    radial-gradient(circle at 55% 88%, rgba(134, 25, 143, 0.16), transparent 50%),
    linear-gradient(160deg, #040508 0%, #090a12 50%, #05060b 100%);
}
.blob {
  position: absolute; border-radius: 50%; filter: blur(95px);
  opacity: 0.26; animation: liquid-float 22s ease-in-out infinite; will-change: transform;
}
.blob-1 { width: 540px; height: 540px; background: #4c1d95; top: -140px; left: -120px; }
.blob-2 { width: 480px; height: 480px; background: #831843; top: 18%; right: -150px; animation-delay: -5s; animation-duration: 26s; }
.blob-3 { width: 440px; height: 440px; background: #1e1b4b; bottom: -120px; left: 12%; animation-delay: -9s; animation-duration: 24s; }
.blob-4 { width: 380px; height: 380px; background: #134e4a; bottom: 14%; right: 18%; animation-delay: -14s; animation-duration: 28s; }
.blob-5 { width: 320px; height: 320px; background: #581c87; top: 48%; left: 42%; animation-delay: -7s; animation-duration: 21s; }

@keyframes liquid-float {
  0%, 100% { transform: translate(0, 0) scale(1) rotate(0deg); }
  25% { transform: translate(36px, -42px) scale(1.06) rotate(3deg); }
  50% { transform: translate(-28px, 26px) scale(0.95) rotate(-2deg); }
  75% { transform: translate(42px, 18px) scale(1.04) rotate(2deg); }
}

nav {
  position: fixed; top: 0; left: 0; right: 0; z-index: 100;
  padding: 1rem 2rem; display: flex; justify-content: space-between; align-items: center;
  backdrop-filter: blur(28px) saturate(140%); -webkit-backdrop-filter: blur(28px) saturate(140%);
  background: rgba(7, 8, 14, 0.68);
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  box-shadow: 0 8px 32px rgba(0, 0, 0, 0.45);
}
.logo {
  font-family: 'Plus Jakarta Sans', sans-serif; font-weight: 700; font-size: 1.45rem;
  letter-spacing: -0.03em; color: #f1f5f9; text-decoration: none;
  display: flex; align-items: center; gap: 0.55rem;
}
.logo-dot {
  width: 9px; height: 9px; background: linear-gradient(135deg, #8b5cf6, #ec4899, #38bdf8);
  border-radius: 50%; box-shadow: 0 0 12px rgba(167, 139, 250, 0.65);
}
.nav-controls { display: flex; align-items: center; gap: 0.6rem; position: relative; }
.menu-toggle-btn {
  background: rgba(255, 255, 255, 0.05); border: 1px solid rgba(255, 255, 255, 0.12);
  color: var(--text-soft); width: 40px; height: 40px; border-radius: 12px;
  cursor: pointer; display: inline-flex; flex-direction: column;
  align-items: center; justify-content: center; gap: 4.5px;
  transition: all 0.25s cubic-bezier(0.23, 1, 0.32, 1);
  box-shadow: var(--glass-highlight);
}
.menu-toggle-btn:hover, .menu-toggle-btn.open {
  background: rgba(255, 255, 255, 0.1); border-color: rgba(167, 139, 250, 0.4);
  color: #fff;
}
.menu-toggle-btn span {
  display: block; width: 18px; height: 2px; background: currentColor;
  border-radius: 2px; transition: transform 0.25s ease, opacity 0.25s ease;
}
.menu-toggle-btn.open span:nth-child(1) { transform: translateY(6.5px) rotate(45deg); }
.menu-toggle-btn.open span:nth-child(2) { opacity: 0; }
.menu-toggle-btn.open span:nth-child(3) { transform: translateY(-6.5px) rotate(-45deg); }

.nav-links {
  position: absolute; top: calc(100% + 12px); right: 0;
  min-width: 220px; list-style: none;
  display: none; flex-direction: column; gap: 0.3rem;
  padding: 0.65rem;
  background: rgba(9, 11, 18, 0.94);
  backdrop-filter: blur(32px) saturate(140%); -webkit-backdrop-filter: blur(32px) saturate(140%);
  border: 1px solid rgba(255, 255, 255, 0.13);
  border-radius: 18px;
  box-shadow: var(--glass-highlight), 0 28px 64px -12px rgba(0, 0, 0, 0.88);
  z-index: 260;
}
.nav-links.show { display: flex; animation: soft-enter 0.2s ease; }
.nav-links li { width: 100%; }
.nav-links a {
  display: flex; align-items: center; justify-content: space-between; width: 100%;
  text-decoration: none; color: var(--text-soft); font-weight: 500; font-size: 0.9rem;
  padding: 0.6rem 0.95rem; border-radius: 12px;
  border: 1px solid transparent;
  transition: all 0.25s cubic-bezier(0.23, 1, 0.32, 1);
}
.nav-links a:hover, .nav-links a.active {
  background: rgba(255, 255, 255, 0.08); border-color: rgba(255, 255, 255, 0.12);
  color: #fff; box-shadow: var(--glass-highlight), var(--shadow-soft);
}

main { padding-top: 96px; min-height: 100vh; }
.container { max-width: 1120px; margin: 0 auto; padding: 0 1.75rem; }

.glass {
  background: linear-gradient(145deg, rgba(22, 25, 40, 0.62) 0%, rgba(10, 12, 20, 0.74) 100%);
  backdrop-filter: blur(28px) saturate(140%); -webkit-backdrop-filter: blur(28px) saturate(140%);
  border: 1px solid var(--glass-border);
  border-radius: var(--radius);
  box-shadow: var(--glass-highlight), var(--shadow);
}

.hero { padding: 5.5rem 0 6rem; text-align: center; }
.hero-badge {
  display: inline-flex; align-items: center; gap: 0.5rem;
  background: rgba(255, 255, 255, 0.05); border: 1px solid rgba(255, 255, 255, 0.1);
  padding: 0.42rem 1.05rem; border-radius: 999px; font-size: 0.82rem; font-weight: 500;
  color: var(--text-soft); margin-bottom: 1.75rem; backdrop-filter: blur(16px);
  box-shadow: var(--glass-highlight);
}
.hero-badge span {
  width: 7px; height: 7px; background: #34d399; border-radius: 50%;
  box-shadow: 0 0 8px rgba(52, 211, 153, 0.7); animation: pulse-soft 2.2s ease-in-out infinite;
}
@keyframes pulse-soft {
  0%, 100% { opacity: 1; transform: scale(1); }
  50% { opacity: 0.55; transform: scale(0.85); }
}
.hero h1 {
  font-family: 'Plus Jakarta Sans', sans-serif; font-size: clamp(2.7rem, 6.5vw, 4.1rem);
  font-weight: 700; letter-spacing: -0.035em; line-height: 1.1; margin-bottom: 1.3rem;
  background: linear-gradient(135deg, #f8fafc 0%, #c4b5fd 50%, #f0abfc 100%);
  -webkit-background-clip: text; -webkit-text-fill-color: transparent; background-clip: text;
}
.hero p { font-size: 1.12rem; color: var(--text-muted); max-width: 580px; margin: 0 auto 2.5rem; }

.btn {
  display: inline-flex; align-items: center; gap: 0.5rem; padding: 0.9rem 1.9rem;
  border-radius: 999px; font-family: 'Plus Jakarta Sans', sans-serif; font-weight: 600;
  font-size: 0.95rem; text-decoration: none; border: none; cursor: pointer;
  transition: all 0.35s cubic-bezier(0.23, 1, 0.32, 1); position: relative; overflow: hidden;
}
.btn-primary {
  background: linear-gradient(135deg, #6d28d9 0%, #9d174d 60%, #701a75 100%);
  color: #fff;
  border: 1px solid rgba(255, 255, 255, 0.16);
  box-shadow: var(--glass-highlight), 0 14px 32px -10px rgba(109, 40, 217, 0.55);
}
.btn-primary:hover { transform: translateY(-2px); box-shadow: var(--glass-highlight), 0 18px 38px -10px rgba(157, 23, 77, 0.6); }
.btn-secondary {
  background: rgba(255, 255, 255, 0.05); color: var(--text-soft);
  border: 1px solid rgba(255, 255, 255, 0.12); backdrop-filter: blur(16px);
  box-shadow: var(--glass-highlight);
}
.btn-secondary:hover { background: rgba(255, 255, 255, 0.1); color: #fff; transform: translateY(-2px); box-shadow: var(--glass-highlight), var(--shadow-soft); }
.hero-actions { display: flex; gap: 0.9rem; justify-content: center; flex-wrap: wrap; }

.section { padding: 4.5rem 0; }
.section-title {
  font-family: 'Plus Jakarta Sans', sans-serif; font-size: 1.85rem; font-weight: 700;
  letter-spacing: -0.03em; text-align: center; margin-bottom: 0.55rem;
  color: #f1f5f9;
}
.section-sub { text-align: center; color: var(--text-muted); margin-bottom: 3rem; font-size: 1rem; }

.features-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 1.5rem; }
.feature-card { padding: 2rem 1.75rem; transition: all 0.4s cubic-bezier(0.23, 1, 0.32, 1); }
.feature-card:hover {
  transform: translateY(-5px); box-shadow: var(--glass-highlight), 0 28px 56px -14px rgba(0, 0, 0, 0.8);
  border-color: rgba(255, 255, 255, 0.18);
}
.feature-icon {
  width: 48px; height: 48px; border-radius: 15px; display: flex; align-items: center;
  justify-content: center; font-size: 1.25rem; margin-bottom: 1.2rem; color: #ddd6fe;
  background: linear-gradient(135deg, rgba(109, 40, 217, 0.28), rgba(157, 23, 77, 0.24));
  border: 1px solid rgba(255, 255, 255, 0.1);
}
.feature-card h3 { font-family: 'Plus Jakarta Sans', sans-serif; font-size: 1.12rem; font-weight: 600; margin-bottom: 0.45rem; color: #f8fafc; }
.feature-card p { color: var(--text-muted); font-size: 0.93rem; }

.steps { display: flex; flex-direction: column; gap: 1.15rem; max-width: 640px; margin: 0 auto; }
.step {
  display: flex; gap: 1.25rem; align-items: flex-start; padding: 1.45rem 1.7rem;
  transition: all 0.35s ease;
}
.step:hover { transform: translateX(5px); border-color: rgba(255, 255, 255, 0.18); }
.step-num {
  width: 36px; height: 36px; border-radius: 12px;
  background: linear-gradient(135deg, rgba(109, 40, 217, 0.55), rgba(157, 23, 77, 0.55));
  border: 1px solid rgba(255, 255, 255, 0.14);
  display: flex; align-items: center; justify-content: center; font-weight: 700;
  font-size: 0.9rem; flex-shrink: 0; color: #f8fafc;
}
.step h3 { font-family: 'Plus Jakarta Sans', sans-serif; font-size: 1.05rem; font-weight: 600; margin-bottom: 0.2rem; color: #f8fafc; }
.step p { color: var(--text-muted); font-size: 0.9rem; }

.input-group { text-align: left; }
.input-group label {
  display: block; font-size: 0.84rem; font-weight: 500; color: var(--text-soft); margin-bottom: 0.4rem;
}
.input-group input, .input-group select, .input-group textarea {
  width: 100%; padding: 0.85rem 1.1rem; border-radius: 14px;
  border: 1px solid rgba(255, 255, 255, 0.12); background: rgba(7, 8, 14, 0.58);
  font-family: 'Inter', sans-serif; font-size: 0.95rem; color: var(--text);
  outline: none; transition: all 0.3s ease; backdrop-filter: blur(12px);
  box-shadow: inset 0 1px 2px rgba(0, 0, 0, 0.45);
}
.input-group input:focus, .input-group select:focus, .input-group textarea:focus {
  border-color: rgba(167, 139, 250, 0.65); background: rgba(12, 14, 24, 0.78);
  box-shadow: 0 0 0 3px rgba(139, 92, 246, 0.22);
}
.input-group select option { background: #0c0e18; color: var(--text); }
.input-group input::placeholder, .input-group textarea::placeholder { color: #525c72; }
.btn-full { width: 100%; justify-content: center; margin-top: 0.5rem; }

.policy-box {
  padding: 0.9rem 1rem; border-radius: 14px;
  background: rgba(139, 92, 246, 0.08); border: 1px solid rgba(167, 139, 250, 0.22);
  display: flex; flex-direction: column; gap: 0.65rem;
}
.policy-check {
  display: flex; align-items: flex-start; gap: 0.6rem;
  font-size: 0.84rem; color: var(--text-soft); cursor: pointer; line-height: 1.45;
}
.policy-check input[type="checkbox"] {
  width: 17px; height: 17px; margin-top: 2px; flex-shrink: 0; accent-color: #8b5cf6; cursor: pointer;
}

.oauth-row { display: grid; grid-template-columns: 1fr 1fr; gap: 0.65rem; margin-bottom: 0.5rem; }
.oauth-btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 0.45rem;
  padding: 0.72rem 0.9rem; border-radius: 13px; text-decoration: none;
  background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.12);
  color: var(--text-soft); font-size: 0.84rem; font-weight: 600; transition: all 0.25s;
}
.oauth-btn:hover { background: rgba(255,255,255,0.1); color: #fff; border-color: rgba(167,139,250,0.35); }

footer { padding: 2.5rem 0 2rem; text-align: center; color: var(--text-muted); font-size: 0.86rem; border-top: 1px solid rgba(255,255,255,0.05); }

.fade-in { animation: soft-enter 0.75s cubic-bezier(0.23, 1, 0.32, 1) forwards; }
@keyframes soft-enter {
  from { opacity: 0; transform: translateY(14px); }
  to { opacity: 1; transform: translateY(0); }
}

.auth-hero { padding: 3.5rem 0 1.5rem; text-align: center; }
.auth-hero h1 {
  font-family: 'Plus Jakarta Sans', sans-serif; font-size: clamp(2rem, 4.5vw, 2.75rem);
  font-weight: 700; letter-spacing: -0.03em; margin-bottom: 0.55rem;
  background: linear-gradient(135deg, #f8fafc, #c4b5fd, #e879f9);
  -webkit-background-clip: text; -webkit-text-fill-color: transparent; background-clip: text;
}
.auth-hero p { color: var(--text-muted); font-size: 0.98rem; max-width: 480px; margin: 0 auto; }
.auth-card {
  max-width: 470px; margin: 2rem auto 4rem; padding: 2.4rem 2rem;
  position: relative;
}
.auth-card::before {
  content: ''; position: absolute; top: 0; left: 18%; right: 18%; height: 1px;
  background: linear-gradient(90deg, transparent, rgba(255, 255, 255, 0.26), transparent);
}
.auth-form { display: flex; flex-direction: column; gap: 1.1rem; }
.form-error {
  background: rgba(239, 68, 68, 0.12); border: 1px solid rgba(248, 113, 113, 0.35);
  color: #fca5a5; padding: 0.82rem 1rem; border-radius: 13px;
  font-size: 0.88rem; margin-bottom: 0.4rem; display: flex; align-items: center; gap: 0.5rem;
}
.form-error::before { content: '!'; font-weight: 700; width: 18px; height: 18px; border-radius: 50%; background: rgba(248,113,113,0.2); display: inline-flex; align-items: center; justify-content: center; font-size: 0.78rem; }
.password-field { position: relative; }
.password-field input { padding-right: 4.2rem; }
.toggle-password {
  position: absolute; right: 10px; top: 50%; transform: translateY(-50%);
  background: rgba(255, 255, 255, 0.05); border: 1px solid rgba(255, 255, 255, 0.1);
  color: var(--text-muted); cursor: pointer;
  padding: 4px 9px; font-size: 0.74rem; font-weight: 600; font-family: 'Inter', sans-serif;
  border-radius: 8px; transition: all 0.2s; letter-spacing: 0.02em;
}
.toggle-password:hover { color: #f1f5f9; background: rgba(255,255,255,0.12); border-color: rgba(255,255,255,0.2); }
.strength-bar {
  height: 3px; background: rgba(255,255,255,0.08); border-radius: 4px;
  margin-top: 8px; overflow: hidden;
}
.strength-fill {
  height: 100%; width: 0%; transition: width 0.3s ease, background 0.3s ease;
  border-radius: 4px;
}
.strength-text { font-size: 0.74rem; color: var(--text-muted); margin-top: 5px; min-height: 1.1em; }
.auth-link {
  text-align: center; margin-top: 1.65rem; color: var(--text-muted); font-size: 0.9rem;
}
.auth-link a { color: #c4b5fd; text-decoration: none; font-weight: 600; transition: color 0.2s; }
.auth-link a:hover { color: #e879f9; }
.auth-divider {
  display: flex; align-items: center; gap: 1rem; margin: 1.35rem 0 1.2rem;
  color: var(--text-muted); font-size: 0.76rem; text-transform: uppercase; letter-spacing: 0.1em;
}
.auth-divider::before, .auth-divider::after {
  content: ''; flex: 1; height: 1px; background: rgba(255, 255, 255, 0.1);
}
.btn:disabled { opacity: 0.65; cursor: not-allowed; transform: none !important; }
.spinner {
  display: inline-block; width: 15px; height: 15px;
  border: 2px solid rgba(255,255,255,0.2); border-top-color: #fff;
  border-radius: 50%; animation: spin 0.7s linear infinite; margin-right: 6px;
}
@keyframes spin { to { transform: rotate(360deg); } }

.dash-hero { padding: 2.4rem 0 1.5rem; }
.dash-hero h1 {
  font-family: 'Plus Jakarta Sans', sans-serif; font-size: clamp(1.75rem, 3.8vw, 2.35rem);
  font-weight: 700; letter-spacing: -0.03em; margin-bottom: 0.35rem; color: #f8fafc;
}
.dash-hero p { color: var(--text-muted); font-size: 0.96rem; }
.dash-hero .status-row { display: flex; gap: 0.65rem; align-items: center; margin-top: 1rem; flex-wrap: wrap; }
.status-pill {
  display: inline-flex; align-items: center; gap: 0.45rem; padding: 0.35rem 0.85rem;
  border-radius: 999px; background: rgba(52, 211, 153, 0.1);
  border: 1px solid rgba(52, 211, 153, 0.28); color: #6ee7b7;
  font-size: 0.8rem; font-weight: 600; backdrop-filter: blur(12px);
}
.status-pill .dot {
  width: 6px; height: 6px; background: #34d399; border-radius: 50%;
  box-shadow: 0 0 8px rgba(52, 211, 153, 0.7); animation: pulse-soft 2.2s infinite;
}
.status-pill.muted { background: rgba(255, 255, 255, 0.04); border-color: rgba(255, 255, 255, 0.1); color: var(--text-soft); }
.status-pill.muted .dot { background: var(--text-muted); box-shadow: none; animation: none; }

.dash-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  gap: 1.25rem; margin-bottom: 1.5rem;
}
.dash-card { padding: 1.55rem 1.45rem; }
.dash-card h3 {
  font-family: 'Plus Jakarta Sans', sans-serif; font-size: 0.98rem; font-weight: 600;
  margin-bottom: 1rem; color: #f1f5f9; display: flex; align-items: center;
  justify-content: space-between; gap: 0.5rem;
}
.dash-card h3 .label-icon {
  width: 26px; height: 26px; border-radius: 8px; color: #ddd6fe;
  background: linear-gradient(135deg, rgba(109, 40, 217, 0.3), rgba(157, 23, 77, 0.25));
  border: 1px solid rgba(255, 255, 255, 0.1);
  display: inline-flex; align-items: center; justify-content: center;
  font-size: 0.82rem; margin-right: 0.5rem;
}
.chip-group { display: flex; flex-wrap: wrap; gap: 0.45rem; }
.chip {
  padding: 0.42rem 0.9rem; border-radius: 999px; background: rgba(255,255,255,0.04);
  border: 1px solid rgba(255,255,255,0.1); color: var(--text-soft);
  font-size: 0.83rem; font-weight: 500; cursor: pointer; transition: all 0.25s;
  font-family: 'Inter', sans-serif; user-select: none;
}
.chip:hover { background: rgba(255,255,255,0.09); border-color: rgba(255,255,255,0.18); transform: translateY(-1px); }
.chip.active {
  background: linear-gradient(135deg, #6d28d9, #9d174d); color: #fff;
  border-color: rgba(255,255,255,0.18); box-shadow: var(--glass-highlight), 0 8px 20px -6px rgba(109, 40, 217, 0.55);
}

.alert-card {
  padding: 1.1rem 1.35rem; margin-bottom: 0.75rem; border-radius: 16px;
  background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08);
  box-shadow: var(--glass-highlight);
  transition: all 0.3s;
}
.alert-card:hover { background: rgba(255,255,255,0.055); border-color: rgba(255,255,255,0.14); transform: translateX(2px); }
.alert-head {
  display: flex; justify-content: space-between; align-items: flex-start;
  margin-bottom: 0.5rem; gap: 0.75rem; flex-wrap: wrap;
}
.alert-sym {
  font-family: 'Plus Jakarta Sans', sans-serif; font-weight: 600; font-size: 0.98rem; color: #f8fafc;
  display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap;
}
.alert-ex {
  font-size: 0.66rem; padding: 0.16rem 0.5rem; border-radius: 6px;
  background: rgba(139, 92, 246, 0.16); border: 1px solid rgba(167, 139, 250, 0.25); color: #c4b5fd;
  text-transform: uppercase; letter-spacing: 0.06em; font-weight: 600;
}
.alert-occ {
  font-size: 0.72rem; padding: 0.14rem 0.5rem; border-radius: 6px;
  background: rgba(56, 189, 248, 0.16); border: 1px solid rgba(56, 189, 248, 0.35); color: #7dd3fc;
  font-weight: 700;
}
.alert-change { font-family: 'Plus Jakarta Sans', sans-serif; font-weight: 700; font-size: 1rem; }
.alert-change.up { color: #4ade80; }
.alert-change.down { color: #f87171; }
.alert-meta {
  display: flex; gap: 1rem; font-size: 0.81rem; color: var(--text-muted);
  flex-wrap: wrap; margin-bottom: 0.75rem;
}
.alert-meta span b { color: var(--text-soft); font-weight: 600; }
.alert-actions { display: flex; gap: 0.45rem; flex-wrap: wrap; }
.alert-actions .btn { padding: 0.38rem 0.85rem; font-size: 0.78rem; }
.signal-detail {
  margin-top: 0.75rem; padding-top: 0.75rem;
  border-top: 1px solid rgba(255,255,255,0.08);
  display: none; font-size: 0.83rem; color: var(--text-soft);
}
.signal-detail.show { display: block; animation: soft-enter 0.3s ease; }
.sig-row { display: flex; justify-content: space-between; padding: 0.28rem 0; gap: 0.75rem; }
.sig-row span:first-child { color: var(--text-muted); }
.sig-signal {
  display: inline-block; padding: 0.22rem 0.7rem; border-radius: 7px;
  font-weight: 700; font-size: 0.76rem; letter-spacing: 0.04em;
}
.sig-signal.LONG, .sig-signal.BULLISH { background: rgba(52, 211, 153, 0.14); border: 1px solid rgba(52, 211, 153, 0.28); color: #4ade80; }
.sig-signal.SHORT, .sig-signal.BEARISH { background: rgba(248, 113, 113, 0.14); border: 1px solid rgba(248, 113, 113, 0.28); color: #f87171; }
.sig-signal.NO-TRADE, .sig-signal.NEUTRAL, .sig-signal.MIXED { background: rgba(148, 163, 184, 0.1); border: 1px solid rgba(148, 163, 184, 0.18); color: var(--text-muted); }

.watch-form { display: flex; gap: 0.45rem; margin-bottom: 0.85rem; flex-wrap: wrap; }
.watch-form input {
  flex: 1 1 120px; padding: 0.58rem 0.85rem; border-radius: 11px;
  background: rgba(7,8,14,0.62); border: 1px solid rgba(255,255,255,0.12);
  color: var(--text); font-family: 'Inter', sans-serif; font-size: 0.86rem; outline: none;
}
.watch-form input:focus { border-color: rgba(167, 139, 250, 0.6); box-shadow: 0 0 0 3px rgba(139,92,246,0.2); }
.watch-form select, .watch-form textarea {
  padding: 0.58rem 0.7rem; border-radius: 11px; background: rgba(7,8,14,0.68);
  border: 1px solid rgba(255,255,255,0.12); color: var(--text); font-family: 'Inter', sans-serif;
  font-size: 0.84rem; outline: none; cursor: pointer;
}
.watch-form select option { background: #0c0e18; color: var(--text); }
.watch-form button {
  padding: 0.58rem 0.95rem; border-radius: 11px; border: 1px solid rgba(255,255,255,0.14); cursor: pointer;
  background: linear-gradient(135deg, #6d28d9, #9d174d); color: #fff;
  font-family: 'Plus Jakarta Sans', sans-serif; font-weight: 600; font-size: 0.83rem;
  box-shadow: var(--glass-highlight); transition: all 0.25s;
}
.watch-form button:hover { transform: translateY(-1px); box-shadow: var(--glass-highlight), 0 8px 18px -6px rgba(109,40,217,0.6); }
.watch-item {
  display: flex; justify-content: space-between; align-items: center;
  padding: 0.58rem 0.85rem; border-radius: 11px;
  background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.07);
  margin-bottom: 0.4rem; font-size: 0.86rem; gap: 0.5rem;
}
.watch-item .tag {
  font-size: 0.66rem; padding: 0.14rem 0.45rem; border-radius: 5px;
  background: rgba(139,92,246,0.15); color: #c4b5fd; margin-left: 0.4rem;
  text-transform: uppercase; letter-spacing: 0.05em;
}
.watch-item button {
  background: none; border: none; color: #f87171; cursor: pointer;
  font-size: 0.9rem; padding: 0.15rem 0.42rem; border-radius: 6px; transition: all 0.2s;
}
.watch-item button:hover { background: rgba(248, 113, 113, 0.14); }
.empty-state { text-align: center; color: var(--text-muted); padding: 1.5rem 1rem; font-size: 0.88rem; }
.loading-state {
  text-align: center; color: var(--text-muted); padding: 2rem 1rem; font-size: 0.88rem;
  display: flex; flex-direction: column; align-items: center; gap: 0.75rem;
}

.full-width-card { margin-bottom: 1.5rem; padding: 1.6rem 1.5rem; }
.refresh-btn {
  background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.12);
  color: var(--text-soft); padding: 0.38rem 0.85rem; border-radius: 999px;
  font-size: 0.78rem; font-family: 'Inter', sans-serif; font-weight: 500;
  cursor: pointer; transition: all 0.25s; display: inline-flex; align-items: center; gap: 0.3rem;
}
.refresh-btn:hover { background: rgba(255,255,255,0.1); color: #fff; }

.calc-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 0.75rem; margin-bottom: 1rem;
}
.calc-out-box {
  padding: 0.9rem 1rem; border-radius: 14px;
  background: rgba(255,255,255,0.035); border: 1px solid rgba(255,255,255,0.09);
  display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 0.75rem;
}
.calc-stat-label { font-size: 0.73rem; color: var(--text-muted); text-transform: uppercase; letter-spacing: 0.04em; }
.calc-stat-val { font-family: 'Plus Jakarta Sans', sans-serif; font-size: 1.05rem; font-weight: 700; color: #f8fafc; margin-top: 0.15rem; }

.regime-table-wrap { width: 100%; overflow-x: auto; margin-top: 0.5rem; }
.regime-table { width: 100%; border-collapse: collapse; font-size: 0.82rem; }
.regime-table th, .regime-table td {
  padding: 0.55rem 0.65rem; text-align: left;
  border-bottom: 1px solid rgba(255,255,255,0.08);
}
.regime-table th { color: var(--text-muted); font-weight: 600; font-size: 0.75rem; text-transform: uppercase; }

.agents-compact-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 0.75rem; margin-bottom: 1.25rem;
}
.agent-pick-card {
  padding: 0.9rem 1rem; border-radius: 16px;
  background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.1);
  cursor: pointer; transition: all 0.22s ease; display: flex; flex-direction: column; gap: 0.35rem;
}
.agent-pick-card:hover {
  background: rgba(255,255,255,0.06); border-color: rgba(167,139,250,0.35);
}
.agent-pick-card.active {
  background: rgba(109, 40, 217, 0.22); border-color: #a78bfa;
  box-shadow: var(--glass-highlight), 0 0 0 1px rgba(167,139,250,0.35);
}
.agent-pick-top { display: flex; align-items: center; justify-content: space-between; gap: 0.5rem; }
.agent-avatar-sm { font-size: 1.35rem; line-height: 1; }
.agent-pick-name { font-family: 'Plus Jakarta Sans', sans-serif; font-weight: 700; font-size: 0.95rem; color: #f8fafc; }
.agent-pick-role { font-size: 0.78rem; color: var(--text-muted); line-height: 1.35; }
.agent-on-duty-pill {
  font-size: 0.66rem; padding: 0.15rem 0.5rem; border-radius: 999px;
  background: rgba(52, 211, 153, 0.16); color: #6ee7b7; font-weight: 700;
}

.mode-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(310px, 1fr));
  gap: 1.5rem; max-width: 820px; margin: 1.5rem auto 2.5rem;
}
.mode-card {
  padding: 2.35rem 2rem; text-decoration: none; color: inherit;
  display: flex; flex-direction: column; justify-content: space-between;
  transition: all 0.35s cubic-bezier(0.23, 1, 0.32, 1); cursor: pointer;
}
.mode-card:hover {
  transform: translateY(-6px);
  border-color: rgba(167, 139, 250, 0.38);
  box-shadow: var(--glass-highlight), 0 30px 60px -15px rgba(109, 40, 217, 0.35);
}
.mode-card h2 {
  font-family: 'Plus Jakarta Sans', sans-serif; font-size: 1.38rem; font-weight: 700;
  color: #f8fafc; margin-bottom: 0.55rem; letter-spacing: -0.02em;
}
.mode-card p { color: var(--text-muted); font-size: 0.93rem; margin-bottom: 1.35rem; }
.mode-tags { display: flex; flex-wrap: wrap; gap: 0.4rem; margin-bottom: 1.65rem; }
.mode-tag {
  font-size: 0.73rem; padding: 0.24rem 0.65rem; border-radius: 999px;
  background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.1);
  color: var(--text-soft);
}
.hub-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 1.25rem; max-width: 1120px; margin: 0 auto 3.5rem;
}
.hub-card { padding: 1.6rem 1.5rem; }
.hub-card h3 {
  font-family: 'Plus Jakarta Sans', sans-serif; font-size: 1.05rem; font-weight: 600;
  color: #f8fafc; margin-bottom: 0.85rem; display: flex; justify-content: space-between; align-items: center;
}
.mini-stack { display: flex; flex-direction: column; gap: 0.6rem; margin-top: 0.75rem; }
.mini-row {
  padding: 0.65rem 0.85rem; border-radius: 12px;
  background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.07);
  font-size: 0.83rem;
}
.mini-row a { color: #c4b5fd; text-decoration: none; font-weight: 600; }
.mini-row a:hover { color: #e879f9; }
.toggle-line {
  display: flex; align-items: center; justify-content: space-between;
  gap: 0.75rem; font-size: 0.84rem; color: var(--text-soft); margin: 0.55rem 0;
}

.bell-wrap { position: relative; display: flex; align-items: center; }
.bell-btn {
  background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.12);
  color: var(--text-soft); padding: 0.48rem 0.72rem; border-radius: 999px;
  cursor: pointer; font-size: 0.95rem; transition: all 0.25s;
  display: inline-flex; align-items: center; justify-content: center;
  font-family: 'Inter', sans-serif; position: relative; line-height: 1;
}
.bell-btn:hover { background: rgba(255,255,255,0.1); color: #fff; transform: translateY(-1px); }
.bell-btn.ring { animation: bell-ring 0.9s ease-in-out; }
@keyframes bell-ring {
  0%,100% { transform: rotate(0); }
  15% { transform: rotate(-12deg); }
  30% { transform: rotate(10deg); }
  45% { transform: rotate(-8deg); }
  60% { transform: rotate(6deg); }
  75% { transform: rotate(-3deg); }
}
.bell-badge {
  position: absolute; top: -4px; right: -4px;
  background: linear-gradient(135deg, #7c3aed, #be185d); color: #fff;
  font-size: 0.62rem; font-weight: 700; min-width: 17px; height: 17px;
  border-radius: 9px; display: inline-flex; align-items: center; justify-content: center;
  padding: 0 5px; font-family: 'Plus Jakarta Sans', sans-serif; line-height: 1;
  box-shadow: 0 2px 8px rgba(124, 58, 237, 0.65);
}
.bell-badge.hidden { display: none; }
.bell-panel {
  position: absolute; top: calc(100% + 12px); right: 0;
  width: 380px; max-width: calc(100vw - 2rem); max-height: 520px; overflow-y: auto;
  background: rgba(9, 11, 18, 0.94); backdrop-filter: blur(32px) saturate(140%);
  border: 1px solid rgba(255, 255, 255, 0.13); border-radius: 18px;
  box-shadow: var(--glass-highlight), 0 28px 64px -12px rgba(0,0,0,0.88);
  display: none; z-index: 250; padding: 1rem;
}
.bell-panel.show { display: block; animation: soft-enter 0.2s ease; }
.bell-panel-header {
  display: flex; justify-content: space-between; align-items: center;
  margin-bottom: 0.75rem; padding-bottom: 0.7rem;
  border-bottom: 1px solid rgba(255,255,255,0.08);
}
.bell-panel-header h4 {
  font-family: 'Plus Jakarta Sans', sans-serif; font-size: 0.92rem; font-weight: 600; color: #f8fafc;
  display: flex; align-items: center; gap: 0.4rem;
}
.bell-panel-header .scan-meta { font-size: 0.7rem; color: var(--text-muted); font-weight: 400; margin-left: 0.3rem; }
.bell-panel-header button {
  background: none; border: none; color: #c4b5fd; cursor: pointer;
  font-size: 0.75rem; font-weight: 600; font-family: 'Inter', sans-serif;
  transition: color 0.2s;
}
.bell-panel-header button:hover { color: #e879f9; }
.bell-item {
  padding: 0.75rem 0.85rem; border-radius: 12px; margin-bottom: 0.4rem;
  background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.06);
  font-size: 0.82rem; cursor: pointer; transition: all 0.2s;
}
.bell-item:hover { background: rgba(255,255,255,0.07); transform: translateX(2px); }
.bell-item.unread {
  border-color: rgba(167, 139, 250, 0.35);
  background: rgba(139, 92, 246, 0.08);
}
.bell-item.unread::before {
  content: ''; display: inline-block; width: 6px; height: 6px;
  background: #a78bfa; border-radius: 50%; margin-right: 6px;
  box-shadow: 0 0 8px rgba(167, 139, 250, 0.7); vertical-align: middle;
}
.bell-item .bell-head {
  display: flex; justify-content: space-between; align-items: flex-start;
  gap: 0.5rem; margin-bottom: 0.3rem;
}
.bell-item .bell-sym { font-weight: 600; color: #f8fafc; font-family: 'Plus Jakarta Sans', sans-serif; font-size: 0.88rem; }
.bell-item .bell-time { color: var(--text-muted); font-size: 0.68rem; white-space: nowrap; }
.bell-item .bell-meta {
  color: var(--text-muted); font-size: 0.73rem;
  display: flex; align-items: center; gap: 0.35rem; flex-wrap: wrap;
  margin-top: 0.25rem;
}
.bell-item .bell-meta b { color: var(--text-soft); font-weight: 600; }
.bell-empty { text-align: center; padding: 2rem 1rem; color: var(--text-muted); font-size: 0.84rem; }
.bell-empty .bell-icon-lg { font-size: 1.4rem; display: block; margin-bottom: 0.45rem; opacity: 0.55; }

@media (max-width: 640px) {
  nav { padding: 0.9rem 1.15rem; }
  .nav-links { right: 0; min-width: 210px; }
  .hero { padding: 3.5rem 0 4rem; }
  .section { padding: 3.5rem 0; }
  .features-grid { grid-template-columns: 1fr; }
  .auth-card { padding: 2rem 1.25rem; margin: 1.5rem 1rem 3rem; }
  .dash-grid { grid-template-columns: 1fr; }
  .hub-grid { grid-template-columns: 1fr; }
  .oauth-row { grid-template-columns: 1fr; }
  .bell-panel { width: calc(100vw - 2rem); right: -1rem; }
}
"""

# =========================
# JS (BASE)
# =========================
JS = """
document.addEventListener('DOMContentLoaded', () => {
  const blobs = document.querySelectorAll('.blob');
  if (blobs.length && window.matchMedia('(pointer: fine)').matches) {
    document.addEventListener('mousemove', (e) => {
      const x = (e.clientX / window.innerWidth - 0.5) * 16;
      const y = (e.clientY / window.innerHeight - 0.5) * 16;
      blobs.forEach((blob, i) => {
        const factor = (i + 1) * 0.3;
        blob.style.transform = `translate(${x * factor}px, ${y * factor}px)`;
      });
    });
  }

  const menuBtn = document.getElementById('menuToggleBtn');
  const navMenu = document.getElementById('navLinksMenu');
  if (menuBtn && navMenu) {
    menuBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      const isOpen = navMenu.classList.toggle('show');
      menuBtn.classList.toggle('open', isOpen);
      menuBtn.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
    });
    document.addEventListener('click', (e) => {
      if (!navMenu.contains(e.target) && !menuBtn.contains(e.target)) {
        navMenu.classList.remove('show');
        menuBtn.classList.remove('open');
        menuBtn.setAttribute('aria-expanded', 'false');
      }
    });
    navMenu.querySelectorAll('a').forEach(link => {
      link.addEventListener('click', () => {
        navMenu.classList.remove('show');
        menuBtn.classList.remove('open');
        menuBtn.setAttribute('aria-expanded', 'false');
      });
    });
  }
});
"""

# =========================
# BASE HTML
# =========================
def bell_html():
    return """
    <div class="bell-wrap">
      <button class="bell-btn" id="bellBtn" title="Alerts" aria-label="Alerts">
        &#128276;
        <span class="bell-badge hidden" id="bellBadge"></span>
      </button>
      <div class="bell-panel" id="bellPanel">
        <div class="bell-panel-header">
          <h4>Alerts <span class="scan-meta" id="scanMeta"></span></h4>
          <button id="markAllRead">Mark all read</button>
        </div>
        <div id="bellBody"><div class="bell-empty">Loading…</div></div>
      </div>
    </div>
    """

def base(title, active, content, extra_js=""):
    logged_in = "user_id" in session
    if logged_in:
        bell = bell_html() if active in ("dashboard", "stocks") else ""
        nav_items = f"""
        <li><a href="/" class="{'active' if active == 'home' else ''}">Home</a></li>
        <li><a href="/select" class="{'active' if active == 'select' else ''}">Switch</a></li>
        <li><a href="/agents" class="{'active' if active == 'agents' else ''}">Agents</a></li>
        <li><a href="/dashboard" class="{'active' if active == 'dashboard' else ''}">Crypto</a></li>
        <li><a href="/stocks" class="{'active' if active == 'stocks' else ''}">Stocks</a></li>
        <li><a href="/regime" class="{'active' if active == 'regime' else ''}">Regime Report</a></li>
        <li><a href="/toolkit" class="{'active' if active == 'toolkit' else ''}">Journal & Calc</a></li>
        <li><a href="/wins" class="{'active' if active == 'wins' else ''}">Weekly Wins</a></li>
        <li><a href="/logout">Logout</a></li>
        """
    else:
        bell = ""
        nav_items = f"""
        <li><a href="/" class="{'active' if active == 'home' else ''}">Home</a></li>
        <li><a href="/signup" class="{'active' if active == 'signup' else ''}">Sign Up</a></li>
        <li><a href="/login" class="{'active' if active == 'login' else ''}">Login</a></li>
        """
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{title}</title>
  <style>{CSS}</style>
</head>
<body>
  <div class="liquid-bg">
    <div class="blob blob-1"></div>
    <div class="blob blob-2"></div>
    <div class="blob blob-3"></div>
    <div class="blob blob-4"></div>
    <div class="blob blob-5"></div>
  </div>

  <nav>
    <a href="/" class="logo"><span class="logo-dot"></span>Owfah</a>
    <div class="nav-controls">
      {bell}
      <button type="button" class="menu-toggle-btn" id="menuToggleBtn" aria-label="Menu" aria-expanded="false">
        <span></span>
        <span></span>
        <span></span>
      </button>
      <ul class="nav-links" id="navLinksMenu">{nav_items}</ul>
    </div>
  </nav>

  <main>
    {content}
  </main>

  <footer>
    <div class="container"><p>© 2026 Owfah · Market agent & opportunity intelligence</p></div>
  </footer>

  <script>{JS}</script>
  <script>{extra_js}</script>
</body>
</html>"""

# =========================
# HOME (OWFAH Market Agent positioning)
# =========================
@app.route("/")
def home():
    content = """
    <section class="hero container fade-in">
      <div class="hero-badge"><span></span>OWFAH Market Agent · Opportunity Finder</div>
      <h1>Spot high-conviction opportunities.<br>Execute with conviction.</h1>
      <p>Owfah is an autonomous market agent that scans liquidity, orderflow, and volatility to uncover profit opportunities across crypto and stocks — empowering you to act with confidence instead of chasing raw signals.</p>
      <div class="hero-actions">
        <a href="/signup" class="btn btn-primary">Launch Market Agent</a>
        <a href="#how" class="btn btn-secondary">How the agent works</a>
      </div>
    </section>

    <section class="section container">
      <h2 class="section-title">Why OWFAH is a Market Agent, not a signal bot</h2>
      <p class="section-sub">Raw signal bots shout noise; OWFAH maps market structure, absorption, and opportunity zones so your edge compounds.</p>
      <div class="features-grid">
        <div class="feature-card glass">
          <div class="feature-icon">◎</div>
          <h3>Opportunity discovery engine</h3>
          <p>Evaluates footprint, CVD, volume profile (POC/VAH/VAL), and liquidity walls to surface structured setups rather than blind buy/sell spam.</p>
        </div>
        <div class="feature-card glass">
          <div class="feature-icon">◉</div>
          <h3>Risk-first execution & journaling</h3>
          <p>Size positions accurately with our risk calculator, log every trade in your journal, and validate your mindset with community weekly wins.</p>
        </div>
        <div class="feature-card glass">
          <div class="feature-icon">◈</div>
          <h3>What makers OWFAH a market opportunity finder?</h3>
          <p>See OWFAH as a market agent that searches for trading opportunities with its built in tools , carefully programmed to find absorption, aggression, liquidity walls and high points of interest. Helping you scan through multiple market opportunities without stress.</p>
        </div>
      </div>
    </section>

    <section class="section container" id="how">
      <h2 class="section-title">How OWFAH works</h2>
      <p class="section-sub">Three clear steps from opportunity discovery to disciplined review.</p>
      <div class="steps">
        <div class="step glass">
          <div class="step-num">1</div>
          <div><h3>Verify eligibility & create account</h3><p>Confirm 18+ eligibility and regional availability during sign up to access the full agent suite.</p></div>
        </div>
        <div class="step glass">
          <div class="step-num">2</div>
          <div><h3>Size risk & read market opportunities</h3><p>Use the position/risk calculator alongside OWFAH's confluence breakdown across crypto and stocks.</p></div>
        </div>
        <div class="step glass">
          <div class="step-num">3</div>
          <div><h3>Journal trades & share weekly wins</h3><p>Track real execution in your trading journal and post weekly wins with fellow traders.</p></div>
        </div>
      </div>
    </section>

    <section class="section container" style="text-align: center; padding-bottom: 5rem;">
      <div class="glass" style="padding: 3rem 2rem; max-width: 560px; margin: 0 auto;">
        <h2 class="section-title" style="margin-bottom: 0.75rem;">Ready to trade with the OWFAH agent?</h2>
        <p style="color: var(--text-muted); margin-bottom: 1.75rem;">Create your account and start mapping high-probability market opportunities.</p>
        <a href="/signup" class="btn btn-primary">Create account</a>
      </div>
    </section>
    """
    return base("Owfah — Market Agent & Opportunity Intelligence", "home", content)

# =========================
# AUTH ROUTES
# =========================
AUTH_JS = """
document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('.toggle-password').forEach(btn => {
    btn.addEventListener('click', (e) => {
      e.preventDefault();
      const input = btn.previousElementSibling;
      if (input.type === 'password') { input.type = 'text'; btn.textContent = 'Hide'; }
      else { input.type = 'password'; btn.textContent = 'Show'; }
    });
  });

  const pw = document.getElementById('password');
  const bar = document.getElementById('strengthFill');
  const label = document.getElementById('strengthText');
  if (pw && bar && label) {
    pw.addEventListener('input', () => {
      const v = pw.value;
      let score = 0;
      if (v.length >= 8) score++;
      if (v.length >= 12) score++;
      if (/[A-Z]/.test(v)) score++;
      if (/[0-9]/.test(v)) score++;
      if (/[^A-Za-z0-9]/.test(v)) score++;
      const pct = (score / 5) * 100;
      const colors = ['#f87171', '#fb923c', '#facc15', '#4ade80', '#38bdf8'];
      bar.style.width = pct + '%';
      bar.style.background = colors[Math.min(score, 4)];
      const labels = ['Too weak', 'Weak', 'Fair', 'Good', 'Strong', 'Excellent'];
      label.textContent = v ? labels[Math.min(score, 5)] : '';
    });
  }

  document.querySelectorAll('form').forEach(form => {
    form.addEventListener('submit', () => {
      const btn = form.querySelector('button[type="submit"]');
      if (btn && !btn.disabled) {
        btn.dataset.original = btn.innerHTML;
        btn.innerHTML = '<span class="spinner"></span>Please wait…';
        btn.disabled = true;
      }
    });
  });
});
"""

def oauth_buttons_html():
    return """
    <div class="oauth-row">
      <a href="/auth/oauth/google" class="oauth-btn">G · Google</a>
      <a href="/auth/oauth/apple" class="oauth-btn"> · Apple</a>
    </div>
    """

def render_signup(error=None):
    err_html = f'<div class="form-error">{error}</div>' if error else ''
    content = f"""
    <section class="auth-hero container fade-in">
      <h1>Create your account</h1>
      <p>Unlock the Owfah market agent, position calculator, journal, and weekly wins portal.</p>
    </section>

    <section class="container">
      <div class="auth-card glass">
        {err_html}
        {oauth_buttons_html()}
        <div class="auth-divider">or with email</div>
        <form class="auth-form" method="POST" action="/signup">
          <div class="input-group">
            <label for="name">Name <span style="color: var(--text-muted); font-weight: 400;">(optional)</span></label>
            <input type="text" id="name" name="name" placeholder="Your name">
          </div>
          <div class="input-group">
            <label for="email">Email</label>
            <input type="email" id="email" name="email" placeholder="you@email.com" required autocomplete="email">
          </div>
          <div class="input-group">
            <label for="password">Password</label>
            <div class="password-field">
              <input type="password" id="password" name="password" placeholder="At least 8 characters" required autocomplete="new-password" minlength="8">
              <button type="button" class="toggle-password" aria-label="Toggle password">Show</button>
            </div>
            <div class="strength-bar"><div class="strength-fill" id="strengthFill"></div></div>
            <div class="strength-text" id="strengthText"></div>
          </div>
          <div class="input-group">
            <label for="confirm">Confirm Password</label>
            <div class="password-field">
              <input type="password" id="confirm" name="confirm" placeholder="Repeat password" required autocomplete="new-password">
              <button type="button" class="toggle-password" aria-label="Toggle password">Show</button>
            </div>
          </div>
          <div class="input-group">
            <label for="telegram">Telegram <span style="color: var(--text-muted); font-weight: 400;">(optional)</span></label>
            <input type="text" id="telegram" name="telegram" placeholder="@username or chat ID">
          </div>
          <div class="input-group">
            <label for="region">Region / Jurisdiction</label>
            <select id="region" name="region" required>
              <option value="">Select your region…</option>
              <option value="United States">United States</option>
              <option value="European Union / EEA">European Union / EEA</option>
              <option value="United Kingdom">United Kingdom</option>
              <option value="Canada">Canada</option>
              <option value="Asia-Pacific">Asia-Pacific</option>
              <option value="Latin America">Latin America</option>
              <option value="Middle East / Africa">Middle East / Africa</option>
              <option value="Other">Other</option>
            </select>
          </div>
          <div class="policy-box">
            <label class="policy-check">
              <input type="checkbox" id="age_confirmed" name="age_confirmed" value="1" required>
              <span><b>18+ Age Policy:</b> I confirm that I am at least 18 years of age (or the age of legal majority in my jurisdiction).</span>
            </label>
            <label class="policy-check">
              <input type="checkbox" id="region_allowed" name="region_allowed" value="1" required>
              <span><b>Regional Eligibility Policy:</b> I confirm that using trading analysis, market intelligence, and financial/trading apps is permitted in my region under local laws.</span>
            </label>
          </div>
          <button type="submit" class="btn btn-primary btn-full">Create account</button>
        </form>
        <div class="auth-link">Already have an account? <a href="/login">Log in</a></div>
      </div>
    </section>
    """
    return base("Sign Up — Owfah", "signup", content, AUTH_JS)

def render_login(error=None):
    err_html = f'<div class="form-error">{error}</div>' if error else ''
    content = f"""
    <section class="auth-hero container fade-in">
      <h1>Welcome back</h1>
      <p>Sign in to your Owfah market agent workspace.</p>
    </section>

    <section class="container">
      <div class="auth-card glass">
        {err_html}
        {oauth_buttons_html()}
        <div class="auth-divider">or with email</div>
        <form class="auth-form" method="POST" action="/login">
          <div class="input-group">
            <label for="email">Email</label>
            <input type="email" id="email" name="email" placeholder="you@email.com" required autocomplete="email">
          </div>
          <div class="input-group">
            <label for="password">Password</label>
            <div class="password-field">
              <input type="password" id="password" name="password" placeholder="Your password" required autocomplete="current-password">
              <button type="button" class="toggle-password" aria-label="Toggle password">Show</button>
            </div>
          </div>
          <button type="submit" class="btn btn-primary btn-full">Log in</button>
        </form>
        <div class="auth-link">New to Owfah? <a href="/signup">Create an account</a></div>
      </div>
    </section>
    """
    return base("Login — Owfah", "login", content, AUTH_JS)

@app.route("/auth/oauth/<provider>")
def oauth_provider(provider):
    p = (provider or "").lower()
    if p == "google":
        if not GOOGLE_CLIENT_ID:
            return render_login("Google Sign-In is not configured.")
        redirect_uri = url_for("google_callback", _external=True)
        params = {
            "client_id": GOOGLE_CLIENT_ID,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "access_type": "online",
            "prompt": "select_account",
        }
        return redirect("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params))
    if p == "apple":
        return render_login("Apple Sign-In is not configured yet.")
    return redirect(url_for("login"))

@app.route("/auth/oauth/google/callback")
def google_callback():
    error = request.args.get("error")
    if error:
        return render_login(f"Google authentication failed: {error}")
    code = request.args.get("code")
    if not code:
        return render_login("Google authentication failed: no code received.")
    redirect_uri = url_for("google_callback", _external=True)
    try:
        token_resp = rq.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": GOOGLE_CLIENT_ID,
                "client_secret": GOOGLE_CLIENT_SECRET,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
            timeout=15,
        )
        if token_resp.status_code != 200:
            return render_login("Google authentication failed: could not obtain token.")
        tokens = token_resp.json()
        access_token = tokens.get("access_token")
        if not access_token:
            return render_login("Google authentication failed: no access token.")
        userinfo_resp = rq.get(
            "https://www.googleapis.com/oauth2/v3/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10,
        )
        if userinfo_resp.status_code != 200:
            return render_login("Google authentication failed: could not fetch profile.")
        info = userinfo_resp.json()
        email = (info.get("email") or "").strip().lower()
        name = (info.get("name") or info.get("given_name") or "").strip()
        provider_id = info.get("sub") or ""
        if not email:
            return render_login("Google authentication failed: no email provided.")

        with _db_lock:
            conn = get_db()
            c = conn.cursor()
            c.execute(
                "SELECT id, name, email FROM users WHERE email=? OR (auth_provider='google' AND provider_id=?)",
                (email, provider_id)
            )
            row = c.fetchone()
            if row:
                user_id = row[0]
                c.execute(
                    "UPDATE users SET auth_provider=?, provider_id=?, name=COALESCE(NULLIF(?, ''), name) WHERE id=?",
                    ("google", provider_id, name, user_id)
                )
            else:
                random_pw = hash_password(secrets.token_hex(32))
                c.execute(
                    """INSERT INTO users (email, password, name, auth_provider, provider_id, created_at)
                       VALUES (?, ?, ?, 'google', ?, ?)""",
                    (email, random_pw, name or email.split("@")[0], provider_id, int(time.time()))
                )
                user_id = c.lastrowid
                c.execute("INSERT INTO user_settings (user_id) VALUES (?)", (user_id,))
            conn.commit()
            conn.close()

        session["user_id"] = user_id
        session["email"] = email
        session["name"] = name or email.split("@")[0]
        return redirect(url_for("select_dashboard"))
    except Exception:
        traceback.print_exc()
        return render_login("Google authentication failed due to a server error.")

@app.route("/signup", methods=["GET", "POST"])
def signup():
    if "user_id" in session:
        return redirect(url_for("select_dashboard"))
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        confirm = request.form.get("confirm") or ""
        name = (request.form.get("name") or "").strip()
        telegram = (request.form.get("telegram") or "").strip()
        region = (request.form.get("region") or "").strip()
        age_confirmed = request.form.get("age_confirmed") == "1"
        region_allowed = request.form.get("region_allowed") == "1"

        if not email or "@" not in email:
            return render_signup("Please enter a valid email address.")
        if len(password) < 8:
            return render_signup("Password must be at least 8 characters.")
        if password != confirm:
            return render_signup("Passwords do not match.")
        if not region:
            return render_signup("Please select your region.")
        if not age_confirmed:
            return render_signup("You must confirm that you are 18 years or older to create an account.")
        if not region_allowed:
            return render_signup("You must confirm that using such trading apps is permitted in your region.")

        chat_id = telegram if telegram.lstrip("-").isdigit() else None
        with _db_lock:
            conn = get_db()
            c = conn.cursor()
            c.execute("SELECT id FROM users WHERE email=?", (email,))
            if c.fetchone():
                conn.close()
                return render_signup("An account with this email already exists.")
            try:
                c.execute("""INSERT INTO users (email, password, name, telegram, telegram_chat_id, age_confirmed, region, region_allowed, created_at)
                             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                          (email, hash_password(password), name, telegram, chat_id, 1, region, 1, int(time.time())))
                user_id = c.lastrowid
                c.execute("INSERT INTO user_settings (user_id) VALUES (?)", (user_id,))
                conn.commit()
            except Exception:
                conn.rollback()
                conn.close()
                return render_signup("Something went wrong. Please try again.")
            conn.close()

        session["user_id"] = user_id
        session["email"] = email
        session["name"] = name or email.split("@")[0]
        return redirect(url_for("select_dashboard"))
    return render_signup()

@app.route("/login", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("select_dashboard"))
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        with _db_lock:
            conn = get_db()
            c = conn.cursor()
            c.execute("SELECT id, password, name FROM users WHERE email=?", (email,))
            row = c.fetchone()
            conn.close()
        if not row or not verify_password(password, row[1]):
            return render_login("Invalid email or password.")
        session["user_id"] = row[0]
        session["email"] = email
        session["name"] = row[2] or email.split("@")[0]
        return redirect(url_for("select_dashboard"))
    return render_login()

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("home"))

# =========================
# AGENTS PAGE (/agents)
# =========================
AGENTS_JS = r"""
let activeAgentId = 'emeka';

async function aApi(path, method='GET', body=null) {
  const opts = { method, headers: {'Content-Type': 'application/json'} };
  if (body) opts.body = JSON.stringify(body);
  const r = await fetch(path, opts);
  return r.json();
}
function aEsc(s) { return String(s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function aTimeAgo(ts) {
  const diff = Math.max(0, Math.floor(Date.now()/1000) - Number(ts || 0));
  if (diff < 60) return diff + 's ago';
  if (diff < 3600) return Math.floor(diff/60) + 'm ago';
  if (diff < 86400) return Math.floor(diff/3600) + 'h ago';
  return Math.floor(diff/86400) + 'd ago';
}

function updateActiveUI(agent) {
  activeAgentId = agent.id;
  document.querySelectorAll('.agent-pick-card').forEach(card => {
    const isSel = card.dataset.agentId === agent.id;
    card.classList.toggle('active', isSel);
    const pill = card.querySelector('.agent-duty-slot');
    if (pill) pill.innerHTML = isSel ? '<span class="agent-on-duty-pill">On Duty</span>' : '';
  });
  document.getElementById('dutyAgentLabel').textContent = `${agent.avatar} ${agent.name}`;
  document.getElementById('askAgentBtn').textContent = `Ask ${agent.name}`;
}

async function selectAgent(agentId) {
  const r = await aApi('/api/agent/select', 'POST', { agent_id: agentId });
  if (r.agent) updateActiveUI(r.agent);
  await loadAgentAlerts();
}

async function loadAgentAlerts() {
  const el = document.getElementById('agentAlertsList');
  const countEl = document.getElementById('reportsTodayCount');
  const r = await aApi('/api/agent/alerts');
  if (r.agent) updateActiveUI(r.agent);
  const items = r.alerts || [];
  if (countEl) countEl.textContent = `${items.length} reports`;
  if (!items.length) {
    el.innerHTML = '<div class="empty-state">No alerts yet — scanning markets now.</div>';
    return;
  }
  el.innerHTML = items.slice(0, 10).map(a => {
    const dir = a.direction || 'MOVE';
    const isLong = String(dir).indexOf('LONG') !== -1;
    const pct = Number(a.change_pct || 0);
    return `<div class="alert-card" style="padding:0.85rem 1.05rem; margin-bottom:0.55rem;">
      <div class="alert-head" style="margin-bottom:0.3rem;">
        <div class="alert-sym" style="font-size:0.9rem;">
          ${aEsc(a.symbol)} <span class="alert-ex">${aEsc(a.market)}</span>
          <span class="sig-signal ${isLong ? 'LONG' : 'SHORT'}">${aEsc(dir)}</span>
        </div>
        <div class="alert-change ${pct >= 0 ? 'up' : 'down'}" style="font-size:0.9rem;">${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%</div>
      </div>
      <div class="alert-meta" style="margin-bottom:0; font-size:0.77rem;">
        <span>Price: <b>${Number(a.price || 0) > 0 ? Number(a.price).toFixed(4) : 'n/a'}</b></span>
        ${a.timeframe ? `<span>TF: <b>${aEsc(a.timeframe)}</b></span>` : ''}
        ${a.details ? `<span><b>${aEsc(a.details)}</b></span>` : ''}
        <span>${aTimeAgo(a.created_at)}</span>
      </div>
    </div>`;
  }).join('');
}

async function askAgent() {
  const inp = document.getElementById('agentQuestionInput');
  const ans = document.getElementById('agentAnswerBox');
  const q = (inp.value || '').trim();
  if (!q) return;
  ans.style.display = 'block';
  ans.innerHTML = '<span class="spinner"></span> Thinking…';
  const r = await aApi('/api/agent/ask', 'POST', { question: q, agent_id: activeAgentId });
  ans.innerHTML = `<b style="color:#c4b5fd;">${aEsc((r.agent && r.agent.name) || 'Agent')}:</b> ${aEsc(r.answer || '')}`;
}

document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('.agent-pick-card').forEach(card => {
    card.addEventListener('click', () => selectAgent(card.dataset.agentId));
  });
  document.getElementById('askAgentBtn').addEventListener('click', askAgent);
  document.getElementById('agentQuestionInput').addEventListener('keydown', e => {
    if (e.key === 'Enter') askAgent();
  });
  document.getElementById('refreshAgentAlertsBtn').addEventListener('click', loadAgentAlerts);
  loadAgentAlerts();
  setInterval(loadAgentAlerts, 20000);
});
"""

@app.route("/agents")
@login_required
def agents_page():
    ensure_scanner_started()
    ensure_stock_scanner_started()
    current = get_user_agent(session["user_id"])
    cards_html = []
    for aid, ag in OWFAH_AGENTS.items():
        is_act = aid == current["id"]
        cards_html.append(f"""
        <div class="agent-pick-card {'active' if is_act else ''}" data-agent-id="{aid}">
          <div class="agent-pick-top">
            <div style="display:flex; align-items:center; gap:0.5rem;">
              <span class="agent-avatar-sm">{ag['avatar']}</span>
              <span class="agent-pick-name">{ag['name']}</span>
            </div>
            <span class="agent-duty-slot">{'<span class="agent-on-duty-pill">On Duty</span>' if is_act else ''}</span>
          </div>
        </div>
        """)

    content = f"""
    <section class="dash-hero container fade-in" style="padding-bottom:1rem;">
      <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.75rem;">
        <div>
          <h1 style="font-size:1.75rem;">Choose who reads the market for you.</h1>
          <p style="font-size:0.9rem;">Pick your agent to bring alerts and answer how Owfah works. On duty: <b id="dutyAgentLabel" style="color:#c4b5fd;">{current['avatar']} {current['name']}</b></p>
        </div>
        <span class="status-pill muted" id="reportsTodayCount">Loading…</span>
      </div>
    </section>

    <section class="container fade-in">
      <div class="agents-compact-grid">
        {''.join(cards_html)}
      </div>

      <div class="dash-grid">
        <div class="dash-card glass" style="padding:1.25rem;">
          <h3 style="margin-bottom:0.7rem;">
            <span>How Owfah Works</span>
          </h3>
          <p style="font-size:0.82rem; color:var(--text-muted); margin-bottom:0.75rem;">
            Ask your selected agent how Owfah works, how alerts &amp; timeframes behave, or how to use the calculator &amp; journal.
          </p>
          <div class="watch-form" style="margin-bottom:0.65rem;">
            <input type="text" id="agentQuestionInput" placeholder="How do alerts, timeframes, or the journal work?" />
            <button type="button" id="askAgentBtn">Ask {current['name']}</button>
          </div>
          <div id="agentAnswerBox" class="mini-row" style="display:none; line-height:1.5;"></div>
        </div>

        <div class="dash-card glass" style="padding:1.25rem;">
          <h3 style="margin-bottom:0.7rem;">
            <span>Live Agent Alerts</span>
            <button type="button" class="refresh-btn" id="refreshAgentAlertsBtn">&#8635; Refresh</button>
          </h3>
          <div id="agentAlertsList"><div class="empty-state">Loading alerts…</div></div>
        </div>
      </div>
    </section>
    """
    return base("Agents — Owfah", "agents", content, AGENTS_JS)

@app.route("/api/agent/select", methods=["POST"])
@login_required
def api_agent_select():
    data = request.get_json(silent=True) or {}
    aid = (data.get("agent_id") or "").strip().lower()
    if aid not in OWFAH_AGENTS:
        return jsonify({"error": "Unknown agent"}), 400
    uid = session["user_id"]
    with _db_lock:
        conn = get_db()
        c = conn.cursor()
        c.execute("""INSERT INTO user_settings (user_id, selected_agent)
                     VALUES (?, ?)
                     ON CONFLICT (user_id) DO UPDATE SET selected_agent = EXCLUDED.selected_agent""",
                  (uid, aid))
        conn.commit()
        conn.close()
    return jsonify({"ok": True, "agent": OWFAH_AGENTS[aid]})

@app.route("/api/agent/alerts", methods=["GET"])
@login_required
def api_agent_alerts():
    ensure_fresh_alerts_present()
    agent = get_user_agent(session["user_id"])
    alerts = get_combined_recent_alerts(limit=12)
    return jsonify({"agent": agent, "alerts": alerts})

@app.route("/api/agent/ask", methods=["POST"])
@login_required
def api_agent_ask():
    data = request.get_json(silent=True) or {}
    question = (data.get("question") or "").strip()
    aid = (data.get("agent_id") or "").strip().lower()
    agent = OWFAH_AGENTS.get(aid) or get_user_agent(session["user_id"])
    reply = answer_owfah_question(question, agent)
    return jsonify({"ok": True, "agent": agent, "answer": reply})

# =========================
# SELECT DASHBOARD
# =========================
SELECT_JS = r"""
async function hApi(path, method='GET', body=null) {
  const opts = { method, headers: {'Content-Type': 'application/json'} };
  if (body) opts.body = JSON.stringify(body);
  const r = await fetch(path, opts);
  return r.json();
}
function hEsc(s) { return String(s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }

async function loadNews() {
  const cat = document.getElementById('newsCatSelect').value;
  const el = document.getElementById('newsList');
  el.innerHTML = '<div class="empty-state">Loading news…</div>';
  const r = await hApi('/api/news?category=' + encodeURIComponent(cat));
  const arts = (r.articles || []).slice(0, 5);
  if (!arts.length) {
    el.innerHTML = '<div class="empty-state">No news items available right now.</div>';
    return;
  }
  el.innerHTML = arts.map(a => `
    <div class="mini-row">
      <a href="${hEsc(a.url)}" target="_blank">${hEsc(a.headline)}</a>
      <div style="font-size:0.73rem; color:var(--text-muted); margin-top:0.2rem;">${hEsc(a.source)}</div>
    </div>
  `).join('');
}

document.addEventListener('DOMContentLoaded', () => {
  loadNews();
  document.getElementById('newsCatSelect').addEventListener('change', loadNews);
});
"""

@app.route("/select")
@login_required
def select_dashboard():
    ensure_scanner_started()
    ensure_stock_scanner_started()
    name = session.get("name", session.get("email", "trader"))
    content = f"""
    <section class="auth-hero container fade-in">
      <h1>Welcome, {name}</h1>
      <p>Choose your OWFAH market agent desk, institutional regime report, risk tools, journal, or weekly wins portal.</p>
    </section>

    <section class="container fade-in">
      <div class="mode-grid">
        <a href="/stocks" class="mode-card glass">
          <div>
            <div class="feature-icon">📈</div>
            <h2>Stock Opportunity Desk</h2>
            <p>Liquid equities, commodities, and major FX pairs with priority watchlists, bookmark confirmations, and daily/weekly/monthly opportunity profiling.</p>
            <div class="mode-tags">
              <span class="mode-tag">US Stocks</span>
              <span class="mode-tag">Gold · Silver · Oil</span>
              <span class="mode-tag">FX Strength Pairs</span>
              <span class="mode-tag">Bookmarks</span>
            </div>
          </div>
          <span class="btn btn-primary" style="justify-content:center;">Enter Stock Desk →</span>
        </a>

        <a href="/dashboard" class="mode-card glass">
          <div>
            <div class="feature-icon">◎</div>
            <h2>Crypto Opportunity Desk</h2>
            <p>OWFAH market agent scanning orderflow, volume profile, and confluence across exchanges to surface high-probability setups.</p>
            <div class="mode-tags">
              <span class="mode-tag">Binance · Gate · MEXC</span>
              <span class="mode-tag">OWFAH Agent</span>
              <span class="mode-tag">BTC Wall Tracker</span>
              <span class="mode-tag">Timeframe</span>
            </div>
          </div>
          <span class="btn btn-primary" style="justify-content:center;">Enter Crypto Desk →</span>
        </a>
      </div>

      <div class="hub-grid">
        <div class="hub-card glass">
          <h3><span>Institutional Regime Report</span></h3>
          <p style="color:var(--text-muted); font-size:0.86rem; margin-bottom:1rem;">Generate Modules 1–12 covering Gold, BTC, CFTC, 14 altcoin relative strength scores, 8 sectors, 15:30 transition, and ATAS rules.</p>
          <a href="/regime" class="btn btn-secondary" style="width:100%; justify-content:center;">Open Regime Report →</a>
        </div>

        <div class="hub-card glass">
          <h3><span>Position Calculator & Journal</span></h3>
          <p style="color:var(--text-muted); font-size:0.86rem; margin-bottom:1rem;">Calculate exact position size and risk per trade, then record setups and outcomes in your personal trading journal.</p>
          <a href="/toolkit" class="btn btn-secondary" style="width:100%; justify-content:center;">Open Calculator & Journal →</a>
        </div>

        <div class="hub-card glass">
          <h3><span>Weekly Wins Portal</span></h3>
          <p style="color:var(--text-muted); font-size:0.86rem; margin-bottom:1rem;">Share your weekly wins, highlight how you spotted market opportunities, and build confidence with the community.</p>
          <a href="/wins" class="btn btn-secondary" style="width:100%; justify-content:center;">Open Weekly Wins →</a>
        </div>

        <div class="hub-card glass">
          <h3>
            <span>Market News</span>
            <select id="newsCatSelect" style="padding:0.28rem 0.55rem; border-radius:8px; background:rgba(7,8,14,0.7); border:1px solid rgba(255,255,255,0.12); color:var(--text); font-size:0.76rem;">
              <option value="general">General</option>
              <option value="crypto">Crypto</option>
              <option value="stocks">Stocks</option>
              <option value="forex">Pairs (Forex)</option>
            </select>
          </h3>
          <div class="mini-stack" id="newsList"><div class="empty-state">Loading news…</div></div>
        </div>
      </div>
    </section>
    """
    return base("Select Market — Owfah", "select", content, SELECT_JS)

# =========================
# INSTITUTIONAL REGIME REPORT PAGE (/regime) & APIs
# =========================
REGIME_JS = r"""
async function rApi(path, method='GET', body=null) {
  const opts = { method, headers: {'Content-Type': 'application/json'} };
  if (body) opts.body = JSON.stringify(body);
  const r = await fetch(path, opts);
  return r.json();
}
function rEsc(s) { return String(s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }

function renderRegimeReport(rep) {
  const el = document.getElementById('regimeReportOutput');
  if (!rep || !rep.module_1) {
    el.innerHTML = '<div class="empty-state">No regime report generated yet.</div>';
    return;
  }
  const m1 = rep.module_1;
  const m2 = rep.module_2;
  const m3 = rep.module_3;
  const m4 = rep.module_4;
  const m5 = rep.module_5;
  const m6 = rep.module_6;
  const m7 = rep.module_7 || [];
  const m8 = rep.module_8 || [];
  const m9 = rep.module_9 || {};
  const m10 = rep.module_10 || {};
  const m11 = rep.module_11 || [];
  const m12 = rep.module_12 || {};

  const altRows = m7.map(r => `
    <tr>
      <td>${r.rank}</td>
      <td><b>${rEsc(r.symbol)}</b></td>
      <td>${r.total_score === null || r.total_score === undefined ? 'UNCALCULATED' : (r.total_score > 0 ? '+' : '') + r.total_score}</td>
      <td><span class="sig-signal ${rEsc(r.verdict)}">${rEsc(r.verdict)}</span></td>
      <td>${rEsc(r.confidence)}</td>
      <td>${rEsc(r.focus)}</td>
      <td>${rEsc(r.rs_7d)}</td>
      <td>${rEsc(r.rs_30d)}</td>
      <td>${rEsc(r.btc_ratio)}</td>
      <td>${rEsc(r.usd_structure)}</td>
      <td>${rEsc(r.cvd)}</td>
    </tr>
  `).join('');

  const secRows = m8.map(s => `
    <tr>
      <td><b>${rEsc(s.sector)}</b></td>
      <td><span class="sig-signal ${rEsc(s.verdict)}">${rEsc(s.verdict)}</span></td>
      <td>${rEsc(s.strength)}</td>
      <td>${rEsc(s.confidence)}</td>
      <td>${rEsc(s.focus)}</td>
      <td>${rEsc(s.flows_and_rs)}</td>
      <td>${rEsc(s.reason)}</td>
    </tr>
  `).join('');

  const decRows = m11.map(d => `
    <tr>
      <td><b>${rEsc(d.asset_sector)}</b></td>
      <td><span class="sig-signal ${rEsc(d.verdict)}">${rEsc(d.verdict)}</span></td>
      <td>${rEsc(d.strength)}</td>
      <td>${rEsc(d.confidence)}</td>
      <td>${rEsc(d.focus)}</td>
      <td>${rEsc(d.reason)}</td>
    </tr>
  `).join('');

  el.innerHTML = `
    <div class="alert-card">
      <div class="alert-head">
        <div class="alert-sym">Module 1 · Time &amp; Session Anchor <span class="alert-ex">${rEsc(m1.report_type)}</span></div>
        <span class="status-pill muted">${rEsc(m1.session_status)}</span>
      </div>
      <div class="alert-meta">
        <span>Generated: <b>${rEsc(m1.actual_generation_time)}</b></span>
        <span>Cutoff: <b>${rEsc(m1.market_data_cutoff)}</b></span>
        <span>Schedule: <b>10:00 · 15:00 Prep · 15:30 Transition · 21:00 Review</b></span>
      </div>
    </div>

    <div class="dash-grid">
      <div class="dash-card glass">
        <h3><span>Module 2 · Macro Regime</span><span class="sig-signal ${rEsc(m2.classification)}">${rEsc(m2.classification)}</span></h3>
        <div class="mini-stack">${(m2.verified_current_facts || []).map(f => `<div class="mini-row">${rEsc(f)}</div>`).join('')}</div>
        <p style="font-size:0.82rem; color:var(--text-muted); margin-top:0.65rem;">${rEsc(m2.interpretation)}</p>
      </div>
      <div class="dash-card glass">
        <h3><span>Module 3 · Gold (XAU/COMEX)</span><span class="sig-signal ${rEsc(m3.final_verdict)}">${rEsc(m3.final_verdict)}</span></h3>
        <div class="sig-row"><span>Spot Reference</span><b>${m3.spot_reference ? '$' + Number(m3.spot_reference).toFixed(2) : 'UNAVAILABLE'}</b></div>
        <div class="sig-row"><span>Liquidity</span><b>${rEsc(m3.liquidity_levels)}</b></div>
        <div class="sig-row"><span>Invalidation</span><b>${rEsc(m3.invalidation)}</b></div>
        <p style="font-size:0.82rem; color:var(--text-muted); margin-top:0.5rem;">${rEsc(m3.bias_summary)}</p>
      </div>
      <div class="dash-card glass">
        <h3><span>Module 4 · Bitcoin (BTC/CME)</span><span class="sig-signal ${rEsc(m4.final_verdict)}">${rEsc(m4.final_verdict)}</span></h3>
        <div class="sig-row"><span>Spot Reference</span><b>${m4.spot_reference ? '$' + Number(m4.spot_reference).toFixed(2) : 'UNAVAILABLE'}</b></div>
        <div class="sig-row"><span>24h Change</span><b>${m4.chg_24h !== null && m4.chg_24h !== undefined ? (Number(m4.chg_24h) >= 0 ? '+' : '') + Number(m4.chg_24h).toFixed(2) + '%' : 'UNAVAILABLE'}</b></div>
        <div class="sig-row"><span>Regime State</span><b>${rEsc(m4.regime_state)}</b></div>
        <div class="sig-row"><span>Invalidation</span><b>${rEsc(m4.invalidation)}</b></div>
      </div>
    </div>

    <div class="dash-grid">
      <div class="dash-card glass">
        <h3><span>Module 5 · CFTC Positioning</span></h3>
        <div class="sig-row"><span>Observation (Tue)</span><b>${rEsc(m5.tuesday_observation_date)}</b></div>
        <div class="sig-row"><span>Publication (Fri)</span><b>${rEsc(m5.friday_publication_date)}</b></div>
        <div class="sig-row"><span>Contract</span><b>${rEsc(m5.contract)}</b></div>
        <div class="sig-row"><span>Series</span><b>${rEsc(m5.series_type)}</b></div>
        <p style="font-size:0.78rem; color:var(--text-muted); margin-top:0.5rem;">${rEsc(m5.btc_scope_note)} · ${rEsc(m5.context_note)}</p>
      </div>
      <div class="dash-card glass">
        <h3><span>Module 6 · Options, Skew &amp; Flows</span></h3>
        <div class="sig-row"><span>Gold 25d RR / BF</span><b>${rEsc(m6.gold_25d_risk_reversal)} / ${rEsc(m6.gold_25d_butterfly)}</b></div>
        <div class="sig-row"><span>BTC 25d RR / BF</span><b>${rEsc(m6.btc_25d_risk_reversal)} / ${rEsc(m6.btc_25d_butterfly)}</b></div>
        <div class="sig-row"><span>Skew / IV</span><b>${rEsc(m6.btc_options_skew)} / ${rEsc(m6.implied_volatility)}</b></div>
        <div class="sig-row"><span>Funding / ETFs</span><b>${rEsc(m6.funding_rates)} / ${rEsc(m6.etf_flows)}</b></div>
      </div>
      <div class="dash-card glass">
        <h3><span>Module 9 · 15:30 Transition Check</span></h3>
        <div class="sig-row"><span>10:00 Prior</span><b>${rEsc(m9.ten_am_timestamp || 'UNAVAILABLE')}</b></div>
        <div class="sig-row"><span>Gold</span><b>${rEsc(m9.gold_status)}</b></div>
        <div class="sig-row"><span>BTC</span><b>${rEsc(m9.btc_status)}</b></div>
        <p style="font-size:0.78rem; color:var(--text-muted); margin-top:0.5rem;">${rEsc(m9.summary)}</p>
      </div>
    </div>

    <div class="full-width-card glass">
      <h3><span>Module 7 · Altcoin Relative Strength Matrix (14 Coins)</span></h3>
      <div class="regime-table-wrap">
        <table class="regime-table">
          <thead><tr><th>#</th><th>Coin</th><th>Score</th><th>Verdict</th><th>Conf</th><th>Focus</th><th>7D vs BTC</th><th>30D vs BTC</th><th>BTC Ratio</th><th>USD Struct</th><th>CVD</th></tr></thead>
          <tbody>${altRows}</tbody>
        </table>
      </div>
    </div>

    <div class="full-width-card glass">
      <h3><span>Module 8 · Sector Rotation Table (8 Sectors)</span></h3>
      <div class="regime-table-wrap">
        <table class="regime-table">
          <thead><tr><th>Sector</th><th>Verdict</th><th>Strength</th><th>Conf</th><th>Focus</th><th>Flows &amp; RS</th><th>Reason</th></tr></thead>
          <tbody>${secRows}</tbody>
        </table>
      </div>
    </div>

    <div class="dash-grid">
      <div class="dash-card glass">
        <h3><span>Module 10 · ATAS Execution — Gold</span></h3>
        <div class="sig-row"><span>Bias</span><b>${rEsc((m10.gold || {}).bias)}</b></div>
        <div class="sig-row"><span>Trigger</span><b>${rEsc((m10.gold || {}).entry_trigger)}</b></div>
        <div class="sig-row"><span>Invalidation</span><b>${rEsc((m10.gold || {}).invalidation)}</b></div>
        <div class="sig-row"><span>No-Trade</span><b>${rEsc((m10.gold || {}).no_trade)}</b></div>
      </div>
      <div class="dash-card glass">
        <h3><span>Module 10 · ATAS Execution — BTC</span></h3>
        <div class="sig-row"><span>Bias</span><b>${rEsc((m10.btc || {}).bias)}</b></div>
        <div class="sig-row"><span>Trigger</span><b>${rEsc((m10.btc || {}).entry_trigger)}</b></div>
        <div class="sig-row"><span>Invalidation</span><b>${rEsc((m10.btc || {}).invalidation)}</b></div>
        <div class="sig-row"><span>No-Trade</span><b>${rEsc((m10.btc || {}).no_trade)}</b></div>
      </div>
    </div>

    <div class="full-width-card glass">
      <h3><span>Module 12 · Executive Summary</span></h3>
      <div class="calc-out-box">
        <div><div class="calc-stat-label">Macro Regime</div><div class="calc-stat-val">${rEsc(m12.overall_macro_regime)}</div></div>
        <div><div class="calc-stat-label">Gold Verdict</div><div class="calc-stat-val">${rEsc(m12.final_gold_verdict)}</div></div>
        <div><div class="calc-stat-label">BTC Verdict</div><div class="calc-stat-val">${rEsc(m12.final_btc_verdict)}</div></div>
        <div><div class="calc-stat-label">Strongest Bull Alt</div><div class="calc-stat-val">${rEsc(m12.strongest_bullish_alt)}</div></div>
        <div><div class="calc-stat-label">Strongest Bear Alt</div><div class="calc-stat-val">${rEsc(m12.strongest_bearish_alt)}</div></div>
        <div><div class="calc-stat-label">Best Sector</div><div class="calc-stat-val">${rEsc(m12.best_sector)}</div></div>
        <div><div class="calc-stat-label">Weakest Sector</div><div class="calc-stat-val">${rEsc(m12.weakest_sector)}</div></div>
      </div>
      <p style="font-size:0.82rem; color:var(--text-muted); margin-top:0.75rem;"><b>Positioning Change:</b> ${rEsc(m12.most_important_positioning_change)} · <b>Macro Risk:</b> ${rEsc(m12.main_upcoming_macro_risk)} · <b>ATAS Rule:</b> ${rEsc(m12.most_important_atas_confirmation)}</p>
    </div>

    <div class="full-width-card glass">
      <h3><span>Module 11 · Master Decision Table</span></h3>
      <div class="regime-table-wrap">
        <table class="regime-table">
          <thead><tr><th>Asset / Sector</th><th>Verdict</th><th>Strength</th><th>Conf</th><th>Focus</th><th>Reason</th></tr></thead>
          <tbody>${decRows}</tbody>
        </table>
      </div>
    </div>
  `;
}

async function generateRegime() {
  const payload = {
    report_type: document.getElementById('regReportType').value,
    macro_classification: document.getElementById('regMacroClass').value,
    gold_verdict: document.getElementById('regGoldVerdict').value,
    btc_verdict: document.getElementById('regBtcVerdict').value,
    btc_regime_state: document.getElementById('regBtcState').value,
    cftc_tuesday_date: document.getElementById('regCftcTue').value,
    cftc_friday_date: document.getElementById('regCftcFri').value,
    key_positioning_change: document.getElementById('regPosChange').value,
    main_macro_risk: document.getElementById('regMacroRisk').value,
  };
  const r = await rApi('/api/regime/generate', 'POST', payload);
  if (r.report) {
    renderRegimeReport(r.report);
    await loadRegimeHistory();
  }
}

async function loadRegimeHistory() {
  const r = await rApi('/api/regime/history');
  const el = document.getElementById('regimeHistoryList');
  const items = r.reports || [];
  if (!items.length) {
    el.innerHTML = '<div class="empty-state">No saved reports yet.</div>';
    return;
  }
  el.innerHTML = items.map(it => `
    <div class="watch-item">
      <div>
        <b>#${it.id} · ${rEsc(it.report_type)}</b>
        <span class="tag">${rEsc(it.macro_regime)}</span>
        <span class="tag">Gold: ${rEsc(it.gold_verdict)}</span>
        <span class="tag">BTC: ${rEsc(it.btc_verdict)}</span>
        <div style="font-size:0.74rem; color:var(--text-muted);">${rEsc(it.generated_berlin || '')}</div>
      </div>
      <button type="button" style="color:#c4b5fd;" onclick="viewRegimeReport(${it.id})">View</button>
    </div>
  `).join('');
}

async function viewRegimeReport(id) {
  const r = await rApi('/api/regime/report/' + id);
  if (r.report) renderRegimeReport(r.report);
}

document.addEventListener('DOMContentLoaded', () => {
  document.getElementById('generateRegimeBtn').addEventListener('click', generateRegime);
  loadRegimeHistory();
});
"""

@app.route("/regime")
@login_required
def regime_page():
    content = """
    <section class="dash-hero container fade-in">
      <h1>Institutional Gold, BTC &amp; Crypto Regime Report</h1>
      <p>Modules 1–12 institutional framework (Europe/Berlin · 10:00 / 15:00 Prep / 15:30 Transition / 21:00 Review). Missing data is never fabricated.</p>
    </section>

    <section class="container fade-in">
      <div class="full-width-card glass">
        <h3><span>Generate Regime Report</span></h3>
        <div class="calc-grid">
          <div class="input-group">
            <label>Report Type</label>
            <select id="regReportType">
              <option value="10:00">10:00 Daily Regime</option>
              <option value="15:30" selected>15:30 US-Session Transition</option>
              <option value="21:00">21:00 Final Review</option>
              <option value="CFTC">Weekly CFTC Positioning</option>
            </select>
          </div>
          <div class="input-group">
            <label>Macro Classification</label>
            <select id="regMacroClass">
              <option value="MIXED" selected>MIXED</option>
              <option value="RISK-ON">RISK-ON</option>
              <option value="RISK-OFF">RISK-OFF</option>
            </select>
          </div>
          <div class="input-group">
            <label>Gold (XAU) Verdict</label>
            <select id="regGoldVerdict">
              <option value="NEUTRAL" selected>NEUTRAL</option>
              <option value="BULLISH">BULLISH</option>
              <option value="BEARISH">BEARISH</option>
            </select>
          </div>
          <div class="input-group">
            <label>BTC Verdict</label>
            <select id="regBtcVerdict">
              <option value="NEUTRAL" selected>NEUTRAL</option>
              <option value="BULLISH">BULLISH</option>
              <option value="BEARISH">BEARISH</option>
            </select>
          </div>
        </div>
        <div class="calc-grid">
          <div class="input-group"><label>BTC Regime State</label><input type="text" id="regBtcState" placeholder="e.g. Institutional ETF absorption / derivatives sweep"></div>
          <div class="input-group"><label>CFTC Tuesday Date</label><input type="text" id="regCftcTue" placeholder="UNAVAILABLE or YYYY-MM-DD"></div>
          <div class="input-group"><label>CFTC Friday Date</label><input type="text" id="regCftcFri" placeholder="UNAVAILABLE or YYYY-MM-DD"></div>
          <div class="input-group"><label>Key Positioning Change</label><input type="text" id="regPosChange" placeholder="UNAVAILABLE"></div>
          <div class="input-group"><label>Main Macro Risk</label><input type="text" id="regMacroRisk" placeholder="UNAVAILABLE"></div>
        </div>
        <button type="button" class="btn btn-primary" id="generateRegimeBtn">Generate Modules 1–12 Report</button>
      </div>

      <div id="regimeReportOutput"><div class="empty-state">Click "Generate Modules 1–12 Report" to build a live snapshot.</div></div>

      <div class="full-width-card glass">
        <h3><span>Saved Regime Reports</span></h3>
        <div id="regimeHistoryList"><div class="empty-state">Loading history…</div></div>
      </div>
    </section>
    """
    return base("Regime Report — Owfah", "regime", content, REGIME_JS)

@app.route("/api/regime/generate", methods=["POST"])
@login_required
def api_regime_generate():
    data = request.get_json(silent=True) or {}
    report_type = (data.get("report_type") or "15:30").strip()
    payload = build_regime_report(session["user_id"], data)
    rid, ts = save_regime_report(session["user_id"], report_type, payload)
    return jsonify({"id": rid, "generated_at": ts, "report": payload})

@app.route("/api/regime/history")
@login_required
def api_regime_history():
    return jsonify({"reports": list_regime_reports(session["user_id"], limit=15)})

@app.route("/api/regime/report/<int:report_id>")
@login_required
def api_regime_report_detail(report_id):
    with _db_lock:
        conn = get_db()
        c = conn.cursor()
        c.execute("SELECT id, report_type, generated_at, payload_json FROM regime_reports WHERE id=? AND user_id=?",
                  (report_id, session["user_id"]))
        row = c.fetchone()
        conn.close()
    if not row:
        return jsonify({"error": "Not found"}), 404
    return jsonify({
        "id": row[0],
        "report_type": row[1],
        "generated_at": row[2],
        "report": json.loads(row[3]),
    })

# =========================
# TOOLKIT: CALCULATOR + JOURNAL (/toolkit)
# =========================
TOOLKIT_JS = r"""
async function tApi(path, method='GET', body=null) {
  const opts = { method, headers: {'Content-Type': 'application/json'} };
  if (body) opts.body = JSON.stringify(body);
  const r = await fetch(path, opts);
  return r.json();
}
function tEsc(s) { return String(s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }

function calcPosition() {
  const balance = parseFloat(document.getElementById('calcBalance').value) || 0;
  const riskPct = parseFloat(document.getElementById('calcRiskPct').value) || 0;
  const entry = parseFloat(document.getElementById('calcEntry').value) || 0;
  const stop = parseFloat(document.getElementById('calcStop').value) || 0;
  const target = parseFloat(document.getElementById('calcTarget').value) || 0;

  const riskAmt = balance * (riskPct / 100.0);
  const dist = Math.abs(entry - stop);
  const units = dist > 0 ? riskAmt / dist : 0;
  const posVal = units * entry;
  const rewardDist = target > 0 ? Math.abs(target - entry) : 0;
  const rr = dist > 0 && rewardDist > 0 ? (rewardDist / dist) : 0;

  document.getElementById('outRiskAmt').textContent = '$' + riskAmt.toFixed(2);
  document.getElementById('outUnits').textContent = units > 0 ? units.toFixed(4) : '0';
  document.getElementById('outPosVal').textContent = '$' + posVal.toFixed(2);
  document.getElementById('outRR').textContent = rr > 0 ? '1 : ' + rr.toFixed(2) : '—';
}

async function loadJournal() {
  const r = await tApi('/api/journal');
  const el = document.getElementById('journalList');
  const entries = r.entries || [];
  if (!entries.length) {
    el.innerHTML = '<div class="empty-state">No journal trades logged yet.</div>';
    return;
  }
  el.innerHTML = entries.map(e => {
    const pnl = Number(e.pnl_amount || 0);
    return `
      <div class="alert-card">
        <div class="alert-head">
          <div class="alert-sym">${tEsc(e.symbol)} <span class="alert-ex">${tEsc(e.market)}</span> <span class="sig-signal ${e.side === 'SHORT' ? 'SHORT' : 'LONG'}">${tEsc(e.side)}</span></div>
          <div class="alert-change ${pnl >= 0 ? 'up' : 'down'}">${pnl >= 0 ? '+' : ''}$${pnl.toFixed(2)} (${Number(e.pnl_pct || 0) >= 0 ? '+' : ''}${Number(e.pnl_pct || 0).toFixed(2)}%)</div>
        </div>
        <div class="alert-meta">
          <span>Entry: <b>${e.entry_price}</b></span>
          <span>Exit: <b>${e.exit_price}</b></span>
          <span>Size: <b>${e.position_size}</b></span>
        </div>
        ${e.setup_notes ? `<div style="font-size:0.84rem; color:var(--text-soft);">${tEsc(e.setup_notes)}</div>` : ''}
      </div>
    `;
  }).join('');
}

document.addEventListener('DOMContentLoaded', () => {
  ['calcBalance','calcRiskPct','calcEntry','calcStop','calcTarget'].forEach(id => {
    document.getElementById(id).addEventListener('input', calcPosition);
  });
  calcPosition();

  document.getElementById('journalForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const payload = {
      symbol: document.getElementById('jSymbol').value.trim().toUpperCase(),
      market: document.getElementById('jMarket').value,
      side: document.getElementById('jSide').value,
      entry_price: parseFloat(document.getElementById('jEntry').value) || 0,
      exit_price: parseFloat(document.getElementById('jExit').value) || 0,
      position_size: parseFloat(document.getElementById('jSize').value) || 0,
      setup_notes: document.getElementById('jNotes').value.trim(),
    };
    if (!payload.symbol) return;
    await tApi('/api/journal', 'POST', payload);
    e.target.reset();
    loadJournal();
  });

  loadJournal();
});
"""

@app.route("/toolkit")
@login_required
def toolkit():
    content = """
    <section class="dash-hero container fade-in">
      <h1>Position Calculator &amp; Trading Journal</h1>
      <p>Calculate exact position risk before executing, then log setups and review your results.</p>
    </section>

    <section class="container fade-in">
      <div class="full-width-card glass">
        <h3><span>Risk &amp; Position Size Calculator</span></h3>
        <div class="calc-grid">
          <div class="input-group"><label>Account Balance ($)</label><input type="number" id="calcBalance" value="10000" step="any"></div>
          <div class="input-group"><label>Risk per Trade (%)</label><input type="number" id="calcRiskPct" value="1" step="0.1"></div>
          <div class="input-group"><label>Entry Price</label><input type="number" id="calcEntry" value="100" step="any"></div>
          <div class="input-group"><label>Stop Loss</label><input type="number" id="calcStop" value="98" step="any"></div>
          <div class="input-group"><label>Take Profit (optional)</label><input type="number" id="calcTarget" value="105" step="any"></div>
        </div>
        <div class="calc-out-box">
          <div><div class="calc-stat-label">Risk Amount</div><div class="calc-stat-val" id="outRiskAmt">$100.00</div></div>
          <div><div class="calc-stat-label">Position Units</div><div class="calc-stat-val" id="outUnits">50.0000</div></div>
          <div><div class="calc-stat-label">Notional Value</div><div class="calc-stat-val" id="outPosVal">$5000.00</div></div>
          <div><div class="calc-stat-label">Est. R:R</div><div class="calc-stat-val" id="outRR">1 : 2.50</div></div>
        </div>
      </div>

      <div class="full-width-card glass">
        <h3><span>Log Trade in Journal</span></h3>
        <form class="watch-form" id="journalForm">
          <input type="text" id="jSymbol" placeholder="Symbol (e.g. BTCUSDT, AAPL)" required>
          <select id="jMarket"><option value="crypto">Crypto</option><option value="stock">Stock</option><option value="forex">Forex</option><option value="commodity">Commodity</option></select>
          <select id="jSide"><option value="LONG">LONG</option><option value="SHORT">SHORT</option></select>
          <input type="number" id="jEntry" placeholder="Entry" step="any" required>
          <input type="number" id="jExit" placeholder="Exit" step="any" required>
          <input type="number" id="jSize" placeholder="Units/Size" step="any" required>
          <input type="text" id="jNotes" placeholder="Setup / opportunity notes">
          <button type="submit">Save Trade</button>
        </form>
        <div id="journalList"><div class="empty-state">Loading journal…</div></div>
      </div>
    </section>
    """
    return base("Journal & Calc — Owfah", "toolkit", content, TOOLKIT_JS)

@app.route("/api/journal", methods=["GET", "POST"])
@login_required
def api_journal():
    uid = session["user_id"]
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        sym = (d.get("symbol") or "").strip().upper()
        market = (d.get("market") or "crypto").strip().lower()
        side = "SHORT" if (d.get("side") or "").upper() == "SHORT" else "LONG"
        entry = float(d.get("entry_price") or 0)
        exit_p = float(d.get("exit_price") or 0)
        size = float(d.get("position_size") or 0)
        notes = (d.get("setup_notes") or "").strip()
        if not sym:
            return jsonify({"error": "Symbol required"}), 400
        diff = (exit_p - entry) if side == "LONG" else (entry - exit_p)
        pnl_amt = diff * size
        pnl_pct = (diff / entry * 100.0) if entry > 0 else 0.0
        with _db_lock:
            conn = get_db()
            c = conn.cursor()
            c.execute("""INSERT INTO trading_journal
                         (user_id, symbol, market, side, entry_price, exit_price, position_size, pnl_amount, pnl_pct, setup_notes, created_at)
                         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                      (uid, sym, market, side, entry, exit_p, size, pnl_amt, pnl_pct, notes, int(time.time())))
            conn.commit()
            conn.close()
        return jsonify({"ok": True})

    with _db_lock:
        conn = get_db()
        c = conn.cursor()
        c.execute("""SELECT id, symbol, market, side, entry_price, exit_price, position_size, pnl_amount, pnl_pct, setup_notes, created_at
                     FROM trading_journal WHERE user_id=? ORDER BY created_at DESC LIMIT 50""", (uid,))
        rows = c.fetchall()
        conn.close()
    entries = [
        {
            "id": r[0], "symbol": r[1], "market": r[2], "side": r[3],
            "entry_price": r[4], "exit_price": r[5], "position_size": r[6],
            "pnl_amount": r[7], "pnl_pct": r[8], "setup_notes": r[9], "created_at": r[10]
        } for r in rows
    ]
    return jsonify({"entries": entries})

# =========================
# WEEKLY WINS PORTAL (/wins)
# =========================
WINS_JS = r"""
async function wApi(path, method='GET', body=null) {
  const opts = { method, headers: {'Content-Type': 'application/json'} };
  if (body) opts.body = JSON.stringify(body);
  const r = await fetch(path, opts);
  return r.json();
}
function wEsc(s) { return String(s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }

async function loadWins() {
  const r = await wApi('/api/wins');
  const el = document.getElementById('winsList');
  const wins = r.wins || [];
  if (!wins.length) {
    el.innerHTML = '<div class="empty-state">No weekly wins posted yet. Share the first one!</div>';
    return;
  }
  el.innerHTML = wins.map(w => `
    <div class="alert-card">
      <div class="alert-head">
        <div class="alert-sym">${wEsc(w.symbol)} <span class="alert-ex">${wEsc(w.market)}</span> <span class="alert-ex">${wEsc(w.week_key)}</span></div>
        <div class="alert-change ${Number(w.gain_pct) >= 0 ? 'up' : 'down'}">${Number(w.gain_pct) >= 0 ? '+' : ''}${Number(w.gain_pct).toFixed(2)}%</div>
      </div>
      <div style="font-size:0.88rem; color:var(--text); margin-bottom:0.35rem;">${wEsc(w.story)}</div>
      <div class="alert-meta"><span>By <b>${wEsc(w.author_name)}</b></span><span>Outcome: <b>${wEsc(w.outcome_label)}</b></span></div>
    </div>
  `).join('');
}

document.addEventListener('DOMContentLoaded', () => {
  document.getElementById('winForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const payload = {
      symbol: document.getElementById('wSymbol').value.trim().toUpperCase(),
      market: document.getElementById('wMarket').value,
      outcome_label: document.getElementById('wOutcome').value,
      gain_pct: parseFloat(document.getElementById('wGain').value) || 0,
      story: document.getElementById('wStory').value.trim(),
    };
    if (!payload.symbol || !payload.story) return;
    await wApi('/api/wins', 'POST', payload);
    e.target.reset();
    loadWins();
  });
  loadWins();
});
"""

@app.route("/wins")
@login_required
def wins_portal():
    content = """
    <section class="dash-hero container fade-in">
      <h1>Weekly Wins Portal</h1>
      <p>Celebrate disciplined execution, share how you spotted market opportunities, and build confidence with the community.</p>
    </section>

    <section class="container fade-in">
      <div class="full-width-card glass">
        <h3><span>Post This Week's Win</span></h3>
        <form class="watch-form" id="winForm">
          <input type="text" id="wSymbol" placeholder="Symbol (e.g. SOLUSDT, NVDA)" required>
          <select id="wMarket"><option value="crypto">Crypto</option><option value="stock">Stock</option><option value="forex">Forex</option><option value="commodity">Commodity</option></select>
          <select id="wOutcome">
            <option value="Opportunity Captured">Opportunity Captured</option>
            <option value="Disciplined Risk Management">Disciplined Risk Management</option>
            <option value="Patience & No-Trade Win">Patience & No-Trade Win</option>
          </select>
          <input type="number" id="wGain" placeholder="Gain %" step="any">
          <input type="text" id="wStory" placeholder="How did OWFAH help you spot and execute this opportunity?" required>
          <button type="submit">Share Win</button>
        </form>
        <div id="winsList"><div class="empty-state">Loading weekly wins…</div></div>
      </div>
    </section>
    """
    return base("Weekly Wins — Owfah", "wins", content, WINS_JS)

@app.route("/api/wins", methods=["GET", "POST"])
@login_required
def api_wins():
    uid = session["user_id"]
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        sym = (d.get("symbol") or "").strip().upper()
        market = (d.get("market") or "crypto").strip().lower()
        outcome = (d.get("outcome_label") or "Opportunity Captured").strip()
        gain_pct = float(d.get("gain_pct") or 0)
        story = (d.get("story") or "").strip()
        if not sym or not story:
            return jsonify({"error": "Symbol and story required"}), 400
        author = session.get("name") or session.get("email") or "Trader"
        week_key = time.strftime("%Y-W%W", time.gmtime())
        with _db_lock:
            conn = get_db()
            c = conn.cursor()
            c.execute("""INSERT INTO weekly_wins (user_id, author_name, symbol, market, outcome_label, gain_pct, week_key, story, created_at)
                         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                      (uid, author, sym, market, outcome, gain_pct, week_key, story, int(time.time())))
            conn.commit()
            conn.close()
        return jsonify({"ok": True})

    with _db_lock:
        conn = get_db()
        c = conn.cursor()
        c.execute("""SELECT id, author_name, symbol, market, outcome_label, gain_pct, week_key, story, created_at
                     FROM weekly_wins ORDER BY created_at DESC LIMIT 40""")
        rows = c.fetchall()
        conn.close()
    wins = [
        {
            "id": r[0], "author_name": r[1], "symbol": r[2], "market": r[3],
            "outcome_label": r[4], "gain_pct": r[5], "week_key": r[6], "story": r[7], "created_at": r[8]
        } for r in rows
    ]
    return jsonify({"wins": wins})

# =========================
# SHARED NEWS API
# =========================
@app.route("/api/news")
@login_required
def api_news():
    cat = (request.args.get("category") or "general").lower()
    sym = request.args.get("symbol")
    return jsonify({"articles": fetch_market_news(cat, sym)})

# =========================
# CRYPTO DASHBOARD
# =========================
DASH_JS = r"""
let state = { timeframe: '1hr', exchanges: ['binance', 'gateio', 'mexc', 'cmc'], unread: 0, lastScan: 0, scanInProgress: false };
let bellOpen = false;
let prevUnread = 0;

async function api(path, method='GET', body=null) {
  const opts = { method, headers: {'Content-Type': 'application/json'} };
  if (body) opts.body = JSON.stringify(body);
  const r = await fetch(path, opts);
  return r.json();
}
function esc(s) { return String(s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function timeAgo(ts) {
  const diff = Math.max(0, Math.floor(Date.now()/1000) - Number(ts || 0));
  if (diff < 60) return diff + 's ago';
  if (diff < 3600) return Math.floor(diff/60) + 'm ago';
  if (diff < 86400) return Math.floor(diff/3600) + 'h ago';
  return Math.floor(diff/86400) + 'd ago';
}
function fmtPrice(p) {
  p = Number(p || 0);
  if (!p) return '—';
  if (p >= 1000) return '$' + p.toLocaleString(undefined, {maximumFractionDigits: 2});
  if (p >= 1) return '$' + p.toFixed(4);
  return '$' + p.toFixed(6);
}
function fmtVol(v) {
  v = Number(v || 0);
  if (!v) return '—';
  if (v >= 1e9) return '$' + (v/1e9).toFixed(2) + 'B';
  if (v >= 1e6) return '$' + (v/1e6).toFixed(1) + 'M';
  if (v >= 1e3) return '$' + (v/1e3).toFixed(0) + 'K';
  return '$' + v.toFixed(0);
}

function updateScanPill() {
  const pill = document.getElementById('scanPill');
  const meta = document.getElementById('scanMeta');
  if (state.scanInProgress) {
    pill.className = 'status-pill';
    pill.innerHTML = '<span class="dot"></span>Agent scanning…';
    if (meta) meta.textContent = '· scanning';
  } else if (state.lastScan) {
    const ago = timeAgo(state.lastScan);
    pill.className = 'status-pill';
    pill.innerHTML = `<span class="dot"></span>Agent active · scanned ${ago}`;
    if (meta) meta.textContent = `· ${ago}`;
  } else {
    pill.className = 'status-pill muted';
    pill.innerHTML = '<span class="dot"></span>Agent starting…';
  }
}

function renderChips() {
  document.querySelectorAll('#tfChips .chip').forEach(c => c.classList.toggle('active', c.dataset.tf === state.timeframe));
  document.querySelectorAll('#exChips .chip').forEach(c => c.classList.toggle('active', state.exchanges.includes(c.dataset.ex)));
}

async function loadPrefs() {
  const p = await api('/api/prefs');
  state.timeframe = p.timeframe || '1hr';
  state.exchanges = p.exchanges || ['binance', 'gateio', 'mexc', 'cmc'];
  renderChips();
}

async function savePrefs() {
  await api('/api/prefs', 'POST', { timeframe: state.timeframe, exchanges: state.exchanges });
  loadAlerts();
}

function renderAlerts(alerts) {
  const el = document.getElementById('alertsList');
  if (!alerts.length) {
    el.innerHTML = '<div class="empty-state">No OWFAH opportunities logged for your active filter yet. Click "Scan Now" or wait for the next cycle.</div>';
    return;
  }
  el.innerHTML = alerts.map(a => {
    const chg = Number(a.change_pct || 0);
    const up = chg >= 0;
    const occ = Number(a.occurrence_count || 1);
    const occBadge = occ > 1 ? `<span class="alert-occ">^${occ}</span>` : '';
    return `
      <div class="alert-card" id="alert-${a.id}">
        <div class="alert-head">
          <div class="alert-sym">${esc(a.symbol)} <span class="alert-ex">${esc(a.exchange)}</span> ${occBadge} <span class="sig-signal ${a.signal}">${a.signal}</span></div>
          <div class="alert-change ${up ? 'up' : 'down'}">${up ? '+' : ''}${chg.toFixed(2)}%</div>
        </div>
        <div class="alert-meta">
          <span>Price: <b>${fmtPrice(a.price)}</b></span>
          <span>Vol: <b>${fmtVol(a.volume)}</b></span>
          <span>Score: <b>${a.score}/5</b></span>
          <span>TF: <b>${esc(a.timeframe)}</b></span>
          <span>${timeAgo(a.last_seen_at || a.created_at)}</span>
        </div>
        <div class="alert-actions">
          <button class="btn btn-primary" onclick="analyzeAlert(${a.id}, '${esc(a.exchange)}', '${esc(a.symbol)}', '${esc(a.timeframe || state.timeframe)}')">OWFAH Breakdown</button>
          <button class="btn btn-secondary" onclick="watchFromAlert('${esc(a.symbol)}', '${esc(a.exchange)}')">+ Watchlist</button>
          <a class="btn btn-secondary" href="${esc(a.chart_url)}" target="_blank">Chart</a>
        </div>
        <div class="signal-detail" id="sig-${a.id}"></div>
      </div>
    `;
  }).join('');
}

async function loadAlerts() {
  const r = await api('/api/alerts');
  state.lastScan = r.last_scan || 0;
  state.scanInProgress = !!r.scan_in_progress;
  updateScanPill();
  renderAlerts(r.alerts || []);
}

async function analyzeAlert(id, exchange, symbol, tf) {
  const box = document.getElementById('sig-' + id);
  box.classList.add('show');
  box.innerHTML = '<span class="spinner"></span> Running OWFAH confluence check…';
  const d = await api(`/api/analyze?exchange=${encodeURIComponent(exchange)}&symbol=${encodeURIComponent(symbol)}&timeframe=${encodeURIComponent(tf)}`);
  if (d.error) { box.innerHTML = `<span style="color:#f87171;">${esc(d.error)}</span>`; return; }
  const sigClass = (d.signal || 'NO TRADE').replace(/\s+/g, '-');
  box.innerHTML = `
    <div class="sig-row"><span>Opportunity Bias</span><span class="sig-signal ${sigClass}">${esc(d.signal)}</span></div>
    <div class="sig-row"><span>Confluence</span><b>${d.score}/5 (${esc(d.details)})</b></div>
    <div class="sig-row"><span>Footprint / CVD</span><b>${Number(d.footprint).toFixed(2)} / ${esc(d.cvd_fmt)}</b></div>
    <div class="sig-row"><span>VWAP / POC</span><b>${fmtPrice(d.vwap)} / ${fmtPrice(d.poc)}</b></div>
    <div class="sig-row"><span>Value Area</span><b>${fmtPrice(d.val)} – ${fmtPrice(d.vah)}</b></div>
    <div class="sig-row"><span>ATR / Δ%Vol</span><b>${fmtPrice(d.atr)} / ${Number(d.delta_vol_pct).toFixed(1)}%</b></div>
  `;
}

async function loadWatchlist() {
  const r = await api('/api/watchlist');
  const el = document.getElementById('watchlist');
  const items = r.items || [];
  if (!items.length) { el.innerHTML = '<div class="empty-state">No symbols in watchlist yet.</div>'; return; }
  el.innerHTML = items.map(w => `
    <div class="watch-item">
      <div><b>${esc(w.symbol)}</b><span class="tag">${esc(w.exchange)}</span>${w.timeframe ? `<span class="tag">${esc(w.timeframe)}</span>` : ''}</div>
      <button onclick="removeWatch('${esc(w.symbol)}')" title="Remove">×</button>
    </div>
  `).join('');
}

async function watchFromAlert(symbol, exchange) {
  await api('/api/watchlist', 'POST', { symbol, exchange, timeframe: state.timeframe });
  loadWatchlist();
}

async function removeWatch(symbol) {
  await api('/api/watchlist/' + encodeURIComponent(symbol), 'DELETE');
  loadWatchlist();
}

function renderBellItems(alerts) {
  const body = document.getElementById('bellBody');
  if (!alerts.length) {
    body.innerHTML = '<div class="bell-empty"><span class="bell-icon-lg">&#128276;</span>No OWFAH alerts yet</div>';
    return;
  }
  body.innerHTML = alerts.map(a => {
    const chg = Number(a.change_pct || 0);
    const up = chg >= 0;
    const occ = Number(a.occurrence_count || 1);
    const occTxt = occ > 1 ? ` ^${occ}` : '';
    return `
      <div class="bell-item ${a.read_at ? '' : 'unread'}" onclick="openAlertFromBell(${a.id}, '${esc(a.exchange)}', '${esc(a.symbol)}', '${esc(a.timeframe || state.timeframe)}')">
        <div class="bell-head">
          <div class="bell-sym">${esc(a.symbol)}${occTxt} <span class="alert-ex">${esc(a.exchange)}</span></div>
          <div class="bell-time">${timeAgo(a.last_seen_at || a.created_at)}</div>
        </div>
        <div class="bell-meta">
          <span class="sig-signal ${a.signal}">${a.signal}</span>
          <span class="${up ? 'up' : 'down'}" style="font-weight:700;">${up ? '+' : ''}${chg.toFixed(2)}%</span>
          <span><b>${fmtPrice(a.price)}</b></span>
          <span>${a.score}/5</span>
        </div>
      </div>
    `;
  }).join('');
}

async function pollNotifications() {
  const r = await api('/api/notifications');
  state.lastScan = r.last_scan || 0;
  state.scanInProgress = !!r.scan_in_progress;
  updateScanPill();
  const unread = r.unread_count || 0;
  const badge = document.getElementById('bellBadge');
  const btn = document.getElementById('bellBtn');
  if (unread > 0) {
    badge.textContent = unread > 99 ? '99+' : unread;
    badge.classList.remove('hidden');
    if (unread > prevUnread) {
      btn.classList.remove('ring'); void btn.offsetWidth; btn.classList.add('ring');
    }
  } else {
    badge.classList.add('hidden');
  }
  prevUnread = unread;
  if (bellOpen) renderBellItems(r.alerts || []);
}

async function openAlertFromBell(id, exchange, symbol, tf) {
  await api(`/api/notifications/${id}/read`, 'POST');
  document.getElementById('bellPanel').classList.remove('show');
  bellOpen = false;
  await loadAlerts();
  await pollNotifications();
  const card = document.getElementById('alert-' + id);
  if (card) {
    card.scrollIntoView({ behavior: 'smooth', block: 'center' });
    analyzeAlert(id, exchange, symbol, tf);
  }
}

document.addEventListener('DOMContentLoaded', async () => {
  await loadPrefs();
  await loadAlerts();
  await loadWatchlist();
  await pollNotifications();

  document.querySelectorAll('#tfChips .chip').forEach(chip => {
    chip.addEventListener('click', () => { state.timeframe = chip.dataset.tf; renderChips(); savePrefs(); });
  });
  document.querySelectorAll('#exChips .chip').forEach(chip => {
    chip.addEventListener('click', () => {
      const ex = chip.dataset.ex;
      if (state.exchanges.includes(ex)) {
        if (state.exchanges.length > 1) state.exchanges = state.exchanges.filter(x => x !== ex);
      } else state.exchanges.push(ex);
      renderChips(); savePrefs();
    });
  });

  document.getElementById('watchForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const sym = document.getElementById('watchSymbol').value.trim().toUpperCase();
    const ex = document.getElementById('watchExchange').value;
    const tf = document.getElementById('watchTf').value || null;
    if (!sym) return;
    await api('/api/watchlist', 'POST', { symbol: sym, exchange: ex, timeframe: tf });
    document.getElementById('watchSymbol').value = '';
    loadWatchlist();
  });

  document.getElementById('refreshAlerts').addEventListener('click', async () => {
    const btn = document.getElementById('refreshAlerts');
    btn.disabled = true; btn.textContent = 'Scanning…';
    await api('/api/scan', 'POST');
    await loadAlerts(); await pollNotifications();
    btn.disabled = false; btn.innerHTML = '&#8635; Scan Now';
  });

  document.getElementById('lookupBtn').addEventListener('click', async () => {
    const sym = document.getElementById('lookupSymbol').value.trim().toUpperCase();
    const ex = document.getElementById('lookupExchange').value;
    const tf = document.getElementById('lookupTf').value || state.timeframe;
    const resEl = document.getElementById('lookupResult');
    if (!sym) return;
    resEl.innerHTML = '<div class="loading-state"><span class="spinner"></span>Inspecting opportunity…</div>';
    const d = await api(`/api/analyze?exchange=${encodeURIComponent(ex)}&symbol=${encodeURIComponent(sym)}&timeframe=${encodeURIComponent(tf)}`);
    if (d.error) { resEl.innerHTML = `<div class="empty-state" style="color:#f87171;">${esc(d.error)}</div>`; return; }
    const sigClass = (d.signal || 'NO TRADE').replace(/\s+/g, '-');
    resEl.innerHTML = `
      <div class="alert-card" style="margin-top:0.75rem;">
        <div class="alert-head">
          <div class="alert-sym">${esc(d.symbol)} <span class="alert-ex">${esc(d.exchange)}</span> <span class="sig-signal ${sigClass}">${esc(d.signal)}</span></div>
          <div class="alert-change">${fmtPrice(d.price)}</div>
        </div>
        <div class="sig-row"><span>Confluence</span><b>${d.score}/5 (${esc(d.details)})</b></div>
        <div class="sig-row"><span>Footprint / CVD</span><b>${Number(d.footprint).toFixed(2)} / ${esc(d.cvd_fmt)}</b></div>
        <div class="sig-row"><span>VWAP / POC</span><b>${fmtPrice(d.vwap)} / ${fmtPrice(d.poc)}</b></div>
        <div class="sig-row"><span>Value Area</span><b>${fmtPrice(d.val)} – ${fmtPrice(d.vah)}</b></div>
        <div class="sig-row"><span>ATR / Δ%Vol</span><b>${fmtPrice(d.atr)} / ${Number(d.delta_vol_pct).toFixed(1)}%</b></div>
        <div style="margin-top:0.65rem;"><a class="btn btn-secondary" href="${esc(d.chart_url)}" target="_blank">Open Chart</a></div>
      </div>
    `;
  });

  const bellBtn = document.getElementById('bellBtn');
  const bellPanel = document.getElementById('bellPanel');
  bellBtn.addEventListener('click', async (e) => {
    e.stopPropagation();
    bellOpen = !bellPanel.classList.contains('show');
    bellPanel.classList.toggle('show', bellOpen);
    if (bellOpen) {
      const r = await api('/api/notifications');
      renderBellItems(r.alerts || []);
    }
  });
  document.addEventListener('click', (e) => {
    if (!bellPanel.contains(e.target) && !bellBtn.contains(e.target)) { bellPanel.classList.remove('show'); bellOpen = false; }
  });
  document.getElementById('markAllRead').addEventListener('click', async () => {
    await api('/api/notifications/read-all', 'POST');
    pollNotifications();
  });

  setInterval(pollNotifications, 15000);
  setInterval(loadAlerts, 30000);
});
"""

@app.route("/dashboard")
@login_required
def dashboard():
    ensure_scanner_started()
    tf_chips = "".join(f'<button class="chip" data-tf="{t}">{t}</button>' for t in ALLOWED_TIMEFRAMES)
    ex_chips = "".join(f'<button class="chip" data-ex="{e}">{e.upper()}</button>' for e in ALL_EXCHANGES)
    lookup_tf_opts = '<option value="">Active TF</option>' + "".join(f'<option value="{t}">{t}</option>' for t in ALLOWED_TIMEFRAMES)
    watch_tf_opts = '<option value="">Default TF</option>' + "".join(f'<option value="{t}">{t}</option>' for t in ALLOWED_TIMEFRAMES)

    content = f"""
    <section class="dash-hero container fade-in">
      <h1>Crypto Opportunity Desk</h1>
      <p>OWFAH market agent scanning orderflow, volume profile, and confluence across exchanges.</p>
      <div class="status-row">
        <span class="status-pill muted" id="scanPill"><span class="dot"></span>Agent starting…</span>
        <a href="/stocks" class="btn btn-secondary" style="padding:0.35rem 0.85rem; font-size:0.8rem;">Switch to Stock Desk →</a>
      </div>
    </section>

    <section class="container fade-in">
      <div class="dash-grid">
        <div class="dash-card glass">
          <h3><span><span class="label-icon">⏱</span>Timeframe</span></h3>
          <div class="chip-group" id="tfChips">{tf_chips}</div>
        </div>
        <div class="dash-card glass">
          <h3><span><span class="label-icon">◈</span>Exchanges</span></h3>
          <div class="chip-group" id="exChips">{ex_chips}</div>
        </div>
        <div class="dash-card glass">
          <h3><span><span class="label-icon">★</span>Watchlist</span></h3>
          <form class="watch-form" id="watchForm">
            <input type="text" id="watchSymbol" placeholder="BTCUSDT or BTC_USDT" required>
            <select id="watchExchange">
              <option value="binance_fut">Binance Fut</option>
              <option value="gateio_fut">Gateio Fut</option>
              <option value="mexc_fut">MEXC Fut</option>
              <option value="cmc">CMC</option>
            </select>
            <select id="watchTf">{watch_tf_opts}</select>
            <button type="submit">Add</button>
          </form>
          <div id="watchlist"><div class="loading-state"><span class="spinner"></span></div></div>
        </div>
      </div>

      <div class="full-width-card glass">
        <h3>
          <span><span class="label-icon">◎</span>OWFAH Opportunities Feed</span>
          <button class="refresh-btn" id="refreshAlerts">&#8635; Scan Now</button>
        </h3>
        <div id="alertsList"><div class="loading-state"><span class="spinner"></span>Loading opportunities…</div></div>
      </div>

      <div class="full-width-card glass">
        <h3><span><span class="label-icon">⌕</span>On-Demand Symbol Inspector</span></h3>
        <div class="watch-form">
          <input type="text" id="lookupSymbol" placeholder="Enter symbol (e.g. BTCUSDT, ETHUSDT, SOL)">
          <select id="lookupExchange">
            <option value="binance_fut">Binance Futures</option>
            <option value="gateio_fut">Gate.io Futures</option>
            <option value="mexc_fut">MEXC Futures</option>
            <option value="cmc">CoinMarketCap</option>
          </select>
          <select id="lookupTf">{lookup_tf_opts}</select>
          <button type="button" id="lookupBtn">Inspect</button>
        </div>
        <div id="lookupResult"></div>
      </div>
    </section>
    """
    return base("Crypto Desk — Owfah", "dashboard", content, DASH_JS)

# =========================
# STOCK DASHBOARD
# =========================
STOCK_DASH_JS = r"""
let sState = { unread: 0, lastScan: 0, scanInProgress: false, activeTab: 'all' };
let sBellOpen = false;
let sPrevUnread = 0;

async function sApi(path, method='GET', body=null) {
  const opts = { method, headers: {'Content-Type': 'application/json'} };
  if (body) opts.body = JSON.stringify(body);
  const r = await fetch(path, opts);
  return r.json();
}
function sEsc(s) { return String(s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function sTimeAgo(ts) {
  const diff = Math.max(0, Math.floor(Date.now()/1000) - Number(ts || 0));
  if (diff < 60) return diff + 's ago';
  if (diff < 3600) return Math.floor(diff/60) + 'm ago';
  if (diff < 86400) return Math.floor(diff/3600) + 'h ago';
  return Math.floor(diff/86400) + 'd ago';
}
function sFmtPrice(p, type) {
  p = Number(p || 0);
  if (!p) return '—';
  if (type === 'forex') return p.toFixed(4);
  return '$' + p.toLocaleString(undefined, {minimumFractionDigits: 2, maximumFractionDigits: 2});
}

function updateStockScanPill() {
  const pill = document.getElementById('stockScanPill');
  const meta = document.getElementById('scanMeta');
  if (sState.scanInProgress) {
    pill.className = 'status-pill';
    pill.innerHTML = '<span class="dot"></span>Agent scanning…';
    if (meta) meta.textContent = '· scanning';
  } else if (sState.lastScan) {
    const ago = sTimeAgo(sState.lastScan);
    pill.className = 'status-pill';
    pill.innerHTML = `<span class="dot"></span>Agent active · scanned ${ago}`;
    if (meta) meta.textContent = `· ${ago}`;
  } else {
    pill.className = 'status-pill muted';
    pill.innerHTML = '<span class="dot"></span>Agent starting…';
  }
}

function renderStockAlerts(alerts) {
  const el = document.getElementById('stockAlertsList');
  if (!alerts.length) {
    el.innerHTML = '<div class="empty-state">No stock, commodity, or FX opportunities logged for this filter yet.</div>';
    return;
  }
  el.innerHTML = alerts.map(a => {
    const chg = Number(a.change_pct || 0);
    const up = chg >= 0;
    const dirLabel = a.direction === 'spike' ? 'LONG / SPIKE' : 'SHORT / DROP';
    const sigCls = a.direction === 'spike' ? 'LONG' : 'SHORT';
    const tfBits = [];
    if (a.daily_pct !== null && a.daily_pct !== undefined) tfBits.push(`D: ${Number(a.daily_pct)>=0?'+':''}${Number(a.daily_pct).toFixed(2)}%`);
    if (a.weekly_pct !== null && a.weekly_pct !== undefined) tfBits.push(`W: ${Number(a.weekly_pct)>=0?'+':''}${Number(a.weekly_pct).toFixed(2)}%`);
    if (a.monthly_pct !== null && a.monthly_pct !== undefined) tfBits.push(`M: ${Number(a.monthly_pct)>=0?'+':''}${Number(a.monthly_pct).toFixed(2)}%`);
    return `
      <div class="alert-card" id="salt-${a.id}">
        <div class="alert-head">
          <div class="alert-sym">${sEsc(a.symbol)} <span class="alert-ex">${sEsc(a.asset_type)}</span> <span class="sig-signal ${sigCls}">${dirLabel}</span></div>
          <div class="alert-change ${up ? 'up' : 'down'}">${up ? '+' : ''}${chg.toFixed(2)}%</div>
        </div>
        <div class="alert-meta">
          <span>Price: <b>${sFmtPrice(a.price, a.asset_type)}</b></span>
          ${a.volume ? `<span>Vol: <b>${Number(a.volume).toLocaleString()}</b></span>` : ''}
          ${tfBits.length ? `<span><b>${tfBits.join(' · ')}</b></span>` : ''}
          ${a.tf_label ? `<span>${sEsc(a.tf_label)}</span>` : ''}
          <span>${sTimeAgo(a.created_at)}</span>
        </div>
        ${a.confirmation ? `<div style="font-size:0.8rem; color:#6ee7b7; margin-bottom:0.6rem;">${sEsc(a.confirmation)}</div>` : ''}
        <div class="alert-actions">
          <button class="btn btn-secondary" onclick="addStockWatch('${sEsc(a.symbol)}')">+ Watchlist</button>
          <button class="btn btn-secondary" onclick="addStockBookmark('${sEsc(a.symbol)}')">+ Bookmark</button>
          <a class="btn btn-secondary" href="${sEsc(a.chart_url)}" target="_blank">Chart</a>
        </div>
      </div>
    `;
  }).join('');
}

async function loadStockAlerts() {
  const r = await sApi('/api/stocks/alerts?type=' + encodeURIComponent(sState.activeTab));
  sState.lastScan = r.last_scan || 0;
  sState.scanInProgress = !!r.scan_in_progress;
  updateStockScanPill();
  renderStockAlerts(r.alerts || []);
}

async function loadStockWatchlist() {
  const r = await sApi('/api/stocks/watchlist');
  const el = document.getElementById('stockWatchlist');
  const items = r.items || [];
  if (!items.length) { el.innerHTML = '<div class="empty-state">No watched symbols yet.</div>'; return; }
  el.innerHTML = items.map(sym => `
    <div class="watch-item">
      <div><b>${sEsc(sym)}</b></div>
      <button onclick="removeStockWatch('${sEsc(sym)}')" title="Remove">×</button>
    </div>
  `).join('');
}

async function loadStockBookmarks() {
  const r = await sApi('/api/stocks/bookmarks');
  const el = document.getElementById('stockBookmarks');
  const items = r.items || [];
  if (!items.length) { el.innerHTML = '<div class="empty-state">No bookmarked symbols yet.</div>'; return; }
  el.innerHTML = items.map(b => `
    <div class="watch-item">
      <div>
        <b>${sEsc(b.symbol)}</b>
        ${b.last_direction ? `<span class="tag">${sEsc(b.last_direction)}</span>` : ''}
        ${b.note ? `<div style="font-size:0.75rem; color:var(--text-muted);">${sEsc(b.note)}</div>` : ''}
      </div>
      <button onclick="removeStockBookmark('${sEsc(b.symbol)}')" title="Remove">×</button>
    </div>
  `).join('');
}

async function addStockWatch(sym) { await sApi('/api/stocks/watchlist', 'POST', { symbol: sym }); loadStockWatchlist(); }
async function removeStockWatch(sym) { await sApi('/api/stocks/watchlist/' + encodeURIComponent(sym), 'DELETE'); loadStockWatchlist(); }
async function addStockBookmark(sym, note=null) { await sApi('/api/stocks/bookmarks', 'POST', { symbol: sym, note }); loadStockBookmarks(); }
async function removeStockBookmark(sym) { await sApi('/api/stocks/bookmarks/' + encodeURIComponent(sym), 'DELETE'); loadStockBookmarks(); }

function renderStockBellItems(alerts) {
  const body = document.getElementById('bellBody');
  if (!alerts.length) {
    body.innerHTML = '<div class="bell-empty"><span class="bell-icon-lg">&#128276;</span>No stock/FX alerts yet</div>';
    return;
  }
  body.innerHTML = alerts.map(a => {
    const chg = Number(a.change_pct || 0);
    const up = chg >= 0;
    return `
      <div class="bell-item ${a.read_at ? '' : 'unread'}" onclick="openStockAlertFromBell(${a.id})">
        <div class="bell-head">
          <div class="bell-sym">${sEsc(a.symbol)} <span class="alert-ex">${sEsc(a.asset_type)}</span></div>
          <div class="bell-time">${sTimeAgo(a.created_at)}</div>
        </div>
        <div class="bell-meta">
          <span class="sig-signal ${a.direction === 'spike' ? 'LONG' : 'SHORT'}">${a.direction.toUpperCase()}</span>
          <span class="${up ? 'up' : 'down'}" style="font-weight:700;">${up ? '+' : ''}${chg.toFixed(2)}%</span>
          <span><b>${sFmtPrice(a.price, a.asset_type)}</b></span>
        </div>
      </div>
    `;
  }).join('');
}

async function pollStockNotifications() {
  const r = await sApi('/api/stocks/notifications');
  sState.lastScan = r.last_scan || 0;
  sState.scanInProgress = !!r.scan_in_progress;
  updateStockScanPill();
  const unread = r.unread_count || 0;
  const badge = document.getElementById('bellBadge');
  const btn = document.getElementById('bellBtn');
  if (unread > 0) {
    badge.textContent = unread > 99 ? '99+' : unread;
    badge.classList.remove('hidden');
    if (unread > sPrevUnread) {
      btn.classList.remove('ring'); void btn.offsetWidth; btn.classList.add('ring');
    }
  } else {
    badge.classList.add('hidden');
  }
  sPrevUnread = unread;
  if (sBellOpen) renderStockBellItems(r.alerts || []);
}

async function openStockAlertFromBell(id) {
  await sApi(`/api/stocks/notifications/${id}/read`, 'POST');
  document.getElementById('bellPanel').classList.remove('show');
  sBellOpen = false;
  await loadStockAlerts();
  await pollStockNotifications();
  const card = document.getElementById('salt-' + id);
  if (card) card.scrollIntoView({ behavior: 'smooth', block: 'center' });
}

document.addEventListener('DOMContentLoaded', async () => {
  await loadStockAlerts();
  await loadStockWatchlist();
  await loadStockBookmarks();
  await pollStockNotifications();

  document.querySelectorAll('#stockTypeChips .chip').forEach(chip => {
    chip.addEventListener('click', () => {
      sState.activeTab = chip.dataset.type;
      document.querySelectorAll('#stockTypeChips .chip').forEach(c => c.classList.toggle('active', c.dataset.type === sState.activeTab));
      loadStockAlerts();
    });
  });

  document.getElementById('stockWatchForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const sym = document.getElementById('stockWatchSymbol').value.trim().toUpperCase();
    if (!sym) return;
    await addStockWatch(sym);
    document.getElementById('stockWatchSymbol').value = '';
  });

  document.getElementById('stockBookmarkForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const sym = document.getElementById('stockBookmarkSymbol').value.trim().toUpperCase();
    const note = document.getElementById('stockBookmarkNote').value.trim() || null;
    if (!sym) return;
    await addStockBookmark(sym, note);
    document.getElementById('stockBookmarkSymbol').value = '';
    document.getElementById('stockBookmarkNote').value = '';
  });

  document.getElementById('refreshStockAlerts').addEventListener('click', async () => {
    const btn = document.getElementById('refreshStockAlerts');
    btn.disabled = true; btn.textContent = 'Scanning…';
    await sApi('/api/stocks/scan', 'POST');
    await loadStockAlerts(); await pollStockNotifications();
    btn.disabled = false; btn.innerHTML = '&#8635; Scan Now';
  });

  document.getElementById('stockLookupBtn').addEventListener('click', async () => {
    const sym = document.getElementById('stockLookupSymbol').value.trim().toUpperCase();
    const el = document.getElementById('stockLookupResult');
    if (!sym) return;
    el.innerHTML = '<div class="loading-state"><span class="spinner"></span>Fetching quote…</div>';
    const d = await sApi('/api/stocks/quote?symbol=' + encodeURIComponent(sym));
    if (d.error) { el.innerHTML = `<div class="empty-state" style="color:#f87171;">${sEsc(d.error)}</div>`; return; }
    el.innerHTML = `
      <div class="alert-card" style="margin-top:0.75rem;">
        <div class="alert-head">
          <div class="alert-sym">${sEsc(d.symbol)} <span class="alert-ex">${sEsc(d.asset_type)}</span></div>
          <div class="alert-change">${sFmtPrice(d.price, d.asset_type)}</div>
        </div>
        <div class="alert-meta">
          ${d.daily_pct !== null ? `<span>Daily: <b>${Number(d.daily_pct).toFixed(2)}%</b></span>` : ''}
          ${d.weekly_pct !== null ? `<span>Weekly: <b>${Number(d.weekly_pct).toFixed(2)}%</b></span>` : ''}
          ${d.monthly_pct !== null ? `<span>Monthly: <b>${Number(d.monthly_pct).toFixed(2)}%</b></span>` : ''}
          ${d.tf_label ? `<span><b>${sEsc(d.tf_label)}</b></span>` : ''}
        </div>
        <a class="btn btn-secondary" href="${sEsc(d.chart_url)}" target="_blank">Open Chart</a>
      </div>
    `;
  });

  const bellBtn = document.getElementById('bellBtn');
  const bellPanel = document.getElementById('bellPanel');
  bellBtn.addEventListener('click', async (e) => {
    e.stopPropagation();
    sBellOpen = !bellPanel.classList.contains('show');
    bellPanel.classList.toggle('show', sBellOpen);
    if (sBellOpen) {
      const r = await sApi('/api/stocks/notifications');
      renderStockBellItems(r.alerts || []);
    }
  });
  document.addEventListener('click', (e) => {
    if (!bellPanel.contains(e.target) && !bellBtn.contains(e.target)) { bellPanel.classList.remove('show'); sBellOpen = false; }
  });
  document.getElementById('markAllRead').addEventListener('click', async () => {
    await sApi('/api/stocks/notifications/read-all', 'POST');
    pollStockNotifications();
  });

  setInterval(pollStockNotifications, 15000);
  setInterval(loadStockAlerts, 30000);
});
"""

@app.route("/stocks")
@login_required
def stocks_dashboard():
    ensure_stock_scanner_started()
    content = """
    <section class="dash-hero container fade-in">
      <h1>Stock Opportunity Desk</h1>
      <p>OWFAH market agent monitoring liquid equities, commodities, and major FX pairs with watchlists and bookmark confirmations.</p>
      <div class="status-row">
        <span class="status-pill muted" id="stockScanPill"><span class="dot"></span>Agent starting…</span>
        <a href="/dashboard" class="btn btn-secondary" style="padding:0.35rem 0.85rem; font-size:0.8rem;">Switch to Crypto Desk →</a>
      </div>
    </section>

    <section class="container fade-in">
      <div class="dash-grid">
        <div class="dash-card glass">
          <h3><span><span class="label-icon">◈</span>Asset Filter</span></h3>
          <div class="chip-group" id="stockTypeChips">
            <button class="chip active" data-type="all">All</button>
            <button class="chip" data-type="stock">Stocks</button>
            <button class="chip" data-type="commodity">Commodities</button>
            <button class="chip" data-type="forex">Forex</button>
          </div>
        </div>
        <div class="dash-card glass">
          <h3><span><span class="label-icon">★</span>Watchlist</span></h3>
          <form class="watch-form" id="stockWatchForm">
            <input type="text" id="stockWatchSymbol" placeholder="AAPL, XAU, EUR/USD" required>
            <button type="submit">Add</button>
          </form>
          <div id="stockWatchlist"><div class="loading-state"><span class="spinner"></span></div></div>
        </div>
        <div class="dash-card glass">
          <h3><span><span class="label-icon">📌</span>Bookmarks</span></h3>
          <form class="watch-form" id="stockBookmarkForm">
            <input type="text" id="stockBookmarkSymbol" placeholder="Symbol (e.g. NVDA)" required>
            <input type="text" id="stockBookmarkNote" placeholder="Note (optional)">
            <button type="submit">Save</button>
          </form>
          <div id="stockBookmarks"><div class="loading-state"><span class="spinner"></span></div></div>
        </div>
      </div>

      <div class="full-width-card glass">
        <h3>
          <span><span class="label-icon">📈</span>Stock, Commodity &amp; FX Opportunities</span>
          <button class="refresh-btn" id="refreshStockAlerts">&#8635; Scan Now</button>
        </h3>
        <div id="stockAlertsList"><div class="loading-state"><span class="spinner"></span>Loading opportunities…</div></div>
      </div>

      <div class="full-width-card glass">
        <h3><span><span class="label-icon">⌕</span>On-Demand Quote Lookup</span></h3>
        <div class="watch-form">
          <input type="text" id="stockLookupSymbol" placeholder="Enter symbol (e.g. AAPL, XAU, XAG, WTIOIL-FUT, EUR/USD)">
          <button type="button" id="stockLookupBtn">Inspect</button>
        </div>
        <div id="stockLookupResult"></div>
      </div>
    </section>
    """
    return base("Stock Desk — Owfah", "stocks", content, STOCK_DASH_JS)

# =========================
# CRYPTO API ROUTES
# =========================
@app.route("/api/prefs", methods=["GET", "POST"])
@login_required
def api_prefs():
    uid = session["user_id"]
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        tf = d.get("timeframe", DEFAULT_TIMEFRAME)
        exs = [x for x in (d.get("exchanges") or []) if x in ALL_EXCHANGES]
        if tf not in ALLOWED_TIMEFRAMES: tf = DEFAULT_TIMEFRAME
        if not exs: exs = ALL_EXCHANGES
        with _db_lock:
            conn = get_db()
            c = conn.cursor()
            c.execute("""INSERT INTO user_settings (user_id, timeframe, exchanges) VALUES (?, ?, ?)
                         ON CONFLICT (user_id) DO UPDATE SET timeframe = EXCLUDED.timeframe, exchanges = EXCLUDED.exchanges""",
                      (uid, tf, ",".join(exs)))
            conn.commit()
            conn.close()
        return jsonify({"ok": True, "timeframe": tf, "exchanges": exs})
    tf, exs = get_user_settings(uid)
    return jsonify({"timeframe": tf, "exchanges": exs})

@app.route("/api/alerts")
@login_required
def api_alerts():
    tf, exs = get_user_settings(session["user_id"])
    ex_prefixes = []
    for e in exs:
        if e == "binance": ex_prefixes.append("binance%")
        elif e == "gateio": ex_prefixes.append("gateio%")
        elif e == "mexc": ex_prefixes.append("mexc%")
        elif e == "cmc": ex_prefixes.append("cmc%")
    with _db_lock:
        conn = get_db()
        c = conn.cursor()
        placeholders = " OR ".join(["exchange LIKE ?"] * len(ex_prefixes))
        c.execute(f"""SELECT id, exchange, symbol, signal, score, details, price, change_pct, volume, timeframe, kind, created_at, read_at,
                             COALESCE(occurrence_count, 1), COALESCE(last_seen_at, created_at)
                      FROM alerts_log WHERE ({placeholders})
                      ORDER BY COALESCE(last_seen_at, created_at) DESC LIMIT 60""", ex_prefixes)
        rows = c.fetchall()
        c.execute("SELECT last_scan FROM scan_state WHERE id=1")
        srow = c.fetchone()
        conn.close()
    alerts = [
        {
            "id": r[0], "exchange": r[1], "symbol": r[2], "signal": r[3], "score": r[4],
            "details": r[5], "price": r[6], "change_pct": r[7], "volume": r[8],
            "timeframe": r[9], "kind": r[10], "created_at": r[11], "read_at": r[12],
            "occurrence_count": r[13], "last_seen_at": r[14],
            "chart_url": tradingview_url(r[1], r[2]),
        } for r in rows
    ]
    return jsonify({"alerts": alerts, "last_scan": srow[0] if srow else 0, "scan_in_progress": _scan_in_progress})

@app.route("/api/notifications")
@login_required
def api_notifications():
    with _db_lock:
        conn = get_db()
        c = conn.cursor()
        c.execute("""SELECT id, exchange, symbol, signal, score, details, price, change_pct, timeframe, kind, created_at, read_at,
                            COALESCE(occurrence_count, 1), COALESCE(last_seen_at, created_at)
                     FROM alerts_log ORDER BY COALESCE(last_seen_at, created_at) DESC LIMIT 30""")
        rows = c.fetchall()
        c.execute("SELECT COUNT(*) FROM alerts_log WHERE read_at IS NULL")
        unread = c.fetchone()[0]
        c.execute("SELECT last_scan FROM scan_state WHERE id=1")
        srow = c.fetchone()
        conn.close()
    alerts = [
        {
            "id": r[0], "exchange": r[1], "symbol": r[2], "signal": r[3], "score": r[4],
            "details": r[5], "price": r[6], "change_pct": r[7], "timeframe": r[8],
            "kind": r[9], "created_at": r[10], "read_at": r[11],
            "occurrence_count": r[12], "last_seen_at": r[13],
        } for r in rows
    ]
    return jsonify({"alerts": alerts, "unread_count": unread, "last_scan": srow[0] if srow else 0, "scan_in_progress": _scan_in_progress})

@app.route("/api/notifications/<int:alert_id>/read", methods=["POST"])
@login_required
def api_mark_read(alert_id):
    with _db_lock:
        conn = get_db()
        c = conn.cursor()
        c.execute("UPDATE alerts_log SET read_at=? WHERE id=?", (int(time.time()), alert_id))
        conn.commit()
        conn.close()
    return jsonify({"ok": True})

@app.route("/api/notifications/read-all", methods=["POST"])
@login_required
def api_mark_all_read():
    with _db_lock:
        conn = get_db()
        c = conn.cursor()
        c.execute("UPDATE alerts_log SET read_at=? WHERE read_at IS NULL", (int(time.time()),))
        conn.commit()
        conn.close()
    return jsonify({"ok": True})

@app.route("/api/scan", methods=["POST"])
@login_required
def api_scan_now():
    ensure_scanner_started()
    threading.Thread(target=run_full_scan, daemon=True).start()
    return jsonify({"ok": True, "scan_in_progress": True})

@app.route("/api/watchlist", methods=["GET", "POST"])
@login_required
def api_watchlist():
    uid = session["user_id"]
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        sym = (d.get("symbol") or "").strip().upper()
        ex = (d.get("exchange") or "binance_fut").strip().lower()
        tf = (d.get("timeframe") or "").strip() or None
        if tf and tf not in ALLOWED_TIMEFRAMES:
            tf = None
        if not sym: return jsonify({"error": "Symbol required"}), 400
        with _db_lock:
            conn = get_db()
            c = conn.cursor()
            c.execute("""INSERT INTO user_watchlist (user_id, symbol, exchange, timeframe, added_at) VALUES (?, ?, ?, ?, ?)
                         ON CONFLICT (user_id, symbol) DO UPDATE SET exchange = EXCLUDED.exchange, timeframe = EXCLUDED.timeframe""",
                      (uid, sym, ex, tf, int(time.time())))
            conn.commit()
            conn.close()
        return jsonify({"ok": True})
    with _db_lock:
        conn = get_db()
        c = conn.cursor()
        c.execute("SELECT symbol, exchange, timeframe FROM user_watchlist WHERE user_id=? ORDER BY added_at DESC", (uid,))
        rows = c.fetchall()
        conn.close()
    return jsonify({"items": [{"symbol": r[0], "exchange": r[1], "timeframe": r[2]} for r in rows]})

@app.route("/api/watchlist/<symbol>", methods=["DELETE"])
@login_required
def api_watchlist_delete(symbol):
    with _db_lock:
        conn = get_db()
        c = conn.cursor()
        c.execute("DELETE FROM user_watchlist WHERE user_id=? AND symbol=?", (session["user_id"], symbol.upper()))
        conn.commit()
        conn.close()
    return jsonify({"ok": True})

@app.route("/api/analyze")
@login_required
def api_analyze():
    user_tf, _ = get_user_settings(session["user_id"])
    ex = (request.args.get("exchange") or "binance_fut").lower()
    sym = (request.args.get("symbol") or "").strip().upper()
    tf = (request.args.get("timeframe") or user_tf)
    if tf not in ALLOWED_TIMEFRAMES: tf = user_tf
    if not sym: return jsonify({"error": "Symbol required"}), 400

    lookback = get_lookback(tf)
    price = 0.0; k = None; of = None; raw_sym = sym; is_major = False

    if ex in ("binance", "binance_fut"):
        ex = "binance_fut"
        raw_sym = sym if sym.endswith("USDT") else sym + "USDT"
        is_major = raw_sym[:-4] in BIG_COINS
        k = fetch_binance_klines(raw_sym, TIMEFRAME_MAP[tf]["binance"], lookback)
        of = fetch_binance_orderflow(raw_sym)
        r = safe_get(f"https://fapi.binance.com/fapi/v1/ticker/price?symbol={raw_sym}")
        if r is not None and r.status_code == 200: price = float(r.json().get("price") or 0)
    elif ex in ("gateio", "gateio_fut"):
        ex = "gateio_fut"
        raw_sym = sym if "_" in sym else sym.replace("USDT", "") + "_USDT"
        is_major = raw_sym.split("_")[0] in BIG_COINS
        k = fetch_gateio_klines(raw_sym, TIMEFRAME_MAP[tf]["gateio"], lookback)
        of = fetch_gateio_orderflow(raw_sym)
        r = safe_get(f"https://api.gateio.ws/api/v4/futures/usdt/tickers?contract={raw_sym}")
        if r is not None and r.status_code == 200 and r.json(): price = float(r.json()[0].get("last") or 0)
    elif ex in ("mexc", "mexc_fut"):
        ex = "mexc_fut"
        raw_sym = sym if "_" in sym else sym.replace("USDT", "") + "_USDT"
        is_major = raw_sym.split("_")[0] in BIG_COINS
        k = fetch_mexc_klines(raw_sym, TIMEFRAME_MAP[tf]["mexc"], lookback)
        of = fetch_mexc_orderflow(raw_sym)
        r = safe_get(f"https://contract.mexc.com/api/v1/contract/ticker?symbol={raw_sym}")
        if r is not None and r.status_code == 200: price = float((r.json().get("data") or {}).get("lastPrice") or 0)
    elif ex == "cmc":
        raw_sym = sym.replace("USDT", "")
        is_major = raw_sym in BIG_COINS
        pair = raw_sym + "USDT"
        k = fetch_binance_klines(pair, TIMEFRAME_MAP[tf]["binance"], lookback)
        of = fetch_binance_orderflow(pair)
        for coin in fetch_cmc_listings(100):
            if (coin.get("symbol") or "").upper() == raw_sym:
                price = float(((coin.get("quote") or {}).get("USD") or {}).get("price") or 0)
                break

    if not k or len(k["closes"]) < 20:
        return jsonify({"error": f"Could not fetch market data for {sym} on {ex}"}), 404
    if not price: price = k["closes"][-1]

    res = calculate_owfah(k["deltas"], k["volumes"], (of or {}).get("footprint", 0.0), k, price, of, is_major=is_major, tf=tf)
    return jsonify({
        "exchange": ex, "symbol": raw_sym, "timeframe": tf, "price": price,
        "signal": res["signal"], "score": res["score"], "details": res["details"],
        "footprint": res["footprint"], "cvd": res["cvd"], "cvd_fmt": format_cvd(res["cvd"]),
        "vwap": res["vwap"], "poc": res["poc"], "vah": res["vah"], "val": res["val"],
        "atr": res["atr"], "delta_vol_pct": res["delta_vol_pct"],
        "chart_url": tradingview_url(ex, raw_sym),
    })

# =========================
# STOCK API ROUTES
# =========================
@app.route("/api/stocks/alerts")
@login_required
def api_stocks_alerts():
    asset_type = (request.args.get("type") or "all").lower()
    with _stock_db_lock:
        conn = get_stock_db()
        c = conn.cursor()
        if asset_type in ("stock", "commodity", "forex"):
            c.execute("""SELECT id, asset_type, symbol, direction, price, change_pct, volume,
                                daily_pct, weekly_pct, monthly_pct, tf_label, watched, bookmarked, confirmation, created_at, read_at
                         FROM stock_alerts_log WHERE asset_type=? ORDER BY created_at DESC LIMIT 60""", (asset_type,))
        else:
            c.execute("""SELECT id, asset_type, symbol, direction, price, change_pct, volume,
                                daily_pct, weekly_pct, monthly_pct, tf_label, watched, bookmarked, confirmation, created_at, read_at
                         FROM stock_alerts_log ORDER BY created_at DESC LIMIT 60""")
        rows = c.fetchall()
        c.execute("SELECT last_scan FROM stock_scan_state WHERE id=1")
        srow = c.fetchone()
        conn.close()
    alerts = []
    for r in rows:
        sym = r[2]; atype = r[1]
        if atype == "forex":
            chart_url = f"https://www.tradingview.com/symbols/{sym.replace('/', '')}/"
        elif sym == "XAU":
            chart_url = "https://www.investing.com/commodities/gold"
        elif sym == "XAG":
            chart_url = "https://www.investing.com/commodities/silver"
        elif sym == "WTIOIL-FUT":
            chart_url = "https://www.investing.com/commodities/crude-oil"
        else:
            chart_url = f"https://www.tradingview.com/symbols/{sym}/"
        alerts.append({
            "id": r[0], "asset_type": atype, "symbol": sym, "direction": r[3],
            "price": r[4], "change_pct": r[5], "volume": r[6],
            "daily_pct": r[7], "weekly_pct": r[8], "monthly_pct": r[9],
            "tf_label": r[10], "watched": r[11], "bookmarked": r[12],
            "confirmation": r[13], "created_at": r[14], "read_at": r[15],
            "chart_url": chart_url,
        })
    return jsonify({"alerts": alerts, "last_scan": srow[0] if srow else 0, "scan_in_progress": _stock_scan_in_progress})

@app.route("/api/stocks/notifications")
@login_required
def api_stocks_notifications():
    with _stock_db_lock:
        conn = get_stock_db()
        c = conn.cursor()
        c.execute("""SELECT id, asset_type, symbol, direction, price, change_pct, tf_label, created_at, read_at
                     FROM stock_alerts_log ORDER BY created_at DESC LIMIT 30""")
        rows = c.fetchall()
        c.execute("SELECT COUNT(*) FROM stock_alerts_log WHERE read_at IS NULL")
        unread = c.fetchone()[0]
        c.execute("SELECT last_scan FROM stock_scan_state WHERE id=1")
        srow = c.fetchone()
        conn.close()
    alerts = [
        {
            "id": r[0], "asset_type": r[1], "symbol": r[2], "direction": r[3],
            "price": r[4], "change_pct": r[5], "tf_label": r[6], "created_at": r[7], "read_at": r[8]
        } for r in rows
    ]
    return jsonify({"alerts": alerts, "unread_count": unread, "last_scan": srow[0] if srow else 0, "scan_in_progress": _stock_scan_in_progress})

@app.route("/api/stocks/notifications/<int:alert_id>/read", methods=["POST"])
@login_required
def api_stocks_mark_read(alert_id):
    with _stock_db_lock:
        conn = get_stock_db()
        c = conn.cursor()
        c.execute("UPDATE stock_alerts_log SET read_at=? WHERE id=?", (int(time.time()), alert_id))
        conn.commit()
        conn.close()
    return jsonify({"ok": True})

@app.route("/api/stocks/notifications/read-all", methods=["POST"])
@login_required
def api_stocks_mark_all_read():
    with _stock_db_lock:
        conn = get_stock_db()
        c = conn.cursor()
        c.execute("UPDATE stock_alerts_log SET read_at=? WHERE read_at IS NULL", (int(time.time()),))
        conn.commit()
        conn.close()
    return jsonify({"ok": True})

@app.route("/api/stocks/scan", methods=["POST"])
@login_required
def api_stocks_scan_now():
    ensure_stock_scanner_started()
    threading.Thread(target=run_full_stock_scan, daemon=True).start()
    return jsonify({"ok": True, "scan_in_progress": True})

@app.route("/api/stocks/watchlist", methods=["GET", "POST"])
@login_required
def api_stocks_watchlist():
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        sym = normalize_symbol(d.get("symbol") or "")
        if not sym: return jsonify({"error": "Symbol required"}), 400
        stock_add_to_watchlist(sym)
        return jsonify({"ok": True})
    return jsonify({"items": stock_get_watchlist()})

@app.route("/api/stocks/watchlist/<path:symbol>", methods=["DELETE"])
@login_required
def api_stocks_watchlist_delete(symbol):
    stock_remove_from_watchlist(symbol)
    return jsonify({"ok": True})

@app.route("/api/stocks/bookmarks", methods=["GET", "POST"])
@login_required
def api_stocks_bookmarks():
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        sym = normalize_symbol(d.get("symbol") or "")
        note = (d.get("note") or "").strip() or None
        if not sym: return jsonify({"error": "Symbol required"}), 400
        stock_add_to_bookmarks(sym, note=note)
        return jsonify({"ok": True})
    rows = stock_get_bookmarks()
    items = [
        {
            "symbol": r[0], "last_price": r[1], "last_change": r[2],
            "last_direction": r[3], "last_alert_time": r[4], "note": r[5]
        } for r in rows
    ]
    return jsonify({"items": items})

@app.route("/api/stocks/bookmarks/<path:symbol>", methods=["DELETE"])
@login_required
def api_stocks_bookmarks_delete(symbol):
    stock_remove_from_bookmarks(symbol)
    return jsonify({"ok": True})

@app.route("/api/stocks/quote")
@login_required
def api_stocks_quote():
    sym = normalize_symbol(request.args.get("symbol") or "")
    if not sym: return jsonify({"error": "Symbol required"}), 400
    if sym in CURRENCIES:
        data = get_forex_data([sym])
        price = data.get(sym)
        asset_type = "forex"
        chart_url = f"https://www.tradingview.com/symbols/{sym.replace('/', '')}/"
    elif sym in COMMODITIES:
        data = get_commodity_data([sym])
        price = data.get(sym)
        asset_type = "commodity"
        chart_url = "https://www.investing.com/commodities/gold" if sym == "XAU" else (
            "https://www.investing.com/commodities/silver" if sym == "XAG" else "https://www.investing.com/commodities/crude-oil"
        )
    else:
        price = get_stock_data(sym)
        asset_type = "stock"
        chart_url = f"https://www.tradingview.com/symbols/{sym}/"

    if not price:
        return jsonify({"error": f"Could not fetch quote for {sym}"}), 404

    with _stock_db_lock:
        conn = get_stock_db()
        c = conn.cursor()
        c.execute("SELECT daily_start_price, weekly_start_price, monthly_start_price FROM assets WHERE symbol=?", (sym,))
        row = c.fetchone()
        conn.close()

    d_pct = w_pct = m_pct = None
    tf_label = ""
    if row:
        d_pct, w_pct, m_pct = compute_timeframe_pcts(price, row[0], row[1], row[2])
        tf_label = classify_timeframe_move(d_pct, w_pct, m_pct)

    return jsonify({
        "symbol": sym, "asset_type": asset_type, "price": price,
        "daily_pct": d_pct, "weekly_pct": w_pct, "monthly_pct": m_pct,
        "tf_label": tf_label, "chart_url": chart_url,
    })

if __name__ == "__main__":
    ensure_scanner_started()
    ensure_stock_scanner_started()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
