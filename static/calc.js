/* ─────────────────────────────────────────────────────────────
 * calc.js — 純計算函式（不碰 DOM），瀏覽器掛在 window.Calc，Node 測試用 require。
 *
 * 名詞：
 *   mode   'buy'  = 拿 TWD 買 USDT/USDC/USD，amount 單位是 TWD，結果單位是幣（或 USD）
 *          'sell' = 把 USDT/USDC/USD 賣回 TWD，amount 單位是幣，結果單位是 TWD
 *   rate   1 單位幣（USD）= rate TWD
 * ───────────────────────────────────────────────────────────── */
(function (root) {
  'use strict';

  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

  /** 數字輸入轉成 >=0 的數字；空白、NaN、負數一律視為 0。 */
  function toNonNegative(v) {
    const n = parseFloat(v);
    return Number.isFinite(n) && n > 0 ? n : 0;
  }

  /**
   * 交易所淨額。
   * buy ：gross = amount / rate（幣），扣交易手續費 % 後再扣提領費（幣）
   * sell：gross = amount * rate（TWD），扣交易手續費 %；提領費不適用
   * 回傳 {gross, tradeFee, withdrawFee, net}；金額或匯率無效回 null。
   */
  function exchangeNet({ mode, amount, rate, feePct, withdrawFee = 0 }) {
    if (!(amount > 0) || !(rate > 0)) return null;
    const gross = mode === 'buy' ? amount / rate : amount * rate;
    const tradeFee = gross * (feePct / 100);
    const wd = mode === 'buy' ? withdrawFee : 0;
    return { gross, tradeFee, withdrawFee: wd, net: gross - tradeFee - wd };
  }

  /**
   * 銀行淨額（電匯費可以是 TWD 固定、USD 固定、% 三者任意組合）。
   * buy ：gross = amount / rate（USD），費用全部換算成 USD 扣除
   * sell：gross = amount * rate（TWD），費用全部換算成 TWD 扣除
   */
  function bankNet({ mode, amount, rate, feeTwd = 0, feeUsd = 0, feePct = 0 }) {
    if (!(amount > 0) || !(rate > 0)) return null;
    if (mode === 'buy') {
      const gross = amount / rate;
      const fee = feeUsd + feeTwd / rate + gross * (feePct / 100);
      return { gross, fee, net: gross - fee };
    }
    const gross = amount * rate;
    const fee = feeTwd + feeUsd * rate + gross * (feePct / 100);
    return { gross, fee, net: gross - fee };
  }

  /**
   * 銀行網銀牌告標準電匯費（依台幣金額動態計算）。不支援的銀行回 null。
   * 回傳 {twd, detail}
   */
  function standardBankFee(id, mode, amount, rate) {
    const twdBase = mode === 'buy' ? amount : (rate ? amount * rate : 0);
    const pctFee = (lo, hi) => Math.round(clamp(twdBase * 0.0005, lo, hi));
    const fmt = n => Number(n).toLocaleString('en-US');
    if (mode === 'buy') {
      switch (id) {
        case 'ctbc': {
          let fee = 600, tier = '≤100萬';
          if (twdBase > 3000000) { fee = 900; tier = '>300萬'; }
          else if (twdBase > 2000000) { fee = 800; tier = '200~300萬'; }
          else if (twdBase > 1000000) { fee = 700; tier = '100~200萬'; }
          return { twd: fee, detail: `網銀級距(${tier})：${fmt(fee)} TWD` };
        }
        case 'bot': { const w = pctFee(120, 800); return { twd: w + 300, detail: `匯費0.05%(${w}) + 郵電(300) = ${fmt(w + 300)} TWD` }; }
        case 'esun': { const w = pctFee(100, 800); return { twd: w + 300, detail: `匯費0.05%(${w}) + 郵電(300) = ${fmt(w + 300)} TWD` }; }
        case 'dbs': { const w = pctFee(100, 800); return { twd: w + 300, detail: `標準0.05%(${w}) + 郵電(300) = ${fmt(w + 300)} TWD` }; }
        case 'hsbc': return { twd: 600, detail: '一般帳戶標準：600 TWD' };
        default: return null;
      }
    }
    switch (id) {
      case 'ctbc': return { twd: 400, detail: '匯入解款費：400 TWD' };
      case 'bot': { const f = pctFee(200, 800); return { twd: f, detail: `匯入解款0.05%：${fmt(f)} TWD` }; }
      case 'esun': { const f = pctFee(100, 800); return { twd: f, detail: `網銀解款0.05%：${fmt(f)} TWD` }; }
      case 'dbs': return { twd: 200, detail: '匯入解款費：200 TWD' };
      case 'hsbc': return { twd: 600, detail: '一般帳戶解款費：600 TWD' };
      default: return null;
    }
  }

  /**
   * 依 net 由高到低排序並標記名次；net<=0 的項目排最後、不參與「最佳」。
   * entries: [{key, net, ...}] → 回傳新陣列，每項多 rank、isBest、diff、diffPct（相對最佳）。
   */
  function rankByNet(entries) {
    const valid = entries.filter(e => e && Number.isFinite(e.net));
    const sorted = valid.slice().sort((a, b) => b.net - a.net);
    const best = sorted.find(e => e.net > 0);
    return sorted.map((e, i) => {
      const ok = e.net > 0 && best;
      return Object.assign({}, e, {
        rank: i + 1,
        isBest: !!best && e === best,
        diff: ok ? e.net - best.net : null,
        diffPct: ok ? (e.net - best.net) / best.net * 100 : null,
      });
    });
  }

  // ── 提領鏈 ────────────────────────────────────────────────

  /** 後端排名資料 {USDT:{overall:[{provider,chain,fee}]}, ...} → {exchangeId:{coin:{chain:fee}}} */
  function buildWithdrawFeeMap(data, providerToId) {
    const map = {};
    ['USDT', 'USDC'].forEach(coin => {
      ((data && data[coin] && data[coin].overall) || []).forEach(r => {
        const id = providerToId[r.provider];
        if (!id) return;
        map[id] = map[id] || {};
        map[id][coin] = map[id][coin] || {};
        map[id][coin][r.chain] = Number(r.fee);
      });
    });
    return map;
  }

  /** 依手續費由低到高（同費依鏈名）排序的鏈名清單。 */
  function sortedChains(fees) {
    return Object.keys(fees || {}).sort((a, b) => fees[a] - fees[b] || a.localeCompare(b));
  }

  /**
   * 決定提領鏈：selected 是 'auto' 或鏈名；鏈名不存在（例如舊設定）時退回自動最低。
   * 回傳 {chain, fee, auto}；沒有任何鏈回 null。
   */
  function pickWithdraw(fees, selected) {
    const chains = sortedChains(fees);
    if (!chains.length) return null;
    if (selected && selected !== 'auto' && Object.prototype.hasOwnProperty.call(fees, selected)) {
      return { chain: selected, fee: fees[selected], auto: false };
    }
    return { chain: chains[0], fee: fees[chains[0]], auto: true };
  }

  // ── 美元參考價、溢價、成本拆解 ───────────────────────────

  /** 取各銀行 (買+賣)/2 的中位數，當作 USD/TWD 參考中價。沒有資料回 null。 */
  function referenceMid(bankQuotes) {
    const mids = (bankQuotes || [])
      .filter(q => q && q.buy > 0 && q.sell > 0)
      .map(q => (q.buy + q.sell) / 2)
      .sort((a, b) => a - b);
    if (!mids.length) return null;
    const m = Math.floor(mids.length / 2);
    return mids.length % 2 ? mids[m] : (mids[m - 1] + mids[m]) / 2;
  }

  /** 交易所價格相對美元參考中價的溢價 %（正 = 比美元貴）。 */
  function premiumPct(price, ref) {
    if (!(price > 0) || !(ref > 0)) return null;
    return (price / ref - 1) * 100;
  }

  /**
   * 成本拆解：以參考中價（USDT/USDC 視為 1 USD）為「理想值」，
   * 回傳 {ideal, spread, fees, net, totalCost, costPct, effectiveRate}，金額單位與 net 相同。
   *   buy ：ideal = amount / ref（幣）；spread = ideal - gross
   *   sell：ideal = amount * ref（TWD）；spread = ideal - gross
   * effectiveRate = 實際每 1 單位幣（USD）花費／拿到的 TWD。
   */
  function costBreakdown({ mode, amount, ref, gross, net }) {
    if (!(amount > 0) || !(ref > 0) || !Number.isFinite(gross) || !Number.isFinite(net)) return null;
    const ideal = mode === 'buy' ? amount / ref : amount * ref;
    const spread = ideal - gross;
    const fees = gross - net;
    const totalCost = ideal - net;
    const effectiveRate = net > 0 ? (mode === 'buy' ? amount / net : net / amount) : null;
    return { ideal, spread, fees, net, totalCost, costPct: totalCost / ideal * 100, effectiveRate };
  }

  // ── 反向試算 ──────────────────────────────────────────────

  /**
   * 交易所：想拿到 target（buy：幣；sell：TWD），需要投入多少（buy：TWD；sell：幣）。
   * 回傳數字；手續費 >= 100% 等無解情況回 null。
   */
  function exchangeRequired({ mode, target, rate, feePct, withdrawFee = 0 }) {
    if (!(target > 0) || !(rate > 0)) return null;
    const keep = 1 - feePct / 100;
    if (!(keep > 0)) return null;
    if (mode === 'buy') return (target + withdrawFee) / keep * rate;
    return target / (rate * keep);
  }

  /**
   * 銀行反向試算。feeFn(amount) 回傳 {feeTwd, feeUsd, feePct}（動態級距的銀行費用會隨金額變），
   * 用固定點迭代收斂（級距是階梯狀，最多 8 次）。
   */
  function bankRequired({ mode, target, rate, feeFn }) {
    if (!(target > 0) || !(rate > 0)) return null;
    let amount = mode === 'buy' ? target * rate : target / rate;
    for (let i = 0; i < 8; i++) {
      const { feeTwd = 0, feeUsd = 0, feePct = 0 } = feeFn(amount);
      const keep = 1 - feePct / 100;
      if (!(keep > 0)) return null;
      const next = mode === 'buy'
        ? (target + feeUsd + feeTwd / rate) / keep * rate
        : (target + feeTwd + feeUsd * rate) / (rate * keep);
      if (Math.abs(next - amount) < 1e-9) break;
      amount = next;
    }
    return amount;
  }

  const Calc = {
    clamp, toNonNegative, exchangeNet, bankNet, standardBankFee, rankByNet,
    buildWithdrawFeeMap, sortedChains, pickWithdraw,
    referenceMid, premiumPct, costBreakdown, exchangeRequired, bankRequired,
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = Calc;
  else root.Calc = Calc;
})(typeof window !== 'undefined' ? window : globalThis);
