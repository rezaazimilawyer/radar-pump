#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pump_radar.py — رادار جهش حجم ۵ دقیقه‌ای + پامپ/ریزش تدریجی ۳۰ دقیقه‌ای (KCEX + DexScreener + GeckoTerminal + پول هوشمند)
"""

import os
import json
import time
import html
import threading
import argparse
import urllib.request
import urllib.error
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

# ================== تنظیمات فیلتر آلتکوین‌های KCEX ==================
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
# نگاشت نام شبکه از DexScreener به GeckoTerminal API v2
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

KCEX_CACHE_FILE = "kcex_cache.json"
KCEX_CACHE_TTL = 30 * 60     # اعتبار کش: ۳۰ دقیقه
SENT_CACHE_FILE = "radar_sent_cache.json"
DEFAULT_COOLDOWN_MIN = 45    # جلوگیری از ارسال تکراری یک ارز تا ۴۵ دقیقه (مگر جهش امتیاز >= ۱۵)

MAX_COINGECKO_PAGES = 12     # بررسی همهٔ صفحات KCEX (هر صفحه تا ۱۰۰ ارز)
CG_PAGE_DELAY = 3.0          # مکث بین صفحه‌های CoinGecko
CG_MAX_RETRIES = 3           # تعداد تلاش مجدد در صورت دریافت 429

MIN_KCEX_VOL_24H = 25_000    # حداقل ۲۵ هزار دلار حجم ۲۴ ساعته در KCEX (حذف جفت‌ارزهای بسیار کم‌عمق)
MAX_PRICE_DIFF = 0.18        # حداکثر ۱۸٪ اختلاف قیمت عادی با کش KCEX (جلوگیری از تطبیق توکن همنام جعلی)
PUMP_MAX_PRICE_DIFF = 0.40   # حداکثر ۴۰٪ اختلاف قیمت هنگام نوسان شدید + نقدینگی مناسب
PUMP_DIFF_MIN_LIQ = 50_000   # حداقل نقدینگی لازم برای پذیرش اختلاف قیمت تا ۴۰٪

DEX_WORKERS = 4              # تعداد ترد موازی برای جستجوی سریع‌تر DexScreener
DEX_MIN_INTERVAL = 0.28      # ~210 req/min (زیر سقف 300 req/min در DexScreener)
GECKO_MULTI_BATCH = 30       # سقف استعلام دسته‌ای GeckoTerminal در هر درخواست
GECKO_PAGE_DELAY = 6.2       # رعایت محدودیت ~10 req/min در API عمومی GeckoTerminal

# --- فیلترهای رادار لحظه‌ای ۵ دقیقه‌ای (SPIKE - شکار کندل اول و دوم حرکت + پول واقعی/نهنگ) ---
MIN_VOL_5M = 2_000           # حداقل ۲,۰۰۰ دلار حجم واقعی در ۵ دقیقه
MIN_VOL_SPIKE = 2.0          # حداقل ۲.۰ برابر میانگین ۵ دقیقه‌ایِ ۵۵ دقیقهٔ قبل
MIN_CHANGE_5M = 0.9          # حداقل ±۰.۹٪ تغییر قیمت در ۵ دقیقه (گرفتن اول حرکت)
MAX_CHANGE_5M = 12.0         # حداکثر ±۱۲٪ در ۵ دقیقه (جلوگیری از ورود روی کندل منفجرشده)
SPIKE_MAX_PRIOR_1H = 3.0     # اگر پیش از این کندل در ۱ ساعت بیش از ±۳٪ رفته باشد، دیگر اول حرکت نیست
MAX_CHANGE_24H = 25.0        # اگر در ۲۴ ساعت اخیر بیش از ±۲۵٪ رفته باشد، اسکلپ دنبالش نمی‌رود
MIN_DOMINANT_RATIO = 54.0    # حداقل ۵۴٪ خرید (برای لانگ) یا ۵۴٪ فروش (برای شورت)
WHALE_OVERRIDE_AVG_TRADE = 350.0  # اگر میانگین هر معامله >= ۳۵۰ دلار با حجم >= ۵k، جهش >= ۲.۵x و حرکت >= ۰.۷٪ باشد، به‌عنوان پول سنگین پذیرفته می‌شود
WHALE_MIN_VOL_5M = 5_000
WHALE_MIN_SPIKE = 2.5
WHALE_MIN_CHANGE_5M = 0.7
MIN_TXNS_5M = 7              # حداقل ۷ معامله در ۵ دقیقه (در حالت نهنگ با >=۳ معامله هم‌جهت هم پذیرفته می‌شود)
MIN_AVG_TRADE_5M = 65.0      # حداقل ۶۵ دلار میانگین ارزش هر معامله (متعادل برای DEXها + حذف اسپم ریز)

# --- سخت‌گیری جداگانه برای سیگنال‌های دامپ (SHORT) جهت حذف اصلاح‌های خفیف و کم‌حجم ---
SHORT_MIN_VOL_5M = 4_500     # حداقل ۴,۵۰۰ دلار حجم ۵ دقیقه برای دامپ (در مقایسه با ۲,۰۰۰ دلار برای پامپ)
SHORT_MIN_CHANGE_5M = 1.8    # حداقل ۱.۸٪ ریزش ۵ دقیقه برای دامپ (در مقایسه با ۰.۹٪ برای پامپ)
SHORT_MIN_DOMINANT_RATIO = 62.0  # حداقل ۶۲٪ فروش برای دامپ (در مقایسه با ۵۴٪ برای پامپ)

# --- فیلترهای رادار حرکت تدریجی ۳۰ دقیقه‌ای (TREND 30m محدود به موج تازه و کم‌شیب) ---
ENABLE_TREND_RADAR = True
TREND_MIN_CHANGE_30M = 2.5   # حداقل ±۲.۵٪ تغییر قیمت در ۳۰ دقیقه اخیر
TREND_MAX_CHANGE_30M = 5.5   # حداکثر ±۵.۵٪ (جلوگیری از ارسال پیام ۵-۶ کندل بالاتر از شروع حرکت)
TREND_MAX_PRIOR_1H = 3.0     # حرکتِ پیش از این ۳۰ دقیقه در ۱ ساعت نباید بیش از ±۳٪ باشد
TREND_MAX_TOTAL_1H = 5.5     # کل تغییر ۱ ساعته برای TREND نباید از ±۵.۵٪ عبور کرده باشد
TREND_MIN_VOL_30M = 10_000   # حداقل ۱۰ هزار دلار حجم در ۳۰ دقیقه اخیر
TREND_MIN_TXNS_30M = 15      # حداقل ۱۵ معامله در ۳۰ دقیقه اخیر
TREND_MIN_AVG_TRADE_30M = 60.0  # حداقل ۶۰ دلار میانگین هر معامله در ۳۰ دقیقه
TREND_MIN_TRADERS_30M = 8    # حداقل ۸ کیف‌پول یکتا (خریدار+فروشنده) در ۳۰ دقیقه
TREND_MIN_DOM_TRADERS_30M = 3  # حداقل ۳ معامله‌گر یکتا در سمت غالب (ضد تک‌کیف‌پول/wash)
TREND_MIN_RATIO_30M = 54.0   # حداقل ۵۴٪ خرید (یا فروش) در ۳۰ دقیقه اخیر
TREND_MIN_RATIO_15M = 52.0   # حداقل ۵۲٪ همسویی سفارش در ۱۵ دقیقه اخیر
TREND_MIN_VOL_5M = 500       # حداقل حجم ۵ دقیقهٔ اخیر برای زنده بودن موج
TREND_MIN_SPIKE_30M = 0.75   # فعالیت ۵ دقیقه اخیر >= ۰.۷۵ برابر میانگین ۵ دقیقه‌ای ۳۰ دقیقه
TREND_MIN_PUSH_5M = 0.35     # کندل ۵ دقیقه اخیر باید همچنان در جهت روند فعال باشد
TREND_MAX_PUSH_5M = 4.5      # اگر همین کندل آخر بیش از ۴.۵٪ پریده، در SPIKE یا دیررس بررسی می‌شود
TREND_ALIGN_MIN_15M = 0.60   # همسویی ۱۵ دقیقه‌ای برای تایید موج تازه

# --- فیلترهای ضد دامپ و ضد پامپِ کاذب (متقارن برای SHORT و LONG) ---
COUNTER_TREND_H1_TH = 3.5    # اگر ۱ ساعته >= +۳.۵٪ یا ۲۴ ساعته >= +۱۲٪ بود، شرط SHORT سخت‌تر می‌شود
COUNTER_TREND_H24_TH = 12.0
COUNTER_SPIKE_MIN_CHG = 2.5  # حداقل ±۲.۵٪ حرکت ۵ دقیقه‌ای برای ورود خلاف روند
COUNTER_SPIKE_MIN_MULT = 2.2
COUNTER_SPIKE_MIN_RATIO = 60.0

# --- تنظیمات کنترل کندل‌های ۵ دقیقه‌ای و پلن اسکلپ (SL / TP1) ---
OHLCV_VERIFY_MAX = 10        # بررسی کندل‌های ۵ دقیقه برای حداکثر ۱۰ کاندید برتر
SCALP_MAX_PRIOR_RUN_CANDLES = 2  # حداکثر ۲ کندل هم‌جهت قوی پیش از کندل فعلی مجاز است (جلوگیری از ورود در کندل ۵-۶)
SCALP_MAX_BASE_EXT_PCT = 4.5 # حداکثر فاصله از کف/سقفِ ۳ کندل قبل برای SPIKE
SCALP_SL_MIN_PCT = 1.2       # حداقل فاصله حد ضرر اسکلپ (%)
SCALP_SL_MAX_PCT = 4.5       # حداکثر فاصله حد ضرر اسکلپ (%)
SCALP_TP1_RR = 1.8           # نسبت ریسک به ریوارد تارگت اول اسکلپ

# --- فیلترهای نقدینگی، مارکت‌کپ و ضد حجم فیک (Wash Trading) ---
MIN_LIQUIDITY = 25_000       # حداقل ۲۵ هزار دلار نقدینگی
MIN_MCAP = 100_000           # حداقل ۱۰۰ هزار دلار مارکت‌کپ
MAX_MCAP = 500_000_000       # حداکثر ۵۰۰ میلیون دلار مارکت‌کپ
MAX_TURNOVER_5M_LIQ = 4.0    # اگر حجم ۵ دقیقه > ۴x نقدینگی با < ۳۰ معامله باشد، مشکوک به wash trading است
MAX_TURNOVER_30M_LIQ = 12.0  # اگر حجم ۳۰ دقیقه > ۱۲x نقدینگی با < ۶۰ معامله باشد، مشکوک به wash trading است

# --- فیلتر رژیم BTC (Risk-Off) ---
BTC_RISK_OFF_5M = -0.8       # افت بیش از -۰.۸٪ در ۵ دقیقه
BTC_RISK_OFF_1H = -2.0       # یا افت بیش از -۲.۰٪ در ۱ ساعت -> تعلیق سیگنال‌های LONG آلتکوین

# ================== تنظیمات رادار ارزهای بزرگ و طلا ==================
MAJOR_ASSETS = [
    ("BTC", "BTC-USDT", "BTC_USDT"),
    ("ETH", "ETH-USDT", "ETH_USDT"),
    ("SOL", "SOL-USDT", "SOL_USDT"),
    ("BNB", "BNB-USDT", "BNB_USDT"),
    ("XRP", "XRP-USDT", "XRP_USDT"),
    ("XAUT (طلا)", "XAUT-USDT", "XAUT_USDT"),
]
MAJOR_LOOKBACK_CANDLES = 6   # میانگین ۳۰ دقیقه اخیر (۶ کندل ۵ دقیقه‌ای)
MAJOR_MIN_SPIKE = 2.5        # حداقل ۲.۵ برابر میانگین ۳۰ دقیقه
MAJOR_MIN_CHANGE_5M = 0.35   # حداقل ±۰.۳۵٪ حرکت قیمت در ۵ دقیقه

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; PumpRadar/4.0)",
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


def http_get_json(url: str, timeout: int = 15, retries: int = 1, backoff: float = 10.0, extra_headers=None):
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


def should_skip_cooldown(sent_cache: dict, symbol: str, direction: str, score: float, cooldown_sec: int) -> bool:
    if cooldown_sec <= 0:
        return False
    key = f"{symbol}:{direction}"
    entry = sent_cache.get(key)
    if not entry:
        return False
    age = time.time() - _to_float(entry.get("ts"))
    if age >= cooldown_sec:
        return False
    return True


def fetch_kcex_tokens(force_refresh: bool = False):
    """دریافت لیست تمام ارزهای جفت USDT در KCEX از کش یا CoinGecko"""
    if not force_refresh:
        cached = load_kcex_cache()
        if cached:
            return cached

    cg_api_key = os.environ.get("COINGECKO_API_KEY", "").strip()
    extra_headers = {"x-cg-demo-api-key": cg_api_key} if cg_api_key else None

    tokens = {}  # symbol -> {"price": float, "vol_24h": float}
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
                tokens[base] = {"price": price, "vol_24h": vol}

        if len(tickers) < 100:
            break
        time.sleep(CG_PAGE_DELAY)

    if tokens:
        save_kcex_cache(tokens)
    return tokens


def fetch_dex_pairs(symbol: str):
    """جستجوی جفت‌ارزهای یک نماد در DexScreener با محدودیت نرخ ترد-سیف"""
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


def fetch_geckoterminal_m30(pool_targets: list):
    """
    دریافت داده‌های دقیق ۱۵ دقیقه و ۳۰ دقیقه از GeckoTerminal API v2 به‌صورت دسته‌ای (تا ۳۰ استخر در هر درخواست).
    pool_targets: لیست تاپل‌های (dex_chain, pair_address)
    خروجی: dict با کلید (dex_chain, pair_address.lower())
    """
    results = {}
    if not pool_targets:
        return results

    grouped = {}
    for dex_chain, pair_addr in pool_targets:
        gt_net = GECKO_NETWORK_MAP.get(dex_chain)
        if not gt_net or not pair_addr:
            continue
        grouped.setdefault(gt_net, []).append((dex_chain, pair_addr))

    extra_headers = {"Accept": "application/json;version=20230203"}
    calls_made = 0

    for gt_net, items in grouped.items():
        # حذف تکراری با حفظ ترتیب
        seen = set()
        unique_items = []
        for dc, addr in items:
            k = addr.lower()
            if k not in seen:
                seen.add(k)
                unique_items.append((dc, addr))

        for i in range(0, len(unique_items), GECKO_MULTI_BATCH):
            chunk = unique_items[i : i + GECKO_MULTI_BATCH]
            addrs_csv = ",".join(addr for _, addr in chunk)
            url = f"https://api.geckoterminal.com/api/v2/networks/{gt_net}/pools/multi/{addrs_csv}"

            if calls_made > 0:
                time.sleep(GECKO_PAGE_DELAY)
            calls_made += 1

            try:
                payload = http_get_json(
                    url, timeout=15, retries=2, backoff=12.0, extra_headers=extra_headers
                )
            except Exception as e:
                print(f"[WARN] خطای GeckoTerminal ({gt_net}): {e}")
                continue

            for pool in payload.get("data") or []:
                attrs = pool.get("attributes") or {}
                addr = (attrs.get("address") or "").lower()
                if not addr:
                    pool_id = pool.get("id") or ""
                    if "_" in pool_id:
                        addr = pool_id.split("_", 1)[1].lower()
                if not addr:
                    continue

                pcp = attrs.get("price_change_percentage") or {}
                vol = attrs.get("volume_usd") or {}
                txns = attrs.get("transactions") or {}
                t30 = txns.get("m30") or {}
                t15 = txns.get("m15") or {}

                # مپ back به dex_chain اصلی
                dex_chain = next((dc for dc, a in chunk if a.lower() == addr), None)
                if not dex_chain:
                    continue

                results[(dex_chain, addr)] = {
                    "change_5m": _to_float(pcp.get("m5")),
                    "change_15m": _to_float(pcp.get("m15")),
                    "change_30m": _to_float(pcp.get("m30")),
                    "vol_5m": _to_float(vol.get("m5")),
                    "vol_15m": _to_float(vol.get("m15")),
                    "vol_30m": _to_float(vol.get("m30")),
                    "buys_30m": _to_int(t30.get("buys")),
                    "sells_30m": _to_int(t30.get("sells")),
                    "buyers_30m": _to_int(t30.get("buyers")),
                    "sellers_30m": _to_int(t30.get("sellers")),
                    "buys_15m": _to_int(t15.get("buys")),
                    "sells_15m": _to_int(t15.get("sells")),
                }

    return results


def fetch_geckoterminal_ohlcv_5m(dex_chain: str, pair_addr: str, limit: int = 18):
    """دریافت کندل‌های ۵ دقیقه‌ای واقعی از GeckoTerminal برای تشخیص تازه‌بودن حرکت و محاسبه SL/TP1"""
    gt_net = GECKO_NETWORK_MAP.get(dex_chain)
    if not gt_net or not pair_addr:
        return []
    url = (
        f"https://api.geckoterminal.com/api/v2/networks/{gt_net}/pools/"
        f"{pair_addr}/ohlcv/minute?aggregate=5&limit={limit}"
    )
    extra_headers = {"Accept": "application/json;version=20230203"}
    try:
        payload = http_get_json(url, timeout=12, retries=2, backoff=8.0, extra_headers=extra_headers)
        ohlcv = ((payload.get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
        # مرتب‌سازی نزولی بر اساس timestamp (جدیدترین کندل در ایندکس 0)
        ohlcv.sort(key=lambda c: _to_float(c[0]), reverse=True)
        return ohlcv
    except Exception:
        return []


def verify_5m_candles_and_plan(cand: dict, ohlcv_5m: list):
    """
    بررسی ساختار کندل‌های ۵ دقیقه‌ای (جلوگیری از ورود بعد از چند کندلِ کشیده)
    و محاسبه دقیق ورود، حد ضرر و تارگت اول برای اسکلپ.
    """
    price = cand["price"]
    is_long = cand["direction"] == "LONG"
    mode = cand["mode"]

    is_late = False
    late_reason = ""
    consec_candles = 0

    if len(ohlcv_5m) >= 6:
        # بررسی تعداد کندل‌های قوی هم‌جهت پیش از کندل فعلی (candles[1..5])
        for c in ohlcv_5m[1:6]:
            o = _to_float(c[1])
            cl = _to_float(c[4])
            if o <= 0:
                break
            pct = (cl - o) / o * 100.0
            if (is_long and pct >= 0.45) or ((not is_long) and pct <= -0.45):
                consec_candles += 1
            else:
                break

        # مقایسه قیمت فعلی با پایه ۳ کندل قبل (~۱۵ دقیقه قبل) و ۷ کندل قبل (~۳۵ دقیقه قبل)
        ref_candle = ohlcv_5m[3]
        ref_base = _to_float(ref_candle[3] if is_long else ref_candle[2])  # low یا high ۳ کندل قبل
        if ref_base <= 0:
            ref_base = _to_float(ref_candle[1])
        ext_pct = ((price - ref_base) / ref_base * 100.0) if (is_long and ref_base > 0) else (
            ((ref_base - price) / ref_base * 100.0) if ((not is_long) and ref_base > 0) else 0.0
        )

        # بررسی رشد/ریزش پله‌ای در ۷ کندل اخیر (جلوگیری از ورود بعد از ۶-۷ کندل حرکت)
        lookback_7 = ohlcv_5m[1:min(8, len(ohlcv_5m))]
        same_dir_7 = 0
        for c in lookback_7:
            o7 = _to_float(c[1])
            cl7 = _to_float(c[4])
            if o7 > 0:
                p7 = (cl7 - o7) / o7 * 100.0
                if (is_long and p7 >= 0.20) or ((not is_long) and p7 <= -0.20):
                    same_dir_7 += 1

        ref7 = ohlcv_5m[min(7, len(ohlcv_5m) - 1)]
        ref7_base = _to_float(ref7[3] if is_long else ref7[2]) or _to_float(ref7[1])
        ext_7c_pct = ((price - ref7_base) / ref7_base * 100.0) if (is_long and ref7_base > 0) else (
            ((ref7_base - price) / ref7_base * 100.0) if ((not is_long) and ref7_base > 0) else 0.0
        )

        max_prior = SCALP_MAX_PRIOR_RUN_CANDLES if mode in ("SPIKE", "WHALE") else 3
        max_ext = SCALP_MAX_BASE_EXT_PCT if mode in ("SPIKE", "WHALE") else 5.5
        max_ext_7c = 5.5 if mode in ("SPIKE", "WHALE") else 7.0
        if consec_candles > max_prior:
            is_late = True
            late_reason = f"{consec_candles} prior candles"
        elif same_dir_7 >= 5:
            is_late = True
            late_reason = f"{same_dir_7}/7 prior candles in same direction"
        elif ext_pct > max_ext:
            is_late = True
            late_reason = f"extended {ext_pct:.1f}% from 15m base"
        elif ext_7c_pct > max_ext_7c:
            is_late = True
            late_reason = f"extended {ext_7c_pct:.1f}% from 35m base"

        # محاسبه حد ضرر بر اساس سوئینگ اخیر + ATR کندل‌های ۵ دقیقه
        recent = ohlcv_5m[:4]
        atr_slice = ohlcv_5m[1:9] if len(ohlcv_5m) >= 9 else ohlcv_5m[1:]
        ranges = [max(0.0, _to_float(c[2]) - _to_float(c[3])) for c in atr_slice if _to_float(c[2]) > 0]
        atr_5m = (sum(ranges) / len(ranges)) if ranges else (price * 0.015)

        if is_long:
            swing_low = min(_to_float(c[3], price) for c in recent if _to_float(c[3]) > 0)
            raw_sl = swing_low - 0.35 * atr_5m
            sl_dist = (price - raw_sl) / price
        else:
            swing_high = max(_to_float(c[2], price) for c in recent if _to_float(c[2]) > 0)
            raw_sl = swing_high + 0.35 * atr_5m
            sl_dist = (raw_sl - price) / price
    else:
        # برآورد نوسانی در صورت در دسترس نبودن OHLCV
        sl_dist = max(0.015, min(0.04, abs(cand["change_5m"]) / 100.0 * 1.15))

    min_d = SCALP_SL_MIN_PCT / 100.0
    max_d = SCALP_SL_MAX_PCT / 100.0
    sl_dist = max(min_d, min(max_d, sl_dist))

    if is_long:
        sl = price * (1.0 - sl_dist)
        tp1 = price * (1.0 + sl_dist * SCALP_TP1_RR)
        sl_pct = -sl_dist * 100.0
        tp1_pct = sl_dist * SCALP_TP1_RR * 100.0
    else:
        sl = price * (1.0 + sl_dist)
        tp1 = price * (1.0 - sl_dist * SCALP_TP1_RR)
        sl_pct = sl_dist * 100.0
        tp1_pct = -sl_dist * SCALP_TP1_RR * 100.0

    plan = {
        "entry": price,
        "sl": sl,
        "tp1": tp1,
        "sl_pct": sl_pct,
        "tp1_pct": tp1_pct,
        "rr": SCALP_TP1_RR,
        "consec_candles": consec_candles,
    }
    return is_late, late_reason, plan


def select_best_pair(pairs: list, sym: str, allowed_chains: set, kcex_price: float):
    """انتخاب دقیق‌ترین و فعال‌ترین جفت‌ارز از DexScreener (جلوگیری از توکن همنام جعلی و استخر راکد)"""
    best_pair = None
    best_rank = -1.0
    saw_chain_match = False
    saw_price_match = False

    for p in pairs:
        chain = (p.get("chainId") or "").lower()
        base_sym = (p.get("baseToken", {}).get("symbol") or "").upper().strip()
        if base_sym != sym or chain not in allowed_chains:
            continue
        saw_chain_match = True

        dex_price = _to_float(p.get("priceUsd"))
        if dex_price <= 0:
            continue

        liq = _to_float((p.get("liquidity") or {}).get("usd"))
        chg_obj_tmp = p.get("priceChange") or {}
        chg_1h_tmp = abs(_to_float(chg_obj_tmp.get("h1")))
        chg_24h_tmp = abs(_to_float(chg_obj_tmp.get("h24")))
        diff = abs(dex_price - kcex_price) / kcex_price

        # پذیرش اختلاف قیمت بیشتر در نوسان شدید (هم پامپ و هم دامپ) در صورت نقدینگی مناسب
        is_fast_move = liq >= PUMP_DIFF_MIN_LIQ and (chg_1h_tmp >= 15.0 or chg_24h_tmp >= 25.0)
        max_allowed_diff = PUMP_MAX_PRICE_DIFF if is_fast_move else MAX_PRICE_DIFF
        if diff > max_allowed_diff:
            continue
        saw_price_match = True

        vol_obj_tmp = p.get("volume") or {}
        vol_1h_tmp = _to_float(vol_obj_tmp.get("h1"))
        vol_24h_tmp = _to_float(vol_obj_tmp.get("h24"))
        txns_1h_tmp = (p.get("txns") or {}).get("h1") or {}
        h1_txns = _to_int(txns_1h_tmp.get("buys")) + _to_int(txns_1h_tmp.get("sells"))

        quote_sym = (p.get("quoteToken", {}).get("symbol") or "").upper().strip()
        quote_bonus = 1.25 if quote_sym in TRUSTED_QUOTES else 0.75
        # جریمه سنگین برای استخرهای راکد یا دارای نقدینگی صوری بدون معامله (مثل برخی استخرهای جعلی v4)
        activity_mult = 1.0
        if vol_24h_tmp < 500.0:
            activity_mult = 0.01
        elif vol_1h_tmp <= 0.0 and h1_txns == 0:
            activity_mult = 0.05

        # رتبه‌بندی ترکیبی: استخرهای فعال با جفت اصلی بر استخرهای راکد اولویت دارند
        rank_score = (liq * 0.45 + vol_1h_tmp * 1.5 + 1.0) * quote_bonus * activity_mult
        if rank_score > best_rank:
            best_rank = rank_score
            best_pair = p

    return best_pair, saw_chain_match, saw_price_match


def calc_volume_spike(vol_5m: float, vol_1h: float) -> float:
    """محاسبه جهش حجم ۵ دقیقه نسبت به میانگین ۵۵ دقیقه قبل (بدون رقیق‌شدن با خود کندل فعلی)"""
    if vol_5m <= 0:
        return 0.0
    if vol_1h <= vol_5m:
        # کل حجم ۱ ساعت در همین ۵ دقیقه بوده؛ کف منطقی ۵۰۰ دلار برای جلوگیری از عدد فضایی
        return round(vol_5m / 500.0, 2)
    prev_55m_avg = (vol_1h - vol_5m) / 11.0
    baseline = max(prev_55m_avg, (vol_1h / 12.0) * 0.5, 400.0)
    return vol_5m / baseline


def score_candidate(vol_5m, spike, abs_change_5m, dominant_ratio, liquidity, avg_trade_5m=0.0, prior_move_dir=0.0):
    """محاسبه امتیاز ۰ تا ۱۰۰ برای رادار ۵ دقیقه‌ای (اولویت بالا با کندل اول و دوم + جهش حجم نسبی)"""
    score = 0.0
    # 1) جهش حجم نسبی نسبت به ۵۵ دقیقه قبل (تا ۳۴ امتیاز)
    spike_pts = (spike / 4.0) * 28.0 + (4.0 if spike >= 2.5 else 0.0)
    score += min(34.0, spike_pts)

    # 2) پاداش تازه‌بودن حرکت (تا ۱۸ امتیاز وقتی قبل از این کندل رشد/ریزش کمی بوده)
    prior_pos = max(0.0, prior_move_dir)
    if prior_pos <= 0.8:
        fresh_pts = 18.0
    elif prior_pos <= SPIKE_MAX_PRIOR_1H:
        fresh_pts = 18.0 - ((prior_pos - 0.8) / max(0.1, SPIKE_MAX_PRIOR_1H - 0.8)) * 13.0
    else:
        fresh_pts = 0.0
    score += fresh_pts

    # 3) غلبه خریداران/فروشندگان (تا ۱۸ امتیاز)
    score += min(18.0, max(0.0, (dominant_ratio - 50.0) / 22.0) * 18.0)

    # 4) حجم ۵ دقیقه‌ای با منحنی غیرخطی (تا کندل اولِ کم‌حجم‌تر الکی حذف نشود، تا ۱۴ امتیاز)
    vol_ratio = (max(vol_5m, 1000.0) / 1000.0) ** 0.45 / (25.0 ** 0.45)
    score += min(14.0, vol_ratio * 14.0)

    # 5) میانگین اندازه هر معامله (تا ۸ امتیاز)
    score += min(8.0, (avg_trade_5m / 300.0) * 8.0)

    # 6) اندازه کندل (نقطه بهینه ۰.۹٪ تا ۳.۵٪، تا ۸ امتیاز)
    if abs_change_5m <= 3.5:
        candle_pts = min(8.0, 4.0 + (abs_change_5m / 3.5) * 4.0)
    else:
        candle_pts = max(1.0, 8.0 - ((abs_change_5m - 3.5) / 8.5) * 7.0)
    score += candle_pts

    return round(min(100.0, score), 1)


def score_trend_candidate(vol_30m, abs_change_30m, dominant_ratio_30m, liquidity, spike_30m=1.0, avg_trade_30m=0.0, prior_move_dir=0.0):
    """محاسبه امتیاز ۰ تا ۱۰۰ برای رادار موج تدریجی تازه (۳۰ دقیقه‌ای)"""
    score = 0.0
    score += min(22.0, ((max(vol_30m, 5000.0) / 5000.0) ** 0.45 / (12.0 ** 0.45)) * 22.0)
    score += min(16.0, (abs_change_30m / 5.0) * 16.0)
    score += min(20.0, max(0.0, (dominant_ratio_30m - 50.0) / 20.0) * 20.0)
    score += min(12.0, (avg_trade_30m / 300.0) * 12.0)
    score += min(16.0, (spike_30m / 1.8) * 16.0)
    prior_pos = max(0.0, prior_move_dir)
    fresh_pts = max(0.0, 14.0 - (prior_pos / max(0.1, TREND_MAX_PRIOR_1H)) * 10.0)
    score += fresh_pts
    return round(min(100.0, score), 1)


def call_gemini(prompt: str):
    """ارسال پرامپت به Gemini و دریافت پاسخ کوتاه"""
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
            err_body = e.read().decode("utf-8", errors="ignore")[:300]
            print(f"[WARN] خطای Gemini ({model}) کد {e.code}: {err_body}")
            if e.code != 404:
                break
        except Exception as e:
            print(f"[WARN] خطای Gemini ({model}): {e}")
    return ""


def get_gemini_note(t: dict):
    side_fa = "رشد (پامپ / ورود پول)" if t["direction"] == "LONG" else "ریزش (دامپ / خروج پول)"
    mode_fa = "پامپ/ریزش تدریجی ۳۰ دقیقه‌ای" if t["mode"] == "TREND" else "جهش ۵ دقیقه‌ای"
    m30_part = (
        f"در ۳۰ دقیقه اخیر {t['change_30m']:+.1f}% (حجم ۳۰ دقیقه ${t['vol_30m']:,.0f})، "
        if t.get("vol_30m", 0) > 0
        else ""
    )
    disp_spike = t["spike_30m"] if t["mode"] == "TREND" else t["spike"]
    prompt = (
        f"ارز {t['symbol']} روی شبکه {t['chain']} ({mode_fa}) در ۵ دقیقه اخیر {t['change_5m']:+.1f}%، "
        f"{m30_part}در ۱ ساعت اخیر {t['change_1h']:+.1f}% و در ۲۴ ساعت اخیر {t['change_24h']:+.1f}% حرکت داشته ({side_fa}). "
        f"حجم ۵ دقیقه ${t['vol_5m']:,.0f} (جهش {disp_spike:.1f}x)، "
        f"حجم ۲۴ ساعته KCEX برابر ${t['kcex_vol_24h']:,.0f}، "
        f"نقدینگی ${t['liquidity']:,.0f} و مارکت‌کپ ${t['mcap']:,.0f}. "
        f"در حداکثر ۲ جملهٔ کوتاه و بی‌طرف فارسی، کیفیت این حرکت برای {t['direction']} و ریسک اصلی آن را بگو."
    )
    return call_gemini(prompt)


def get_major_gemini_note(m: dict):
    side_fa = "ورود پول هوشمند (LONG)" if m["direction"] == "LONG" else "خروج پول هوشمند (SHORT)"
    prompt = (
        f"دارایی بزرگ {m['label']} در کندل ۵ دقیقه‌ای اخیر {m['change_5m']:+.2f}% حرکت کرده ({side_fa}) "
        f"و حجم ۵ دقیقه به ${m['vol_5m']:,.0f} رسیده که {m['spike']:.1f} برابر میانگین ۳۰ دقیقه اخیر است. "
        f"در حداکثر ۲ جملهٔ کوتاه و بی‌طرف فارسی، اهمیت این جهش حجم و ریسک ورود (فیک‌اوت/نقدینگی) را بگو."
    )
    return call_gemini(prompt)


def _fetch_major_candles(inst_id: str, kcex_pair: str, limit: int):
    """دریافت کندل ۵ دقیقه‌ای از OKX با فال‌بک خودکار به Gate.io در صورت محدودیت"""
    okx_url = f"https://www.okx.com/api/v5/market/candles?instId={inst_id}&bar=5m&limit={limit}"
    try:
        res = http_get_json(okx_url, timeout=10, retries=1, backoff=2.0)
        raw = res.get("data") or []
        if len(raw) >= MAJOR_LOOKBACK_CANDLES + 2:
            # OKX: جدیدترین اول [ts, o, h, l, c, vol, volCcy, volCcyQuote, confirm]
            return [(_to_float(x[1]), _to_float(x[4]), _to_float(x[7])) for x in raw]
    except Exception:
        pass

    gate_url = f"https://api.gateio.ws/api/v4/spot/candlesticks?currency_pair={kcex_pair}&interval=5m&limit={limit}"
    res = http_get_json(gate_url, timeout=10, retries=2, backoff=2.0)
    if isinstance(res, list) and len(res) >= MAJOR_LOOKBACK_CANDLES + 2:
        # Gate.io: قدیمی‌ترین اول [ts, quote_vol, close, high, low, open, base_vol, is_closed] -> برعکس می‌کنیم تا جدیدترین اول باشد
        rev = list(reversed(res))
        return [(_to_float(x[5]), _to_float(x[2]), _to_float(x[1])) for x in rev]
    return []


def scan_major_assets():
    """بررسی جهش حجم ۵ دقیقه‌ای (کندل زنده و بسته‌شده) + روند تدریجی ۱ ساعته ارزهای بزرگ و طلا + تشخیص رژیم BTC"""
    alerts = []
    btc_regime = {"change_5m": 0.0, "change_1h": 0.0, "risk_off": False}
    limit = 26  # برای محاسبه همزمان میانگین ۶ کندلی و روند ۱-۲ ساعته

    for label, inst_id, kcex_pair in MAJOR_ASSETS:
        try:
            candles = _fetch_major_candles(inst_id, kcex_pair, limit)
            if len(candles) < MAJOR_LOOKBACK_CANDLES + 2:
                continue

            # اولویت با کندل زنده (candles[0]) برای حذف تاخیر ۵ دقیقه‌ای؛ در صورت کم‌حجم بودن، کندل بسته‌شده (candles[1]) بررسی می‌شود
            live_o, live_c, live_vol = candles[0]
            closed_o, closed_c, closed_vol = candles[1]

            prev_for_live = candles[1 : 1 + MAJOR_LOOKBACK_CANDLES]
            avg_vol_live = sum(x[2] for x in prev_for_live) / len(prev_for_live) if prev_for_live else 0.0
            live_spike = (live_vol / avg_vol_live) if avg_vol_live > 0 else 0.0
            live_chg = ((live_c - live_o) / live_o * 100.0) if live_o > 0 else 0.0

            prev_for_closed = candles[2 : 2 + MAJOR_LOOKBACK_CANDLES]
            avg_vol_closed = sum(x[2] for x in prev_for_closed) / len(prev_for_closed) if prev_for_closed else 0.0
            closed_spike = (closed_vol / avg_vol_closed) if avg_vol_closed > 0 else 0.0
            closed_chg = ((closed_c - closed_o) / closed_o * 100.0) if closed_o > 0 else 0.0

            use_live = (live_spike >= MAJOR_MIN_SPIKE and abs(live_chg) >= MAJOR_MIN_CHANGE_5M)
            c = live_c if (use_live or live_c > 0) else closed_c
            vol_5m = live_vol if use_live else closed_vol
            avg_vol = avg_vol_live if use_live else avg_vol_closed
            spike = live_spike if use_live else closed_spike
            change_5m = live_chg if use_live else closed_chg

            oldest_1h_idx = min(12, len(candles) - 1)
            open_1h = candles[oldest_1h_idx][0]
            change_1h = ((c - open_1h) / open_1h * 100.0) if open_1h > 0 else 0.0

            idx_15m = min(3, len(candles) - 1)
            open_15m = candles[idx_15m][0]
            change_15m = ((c - open_15m) / open_15m * 100.0) if open_15m > 0 else 0.0

            if label == "BTC":
                btc_regime = {
                    "change_5m": live_chg if live_o > 0 else closed_chg,
                    "change_1h": change_1h,
                    "risk_off": ((live_chg if live_o > 0 else closed_chg) <= BTC_RISK_OFF_5M or change_1h <= BTC_RISK_OFF_1H),
                }

            spike_hit = (spike >= MAJOR_MIN_SPIKE and abs(change_5m) >= MAJOR_MIN_CHANGE_5M)
            trend_1h_th = 0.55 if "XAUT" in label else 1.0
            trend_hit = (
                abs(change_1h) >= trend_1h_th
                and ((change_1h > 0 and change_15m > 0.15) or (change_1h < 0 and change_15m < -0.15))
            )

            if spike_hit or trend_hit:
                trig_dir = ("LONG" if change_5m > 0 else "SHORT") if spike_hit else ("LONG" if change_1h > 0 else "SHORT")
                alerts.append({
                    "label": label,
                    "inst_id": inst_id,
                    "kcex_pair": kcex_pair,
                    "price": c,
                    "change_5m": change_5m if spike_hit else change_1h,
                    "vol_5m": vol_5m,
                    "avg_vol": avg_vol,
                    "spike": spike,
                    "direction": trig_dir,
                })
        except Exception as e:
            print(f"[WARN] خطا در بررسی {label}: {e}")
        time.sleep(0.15)
    return alerts, btc_regime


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


def evaluate_candidate(item: dict, gt_data: dict, btc_risk_off: bool, allow_risk_off: bool, stats: dict):
    """ارزیابی نهایی یک توکن برای رادار ۵ دقیقه‌ای (SPIKE) و رادار تدریجی ۳۰ دقیقه‌ای (TREND)"""
    vol_5m = item["vol_5m"]
    vol_1h = item["vol_1h"]
    spike = item["spike"]
    change_5m = item["change_5m"]
    change_1h = item["change_1h"]
    change_24h = item["change_24h"]
    buys_5m = item["buys_5m"]
    sells_5m = item["sells_5m"]
    total_txns_5m = buys_5m + sells_5m
    buy_ratio_5m = item["buy_ratio_5m"]
    sell_ratio_5m = item["sell_ratio_5m"]
    liquidity = item["liquidity"]

    # فیلتر ضد حجم فیک (wash trading) در تایم‌فریم ۵ دقیقه
    if total_txns_5m > 0 and vol_5m > liquidity * MAX_TURNOVER_5M_LIQ and total_txns_5m < 30:
        stats["filtered_wash_trade"] += 1
        return None

    matched = None
    rejected_reason = None
    abs_chg_5m = abs(change_5m)
    avg_trade_5m = (vol_5m / total_txns_5m) if total_txns_5m > 0 else 0.0

    # ---- مسیر ۱: رادار جهش ۵ دقیقه‌ای (SPIKE + تشخیص پول سنگین/نهنگ) ----
    normal_spike_gate = (
        vol_5m >= MIN_VOL_5M
        and spike >= MIN_VOL_SPIKE
        and MIN_CHANGE_5M <= abs_chg_5m <= MAX_CHANGE_5M
        and total_txns_5m >= MIN_TXNS_5M
    )
    whale_spike_gate = (
        avg_trade_5m >= WHALE_OVERRIDE_AVG_TRADE
        and vol_5m >= WHALE_MIN_VOL_5M
        and spike >= WHALE_MIN_SPIKE
        and WHALE_MIN_CHANGE_5M <= abs_chg_5m <= MAX_CHANGE_5M
        and total_txns_5m >= 3
    )

    if normal_spike_gate or whale_spike_gate:
        direction = "LONG" if change_5m > 0 else "SHORT"
        dom_ratio = buy_ratio_5m if direction == "LONG" else sell_ratio_5m
        dom_txns = buys_5m if direction == "LONG" else sells_5m
        prior_move_1h = change_1h - change_5m

        # حذف معاملات ریز رباتی و جلوگیری از ورود دیرهنگام (سقف تغییر قبلی ۳٪ در ۱ ساعت و ۲۵٪ در ۲۴ ساعت)
        if not whale_spike_gate and avg_trade_5m < MIN_AVG_TRADE_5M:
            rejected_reason = "filtered_bot_size"
            direction = None
        elif (
            direction == "LONG"
            and (prior_move_1h > SPIKE_MAX_PRIOR_1H or change_24h > MAX_CHANGE_24H)
        ) or (
            direction == "SHORT"
            and (prior_move_1h < -SPIKE_MAX_PRIOR_1H or change_24h < -MAX_CHANGE_24H)
        ):
            rejected_reason = "filtered_late_move"
            direction = None

        # فیلتر متقارن ضد دامپِ کاذب در روند صعودی و ضد جهشِ فیک در روند نزولی (مثل اصلاح موقت در پامپ ۲۴ ساعته)
        if direction and (
            (direction == "SHORT" and change_24h >= COUNTER_TREND_H24_TH and (change_1h > 0 or prior_move_1h > 2.0))
            or (direction == "LONG" and change_24h <= -COUNTER_TREND_H24_TH and (change_1h < 0 or prior_move_1h < -2.0))
        ):
            rejected_reason = "filtered_counter_trend"
            direction = None

        in_uptrend = (change_1h >= COUNTER_TREND_H1_TH) or (change_24h >= COUNTER_TREND_H24_TH)
        in_downtrend = (change_1h <= -COUNTER_TREND_H1_TH) or (change_24h <= -COUNTER_TREND_H24_TH)
        if direction and ((direction == "SHORT" and in_uptrend) or (direction == "LONG" and in_downtrend)):
            if (
                abs_chg_5m < COUNTER_SPIKE_MIN_CHG
                or spike < COUNTER_SPIKE_MIN_MULT
                or dom_ratio < COUNTER_SPIKE_MIN_RATIO
            ):
                rejected_reason = "filtered_counter_trend"
                direction = None

        # پذیرش پول سنگین واقعی (حتی با تعداد معامله کمتر یا حضور معاملات خرد طرف مقابل)
        whale_flow_ok = (
            whale_spike_gate
            and dom_txns >= 3
            and dom_ratio >= 40.0
        )
        if direction:
            req_dom_ratio = SHORT_MIN_DOMINANT_RATIO if direction == "SHORT" else MIN_DOMINANT_RATIO
            short_normal_ok = (
                direction != "SHORT"
                or whale_flow_ok
                or (vol_5m >= SHORT_MIN_VOL_5M and abs_chg_5m >= SHORT_MIN_CHANGE_5M)
            )
            if short_normal_ok and (dom_ratio >= req_dom_ratio or whale_flow_ok):
                is_whale_signal = whale_flow_ok or (
                    avg_trade_5m >= WHALE_OVERRIDE_AVG_TRADE
                    and vol_5m >= WHALE_MIN_VOL_5M
                    and spike >= WHALE_MIN_SPIKE
                )
                prior_move_dir = prior_move_1h if direction == "LONG" else -prior_move_1h
                score = score_candidate(
                    vol_5m,
                    spike,
                    abs_chg_5m,
                    max(dom_ratio, 55.0 if whale_flow_ok else dom_ratio),
                    liquidity,
                    avg_trade_5m,
                    prior_move_dir,
                )
                matched = {
                    "mode": "WHALE" if is_whale_signal else "SPIKE",
                    "direction": direction,
                    "score": score,
                }
            else:
                rejected_reason = rejected_reason or "filtered_weak_flow"

    # ---- مسیر ۲: رادار پامپ/ریزش تدریجی ۳۰ دقیقه‌ای (TREND 30m) ----
    gt = gt_data or {}
    change_15m = _to_float(gt.get("change_15m"))
    change_30m = _to_float(gt.get("change_30m"))
    gt_vol_5m = _to_float(gt.get("vol_5m"))
    vol_30m = _to_float(gt.get("vol_30m"))
    buys_15m = _to_int(gt.get("buys_15m"))
    sells_15m = _to_int(gt.get("sells_15m"))
    buys_30m = _to_int(gt.get("buys_30m"))
    sells_30m = _to_int(gt.get("sells_30m"))
    buyers_30m = _to_int(gt.get("buyers_30m"))
    sellers_30m = _to_int(gt.get("sellers_30m"))
    total_txns_15m = buys_15m + sells_15m
    buy_ratio_15m = (buys_15m / total_txns_15m * 100.0) if total_txns_15m > 0 else 0.0
    sell_ratio_15m = (100.0 - buy_ratio_15m) if total_txns_15m > 0 else 0.0
    total_txns_30m = buys_30m + sells_30m
    unique_traders_30m = buyers_30m + sellers_30m
    avg_trade_30m = (vol_30m / total_txns_30m) if total_txns_30m > 0 else 0.0
    buy_ratio_30m = (buys_30m / total_txns_30m * 100.0) if total_txns_30m > 0 else 0.0
    sell_ratio_30m = (100.0 - buy_ratio_30m) if total_txns_30m > 0 else 0.0

    # استفاده از حجم ۵ دقیقهٔ همان منبع GeckoTerminal برای جلوگیری از ناهماهنگی زمانی بین دو API
    v5_for_30m = gt_vol_5m if gt_vol_5m > 0 else vol_5m
    avg_5m_30m = max((vol_30m - v5_for_30m) / 5.0, vol_30m / 6.0 * 0.5, 400.0) if vol_30m > 0 else 0.0
    spike_30m = (v5_for_30m / avg_5m_30m) if avg_5m_30m > 0 else 0.0

    if not matched and ENABLE_TREND_RADAR and gt_data:
        # فیلتر معامله‌گران یکتا و نسبت حجم/نقدینگی برای حذف wash-trading در ۳۰ دقیقه
        if total_txns_30m > 0 and vol_30m > liquidity * MAX_TURNOVER_30M_LIQ and total_txns_30m < 60:
            stats["filtered_wash_trade"] += 1
            return None

        abs_chg_30m = abs(change_30m)
        if (
            vol_30m >= TREND_MIN_VOL_30M
            and TREND_MIN_CHANGE_30M <= abs_chg_30m <= TREND_MAX_CHANGE_30M
            and total_txns_30m >= TREND_MIN_TXNS_30M
            and vol_5m >= TREND_MIN_VOL_5M
            and spike_30m >= TREND_MIN_SPIKE_30M
        ):
            t_dir = "LONG" if change_30m > 0 else "SHORT"
            dom_ratio_30m = buy_ratio_30m if t_dir == "LONG" else sell_ratio_30m
            dom_traders_30m = buyers_30m if t_dir == "LONG" else sellers_30m
            prior_before_30m = change_1h - change_30m

            if avg_trade_30m < TREND_MIN_AVG_TRADE_30M:
                rejected_reason = "filtered_bot_size"
                t_dir = None
            elif (
                t_dir == "LONG"
                and (
                    prior_before_30m > TREND_MAX_PRIOR_1H
                    or change_1h > TREND_MAX_TOTAL_1H
                    or change_24h > MAX_CHANGE_24H
                )
            ) or (
                t_dir == "SHORT"
                and (
                    prior_before_30m < -TREND_MAX_PRIOR_1H
                    or change_1h < -TREND_MAX_TOTAL_1H
                    or change_24h < -MAX_CHANGE_24H
                )
            ):
                rejected_reason = "filtered_late_move"
                t_dir = None
            elif (
                (t_dir == "SHORT" and change_24h >= COUNTER_TREND_H24_TH and (change_1h > 0 or prior_before_30m > 2.0))
                or (t_dir == "LONG" and change_24h <= -COUNTER_TREND_H24_TH and (change_1h < 0 or prior_before_30m < -2.0))
            ):
                rejected_reason = "filtered_counter_trend"
                t_dir = None
            elif unique_traders_30m > 0 and (
                unique_traders_30m < TREND_MIN_TRADERS_30M
                or dom_traders_30m < TREND_MIN_DOM_TRADERS_30M
            ):
                stats["filtered_wash_trade"] += 1
                return None

            if t_dir:
                # همسویی مومنتوم ۱۵ دقیقه + فعال‌بودن کندل ۵ دقیقه‌ای اخیر (نه موج متوقف یا کشیده)
                flow_15m_ok = (
                    total_txns_15m < 5
                    or (t_dir == "LONG" and buy_ratio_15m >= TREND_MIN_RATIO_15M)
                    or (t_dir == "SHORT" and sell_ratio_15m >= TREND_MIN_RATIO_15M)
                )
                flow_5m_ok = (
                    total_txns_5m < 4
                    or (t_dir == "LONG" and buy_ratio_5m >= 48.0)
                    or (t_dir == "SHORT" and sell_ratio_5m >= 48.0)
                )
                momentum_aligned = flow_15m_ok and flow_5m_ok and (
                    (
                        t_dir == "LONG"
                        and TREND_MIN_PUSH_5M <= change_5m <= TREND_MAX_PUSH_5M
                        and change_15m >= TREND_ALIGN_MIN_15M
                    )
                    or (
                        t_dir == "SHORT"
                        and -TREND_MAX_PUSH_5M <= change_5m <= -TREND_MIN_PUSH_5M
                        and change_15m <= -TREND_ALIGN_MIN_15M
                    )
                )
                if not momentum_aligned:
                    rejected_reason = "filtered_stale_trend"
                else:
                    # سخت‌گیری ضدخلاف‌روند ۱ ساعته و ۲۴ ساعته در ۳۰ دقیقه (جلوگیری از تلهٔ برگشت موقت)
                    strong_opp = (
                        (t_dir == "LONG" and (change_24h <= -15.0 or change_1h <= -6.0))
                        or (t_dir == "SHORT" and (change_24h >= 15.0 or change_1h >= 6.0))
                    )
                    min_chg_req = 3.8 if strong_opp else TREND_MIN_CHANGE_30M
                    min_rat_req = 58.0 if strong_opp else TREND_MIN_RATIO_30M
                    min_spk_req = 0.95 if strong_opp else TREND_MIN_SPIKE_30M

                    if abs_chg_30m >= min_chg_req and dom_ratio_30m >= min_rat_req and spike_30m >= min_spk_req:
                        prior_dir_30m = prior_before_30m if t_dir == "LONG" else -prior_before_30m
                        score = score_trend_candidate(
                            vol_30m, abs_chg_30m, dom_ratio_30m, liquidity, spike_30m, avg_trade_30m, prior_dir_30m
                        )
                        matched = {
                            "mode": "TREND",
                            "direction": t_dir,
                            "score": score,
                        }
                    elif strong_opp:
                        rejected_reason = "filtered_counter_trend"
                    else:
                        rejected_reason = rejected_reason or "filtered_weak_flow"

    if not matched:
        stats[rejected_reason or "no_signal"] += 1
        return None

    # فیلتر رژیم BTC (در ریزش سنگین BTC، سیگنال LONG آلتکوین تعلیق می‌شود مگر --allow-risk-off فعال باشد)
    if btc_risk_off and not allow_risk_off and matched["direction"] == "LONG":
        stats["filtered_btc_risk_off"] += 1
        return None

    return {
        **item,
        "mode": matched["mode"],
        "direction": matched["direction"],
        "score": matched["score"],
        "avg_trade_5m": avg_trade_5m,
        "avg_trade_30m": avg_trade_30m,
        "change_15m": change_15m,
        "change_30m": change_30m,
        "vol_30m": vol_30m,
        "spike_30m": spike_30m,
        "buys_30m": buys_30m,
        "sells_30m": sells_30m,
        "buyers_30m": buyers_30m,
        "sellers_30m": sellers_30m,
        "buy_ratio_30m": buy_ratio_30m,
        "sell_ratio_30m": sell_ratio_30m,
    }


def main():
    parser = argparse.ArgumentParser(description="KCEX 5m Spike + 30m Trend Pump/Dump + Majors Radar")
    parser.add_argument("--chains", nargs="+", default=list(DEFAULT_CHAINS))
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--send-above", type=float, default=50.0)
    parser.add_argument("--min-kcex-vol", type=float, default=MIN_KCEX_VOL_24H)
    parser.add_argument("--cooldown-min", type=int, default=DEFAULT_COOLDOWN_MIN, help="حداقل فاصله (دقیقه) بین دو هشدار یکسان")
    parser.add_argument("--refresh-kcex", action="store_true", help="نادیده گرفتن کش و دریافت تازه از CoinGecko")
    parser.add_argument("--telegram", action="store_true")
    parser.add_argument("--allow-risk-off", action="store_true", help="اجازه ارسال LONG حتی هنگام ریزش شدید BTC")
    args, _ = parser.parse_known_args()

    allowed_chains = {CHAIN_ALIASES.get(c.lower(), c.lower()) for c in args.chains}
    cooldown_sec = max(0, args.cooldown_min) * 60
    sent_cache = load_sent_cache(cooldown_sec)

    now_iso = datetime.now(timezone.utc).isoformat()
    print(f"[{now_iso}] شروع اسکن ۵ دقیقه‌ای + روند ۳۰ دقیقه‌ای KCEX + ارزهای بزرگ و طلا...")

    # 1) اسکن ارزهای بزرگ و طلا + بررسی رژیم BTC
    major_alerts, btc_regime = scan_major_assets()
    print(
        f"[INFO] وضعیت BTC: 5m={btc_regime['change_5m']:+.2f}% | ~1h={btc_regime['change_1h']:+.2f}% | "
        f"Risk-Off={'YES' if btc_regime['risk_off'] else 'NO'}"
    )
    print(f"[INFO] تعداد سیگنال ارزهای بزرگ و طلا: {len(major_alerts)}")
    for m in major_alerts:
        is_long = m["direction"] == "LONG"
        header = "🐋🟢 <b>ورود پول هوشمند (LONG)</b>" if is_long else "🐋🔴 <b>خروج پول هوشمند (SHORT)</b>"
        kcex_url = f"https://www.kcex.com/exchange/{m['kcex_pair']}"
        ai_note = get_major_gemini_note(m)
        msg = (
            f"{header}\n\n"
            f"💎 <b>{m['label']}</b>\n"
            f"💵 قیمت: <b>${m['price']:,.4f}</b> (۵ دقیقه: <b>{m['change_5m']:+.2f}%</b>)\n"
            f"🔥 حجم ۵ دقیقه: <b>${m['vol_5m']:,.0f}</b> (جهش <b>{m['spike']:.1f}x</b> نسبت به میانگین ۳۰ دقیقه)\n"
            f"📊 میانگین ۳۰ دقیقه: <b>${m['avg_vol']:,.0f}</b>\n"
            f"🏦 <a href=\"{kcex_url}\">معامله در KCEX</a>"
        )
        if ai_note:
            msg += f"\n\n🤖 <b>تحلیل کوتاه:</b>\n{ai_note}"

        if args.telegram:
            try:
                if send_telegram(msg):
                    print(f"[OK] ارسال شد به تلگرام (بزرگ): {m['label']} ({m['direction']} | {m['spike']:.1f}x)")
            except Exception as e:
                print(f"[ERR] خطا در ارسال تلگرام برای {m['label']}: {e}")
        else:
            print(f"[DRY-RUN MAJOR] {m['label']} | {m['direction']} | {m['spike']:.1f}x | {m['change_5m']:+.2f}%")

    # 2) اسکن آلتکوین‌های KCEX (مرحله ۱: DexScreener به‌صورت همزمان و محدودشده)
    kcex_tokens = fetch_kcex_tokens(force_refresh=args.refresh_kcex)
    print(f"[INFO] تعداد کل ارزهای KCEX برای بررسی: {len(kcex_tokens)}")

    stats = {
        "low_kcex_vol_24h": 0,
        "no_dex_pair": 0,
        "wrong_chain_or_symbol": 0,
        "price_diff": 0,
        "low_liquidity": 0,
        "bad_mcap": 0,
        "filtered_wash_trade": 0,
        "filtered_bot_size": 0,
        "filtered_late_move": 0,
        "filtered_late_candles": 0,
        "filtered_counter_trend": 0,
        "filtered_stale_trend": 0,
        "filtered_weak_flow": 0,
        "filtered_btc_risk_off": 0,
        "no_signal": 0,
        "low_score": 0,
        "cooldown_skipped": 0,
    }

    eligible_tokens = []
    for sym, info in kcex_tokens.items():
        kcex_vol_24h = _to_float(info.get("vol_24h"))
        if kcex_vol_24h < args.min_kcex_vol:
            stats["low_kcex_vol_24h"] += 1
            continue
        eligible_tokens.append((sym, info["price"], kcex_vol_24h))

    dex_results = {}
    with ThreadPoolExecutor(max_workers=DEX_WORKERS) as executor:
        future_map = {
            executor.submit(fetch_dex_pairs, sym): (sym, price, vol24)
            for sym, price, vol24 in eligible_tokens
        }
        for fut in as_completed(future_map):
            sym, kcex_price, kcex_vol_24h = future_map[fut]
            try:
                dex_results[sym] = (kcex_price, kcex_vol_24h, fut.result())
            except Exception:
                dex_results[sym] = (kcex_price, kcex_vol_24h, [])

    pre_candidates = []
    gecko_targets = []

    for sym, (kcex_price, kcex_vol_24h, pairs) in dex_results.items():
        if not pairs:
            stats["no_dex_pair"] += 1
            continue

        best_pair, saw_chain_match, saw_price_match = select_best_pair(
            pairs, sym, allowed_chains, kcex_price
        )
        if not saw_chain_match:
            stats["wrong_chain_or_symbol"] += 1
            continue
        if not saw_price_match or not best_pair:
            stats["price_diff"] += 1
            continue

        liquidity = _to_float((best_pair.get("liquidity") or {}).get("usd"))
        if liquidity < MIN_LIQUIDITY:
            stats["low_liquidity"] += 1
            continue

        mcap = _to_float(best_pair.get("marketCap") or best_pair.get("fdv"))
        if mcap < MIN_MCAP or mcap > MAX_MCAP:
            stats["bad_mcap"] += 1
            continue

        vol_obj = best_pair.get("volume") or {}
        vol_5m = _to_float(vol_obj.get("m5"))
        vol_1h = _to_float(vol_obj.get("h1"))
        spike = calc_volume_spike(vol_5m, vol_1h)

        chg_obj = best_pair.get("priceChange") or {}
        change_5m = _to_float(chg_obj.get("m5"))
        change_1h = _to_float(chg_obj.get("h1"))
        change_24h = _to_float(chg_obj.get("h24"))

        txns_5m = (best_pair.get("txns") or {}).get("m5") or {}
        buys_5m = _to_int(txns_5m.get("buys"))
        sells_5m = _to_int(txns_5m.get("sells"))
        total_txns_5m = buys_5m + sells_5m
        buy_ratio_5m = (buys_5m / total_txns_5m * 100.0) if total_txns_5m > 0 else 0.0
        sell_ratio_5m = (100.0 - buy_ratio_5m) if total_txns_5m > 0 else 0.0

        chain = (best_pair.get("chainId") or "").lower()
        pair_address = best_pair.get("pairAddress") or ""

        item = {
            "symbol": sym,
            "chain": chain,
            "pair_address": pair_address,
            "address": best_pair.get("baseToken", {}).get("address") or "",
            "price": _to_float(best_pair.get("priceUsd"), kcex_price),
            "kcex_vol_24h": kcex_vol_24h,
            "vol_5m": vol_5m,
            "vol_1h": vol_1h,
            "spike": spike,
            "change_5m": change_5m,
            "change_1h": change_1h,
            "change_24h": change_24h,
            "buys_5m": buys_5m,
            "sells_5m": sells_5m,
            "buy_ratio_5m": buy_ratio_5m,
            "sell_ratio_5m": sell_ratio_5m,
            "liquidity": liquidity,
            "mcap": mcap,
            "url": best_pair.get("url") or "",
        }
        pre_candidates.append(item)

        # پیش‌فیلتر برای استعلام دسته‌ای GeckoTerminal (اجازهٔ مکث جزئی ۵ دقیقه‌ای در روندهای ۱ ساعته فعال)
        is_5m_not_reversed = (
            abs(change_5m) >= 0.20
            or abs(change_1h) >= 2.0
        )
        if ENABLE_TREND_RADAR and pair_address and vol_1h >= TREND_MIN_VOL_30M and vol_5m >= TREND_MIN_VOL_5M and is_5m_not_reversed:
            gecko_targets.append((chain, pair_address))

    print(f"[INFO] استعلام دیتای ۳۰ دقیقه‌ای از GeckoTerminal برای {len(gecko_targets)} استخر فعال...")
    gecko_map = fetch_geckoterminal_m30(gecko_targets) if ENABLE_TREND_RADAR else {}
    print(f"[INFO] دیتای ۳۰ دقیقه‌ای دریافت‌شده از GeckoTerminal: {len(gecko_map)} استخر")

    candidates = []
    for item in pre_candidates:
        gt_key = (item["chain"], item["pair_address"].lower())
        gt_data = gecko_map.get(gt_key)
        res = evaluate_candidate(
            item, gt_data, btc_regime["risk_off"], args.allow_risk_off, stats
        )
        if not res:
            continue

        if res["score"] < args.send_above:
            stats["low_score"] += 1
            continue

        if should_skip_cooldown(sent_cache, res["symbol"], res["direction"], res["score"], cooldown_sec):
            stats["cooldown_skipped"] += 1
            continue

        candidates.append(res)

    candidates.sort(key=lambda x: x["score"], reverse=True)

    # کنترل دقیق کندل‌های ۵ دقیقه‌ای برای کاندیداهای نهایی (حذف ورود در کندل ۵-۶ + محاسبه SL و TP1)
    verified_list = []
    for idx, cand in enumerate(candidates[: max(args.top, OHLCV_VERIFY_MAX)]):
        if idx > 0:
            time.sleep(1.5)
        ohlcv_5m = fetch_geckoterminal_ohlcv_5m(cand["chain"], cand["pair_address"], limit=18)
        is_late_c, late_reason, plan = verify_5m_candles_and_plan(cand, ohlcv_5m)
        if is_late_c:
            stats["filtered_late_candles"] += 1
            print(f"[INFO] حذف دیررس روی کندل ({cand['symbol']} {cand['direction']}): {late_reason}")
            continue
        cand["plan"] = plan
        verified_list.append(cand)
        if len(verified_list) >= args.top:
            break

    top_list = verified_list

    print(f"[INFO] تعداد ارزهای واجد شرایط در KCEX (پس از کنترل کندل): {len(top_list)} (اولیه: {len(candidates)})")
    print("[STATS] آمار رد شدن ارزها:", json.dumps(stats, ensure_ascii=False))

    cache_updated = False
    for t in top_list:
        kcex_url = f"https://www.kcex.com/exchange/{t['symbol']}_USDT"
        if t["chain"] == "solana":
            sec_url = f"https://rugcheck.xyz/tokens/{t['address']}"
            sec_name = "RugCheck"
        else:
            sec_url = f"https://tokensniffer.com/token/{t['chain']}/{t['address']}"
            sec_name = "TokenSniffer"

        is_long = t["direction"] == "LONG"
        if t["mode"] == "TREND":
            header = (
                "📈🟢 <b>رادار صعود تدریجی ۳۰ دقیقه‌ای KCEX (LONG)</b>"
                if is_long
                else "📉🔴 <b>رادار ریزش تدریجی ۳۰ دقیقه‌ای KCEX (SHORT)</b>"
            )
            traders_30m = t["buyers_30m"] + t["sellers_30m"]
            traders_note = f" | {traders_30m} معامله‌گر" if traders_30m > 0 else ""
            ratio_30_txt = f"{t['buy_ratio_30m']:.0f}% خرید" if is_long else f"{t['sell_ratio_30m']:.0f}% فروش"
            txns_line = (
                f"🟢/🔴 خرید و فروش ۳۰ دقیقه: <b>{t['buys_30m']} / {t['sells_30m']}</b> "
                f"({ratio_30_txt}{traders_note} | میانگین <b>${t['avg_trade_30m']:,.0f}</b>)"
            )
            vol_line = (
                f"🔥 حجم ۵ دقیقه: <b>${t['vol_5m']:,.0f}</b> (جهش <b>{t['spike_30m']:.1f}x</b>) | "
                f"حجم ۳۰ دقیقه: <b>${t['vol_30m']:,.0f}</b>"
            )
            chg_line = (
                f"📊 تغییرات: ۵دقیقه <b>{t['change_5m']:+.1f}%</b> | "
                f"۳۰دقیقه <b>{t['change_30m']:+.1f}%</b> | "
                f"۱ساعت <b>{t['change_1h']:+.1f}%</b> | ۲۴ساعت <b>{t['change_24h']:+.1f}%</b>"
            )
        else:
            if t["mode"] == "WHALE":
                header = (
                    "🐋🟢 <b>ورود پول سنگین / نهنگ KCEX (LONG)</b>"
                    if is_long
                    else "🐋🔴 <b>خروج پول سنگین / نهنگ KCEX (SHORT)</b>"
                )
            else:
                header = (
                    "🚨🟢 <b>رادار پامپ / ورود پول KCEX (LONG)</b>"
                    if is_long
                    else "🚨🔴 <b>رادار دامپ / خروج پول KCEX (SHORT)</b>"
                )
            ratio_text = f"{t['buy_ratio_5m']:.0f}% خرید" if is_long else f"{t['sell_ratio_5m']:.0f}% فروش"
            txns_line = (
                f"🟢/🔴 خرید و فروش ۵ دقیقه: <b>{t['buys_5m']} / {t['sells_5m']}</b> "
                f"({ratio_text} | میانگین <b>${t['avg_trade_5m']:,.0f}</b>)"
            )
            vol_line = (
                f"🔥 حجم ۵ دقیقه: <b>${t['vol_5m']:,.0f}</b> (جهش <b>{t['spike']:.1f}x</b>) | "
                f"حجم ۱ ساعت: <b>${t['vol_1h']:,.0f}</b>"
            )
            chg_line = (
                f"📊 تغییرات: ۵دقیقه <b>{t['change_5m']:+.1f}%</b> | "
                f"۱ساعت <b>{t['change_1h']:+.1f}%</b> | ۲۴ساعت <b>{t['change_24h']:+.1f}%</b>"
            )

        plan = t["plan"]
        plan_block = (
            f"\n🎯 <b>پلن اسکلپ (پیشنهادی):</b>\n"
            f"• ورود: <b>${plan['entry']:.6g}</b>\n"
            f"• حد ضرر: <b>${plan['sl']:.6g}</b> (<b>{plan['sl_pct']:+.2f}%</b>)\n"
            f"• تارگت ۱: <b>${plan['tp1']:.6g}</b> (<b>{plan['tp1_pct']:+.2f}%</b> | R/R 1:{plan['tp1_rr'] if 'tp1_rr' in plan else plan['rr']:.1f})"
        )

        ai_note = get_gemini_note(t)
        msg = (
            f"{header}\n\n"
            f"🪙 <b>{t['symbol']}</b> ({t['chain'].upper()}) | امتیاز: <b>{t['score']}/100</b>\n"
            f"💵 قیمت: <b>${t['price']:.6g}</b>\n"
            f"{chg_line}\n"
            f"{vol_line}\n"
            f"📈 حجم ۲۴ساعته KCEX: <b>${t['kcex_vol_24h']:,.0f}</b>\n"
            f"{txns_line}\n"
            f"💧 نقدینگی: <b>${t['liquidity']:,.0f}</b>\n"
            f"📊 مارکت‌کپ: <b>${t['mcap']:,.0f}</b>"
            f"{plan_block}\n"
            f"🏦 <a href=\"{kcex_url}\">معامله در KCEX</a> | 🔗 <a href=\"{t['url']}\">DexScreener</a> | 🛡️ <a href=\"{sec_url}\">{sec_name}</a>"
        )
        if ai_note:
            msg += f"\n\n🤖 <b>تحلیل کوتاه:</b>\n{ai_note}"

        if args.telegram:
            try:
                if send_telegram(msg):
                    sent_cache[f"{t['symbol']}:{t['direction']}"] = {
                        "ts": time.time(),
                        "score": t["score"],
                    }
                    cache_updated = True
                    print(f"[OK] ارسال شد به تلگرام: {t['symbol']} ({t['mode']} {t['direction']} | امتیاز {t['score']})")
            except Exception as e:
                print(f"[ERR] خطا در ارسال تلگرام برای {t['symbol']}: {e}")
        else:
            print(
                f"[DRY-RUN] {t['symbol']} | {t['mode']} {t['direction']} | score={t['score']} | "
                f"vol5m=${t['vol_5m']:,.0f} | 5m={t['change_5m']:+.1f}% | 1h={t['change_1h']:+.1f}% | "
                f"SL={plan['sl_pct']:+.2f}% | TP1={plan['tp1_pct']:+.2f}%"
            )

    if cache_updated:
        save_sent_cache(sent_cache)


if __name__ == "__main__":
    main()
