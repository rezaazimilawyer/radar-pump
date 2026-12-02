#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
hold_radar.py — رادار هولد ۱ تا ۴ هفته KCEX
شکار ارزهای KCEX که ۲ تا ۴ هفته در کف آرام و فشرده بوده‌اند و تازه روی کندل ۴ ساعته / روزانه با حجم بالا بیدار شده‌اند.
شامل:
- تحلیل ساختار کف ۲ تا ۴ هفته‌ای و بریک‌آوت ۴ ساعته/روزانه با دیتای OHLCV واقعی GeckoTerminal
- محاسبه نقطه ورود (و ناحیه پولبک)، حد ضرر ساختاری و ۲ تارگت (۱-۲ هفته و ۲-۴ هفته)
- حالت --backtest برای تست پشت‌صحنه روی داده‌های گذشته بدون نیاز به ارسال تلگرام
"""

import os
import json
import time
import html
import threading
import statistics
import argparse
import urllib.request
import urllib.error
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

# ================== تنظیمات عمومی ==================
DEFAULT_CHAINS = {
    "solana", "base", "bsc", "ethereum",
    "arbitrum", "avalanche", "optimism", "polygon"
}
CHAIN_ALIASES = {
    "eth": "ethereum",
    "polygon_pos": "polygon",
    "matic": "polygon",
    "avax": "avalanche",
    "arb": "arbitrum",
    "op": "optimism",
    "sol": "solana",
}
GECKO_NETWORK_MAP = {
    "solana": "solana",
    "bsc": "bsc",
    "base": "base",
    "ethereum": "eth",
    "arbitrum": "arbitrum",
    "avalanche": "avax",
    "optimism": "optimism",
    "polygon": "polygon_pos",
}
TRUSTED_QUOTES = {
    "USDT", "USDC", "USD1", "DAI", "BUSD",
    "SOL", "WSOL", "BNB", "WBNB", "ETH", "WETH", "AVAX", "WAVAX", "POL", "WMATIC"
}
IGNORE_SYMBOLS = {
    "USDT", "USDC", "DAI", "FDUSD", "TUSD", "USDE", "BUSD",
    "BTC", "ETH", "WBTC", "WETH", "STETH", "SOL", "BNB", "XRP", "PAXG", "XAUT"
}

KCEX_CACHE_FILE = "kcex_hold_cache.json"
KCEX_CACHE_TTL = 2 * 3600       # کش لیست KCEX: ۲ ساعت
SENT_CACHE_FILE = "hold_sent_cache.json"
DEFAULT_COOLDOWN_HOURS = 72     # جلوگیری از ارسال تکراری سیگنال هولد تا ۷۲ ساعت

MAX_COINGECKO_PAGES = 12
CG_PAGE_DELAY = 3.0
CG_MAX_RETRIES = 3

MIN_KCEX_VOL_24H = 30_000       # حداقل ۳۰ هزار دلار حجم ۲۴ ساعته در KCEX
MAX_PRICE_DIFF = 0.18
PUMP_MAX_PRICE_DIFF = 0.40
PUMP_DIFF_MIN_LIQ = 50_000

DEX_WORKERS = 4
DEX_MIN_INTERVAL = 0.28
GECKO_DELAY = 6.2               # ~۱۰ درخواست در دقیقه مطابق محدودیت عمومی GeckoTerminal برای جلوگیری از 429

MIN_LIQUIDITY = 30_000          # حداقل ۳۰ هزار دلار نقدینگی برای معامله چند هفته‌ای
MIN_MCAP = 200_000              # حداقل ۲۰۰ هزار دلار مارکت‌کپ
MAX_MCAP = 1_000_000_000        # حداکثر ۱ میلیارد دلار مارکت‌کپ

# --- پیش‌فیلتر بیدار شدن از کف روی DexScreener ---
PRE_MIN_VOL_24H = 20_000
PRE_MIN_CHG_6H = 1.5
PRE_MIN_CHG_24H = 3.0
PRE_MAX_CHG_24H = 45.0
PRE_MAX_CHG_6H = 35.0

# --- پارامترهای الگوی کف آرام ۲-۴ هفته‌ای + بریک‌آوت ۴ ساعته / روزانه ---
MIN_BASE_DAYS = 14              # حداقل ۱۴ روز (۲ هفته) سابقه کف آرام
MAX_BASE_DAYS = 28              # تا ۲۸ روز (۴ هفته)
MAX_BASE_RANGE_PCT = 52.0       # حداکثر نوسان کلوزهای کف (٪) برای اینکه کف «آرام» محسوب شود
MAX_AVG_DAILY_RANGE_PCT = 14.0  # میانگین نوسان روزانه در کف نباید وحشیانه باشد
MAX_BASE_PRE_TREND_PCT = 22.0   # کف نباید خودش در حال پامپ پیوسته بوده باشد
MAX_ABOVE_BASE_HIGH_PCT = 24.0  # اگر بیش از ۲۴٪ بالای سقف کف رفته، دیگر دیر است
MIN_ABOVE_BASE_HIGH_PCT = -6.0  # اجازه ورود نزدیک سقف کف یا درست پس از شکست آن
MAX_FROM_BASE_LOW_PCT = 22.0    # فاصله کل از کف پایه نباید بیش از ۲۲٪ شده باشد

MIN_H4_VOL_SPIKE = 2.4          # حداقل ۲.۴ برابر میانگین حجم ۴ ساعته کف
MIN_H4_CANDLE_CHG = 2.2         # حداقل +۲.۲٪ رشد روی کندل ۴ ساعته بریک‌آوت
MIN_DAILY_VOL_SPIKE = 1.8       # حداقل ۱.۸ برابر میانه حجم روزانه کف
MIN_DAILY_CANDLE_CHG = 3.8      # حداقل +۳.۸٪ رشد روی کندل روزانه (در حالت شکست روزانه)
MIN_CLOSE_POS = 0.45            # کلوز کندل بریک‌آوت باید در نیمه بالایی بدنه/بازه باشد (ضد شدو فیک)

# --- پارامترهای مدیریت ریسک هولد ۱-۴ هفته ---
HOLD_SL_MIN_PCT = 7.0
HOLD_SL_MAX_PCT = 18.0
HOLD_TP1_MIN_RR = 1.8
HOLD_TP2_MIN_RR = 3.2

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; HoldRadar/1.0)",
    "Accept": "application/json",
}

_dex_rate_lock = threading.Lock()
_dex_last_call = 0.0


def _to_float(val, default=0.0):
    try:
        if val is None or val == "":
            return default
        return float(val)
    except (TypeError, ValueError):
        return default


def _to_int(val, default=0):
    try:
        if val is None or val == "":
            return default
        return int(float(val))
    except (TypeError, ValueError):
        return default


def http_get_json(url: str, timeout: int = 15, retries: int = 2, backoff: float = 10.0, extra_headers=None):
    headers = dict(HEADERS)
    if extra_headers:
        headers.update(extra_headers)
    last_err = None
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code == 429 and attempt < retries:
                wait = backoff * attempt
                print(f"[WARN] 429 Rate Limit — صبر {wait:.0f} ثانیه (تلاش {attempt}/{retries})...")
                time.sleep(wait)
                continue
            raise
        except Exception as e:
            last_err = e
            if attempt < retries:
                time.sleep(2.0 * attempt)
                continue
            raise
    raise last_err


def load_kcex_cache():
    if not os.path.exists(KCEX_CACHE_FILE):
        return None
    try:
        with open(KCEX_CACHE_FILE, "r", encoding="utf-8") as f:
            payload = json.load(f)
        ts = _to_float(payload.get("ts"))
        tokens = payload.get("tokens") or {}
        if tokens and (time.time() - ts) < KCEX_CACHE_TTL:
            print(f"[INFO] لیست KCEX از کش خوانده شد ({len(tokens)} ارز).")
            return tokens
    except Exception as e:
        print(f"[WARN] خطا در خواندن کش KCEX: {e}")
    return None


def save_kcex_cache(tokens: dict):
    try:
        with open(KCEX_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump({"ts": time.time(), "tokens": tokens}, f)
    except Exception as e:
        print(f"[WARN] خطا در ذخیره کش KCEX: {e}")


def load_sent_cache(cooldown_sec: int):
    if not os.path.exists(SENT_CACHE_FILE) or cooldown_sec <= 0:
        return {}
    try:
        with open(SENT_CACHE_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        now = time.time()
        return {
            k: v for k, v in raw.items()
            if isinstance(v, dict) and (now - _to_float(v.get("ts"))) < cooldown_sec
        }
    except Exception:
        return {}


def save_sent_cache(cache: dict):
    try:
        with open(SENT_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(cache, f)
    except Exception as e:
        print(f"[WARN] خطا در ذخیره کش پیام‌های ارسالی: {e}")


def fetch_kcex_tokens(force_refresh: bool = False):
    if not force_refresh:
        cached = load_kcex_cache()
        if cached:
            return cached

    cg_api_key = os.environ.get("COINGECKO_API_KEY", "").strip()
    extra_headers = {"x-cg-demo-api-key": cg_api_key} if cg_api_key else None

    tokens = {}
    for page in range(1, MAX_COINGECKO_PAGES + 1):
        url = f"https://api.coingecko.com/api/v3/exchanges/kcex/tickers?page={page}"
        try:
            data = http_get_json(
                url, timeout=20, retries=CG_MAX_RETRIES, backoff=15.0, extra_headers=extra_headers
            )
        except Exception as e:
            print(f"[WARN] توقف در صفحه {page} از KCEX: {e}")
            break

        tickers = data.get("tickers") or []
        if not tickers:
            break

        for tk in tickers:
            base = (tk.get("base") or "").upper().strip()
            target = (tk.get("target") or "").upper().strip()
            if target != "USDT" or not base or base in IGNORE_SYMBOLS:
                continue
            price = _to_float((tk.get("converted_last") or {}).get("usd") or tk.get("last"))
            vol = _to_float((tk.get("converted_volume") or {}).get("usd"))
            if price <= 0:
                continue
            if base not in tokens or vol > tokens[base]["vol_24h"]:
                tokens[base] = {
                    "price": price,
                    "vol_24h": vol,
                    "coin_id": tk.get("coin_id") or "",
                    "mcap": _to_float(tk.get("coin_mcap_usd")),
                }

        if len(tickers) < 100:
            break
        time.sleep(CG_PAGE_DELAY)

    if tokens:
        save_kcex_cache(tokens)
    return tokens


def fetch_dex_pairs(symbol: str):
    global _dex_last_call
    with _dex_rate_lock:
        now = time.monotonic()
        wait = DEX_MIN_INTERVAL - (now - _dex_last_call)
        if wait > 0:
            time.sleep(wait)
        _dex_last_call = time.monotonic()

    q = urllib.parse.quote(symbol)
    url = f"https://api.dexscreener.com/latest/dex/search?q={q}"
    try:
        data = http_get_json(url, timeout=12, retries=2, backoff=3.0)
        return data.get("pairs") or []
    except Exception:
        return []


def select_best_pair(pairs: list, sym: str, allowed_chains: set, kcex_price: float):
    best_pair = None
    best_rank = -1.0
    for p in pairs:
        chain = (p.get("chainId") or "").lower()
        base_sym = (p.get("baseToken", {}).get("symbol") or "").upper().strip()
        if base_sym != sym or chain not in allowed_chains:
            continue

        dex_price = _to_float(p.get("priceUsd"))
        if dex_price <= 0:
            continue

        liq = _to_float((p.get("liquidity") or {}).get("usd"))
        chg_obj = p.get("priceChange") or {}
        chg_1h = abs(_to_float(chg_obj.get("h1")))
        chg_24h = abs(_to_float(chg_obj.get("h24")))
        diff = abs(dex_price - kcex_price) / kcex_price
        is_fast = liq >= PUMP_DIFF_MIN_LIQ and (chg_1h >= 15.0 or chg_24h >= 25.0)
        max_diff = PUMP_MAX_PRICE_DIFF if is_fast else MAX_PRICE_DIFF
        if diff > max_diff:
            continue

        vol_obj = p.get("volume") or {}
        vol_24h = _to_float(vol_obj.get("h24"))
        vol_6h = _to_float(vol_obj.get("h6"))
        quote_sym = (p.get("quoteToken", {}).get("symbol") or "").upper().strip()
        quote_bonus = 1.25 if quote_sym in TRUSTED_QUOTES else 0.75
        activity_mult = 0.02 if vol_24h < 1000.0 else 1.0
        rank_score = (liq * 0.5 + vol_24h * 0.25 + vol_6h * 0.8 + 1.0) * quote_bonus * activity_mult
        if rank_score > best_rank:
            best_rank = rank_score
            best_pair = p

    return best_pair


def fetch_geckoterminal_ohlcv(dex_chain: str, pair_addr: str, timeframe: str, aggregate: int, limit: int):
    """دریافت کندل‌های OHLCV از GeckoTerminal با مرتب‌سازی نزولی (جدیدترین کندل در ایندکس ۰)"""
    gt_net = GECKO_NETWORK_MAP.get(dex_chain)
    if not gt_net or not pair_addr:
        return []
    url = (
        f"https://api.geckoterminal.com/api/v2/networks/{gt_net}/pools/"
        f"{pair_addr}/ohlcv/{timeframe}?aggregate={aggregate}&limit={limit}"
    )
    extra_headers = {"Accept": "application/json;version=20230203"}
    try:
        payload = http_get_json(url, timeout=15, retries=3, backoff=10.0, extra_headers=extra_headers)
        ohlcv = ((payload.get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
        ohlcv.sort(key=lambda c: _to_float(c[0]), reverse=True)
        return ohlcv
    except Exception:
        return []


def fetch_btc_1d_context():
    """دریافت تغییر ۲۴ ساعته BTC برای نمایش وضعیت بازار کلی"""
    endpoints = [
        ("okx", "https://www.okx.com/api/v5/market/candles?instId=BTC-USDT&bar=1D&limit=3"),
        ("gate", "https://api.gateio.ws/api/v4/spot/candlesticks?currency_pair=BTC_USDT&interval=1d&limit=3"),
    ]
    for src, url in endpoints:
        try:
            res = http_get_json(url, timeout=10, retries=1)
            if src == "okx":
                candles = res.get("data") or []
                if len(candles) >= 2:
                    o = _to_float(candles[0][1])
                    c = _to_float(candles[0][4])
                    if o > 0:
                        return (c - o) / o * 100.0
            else:
                if isinstance(res, list) and len(res) >= 1:
                    last = res[-1]
                    o = _to_float(last[5])
                    c = _to_float(last[2])
                    if o > 0:
                        return (c - o) / o * 100.0
        except Exception:
            continue
    return None


def _candle_fields(c):
    return (
        _to_float(c[0]),  # ts
        _to_float(c[1]),  # open
        _to_float(c[2]),  # high
        _to_float(c[3]),  # low
        _to_float(c[4]),  # close
        _to_float(c[5]),  # volume_usd
    )


def analyze_hold_setup(daily_candles: list, h4_candles: list, min_base_days: int = MIN_BASE_DAYS):
    """
    تحلیل الگوی «کف آرام ۲ تا ۴ هفته‌ای + بیدارشدن تازه روی کندل ۴ ساعته/روزانه با حجم بالا».
    هر دو لیست کندل باید به‌صورت نزولی (جدیدترین در ایندکس ۰) مرتب باشند.
    خروجی: (result_dict, reject_reason)
    """
    if len(daily_candles) < min_base_days + 2 or len(h4_candles) < min_base_days * 6:
        return None, "insufficient_history"

    # پنجره شکست اخیر vs پنجره پایه ۲-۴ هفته‌ای
    d0 = _candle_fields(daily_candles[0])
    d1 = _candle_fields(daily_candles[1])
    h0 = _candle_fields(h4_candles[0])
    h1 = _candle_fields(h4_candles[1])

    # قیمت فعلی برابر کلوز آخرین کندل
    price = h0[4] if h0[4] > 0 else d0[4]
    if price <= 0:
        return None, "bad_price"

    # پایه ۲ تا ۴ هفته‌ای (بدون ۲ روز اخیر)
    base_days = daily_candles[2 : min(2 + MAX_BASE_DAYS, len(daily_candles))]
    if len(base_days) < min_base_days:
        return None, "insufficient_history"

    base_opens = [_candle_fields(c)[1] for c in base_days if _candle_fields(c)[1] > 0]
    base_highs = [_candle_fields(c)[2] for c in base_days if _candle_fields(c)[2] > 0]
    base_lows = [_candle_fields(c)[3] for c in base_days if _candle_fields(c)[3] > 0]
    base_closes = [_candle_fields(c)[4] for c in base_days if _candle_fields(c)[4] > 0]
    base_dvols = [_candle_fields(c)[5] for c in base_days]

    if len(base_closes) < min_base_days or not base_highs or not base_lows:
        return None, "insufficient_history"

    base_high = max(base_highs)
    base_low = min(base_lows)
    base_close_high = max(base_closes)
    base_close_low = min(base_closes)
    base_median = statistics.median(base_closes)
    if base_median <= 0 or base_low <= 0 or base_close_high <= 0:
        return None, "bad_price"

    # ۱) بررسی آرام‌بودن و فشردگی کف (۲ تا ۴ هفته)
    base_range_pct = (base_close_high - base_close_low) / base_median * 100.0
    if base_range_pct > MAX_BASE_RANGE_PCT:
        return None, "base_too_volatile"

    daily_ranges_pct = [
        (_candle_fields(c)[2] - _candle_fields(c)[3]) / _candle_fields(c)[4] * 100.0
        for c in base_days
        if _candle_fields(c)[4] > 0
    ]
    avg_daily_range = sum(daily_ranges_pct) / len(daily_ranges_pct)
    if avg_daily_range > MAX_AVG_DAILY_RANGE_PCT:
        return None, "base_too_volatile"

    # کف نباید در حال پامپ مستمر قبل از امروز بوده باشد
    mid_idx = len(base_closes) // 2
    recent_base_avg = sum(base_closes[:mid_idx]) / mid_idx
    earlier_base_avg = sum(base_closes[mid_idx:]) / max(1, len(base_closes) - mid_idx)
    base_pre_trend = ((recent_base_avg - earlier_base_avg) / earlier_base_avg * 100.0) if earlier_base_avg > 0 else 0.0
    if base_pre_trend > MAX_BASE_PRE_TREND_PCT:
        return None, "already_trending_in_base"

    # بررسی «در کف بودن» نسبت به کل تاریخچه موجود (تا ۴۵ روز)
    full_hist = daily_candles[2:]
    period_high = max(_candle_fields(c)[2] for c in full_hist)
    period_low = min(_candle_fields(c)[3] for c in full_hist if _candle_fields(c)[3] > 0)
    is_near_bottom = True
    if period_high > period_low * 1.15:
        base_pos_in_period = (base_median - period_low) / (period_high - period_low)
        if base_pos_in_period > 0.58:
            is_near_bottom = False
    if not is_near_bottom:
        return None, "not_at_bottom"

    # ۲) بررسی موقعیت قیمت فعلی نسبت به کف (نباید خیلی دور شده باشد)
    above_base_high_pct = (price - base_close_high) / base_close_high * 100.0
    from_base_low_pct = (price - base_low) / base_low * 100.0
    if above_base_high_pct > MAX_ABOVE_BASE_HIGH_PCT or from_base_low_pct > MAX_FROM_BASE_LOW_PCT:
        return None, "late_breakout"
    if above_base_high_pct < MIN_ABOVE_BASE_HIGH_PCT:
        return None, "still_below_breakout"

    # ۳) بررسی حجم و کندل بیدارشدن روی ۴ ساعته و روزانه
    base_h4 = h4_candles[4 : min(4 + len(base_days) * 6, len(h4_candles))]
    base_h4_vols = [_candle_fields(c)[5] for c in base_h4 if _candle_fields(c)[5] > 0]
    base_d_vols_pos = [v for v in base_dvols if v > 0]
    if len(base_h4_vols) < 24 or len(base_d_vols_pos) < 7:
        return None, "low_base_activity"

    med_vol_4h = max(statistics.median(base_h4_vols), 500.0)
    med_vol_1d = max(statistics.median(base_d_vols_pos), 2_000.0)

    # بهترین کندل ۴ ساعته فعال (فعلی یا بسته شده قبلی)
    h4_candidates = []
    for hc in (h0, h1):
        _, o, h, l, c, v = hc
        if o > 0 and c > o:
            chg = (c - o) / o * 100.0
            close_pos = (c - l) / max(h - l, 1e-12)
            spk = v / med_vol_4h
            h4_candidates.append((spk, chg, close_pos, v))

    best_h4 = max(h4_candidates, key=lambda x: x[0]) if h4_candidates else (0.0, 0.0, 0.0, 0.0)
    h4_spike, h4_chg, h4_close_pos, h4_vol = best_h4

    # کندل روزانه فعلی یا دیروز
    d_candidates = []
    for dc in (d0, d1):
        _, o, h, l, c, v = dc
        if o > 0 and c > o:
            chg = (c - o) / o * 100.0
            close_pos = (c - l) / max(h - l, 1e-12)
            spk = v / med_vol_1d
            d_candidates.append((spk, chg, close_pos, v))

    best_d = max(d_candidates, key=lambda x: x[0]) if d_candidates else (0.0, 0.0, 0.0, 0.0)
    d_spike, d_chg, d_close_pos, d_vol = best_d

    # شرط بیدار شدن: یا جهش قوی ۴ ساعته + تایید روزانه مثبت، یا شکست پرحجم روزانه
    h4_wake = (
        h4_spike >= MIN_H4_VOL_SPIKE
        and h4_chg >= MIN_H4_CANDLE_CHG
        and h4_close_pos >= MIN_CLOSE_POS
        and d0[4] >= d0[1] * 0.99  # کندل روزانه قرمز عمیق نباشد
    )
    daily_wake = (
        d_spike >= MIN_DAILY_VOL_SPIKE
        and d_chg >= MIN_DAILY_CANDLE_CHG
        and d_close_pos >= MIN_CLOSE_POS
        and h4_spike >= 1.0
        and h4_chg >= 0.0
    )

    if not (h4_wake or daily_wake):
        return None, "no_volume_breakout"

    # ۴) محاسبه ورود، حد ضرر و ۲ تارگت برای هولد ۱ تا ۴ هفته
    # حد ضرر ساختاری زیر سوئینگ ۲ روز اخیر یا کف میانه پایه
    recent_lows_4h = [_candle_fields(c)[3] for c in h4_candles[:12] if _candle_fields(c)[3] > 0]
    swing_low_48h = min(recent_lows_4h) if recent_lows_4h else base_low
    structural_sl = min(swing_low_48h * 0.985, base_close_high * 0.94)
    structural_sl = max(structural_sl, base_low * 0.97)

    sl_dist = (price - structural_sl) / price
    sl_dist = max(HOLD_SL_MIN_PCT / 100.0, min(HOLD_SL_MAX_PCT / 100.0, sl_dist))
    sl = price * (1.0 - sl_dist)
    risk = price - sl

    # عرض پایه و مقاومت ۴۵ روزه برای تخمین منطقی تارگت ۱ و ۲
    base_width = max(base_close_high - base_low, price * 0.08)
    tp1_struct = max(price + 1.8 * risk, base_close_high + 1.1 * base_width)
    if period_high > price * 1.12 and period_high < tp1_struct * 1.25:
        tp1 = max(price + HOLD_TP1_MIN_RR * risk, period_high * 0.98)
    else:
        tp1 = tp1_struct

    tp2 = max(price + HOLD_TP2_MIN_RR * risk, tp1 + 1.2 * risk, base_close_high + 2.2 * base_width)

    retest_low = max(sl * 1.03, min(price * 0.97, base_close_high * 0.99))
    retest_high = min(price, max(retest_low, base_close_high * 1.02))

    # ۵) امتیازدهی ۰ تا ۱۰۰
    score = 0.0
    # فشردگی و آرامش کف (تا ۲۵ امتیاز)
    score += min(25.0, max(5.0, 25.0 - max(0.0, base_range_pct - 12.0) * 0.5))
    # طول مدت کف آرام + نزدیک کف بودن (تا ۱۵ امتیاز)
    score += min(15.0, (len(base_days) / MAX_BASE_DAYS) * 15.0)
    # جهش حجم ۴ ساعته و روزانه (تا ۳۰ امتیاز)
    vol_score = min(18.0, (h4_spike / 5.0) * 18.0) + min(12.0, (d_spike / 3.5) * 12.0)
    score += min(30.0, vol_score)
    # کیفیت بریک‌آوت (نزدیک نقطه شکست + کلوز قوی، تا ۲۰ امتیاز)
    breakout_freshness = 12.0 if -1.0 <= above_base_high_pct <= 10.0 else (
        8.0 if above_base_high_pct <= 18.0 else 4.0
    )
    candle_quality = min(8.0, max(h4_close_pos, d_close_pos) * 8.0)
    score += breakout_freshness + candle_quality
    # عمق حجم پایه (تا ۱۰ امتیاز)
    score += min(10.0, (med_vol_1d / 50_000.0) * 10.0)

    trigger_type = "4H+1D" if (h4_wake and daily_wake) else ("4H" if h4_wake else "1D")

    return {
        "score": round(min(100.0, score), 1),
        "trigger_type": trigger_type,
        "price": price,
        "base_days": len(base_days),
        "base_low": base_low,
        "base_high": base_close_high,
        "base_range_pct": round(base_range_pct, 1),
        "above_base_pct": round(above_base_high_pct, 1),
        "h4_spike": round(h4_spike, 2),
        "h4_chg": round(h4_chg, 2),
        "d_spike": round(d_spike, 2),
        "d_chg": round(d_chg, 2),
        "med_vol_1d": med_vol_1d,
        "entry": price,
        "retest_low": retest_low,
        "retest_high": retest_high,
        "sl": sl,
        "sl_pct": -(sl_dist * 100.0),
        "tp1": tp1,
        "tp1_pct": (tp1 - price) / price * 100.0,
        "tp1_rr": (tp1 - price) / max(risk, 1e-12),
        "tp2": tp2,
        "tp2_pct": (tp2 - price) / price * 100.0,
        "tp2_rr": (tp2 - price) / max(risk, 1e-12),
    }, None


def call_gemini(prompt: str):
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return ""
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
    for model in ("gemini-3.8-flash", "gemini-3-flash-preview", "gemini-2.5-flash"):
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={urllib.parse.quote(api_key)}"
        )
        req = urllib.request.Request(
            url, data=body, headers={"Content-Type": "application/json"}, method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                res = json.loads(resp.read().decode("utf-8"))
                text = res["candidates"][0]["content"]["parts"][0]["text"].strip()
                return html.escape(text)
        except urllib.error.HTTPError as e:
            if e.code != 404:
                break
        except Exception:
            continue
    return ""


def get_hold_gemini_note(t: dict):
    prompt = (
        f"ارز {t['symbol']} روی شبکه {t['chain']} پس از {t['base_days']} روز آرامش در کف (رنج {t['base_range_pct']:.1f}%) "
        f"با جهش حجم ۴ ساعته {t['h4_spike']:.1f}x و روزانه {t['d_spike']:.1f}x بیدار شده است. "
        f"فاصله از سقف کف: {t['above_base_pct']:+.1f}%، نقدینگی ${t['liquidity']:,.0f} و مارکت‌کپ ${t['mcap']:,.0f}. "
        f"در حداکثر ۲ جمله کوتاه فارسی، کیفیت این بریک‌آوت برای هولد ۱ تا ۴ هفته و ریسک اصلی آن را بگو."
    )
    return call_gemini(prompt)


def send_telegram(text: str):
    token = os.environ.get("TG_TOKEN") or os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TG_CHAT") or os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("[WARN] TG_TOKEN یا TG_CHAT تنظیم نشده؛ پیام ارسال نشد.")
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode("utf-8")
    req = urllib.request.Request(url, data=payload, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        resp.read()
    return True


def run_backtest(pool_list: list, min_score: float = 55.0):
    """
    بک‌تست walk-forward روی داده‌های واقعی تاریخی GeckoTerminal بدون سوگیری آینده (No Lookahead).
    روی ۳۰ تا ۴۵ روز تاریخچه، نقاط گذشته را اسکن کرده و نتیجه ۷ تا ۲۱ روز بعدی را می‌سنجد.
    """
    print(f"\n[BACKTEST] شروع تست پشت‌صحنه روی {len(pool_list)} ارز واقعی KCEX...")
    signals = []
    tested_pools = 0

    for item in pool_list:
        sym = item["symbol"]
        chain = item["chain"]
        addr = item["pair_address"]
        daily = fetch_geckoterminal_ohlcv(chain, addr, "day", 1, 45)
        time.sleep(GECKO_DELAY)
        if len(daily) < 22:
            continue
        h4 = fetch_geckoterminal_ohlcv(chain, addr, "hour", 4, 180)
        time.sleep(GECKO_DELAY)

        if len(h4) < 120:
            continue
        tested_pools += 1

        # اسکن روی روزهای گذشته (از ۲۱ روز قبل تا ۴ روز قبل)
        cooldown_until_idx = 999
        for d_idx in range(len(daily) - 16, 3, -1):
            if d_idx > cooldown_until_idx:
                continue
            d_slice = daily[d_idx:]
            bar_ts = _candle_fields(d_slice[0])[0]
            h4_slice = [c for c in h4 if _candle_fields(c)[0] <= bar_ts + 86400]
            if len(h4_slice) < 84:
                continue

            res, _ = analyze_hold_setup(d_slice, h4_slice, min_base_days=14)
            if not res or res["score"] < min_score:
                continue

            # شبیه‌سازی آینده روی کندل‌های روزانه پس از سیگنال (d_idx - 1 تا max(0, d_idx - 21))
            future_bars = list(reversed(daily[max(0, d_idx - 21) : d_idx]))
            if len(future_bars) < 3:
                continue

            entry = res["entry"]
            sl = res["sl"]
            tp1 = res["tp1"]
            tp2 = res["tp2"]

            hit_sl = False
            hit_tp1 = False
            hit_tp2 = False
            max_high = entry
            min_low = entry

            for fb in future_bars:
                _, _, fh, fl, fc, _ = _candle_fields(fb)
                if fh > max_high:
                    max_high = fh
                if fl > 0 and fl < min_low:
                    min_low = fl
                if fl > 0 and fl <= sl and not hit_tp1:
                    hit_sl = True
                    break
                if fh >= tp1:
                    hit_tp1 = True
                if fh >= tp2:
                    hit_tp2 = True
                    break

            mfe_pct = (max_high - entry) / entry * 100.0
            mae_pct = (min_low - entry) / entry * 100.0
            outcome = "TP2" if hit_tp2 else ("TP1" if hit_tp1 else ("SL" if hit_sl else "OPEN"))
            signals.append({
                "symbol": sym,
                "score": res["score"],
                "trigger": res["trigger_type"],
                "days_ago": d_idx,
                "outcome": outcome,
                "mfe_pct": round(mfe_pct, 1),
                "mae_pct": round(mae_pct, 1),
                "tp1_pct": round(res["tp1_pct"], 1),
                "sl_pct": round(res["sl_pct"], 1),
            })
            cooldown_until_idx = d_idx - 5  # جلوگیری از ثبت چند سیگنال پشت‌سرهم روی یک شکست

    total = len(signals)
    wins = sum(1 for s in signals if s["outcome"] in ("TP1", "TP2"))
    tp2_cnt = sum(1 for s in signals if s["outcome"] == "TP2")
    losses = sum(1 for s in signals if s["outcome"] == "SL")
    opens = sum(1 for s in signals if s["outcome"] == "OPEN")
    avg_mfe = (sum(s["mfe_pct"] for s in signals) / total) if total else 0.0
    avg_mae = (sum(s["mae_pct"] for s in signals) / total) if total else 0.0

    print(f"\n[BACKTEST RESULT] استخرهای بررسی‌شده: {tested_pools} | کل سیگنال‌های تاریخی: {total}")
    if total > 0:
        closed = wins + losses
        wr = (wins / closed * 100.0) if closed > 0 else 0.0
        print(
            f"  • برد (TP1+): {wins} (TP2: {tp2_cnt}) | باخت (SL): {losses} | باز: {opens}\n"
            f"  • وین‌ریت معاملات بسته‌شده: {wr:.1f}%\n"
            f"  • میانگین بیشترین رشد بعدی (MFE): {avg_mfe:+.1f}% | میانگین بیشترین افت (MAE): {avg_mae:+.1f}%"
        )
        for s in signals[:15]:
            print(
                f"    - {s['symbol']} ({s['days_ago']}d ago | {s['trigger']} | score={s['score']}): "
                f"{s['outcome']} | MFE={s['mfe_pct']:+.1f}% | MAE={s['mae_pct']:+.1f}% "
                f"(TP1={s['tp1_pct']:+.1f}%, SL={s['sl_pct']:+.1f}%)"
            )
    else:
        print("  • در نمونه فعلی سیگنالی ثبت نشد (می‌توانید تعداد نمونه را افزایش دهید).")


def main():
    parser = argparse.ArgumentParser(description="KCEX 1-4 Week Hold Radar (Quiet Bottom Breakout)")
    parser.add_argument("--chains", nargs="+", default=list(DEFAULT_CHAINS))
    parser.add_argument("--top", type=int, default=8)
    parser.add_argument("--send-above", type=float, default=55.0)
    parser.add_argument("--min-kcex-vol", type=float, default=MIN_KCEX_VOL_24H)
    parser.add_argument("--cooldown-hours", type=int, default=DEFAULT_COOLDOWN_HOURS)
    parser.add_argument("--max-gecko", type=int, default=15, help="سقف استعلام OHLCV از GeckoTerminal در هر اجرا")
    parser.add_argument("--refresh-kcex", action="store_true")
    parser.add_argument("--telegram", action="store_true")
    parser.add_argument("--backtest", action="store_true", help="اجرای بک‌تست روی تاریخچه واقعی KCEX")
    parser.add_argument("--backtest-samples", type=int, default=18, help="تعداد ارز نمونه برای بک‌تست")
    args, _ = parser.parse_known_args()

    allowed_chains = {CHAIN_ALIASES.get(c.lower(), c.lower()) for c in args.chains}
    cooldown_sec = max(0, args.cooldown_hours) * 3600
    sent_cache = load_sent_cache(cooldown_sec)

    now_iso = datetime.now(timezone.utc).isoformat()
    print(f"[{now_iso}] شروع اسکن هولد ۱ تا ۴ هفته KCEX (کف آرام + بریک‌آوت ۴ ساعته/روزانه)...")

    btc_1d = fetch_btc_1d_context()
    if btc_1d is not None:
        print(f"[INFO] وضعیت روزانه BTC: {btc_1d:+.2f}%")

    kcex_tokens = fetch_kcex_tokens(force_refresh=args.refresh_kcex)
    print(f"[INFO] تعداد کل ارزهای KCEX: {len(kcex_tokens)}")

    eligible = []
    for sym, info in kcex_tokens.items():
        if _to_float(info.get("vol_24h")) >= args.min_kcex_vol:
            eligible.append((sym, info["price"], _to_float(info.get("vol_24h"))))

    dex_results = {}
    with ThreadPoolExecutor(max_workers=DEX_WORKERS) as executor:
        future_map = {
            executor.submit(fetch_dex_pairs, sym): (sym, price, vol24)
            for sym, price, vol24 in eligible
        }
        for fut in as_completed(future_map):
            sym, kcex_price, kcex_vol_24h = future_map[fut]
            try:
                dex_results[sym] = (kcex_price, kcex_vol_24h, fut.result())
            except Exception:
                dex_results[sym] = (kcex_price, kcex_vol_24h, [])

    pre_candidates = []
    backtest_pool = []
    stats = {
        "no_pair": 0,
        "bad_liq_mcap": 0,
        "not_waking_prefilter": 0,
        "insufficient_history": 0,
        "base_too_volatile": 0,
        "already_trending_in_base": 0,
        "not_at_bottom": 0,
        "late_breakout": 0,
        "still_below_breakout": 0,
        "low_base_activity": 0,
        "no_volume_breakout": 0,
        "low_score": 0,
        "cooldown_skipped": 0,
    }

    for sym, (kcex_price, kcex_vol_24h, pairs) in dex_results.items():
        best_pair = select_best_pair(pairs, sym, allowed_chains, kcex_price)
        if not best_pair:
            stats["no_pair"] += 1
            continue

        liq = _to_float((best_pair.get("liquidity") or {}).get("usd"))
        mcap = _to_float(best_pair.get("marketCap") or best_pair.get("fdv"))
        if liq < MIN_LIQUIDITY or mcap < MIN_MCAP or mcap > MAX_MCAP:
            stats["bad_liq_mcap"] += 1
            continue

        vol_obj = best_pair.get("volume") or {}
        vol_6h = _to_float(vol_obj.get("h6"))
        vol_24h = _to_float(vol_obj.get("h24"))
        chg_obj = best_pair.get("priceChange") or {}
        chg_6h = _to_float(chg_obj.get("h6"))
        chg_24h = _to_float(chg_obj.get("h24"))

        chain = (best_pair.get("chainId") or "").lower()
        pair_addr = best_pair.get("pairAddress") or ""
        if not pair_addr or chain not in GECKO_NETWORK_MAP:
            stats["no_pair"] += 1
            continue

        base_item = {
            "symbol": sym,
            "chain": chain,
            "pair_address": pair_addr,
            "address": best_pair.get("baseToken", {}).get("address") or "",
            "price": _to_float(best_pair.get("priceUsd"), kcex_price),
            "kcex_vol_24h": kcex_vol_24h,
            "dex_vol_6h": vol_6h,
            "dex_vol_24h": vol_24h,
            "chg_6h": chg_6h,
            "chg_24h": chg_24h,
            "liquidity": liq,
            "mcap": mcap,
            "url": best_pair.get("url") or "",
            "wake_rank": (vol_6h / max(vol_24h / 4.0, 1000.0)) * max(1.0, chg_6h),
        }
        backtest_pool.append(base_item)

        waking_price = (chg_6h >= PRE_MIN_CHG_6H or chg_24h >= PRE_MIN_CHG_24H)
        not_overheated = (chg_24h <= PRE_MAX_CHG_24H and chg_6h <= PRE_MAX_CHG_6H)
        vol_active = (vol_24h >= PRE_MIN_VOL_24H and (vol_6h >= (vol_24h / 4.0) * 1.1 or chg_24h >= 5.0))
        if not (waking_price and not_overheated and vol_active):
            stats["not_waking_prefilter"] += 1
            continue

        pre_candidates.append(base_item)

    if args.backtest:
        backtest_pool.sort(key=lambda x: x["kcex_vol_24h"], reverse=True)
        run_backtest(backtest_pool[: args.backtest_samples], min_score=args.send_above)
        return

    pre_candidates.sort(key=lambda x: x["wake_rank"], reverse=True)
    targets = pre_candidates[: args.max_gecko]
    print(f"[INFO] کاندیداهای در حال بیدار شدن برای بررسی تاریخچه ۳۰-۴۵ روزه: {len(targets)} از {len(pre_candidates)}")

    final_candidates = []
    for item in targets:
        daily = fetch_geckoterminal_ohlcv(item["chain"], item["pair_address"], "day", 1, 45)
        time.sleep(GECKO_DELAY)
        if len(daily) < MIN_BASE_DAYS + 2:
            stats["insufficient_history"] += 1
            continue
        h4 = fetch_geckoterminal_ohlcv(item["chain"], item["pair_address"], "hour", 4, 180)
        time.sleep(GECKO_DELAY)

        res, rej = analyze_hold_setup(daily, h4)
        if not res:
            stats[rej or "no_volume_breakout"] += 1
            continue

        if res["score"] < args.send_above:
            stats["low_score"] += 1
            continue

        if item["symbol"] in sent_cache:
            stats["cooldown_skipped"] += 1
            continue

        final_candidates.append({**item, **res})

    final_candidates.sort(key=lambda x: x["score"], reverse=True)
    top_list = final_candidates[: args.top]

    print(f"[INFO] تعداد سیگنال‌های معتبر هولد ۱-۴ هفته: {len(final_candidates)}")
    print("[STATS] آمار بررسی:", json.dumps(stats, ensure_ascii=False))

    cache_updated = False
    for t in top_list:
        kcex_url = f"https://www.kcex.com/exchange/{t['symbol']}_USDT"
        if t["chain"] == "solana":
            sec_url = f"https://rugcheck.xyz/tokens/{t['address']}"
            sec_name = "RugCheck"
        else:
            sec_url = f"https://tokensniffer.com/token/{t['chain']}/{t['address']}"
            sec_name = "TokenSniffer"

        btc_line = f"\n🌐 وضعیت BTC روزانه: <b>{btc_1d:+.1f}%</b>" if btc_1d is not None else ""
        ai_note = get_hold_gemini_note(t)

        msg = (
            f"💎🟢 <b>رادار هولد ۱ تا ۴ هفته KCEX (خروج از کف آرام)</b>\n\n"
            f"🪙 <b>{t['symbol']}</b> ({t['chain'].upper()}) | امتیاز: <b>{t['score']}/100</b> | ماشه: <b>{t['trigger_type']}</b>\n"
            f"💵 قیمت فعلی: <b>${t['price']:.6g}</b>\n"
            f"🧱 کف آرام: <b>{t['base_days']} روز</b> (بازه نوسان <b>{t['base_range_pct']:.1f}%</b> | فاصله از سقف کف <b>{t['above_base_pct']:+.1f}%</b>)\n"
            f"🔥 بیدارشدن حجم: کندل ۴ساعته <b>{t['h4_spike']:.1f}x</b> ({t['h4_chg']:+.1f}%) | روزانه <b>{t['d_spike']:.1f}x</b> ({t['d_chg']:+.1f}%)\n"
            f"📊 میانه حجم روزانه کف: <b>${t['med_vol_1d']:,.0f}</b> | حجم ۲۴ساعته KCEX: <b>${t['kcex_vol_24h']:,.0f}</b>\n"
            f"💧 نقدینگی: <b>${t['liquidity']:,.0f}</b> | 📊 مارکت‌کپ: <b>${t['mcap']:,.0f}</b>{btc_line}\n\n"
            f"🎯 <b>پلن هولد ۱ تا ۴ هفته:</b>\n"
            f"• ورود فعلی: <b>${t['entry']:.6g}</b> (محدوده پولبک: <b>${t['retest_low']:.6g} – ${t['retest_high']:.6g}</b>)\n"
            f"• حد ضرر: <b>${t['sl']:.6g}</b> (<b>{t['sl_pct']:+.1f}%</b>)\n"
            f"• تارگت ۱ (۱–۲ هفته): <b>${t['tp1']:.6g}</b> (<b>{t['tp1_pct']:+.1f}%</b> | R/R 1:{t['tp1_rr']:.1f})\n"
            f"• تارگت ۲ (۲–۴ هفته): <b>${t['tp2']:.6g}</b> (<b>{t['tp2_pct']:+.1f}%</b> | R/R 1:{t['tp2_rr']:.1f})\n\n"
            f"🏦 <a href=\"{kcex_url}\">معامله در KCEX</a> | 🔗 <a href=\"{t['url']}\">DexScreener</a> | 🛡️ <a href=\"{sec_url}\">{sec_name}</a>"
        )
        if ai_note:
            msg += f"\n\n🤖 <b>تحلیل کوتاه:</b>\n{ai_note}"

        if args.telegram:
            try:
                if send_telegram(msg):
                    sent_cache[t["symbol"]] = {"ts": time.time(), "score": t["score"]}
                    cache_updated = True
                    print(f"[OK] ارسال شد به تلگرام (هولد): {t['symbol']} | امتیاز {t['score']} | {t['trigger_type']}")
            except Exception as e:
                print(f"[ERR] خطا در ارسال تلگرام برای {t['symbol']}: {e}")
        else:
            print(
                f"[DRY-RUN HOLD] {t['symbol']} | score={t['score']} | {t['trigger_type']} | "
                f"base={t['base_days']}d ({t['base_range_pct']:.1f}%) | 4h={t['h4_spike']:.1f}x | "
                f"entry=${t['entry']:.6g} | SL={t['sl_pct']:+.1f}% | TP1={t['tp1_pct']:+.1f}% | TP2={t['tp2_pct']:+.1f}%"
            )

    if cache_updated:
        save_sent_cache(sent_cache)


if __name__ == "__main__":
    main()
