// 前端純計算測試：node --test tests/
const test = require('node:test');
const assert = require('node:assert/strict');
const C = require('../static/calc.js');

const near = (a, b, eps = 1e-9) => assert.ok(Math.abs(a - b) < eps, `${a} ≈ ${b}`);

test('exchangeNet 買入：扣交易費 % 再扣提領費（幣）', () => {
  const r = C.exchangeNet({ mode: 'buy', amount: 3200, rate: 32, feePct: 0.4, withdrawFee: 0.02 });
  near(r.gross, 100);
  near(r.tradeFee, 0.4);
  near(r.net, 100 - 0.4 - 0.02);
});

test('exchangeNet 賣出：不扣提領費', () => {
  const r = C.exchangeNet({ mode: 'sell', amount: 100, rate: 32, feePct: 0.16, withdrawFee: 3 });
  near(r.gross, 3200);
  assert.equal(r.withdrawFee, 0);
  near(r.net, 3200 * (1 - 0.0016));
});

test('exchangeNet 金額或匯率無效回 null', () => {
  assert.equal(C.exchangeNet({ mode: 'buy', amount: 0, rate: 32, feePct: 0 }), null);
  assert.equal(C.exchangeNet({ mode: 'buy', amount: -5, rate: 32, feePct: 0 }), null);
  assert.equal(C.exchangeNet({ mode: 'buy', amount: 100, rate: null, feePct: 0 }), null);
});

test('bankNet 買入：TWD、USD、% 費用都換算成 USD', () => {
  const r = C.bankNet({ mode: 'buy', amount: 32000, rate: 32, feeTwd: 320, feeUsd: 5, feePct: 1 });
  near(r.gross, 1000);
  near(r.fee, 5 + 10 + 10);
  near(r.net, 975);
});

test('bankNet 賣出：費用換算成 TWD', () => {
  const r = C.bankNet({ mode: 'sell', amount: 1000, rate: 32, feeTwd: 200, feeUsd: 1 });
  near(r.net, 32000 - 200 - 32);
});

test('standardBankFee 中信級距、臺銀 0.05% 上下限', () => {
  assert.equal(C.standardBankFee('ctbc', 'buy', 1000000).twd, 600);
  assert.equal(C.standardBankFee('ctbc', 'buy', 1000001).twd, 700);
  assert.equal(C.standardBankFee('ctbc', 'buy', 3500000).twd, 900);
  assert.equal(C.standardBankFee('bot', 'buy', 10000).twd, 120 + 300);     // 下限 120
  assert.equal(C.standardBankFee('bot', 'buy', 5000000).twd, 800 + 300);   // 上限 800
  assert.equal(C.standardBankFee('bot', 'sell', 100, 32).twd, 200);       // 匯入下限 200
  assert.equal(C.standardBankFee('linebank', 'buy', 10000), null);
});

test('rankByNet：負值排最後且不當最佳；差額相對最佳', () => {
  const r = C.rankByNet([{ key: 'a', net: 90 }, { key: 'b', net: -3 }, { key: 'c', net: 100 }]);
  assert.deepEqual(r.map(x => x.key), ['c', 'a', 'b']);
  assert.equal(r[0].isBest, true);
  near(r[1].diff, -10);
  near(r[1].diffPct, -10);
  assert.equal(r[2].diff, null);
});

test('rankByNet：全部 <=0 時沒有最佳，也不會出現 Infinity', () => {
  const r = C.rankByNet([{ key: 'a', net: -1 }, { key: 'b', net: 0 }]);
  assert.ok(r.every(x => !x.isBest && x.diffPct === null));
});

test('pickWithdraw：auto 取最低、指定鏈、舊鏈名退回自動、不吃原型屬性', () => {
  const fees = { ERC20: 1.5, BNB: 0.02, Polygon: 0.1, AVAX: 0.02 };
  assert.deepEqual(C.pickWithdraw(fees, 'auto'), { chain: 'AVAX', fee: 0.02, auto: true }); // 同費依鏈名
  assert.deepEqual(C.pickWithdraw(fees, 'Polygon'), { chain: 'Polygon', fee: 0.1, auto: false });
  assert.equal(C.pickWithdraw(fees, 'TRON').auto, true);
  assert.equal(C.pickWithdraw(fees, 'constructor').auto, true);
  assert.equal(C.pickWithdraw({}, 'auto'), null);
  assert.equal(C.pickWithdraw(undefined, 'auto'), null);
});

test('buildWithdrawFeeMap：後端名稱對應卡片 id', () => {
  const m = C.buildWithdrawFeeMap({
    USDT: { overall: [{ provider: 'MAX', chain: 'AVAX', fee: 0 }, { provider: 'HOYABIT', chain: 'BNB', fee: 0.02 }] },
    USDC: { overall: [{ provider: 'Unknown', chain: 'X', fee: 1 }] },
    updated: '2026-12-05',
  }, { MAX: 'max', HOYABIT: 'hoya' });
  assert.deepEqual(m, { max: { USDT: { AVAX: 0 } }, hoya: { USDT: { BNB: 0.02 } } });
});

test('referenceMid 取銀行中價中位數；premiumPct', () => {
  near(C.referenceMid([{ buy: 31.9, sell: 32.1 }, { buy: 31.8, sell: 32.0 }, { buy: 32.0, sell: 32.2 }, null]), 32.0);
  near(C.referenceMid([{ buy: 31, sell: 33 }, { buy: 33, sell: 35 }]), 33);
  assert.equal(C.referenceMid([]), null);
  near(C.premiumPct(32.32, 32), 1);
});

test('costBreakdown：價差＋費用＝總成本', () => {
  const ex = C.exchangeNet({ mode: 'buy', amount: 32320, rate: 32.32, feePct: 0.16, withdrawFee: 0.02 });
  const b = C.costBreakdown({ mode: 'buy', amount: 32320, ref: 32, gross: ex.gross, net: ex.net });
  near(b.ideal, 1010);
  near(b.spread, 10);
  near(b.spread + b.fees, b.totalCost);
  near(b.effectiveRate, 32320 / ex.net);
});

test('exchangeRequired 是 exchangeNet 的反函數', () => {
  ['buy', 'sell'].forEach(mode => {
    const need = C.exchangeRequired({ mode, target: 1000, rate: 32.1, feePct: 0.4, withdrawFee: 0.1 });
    const r = C.exchangeNet({ mode, amount: need, rate: 32.1, feePct: 0.4, withdrawFee: 0.1 });
    near(r.net, 1000, 1e-6);
  });
  assert.equal(C.exchangeRequired({ mode: 'buy', target: 1, rate: 32, feePct: 100 }), null);
});

test('bankRequired 是 bankNet 的反函數（含依金額變動的級距費）', () => {
  const rate = 32;
  const feeFn = amt => ({ feeTwd: C.standardBankFee('ctbc', 'buy', amt, rate).twd });
  const target = 31250; // 約 100 萬台幣，會跨過 600→700 的級距
  const need = C.bankRequired({ mode: 'buy', target, rate, feeFn });
  const r = C.bankNet({ mode: 'buy', amount: need, rate, ...feeFn(need) });
  near(r.net, target, 1e-6);
});

test('standardBankFee 賣回（匯入）各銀行', () => {
  assert.equal(C.standardBankFee('ctbc', 'sell', 1000, 32).twd, 400);
  assert.equal(C.standardBankFee('bot', 'sell', 100000, 32).twd, 800);   // 0.05% 上限
  assert.equal(C.standardBankFee('esun', 'sell', 10, 32).twd, 100);       // 下限 100
  assert.equal(C.standardBankFee('esun', 'sell', 10000, 32).twd, 160);    // 320000*0.05%
  assert.equal(C.standardBankFee('dbs', 'sell', 1000, 32).twd, 200);
  assert.equal(C.standardBankFee('hsbc', 'sell', 1000, 32).twd, 600);
});

test('bankRequired 賣回：是 bankNet 的反函數（費用依 TWD 金額變動）', () => {
  const rate = 32;
  const feeFn = amt => ({ feeTwd: C.standardBankFee('bot', 'sell', amt, rate).twd, feeUsd: 1 });
  const target = 500000;
  const need = C.bankRequired({ mode: 'sell', target, rate, feeFn });
  const r = C.bankNet({ mode: 'sell', amount: need, rate, ...feeFn(need) });
  near(r.net, target, 1e-6);
});

test('toNonNegative：空白、負數、NaN 都是 0', () => {
  assert.equal(C.toNonNegative(''), 0);
  assert.equal(C.toNonNegative('-3'), 0);
  assert.equal(C.toNonNegative('abc'), 0);
  assert.equal(C.toNonNegative('2.5'), 2.5);
});
