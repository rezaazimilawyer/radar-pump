#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pump_radar.py —- رادار جهش حجم ۵ دقیقه‌ای و رادار روند تدریجی ۱ ساعته
(پامپ/دامپ KCEX + پول هوشمند ارزهای بزرگ و طلا)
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

# ================== تنظیمات فیلتر آلت‌کوین‌های KCEX ==================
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
KCEX_CACHE_TTL = 6 * 3600    # اعتبار کش: ۶ ساعت

MAX_COINGECKO_PAGES = 12     # بررسی همهٔ صفحات KCEX (هر صفحه تا ۱۰۰ ارز)
CG_PAGE_DELAY = 3.0          # مکث بین صفحه‌های CoinGecko
CG_MAX_RETRIES = 3           # تعداد تلاش مجدد در صورت دریافت 429

MIN_KCEX_VOL_24H = 50_000    # حداقل ۵۰ هزار دلار حجم ۲۴ ساعته در KCEX
MAX_PRICE_DIFF = 0.25        # حداکثر ۲۵٪ اختلاف قیمت بین DEX و KCEX
MIN_VOL_5M = 500             # حداقل ۵۰۰ دلار حجم در ۵ دقیقه
MIN_VOL_SPIKE = 1.5          # حداقل ۱.۵ برابر میانگین ۵ دقیقه‌ایِ ۱ ساعت اخیر
MIN_CHANGE_5M = 1.2          # حداقل ±۱.۲٪ تغییر قیمت در ۵ دقیقه
MAX_CHANGE_5M = 60.0         # حداکثر ±۶۰٪ (جلوگیری از ورود روی قله/کف هیجانی)
MIN_DOMINANT_RATIO = 53.0    # حداقل ۵۳٪ خرید (برای لانگ) یا ۵۳٪ فروش (برای شورت)
MIN_TXNS_5M = 6              # حداقل ۶ معامله در ۵ دقیقه
MIN_LIQUIDITY = 20_000       # حداقل ۲۰ هزار دلار نقدینگی
MIN_MCAP = 100_000           # حداقل ۱۰۰ هزار دلار مارکت‌کپ
MAX_MCAP = 500_000_000       # حداکثر ۵۰۰ میلیون دلار مارکت‌کپ

# ================== (جدید) تنظیمات رادار پامپ تدریجی ==================
MIN_CHANGE_1H_GRADUAL = 8.0          # حداقل +۸٪ رشد در ۱ ساعت
MIN_BUY_RATIO_1H_GRADUAL = 55.0      # حداقل ۵۵٪ خرید در ۱ ساعت

# ================== (جدید) تنظیمات سخت‌گیرانه برای شورت در روند صعودی ==================
UPTREND_THRESHOLD_H1 = 5.0           # تعریف روند صعودی: رشد بیش از +۵٪ در ۱ ساعت
STRICT_MIN_CHANGE_5M_SHORT = 2.5     # حداقل افت ۵ دقیقه‌ای برای شورت در روند صعودی: ۲.۵٪
STRICT_MIN_SELL_RATIO_SHORT = 60.0   # حداقل نسبت فروش برای شورت در روند صعودی: ۶۰٪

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


def fetch_kcex_tokens():
    """دریافت لیست تمام ارزهای جفت USDT در KCEX از کش یا CoinGecko"""
    cached = load_kcex_cache()
    if cached:
        return cached

    secret_b66ff6a0 = os.environ.get("COINGECKO_API_KEY", "").strip()
    extra_headers = {"x-cg-demo-api-key": secret_b66ff6a0} if secret_b66ff6a0 else None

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
    """محاسبه امتیاز ۰ تا ۱۰۰ برای جهش ۵ دقیقه‌ای"""
    score = 0.0
    score += min(30.0, (spike / 6.0) * 30.0)
    score += min(25.0, (vol_5m / 30_000.0) * 25.0)
    score += min(20.0, (abs_change_5m / 12.0) * 20.0)
    score += min(15.0, max(0.0, (dominant_ratio - 50.0) / 35.0) * 15.0)
    score += min(10.0, (liquidity / 200_000.0) * 10.0)
    return round(min(100.0, score), 1)


def call_gemini(prompt: str):
    """ارسال پرامپت به Gemini و دریافت پاسخ کوتاه"""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("[WARN] GEMINI_API_KEY تنظیم نشده است.")
        return ""

    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
    for model in ("gemini-1.5-flash", "gemini-pro"):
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
    prompt = (
        f"ارز {t['symbol']} روی شبکه {t['chain']} در ۵ دقیقه اخیر {t['change_5m']:+.1f}% {side_fa} داشته، "
        f"حجم ۵ دقیقه ${t['vol_5m']:,.0f} (جهش {t['spike']:.1f}x)، "
        f"حجم ۲۴ ساعته KCEX برابر ${t['kcex_vol_24h']:,.0f}، "
        f"معاملات ۵ دقیقه: {t['buys_5m']} خرید / {t['sells_5m']} فروش، "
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

def get_gradual_gemini_note(t: dict):
    prompt = (
        f"ارز {t['symbol']} روی شبکه {t['chain']} در ۱ ساعت اخیر {t['change_1h']:+.1f}% رشد تدریجی داشته. "
        f"حجم ۲۴ ساعته KCEX برابر ${t['kcex_vol_24h']:,.0f}، "
        f"نسبت خریداران در ۱ ساعت اخیر {t['buy_ratio_1h']:.0f}% بوده، "
        f"نقدینگی ${t['liquidity']:,.0f} و مارکت‌کپ ${t['mcap']:,.0f}. "
        f"در حداکثر ۲ جملهٔ کوتاه و بی‌طرف فارسی، کیفیت این روند برای ادامهٔ رشد و ریسک اصلی آن را بگو."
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
                    "label": label, "inst_id": inst_id, "kcex_pair": kcex_pair,
                    "price": c, "change_5m": change_5m, "vol_5m": vol_5m,
                    "avg_vol": avg_vol, "spike": spike,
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
        "chat_id": chat_id, "text": text, "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode("utf-8")
    req = urllib.request.Request(url, data=payload, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        resp.read()


def main():
    parser = argparse.ArgumentParser(description="KCEX 5m/1h Pump/Dump Radar")
    parser.add_argument("--chains", nargs="+", default=list(DEFAULT_CHAINS))
    parser.add_argument("--top", type=int, default=10, help="Max spike alerts to send")
    parser.add_argument("--top-gradual", type=int, default=5, help="Max gradual alerts to send")
    parser.add_argument("--send-above", type=float, default=45.0)
    parser.add_argument("--telegram", action="store_true")
    args, _ = parser.parse_known_args()

    allowed_chains = {CHAIN_ALIASES.get(c.lower(), c.lower()) for c in args.chains}
    now_iso = datetime.now(timezone.utc).isoformat()
    print(f"[{now_iso}] شروع اسکن KCEX (جهش ۵دقیقه + روند ۱ساعته) + ارزهای بزرگ و طلا...")

    # 1) اسکن ارزهای بزرگ و طلا
    major_alerts = scan_major_assets()
    print(f"[INFO] تعداد سیگنال ارزهای بزرگ و طلا: {len(major_alerts)}")
    for m in major_alerts:
        header = "🐋🟢 <b>ورود پول هوشمند (LONG)</b>" if m["direction"] == "LONG" else "🐋🔴 <b>خروج پول هوشمند (SHORT)</b>"
        kcex_url = f"https://www.kcex.com/exchange/{m['kcex_pair']}"
        ai_note = get_major_gemini_note(m)
        msg = (f"{header}\n\n💎 <b>{m['label']}</b>\n"
               f"💵 قیمت: <b>${m['price']:,.4f}</b> (۵ دقیقه: <b>{m['change_5m']:+.2f}%</b>)\n"
               f"🔥 حجم ۵ دقیقه: <b>${m['vol_5m']:,.0f}</b> (جهش <b>{m['spike']:.1f}x</b> نسبت به میانگین ۳۰ دقیقه)\n"
               f"📊 میانگین ۳۰ دقیقه: <b>${m['avg_vol']:,.0f}</b>\n"
               f"🏦 <a href=\"{kcex_url}\">معامله در KCEX</a>")
        if ai_note: msg += f"\n\n🤖 <b>تحلیل کوتاه:</b>\n{ai_note}"
        if args.telegram:
            try:
                send_telegram(msg)
                print(f"[OK] ارسال شد (بزرگ): {m['label']} ({m['direction']} | {m['spike']:.1f}x)")
            except Exception as e: print(f"[ERR] خطا در ارسال تلگرام برای {m['label']}: {e}")
        else: print(f"[DRY-RUN MAJOR] {m['label']} | {m['direction']} | {m['spike']:.1f}x")

    # 2) اسکن آلت‌کوین‌های KCEX
    kcex_tokens = fetch_kcex_tokens()
    print(f"[INFO] تعداد کل ارزهای KCEX برای بررسی: {len(kcex_tokens)}")

    stats = {
        "low_kcex_vol_24h": 0, "no_dex_pair": 0, "wrong_chain_or_symbol": 0, "price_diff": 0,
        "low_vol_5m": 0, "low_spike": 0, "bad_change_5m": 0, "low_txns_or_ratio": 0,
        "low_liquidity": 0, "bad_mcap": 0, "low_score": 0, "skipped_short_in_uptrend": 0,
    }
    spike_candidates = []
    gradual_candidates = []

    for sym, info in kcex_tokens.items():
        kcex_vol_24h = float(info.get("vol_24h") or 0)
        if kcex_vol_24h < MIN_KCEX_VOL_24H:
            stats["low_kcex_vol_24h"] += 1
            continue

        kcex_price = info["price"]
        pairs = fetch_dex_pairs(sym)
        time.sleep(0.22)
        if not pairs:
            stats["no_dex_pair"] += 1
            continue

        best_pair = None; best_liq = -1.0; saw_chain_match = False; saw_price_match = False
        for p in pairs:
            chain = (p.get("chainId") or "").lower()
            if (p.get("baseToken", {}).get("symbol") or "").upper() != sym or chain not in allowed_chains:
                continue
            saw_chain_match = True
            try: dex_price = float(p.get("priceUsd") or 0)
            except (TypeError, ValueError): continue
            if dex_price <= 0 or abs(dex_price - kcex_price) / kcex_price > MAX_PRICE_DIFF:
                continue
            saw_price_match = True
            liq = float((p.get("liquidity") or {}).get("usd") or 0)
            if liq > best_liq:
                best_liq = liq; best_pair = p

        if not saw_chain_match: stats["wrong_chain_or_symbol"] += 1; continue
        if not saw_price_match or not best_pair: stats["price_diff"] += 1; continue

        # --- DATA EXTRACTION FOR THE WINNING PAIR ---
        liquidity = float((best_pair.get("liquidity") or {}).get("usd") or 0)
        mcap = float(best_pair.get("marketCap") or best_pair.get("fdv") or 0)

        # --- BRANCH 1: GRADUAL PUMP CHECK (H1) ---
        change_1h = float((best_pair.get("priceChange") or {}).get("h1") or 0)
        if liquidity >= MIN_LIQUIDITY and MIN_MCAP <= mcap <= MAX_MCAP and change_1h >= MIN_CHANGE_1H_GRADUAL:
            txns_1h = (best_pair.get("txns") or {}).get("h1") or {}
            buys_1h = int(txns_1h.get("buys") or 0)
            sells_1h = int(txns_1h.get("sells") or 0)
            total_txns_1h = buys_1h + sells_1h
            buy_ratio_1h = (buys_1h / total_txns_1h * 100.0) if total_txns_1h > 0 else 0.0
            if buy_ratio_1h >= MIN_BUY_RATIO_1H_GRADUAL:
                gradual_candidates.append({
                    "symbol": sym, "chain": (best_pair.get("chainId") or "").lower(),
                    "address": best_pair.get("baseToken", {}).get("address") or "",
                    "price": float(best_pair.get("priceUsd") or kcex_price),
                    "kcex_vol_24h": kcex_vol_24h, "change_1h": change_1h,
                    "buys_1h": buys_1h, "sells_1h": sells_1h, "buy_ratio_1h": buy_ratio_1h,
                    "liquidity": liquidity, "mcap": mcap, "url": best_pair.get("url") or "",
                })

        # --- BRANCH 2: SPIKE PUMP/DUMP CHECK (M5) ---
        vol_obj = best_pair.get("volume") or {}; vol_5m = float(vol_obj.get("m5") or 0)
        if vol_5m < MIN_VOL_5M: stats["low_vol_5m"] += 1; continue
        avg_5m = (float(vol_obj.get("h1") or 0) / 12.0) if float(vol_obj.get("h1") or 0) > 0 else 0.0
        spike = (vol_5m / avg_5m) if avg_5m > 0 else 0.0
        if spike < MIN_VOL_SPIKE: stats["low_spike"] += 1; continue

        change_5m = float((best_pair.get("priceChange") or {}).get("m5") or 0)
        direction = "LONG" if change_5m > 0 else "SHORT"
        
        min_change_req, min_ratio_req = MIN_CHANGE_5M, MIN_DOMINANT_RATIO
        if direction == "SHORT" and change_1h > UPTREND_THRESHOLD_H1:
            min_change_req = STRICT_MIN_CHANGE_5M_SHORT
            min_ratio_req = STRICT_MIN_SELL_RATIO_SHORT
            stats["skipped_short_in_uptrend"] += 1

        if abs(change_5m) < min_change_req or abs(change_5m) > MAX_CHANGE_5M:
            stats["bad_change_5m"] += 1; continue

        txns_5m = (best_pair.get("txns") or {}).get("m5") or {}
        buys_5m, sells_5m = int(txns_5m.get("buys") or 0), int(txns_5m.get("sells") or 0)
        total_txns = buys_5m + sells_5m
        buy_ratio = (buys_5m / total_txns * 100.0) if total_txns > 0 else 0.0
        dominant_ratio = buy_ratio if direction == "LONG" else 100.0 - buy_ratio
        if total_txns < MIN_TXNS_5M or dominant_ratio < min_ratio_req:
            stats["low_txns_or_ratio"] += 1; continue

        if liquidity < MIN_LIQUIDITY: stats["low_liquidity"] += 1; continue
        if not (MIN_MCAP <= mcap <= MAX_MCAP): stats["bad_mcap"] += 1; continue

        score = score_candidate(vol_5m, spike, abs(change_5m), dominant_ratio, liquidity)
        if score < args.send_above: stats["low_score"] += 1; continue

        spike_candidates.append({
            "symbol": sym, "direction": direction, "chain": (best_pair.get("chainId") or "").lower(),
            "address": best_pair.get("baseToken", {}).get("address") or "",
            "price": float(best_pair.get("priceUsd") or kcex_price),
            "kcex_vol_24h": kcex_vol_24h, "vol_5m": vol_5m, "spike": spike, "change_5m": change_5m,
            "buys_5m": buys_5m, "sells_5m": sells_5m, "buy_ratio": buy_ratio,
            "liquidity": liquidity, "mcap": mcap, "score": score, "url": best_pair.get("url") or "",
        })

    # --- SEND ALERTS ---
    # 1. Gradual Pump Alerts
    gradual_candidates.sort(key=lambda x: x["change_1h"], reverse=True)
    print(f"\n[INFO] تعداد نامزدهای رادار تدریجی (۱ساعته): {len(gradual_candidates)}")
    for t in gradual_candidates[:args.top_gradual]:
        kcex_url, sec_url, sec_name = f"https://www.kcex.com/exchange/{t['symbol']}_USDT", "", ""
        if t['chain'] == "solana": sec_url, sec_name = f"https://rugcheck.xyz/tokens/{t['address']}", "RugCheck"
        else: sec_url, sec_name = f"https://tokensniffer.com/token/{t['chain']}/{t['address']}", "TokenSniffer"
        ai_note = get_gradual_gemini_note(t)
        msg = (f"📈🟢 <b>رادار پامپ تدریجی (LONG)</b>\n\n"
               f"🪙 <b>{t['symbol']}</b> ({t['chain'].upper()})\n"
               f"💵 قیمت: <b>${t['price']:.6g}</b> (۱ ساعت: <b>{t['change_1h']:+.1f}%</b>)\n"
               f"📈 حجم ۲۴ساعته KCEX: <b>${t['kcex_vol_24h']:,.0f}</b>\n"
               f"🟢 خریداران ۱ ساعت اخیر: <b>{t['buy_ratio_1h']:.0f}%</b> ({t['buys_1h']}/{t['sells_1h']})\n"
               f"💧 نقدینگی: <b>${t['liquidity']:,.0f}</b>\n"
               f"📊 مارکت‌کپ: <b>${t['mcap']:,.0f}</b>\n"
               f"🏦 <a href=\"{kcex_url}\">معامله در KCEX</a> | 🔗 <a href=\"{t['url']}\">DexScreener</a> | 🛡️ <a href=\"{sec_url}\">{sec_name}</a>")
        if ai_note: msg += f"\n\n🤖 <b>تحلیل کوتاه:</b>\n{ai_note}"
        if args.telegram: send_telegram(msg); print(f"[OK] ارسال شد (تدریجی): {t['symbol']}")
        else: print(f"[DRY-RUN GRADUAL] {t['symbol']} | +{t['change_1h']:.1f}% in 1h")

    # 2. Spike Pump/Dump Alerts
    spike_candidates.sort(key=lambda x: x["score"], reverse=True)
    print(f"\n[INFO] تعداد نامزدهای رادار جهش (۵دقیقه): {len(spike_candidates)}")
    print("[STATS] آمار رد شدن ارزها:", json.dumps(stats, ensure_ascii=False, indent=2))
    for t in spike_candidates[:args.top]:
        kcex_url, sec_url, sec_name = f"https://www.kcex.com/exchange/{t['symbol']}_USDT", "", ""
        if t['chain'] == "solana": sec_url, sec_name = f"https://rugcheck.xyz/tokens/{t['address']}", "RugCheck"
        else: sec_url, sec_name = f"https://tokensniffer.com/token/{t['chain']}/{t['address']}", "TokenSniffer"
        is_long = t["direction"] == "LONG"
        header = "🚨🟢 <b>رادار پامپ / ورود پول (LONG)</b>" if is_long else "🚨🔴 <b>رادار دامپ / خروج پول (SHORT)</b>"
        ratio_text = f"{t['buy_ratio']:.0f}% خرید" if is_long else f"{100-t['buy_ratio']:.0f}% فروش"
        ai_note = get_gemini_note(t)
        msg = (f"{header}\n\n"
               f"🪙 <b>{t['symbol']}</b> ({t['chain'].upper()}) | امتیاز: <b>{t['score']}/100</b>\n"
               f"💵 قیمت: <b>${t['price']:.6g}</b> (۵ دقیقه: <b>{t['change_5m']:+.1f}%</b>)\n"
               f"🔥 حجم ۵ دقیقه: <b>${t['vol_5m']:,.0f}</b> (جهش <b>{t['spike']:.1f}x</b>)\n"
               f"📈 حجم ۲۴ساعته KCEX: <b>${t['kcex_vol_24h']:,.0f}</b>\n"
               f"🟢/🔴 خرید و فروش ۵ دقیقه: <b>{t['buys_5m']} / {t['sells_5m']}</b> ({ratio_text})\n"
               f"💧 نقدینگی: <b>${t['liquidity']:,.0f}</b> | 📊 مارکت‌کپ: <b>${t['mcap']:,.0f}</b>\n"
               f"🏦 <a href=\"{kcex_url}\">معامله در KCEX</a> | 🔗 <a href=\"{t['url']}\">DexScreener</a> | 🛡️ <a href=\"{sec_url}\">{sec_name}</a>")
        if ai_note: msg += f"\n\n🤖 <b>تحلیل کوتاه:</b>\n{ai_note}"
        if args.telegram: send_telegram(msg); print(f"[OK] ارسال شد (جهش): {t['symbol']} ({t['direction']} | {t['score']})")
        else: print(f"[DRY-RUN SPIKE] {t['symbol']} | {t['direction']} | score={t['score']}")


if __name__ == "__main__":
    main()
