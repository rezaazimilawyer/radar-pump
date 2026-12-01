#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pump_radar.py — رادار جهش حجم ۵ دقیقه‌ای + پامپ تدریجی ۱ ساعته (KCEX + پول هوشمند ارزهای بزرگ و طلا)
"""

import os
import json
import time
import html
import argparse
import urllib.request
import urllib.error
import urllib.parse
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
IGNORE_SYMBOLS = {
    "USDT", "USDC", "DAI", "FDUSD", "TUSD", "USDE", "BUSD",
    "BTC", "ETH", "WBTC", "WETH", "STETH", "SOL", "BNB", "XRP", "PAXG", "XAUT"
}

KCEX_CACHE_FILE = "kcex_cache.json"
KCEX_CACHE_TTL = 30 * 60     # اعتبار کش: ۳۰ دقیقه (به‌روزرسانی سریع‌تر قیمت و حجم ارزهای در حال پامپ)

MAX_COINGECKO_PAGES = 12     # بررسی همهٔ صفحات KCEX (هر صفحه تا ۱۰۰ ارز)
CG_PAGE_DELAY = 3.0          # مکث بین صفحه‌های CoinGecko
CG_MAX_RETRIES = 3           # تعداد تلاش مجدد در صورت دریافت 429

MIN_KCEX_VOL_24H = 15_000    # حداقل ۱۵ هزار دلار حجم ۲۴ ساعته در KCEX (برای شکار زودتر ارزهای کم‌حجم)
MAX_PRICE_DIFF = 0.65        # حداکثر ۶۵٪ اختلاف قیمت عادی با کش KCEX
PUMP_MAX_PRICE_DIFF = 1.25   # حداکثر ۱۲۵٪ اختلاف قیمت هنگام جهش شدید + نقدینگی مناسب (جلوگیری از حذف پامپ‌های +۱۰۰٪)
PUMP_DIFF_MIN_LIQ = 50_000   # حداقل نقدینگی لازم برای پذیرش اختلاف قیمت تا ۱۲۵٪ هنگام پامپ

# --- فیلترهای رادار لحظه‌ای ۵ دقیقه‌ای ---
MIN_VOL_5M = 500             # حداقل ۵۰۰ دلار حجم در ۵ دقیقه
MIN_VOL_SPIKE = 1.5          # حداقل ۱.۵ برابر میانگین ۵ دقیقه‌ایِ ۱ ساعت اخیر
MIN_CHANGE_5M = 1.2          # حداقل ±۱.۲٪ تغییر قیمت در ۵ دقیقه
MAX_CHANGE_5M = 60.0         # حداکثر ±۶۰٪ (جلوگیری از ورود روی قله/کف هیجانی)
MIN_DOMINANT_RATIO = 53.0    # حداقل ۵۳٪ خرید (برای لانگ) یا ۵۳٪ فروش (برای شورت)
MIN_TXNS_5M = 6              # حداقل ۶ معامله در ۵ دقیقه

# --- فیلترهای رادار پامپ/دامپ تدریجی ۱ ساعته (برای رشدهای پله‌ای مثل +۳۳٪) ---
ENABLE_TREND_RADAR = True
TREND_MIN_CHANGE_1H = 8.0    # حداقل ±۸٪ تغییر قیمت در ۱ ساعت اخیر
TREND_MAX_CHANGE_1H = 80.0   # حداکثر ±۸۰٪
TREND_MIN_VOL_1H = 25_000    # حداقل ۲۵ هزار دلار حجم در ۱ ساعت اخیر
TREND_MIN_TXNS_1H = 30       # حداقل ۳۰ معامله در ۱ ساعت اخیر
TREND_MIN_RATIO_1H = 55.0    # حداقل ۵۵٪ خرید (یا فروش) در ۱ ساعت اخیر

# --- فیلتر ضد دامپِ کاذب (اصلاح در روند صعودی) ---
COUNTER_TREND_H1_TH = 4.0    # اگر ۱ ساعته بالای +۴٪ بود...
COUNTER_TREND_H24_TH = 15.0  # ...یا ۲۴ ساعته بالای +۱۵٪ بود، شرط شورت سخت‌تر می‌شود:
COUNTER_SHORT_MIN_CHG = 2.5  # حداقل -۲.۵٪ ریزش در ۵ دقیقه
COUNTER_SHORT_MIN_SPIKE = 2.0
COUNTER_SHORT_MIN_SELL = 60.0  # حداقل ۶۰٪ فروش در ۵ دقیقه

MIN_LIQUIDITY = 20_000       # حداقل ۲۰ هزار دلار نقدینگی
MIN_MCAP = 100_000           # حداقل ۱۰۰ هزار دلار مارکت‌کپ
MAX_MCAP = 500_000_000       # حداکثر ۵۰۰ میلیون دلار مارکت‌کپ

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
MAJOR_MIN_SPIKE = 3.0        # حداقل ۳ برابر میانگین ۳۰ دقیقه
MAJOR_MIN_CHANGE_5M = 0.35   # حداقل ±۰.۳۵٪ حرکت قیمت در ۵ دقیقه

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; PumpRadar/3.1)",
    "Accept": "application/json",
}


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
        ts = float(payload.get("ts") or 0)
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


def fetch_kcex_tokens(force_refresh: bool = False):
    """دریافت لیست تمام ارزهای جفت USDT در KCEX از کش یا CoinGecko (KCEX API عمومی مستقیم ندارد)"""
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
            price = tk.get("converted_last", {}).get("usd") or tk.get("last") or 0
            vol = tk.get("converted_volume", {}).get("usd") or 0
            try:
                price = float(price)
                vol = float(vol)
            except (TypeError, ValueError):
                continue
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
    """جستجوی جفت‌ارزهای یک نماد در DexScreener"""
    q = urllib.parse.quote(symbol)
    url = f"https://api.dexscreener.com/latest/dex/search?q={q}"
    try:
        data = http_get_json(url, timeout=12, retries=2, backoff=3.0)
        return data.get("pairs") or []
    except Exception:
        return []


def score_candidate(vol_5m, spike, abs_change_5m, dominant_ratio, liquidity):
    """محاسبه امتیاز ۰ تا ۱۰۰ برای رادار ۵ دقیقه‌ای"""
    score = 0.0
    score += min(30.0, (spike / 6.0) * 30.0)
    score += min(25.0, (vol_5m / 30_000.0) * 25.0)
    score += min(20.0, (abs_change_5m / 12.0) * 20.0)
    score += min(15.0, max(0.0, (dominant_ratio - 50.0) / 35.0) * 15.0)
    score += min(10.0, (liquidity / 200_000.0) * 10.0)
    return round(min(100.0, score), 1)


def score_trend_candidate(vol_1h, abs_change_1h, dominant_ratio_1h, liquidity):
    """محاسبه امتیاز ۰ تا ۱۰۰ برای رادار پامپ/دامپ تدریجی ۱ ساعته"""
    score = 0.0
    score += min(30.0, (abs_change_1h / 25.0) * 30.0)
    score += min(30.0, (vol_1h / 300_000.0) * 30.0)
    score += min(25.0, max(0.0, (dominant_ratio_1h - 50.0) / 25.0) * 25.0)
    score += min(15.0, (liquidity / 300_000.0) * 15.0)
    return round(min(100.0, score), 1)


def call_gemini(prompt: str):
    """ارسال پرامپت به Gemini و دریافت پاسخ کوتاه"""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("[WARN] GEMINI_API_KEY تنظیم نشده است.")
        return ""

    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
    for model in ("gemini-3.8-flash",):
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
        except Exception as e:
            print(f"[WARN] خطای Gemini ({model}): {e}")
    return ""


def get_gemini_note(t: dict):
    side_fa = "رشد (پامپ / ورود پول)" if t["direction"] == "LONG" else "ریزش (دامپ / خروج پول)"
    mode_fa = "پامپ/دامپ تدریجی ۱ ساعته" if t["mode"] == "TREND" else "جهش ۵ دقیقه‌ای"
    prompt = (
        f"ارز {t['symbol']} روی شبکه {t['chain']} ({mode_fa}) در ۵ دقیقه اخیر {t['change_5m']:+.1f}%، "
        f"در ۱ ساعت اخیر {t['change_1h']:+.1f}% و در ۲۴ ساعت اخیر {t['change_24h']:+.1f}% حرکت داشته ({side_fa}). "
        f"حجم ۵ دقیقه ${t['vol_5m']:,.0f} (جهش {t['spike']:.1f}x)، حجم ۱ ساعت ${t['vol_1h']:,.0f}، "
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


def scan_major_assets():
    """بررسی جهش حجم ۵ دقیقه‌ای ارزهای بزرگ و طلا نسبت به میانگین ۳۰ دقیقه اخیر (OKX)"""
    alerts = []
    limit = MAJOR_LOOKBACK_CANDLES + 3
    for label, inst_id, kcex_pair in MAJOR_ASSETS:
        url = f"https://www.okx.com/api/v5/market/candles?instId={inst_id}&bar=5m&limit={limit}"
        try:
            res = http_get_json(url, timeout=12, retries=2, backoff=2.0)
            candles = res.get("data") or []
            if len(candles) < MAJOR_LOOKBACK_CANDLES + 2:
                continue

            last = candles[1]
            prev = candles[2 : 2 + MAJOR_LOOKBACK_CANDLES]

            o = float(last[1])
            c = float(last[4])
            vol_5m = float(last[7])
            if o <= 0 or vol_5m <= 0:
                continue

            avg_vol = sum(float(x[7]) for x in prev) / len(prev)
            if avg_vol <= 0:
                continue

            spike = vol_5m / avg_vol
            change_5m = (c - o) / o * 100.0

            if spike >= MAJOR_MIN_SPIKE and abs(change_5m) >= MAJOR_MIN_CHANGE_5M:
                alerts.append({
                    "label": label,
                    "inst_id": inst_id,
                    "kcex_pair": kcex_pair,
                    "price": c,
                    "change_5m": change_5m,
                    "vol_5m": vol_5m,
                    "avg_vol": avg_vol,
                    "spike": spike,
                    "direction": "LONG" if change_5m > 0 else "SHORT",
                })
        except Exception as e:
            print(f"[WARN] خطا در بررسی {label}: {e}")
        time.sleep(0.15)
    return alerts


def send_telegram(text: str):
    token = os.environ.get("TG_TOKEN") or os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TG_CHAT") or os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("[WARN] TG_TOKEN یا TG_CHAT تنظیم نشده؛ پیام ارسال نشد.")
        return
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


def main():
    parser = argparse.ArgumentParser(description="KCEX 5m Spike + 1h Trend Pump/Dump + Majors Radar")
    parser.add_argument("--chains", nargs="+", default=list(DEFAULT_CHAINS))
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--send-above", type=float, default=40.0)
    parser.add_argument("--min-kcex-vol", type=float, default=MIN_KCEX_VOL_24H)
    parser.add_argument("--refresh-kcex", action="store_true", help="نادیده گرفتن کش و دریافت تازه از CoinGecko")
    parser.add_argument("--telegram", action="store_true")
    parser.add_argument("--allow-risk-off", action="store_true")
    args, _ = parser.parse_known_args()

    allowed_chains = {CHAIN_ALIASES.get(c.lower(), c.lower()) for c in args.chains}

    now_iso = datetime.now(timezone.utc).isoformat()
    print(f"[{now_iso}] شروع اسکن ۵ دقیقه‌ای + روند ۱ ساعته KCEX + ارزهای بزرگ و طلا...")

    # 1) اسکن ارزهای بزرگ و طلا
    major_alerts = scan_major_assets()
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
                send_telegram(msg)
                print(f"[OK] ارسال شد به تلگرام (بزرگ): {m['label']} ({m['direction']} | {m['spike']:.1f}x)")
            except Exception as e:
                print(f"[ERR] خطا در ارسال تلگرام برای {m['label']}: {e}")
        else:
            print(f"[DRY-RUN MAJOR] {m['label']} | {m['direction']} | {m['spike']:.1f}x | {m['change_5m']:+.2f}%")

    # 2) اسکن آلتکوین‌های KCEX (رادار ۵ دقیقه‌ای + رادار پامپ/دامپ تدریجی ۱ ساعته)
    kcex_tokens = fetch_kcex_tokens(force_refresh=args.refresh_kcex)
    print(f"[INFO] تعداد کل ارزهای KCEX برای بررسی: {len(kcex_tokens)}")

    stats = {
        "low_kcex_vol_24h": 0,
        "no_dex_pair": 0,
        "wrong_chain_or_symbol": 0,
        "price_diff": 0,
        "low_liquidity": 0,
        "bad_mcap": 0,
        "filtered_counter_trend_short": 0,
        "no_signal": 0,
        "low_score": 0,
    }
    candidates = []

    for sym, info in kcex_tokens.items():
        kcex_vol_24h = float(info.get("vol_24h") or 0)
        if kcex_vol_24h < args.min_kcex_vol:
            stats["low_kcex_vol_24h"] += 1
            continue

        kcex_price = info["price"]
        pairs = fetch_dex_pairs(sym)
        time.sleep(0.22)

        if not pairs:
            stats["no_dex_pair"] += 1
            continue

        best_pair = None
        best_liq = -1.0
        saw_chain_match = False
        saw_price_match = False

        for p in pairs:
            chain = (p.get("chainId") or "").lower()
            base_sym = (p.get("baseToken", {}).get("symbol") or "").upper()
            if base_sym != sym or chain not in allowed_chains:
                continue
            saw_chain_match = True

            try:
                dex_price = float(p.get("priceUsd") or 0)
            except (TypeError, ValueError):
                dex_price = 0.0
            if dex_price <= 0:
                continue

            liq = float((p.get("liquidity") or {}).get("usd") or 0)
            chg_obj_tmp = p.get("priceChange") or {}
            chg_1h_tmp = abs(float(chg_obj_tmp.get("h1") or 0))
            chg_24h_tmp = abs(float(chg_obj_tmp.get("h24") or 0))
            diff = abs(dex_price - kcex_price) / kcex_price
            is_fast_pump = (
                dex_price > kcex_price
                and liq >= PUMP_DIFF_MIN_LIQ
                and (chg_1h_tmp >= 25.0 or chg_24h_tmp >= 40.0)
            )
            max_allowed_diff = PUMP_MAX_PRICE_DIFF if is_fast_pump else MAX_PRICE_DIFF
            if diff > max_allowed_diff:
                continue
            saw_price_match = True

            if liq > best_liq:
                best_liq = liq
                best_pair = p

        if not saw_chain_match:
            stats["wrong_chain_or_symbol"] += 1
            continue
        if not saw_price_match or not best_pair:
            stats["price_diff"] += 1
            continue

        liquidity = float((best_pair.get("liquidity") or {}).get("usd") or 0)
        if liquidity < MIN_LIQUIDITY:
            stats["low_liquidity"] += 1
            continue

        mcap = float(best_pair.get("marketCap") or best_pair.get("fdv") or 0)
        if mcap < MIN_MCAP or mcap > MAX_MCAP:
            stats["bad_mcap"] += 1
            continue

        vol_obj = best_pair.get("volume") or {}
        vol_5m = float(vol_obj.get("m5") or 0)
        vol_1h = float(vol_obj.get("h1") or 0)
        avg_5m = (vol_1h / 12.0) if vol_1h > 0 else 0.0
        spike = (vol_5m / avg_5m) if avg_5m > 0 else 0.0

        chg_obj = best_pair.get("priceChange") or {}
        change_5m = float(chg_obj.get("m5") or 0)
        change_1h = float(chg_obj.get("h1") or 0)
        change_24h = float(chg_obj.get("h24") or 0)

        txns_5m = (best_pair.get("txns") or {}).get("m5") or {}
        buys_5m = int(txns_5m.get("buys") or 0)
        sells_5m = int(txns_5m.get("sells") or 0)
        total_txns_5m = buys_5m + sells_5m
        buy_ratio_5m = (buys_5m / total_txns_5m * 100.0) if total_txns_5m > 0 else 0.0
        sell_ratio_5m = 100.0 - buy_ratio_5m if total_txns_5m > 0 else 0.0

        txns_1h = (best_pair.get("txns") or {}).get("h1") or {}
        buys_1h = int(txns_1h.get("buys") or 0)
        sells_1h = int(txns_1h.get("sells") or 0)
        total_txns_1h = buys_1h + sells_1h
        buy_ratio_1h = (buys_1h / total_txns_1h * 100.0) if total_txns_1h > 0 else 0.0
        sell_ratio_1h = 100.0 - buy_ratio_1h if total_txns_1h > 0 else 0.0

        # ---- بررسی مسیر ۱: رادار جهش ۵ دقیقه‌ای (SPIKE) ----
        matched = None
        abs_chg_5m = abs(change_5m)
        if (
            vol_5m >= MIN_VOL_5M
            and spike >= MIN_VOL_SPIKE
            and MIN_CHANGE_5M <= abs_chg_5m <= MAX_CHANGE_5M
            and total_txns_5m >= MIN_TXNS_5M
        ):
            direction = "LONG" if change_5m > 0 else "SHORT"
            dom_ratio = buy_ratio_5m if direction == "LONG" else sell_ratio_5m

            # فیلتر ضد دامپِ کاذب در میانهٔ روند صعودی قوی
            in_uptrend = (change_1h >= COUNTER_TREND_H1_TH) or (change_24h >= COUNTER_TREND_H24_TH)
            if direction == "SHORT" and in_uptrend:
                if (
                    abs_chg_5m < COUNTER_SHORT_MIN_CHG
                    or spike < COUNTER_SHORT_MIN_SPIKE
                    or sell_ratio_5m < COUNTER_SHORT_MIN_SELL
                ):
                    stats["filtered_counter_trend_short"] += 1
                    direction = None

            if direction and dom_ratio >= MIN_DOMINANT_RATIO:
                score = score_candidate(vol_5m, spike, abs_chg_5m, dom_ratio, liquidity)
                matched = {
                    "mode": "SPIKE",
                    "direction": direction,
                    "score": score,
                }

        # ---- بررسی مسیر ۲: رادار پامپ/دامپ تدریجی ۱ ساعته (TREND) ----
        if not matched and ENABLE_TREND_RADAR:
            abs_chg_1h = abs(change_1h)
            if (
                vol_1h >= TREND_MIN_VOL_1H
                and TREND_MIN_CHANGE_1H <= abs_chg_1h <= TREND_MAX_CHANGE_1H
                and total_txns_1h >= TREND_MIN_TXNS_1H
            ):
                t_dir = "LONG" if change_1h > 0 else "SHORT"
                dom_ratio_1h = buy_ratio_1h if t_dir == "LONG" else sell_ratio_1h
                if dom_ratio_1h >= TREND_MIN_RATIO_1H:
                    score = score_trend_candidate(vol_1h, abs_chg_1h, dom_ratio_1h, liquidity)
                    matched = {
                        "mode": "TREND",
                        "direction": t_dir,
                        "score": score,
                    }

        if not matched:
            stats["no_signal"] += 1
            continue

        if matched["score"] < args.send_above:
            stats["low_score"] += 1
            continue

        candidates.append({
            "symbol": sym,
            "mode": matched["mode"],
            "direction": matched["direction"],
            "chain": (best_pair.get("chainId") or "").lower(),
            "address": best_pair.get("baseToken", {}).get("address") or "",
            "price": float(best_pair.get("priceUsd") or kcex_price),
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
            "buys_1h": buys_1h,
            "sells_1h": sells_1h,
            "buy_ratio_1h": buy_ratio_1h,
            "sell_ratio_1h": sell_ratio_1h,
            "liquidity": liquidity,
            "mcap": mcap,
            "score": matched["score"],
            "url": best_pair.get("url") or "",
        })

    candidates.sort(key=lambda x: x["score"], reverse=True)
    top_list = candidates[: args.top]

    print(f"[INFO] تعداد ارزهای واجد شرایط در KCEX: {len(candidates)}")
    print("[STATS] آمار رد شدن ارزها:", json.dumps(stats, ensure_ascii=False))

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
                "📈🟢 <b>رادار پامپ تدریجی ۱ ساعته KCEX (LONG)</b>"
                if is_long
                else "📉🔴 <b>رادار ریزش تدریجی ۱ ساعته KCEX (SHORT)</b>"
            )
            txns_line = (
                f"🟢/🔴 خرید و فروش ۱ ساعت: <b>{t['buys_1h']} / {t['sells_1h']}</b> "
                f"({t['buy_ratio_1h']:.0f}% خرید)" if is_long
                else f"🟢/🔴 خرید و فروش ۱ ساعت: <b>{t['buys_1h']} / {t['sells_1h']}</b> "
                f"({t['sell_ratio_1h']:.0f}% فروش)"
            )
        else:
            header = (
                "🚨🟢 <b>رادار پامپ / ورود پول KCEX (LONG)</b>"
                if is_long
                else "🚨🔴 <b>رادار دامپ / خروج پول KCEX (SHORT)</b>"
            )
            ratio_text = f"{t['buy_ratio_5m']:.0f}% خرید" if is_long else f"{t['sell_ratio_5m']:.0f}% فروش"
            txns_line = f"🟢/🔴 خرید و فروش ۵ دقیقه: <b>{t['buys_5m']} / {t['sells_5m']}</b> ({ratio_text})"

        ai_note = get_gemini_note(t)
        msg = (
            f"{header}\n\n"
            f"🪙 <b>{t['symbol']}</b> ({t['chain'].upper()}) | امتیاز: <b>{t['score']}/100</b>\n"
            f"💵 قیمت: <b>${t['price']:.6g}</b>\n"
            f"📊 تغییرات: ۵دقیقه <b>{t['change_5m']:+.1f}%</b> | ۱ساعت <b>{t['change_1h']:+.1f}%</b> | ۲۴ساعت <b>{t['change_24h']:+.1f}%</b>\n"
            f"🔥 حجم ۵ دقیقه: <b>${t['vol_5m']:,.0f}</b> (جهش <b>{t['spike']:.1f}x</b>) | حجم ۱ ساعت: <b>${t['vol_1h']:,.0f}</b>\n"
            f"📈 حجم ۲۴ساعته KCEX: <b>${t['kcex_vol_24h']:,.0f}</b>\n"
            f"{txns_line}\n"
            f"💧 نقدینگی: <b>${t['liquidity']:,.0f}</b>\n"
            f"📊 مارکت‌کپ: <b>${t['mcap']:,.0f}</b>\n"
            f"🏦 <a href=\"{kcex_url}\">معامله در KCEX</a> | 🔗 <a href=\"{t['url']}\">DexScreener</a> | 🛡️ <a href=\"{sec_url}\">{sec_name}</a>"
        )
        if ai_note:
            msg += f"\n\n🤖 <b>تحلیل کوتاه:</b>\n{ai_note}"

        if args.telegram:
            try:
                send_telegram(msg)
                print(f"[OK] ارسال شد به تلگرام: {t['symbol']} ({t['mode']} {t['direction']} | امتیاز {t['score']})")
            except Exception as e:
                print(f"[ERR] خطا در ارسال تلگرام برای {t['symbol']}: {e}")
        else:
            print(
                f"[DRY-RUN] {t['symbol']} | {t['mode']} {t['direction']} | score={t['score']} | "
                f"vol5m=${t['vol_5m']:,.0f} | 5m={t['change_5m']:+.1f}% | 1h={t['change_1h']:+.1f}%"
            )


if __name__ == "__main__":
    main()
