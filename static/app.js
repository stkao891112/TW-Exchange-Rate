/* ─────────────────────────────────────────────────────────────
 * app.js — 頁面邏輯：設定 → 狀態 → 卡片產生 → 計算/渲染 → 抓資料 → 事件
 * 純計算在 calc.js（window.Calc），這裡只負責狀態與 DOM。
 * ───────────────────────────────────────────────────────────── */
(function () {
  'use strict';
  const C = window.Calc;

  // ═════════════════════ 1. 設定 ═════════════════════

  const COINS = ['USDT', 'USDC'];

  /** 交易所：feeModes = [模式, 按鈕文字, 費率%]；custom 一律可用。provider 對應後端名稱。 */
  const EXCHANGES = [
    { id: 'max', name: 'MAX 交易所', short: 'MAX', provider: 'MAX',
      feeModes: [['market', '市價', 0.16], ['limit', '限價', 0.08]] },
    { id: 'bitopro', name: 'BitoPro 幣託', short: 'BitoPro', provider: 'BitoPro',
      feeModes: [['market', '市價', 0.20], ['limit', '限價', 0.10]] },
    // HOYABIT 官方 0.1%~0.5%，實測約 0.4%
    { id: 'hoya', name: 'HOYA BIT', short: 'HOYA', provider: 'HOYABIT',
      feeModes: [['market', '預設 0.4%', 0.40]], customHint: '0.1~0.5%' },
  ];
  const CUSTOM_FEE_MAX = 10; // 自訂交易手續費上限 %

  /**
   * 銀行：presets = 各情境預設電匯費 {twd, usd, pct}；dynamic = 依金額套用網銀牌告標準費（calc.standardBankFee）。
   *   usa/other：買入（匯出）至美國／其他國家；sell：賣回（匯入）
   */
  const BANKS = [
    { id: 'linebank', name: '連線銀行', providers: ['LINE Bank'],
      presets: { usa: { twd: 150 }, other: { twd: 300 }, sell: { twd: 50 } } },
    { id: 'nextbank', name: '將來銀行', providers: ['NEXT Bank'],
      presets: { usa: { usd: 5 }, other: { usd: 15 }, sell: { usd: 1 } } },
    { id: 'cubank', name: '國泰世華', sub: '數位通路', providers: ['CU BANK'],
      presets: { usa: { twd: 500 }, other: { twd: 500 }, sell: { twd: 200 } } },
    { id: 'sinopac', name: '永豐銀行', sub: '大戶速匯', providers: ['SinoPac Bank'],
      presets: { usa: { twd: 130 }, other: { twd: 750 }, sell: { twd: 200 } } },
    { id: 'richart', name: '台新Richart', sub: 'Richart優惠', providers: ['Richart Bank', 'Taishin Bank'], hasPct: true,
      presets: { usa: { usd: 6 }, other: { pct: 2.5 }, sell: { twd: 200 } },
      hint: '預設匯其他國家 2.5%（可改TWD/USD金額）' },
    { id: 'ctbc', name: '中國信託', sub: '網銀標準', providers: ['CTBC Bank'], dynamic: true,
      hint: '依金額自動套用 600~900 TWD，可手動覆寫' },
    { id: 'bot', name: '臺灣銀行', sub: '網銀標準', providers: ['Bank of Taiwan'], dynamic: true,
      hint: '匯費0.05%(120~800)+郵電300，可手動覆寫' },
    { id: 'esun', name: '玉山銀行', sub: '網銀標準', providers: ['E.SUN Bank'], dynamic: true,
      hint: '匯費0.05%(100~800)+郵電300，可手動覆寫' },
    { id: 'dbs', name: '星展銀行', sub: '網銀標準', providers: ['DBS Bank'], dynamic: true,
      hint: '標準0.05%(100~800)+300；DBS Remit可改0' },
    { id: 'hsbc', name: '匯豐銀行', sub: '網銀標準', providers: ['HSBC Bank'], dynamic: true,
      hint: '一般600／運籌500／卓越400，可手動覆寫' },
  ];

  const REFRESH_MS = 60000;
  const STORAGE_KEY = 'twx-settings-v1';

  const exKey = (exId, coin) => `${exId}-${coin.toLowerCase()}`;
  const EX_CARDS = COINS.flatMap(coin => EXCHANGES.map(ex => ({ key: exKey(ex.id, coin), ex, coin })));
  const EX_BY_PROVIDER = Object.fromEntries(EXCHANGES.map(ex => [ex.provider, ex]));
  const BANK_BY_PROVIDER = Object.fromEntries(BANKS.flatMap(b => b.providers.map(p => [p, b])));
  const PROVIDER_TO_EXID = Object.fromEntries(EXCHANGES.map(ex => [ex.provider, ex.id]));

  // ═════════════════════ 2. 狀態 ═════════════════════

  const state = {
    mode: 'buy',          // 'buy' | 'sell'
    region: 'other',      // 'usa' | 'other'（只影響買入模式的銀行匯出費）
    filter: 'all',        // 排行榜篩選 'all' | 'exchange' | 'bank'
    amount: 10000,
    exFee: {},            // {cardKey: {mode, custom}}
    withdraw: {},         // {cardKey: 'auto' | 鏈名}
    bankFee: {},          // {bankId: {twd, usd, pct, edited}}（字串，對應輸入框）
    revTarget: '',
    revCoin: 'USDT',
    rates: { ex: {}, bank: {} },   // ex[cardKey] / bank[id] = {buy, sell}
    withdrawMap: {},      // {exId: {coin: {chain: fee}}}
    loaded: false,
    lastFetch: 0,
  };
  EX_CARDS.forEach(({ key, ex }) => {
    state.exFee[key] = { mode: ex.feeModes[0][0], custom: ex.feeModes[0][2] };
    state.withdraw[key] = 'auto';
  });
  BANKS.forEach(b => { state.bankFee[b.id] = { twd: '', usd: '', pct: '', edited: false }; });

  // ── 設定保存（只存使用偏好；失敗不影響功能） ──
  function saveSettings() {
    const { mode, region, filter, amount, exFee, withdraw, revTarget, revCoin } = state;
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify({ mode, region, filter, amount, exFee, withdraw, revTarget, revCoin })); } catch (e) { /* 無痕模式等 */ }
  }

  function loadSettings() {
    let saved = null;
    try { saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null'); } catch (e) { /* ignore */ }
    if (!saved) {
      // 舊版只存提領鏈 {max:{USDT:'auto'}}
      try {
        const old = JSON.parse(localStorage.getItem('withdrawChoice') || 'null');
        if (old) EX_CARDS.forEach(({ key, ex, coin }) => {
          if (old[ex.id] && typeof old[ex.id][coin] === 'string') state.withdraw[key] = old[ex.id][coin];
        });
      } catch (e) { /* ignore */ }
      return;
    }
    if (saved.mode === 'buy' || saved.mode === 'sell') state.mode = saved.mode;
    if (saved.region === 'usa' || saved.region === 'other') state.region = saved.region;
    if (['all', 'exchange', 'bank'].includes(saved.filter)) state.filter = saved.filter;
    if (Number(saved.amount) > 0) state.amount = Number(saved.amount);
    EX_CARDS.forEach(({ key, ex }) => {
      const f = saved.exFee && saved.exFee[key];
      if (f && (f.mode === 'custom' || ex.feeModes.some(m => m[0] === f.mode))) {
        state.exFee[key] = { mode: f.mode, custom: C.clamp(Number(f.custom) || 0, 0, CUSTOM_FEE_MAX) };
      }
      const w = saved.withdraw && saved.withdraw[key];
      if (typeof w === 'string') state.withdraw[key] = w;
    });
    if (typeof saved.revTarget === 'string') state.revTarget = saved.revTarget;
    if (COINS.includes(saved.revCoin)) state.revCoin = saved.revCoin;
  }

  // ═════════════════════ 3. 小工具 ═════════════════════

  const $ = id => document.getElementById(id);
  const fmt = (v, d = 2) => (v === null || v === undefined || !Number.isFinite(v)) ? '---'
    : Number(v).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
  const signed = (v, d = 2) => (v > 0 ? '+' : '') + fmt(v, d);
  const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const setText = (id, text) => { const el = $(id); if (el) el.textContent = text; };
  const isBuy = () => state.mode === 'buy';
  /** 結果幣別：買入時交易所拿幣、銀行拿 USD；賣出時都拿 TWD */
  const exUnit = coin => (isBuy() ? coin : 'TWD');
  const bankUnit = () => (isBuy() ? 'USD' : 'TWD');
  const decimalsFor = unit => (unit === 'TWD' ? 0 : 2);
  /** 依模式取用報價：買入用交易所／銀行賣出價，賣出用買入價（目前交易所兩者都是最後成交價） */
  const quote = q => (q ? (isBuy() ? q.sell : q.buy) : null);

  // ═════════════════════ 4. 卡片產生 ═════════════════════

  function exchangeCardHtml({ key, ex, coin }) {
    const btns = ex.feeModes.map(([m, label]) =>
      `<button class="fee-btn" data-action="fee-mode" data-key="${key}" data-mode="${m}" id="${key}-btn-${m}">${label}</button>`).join('');
    return `
    <div class="ex-card" id="card-${key}">
      <div class="card-header">
        <div class="card-name">${ex.name}</div>
        <div class="card-pair" data-pair="${coin}">${coin}/TWD</div>
      </div>
      <div class="card-rate-row">
        <span class="card-rate-label">成交價</span>
        <span class="card-rate-val" id="${key}-rate" hidden>--</span>
        <span class="card-rate-unit" id="${key}-rate-unit" hidden>TWD</span>
        <div id="${key}-rate-skel" class="skel skel-lg ml-auto"></div>
      </div>
      <div class="card-premium" id="${key}-premium"></div>
      <div class="fee-toggle-wrap">
        <div class="fee-info">
          <span class="fee-label">交易手續費</span>
          <span class="fee-val" id="${key}-fee-display"></span>
        </div>
        <div class="fee-toggle">
          ${btns}
          <button class="fee-btn" data-action="fee-mode" data-key="${key}" data-mode="custom" id="${key}-btn-custom">自訂</button>
        </div>
        <div class="custom-fee-row" id="${key}-custom-row">
          <input type="number" id="${key}-custom-fee" class="custom-fee-input" data-action="custom-fee" data-key="${key}"
                 min="0" max="${CUSTOM_FEE_MAX}" step="0.01" placeholder="${ex.customHint || '輸入手續費%'}" aria-label="${ex.name} ${coin} 自訂手續費">
          <span class="custom-fee-pct">%</span>
        </div>
      </div>
      <label class="wd-select buy-only">
        <span>提領鏈</span>
        <select id="${key}-wd" data-action="withdraw" data-key="${key}" aria-label="${ex.name} ${coin} 提領鏈"></select>
      </label>
      <div class="divider"></div>
      <div class="result-label" id="${key}-result-label">費後收到</div>
      <div class="result-usdt loading" id="${key}-net">---</div>
      <div class="result-unit" id="${key}-result-unit">${coin}</div>
      <div class="result-fee-note" id="${key}-fee-note"></div>
      <div class="result-diff" id="${key}-diff"></div>
      <div class="card-footer">
        <span class="card-status"><span class="status-dot searching" id="${key}-dot"></span><span id="${key}-status">載入中</span></span>
      </div>
    </div>`;
  }

  function bankCardHtml(b) {
    const input = (field, placeholder) =>
      `<input type="number" min="0" id="${b.id}-fee-${field}" class="custom-fee-input bank-fee-input" placeholder="${placeholder}"
              data-action="bank-fee" data-id="${b.id}" data-field="${field}" aria-label="${b.name} ${placeholder}">`;
    return `
    <div class="ex-card" id="card-${b.id}">
      <div class="card-header">
        <div class="card-name">${b.name}</div>
        <div class="card-pair" data-pair="USD" data-sub="${b.sub || ''}">USD/TWD${b.sub ? ` (${b.sub})` : ''}</div>
      </div>
      <div class="card-rate-row">
        <span class="card-rate-label" id="${b.id}-rate-label">銀行賣出</span>
        <span class="card-rate-val" id="${b.id}-rate" hidden>--</span>
        <span class="card-rate-unit" id="${b.id}-rate-unit" hidden>TWD</span>
        <div id="${b.id}-rate-skel" class="skel skel-lg ml-auto"></div>
      </div>
      <div class="bank-fee-box">
        <div class="bank-fee-title">電匯費用</div>
        ${input('twd', 'TWD費用')}
        ${input('usd', 'USD費用')}
        ${b.hasPct ? input('pct', '費率%') : ''}
        <div class="bank-fee-hint">${b.hint || '輸入其中一項即可'}</div>
      </div>
      <div class="divider"></div>
      <div class="result-label" id="${b.id}-result-label">換得 USD</div>
      <div class="result-usdt loading" id="${b.id}-net">---</div>
      <div class="result-unit" id="${b.id}-result-unit">USD（扣除費用後）</div>
      <div class="result-fee-note" id="${b.id}-fee-note"></div>
      <div class="result-diff" id="${b.id}-diff"></div>
      <div class="card-footer">
        <span class="card-status"><span class="status-dot searching" id="${b.id}-dot"></span><span id="${b.id}-status">載入中</span></span>
      </div>
    </div>`;
  }

  function buildCards() {
    COINS.forEach(coin => {
      $(`cards-${coin.toLowerCase()}`).innerHTML = EX_CARDS.filter(c => c.coin === coin).map(exchangeCardHtml).join('');
    });
    $('cards-bank').innerHTML = BANKS.map(bankCardHtml).join('');
    EX_CARDS.forEach(({ key }) => { $(`${key}-custom-fee`).value = state.exFee[key].custom; });
  }

  // ═════════════════════ 5. 費用 ═════════════════════

  function getExFeePct(key) {
    const f = state.exFee[key];
    if (f.mode === 'custom') return f.custom;
    const ex = EX_CARDS.find(c => c.key === key).ex;
    const m = ex.feeModes.find(x => x[0] === f.mode) || ex.feeModes[0];
    return m[2];
  }

  /** 目前選用的提領鏈 {chain, fee, auto} 或 null（賣出模式不適用） */
  function getWithdraw(key) {
    if (!isBuy()) return null;
    const { ex, coin } = EX_CARDS.find(c => c.key === key);
    const fees = state.withdrawMap[ex.id] && state.withdrawMap[ex.id][coin];
    return C.pickWithdraw(fees, state.withdraw[key]);
  }

  /** 套用銀行預設電匯費（切換模式／地區時呼叫，會清掉手動修改） */
  function applyBankPresets() {
    BANKS.forEach(b => {
      const p = b.dynamic ? {} : (isBuy() ? b.presets[state.region] : b.presets.sell);
      state.bankFee[b.id] = { twd: p.twd != null ? String(p.twd) : '', usd: p.usd != null ? String(p.usd) : '', pct: p.pct != null ? String(p.pct) : '', edited: false };
    });
  }

  /** 銀行在某個金額下的費用 {feeTwd, feeUsd, feePct, detail}；dynamic 且未手動修改時用標準費 */
  function getBankFee(b, amount, rate) {
    const f = state.bankFee[b.id];
    if (b.dynamic && !f.edited) {
      const std = C.standardBankFee(b.id, state.mode, amount, rate);
      if (std) return { feeTwd: std.twd, feeUsd: 0, feePct: 0, detail: std.detail, auto: true };
    }
    return { feeTwd: C.toNonNegative(f.twd), feeUsd: C.toNonNegative(f.usd), feePct: C.toNonNegative(f.pct), auto: false };
  }

  // ═════════════════════ 6. 計算 ═════════════════════

  /** 所有交易所卡片的計算結果 {key: {...}}；資料不足的項目值為 null */
  function computeExchanges() {
    const out = {};
    EX_CARDS.forEach(({ key, ex, coin }) => {
      const rate = quote(state.rates.ex[key]);
      const feePct = getExFeePct(key);
      const wd = getWithdraw(key);
      const r = C.exchangeNet({ mode: state.mode, amount: state.amount, rate, feePct, withdrawFee: wd ? wd.fee : 0 });
      out[key] = r && Object.assign(r, { key, rate, feePct, wd, coin, name: ex.name, unit: exUnit(coin), tag: '交易所' });
    });
    return out;
  }

  function computeBanks() {
    const out = {};
    BANKS.forEach(b => {
      const rate = quote(state.rates.bank[b.id]);
      const fee = getBankFee(b, state.amount, rate);
      const r = C.bankNet({ mode: state.mode, amount: state.amount, rate, ...fee });
      // r.fee = 換算後的總費用（數字）；feeCfg = 費用組成 {feeTwd, feeUsd, feePct, detail, auto}
      out[b.id] = r && Object.assign(r, { key: b.id, rate, feeCfg: fee, name: b.name, unit: bankUnit(), tag: '銀行' });
    });
    return out;
  }

  function refMid() {
    return C.referenceMid(BANKS.map(b => state.rates.bank[b.id]));
  }

  // ═════════════════════ 7. 渲染 ═════════════════════

  function showRate(id, rate) {
    const val = $(`${id}-rate`);
    if (!val) return;
    $(`${id}-rate-skel`).hidden = true;
    val.hidden = false; $(`${id}-rate-unit`).hidden = false;
    val.textContent = rate ? rate.toFixed(3) : '--';
    val.classList.toggle('muted', !rate);
  }

  function showStatus(id, ok, msg) {
    const dot = $(`${id}-dot`); if (dot) dot.className = 'status-dot ' + (ok ? 'live' : 'error');
    const st = $(`${id}-status`);
    if (st) { st.textContent = ok ? '即時' : '無法取得'; st.title = msg || ''; }
  }

  /** 結果數字：null 顯示 ---、負數紅色 */
  function showNet(id, net, unit) {
    const el = $(`${id}-net`);
    if (!el) return;
    if (net == null) { el.textContent = '---'; el.classList.add('loading'); el.classList.remove('neg'); return; }
    el.textContent = fmt(net, decimalsFor(unit));
    el.classList.remove('loading');
    el.classList.toggle('neg', net <= 0);
  }

  /** 卡片 BEST／差額（同一群內比較，只有 net>0 的參與） */
  function showDiffs(results, bestLabel) {
    const ranked = C.rankByNet(Object.values(results).filter(Boolean));
    const byKey = Object.fromEntries(ranked.map(r => [r.key, r]));
    Object.keys(results).forEach(key => {
      const card = $(`card-${key}`), diffEl = $(`${key}-diff`);
      const r = byKey[key];
      card.classList.toggle('best', !!(r && r.isBest));
      if (!r) { diffEl.textContent = ''; diffEl.className = 'result-diff'; return; }
      if (r.net <= 0) { diffEl.textContent = '▼ 不足支付手續費'; diffEl.className = 'result-diff negative'; }
      else if (r.isBest) { diffEl.textContent = bestLabel; diffEl.className = 'result-diff positive'; }
      else if (r.diff != null) {
        const d = r.unit === 'TWD' ? 0 : (r.tag === '銀行' ? 2 : 4);
        diffEl.textContent = `${fmt(r.diff, d)} ${r.unit} (${r.diffPct.toFixed(2)}%)`;
        diffEl.className = 'result-diff negative';
      } else { diffEl.textContent = ''; diffEl.className = 'result-diff'; }
    });
  }

  function renderExchangeCards(results, ref) {
    EX_CARDS.forEach(({ key, coin }) => {
      const q = state.rates.ex[key];
      const rate = quote(q);
      if (state.loaded && rate) showRate(key, rate);
      setText(`${key}-fee-display`, getExFeePct(key).toFixed(2) + '%');
      const mode = state.exFee[key].mode;
      $(`card-${key}`).querySelectorAll('[data-action="fee-mode"]').forEach(btn => btn.classList.toggle('active', btn.dataset.mode === mode));
      $(`${key}-custom-row`).classList.toggle('show', mode === 'custom');
      renderWithdrawSelect(key);

      const prem = C.premiumPct(rate, ref);
      setText(`${key}-premium`, prem == null ? '' : `對美元溢價 ${signed(prem)}%`);

      setText(`${key}-result-label`, isBuy() ? '費後收到' : '換得台幣');
      setText(`${key}-result-unit`, exUnit(coin));
      const r = results[key];
      showNet(key, r ? r.net : null, exUnit(coin));
      let note = '';
      if (r) {
        const unit = exUnit(coin);
        note = r.tradeFee > 0 ? `交易費 ${fmt(r.tradeFee, unit === 'TWD' ? 0 : 4)} ${unit}（${r.feePct.toFixed(2)}%）` : '無交易手續費 ✓';
        if (r.wd) note += ` ＋ 提領 ${r.wd.fee} ${coin}（${r.wd.chain}）`;
      }
      setText(`${key}-fee-note`, note);
    });
    COINS.forEach(coin => {
      const group = {};
      EX_CARDS.filter(c => c.coin === coin).forEach(({ key }) => { group[key] = results[key]; });
      showDiffs(group, '▲ 最優惠');
    });
  }

  function renderWithdrawSelect(key) {
    const sel = $(`${key}-wd`);
    const { ex, coin } = EX_CARDS.find(c => c.key === key);
    const fees = state.withdrawMap[ex.id] && state.withdrawMap[ex.id][coin];
    if (!fees) { sel.innerHTML = '<option>載入中…</option>'; sel.disabled = true; return; }
    const auto = C.pickWithdraw(fees, 'auto');
    const chosen = C.pickWithdraw(fees, state.withdraw[key]);
    const value = chosen.auto ? 'auto' : chosen.chain;   // 舊設定的鏈不存在時顯示為自動
    sel.disabled = false;
    sel.innerHTML = `<option value="auto">自動最低（${esc(auto.chain)} ${auto.fee}）</option>` +
      C.sortedChains(fees).map(c => `<option value="${esc(c)}">${esc(c)} · ${fees[c]} ${coin}</option>`).join('');
    sel.value = value;
  }

  function renderBankCards(results) {
    BANKS.forEach(b => {
      const rate = quote(state.rates.bank[b.id]);
      if (state.loaded && rate) showRate(b.id, rate);
      setText(`${b.id}-rate-label`, isBuy() ? '銀行賣出' : '銀行買入');
      setText(`${b.id}-result-label`, isBuy() ? '換得 USD' : '換得 TWD');
      setText(`${b.id}-result-unit`, `${bankUnit()}（扣除費用後）`);

      // 輸入框同步：動態標準費未手動修改時顯示自動算出的 TWD 費用
      const f = state.bankFee[b.id];
      const fee = getBankFee(b, state.amount, rate);
      ['twd', 'usd', 'pct'].forEach(field => {
        const el = $(`${b.id}-fee-${field}`);
        if (!el || document.activeElement === el) return;
        el.value = fee.auto ? (field === 'twd' ? fee.feeTwd : '') : f[field];
      });

      const r = results[b.id];
      showNet(b.id, r ? r.net : null, bankUnit());
      setText(`${b.id}-fee-note`, r ? bankFeeNote(r) : '');
    });
    showDiffs(results, '▲ 銀行最划算');
  }

  function bankFeeNote(r) {
    const { feeCfg: fee, rate } = r;
    let note;
    if (fee.auto) note = isBuy() ? `${fee.detail}（約 ${fmt(fee.feeTwd / rate, 2)} USD）` : fee.detail;
    else if (fee.feeTwd === 0 && fee.feeUsd === 0 && fee.feePct === 0) note = isBuy() ? '免電匯手續費 ✓' : '免匯入手續費 ✓';
    else {
      const parts = [];
      if (fee.feePct) parts.push(`${fee.feePct}%`);
      if (fee.feeTwd) parts.push(`${fmt(fee.feeTwd, 0)} TWD`);
      if (fee.feeUsd) parts.push(`${fmt(fee.feeUsd, 2)} USD`);
      note = `${isBuy() ? '電匯' : '匯入'}手續費 ${parts.join(' + ')}（合計約 ${fmt(r.fee, isBuy() ? 2 : 0)} ${bankUnit()}）`;
    }
    return r.net <= 0 ? `${note} · 手續費高於換匯金額` : note;
  }

  /** 成本拆解（展開列內容） */
  function breakdownHtml(e, ref) {
    const unit = e.unit, d = decimalsFor(unit) === 0 ? 0 : 4;
    const items = [];
    const b = C.costBreakdown({ mode: state.mode, amount: state.amount, ref, gross: e.gross, net: e.net });
    if (b) items.push(`匯率價差 <b>${fmt(b.spread, d)}</b>`);
    if (e.tag === '交易所') {
      items.push(`交易費 <b>${fmt(e.tradeFee, d)}</b>（${e.feePct.toFixed(2)}%）`);
      if (e.wd) items.push(`提領費 <b>${e.wd.fee}</b>（${esc(e.wd.chain)}${e.wd.auto ? '，自動最低' : ''}）`);
    } else {
      items.push(`電匯費 <b>${fmt(e.fee, d)}</b>`);
    }
    let html = `<div class="bd-items">${items.join('<span class="bd-sep">·</span>')}</div>`;
    if (b) {
      html += `<div class="bd-total">總成本 <b>${fmt(b.totalCost, d)} ${unit}</b>（${b.costPct.toFixed(2)}%）` +
        (b.effectiveRate ? `<span class="bd-sep">·</span>實際匯率 <b>${b.effectiveRate.toFixed(3)}</b> TWD` : '') + '</div>';
      html += `<div class="bd-note">以美元參考中價 ${ref.toFixed(3)} 為基準，USDT／USDC 視為 1 USD；單位 ${unit}</div>`;
    } else {
      html += '<div class="bd-note">銀行報價不足，無法計算匯率價差</div>';
    }
    return html;
  }

  function renderSummary(exResults, bankResults, ref) {
    COINS.forEach(coin => {
      const rowsEl = $(`summaryRows-${coin.toLowerCase()}`);
      const box = $(`summary-${coin.toLowerCase()}`);
      if (!(state.amount > 0)) {
        box.classList.add('show');
        rowsEl.innerHTML = '<div class="summary-empty">請輸入大於 0 的金額</div>';
        return;
      }
      let entries = [];
      if (state.filter !== 'bank') entries = entries.concat(EX_CARDS.filter(c => c.coin === coin).map(c => exResults[c.key]));
      if (state.filter !== 'exchange') entries = entries.concat(BANKS.map(b => bankResults[b.id]));
      const ranked = C.rankByNet(entries.filter(Boolean));
      box.classList.toggle('show', ranked.length > 0);
      const medals = ['🥇', '🥈', '🥉'];
      rowsEl.innerHTML = ranked.map((e, i) => {
        const neg = e.net <= 0;
        const badge = neg ? '⚠️' : (medals[i] || i + 1);
        const rateTag = e.tag === '銀行' ? (isBuy() ? '銀行賣出' : '銀行買入') : '成交價';
        const wdTxt = e.wd ? ` · 含提領 ${esc(e.wd.chain)} ${e.wd.fee} ${coin}` : '';
        return `
        <details class="summary-item">
          <summary class="summary-row">
            <div class="summary-left">
              <span class="summary-medal">${badge}</span>
              <span class="summary-name">${esc(e.name)}</span>
              <span class="summary-tag ${e.tag === '銀行' ? 'bank' : 'exchange'}">${e.tag}</span>
            </div>
            <div class="summary-right">
              <div class="summary-usdt${neg ? ' neg' : ''}">${fmt(e.net, decimalsFor(e.unit))} ${e.unit}</div>
              <div class="summary-rate">@ ${e.rate.toFixed(3)} (${rateTag}) · 費後淨額${wdTxt}${neg ? ' · 不足支付手續費' : ''}</div>
            </div>
          </summary>
          <div class="summary-detail">${breakdownHtml(e, ref)}</div>
        </details>`;
      }).join('');
    });
  }

  function renderRefStrip(ref) {
    const el = $('ref-strip');
    if (!ref) { el.textContent = ''; return; }
    const n = BANKS.filter(b => { const q = state.rates.bank[b.id]; return q && q.buy > 0 && q.sell > 0; }).length;
    const prem = coin => EXCHANGES.map(ex => {
      const p = C.premiumPct(quote(state.rates.ex[exKey(ex.id, coin)]), ref);
      return p == null ? '' : `${ex.short} <b class="${p >= 0 ? 'pos' : 'negv'}">${signed(p)}%</b>`;
    }).filter(Boolean).join(' / ');
    el.innerHTML = `💵 美元參考中價 <b>${ref.toFixed(3)}</b>（${n} 家銀行中位數）` +
      COINS.map(c => `<span class="ref-group">${c} 溢價：${prem(c) || '—'}</span>`).join('');
  }

  function renderReverse() {
    const target = C.toNonNegative(state.revTarget);
    const coin = state.revCoin;
    setText('rev-label', isBuy() ? '想拿到' : '想換得');
    setText('rev-unit', isBuy() ? `${coin}（銀行以 USD 計）` : 'TWD');
    $('rev-coin').value = coin;
    const out = $('rev-result');
    if (!target) { out.innerHTML = '<div class="summary-empty">輸入目標數量，計算各家需要投入多少（含交易費、提領費、電匯費）</div>'; return; }
    const rows = [];
    EXCHANGES.forEach(ex => {
      const key = exKey(ex.id, coin);
      const rate = quote(state.rates.ex[key]);
      const wd = getWithdraw(key);
      const need = C.exchangeRequired({ mode: state.mode, target, rate, feePct: getExFeePct(key), withdrawFee: wd ? wd.fee : 0 });
      if (need) rows.push({ name: ex.name, tag: '交易所', need, extra: wd ? `含提領 ${wd.chain} ${wd.fee}` : '' });
    });
    BANKS.forEach(b => {
      const rate = quote(state.rates.bank[b.id]);
      const need = C.bankRequired({ mode: state.mode, target, rate, feeFn: amt => getBankFee(b, amt, rate) });
      if (need) rows.push({ name: b.name, tag: '銀行', need, extra: '' });
    });
    rows.sort((a, b) => a.need - b.need);
    const unit = isBuy() ? 'TWD' : coin + '／USD';
    out.innerHTML = rows.map((r, i) => `
      <div class="summary-row">
        <div class="summary-left"><span class="summary-medal">${['🥇', '🥈', '🥉'][i] || i + 1}</span>
          <span class="summary-name">${esc(r.name)}</span>
          <span class="summary-tag ${r.tag === '銀行' ? 'bank' : 'exchange'}">${r.tag}</span></div>
        <div class="summary-right"><div class="summary-usdt">${fmt(r.need, isBuy() ? 0 : 2)} ${unit}</div>
          <div class="summary-rate">需投入${r.extra ? ' · ' + esc(r.extra) : ''}</div></div>
      </div>`).join('') || '<div class="summary-empty">尚無報價</div>';
  }

  function renderModeTexts() {
    const buy = isBuy();
    document.body.classList.toggle('mode-sell', !buy);
    $('btn-buy-mode').classList.toggle('active', buy);
    $('btn-sell-mode').classList.toggle('active', !buy);
    setText('mode-title', buy ? 'TWD' : 'USDT/USDC');
    setText('mode-target', buy ? 'USDT/USDC' : 'TWD');
    setText('mode-subtitle', buy ? '實時匯率 · 手續費計算 · 最佳價格' : '賣出換取 TWD · 比較最佳價格');
    setText('input-label', buy ? '💰 輸入台幣金額' : '💵 輸入 USDT/USDC 數量');
    setText('input-currency-badge', buy ? 'TWD' : 'USDT');
    $('twdInput').placeholder = buy ? '輸入金額' : '輸入 crypto 數量';
    setText('usdt-section-title', buy ? '📊 USDT 到價匯率' : '📈 USDT 收購價格');
    setText('usdc-section-title', buy ? '📊 USDC 到價匯率' : '📈 USDC 收購價格');
    setText('bank-section-title', buy ? '🏦 USD 銀行匯率' : '🏦 USD 買入匯率');
    document.querySelectorAll('.card-pair[data-pair]').forEach(el => {
      const c = el.dataset.pair, sub = el.dataset.sub;
      el.textContent = (buy ? `${c}/TWD` : `TWD/${c}`) + (sub ? ` (${sub})` : '');
    });
    ['usa', 'other'].forEach(r => $(`btn-region-${r}`).classList.toggle('active', state.region === r));
    ['all', 'exchange', 'bank'].forEach(f => $(`btn-summary-filter-${f}`).classList.toggle('active', state.filter === f));
  }

  /** 重算並重繪所有區塊（每次狀態改變都呼叫） */
  function render() {
    renderModeTexts();
    const ex = computeExchanges();
    const bank = computeBanks();
    const ref = refMid();
    renderExchangeCards(ex, ref);
    renderBankCards(bank);
    renderRefStrip(ref);
    renderSummary(ex, bank, ref);
    renderReverse();
    saveSettings();
  }

  // ── 提領手續費排名表 ──
  function renderWithdrawRanking(data) {
    const medal = r => (r === 1 ? '🥇' : r === 2 ? '🥈' : r === 3 ? '🥉' : '#' + r);
    setText('withdraw-fee-updated', data && data.updated ? `（資料更新：${data.updated}）` : '');
    COINS.forEach(coin => {
      const el = $('wf-' + coin.toLowerCase());
      const d = data && data[coin];
      if (!d) { el.textContent = '無資料'; return; }
      let h = '<table class="wf-table"><thead><tr><th>名次</th><th>交易所</th><th>鏈</th><th class="num">手續費</th></tr></thead><tbody>';
      d.overall.forEach(r => {
        h += `<tr class="${r.rank === 1 ? 'wf-top' : ''}"><td>${medal(r.rank)}</td><td>${esc(r.provider)}</td><td>${esc(r.chain)}</td><td class="num">${r.fee} ${coin}</td></tr>`;
      });
      h += '</tbody></table><div class="summary-title wf-sub">各鏈最便宜交易所</div><div class="wf-chains">';
      Object.entries(d.by_chain).forEach(([chain, list]) => {
        const best = list.filter(x => x.rank === 1).map(x => esc(x.provider)).join(' / ');
        h += `<span class="wf-chip">${esc(chain)}：<b>${best}</b> ${list[0].fee}${list.length > 1 ? '' : '（僅此家）'}</span>`;
      });
      el.innerHTML = h + '</div>';
    });
  }

  // ═════════════════════ 8. 抓資料 ═════════════════════

  function setUpdateTime(status, fetchedAt, failed = 0, total = 0) {
    const el = $('updateTime');
    if (status === 'loading') { el.innerHTML = '<span class="dot loading"></span>正在更新匯率...'; return; }
    if (status === 'error') { el.innerHTML = '<span class="dot error"></span>更新失敗，將於下次自動重試'; return; }
    const t = d => d.toLocaleTimeString('zh-TW', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    const src = fetchedAt ? new Date(fetchedAt) : null;
    const dot = failed === 0 ? 'live' : (failed >= total ? 'error' : 'loading');
    el.innerHTML = `<span class="dot ${dot}"></span>最後更新 ${t(new Date())}` +
      (src && !isNaN(src) ? ` · 報價時間 ${t(src)}` : '') +
      (failed ? ` · ⚠️ ${failed}/${total} 個來源無法取得` : '') + ' · 每 1 分鐘自動更新';
  }

  function applyRates(data) {
    const errors = data.errors || {};
    const exSeen = new Set(), bankSeen = new Set();
    COINS.forEach(coin => (data[coin] || []).forEach(item => {
      const ex = item && EX_BY_PROVIDER[item.provider];
      if (!ex) return;
      const key = exKey(ex.id, coin);
      state.rates.ex[key] = { buy: item.buy, sell: item.sell };
      exSeen.add(key);
    }));
    (data.USD_BANK || []).forEach(item => {
      const b = item && BANK_BY_PROVIDER[item.provider];
      if (!b) return;
      state.rates.bank[b.id] = { buy: item.buy, sell: item.sell };
      bankSeen.add(b.id);
    });
    // 狀態燈：本次有資料 → 即時；沒有 → 顯示錯誤（保留上一次的報價繼續計算）
    EX_CARDS.forEach(({ key, ex }) => {
      if (exSeen.has(key)) showStatus(key, true);
      else { showStatus(key, false, errors[ex.provider]); if (!state.rates.ex[key]) showRate(key, null); }
    });
    BANKS.forEach(b => {
      if (bankSeen.has(b.id)) showStatus(b.id, true);
      else {
        const msg = b.providers.map(p => errors[p]).find(Boolean);
        showStatus(b.id, false, msg);
        if (!state.rates.bank[b.id]) showRate(b.id, null);
      }
    });
    if (data.WITHDRAW_FEES) {
      state.withdrawMap = C.buildWithdrawFeeMap(data.WITHDRAW_FEES, PROVIDER_TO_EXID);
      renderWithdrawRanking(data.WITHDRAW_FEES);
    }
  }

  let fetching = false;
  async function fetchAllRates(force = false) {
    if (fetching) return;
    fetching = true;
    $('refreshBtn').classList.add('spin');
    setUpdateTime('loading');
    try {
      const res = await fetch('/api/rates' + (force ? '?refresh=1' : ''));
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const data = await res.json();
      applyRates(data);
      state.loaded = true;
      state.lastFetch = Date.now();
      const failed = Object.keys(data.errors || {}).length;
      setUpdateTime('done', data.fetched_at, failed, EXCHANGES.length + BANKS.length);
      render();
    } catch (err) {
      console.error('取得匯率失敗:', err);
      setUpdateTime('error');
      if (!state.loaded) {
        EX_CARDS.forEach(({ key }) => { showStatus(key, false, String(err)); showRate(key, null); });
        BANKS.forEach(b => { showStatus(b.id, false, String(err)); showRate(b.id, null); });
        ['wf-usdt', 'wf-usdc'].forEach(id => setText(id, '載入失敗'));
      }
    } finally {
      fetching = false;
      $('refreshBtn').classList.remove('spin');
    }
  }

  // ═════════════════════ 9. 事件 ═════════════════════

  function setMode(mode) {
    state.mode = mode;
    applyBankPresets();
    $('twdInput').value = state.amount;
    render();
  }

  function onAmountChange(v) {
    state.amount = parseFloat(v) || 0;
    render();
  }

  function bindEvents() {
    const input = $('twdInput');
    input.addEventListener('input', () => onAmountChange(input.value));

    document.addEventListener('click', e => {
      const t = e.target.closest('[data-action]');
      if (!t) return;
      switch (t.dataset.action) {
        case 'mode': setMode(t.dataset.mode); break;
        case 'preset': input.value = t.dataset.value; onAmountChange(t.dataset.value); break;
        case 'region': state.region = t.dataset.region; if (isBuy()) applyBankPresets(); render(); break;
        case 'filter': state.filter = t.dataset.filter; render(); break;
        case 'refresh': fetchAllRates(true); break;
        case 'fee-mode': state.exFee[t.dataset.key].mode = t.dataset.mode; render(); break;
        default: break;
      }
    });

    document.addEventListener('input', e => {
      const t = e.target;
      if (t.dataset.action === 'custom-fee') {
        const v = C.clamp(C.toNonNegative(t.value), 0, CUSTOM_FEE_MAX);
        state.exFee[t.dataset.key].custom = v;
        render();
      } else if (t.dataset.action === 'bank-fee') {
        const f = state.bankFee[t.dataset.id];
        const b = BANKS.find(x => x.id === t.dataset.id);
        f.edited = true;
        f[t.dataset.field] = t.value;
        // 卡片提示「輸入其中一項即可」：輸入某一項就清掉其他項，避免重複計費
        if (t.value !== '') ['twd', 'usd', 'pct'].filter(k => k !== t.dataset.field).forEach(k => { f[k] = ''; });
        // 動態費率銀行全部清空 → 恢復依金額自動計算（不把空白當成免費）
        if (b.dynamic && !f.twd && !f.usd && !f.pct) f.edited = false;
        render();
      } else if (t.id === 'rev-target') {
        state.revTarget = t.value; render();
      }
    });

    document.addEventListener('change', e => {
      const t = e.target;
      if (t.dataset.action === 'withdraw') { state.withdraw[t.dataset.key] = t.value; render(); }
      else if (t.dataset.action === 'custom-fee') { t.value = state.exFee[t.dataset.key].custom; }  // 顯示被限制後的值
      else if (t.id === 'rev-coin') { state.revCoin = t.value; render(); }
    });

    // 分頁在背景時不自動更新；回到前景若已過期就立刻更新
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && Date.now() - state.lastFetch > REFRESH_MS) fetchAllRates();
    });
    setInterval(() => { if (!document.hidden) fetchAllRates(); }, REFRESH_MS);
  }

  // ═════════════════════ 10. 啟動 ═════════════════════

  function init() {
    loadSettings();
    buildCards();
    applyBankPresets();
    $('twdInput').value = state.amount;
    $('rev-target').value = state.revTarget;
    bindEvents();
    render();
    fetchAllRates();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
