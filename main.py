import os
import requests
import re
import json
import urllib3
from flask import Flask, jsonify
from flask_cors import CORS
from concurrent.futures import ThreadPoolExecutor


# 隱藏 SSL 警告
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

app = Flask(__name__)
CORS(app)

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


# ── 各交易所提領（轉出）鏈上手續費（手動維護，單位：該幣種數量） ─────────
WITHDRAW_FEES = {
    "HOYABIT": {
        "USDT": {"ERC20": 1.5, "AVAX": 0.14, "Polygon": 0.1, "BNB": 0.02, "TRON": 2.9},
        "USDC": {"ERC20": 1.2, "Polygon": 0.1, "ARB": 0.11},
    },
    "MAX": {
        "USDT": {"ERC20": 0.4, "TRON": 3, "Polygon": 0.02, "BNB": 0.02, "ARB": 0.11, "AVAX": 0, "Aptos": 0.11},
        "USDC": {"ERC20": 0.5, "Polygon": 0.02, "Solana": 0.32, "ARB": 0.11},
    },
    "BitoPro": {
        "USDT": {"ERC20": 0.3, "TRON": 2.5, "BNB": 0.1, "Polygon": 0.1},
        "USDC": {"ERC20": 0.3, "BNB": 0.15, "Polygon": 0.15},
    },
}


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
    except: return None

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
        print(f"❌ BitoPro 抓取發生例外: {e}")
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
        print(f"❌ HOYABIT 抓取發生例外: {e}")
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
        print(f"❌ LINE Bank 抓取失敗：{e}")
        return None

def fetch_next_bank():
    url = "https://api.nextbank.com.tw/ap6/open/forex/v1.0/GetFXRate"
    headers = {"Content-Type": "application/json", "Referer": "https://www.nextbank.com.tw/", "User-Agent": HEADERS["User-Agent"]}
    try:
        res = requests.post(url, headers=headers, json={}, verify=False, timeout=5)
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
        print(f"❌ NEXT Bank 抓取失敗：{e}")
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
        print(f"[ERROR] CU BANK fetch failed: {e}")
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
        print(f"[ERROR] SinoPac Bank fetch failed: {e}")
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
        print(f"[ERROR] Taishin Bank fetch failed: {e}")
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
                    results[provider] = _validate_bank_quote(
                        buy_m.group(0),
                        sell_m.group(0),
                        provider
                    )
    return results


def fetch_ctbc_bank():
    """抓取中國信託商業銀行 (CTBC Bank) 美金即期匯率"""
    url = "https://tw.stock.yahoo.com/bank/8220000"
    try:
        res = requests.get(url, headers=HEADERS, timeout=6)
        res.encoding = "utf-8"
        return parse_ctbc_html(res.text)
    except Exception as e:
        print(f"[ERROR] CTBC Bank fetch failed: {e}")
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
        print(f"[WARN] BOT CDN fetch failed, trying CSV fallback: {e}")
        try:
            res = requests.get("https://rate.bot.com.tw/xrt/flcsv/0/day", headers=HEADERS, timeout=3)
            res.encoding = "utf-8"
            return parse_bot_csv(res.text)
        except Exception as fallback_err:
            print(f"[ERROR] Bank of Taiwan fetch failed: {fallback_err}")
            return None


def fetch_esun_bank():
    """抓取玉山銀行 (E.SUN Bank) 美金即期匯率"""
    url = "https://www.esunbank.com/api/client/ExchangeRate/LastRateInfo"
    try:
        res = requests.post(url, headers=HEADERS, json={}, timeout=6)
        return parse_esun_json(res.json())
    except Exception as e:
        print(f"[ERROR] E.SUN Bank fetch failed: {e}")
        return None


def fetch_findrate_banks():
    """單次抓取 FindRate 取得星展銀行 (DBS Bank) 與匯豐銀行 (HSBC Bank) 美金即期匯率"""
    url = "https://www.findrate.tw/USD/"
    try:
        res = requests.get(url, headers=HEADERS, timeout=(2, 4))
        res.encoding = "utf-8"
        return parse_findrate_html(res.text)
    except Exception as e:
        print(f"[ERROR] FindRate (DBS/HSBC) fetch failed: {e}")
        return {}


def _safe_future_result(future, default=None):
    try:
        return future.result()
    except Exception as e:
        print(f"[ERROR] Worker future failed: {e}")
        return default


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
    import datetime
    # 並行執行所有交易所與 10 家銀行抓取任務
    with ThreadPoolExecutor(max_workers=12) as executor:
        f_max = executor.submit(fetch_max)
        f_bito = executor.submit(fetch_bitopro)
        f_hoya = executor.submit(fetch_hoyabit)
        f_line = executor.submit(fetch_line_bank)
        f_next = executor.submit(fetch_next_bank)
        f_cathay = executor.submit(fetch_cathay_bank)
        f_sinopac = executor.submit(fetch_sinopac_bank)
        f_richart = executor.submit(fetch_richart_bank)
        f_ctbc = executor.submit(fetch_ctbc_bank)
        f_bot = executor.submit(fetch_bot_bank)
        f_esun = executor.submit(fetch_esun_bank)
        f_findrate = executor.submit(fetch_findrate_banks)

        max_d = _safe_future_result(f_max)
        bito_d = _safe_future_result(f_bito)
        hoya_d = _safe_future_result(f_hoya)
        line_d = _safe_future_result(f_line)
        next_d = _safe_future_result(f_next)
        cathay_d = _safe_future_result(f_cathay)
        sinopac_d = _safe_future_result(f_sinopac)
        richart_d = _safe_future_result(f_richart)
        ctbc_d = _safe_future_result(f_ctbc)
        bot_d = _safe_future_result(f_bot)
        esun_d = _safe_future_result(f_esun)
        findrate_d = _safe_future_result(f_findrate, {}) or {}
        dbs_d = findrate_d.get("DBS Bank")
        hsbc_d = findrate_d.get("HSBC Bank")

    result = {
        "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "status": "success",
        "USDT": [
            {"provider": max_d["name"], "rate": max_d["usdt"], "buy": max_d["usdt_buy"], "sell": max_d["usdt_sell"]} if max_d else None,
            {"provider": bito_d["name"], "rate": bito_d["usdt"], "buy": bito_d["usdt_buy"], "sell": bito_d["usdt_sell"]} if bito_d else None,
            {"provider": hoya_d["name"], "rate": hoya_d["usdt"], "buy": hoya_d["usdt"], "sell": hoya_d["usdt"]} if hoya_d else None,
        ],
        "USDC": [
            {"provider": max_d["name"], "rate": max_d["usdc"], "buy": max_d["usdc_buy"], "sell": max_d["usdc_sell"]} if max_d else None,
            {"provider": bito_d["name"], "rate": bito_d["usdc"], "buy": bito_d["usdc_buy"], "sell": bito_d["usdc_sell"]} if bito_d else None,
            {"provider": hoya_d["name"], "rate": hoya_d["usdc"], "buy": hoya_d["usdc"], "sell": hoya_d["usdc"]} if hoya_d else None,
        ],
        "USD_BANK": [
            {"provider": line_d["name"], "sell": line_d["sell"], "buy": line_d["buy"]} if line_d else None,
            {"provider": next_d["name"], "sell": next_d["sell"], "buy": next_d["buy"]} if next_d else None,
            {"provider": cathay_d["name"], "sell": cathay_d["sell"], "buy": cathay_d["buy"]} if cathay_d else None,
            {"provider": sinopac_d["name"], "sell": sinopac_d["sell"], "buy": sinopac_d["buy"]} if sinopac_d else None,
            {"provider": richart_d["name"], "sell": richart_d["sell"], "buy": richart_d["buy"]} if richart_d else None,
            {"provider": ctbc_d["name"], "sell": ctbc_d["sell"], "buy": ctbc_d["buy"]} if ctbc_d else None,
            {"provider": bot_d["name"], "sell": bot_d["sell"], "buy": bot_d["buy"]} if bot_d else None,
            {"provider": esun_d["name"], "sell": esun_d["sell"], "buy": esun_d["buy"]} if esun_d else None,
            {"provider": dbs_d["name"], "sell": dbs_d["sell"], "buy": dbs_d["buy"]} if dbs_d else None,
            {"provider": hsbc_d["name"], "sell": hsbc_d["sell"], "buy": hsbc_d["buy"]} if hsbc_d else None,
        ]
    }
    
    # 清除 None
    for key in ["USDT", "USDC", "USD_BANK"]:
        result[key] = [i for i in result[key] if i]
    result["WITHDRAW_FEES"] = build_withdraw_fee_ranking()
        
    return jsonify(result)

if __name__ == "__main__":
    print("Starting TWD Exchange Rate Comparison Tool...")
    print("Local URL: http://127.0.0.1:5000")
    app.run(host='0.0.0.0', port=5000, debug=False)


