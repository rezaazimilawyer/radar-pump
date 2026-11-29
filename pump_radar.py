#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pump_radar.py — رادار پامپ سولانا (حجم ۵ دقیقه‌ای DexScreener + تلگرام + تحلیل اختیاری Gemini)
"""

import os
import sys
import json
import urllib.request
import urllib.error
from datetime import datetime, timezone

# ================== تنظیمات فیلتر (قابل تغییر) ==================
CHAIN_ID = "solana"

MIN_VOL_5M = 10000          # حداقل حجم معاملات در ۵ دقیقه (دلار)
MIN_PRICE_CHANGE_5M = 5.0  # حداقل درصد رشد قیمت در ۵ دقیقه
MIN_BUY_RATIO_5M = 0.60    # حداقل نسبت خرید به کل معاملات ۵ دقیقه (۶۰٪)
MIN_BUYS_5M = 15           # حداقل تعداد تراکنش خرید در ۵ دقیقه
MIN_LIQUIDITY = 10000      # حداقل نقدینگی (دلار)
MIN_MCAP = 20000           # حداقل مارکت‌کپ (دلار)
MAX_MCAP = 5000000         # حداکثر مارکت‌کپ (دلار)
MAX_ALERTS_PER_RUN = 5     # حداکثر تعداد پیام در هر اجرا
# ================================================================

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
CHAT_ID = os.environ.get("CHAT_ID", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()


def http_get_json(url, timeout=15):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (PumpRadar/1.0)"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_candidate_tokens():
    """دریافت توکن‌های فعال و بوست‌شدهٔ سولانا از DexScreener"""
    addresses = []
    seen = set()
    endpoints = [
        "https://api.dexscreener.com/token-boosts/latest/v1",
        "https://api.dexscreener.com/token-boosts/top/v1",
        "https://api.dexscreener.com/token-profiles/latest/v1",
    ]
    for url in endpoints:
        try:
            data = http_get_json(url)
            if isinstance(data, list):
                for item in data:
                    if item.get("chainId") == CHAIN_ID:
                        addr = item.get("tokenAddress")
                        if addr and addr not in seen:
                            seen.add(addr)
                            addresses.append(addr)
        except Exception as e:
            print(f"[WARN] خطا در دریافت {url}: {e}")
    return addresses[:60]


def fetch_pairs_for_tokens(addresses):
    """دریافت اطلاعات کامل جفت‌ارزها در دسته‌های ۳۰تایی"""
    pairs = []
    for i in range(0, len(addresses), 30):
        chunk = ",".join(addresses[i:i + 30])
        url = f"https://api.dexscreener.com/tokens/v1/{CHAIN_ID}/{chunk}"
        try:
            data = http_get_json(url)
            if isinstance(data, list):
                pairs.extend(data)
        except Exception as e:
            print(f"[WARN] خطا در دریافت جزئیات توکن‌ها: {e}")
    return pairs


def filter_pumps(pairs):
    """فیلتر کردن ارزهایی که در ۵ دقیقهٔ اخیر حجم و خرید بالا داشته‌اند"""
    best_by_token = {}

    for p in pairs:
        if p.get("chainId") != CHAIN_ID:
            continue

        vol_5m = float((p.get("volume") or {}).get("m5") or 0)
        change_5m = float((p.get("priceChange") or {}).get("m5") or 0)
        txns_5m = (p.get("txns") or {}).get("m5") or {}
        buys_5m = int(txns_5m.get("buys") or 0)
        sells_5m = int(txns_5m.get("sells") or 0)
        total_txns_5m = buys_5m + sells_5m
        buy_ratio = (buys_5m / total_txns_5m) if total_txns_5m > 0 else 0

        liquidity = float((p.get("liquidity") or {}).get("usd") or 0)
        mcap = float(p.get("marketCap") or p.get("fdv") or 0)

        if vol_5m < MIN_VOL_5M:
            continue
        if change_5m < MIN_PRICE_CHANGE_5M:
            continue
        if buys_5m < MIN_BUYS_5M or buy_ratio < MIN_BUY_RATIO_5M:
            continue
        if liquidity < MIN_LIQUIDITY:
            continue
        if mcap < MIN_MCAP or mcap > MAX_MCAP:
            continue

        token_addr = (p.get("baseToken") or {}).get("address", "")
        if not token_addr:
            continue

        # اگر چند استخر دارد، استخر با حجم ۵ دقیقه‌ای بیشتر را نگه دار
        if token_addr not in best_by_token or vol_5m > best_by_token[token_addr]["vol_5m"]:
            best_by_token[token_addr] = {
                "name": (p.get("baseToken") or {}).get("name", "Unknown"),
                "symbol": (p.get("baseToken") or {}).get("symbol", "???"),
                "address": token_addr,
                "price": p.get("priceUsd", "0"),
                "vol_5m": vol_5m,
                "change_5m": change_5m,
                "buys_5m": buys_5m,
                "sells_5m": sells_5m,
                "buy_ratio": buy_ratio * 100,
                "liquidity": liquidity,
                "mcap": mcap,
                "url": p.get("url", f"https://dexscreener.com/{CHAIN_ID}/{token_addr}"),
            }

    results = sorted(best_by_token.values(), key=lambda x: x["vol_5m"], reverse=True)
    return results[:MAX_ALERTS_PER_RUN]


def get_gemini_note(token):
    """تحلیل کوتاه فارسی با Gemini (اختیاری)"""
    if not GEMINI_API_KEY:
        return ""
    prompt = (
        f"یک تحلیل بسیار کوتاه ۲ خطی فارسی درباره ریسک و مومنتوم این توکن سولانا بنویس:\n"
        f"نماد: {token['symbol']} | حجم ۵ دقیقه: ${token['vol_5m']:,.0f} | "
        f"تغییر ۵ دقیقه: {token['change_5m']:+.1f}% | خرید/فروش ۵دقیقه: {token['buys_5m']}/{token['sells_5m']} | "
        f"نقدینگی: ${token['liquidity']:,.0f} | مارکت‌کپ: ${token['mcap']:,.0f}"
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={GEMINI_API_KEY}"
    payload = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data["candidates"][0]["content"]["parts"][0]["text"].strip()
    except Exception as e:
        print(f"[WARN] خطا در Gemini: {e}")
        return ""


def send_telegram(text):
    if not TELEGRAM_TOKEN or not CHAT_ID:
        print("[INFO] TELEGRAM_TOKEN یا CHAT_ID تنظیم نشده است. خروجی فقط در لاگ چاپ می‌شود:\n")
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
    print(f"[{datetime.now(timezone.utc).isoformat()}] شروع اسکن ۵ دقیقه‌ای سولانا...")
    addresses = fetch_candidate_tokens()
    if not addresses:
        print("هیچ توکن کاندیدایی پیدا نشد.")
        return

    pairs = fetch_pairs_for_tokens(addresses)
    pumps = filter_pumps(pairs)
    print(f"تعداد ارزهای واجد شرایط: {len(pumps)}")

    for t in pumps:
        ai_note = get_gemini_note(t)
        msg = (
            f"🚀 <b>هشدار ورود حجم ۵ دقیقه‌ای (سولانا)</b>\n\n"
            f"🪙 <b>{t['name']} ({t['symbol']})</b>\n"
            f"💵 قیمت: <code>${t['price']}</code>\n"
            f"📈 رشد ۵ دقیقه: <b>{t['change_5m']:+.1f}%</b>\n"
            f"🔥 حجم ۵ دقیقه: <b>${t['vol_5m']:,.0f}</b>\n"
            f"🟢/🔴 خرید و فروش ۵ دقیقه: <b>{t['buys_5m']} / {t['sells_5m']}</b> ({t['buy_ratio']:.0f}% خرید)\n"
            f"💧 نقدینگی: <b>${t['liquidity']:,.0f}</b>\n"
            f"📊 مارکت‌کپ: <b>${t['mcap']:,.0f}</b>\n"
            f"📋 آدرس:\n<code>{t['address']}</code>\n"
            f"🔗 <a href=\"{t['url']}\">مشاهده در DexScreener</a>"
        )
        if ai_note:
            msg += f"\n\n🤖 <b>تحلیل کوتاه:</b>\n{ai_note}"

        try:
            send_telegram(msg)
            print(f"[OK] ارسال شد: {t['symbol']}")
        except Exception as e:
            print(f"[ERR] خطا در ارسال تلگرام برای {t['symbol']}: {e}")


if __name__ == "__main__":
    main()
