#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pump_radar.py — رادار جهش حجم ۵ دقیقه‌ای اختصاصی تمام ارزهای صرافی KCEX (نسخه متعادل)
"""

import os
import json
import time
import urllib.request
import urllib.error
import urllib.parse
from datetime import datetime, timezone

# ================== تنظیمات فیلتر (متعادل) ==================
CHAINS = {"solana", "base", "bsc", "ethereum", "arbitrum", "avalanche", "optimism", "polygon"}
IGNORE_SYMBOLS = {"USDT", "USDC", "DAI", "FDUSD", "TUSD", "USDE", "BUSD", "BTC", "ETH"}

MAX_COINGECKO_PAGES = 15    # بررسی همهٔ صفحات KCEX (هر صفحه تا ۱۰۰ ارز)
MAX_PRICE_DIFF = 0.25       # حداکثر ۲۵٪ اختلاف قیمت بین DEX و KCEX (برای حذف توکن‌های هم‌اسم/فیک)
MIN_VOL_5M = 3000           # حداقل حجم معاملات ۵ دقیقه (۳ هزار دلار)
MIN_VOL_SPIKE = 1.6         # حجم ۵ دقیقه حداقل ۱.۶ برابر میانگین ۵ دقیقه‌ای ۱ ساعت اخیر
MIN_PRICE_CHANGE_5M = 1.0   # حداقل ۱٪ رشد قیمت در ۵ دقیقه
MIN_BUY_RATIO_5M = 0.58     # حداقل ۵۸٪ معاملات ۵ دقیقه خرید باشد
MIN_BUYS_5M = 7             # حداقل ۷ خرید در ۵ دقیقه
MIN_TXNS_5M = 10            # حداقل ۱۰ تراکنش کل در ۵ دقیقه
MIN_LIQUIDITY = 30000       # حداقل ۳۰ هزار دلار نقدینگی (حذف تله‌های نقدینگی)

MIN_SCORE = 5.0             # حداقل امتیاز از ۱۰
MAX_ALERTS_PER_RUN = 5      # حداکثر تعداد پیام در هر اجرا
# ================================================================

TELEGRAM_TOKEN = (
    os.environ.get("TG_TOKEN") or os.environ.get("TELEGRAM_TOKEN") or ""
).strip()
CHAT_ID = (
    os.environ.get("TG_CHAT") or os.environ.get("CHAT_ID") or ""
).strip()
GEMINI_API_KEY = (
    os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or ""
).strip()

_WORKING_GEMINI_MODEL = None
_GEMINI_CANDIDATES = None


def http_get_json(url, timeout=15):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (PumpRadar/4.5)"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_all_kcex_symbols():
    """دریافت تمام ارزهای USDT صرافی KCEX همراه با قیمت واقعی آن‌ها"""
    coins = {}
    for page in range(1, MAX_COINGECKO_PAGES + 1):
        url = f"https://api.coingecko.com/api/v3/exchanges/kcex/tickers?page={page}"
        try:
            data = http_get_json(url)
            tickers = data.get("tickers") or []
            if not tickers:
                break
            for t in tickers:
                base = (t.get("base") or "").strip().upper()
                target = (t.get("target") or "").strip().upper()
                if target != "USDT" or not base or base in IGNORE_SYMBOLS or base in coins:
                    continue
                price = float(t.get("last") or 0)
                coins[base] = price
            time.sleep(2.5)
        except Exception as e:
            print(f"[WARN] توقف در صفحه {page} از KCEX: {e}")
            break
    return coins


def fetch_best_dex_pair(symbol, kcex_price):
    """پیدا کردن پرحجم‌ترین استخر DEX که قیمتش با KCEX همخوانی داشته باشد"""
    q = urllib.parse.quote(symbol)
    url = f"https://api.dexscreener.com/latest/dex/search?q={q}"
    try:
        data = http_get_json(url, timeout=10)
        pairs = data.get("pairs") or []
        best = None
        best_vol = -1.0
        for p in pairs:
            chain = (p.get("chainId") or "").lower()
            base_sym = ((p.get("baseToken") or {}).get("symbol") or "").strip().upper()
            if chain not in CHAINS or base_sym != symbol:
                continue
            dex_price = float(p.get("priceUsd") or 0)
            if kcex_price > 0:
                if dex_price <= 0 or abs(dex_price - kcex_price) / kcex_price > MAX_PRICE_DIFF:
                    continue
            liq = float((p.get("liquidity") or {}).get("usd") or 0)
            vol_5m = float((p.get("volume") or {}).get("m5") or 0)
            if liq >= MIN_LIQUIDITY and vol_5m > best_vol:
                best_vol = vol_5m
                best = p
        return best
    except Exception:
        return None


def calc_pump_score(vol_5m, spike_ratio, buy_ratio, change_5m):
    score = 0.0
    score += min(3.5, (spike_ratio / 4.0) * 3.5)
    score += min(2.5, (vol_5m / 25000.0) * 2.5)
    score += min(2.0, max(0.0, (buy_ratio - 0.5) / 0.35) * 2.0)
    score += min(2.0, (change_5m / 10.0) * 2.0)
    return round(min(10.0, score), 1)


def score_badge(score):
    if score >= 8.0:
        return "⚡ خیلی قوی"
    if score >= 7.0:
        return "🔥 قوی"
    if score >= 6.0:
        return "✅ خوب"
    return "⚠️ متوسط"


def security_link(chain, address):
    if chain == "solana":
        return f"https://rugcheck.xyz/tokens/{address}", "RugCheck"
    return f"https://tokensniffer.com/token/{chain}/{address}", "TokenSniffer"


def evaluate_pair(p, symbol):
    vol = p.get("volume") or {}
    vol_5m = float(vol.get("m5") or 0)
    vol_1h = float(vol.get("h1") or 0)
    avg_5m = vol_1h / 12.0 if vol_1h > 0 else 0
    spike_ratio = (vol_5m / avg_5m) if avg_5m > 0 else 0

    change_5m = float((p.get("priceChange") or {}).get("m5") or 0)
    txns_5m = (p.get("txns") or {}).get("m5") or {}
    buys_5m = int(txns_5m.get("buys") or 0)
    sells_5m = int(txns_5m.get("sells") or 0)
    total_txns = buys_5m + sells_5m
    buy_ratio = (buys_5m / total_txns) if total_txns > 0 else 0

    liquidity = float((p.get("liquidity") or {}).get("usd") or 0)
    mcap = float(p.get("marketCap") or p.get("fdv") or 0)

    if liquidity < MIN_LIQUIDITY:
        return None
    if vol_5m < MIN_VOL_5M or spike_ratio < MIN_VOL_SPIKE:
        return None
    if change_5m < MIN_PRICE_CHANGE_5M:
        return None
    if total_txns < MIN_TXNS_5M or buys_5m < MIN_BUYS_5M or buy_ratio < MIN_BUY_RATIO_5M:
        return None

    score = calc_pump_score(vol_5m, spike_ratio, buy_ratio, change_5m)
    if score < MIN_SCORE:
        return None

    addr = (p.get("baseToken") or {}).get("address", "")
    chain = (p.get("chainId") or "").lower()
    return {
        "chain": chain,
        "name": (p.get("baseToken") or {}).get("name", symbol),
        "symbol": symbol,
        "address": addr,
        "price": p.get("priceUsd", "0"),
        "vol_5m": vol_5m,
        "spike_ratio": spike_ratio,
        "change_5m": change_5m,
        "buys_5m": buys_5m,
        "sells_5m": sells_5m,
        "buy_ratio": buy_ratio * 100,
        "liquidity": liquidity,
        "mcap": mcap,
        "score": score,
        "url": p.get("url", f"https://dexscreener.com/{chain}/{addr}"),
    }


def get_gemini_candidates():
    """دریافت لیست مدل‌های فعال Gemini از API (با اولویت مدل‌های جدیدتر Flash)"""
    global _GEMINI_CANDIDATES
    if _GEMINI_CANDIDATES is not None:
        return _GEMINI_CANDIDATES
    candidates = []
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={GEMINI_API_KEY}"
        data = http_get_json(url, timeout=15)
        for m in data.get("models") or []:
            name = (m.get("name") or "").replace("models/", "")
            methods = m.get("supportedGenerationMethods") or []
            if "generateContent" not in methods:
                continue
            low = name.lower()
            if "gemini" in low and "flash" in low and "tts" not in low and "image" not in low:
                candidates.append(name)
        candidates.reverse()
    except Exception as e:
        print(f"[WARN] خطا در لیست مدل‌های Gemini: {e}")
    for fallback in ("gemini-flash-latest", "gemini-2.5-flash-lite"):
        if fallback not in candidates:
            candidates.append(fallback)
    _GEMINI_CANDIDATES = candidates
    return candidates


def get_gemini_note(token):
    global _WORKING_GEMINI_MODEL
    if not GEMINI_API_KEY:
        return ""
    prompt = (
        f"یک تحلیل بسیار کوتاه ۲ خطی فارسی درباره مومنتوم و ریسک این ارز صرافی KCEX بنویس:\n"
        f"نماد: {token['symbol']} | امتیاز: {token['score']}/10 | حجم ۵ دقیقه: ${token['vol_5m']:,.0f} "
        f"(جهش {token['spike_ratio']:.1f}x) | تغییر ۵ دقیقه: {token['change_5m']:+.1f}% | "
        f"خرید/فروش: {token['buys_5m']}/{token['sells_5m']} | نقدینگی: ${token['liquidity']:,.0f}"
    )
    payload = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
    models_to_try = [_WORKING_GEMINI_MODEL] if _WORKING_GEMINI_MODEL else get_gemini_candidates()
    for model in models_to_try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                _WORKING_GEMINI_MODEL = model
                return data["candidates"][0]["content"]["parts"][0]["text"].strip()
        except Exception as e:
            print(f"[WARN] Gemini ({model}): {e}")
    return ""


def send_telegram(text):
    if not TELEGRAM_TOKEN or not CHAT_ID:
        print("[WARN] TG_TOKEN یا TG_CHAT پیدا نشد!")
        print(text)
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = json.dumps({
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        resp.read()


def main():
    print(f"[{datetime.now(timezone.utc).isoformat()}] شروع اسکن ۵ دقیقه‌ای تمام ارزهای KCEX...")
    coins = fetch_all_kcex_symbols()
    print(f"[INFO] تعداد کل ارزهای KCEX برای بررسی: {len(coins)}")

    pumps = []
    for sym, kcex_price in coins.items():
        pair = fetch_best_dex_pair(sym, kcex_price)
        if not pair:
            continue
        item = evaluate_pair(pair, sym)
        if item:
            pumps.append(item)
        time.sleep(0.22)

    pumps.sort(key=lambda x: (x["score"], x["vol_5m"]), reverse=True)
    pumps = pumps[:MAX_ALERTS_PER_RUN]
    print(f"[INFO] تعداد ارزهای واجد شرایط در KCEX: {len(pumps)}")

    for t in pumps:
        ai_note = get_gemini_note(t)
        sec_url, sec_name = security_link(t["chain"], t["address"])
        kcex_url = f"https://www.kcex.com/exchange/{t['symbol']}_USDT"
        badge = score_badge(t["score"])

        msg = (
            f"🚀 <b>هشدار جهش حجم ۵ دقیقه‌ای (KCEX)</b>\n"
            f"⭐ امتیاز: <b>{t['score']}/10</b> ({badge})\n\n"
            f"🪙 <b>{t['name']} ({t['symbol']})</b> | شبکه: {t['chain'].upper()}\n"
            f"💵 قیمت: <code>${t['price']}</code>\n"
            f"📈 رشد ۵ دقیقه: <b>{t['change_5m']:+.1f}%</b>\n"
            f"🔥 حجم ۵ دقیقه: <b>${t['vol_5m']:,.0f}</b> (جهش <b>{t['spike_ratio']:.1f}x</b>)\n"
            f"🟢/🔴 خرید و فروش ۵ دقیقه: <b>{t['buys_5m']} / {t['sells_5m']}</b> ({t['buy_ratio']:.0f}% خرید)\n"
            f"💧 نقدینگی: <b>${t['liquidity']:,.0f}</b>\n"
            f"📊 مارکت‌کپ: <b>${t['mcap']:,.0f}</b>\n"
            f"🏦 <a href=\"{kcex_url}\">معامله در KCEX</a> | 🔗 <a href=\"{t['url']}\">DexScreener</a> | 🛡️ <a href=\"{sec_url}\">{sec_name}</a>"
        )
        if ai_note:
            msg += f"\n\n🤖 <b>تحلیل کوتاه:</b>\n{ai_note}"

        try:
            send_telegram(msg)
            print(f"[OK] ارسال شد به تلگرام: {t['symbol']} (امتیاز {t['score']})")
        except Exception as e:
            print(f"[ERR] خطا در ارسال تلگرام برای {t['symbol']}: {e}")


if __name__ == "__main__":
    main()
