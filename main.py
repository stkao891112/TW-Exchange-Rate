import os
import re
import json
import time
import logging
import datetime
import threading
import requests
from flask import Flask, jsonify, request
from flask_cors import CORS
from concurrent.futures import ThreadPoolExecutor

logger = logging.getLogger(__name__)

app = Flask(__name__)
CORS(app)

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


# ── 各交易所提領（轉出）鏈上手續費（手動維護於 withdraw_fees.json，單位：該幣種數量） ─────────
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WITHDRAW_FEES_PATH = os.path.join(_BASE_DIR, "withdraw_fees.json")


def load_withdraw_fees(path=WITHDRAW_FEES_PATH):
    """讀取 withdraw_fees.json，回傳 (updated 日期字串, fees dict)"""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data.get("updated"), data["fees"]


WITHDRAW_FEES_UPDATED, WITHDRAW_FEES = load_withdraw_fees()


def _competition_rank(items):
    """依 fee 由低到高排序並給名次；同手續費同名次（1,1,3）。"""
    items = sorted(items, key=lambda x: (x["fee"], x["provider"]))
    prev, rank = None, 0
    for i, it in enumerate(items, 1):
        if it["fee"] != prev:
            rank, prev = i, it["fee"]
        it["rank"] = rank
    return items


def build_withdraw_fee_ranking(fees=None):
    """回傳 {幣種: {"overall": [全部鏈+交易所排名], "by_chain": {鏈: [該鏈交易所排名]}}}"""
    fees = WITHDRAW_FEES if fees is None else fees
    out = {}
    for coin in ("USDT", "USDC"):
        rows = [{"provider": p, "chain": c, "fee": float(f)}
                for p, coins in fees.items() for c, f in coins.get(coin, {}).items()]
        by_chain = {}
        for r in rows:
            by_chain.setdefault(r["chain"], []).append(dict(r))
        out[coin] = {
            "overall": _competition_rank([dict(r) for r in rows]),
            "by_chain": {c: _competition_rank(v) for c, v in sorted(by_chain.items())},
        }
    if fees is WITHDRAW_FEES and WITHDRAW_FEES_UPDATED:
        out["updated"] = WITHDRAW_FEES_UPDATED
    return out

# ── 抓取邏輯 ──────────────────────────────────────────────────────────

def fetch_max():
    try:
        resp = requests.get("https://max-api.maicoin.com/api/v2/tickers", timeout=5)
        data = resp.json()
        usdt_last = float(data["usdttwd"]["last"])
        usdc_last = float(data["usdctwd"]["last"])
        return {
            "usdt": usdt_last,
            "usdt_buy": usdt_last,
            "usdt_sell": usdt_last,
            "usdc": usdc_last,
            "usdc_buy": usdc_last,
            "usdc_sell": usdc_last,
            "name": "MAX"
        }
    except Exception as e:
        logger.warning("MAX fetch failed: %s", e)
        return None

def fetch_bitopro():
    try:
        resp = requests.get("https://api.bitopro.com/v3/tickers", timeout=5)
        tickers = resp.json()["data"]
        usdt_ticker = next(t for t in tickers if t["pair"] == "usdt_twd")
        usdc_ticker = next(t for t in tickers if t["pair"] == "usdc_twd")
        
        usdt_last = float(usdt_ticker["lastPrice"])
        usdc_last = float(usdc_ticker["lastPrice"])
        
        return {
            "usdt": usdt_last,
            "usdt_buy": usdt_last,
            "usdt_sell": usdt_last,
            "usdc": usdc_last,
            "usdc_buy": usdc_last,
            "usdc_sell": usdc_last,
            "name": "BitoPro"
        }
    except Exception as e:
        logger.warning("BitoPro fetch failed: %s", e)
        return None

def fetch_hoyabit():
    """HOYABIT API 抓取 USDT 與 USDC 最新成交價"""
    hoya_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "application/json",
        "Origin": "https://hoyabit.com",
        "Referer": "https://hoyabit.com/"
    }
    try:
        res_usdt = requests.get("https://guest-apis.hoyabit.com/guest/apis/v2/trades/symbol/1/target/4/price?type=1", headers=hoya_headers, timeout=5)
        res_usdc = requests.get("https://guest-apis.hoyabit.com/guest/apis/v2/trades/symbol/1/target/10/price?type=1", headers=hoya_headers, timeout=5)
        
        if res_usdt.status_code == 200 and res_usdc.status_code == 200:
            usdt_last = float(res_usdt.json()["data"]["target_price"])
            usdc_last = float(res_usdc.json()["data"]["target_price"])
            return {
                "usdt": usdt_last,
                "usdt_buy": usdt_last,
                "usdt_sell": usdt_last,
                "usdc": usdc_last,
                "usdc_buy": usdc_last,
                "usdc_sell": usdc_last,
                "name": "HOYABIT"
            }
        else:
            return None
            
    except Exception as e:
        logger.warning("HOYABIT fetch failed: %s", e)
        return None

def fetch_line_bank():
    try:
        url = "https://www.linebank.com.tw/cob/v1/foreign/exchange-rate"
        data = requests.get(url, headers=HEADERS, timeout=5).json()
        rates = data['content']['exchangeRateList']
        usd_item = next(item for item in rates if item['currency'] == 'USD' and item['baseCurrency'] == 'TWD')
        # sellExchangeRate: 銀行賣美元給客戶（客戶用 TWD 買 USD）
        # buyExchangeRate: 銀行向客戶買美元（客戶賣 USD 換 TWD）
        return {
            "sell": float(usd_item['sellExchangeRate']),  # 客戶買入美元匯率
            "buy": float(usd_item.get('buyExchangeRate', usd_item['sellExchangeRate'])),  # 客戶賣出美元匯率
            "name": "LINE Bank"
        }
    except Exception as e:
        logger.warning("LINE Bank fetch failed: %s", e)
        return None

def fetch_next_bank():
    url = "https://api.nextbank.com.tw/ap6/open/forex/v1.0/GetFXRate"
    headers = {"Content-Type": "application/json", "Referer": "https://www.nextbank.com.tw/", "User-Agent": HEADERS["User-Agent"]}
    try:
        res = requests.post(url, headers=headers, json={}, timeout=5)
        data = res.json()
        usd_item = next(item for item in data['data']['currencyList'] if item['currency'] == 'USD')
        # NEXT Bank API 中的命名為客戶視角：
        # buyRate: 客戶買入美金價（銀行賣出 32.3190）
        # sellRate: 客戶賣出美金價（銀行買入 32.1860）
        return {
            "sell": float(usd_item['buyRate']),   # 銀行賣出價（高價 32.3190）
            "buy": float(usd_item['sellRate']),   # 銀行買入價（低價 32.1860）
            "name": "NEXT Bank"
        }
    except Exception as e:
        logger.warning("NEXT Bank fetch failed: %s", e)
        return None

def fetch_cathay_bank():
    """抓取國泰世華銀行 (CU BANK) 數位通路美金優惠匯率"""
    url = 'https://www.cathaybk.com.tw/cathaybk/personal/product/deposit/currency-billboard/'
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    }
    try:
        res = requests.get(url, headers=headers, timeout=6)
        res.encoding = 'utf-8'
        html = res.text
        
        usd_start = html.find('select-id="1"')
        if usd_start == -1: return None
        usd_end = html.find('select-id="2"', usd_start)
        if usd_end == -1: usd_end = usd_start + 5000
        
        usd_html = html[usd_start:usd_end]
        rows = re.findall(r'<tr>[\s\S]*?<div class="cubre-m-rateTable__name">([\s\S]*?)</div>[\s\S]*?<div>([\d\.]+)</div>[\s\S]*?<div>([\d\.]+)</div>[\s\S]*?</tr>', usd_html)
        
        rates = {}
        for name_raw, buy_str, sell_str in rows:
            rates[name_raw.strip()] = {"buy": float(buy_str), "sell": float(sell_str)}
            
        digital_promo = rates.get("數位通路優惠匯率") or rates.get("即期匯率")
        if not digital_promo: return None
        
        return {
            "sell": digital_promo["sell"],  # 客戶買入美金匯率（銀行賣出）
            "buy": digital_promo["buy"],   # 客戶賣出美金匯率（銀行買入）
            "name": "CU BANK"
        }
    except Exception as e:
        logger.warning("CU BANK fetch failed: %s", e)
        return None

def fetch_sinopac_bank():
    """抓取永豐銀行 (SinoPac Bank / 大戶 DAWHO) 美金即期匯率"""
    url = 'https://mma.sinopac.com/ws/share/rate/ws_exchange.ashx?exchangeType=REMIT'
    headers = {
        'User-Agent': HEADERS["User-Agent"],
        'Referer': 'https://bank.sinopac.com/MMA8/bank/html/rate/bank_ExchangeRate.html'
    }
    try:
        res = requests.get(url, headers=headers, timeout=5)
        data = res.json()
        sub_info = data[0].get("SubInfo", [])
        usd_item = next(item for item in sub_info if item.get("DataValue4") == "USD" or "USD" in item.get("DataValue1", ""))
        
        return {
            "sell": float(usd_item["DataValue3"]),  # 銀行賣出
            "buy": float(usd_item["DataValue2"]),   # 銀行買入
            "name": "SinoPac Bank"
        }
    except Exception as e:
        logger.warning("SinoPac Bank fetch failed: %s", e)
        return None

def fetch_richart_bank():
    """抓取台新銀行 (Richart Bank) 美金優惠匯率"""
    url = 'https://richart.tw/TSDIB_RichartWeb/foreign-currency/demand-deposit'
    headers = {
        'User-Agent': HEADERS["User-Agent"],
        'Referer': 'https://richart.tw/TSDIB_RichartWeb/foreign-currency/demand-deposit'
    }
    try:
        res = requests.get(url, headers=headers, timeout=6)
        res.encoding = 'utf-8'
        html_text = res.text
        
        tag_match = re.search(r'<input[^>]*id=["\']exchangeRateArray["\'][^>]*>', html_text)
        if not tag_match: return None
            
        full_tag = tag_match.group(0)
        val_match = re.search(r'value=(["\'])([\s\S]*?)\1', full_tag)
        if not val_match: return None
            
        raw_val = val_match.group(2)
        json_str = raw_val.replace("'", '"')
        rates_data = json.loads(json_str)
        
        usd_item = next(item for item in rates_data if item.get("code") == "USD")
        
        sell_rate = float(usd_item["richartSellRates"])
        buy_rate = float(usd_item["richartBuyRates"])
        
        return {
            "sell": sell_rate,  # 銀行賣出
            "buy": buy_rate,    # 銀行買入
            "name": "Taishin Bank"
        }
    except Exception as e:
        logger.warning("Taishin Bank fetch failed: %s", e)
        return None

def _validate_bank_quote(buy, sell, name):
    buy_val = float(buy)
    sell_val = float(sell)
    if not (sell_val >= buy_val > 0):
        raise ValueError(f"Invalid USD/TWD quote for {name}: buy={buy_val}, sell={sell_val}")
    return {"buy": buy_val, "sell": sell_val, "name": name}


def parse_ctbc_html(html):
    """解析 Yahoo 股市中國信託銀行頁面內嵌 JSON 的美元即期買賣價"""
    for raw_obj in re.findall(r'\{[^{}]*"spotBuyRate"[^{}]*\}', html):
        if '"USD"' in raw_obj and '"TWD"' in raw_obj:
            try:
                data = json.loads(raw_obj)
            except Exception:
                continue
            if data.get("unitCurrency") == "USD" and data.get("targetCurrency") == "TWD":
                return _validate_bank_quote(data["spotBuyRate"], data["spotSellRate"], "CTBC Bank")
    raise ValueError("CTBC USD/TWD quote not found")


def parse_bot_snapshot(data):
    """解析 HaoRate RateWise v3 臺灣銀行 snapshot JSON 的美元即期買賣價"""
    quotes = data.get("quotes", []) if isinstance(data, dict) else []
    for q in quotes:
        series_id = q.get("quoteSeriesId", "")
        if series_id == "fx3:bot:account:online:TW:-:USD-TWD" or (
            q.get("fromCurrency") == "USD"
            and q.get("toCurrency") == "TWD"
            and "account:online" in series_id
        ):
            sq = q.get("sourceQuote") or q
            return _validate_bank_quote(
                sq["providerBuyPrice"],
                sq["providerSellPrice"],
                "Bank of Taiwan"
            )
    raise ValueError("BOT online spot USD/TWD quote not found")


def parse_bot_csv(csv_text):
    """解析臺灣銀行官方牌告匯率 CSV 的美元即期買賣價"""
    if not csv_text or "<html" in csv_text[:500].lower():
        raise ValueError("BOT CSV returned HTML/WAF challenge")
    for line in csv_text.splitlines():
        if line.startswith("USD,"):
            cols = [c.strip() for c in line.split(",")]
            if len(cols) > 13:
                return _validate_bank_quote(cols[3], cols[13], "Bank of Taiwan")
    raise ValueError("BOT CSV USD row not found")


def parse_esun_json(data):
    """解析玉山銀行官方 LastRateInfo JSON 的美元即期買賣價"""
    rates_list = data.get("Rates", []) if isinstance(data, dict) else []
    usd_item = next((item for item in rates_list if item.get("CCY") == "USD/TWD"), None)
    if not usd_item:
        raise ValueError("E.SUN USD/TWD quote not found")
    return _validate_bank_quote(usd_item["BBoardRate"], usd_item["SBoardRate"], "E.SUN Bank")


def parse_findrate_html(html):
    """單次解析 FindRate USD 表格，同時取得星展銀行與匯豐銀行美元即期買賣價"""
    results = {}
    targets = [
        ("DBS Bank", ("星展銀行",)),
        ("HSBC Bank", ("匯豐銀行", "滙豐銀行")),
    ]
    for row in re.findall(r"<tr[^>]*>([\s\S]*?)</tr>", html, re.IGNORECASE):
        raw_cells = re.findall(r"<t[dh][^>]*>([\s\S]*?)</t[dh]>", row, re.IGNORECASE)
        if len(raw_cells) < 5:
            continue
        cells = [re.sub(r"<[^>]+>", "", c).strip() for c in raw_cells]
        bank_name = cells[0]
        for provider, keywords in targets:
            if provider in results:
                continue
            if any(kw in bank_name for kw in keywords):
                buy_m = re.search(r"\d+(?:\.\d+)?", cells[3].replace(",", ""))
                sell_m = re.search(r"\d+(?:\.\d+)?", cells[4].replace(",", ""))
                if buy_m and sell_m:
                    # 單一列異常只略過該家，不拖垮同頁另一家
                    try:
                        results[provider] = _validate_bank_quote(buy_m.group(0), sell_m.group(0), provider)
                    except ValueError as e:
                        logger.warning("FindRate %s row invalid: %s", provider, e)
    return results


def fetch_ctbc_bank():
    """抓取中國信託商業銀行 (CTBC Bank) 美金即期匯率"""
    url = "https://tw.stock.yahoo.com/bank/8220000"
    try:
        res = requests.get(url, headers=HEADERS, timeout=6)
        res.encoding = "utf-8"
        return parse_ctbc_html(res.text)
    except Exception as e:
        logger.warning("CTBC Bank fetch failed: %s", e)
        return None


def fetch_bot_bank():
    """抓取臺灣銀行 (Bank of Taiwan) 美金即期匯率（HaoRate CDN 為主，官版 CSV 備援）"""
    cdn_base = "https://cdn.jsdelivr.net/gh/haotool/app@data/public/rates/v3/"
    try:
        current = requests.get(cdn_base + "current.json", headers=HEADERS, timeout=3).json()
        manifest_path = current["manifest"]["path"]
        release = requests.get(cdn_base + manifest_path, headers=HEADERS, timeout=3).json()
        bot_provider = next(p for p in release.get("providers", []) if p.get("providerId") == "bot")
        snap_path = bot_provider["snapshot"]["path"]
        snapshot = requests.get(cdn_base + snap_path, headers=HEADERS, timeout=3).json()
        return parse_bot_snapshot(snapshot)
    except Exception as e:
        logger.warning("BOT CDN fetch failed, trying CSV fallback: %s", e)
        try:
            res = requests.get("https://rate.bot.com.tw/xrt/flcsv/0/day", headers=HEADERS, timeout=3)
            res.encoding = "utf-8"
            return parse_bot_csv(res.text)
        except Exception as fallback_err:
            logger.warning("Bank of Taiwan fetch failed: %s", fallback_err)
            return None


def fetch_esun_bank():
    """抓取玉山銀行 (E.SUN Bank) 美金即期匯率"""
    url = "https://www.esunbank.com/api/client/ExchangeRate/LastRateInfo"
    try:
        res = requests.post(url, headers=HEADERS, json={}, timeout=6)
        return parse_esun_json(res.json())
    except Exception as e:
        logger.warning("E.SUN Bank fetch failed: %s", e)
        return None


def fetch_findrate_banks():
    """單次抓取 FindRate 取得星展銀行 (DBS Bank) 與匯豐銀行 (HSBC Bank) 美金即期匯率"""
    url = "https://www.findrate.tw/USD/"
    try:
        res = requests.get(url, headers=HEADERS, timeout=(2, 4))
        res.encoding = "utf-8"
        return parse_findrate_html(res.text)
    except Exception as e:
        logger.warning("FindRate (DBS/HSBC) fetch failed: %s", e)
        return {}


# ── 抓取設定（設定驅動，順序即回傳陣列順序） ──────────────────────────
# 交易所：(來源名稱, fetcher 函式名稱)；回傳 {"usdt","usdt_buy","usdt_sell","usdc",...,"name"}
EXCHANGE_FETCHERS = [
    ("MAX", "fetch_max"),
    ("BitoPro", "fetch_bitopro"),
    ("HOYABIT", "fetch_hoyabit"),
]

# 銀行：(來源名稱, fetcher 函式名稱, 多家合併來源時取的子鍵 or None)
# 同一個 fetcher 出現多次（FindRate）只會抓一次
BANK_FETCHERS = [
    ("LINE Bank", "fetch_line_bank", None),
    ("NEXT Bank", "fetch_next_bank", None),
    ("CU BANK", "fetch_cathay_bank", None),
    ("SinoPac Bank", "fetch_sinopac_bank", None),
    ("Taishin Bank", "fetch_richart_bank", None),
    ("CTBC Bank", "fetch_ctbc_bank", None),
    ("Bank of Taiwan", "fetch_bot_bank", None),
    ("E.SUN Bank", "fetch_esun_bank", None),
    ("DBS Bank", "fetch_findrate_banks", "DBS Bank"),
    ("HSBC Bank", "fetch_findrate_banks", "HSBC Bank"),
]

RATES_CACHE_TTL = 45  # 秒
_rates_cache = {"data": None, "ts": 0.0}
_rates_cache_lock = threading.Lock()
TAIPEI_TZ = datetime.timezone(datetime.timedelta(hours=8))


def _run_fetcher(func_name):
    """依名稱呼叫 fetcher（執行時才查，方便測試 patch），回傳 (結果, 錯誤訊息 or None)"""
    try:
        res = globals()[func_name]()
    except Exception as e:
        logger.warning("%s raised: %s", func_name, e)
        return None, f"{type(e).__name__}: {e}"[:200]
    if not res:
        return None, "fetch failed (no data)"
    return res, None


def _collect_rates():
    """並行執行所有抓取任務，組出 /api/rates 的回應內容"""
    func_names = list(dict.fromkeys(
        [f for _, f in EXCHANGE_FETCHERS] + [f for _, f, _ in BANK_FETCHERS]
    ))
    with ThreadPoolExecutor(max_workers=len(func_names)) as executor:
        futures = {name: executor.submit(_run_fetcher, name) for name in func_names}
        outcomes = {name: fut.result() for name, fut in futures.items()}

    errors = {}
    usdt, usdc, banks = [], [], []
    for provider, func_name in EXCHANGE_FETCHERS:
        d, err = outcomes[func_name]
        if not d:
            errors[provider] = err
            continue
        usdt.append({"provider": d["name"], "rate": d["usdt"], "buy": d["usdt_buy"], "sell": d["usdt_sell"]})
        usdc.append({"provider": d["name"], "rate": d["usdc"], "buy": d["usdc_buy"], "sell": d["usdc_sell"]})
    for provider, func_name, sub_key in BANK_FETCHERS:
        d, err = outcomes[func_name]
        if d and sub_key:
            d = d.get(sub_key)
            if not d:
                err = f"{provider} quote not found"
        if not d:
            errors[provider] = err or "fetch failed (no data)"
            continue
        banks.append({"provider": d["name"], "sell": d["sell"], "buy": d["buy"]})

    now = datetime.datetime.now(TAIPEI_TZ)
    return {
        "timestamp": now.strftime("%Y-%m-%d %H:%M:%S"),
        "fetched_at": now.isoformat(timespec="seconds"),
        "status": "success",
        "USDT": usdt,
        "USDC": usdc,
        "USD_BANK": banks,
        "WITHDRAW_FEES": build_withdraw_fee_ranking(),
        "errors": errors,
    }


_rates_fetch_lock = threading.Lock()  # 同一時間只讓一個請求去抓上游（single-flight）


def _cached_rates():
    with _rates_cache_lock:
        cached = _rates_cache["data"]
        if cached is not None and time.time() - _rates_cache["ts"] < RATES_CACHE_TTL:
            return cached
    return None


def get_rates_data(force_refresh=False):
    """回傳匯率資料；45 秒內重複請求直接回快取，同時多個請求只會抓一次上游"""
    if not force_refresh:
        cached = _cached_rates()
        if cached is not None:
            return cached
    with _rates_fetch_lock:
        # 等鎖期間別的請求可能已經抓好了
        if not force_refresh:
            cached = _cached_rates()
            if cached is not None:
                return cached
        data = _collect_rates()
        with _rates_cache_lock:
            _rates_cache["data"] = data
            _rates_cache["ts"] = time.time()
        return data


def clear_rates_cache():
    with _rates_cache_lock:
        _rates_cache["data"] = None
        _rates_cache["ts"] = 0.0


# ── API 端點 ──────────────────────────────────────────────────────────

@app.route("/")
def index():
    """提供 HTML 文件"""
    try:
        index_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'index.html')
        with open(index_path, 'r', encoding='utf-8') as f:
            return f.read()
    except Exception:
        return "API 伺服器運行中，請訪問 <a href='/api/rates'>/api/rates</a>"

@app.route("/api/withdraw-fees")
def get_withdraw_fees():
    return jsonify(build_withdraw_fee_ranking())

@app.route("/api/rates")
def get_rates():
    refresh = request.args.get("refresh", "").lower() in ("1", "true", "yes")
    resp = jsonify(get_rates_data(force_refresh=refresh))
    # 強制重抓的回應不讓 CDN 快取，避免連點「更新」拿到舊資料
    resp.headers["Cache-Control"] = "no-store" if refresh else "public, s-maxage=30, stale-while-revalidate=30"
    return resp

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    print("Starting TWD Exchange Rate Comparison Tool...")
    print("Local URL: http://127.0.0.1:5000")
    app.run(host='0.0.0.0', port=5000, debug=False)


