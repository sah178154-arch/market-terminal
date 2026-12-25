'use strict';
// Research panels: whales, heatmap, movers, strategy tester, SEC filings, DeFi, news, analysts.
const sourceLine = (r, extra = '') => `SOURCE ${r.source} | RECEIVED ${when(r.received)}${extra ? ' | ' + extra : ''}`;
const box = (id, ...kids) => { $(id).replaceChildren(...kids); return $(id); };
const src = text => el('div', text, 'src');
const note = text => el('p', text, 'note');
const pctCell = (n, d = 1) => td(n == null ? '--' : signed(n, d) + '%', tone(n));
function table(heads, rows, cls) {
  const t = el('table', null, cls), h = el('thead'), b = el('tbody');
  h.append(tr(...heads.map(x => el('th', x)))); b.append(...rows); t.append(h, b); return t;
}
function link(text, url) { const a = el('a', text); if (/^https:\/\//.test(url)) { a.href = url; a.target = '_blank'; a.rel = 'noopener noreferrer'; } return a; }
function picker(options, value, onPick) {
  const p = el('div', null, 'pick');
  for (const [k, name] of options) { const b = el('button', name); b.type = 'button'; b.setAttribute('aria-pressed', k === value); b.onclick = () => onPick(k); p.append(b); }
  return p;
}
const stale = r => { $('r-alert').hidden = !r.stale; if (r.stale) $('r-alert').textContent = `${r.stale} | SHOWING NUMBERS FROM ${when(r.received)}`; };
const openRow = r => async () => {
  let v = await resolve(r.id.startsWith('hl:') || r.id.startsWith('yahoo:') ? `${r.symbol} US` : `${r.symbol} CRYPTO`);
  if (r.id.startsWith('hl:') && v?.live?.id !== r.id) v = await resolve(`${r.symbol} LIVE`);   // only the future exists
  if (v) { selectTab(v.tab); show({ ...v, tf: view ? view.tf : '1h' }); } };
// Loads a page, ignores answers that arrive after the user has moved on, and always shows failures.
const turns = {};
async function load(id, key, get, paint) {
  const mine = turns[id] = (turns[id] || 0) + 1;
  if (!$(id).childElementCount || $(id).dataset.key !== key) { box(id, note('Loading. The first time can take a while.')); }
  $(id).dataset.key = key;
  try { const r = await get(); if (mine === turns[id]) { if ('p-' + page === id) stale(r); paint(r); } }
  catch (e) { if (mine === turns[id]) box(id, el('div', e.message, 'alert'), note('Nothing is shown because there is no real data to show. Open this tab again to retry.')); }
}
function lineChart(host, series, { percent = false, log = false, hours = false } = {}) {
  const c = LightweightCharts.createChart(host, {
    autoSize: true, layout: { background: { color: '#000' }, textColor: '#fff', fontFamily: 'Verdana, sans-serif', fontSize: 11 },
    grid: { vertLines: { color: '#1d2227' }, horzLines: { color: '#1d2227' } }, rightPriceScale: { borderColor: LINE, mode: log ? 1 : 0 }, timeScale: { borderColor: LINE, minBarSpacing: 0.02, timeVisible: hours },
    localization: { priceFormatter: percent ? v => signed((v - 1) * 100, Math.abs(v - 1) >= 10 ? 0 : 1) + '%' : v => usd(v) },
  });
  for (const s of series) c.addSeries(s.fill ? LightweightCharts.AreaSeries : LightweightCharts.LineSeries,
    s.fill ? { lineColor: s.color, lineWidth: 2, topColor: '#1b2a78', bottomColor: '#1b2a7833', priceLineVisible: false } : { color: s.color, lineWidth: 2, priceLineVisible: false }).setData(s.data);
  c.timeScale().fitContent();
  return c;
}
let charts = {};
function plot(id, series, opts) { charts[id]?.remove(); const p = el('div', null, 'plot'), h = el('div'); p.append(h); queueMicrotask(() => { charts[id] = lineChart(h, series, opts); }); return p; }
function dropChart(id) { charts[id]?.remove(); delete charts[id]; }

// ---------- 2) whales: the full stream in a Perspective table
let whaleTable = null, whaleLoading = null, whaleQueue = [];
const whaleRow = w => ({ time: w.time, coin: ticker(w.id), side: w.side.toUpperCase(), price: w.price, amount: w.amount, value: w.value, source: sourceOf(w.id) });
async function openWhales() {
  $('whale-size').textContent = `Every trade over $${whaleMin.toLocaleString('en-US')} since this terminal started. Click a column to sort. Change the size with WHALE 100000 in the command line.`;
  if (whaleTable) return;
  if (whaleLoading) return whaleLoading;
  whaleLoading = (async () => {
    const base = '/lib/perspective/';
    const { default: perspective } = await import(base + 'client/dist/cdn/perspective.js');
    await import(base + 'viewer/dist/cdn/perspective-viewer.js');
    await import(base + 'viewer-datagrid/dist/cdn/perspective-viewer-datagrid.js');
    const css = el('link'); css.rel = 'stylesheet'; css.href = base + 'viewer/dist/css/pro-dark.css'; document.head.append(css);
    const worker = await perspective.worker();
    const t = await worker.table({ time: 'datetime', coin: 'string', side: 'string', price: 'float', amount: 'float', value: 'float', source: 'string' }, { limit: 20000 });
    await t.update(whaleList.filter(seen).map(whaleRow));
    const v = document.createElement('perspective-viewer'); $('whale-view').replaceChildren(v);
    await v.load(t);
    await v.restore({ plugin: 'Datagrid', theme: 'Pro Dark', title: 'Whale trades', settings: false, columns_config: { price: { number_format: { maximumFractionDigits: 8 } } }, columns: ['time', 'coin', 'side', 'price', 'amount', 'value', 'source'], sort: [['time', 'desc']] });
    whaleTable = t;
  })().catch(e => { whaleLoading = null; $('whale-view').replaceChildren(el('div', `The live table could not start: ${e.message}`, 'alert')); });
  return whaleLoading;
}
box('p-whale', Object.assign(el('p', '', 'note'), { id: 'whale-size' }), Object.assign(el('div'), { id: 'whale-view' }), Object.assign(src('SOURCE --'), { id: 'whale-src' }));
addEventListener('whales', e => { if (!e.detail.first) whaleQueue.push(...e.detail.rows); });
setInterval(() => {
  const rows = whaleQueue.filter(seen); if (whaleTable && rows.length) whaleTable.update(rows.map(whaleRow));
  whaleQueue = []; if (page === 'whale') { paintMarketState(); $('whale-src').textContent = $('wh-src').textContent; }
}, 1000);
addEventListener('whale-min', async () => { if (whaleTable) await whaleTable.replace(whaleList.filter(seen).map(whaleRow)); if (page === 'whale') openWhales(); });
addPage('whale', 'Whales', 'Large Trades, Live', { open: openWhales, changed() {} });

// ---------- 3) heatmap
let heatKind = store.get('heat-kind', 'live');
function squarify(items, x, y, w, h) {   // items sorted large to small
  const out = []; let rest = items, total = items.reduce((s, i) => s + i.area, 0); const scale = w * h / total;
  while (rest.length) {
    const side = Math.min(w, h); let row = [], sum = 0, worst = Infinity;
    for (const it of rest) {
      const a = it.area * scale, s = sum + a, big = Math.max(...row.map(r => r.a), a), small = Math.min(...row.map(r => r.a), a);
      const bad = Math.max(side * side * big / (s * s), s * s / (side * side * small));
      if (row.length && bad > worst) break;
      row.push({ it, a }); sum = s; worst = bad;
    }
    const thick = sum / side; let at = 0;
    for (const r of row) { const len = r.a / thick; out.push(w >= h ? { it: r.it, x, y: y + at, w: thick, h: len } : { it: r.it, x: x + at, y, w: len, h: thick }); at += len; }
    if (w >= h) { x += thick; w -= thick; } else { y += thick; h -= thick; }
    rest = rest.slice(row.length);
  }
  return out;
}
let heatData = null;
function paintHeat() {
  const host = $('heat'); if (!heatData || !host) return;
  const rows = heatData.data.slice(0, 50), W = host.clientWidth, H = host.clientHeight; if (!W || !H) return;
  const strong = heatKind === 'crypto' ? 8 : 3;
  // square root keeps the giants from hiding everyone else
  host.replaceChildren(...squarify(rows.map(r => ({ r, area: Math.sqrt(r.size) })), 0, 0, W, H).map(({ it: { r }, x, y, w, h }) => {
    const b = el('button'), k = Math.min(1, Math.abs(r.pct) / strong), light = 14 + k * 20;
    Object.assign(b.style, { left: `${x}px`, top: `${y}px`, width: `${w}px`, height: `${h}px`, background: r.pct >= 0 ? `hsl(140 ${40 + k * 40}% ${light}%)` : `hsl(4 ${40 + k * 40}% ${light}%)`, fontSize: `${Math.max(9, Math.min(17, w / 6, h / 3.2))}px` });
    if (w > 30 && h > 24) b.append(el('b', r.symbol), `${signed(r.pct, 1)}%`);
    b.title = `${r.name}: ${num(r.last, r.last < 1 ? 6 : 2)} ${r.currency}, ${signed(r.pct, 2)}%, ${heatKind === 'stocks' ? 'company value' : 'traded in 24h'} ${usd(r.size)}, price time ${when(r.time)}`;
    b.setAttribute('aria-label', b.title); b.onclick = openRow(r); return b;
  }));
}
function openHeat() {
  load('p-heat', heatKind, () => api('heatmap', { kind: heatKind }), r => {
    heatData = r;
    const rows = r.data.slice(0, 50), up = rows.filter(x => x.pct > 0).length, down = rows.filter(x => x.pct < 0).length, bar = el('div', null, 'breadth');
    const u = el('span', `${up} going up`, 'u'), d = el('span', `${down} going down`, 'd'); u.style.flex = Math.max(up, 8); d.style.flex = Math.max(down, 8); bar.append(u, d);
    box('p-heat', picker([['live', 'Live 24/7'], ['stocks', '50 biggest US stocks'], ['crypto', '50 most traded coins']], heatKind, k => { heatKind = k; store.set('heat-kind', k); openHeat(); }), bar,
      Object.assign(el('div'), { id: 'heat' }), src(sourceLine(r, heatKind !== 'stocks' ? 'SIZE = MONEY TRADED IN 24H, COLOR = 24H CHANGE' : `SIZE = COMPANY VALUE, COLOR = DAY CHANGE, PRICES FROM ${when(Math.max(...rows.map(x => x.time)))}`)));
    paintHeat();
  });
}
new ResizeObserver(() => { if (page === 'heat') paintHeat(); }).observe($('right'));
addPage('heat', 'Heatmap', 'Heatmap', { open: openHeat, changed() {} });

// ---------- 4) movers
let moveKind = store.get('move-kind', 'live');
const moveViews = [['live', 'Live 24/7'], ['stocks', 'Stocks, last session'], ['crypto', 'Coins'], ['panic', 'Market mood']], pickMove = () => picker(moveViews, moveKind, k => { moveKind = k; store.set('move-kind', k); openMovers(); });
function paintPanic(r) {
  const l = r.data.rows, up = l.filter(x => x.pct > 0).length, share = up / l.length * 100, edges = [-Infinity, -6, -4, -3, -2, -1, 0, 1, 2, 3, 4, 6, Infinity], names = ['<-6%', '-6', '-4', '-3', '-2', '-1', '0', '+1', '+2', '+3', '+4', '>6%'];
  const n = names.map((_, i) => l.filter(x => x.pct >= edges[i] && x.pct < edges[i + 1]).length), top = Math.max(...n), bars = el('div', null, 'spread');
  names.forEach((name, i) => { const c = el('div'), b = el('i', null, i < 6 ? 'd' : 'u'); b.style.height = `${n[i] / top * 100}%`; const h = el('div'); h.append(b); c.append(el('span', n[i]), h, el('span', name)); bars.append(c); });
  const best = l[0], worst = l.at(-1), sp = r.data.sp500;
  box('p-move', pickMove(), el('p', `${num(share, 0)}% of stocks are up`, 'verdict ' + (share >= 55 ? 'up' : share < 45 ? 'down' : '')), note(`${up} of ${l.length} stocks cost more than 24 hours ago.${sp == null ? '' : ` The S&P 500 future is ${sp >= 0 ? 'up' : 'down'} ${num(Math.abs(sp), 2)}%.`} Best: ${best.symbol} ${signed(best.pct, 1)}%. Worst: ${worst.symbol} ${signed(worst.pct, 1)}%.`), bars,
note(`${share >= 60 ? 'Most stocks are rising.' : share >= 45 ? 'Rising and falling stocks are about even.' : share >= 25 ? 'More stocks are falling than rising.' : 'Most stocks are falling.'} This only counts how many rise and fall. It is not advice.`), src(sourceLine(r, '24-HOUR CHANGE OF FUTURES THAT FOLLOW STOCKS')));
}
function openMovers() {
  if (moveKind === 'panic') return load('p-move', 'panic', () => api('breadth'), paintPanic);
  load('p-move', moveKind, () => api('movers', { kind: moveKind }), r => {
    const side = (name, rows) => table([name, 'Last', 'Change', moveKind === 'live' ? 'Value' : 'Volume'], rows.map(x => { const row = tr(td(''), td(num(x.last, x.last < 1 ? 6 : 2)), pctCell(x.pct, 2), td(moveKind === 'live' ? usd(x.volume) : short(x.volume))); const b = el('button', x.symbol); b.title = x.name; b.style.padding = 0; b.onclick = openRow(x); row.firstChild.append(b); return row; }));
    const both = el('div', null, 'split'); both.append(side('Top gainers', r.data.up), side('Top losers', r.data.down));
    const times = [...r.data.up, ...r.data.down].map(x => x.time).filter(Boolean);
    box('p-move', pickMove(), both,
      src(sourceLine(r, `${r.data.rule.toUpperCase()} | PRICES FROM ${times.length ? when(Math.max(...times)) : '--'}`)));
  });
}
addPage('move', 'Movers', 'Biggest Movers', { open: openMovers, changed() {} });

// ---------- 5) strategy tester
let rules = null, test = store.get('test', { rule: 'sma', params: {}, fee: 0.1, slip: 0.05, years: 0 });
async function openTest() {
  if (!rules) { try { rules = await api('backtest/rules'); } catch (e) { return box('p-test', el('div', e.message, 'alert')); } }
  if (!rules[test.rule]) test.rule = 'sma';
  const form = el('form', null, 'form'), rule = el('select');
  for (const [k, r] of Object.entries(rules)) { const o = el('option', r.name); o.value = k; rule.append(o); }
  rule.value = test.rule;
  const size = el('select'), daily = (test.tf || '1d') === '1d';
  for (const t of ['1d', '4h', '1h', '15m', '5m', '1m']) { const o = el('option', t.toUpperCase()); o.value = t; size.append(o); }
  size.value = test.tf || '1d'; const sizeL = el('label', 'Candles '); sizeL.append(size);
  const field = (name, value, min, max, step) => { const l = el('label', name + ' '), i = el('input'); Object.assign(i, { type: 'number', min, max, step, value }); l.append(i); return [l, i]; };
  const saved = test.params[test.rule], ps = rules[test.rule].params.map((p, i) => field(daily ? p.name : p.name.replace('days', 'candles'), saved?.[i] ?? p.value, p.min, p.max, 1));
  const [feeL, fee] = field('Fee %', test.fee, 0, 5, 0.01), [slipL, slip] = field('Slippage %', test.slip, 0, 5, 0.01), [yearsL, years] = field('Last years (0 = all)', test.years, 0, 60, 1);
  const ruleL = el('label', 'Rule '); ruleL.append(rule); const go = el('button', 'Run test');
  form.append(ruleL, sizeL, ...ps.map(p => p[0]), feeL, slipL, ...(daily ? [yearsL] : []), go);
  const keep = () => { test = { ...test, params: { ...test.params, [test.rule]: ps.map(p => +p[1].value) }, fee: +fee.value, slip: +slip.value, years: +years.value, tf: size.value }; store.set('test', test); };
  size.onchange = () => { keep(); openTest(); };
  rule.onchange = () => { keep(); test.rule = rule.value; store.set('test', test); openTest(); };
  const out = el('div'); out.id = 'test-out'; out.style.cssText = 'flex:1;display:flex;flex-direction:column;min-height:0';
  form.onsubmit = e => { e.preventDefault(); keep(); runTest(); };
  dropChart('test'); box('p-test', form, out); runTest();
}
async function runTest() {
  if (!view) return;
  const v = view, tf = test.tf || '1d', daily = tf === '1d', l = !daily && v.exchange === 'yahoo' && liveOf(v.id), id = l ? l.id : v.id, spec = rules[test.rule], params = test.params[test.rule] || spec.params.map(p => p.value);
  await load('test-out', id + tf, () => api('backtest', { id, tf, rule: test.rule, p: params.join(','), fee: test.fee, slip: test.slip, years: test.years }), r => {
    const row = (name, x) => tr(td(name), pctCell(x.return), pctCell(x.yearly), td(num(x.drop, 1) + '%', 'down'), td(x.trades), td(x.wins == null ? '--' : num(x.wins, 0) + '%'), td(num(x.time_in, 0) + '%'));
    const pts = c => c.map(([t, y]) => ({ time: t / 1000, value: y })), won = r.mine.return > r.hold.return;
    const text = `${view.symbol}: your rule made ${signed(r.mine.return, 1)}%, holding made ${signed(r.hold.return, 1)}%. ${won ? 'The rule won this period.' : 'Holding won this period.'} `
      + `Fees and slippage cost the rule ${num(r.cost, 1)} points. First half: rule ${signed(r.mine.first_half, 1)}%, holding ${signed(r.hold.first_half, 1)}%. Second half: rule ${signed(r.mine.second_half, 1)}%, holding ${signed(r.hold.second_half, 1)}%. `
      + (r.near ? `Slightly different settings gave ${signed(r.near[0], 1)}% to ${signed(r.near[1], 1)}%; a wide gap means the result may be luck.` : '');
    const key = el('div', null, 'key'); for (const [c, n] of [['#ffa028', 'Your rule'], ['#7cc7ff', 'Just holding']]) { const s = el('span'), i = el('i'); i.style.background = c; s.append(i, n); key.append(s); }
    const check = el('button', 'Check with freqtrade'), can = daily && ['binance', 'okx', 'bybit'].includes(v.exchange), said = el('span', !daily ? 'The freqtrade check works with daily candles only.' : can ? 'Runs the same rule in a second, separate program. Takes up to a minute.' : 'freqtrade only knows coins, so it cannot check a stock.'), second = el('div', null, 'form');
    check.type = 'button'; check.disabled = !can; second.append(check, said);
    check.onclick = async () => {
      check.disabled = true; said.textContent = 'freqtrade is running';
      try {
        const f = await api('backtest/freqtrade', { id: v.id, rule: test.rule, p: params.join(','), fee: test.fee, slip: test.slip, years: test.years }), a = f.mine, b = f.freqtrade;
        const ratio = (1 + b.return / 100) / (1 + a.return / 100), close = Math.abs(ratio - 1) < 0.05 && Math.abs(a.trades - b.trades) <= 1;
        said.textContent = `freqtrade: ${signed(b.return, 1)}% with ${b.trades} trades. This tester: ${signed(a.return, 1)}% with ${a.trades}. ${close ? 'The two programs agree.' : 'They differ, so treat this result with care.'} (${clockTime(f.at)})`;
      } catch (e) { said.textContent = e.message; }
      check.disabled = false;
    };
    dropChart('test');
    box('test-out', table(['Result after costs', 'Return', 'Per year', 'Worst fall', 'Trades', 'Winners', 'Time invested'], [row('Your rule', r.mine), row('Just holding', r.hold)]), note(text), second, key,
      plot('test', [{ color: '#7cc7ff', data: pts(r.hold.curve) }, { color: '#ffa028', data: pts(r.mine.curve) }], { percent: true, log: daily, hours: !daily }),
      src(`SOURCE ${r.source}, ${r.candles} ${daily ? 'daily' : tf.toUpperCase()} candles ${daily ? new Date(r.from).toISOString().slice(0, 10) : when(r.from)} TO ${daily ? new Date(r.to).toISOString().slice(0, 10) : when(r.to)}${r.adjusted ? ', dividends and splits included' : ''} | RECEIVED ${when(r.received)}`),
      note('Paper test. It decides at one close and trades at the next open. The past does not promise the future.' + (daily ? '' : ' A short period says little, and costs eat most rules that trade often.')));
  });
}
addPage('test', 'Tester', 'Strategy Against Holding', { open: openTest, changed: runTest });

// ---------- 6) SEC filings
let secTicker = null, secView = 'results';
const isStock = () => view && view.exchange === 'yahoo' && view.tab === 'stocks';
const secValue = (n, unit) => n == null ? '--' : /share/i.test(unit) ? num(n, 2) : short(n);
function openSec() {
  if (isStock()) secTicker = view.symbol; secTicker ??= 'NVDA';
  const paint = r => {
    const d = r.data, head = el('form', null, 'form'), i = el('input', null, 'text'); i.value = secTicker; i.setAttribute('aria-label', 'Ticker');
    head.append(i, el('button', 'Open')); head.onsubmit = e => { e.preventDefault(); if (i.value.trim()) { secTicker = i.value.trim().toUpperCase(); loadSec(); } };
    const views = picker([['results', 'Results'], ['insiders', 'Insider trades'], ['fund', 'Fund holdings (13F)']], secView, k => { secView = k; if (k === 'fund' && secTicker !== 'BRK-B') secTicker = 'BRK-B'; loadSec(); });
    if (r.error) return box('p-sec', head, views, el('div', r.error, 'alert'));
    if (secView === 'results') {
      const cell = p => p ? [td(secValue(p.value, p.unit)), td(secValue(p.before, p.unit)), pctCell(p.pct)] : [td('--'), td('--'), td('--')];
      const q = d.table.find(x => x.quarter)?.quarter, y = d.table.find(x => x.year)?.year, main = (q || y), old = main && Date.now() - new Date(main.end) > 400 * 864e5;
      const parts = [head, views, el('h2', `${d.name}  (${main ? main.unit.replace(/ per share|\/shares/, '') : 'no numbers'})`)];
      if (old) parts.push(el('div', `The newest numbers in the SEC data file end ${main.end}. Newer filings may exist: use the links below.`, 'warn'));
      if (!d.table.length) parts.push(note('The SEC data file has no results for this company. Funds and some foreign companies do not report them.'));
      else {
        const t = table(['', q ? `Quarter to ${q.end}` : 'Quarter', 'Year before', 'Change', y ? `Year to ${y.end}` : 'Year', 'Year before', 'Change'], d.table.map(x => tr(td(x.name), ...cell(x.quarter), ...cell(x.year))));
        const from = el('p', 'Numbers taken from: ', 'note');
        const used = new Map(); for (const x of d.table) for (const p of [x.quarter, x.year]) if (p && d.links[p.accession]) used.set(p.accession, p);
        for (const [a, p] of used) from.append(link(`${p.form} filed ${p.filed}`, d.links[a]), '  ');
        const scroll = el('div'); scroll.style.overflowX = 'auto'; scroll.append(t); parts.push(scroll, from);
      }
      parts.push(table(['Newest filings', 'Filed', ''], d.recent.map(f => { const c = td(''); c.append(link('Open on sec.gov', f.url)); return tr(td(f.form), td(f.filed), c); })));
      box('p-sec', ...parts, src(sourceLine(r)));
    } else if (secView === 'insiders') {
      const rows = d.map(x => { const c = td(''); c.append(link(x.filed, x.url)); if (x.unreadable) { const m = td(`Could not read this filing (${x.unreadable})`); m.colSpan = 5; return tr(m, c); } const w = td(x.who); w.title = x.role || ''; return tr(w, td(x.kind + (x.planned ? ' (planned)' : ''), x.kind === 'BUY' ? 'up' : 'down'), td(short(x.shares)), td(num(x.price, 2)), td(usd(x.value)), c); });
      box('p-sec', head, views, el('h2', `${secTicker}: open-market buys and sells by insiders, from the 10 newest Form 4 filings`), rows.length ? table(['Insider', 'Trade', 'Shares', 'Price', 'Value', 'Filed'], rows) : note('No open-market buys or sells in the 10 newest filings. Grants and tax withholding are left out.'), note('"Planned" means the trade was scheduled in advance under a 10b5-1 plan.'), src(sourceLine(r)));
    } else {
      const l = el('p', 'Filing: ', 'note'); l.append(link(`13F filed ${d.filed}`, d.url));
      box('p-sec', head, views, el('h2', `${d.name}: ${usd(d.total)} in ${d.count} holdings on ${d.period}`), table(['Top 25 holdings', 'Ticker', 'Shares', 'Value', 'Share of total'], d.rows.map(x => tr(td(x.name + (x.kind ? ` (${x.kind})` : '')), td(x.ticker || '--'), td(short(x.shares)), td(usd(x.value)), td(num(x.value / d.total * 100, 1) + '%')))), l,
        note('Funds report up to 45 days after the quarter ends, so they may have traded since. Try BRK-B (Berkshire) or a fund\'s SEC number such as 1350694 (Bridgewater).'), src(sourceLine(r)));
    }
  };
  loadSec = () => load('p-sec', `${secView}:${secTicker}`, async () => { try { return await api(`filings/${secView}`, { who: secTicker }); } catch (e) { return { error: e.message, source: 'SEC EDGAR', received: Date.now() }; } }, paint);
  loadSec();
}
let loadSec = () => {};
addPage('sec', 'SEC', 'SEC Filings', { open: openSec, changed: () => { if (isStock()) openSec(); } });

// ---------- 7) DeFi
let defiChain = 'All chains';
function openDefi() {
  load('p-defi', defiChain, async () => {
    const all = await api('defi'), one = defiChain === 'All chains' ? { ...all, data: all.data.total } : await api('defi/chain', { name: defiChain });
    return { ...one, stale: one.stale || all.stale, all: all.data };
  }, r => {
    const pick = el('select'); for (const n of ['All chains', ...r.all.names]) { const o = el('option', n); o.value = n; pick.append(o); } pick.value = defiChain; pick.onchange = () => { defiChain = pick.value; openDefi(); };
    const f = el('div', null, 'form'), l = el('label', 'Chain '); l.append(pick); f.append(l, el('b', `${usd(r.data.now)} locked`), el('span', r.data.year == null ? 'Less than a year of data' : `${signed(r.data.year, 1)}% in one year`, tone(r.data.year)));
    const two = el('div', null, 'split');
    two.append(table(['Biggest chains', 'TVL', '30 days', '1 year'], r.all.chains.map(c => { const row = tr(td(''), td(usd(c.tvl)), pctCell(c.month), pctCell(c.year)), b = el('button', c.name); b.style.padding = 0; b.onclick = () => { defiChain = c.name; openDefi(); }; row.firstChild.append(b); return row; })),
      table(['Biggest apps', 'TVL', '1 day', '7 days'], r.all.protocols.slice(0, 12).map(p => { const c = td(''); c.append(link(p.name, `https://defillama.com/protocol/${encodeURIComponent(p.slug)}`)); c.title = p.category || ''; return tr(c, td(usd(p.tvl)), pctCell(p.day), pctCell(p.week)); })));
    dropChart('defi');
    box('p-defi', f, r.data.rows.length ? plot('defi', [{ color: '#fff', fill: true, data: r.data.rows.map(([t, v]) => ({ time: t, value: v })) }]) : note('No history for this chain'), two,
      src(sourceLine(r, `LAST POINT ${r.data.rows.length ? when(r.data.rows.at(-1)[0] * 1000) : '--'} | TVL = MONEY HELD IN DEFI APPS, IN US DOLLARS`)));
  });
}
addPage('defi', 'DeFi', 'Money in DeFi, One Year', { open: openDefi, changed() {} });

// ---------- 8) news
let newsAll = store.get('news-all', false);
function openNews() {
  if (!view) return;
  const v = view, pick = picker([[false, v.symbol], [true, 'All markets']], newsAll, k => { newsAll = k; store.set('news-all', k); openNews(); });
  const lines = rows => { const list = el('div', null, 'news'); list.append(...rows.map(n => { const a = link('', n.url); a.append(el('span', when(n.time)), el('span', n.publisher), el('span', n.title)); return a; })); return list; };
  if (newsAll) return load('p-news', 'all', () => api('headlines'), r => box('p-news', pick, lines(r.data.slice(0, 60)), src(sourceLine(r, 'REUTERS, CNBC, MARKETWATCH, WSJ, AP, TECHCRUNCH, INSIDER, AXIOS'))));
  load('p-news', v.id, () => api('news', { id: v.id }), r => {
    box('p-news', pick, el('h2', `Headlines for ${v.name}`), r.data.length ? lines(r.data) : note(`Yahoo Finance has no headlines for ${v.symbol}`), src(sourceLine(r)));
  });
}
addPage('news', 'News', 'Headlines', { open: openNews });

// ---------- 9) analysts
const factTime = t => typeof t === 'string' ? t : when(t);
function openDesk() {
  if (!view) return;
  const v = view;
  load('p-ai', v.id, async () => { const d = await api('analysts', { id: v.id }); return { ...d, source: 'terminal', received: d.at }; }, r => paintDesk(v, r, null));
}
function paintDesk(v, r, ai) {
  const known = Object.fromEntries(r.facts.map(f => [f.key, f])), points = ai ? ai.points : r.points, desk = el('div', null, 'desk');
  for (const [side, name] of [['for', 'ARGUES FOR'], ['against', 'ARGUES AGAINST'], ['risk', 'TALKS ABOUT RISK']]) {
    const s = el('section', null, side); s.append(el('h3', name));
    for (const p of points[side]) { const q = el('p', p.text); for (const k of p.facts) q.append(el('small', `${known[k].label}: ${known[k].text} | ${known[k].source}, ${factTime(known[k].time)}`)); s.append(q); }
    if (!points[side].length) s.append(el('p', ai ? 'Nothing passed the number check.' : 'The numbers on screen give this analyst nothing to say.'));
    desk.append(s);
  }
  const bar = el('div', null, 'form'), go = el('button', ai ? 'Ask the AI again' : 'Ask the AI analysts'); go.type = 'button'; go.disabled = !r.ai.ready;
  go.onclick = async () => {
    go.disabled = true; go.textContent = 'Writing. This can take a minute or two';
    try {
      const q = await fetch('/api/analysts/ai', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: v.id }) }), d = await q.json();
      if (!q.ok) throw new Error(d.error); if (view.id === v.id) paintDesk(v, { ...r, facts: d.facts }, d);
    } catch (e) { if (view.id === v.id) { paintDesk(v, r, null); $('p-ai').prepend(el('div', e.message, 'alert')); } }
  };
  bar.append(go, el('span', ai ? `Written by AI. ${ai.dropped} point${ai.dropped === 1 ? '' : 's'} removed for a number that was not on the fact sheet.` : r.ai.ready ? 'Below: fixed rules, not AI. The button uses your Claude plan.' : `Below: fixed rules, not AI. ${r.ai.why}.`));
  const parts = [el('h2', `The desk on ${v.name}`), bar]; if (r.missing.length) parts.push(el('div', `Not available, so not argued: ${r.missing.join(', ')}`, 'warn'));
  box('p-ai', ...parts, desk, table(['Fact sheet', 'Number', 'Source', 'From'], r.facts.map(f => tr(td(f.label), td(f.text), td(f.source), td(factTime(f.time))))), src(`FACTS COLLECTED ${when((ai || r).at || r.received)} | NOT ADVICE: ARGUMENTS FROM PAST NUMBERS, NOT PREDICTIONS`));
}
addPage('ai', 'AI', 'Three Analysts', { open: openDesk });

// ---------- 10) PDF reader
let pdfOpen = null, pdfWord = '';
function markdown(text) {            // headings, tables and paragraphs only; everything is inserted as plain text
  const out = [], lines = text.split('\n');
  for (let i = 0; i < lines.length; i++) {
    const plain = s => s.replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/\\([_*#|])/g, '$1').trim();
    if (/^\s*\|/.test(lines[i])) {
      const t = el('table', null, 'pdf'), b = el('tbody');
      for (; i < lines.length && /^\s*\|/.test(lines[i]); i++) if (!/^[\s|:-]+$/.test(lines[i])) b.append(tr(...lines[i].trim().replace(/^\||\|$/g, '').split(/(?<!\\)\|/).map(c => td(plain(c)))));
      const w = el('div'); w.style.overflowX = 'auto'; t.append(b); w.append(t); out.push(w); i--;
    } else if (lines[i].trim()) out.push(/^#+ /.test(lines[i]) ? el('h2', plain(lines[i].replace(/^#+ /, ''))) : el('p', plain(lines[i]), 'para'));
  }
  return out;
}
async function openPdf() {
  let list; try { list = (await api('pdf')).reports; } catch (e) { return box('p-pdf', el('div', e.message, 'alert')); }
  const f = el('form', null, 'form'), file = el('input'), a = el('input'), z = el('input'), go = el('button', 'Read PDF'), l1 = el('label', 'Pages '), l2 = el('label', 'to ');
  file.type = 'file'; file.accept = 'application/pdf'; file.setAttribute('aria-label', 'PDF file'); file.className = 'file';
  Object.assign(a, { type: 'number', min: 1, value: 1 }); Object.assign(z, { type: 'number', min: 1, value: 20 }); l1.append(a); l2.append(z); f.append(file, l1, l2, go);
  const out = el('div'); out.id = 'pdf-out';
  f.onsubmit = async e => {
    e.preventDefault(); const p = file.files[0]; if (!p) return box('pdf-out', note('Choose a PDF first.'));
    go.disabled = true; box('pdf-out', note('Sending the file to the terminal program on this computer'));
    try {
      const r = await fetch('/api/pdf?' + new URLSearchParams({ name: p.name, first: a.value, last: z.value }), { method: 'POST', headers: { 'Content-Type': 'application/pdf' }, body: p }), d = await r.json();
      if (!r.ok) throw new Error(typeof d.error === 'string' ? d.error : 'Check the page numbers'); await followPdf(d.job);
    } catch (x) { if ($('pdf-out')) box('pdf-out', el('div', x.message, 'alert')); }
    go.disabled = false;
  };
  const old = picker(list.slice(0, 8).map(r => [r.id, r.name.slice(0, 28)]), pdfOpen, showPdf);
  box('p-pdf', f, old, out);
  if (pdfOpen) showPdf(pdfOpen); else box('pdf-out', note('Choose a PDF report, such as an annual report. It is turned into searchable text here on this computer and is not sent anywhere. A short PDF takes one to two minutes; long ones take longer.'));
}
async function followPdf(job) {
  for (;;) {
    const s = await api('pdf/' + job); if (s.state === 'done') { pdfOpen = job; return openPdf(); }
    if (s.state === 'failed') throw new Error(s.error);
    if ($('pdf-out')) box('pdf-out', note(`Reading ${s.name}: ${Math.round((Date.now() - s.started) / 1000)} seconds so far`)); await new Promise(r => setTimeout(r, 1500));
  }
}
async function showPdf(id) {
  pdfOpen = id; let d; try { d = await api('pdf/' + id); } catch (e) { return box('pdf-out', el('div', e.message, 'alert')); }
  const bar = el('div', null, 'form'), find = el('input', null, 'text'), hits = el('span'), body = el('div', null, 'report'); find.placeholder = 'Find'; find.value = pdfWord; find.setAttribute('aria-label', 'Find in report'); bar.append(find, hits);
  for (const p of d.pages) { const s = el('section'); s.append(el('h3', `PAGE ${p.page}`), ...(p.text.trim() ? markdown(p.text) : [note('No text on this page')])); body.append(s); }
  const search = () => { pdfWord = find.value.trim(); const w = pdfWord.toLowerCase(); let n = 0; for (const x of body.querySelectorAll('p,h2,tr')) { const hit = w && x.textContent.toLowerCase().includes(w); x.classList.toggle('hit', !!hit); if (hit && !n++) x.scrollIntoView({ block: 'center' }); } hits.textContent = w ? `${n} lines found` : `${d.pages.length} pages, ${d.tables} tables`; };
  find.oninput = search; box('pdf-out', bar, body, src(`SOURCE ${d.name} | READ BY DOCLING ${when(d.read)}${d.scanned ? ' | SCANNED PAGES, READ WITH OCR: CHECK NUMBERS AGAINST THE PDF' : ' | CHECK KEY NUMBERS AGAINST THE PDF'}`)); search();
}
addPage('pdf', 'PDF', 'PDF Reader', { open: openPdf, changed() {} });

// ---------- commands
window.runPanelCommand = async words => {
  const [cmd, ...rest] = words, arg = rest.join(' ');
  const plain = { NEWS: 'news', HEAT: 'heat', MOVE: 'move', AI: 'ai', WHALE: 'whale', TVL: 'defi', TEST: 'test', SEC: 'sec', SUM: 'sum', PDF: 'pdf', BOT: 'bot', PANIC: 'move', MOOD: 'move', '13F': 'sec' }[cmd];
  if (!plain) return false;
  if (cmd === 'PANIC' || cmd === 'MOOD') { moveKind = 'panic'; store.set('move-kind', moveKind); } else if (cmd === 'MOVE' && moveKind === 'panic') moveKind = 'live';
  if (!arg) { if (cmd === '13F') { secView = 'fund'; secTicker = 'BRK-B'; selectPage('sec'); if (isStock()) { secTicker = 'BRK-B'; loadSec(); } } else selectPage(plain); say(''); return true; }
  if (cmd === 'WHALE') {
    if (!/^\$?[\d,]+$/.test(arg)) return false;
    $('whale-min').value = arg; $('whale-min').dispatchEvent(new Event('change')); selectPage('whale'); say(`Showing trades over $${whaleMin.toLocaleString('en-US')}`); return true;
  }
  if (cmd === 'TVL') {
    let names; try { names = (await api('defi')).data.names; } catch (e) { say(e.message); return true; }
    const hit = names.find(n => n.toUpperCase() === arg); if (!hit) { say(`DefiLlama does not list a chain called ${arg}`); return true; }
    defiChain = hit; selectPage('defi'); say(''); return true;
  }
  if (cmd === '13F') { page = 'sec'; openSec(); secView = 'fund'; secTicker = arg; selectPage('sec'); secView = 'fund'; secTicker = arg; loadSec(); say(''); return true; }
  const v = await resolve(cmd === 'SEC' ? `${rest[0]} US` : arg); if (!v) return true;
  if (cmd === 'SEC') secView = 'results';
  selectTab(v.tab); show({ ...v, tf: view ? view.tf : '1h' }); selectPage(plain); return true;
};
let slow = 0;
setInterval(() => { slow = (slow + 1) % 12; if (document.hidden) return; if (page === 'heat' && (heatKind === 'live' || !slow)) openHeat(); if (page === 'move' && (moveKind === 'live' || moveKind === 'panic' || !slow)) openMovers(); }, 5000);
