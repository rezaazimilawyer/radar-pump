#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pump_radar.py — رادار پیشرفته پامپ (Solana + Base + BSC)
ویژگی‌ها: تشخیص جهش حجم ۵ دقیقه‌ای، فیلتر ایمنی نقدینگی و سن توکن، امتیازدهی (Pump Score)، لینک RugCheck/TokenSniffer و تحلیل اختیاری Gemini
"""

import os
import json
import time
import urllib.request
from datetime import datetime, timezone

# ================== تنظیمات فیلتر (قابل تغییر) ==================
CHAINS = ["solana", "base", "bsc"]  # شبکه‌های تحت نظر

MIN_VOL_5M = 5000           # حداقل حجم معاملات در ۵ دقیقه (دلار)
MIN_VOL_SPIKE = 2.5         # حجم ۵ دقیقه حداقل چند برابر میانگین ۵ دقیقه‌ای ۱ ساعت اخیر باشد
MIN_PRICE_CHANGE_5M = 5.0   # حداقل درصد رشد قیمت در ۵ دقیقه
MIN_BUY_RATIO_5M = 0.60     # حداقل نسبت خرید به کل معاملات ۵ دقیقه (۶۰٪)
MIN_BUYS_5M = 15            # حداقل تعداد تراکنش خرید در ۵ دقیقه

MIN_LIQUIDITY = 10000       # حداقل نقدینگی (دلار)
MIN_LIQ_TO_MCAP = 0.10      # نقدینگی حداقل ۱۰٪ مارکت‌کپ باشد
MIN_MCAP = 20000            # حداقل مارکت‌کپ (دلار)
MAX_MCAP = 5000000          # حداکثر مارکت‌کپ (دلار)
MIN_PAIR_AGE_MIN = 15       # حداقل سن جفت‌ارز به دقیقه (برای حذف تله‌های ثانیه‌ای)

MIN_SCORE = 6.0             # حداقل امتیاز از ۱۰ برای ارسال هشدار
MAX_ALERTS_PER_RUN = 5      # حداکثر تعداد پیام در هر اجرا
# ================================================================

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
CHAT_ID = os.environ.get("CHAT_ID", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()


def http_get_json(url, timeout=15):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (PumpRadar/2.0)"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_candidate_tokens():
    """دریافت توکن‌های بوست‌شده و جدید برای همهٔ شبکه‌های انتخابی"""
    by_chain = {c: [] for c in CHAINS}
    seen = {c: set() for c in CHAINS}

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
                    chain = item.get("chainId")
                    addr = item.get("tokenAddress")
                    if chain in by_chain and addr and addr not in seen[chain]:
                        seen[chain].add(addr)
                        by_chain[chain].append(addr)
        except Exception as e:
            print(f"[WARN] خطا در دریافت {url}: {e}")

    return {c: addrs[:60] for c, addrs in by_chain.items()}


def fetch_pairs_for_chain(chain, addresses):
    """دریافت اطلاعات کامل جفت‌ارزهای یک شبکه در دسته‌های ۳۰تایی"""
    pairs = []
    for i in range(0, len(addresses), 30):
        chunk = ",".join(addresses[i:i + 30])
        url = f"https://api.dexscreener.com/tokens/v1/{chain}/{chunk}"
        try:
            data = http_get_json(url)
            if isinstance(data, list):
                pairs.extend(data)
        except Exception as e:
            print(f"[WARN] خطا در دریافت جزئیات {chain}: {e}")
    return pairs


def calc_pump_score(vol_5m, spike_ratio, buy_ratio, change_5m, liq_ratio):
    """محاسبه امتیاز قدرت پامپ از ۱ تا ۱۰"""
    score = 0.0
    # جهش حجم (تا ۳ امتیاز)
    score += min(3.0, (spike_ratio / 5.0) * 3.0)
    # حجم دلاری ۵ دقیقه (تا ۲.۵ امتیاز)
    score += min(2.5, (vol_5m / 25000.0) * 2.5)
    # نسبت خرید به فروش (تا ۲ امتیاز)
    score += min(2.0, max(0.0, (buy_ratio - 0.5) / 0.35) * 2.0)
    # رشد قیمت ۵ دقیقه (تا ۱.۵ امتیاز)
    score += min(1.5, (change_5m / 20.0) * 1.5)
    # سلامت نقدینگی (تا ۱ امتیاز)
    score += min(1.0, (liq_ratio / 0.25) * 1.0)
    return round(min(10.0, score), 1)


def score_badge(score):
    if score >= 8.5:
        return "⚡ خیلی قوی"
    if score >= 7.0:
        return "🔥 قوی"
    return "✅ خوب"


def security_link(chain, address):
    if chain == "solana":
        return f"https://rugcheck.xyz/tokens/{address}", "RugCheck"
    return f"https://tokensniffer.com/token/{chain}/{address}", "TokenSniffer"


def filter_and_score(pairs):
    """فیلتر کردن و امتیازدهی به ارزهای واجد شرایط"""
    now_ms = int(time.time() * 1000)
    best_by_token = {}

    for p in pairs:
        chain = p.get("chainId", "")
        if chain not in CHAINS:
            continue

        vol = p.get("volume") or {}
        vol_5m = float(vol.get("m5") or 0)
        vol_1h = float(vol.get("h1") or 0)
        avg_5m_from_1h = vol_1h / 12.0 if vol_1h > 0 else 0
        spike_ratio = (vol_5m / avg_5m_from_1h) if avg_5m_from_1h > 0 else 5.0

        change_5m = float((p.get("priceChange") or {}).get("m5") or 0)
        txns_5m = (p.get("txns") or {}).get("m5") or {}
        buys_5m = int(txns_5m.get("buys") or 0)
        sells_5m = int(txns_5m.get("sells") or 0)
        total_txns_5m = buys_5m + sells_5m
        buy_ratio = (buys_5m / total_txns_5m) if total_txns_5m > 0 else 0

        liquidity = float((p.get("liquidity") or {}).get("usd") or 0)
        mcap = float(p.get("marketCap") or p.get("fdv") or 0)
        liq_ratio = (liquidity / mcap) if mcap > 0 else 0

        created_at = p.get("pairCreatedAt")
        age_min = ((now_ms - int(created_at)) / 60000.0) if created_at else 9999

        # اعمال فیلترها
        if vol_5m < MIN_VOL_5M:
            continue
        if spike_ratio < MIN_VOL_SPIKE:
            continue
        if change_5m < MIN_PRICE_CHANGE_5M:
            continue
        if buys_5m < MIN_BUYS_5M or buy_ratio < MIN_BUY_RATIO_5M:
            continue
        if liquidity < MIN_LIQUIDITY or liq_ratio < MIN_LIQ_TO_MCAP:
            continue
        if mcap < MIN_MCAP or mcap > MAX_MCAP:
            continue
        if age_min < MIN_PAIR_AGE_MIN:
            continue

        score = calc_pump_score(vol_5m, spike_ratio, buy_ratio, change_5m, liq_ratio)
        if score < MIN_SCORE:
            continue

        token_addr = (p.get("baseToken") or {}).get("address", "")
        if not token_addr:
            continue

        key = f"{chain}:{token_addr}"
        if key not in best_by_token or score > best_by_token[key]["score"]:
            best_by_token[key] = {
                "chain": chain,
                "name": (p.get("baseToken") or {}).get("name", "Unknown"),
                "symbol": (p.get("baseToken") or {}).get("symbol", "???"),
                "address": token_addr,
                "price": p.get("priceUsd", "0"),
                "vol_5m": vol_5m,
                "spike_ratio": spike_ratio,
                "change_5m": change_5m,
                "buys_5m": buys_5m,
                "sells_5m": sells_5m,
                "buy_ratio": buy_ratio * 100,
                "liquidity": liquidity,
                "liq_pct": liq_ratio * 100,
                "mcap": mcap,
                "age_min": int(age_min),
                "score": score,
                "url": p.get("url", f"https://dexscreener.com/{chain}/{token_addr}"),
            }

    results = sorted(
        best_by_token.values(),
        key=lambda x: (x["score"], x["vol_5m"]),
        reverse=True,
    )
    return results[:MAX_ALERTS_PER_RUN]


def get_gemini_note(token):
    """تحلیل کوتاه فارسی با Gemini (اختیاری)"""
    if not GEMINI_API_KEY:
        return ""
    prompt = (
        f"یک تحلیل بسیار کوتاه ۲ خطی فارسی درباره ریسک و مومنتوم این توکن ({token['chain']}) بنویس:\n"
        f"نماد: {token['symbol']} | امتیاز: {token['score']}/10 | حجم ۵ دقیقه: ${token['vol_5m']:,.0f} "
        f"(جهش {token['spike_ratio']:.1f}x) | تغییر ۵ دقیقه: {token['change_5m']:+.1f}% | "
        f"خرید/فروش: {token['buys_5m']}/{token['sells_5m']} | نقدینگی: ${token['liquidity']:,.0f} | مارکت‌کپ: ${token['mcap']:,.0f}"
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
    print(f"[{datetime.now(timezone.utc).isoformat()}] شروع اسکن ۵ دقیقه‌ای ({', '.join(CHAINS)})...")
    candidates = fetch_candidate_tokens()
    all_pairs = []
    for chain, addrs in candidates.items():
        if addrs:
            all_pairs.extend(fetch_pairs_for_chain(chain, addrs))

    pumps = filter_and_score(all_pairs)
    print(f"تعداد ارزهای واجد شرایط: {len(pumps)}")

    for t in pumps:
        ai_note = get_gemini_note(t)
        sec_url, sec_name = security_link(t["chain"], t["address"])
        badge = score_badge(t["score"])

        msg = (
            f"🚀 <b>هشدار جهش حجم ۵ دقیقه‌ای ({t['chain'].upper()})</b>\n"
            f"⭐ امتیاز: <b>{t['score']}/10</b> ({badge})\n\n"
            f"🪙 <b>{t['name']} ({t['symbol']})</b>\n"
            f"💵 قیمت: <code>${t['price']}</code>\n"
            f"📈 رشد ۵ دقیقه: <b>{t['change_5m']:+.1f}%</b>\n"
            f"🔥 حجم ۵ دقیقه: <b>${t['vol_5m']:,.0f}</b> (جهش <b>{t['spike_ratio']:.1f}x</b>)\n"
            f"🟢/🔴 خرید و فروش ۵ دقیقه: <b>{t['buys_5m']} / {t['sells_5m']}</b> ({t['buy_ratio']:.0f}% خرید)\n"
            f"💧 نقدینگی: <b>${t['liquidity']:,.0f}</b> ({t['liq_pct']:.0f}% مارکت‌کپ)\n"
            f"📊 مارکت‌کپ: <b>${t['mcap']:,.0f}</b>\n"
            f"📋 آدرس:\n<code>{t['address']}</code>\n"
            f"🔗 <a href=\"{t['url']}\">DexScreener</a> | 🛡️ <a href=\"{sec_url}\">{sec_name}</a>"
        )
        if ai_note:
            msg += f"\n\n🤖 <b>تحلیل کوتاه:</b>\n{ai_note}"

        try:
            send_telegram(msg)
            print(f"[OK] ارسال شد: {t['symbol']} ({t['chain']}) - امتیاز {t['score']}")
        except Exception as e:
            print(f"[ERR] خطا در ارسال تلگرام برای {t['symbol']}: {e}")


if __name__ == "__main__":
    main()
