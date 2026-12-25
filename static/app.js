'use strict';
const $ = id => document.getElementById(id);
const TFS = ['1m', '5m', '15m', '1h', '4h', '1d', '1w'];
const TABS = { stocks: 'Stocks', indices: 'Indices and Oil', crypto: 'Crypto' };
const CLOCKS = [['New York', 'America/New_York', 'yahoo:AAPL'], ['London', 'Europe/London', 'yahoo:^FTSE'],
  ['Hong Kong', 'Asia/Hong_Kong', 'yahoo:^HSI'], ['Tokyo', 'Asia/Tokyo', 'yahoo:^N225']];
const UP = '#22e05a', DOWN = '#ff5a4d', LINE = '#2c3238';
const STALE_MS = 45000;

let list = null, tab = 'crypto';      // watchlist
let quotes = {}, quoteErrors = [], pageError = null;
let view = null, chartType = 'candle';
let socket = null, rows = [], received = null, down = null, request = 0;
let live = {}, liveMode = true, speed = null;   // live: Yahoo id -> newest price of the 24/7 future that follows it
try { liveMode = localStorage.getItem('live-mode') !== 'off'; } catch { /* private mode */ }
let feed = null;                                // what the chart is showing: the market itself or its future
const past = [], future = [];

// ---------- small helpers
function el(tag, text, cls) {
  const n = document.createElement(tag);
  if (text != null) n.textContent = text;
  if (cls) n.className = cls;
  return n;
}
const clockTime = ms => new Date(ms).toLocaleTimeString([], { hour12: false });
const when = ms => !ms ? '--' : new Date(ms).toDateString() === new Date().toDateString() ? clockTime(ms)
  : new Date(ms).toLocaleDateString([], { day: 'numeric', month: 'short' }) + ' ' + clockTime(ms).slice(0, 5);
function digitsOf(tick) {
  if (!(tick > 0)) return 2;
  let d = 0;
  while (d < 12 && (tick * 10 ** d < 0.999 || Math.abs(tick * 10 ** d - Math.round(tick * 10 ** d)) > 1e-6)) d++;
  return d;
}
const num = (n, d) => n == null ? '--' : n.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
const signed = (n, d) => n == null ? '--' : (n > 0 ? '+' : '') + num(n, d);
const short = n => n == null ? '--' : n !== 0 && Math.abs(n) < 1 ? n.toLocaleString('en-US', { maximumSignificantDigits: 3 }) : n.toLocaleString('en-US', { notation: 'compact', maximumFractionDigits: 2 });
const tone = n => n > 0 ? 'up' : n < 0 ? 'down' : '';
const sourceOf = id => id.startsWith('yahoo:') ? 'Yahoo Finance' : { binance: 'Binance', okx: 'OKX', bybit: 'Bybit', hl: 'Hyperliquid 24/7 futures' }[id.split(':')[0]];
const say = text => { $('msg').textContent = text || ''; };

const liveOf = id => liveMode || id.startsWith('hl:') ? live[id] : null;
const feedOf = v => { const l = v.exchange === 'yahoo' && liveOf(v.id); return l ? { exchange: 'hl', symbol: l.symbol, source: sourceOf(l.id), currency: 'USD', tick: l.tick, digits: digitsOf(l.tick), tf: v.tf } : v; };
const feedKey = f => `${f.exchange}:${f.symbol}:${f.tf}`;

// ---------- chart
const isDaily = () => view && /[dw]$/.test(view.tf);
const fmt = (sec, opts) => new Date(sec * 1000).toLocaleString([], isDaily() ? { ...opts, timeZone: 'UTC' } : opts);
const chart = LightweightCharts.createChart($('chart'), {
  autoSize: true,
  layout: { background: { color: '#000' }, textColor: '#fff', fontFamily: 'Verdana, "DejaVu Sans", sans-serif', fontSize: 11 },
  grid: { vertLines: { color: '#1d2227', style: 1 }, horzLines: { color: '#1d2227', style: 1 } },
  rightPriceScale: { borderColor: LINE },
  crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
  localization: { timeFormatter: t => fmt(t, isDaily() ? { dateStyle: 'medium' } : { dateStyle: 'medium', timeStyle: 'short' }) },
  timeScale: {
    borderColor: LINE, timeVisible: true, rightOffset: 3,
    tickMarkFormatter: (t, type) => fmt(t, type === 0 ? { year: 'numeric' } : type === 1 ? { month: 'short' }
      : type === 2 ? { day: 'numeric', month: 'short' } : { hour: '2-digit', minute: '2-digit', hour12: false }),
  },
});
const candle = chart.addSeries(LightweightCharts.CandlestickSeries,
  { upColor: UP, downColor: DOWN, wickUpColor: UP, wickDownColor: DOWN, borderVisible: false });
const area = chart.addSeries(LightweightCharts.AreaSeries,
  { lineColor: '#fff', lineWidth: 1, topColor: '#1b2a78', bottomColor: '#1b2a78', visible: false });
candle.priceScale().applyOptions({ scaleMargins: { top: 0.06, bottom: 0.22 } });
const volume = chart.addSeries(LightweightCharts.HistogramSeries,
  { priceScaleId: 'volume', priceFormat: { type: 'volume' }, lastValueVisible: false, priceLineVisible: false });
volume.priceScale().applyOptions({ scaleMargins: { top: 0.84, bottom: 0 } });
const bar = r => ({ time: r[0] / 1000, open: r[1], high: r[2], low: r[3], close: r[4] });
const dot = r => ({ time: r[0] / 1000, value: r[4] });
const vol = r => ({ time: r[0] / 1000, value: r[5], color: r[4] >= r[1] ? '#22e05a88' : '#ff5a4d88' });

function setChartType(type) {
  chartType = type;
  candle.applyOptions({ visible: type === 'candle' });
  area.applyOptions({ visible: type === 'line' });
  for (const b of $('types').children) b.setAttribute('aria-pressed', b.dataset.type === type);
}

function paintLegend() {
  const box = $('legend');
  const range = chart.timeScale().getVisibleLogicalRange();
  if (!rows.length || !range) return box.replaceChildren();
  const seen = rows.slice(Math.max(0, Math.ceil(range.from)), Math.max(1, Math.floor(range.to) + 1));
  if (!seen.length) return box.replaceChildren();
  const hi = seen.reduce((a, r) => r[2] > a[2] ? r : a), lo = seen.reduce((a, r) => r[3] < a[3] ? r : a);
  const at = r => fmt(r[0] / 1000, isDaily() ? { day: 'numeric', month: 'short', year: '2-digit' }
    : { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false });
  const lines = [['Last candle', rows[rows.length - 1][4]], [`High ${at(hi)}`, hi[2]],
    ['Average close', seen.reduce((s, r) => s + r[4], 0) / seen.length], [`Low ${at(lo)}`, lo[3]]];
  box.replaceChildren(...lines.map(([k, v]) => { const d = el('div'); d.append(el('span', k), el('b', num(v, feed.digits))); return d; }));
}
let legendQueued = false;
chart.timeScale().subscribeVisibleLogicalRangeChange(() => {
  if (legendQueued) return;
  legendQueued = true;
  requestAnimationFrame(() => { legendQueued = false; paintLegend(); });
});

function paintChartState() {
  if (!view || !feed) return;
  const stale = !!down || (received && Date.now() - received > STALE_MS);
  $('chart-box').classList.toggle('old', !!stale);
  $('alert').hidden = !stale;
  if (stale) $('alert').textContent = (down || 'NO NEW DATA') + (received ? ` | CHART IS OLD, FROM ${when(received)}` : ' | NOTHING TO SHOW') + ' | RETRYING';
  const q = quotes[view.id];
  const newest = rows.length ? rows[rows.length - 1][0] : null;
  const mode = stale ? 'NOT LIVE' : feed.exchange !== 'yahoo' ? 'LIVE'
    : q && q.state !== 'REGULAR' ? 'MARKET CLOSED' : 'CHECKED EVERY 15 SECONDS';
  $('src').textContent = `CHART: ${feed.source} | ${feed.currency} | ` + (received
    ? `LAST CANDLE STARTS ${isDaily() ? fmt(newest / 1000, { dateStyle: 'medium' }) : when(newest)} | RECEIVED ${clockTime(received)} | ${mode}` : 'WAITING FOR DATA');
}

function connect() {
  if (socket) { socket.onclose = socket.onmessage = null; socket.close(); }
  const mine = view;
  const ws = socket = new WebSocket(`ws://${location.host}/ws/candles?` +
    new URLSearchParams({ exchange: feed.exchange, symbol: feed.symbol, tf: view.tf }));
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.type === 'down') { down = `SOURCE DOWN: ${feed.source} (${m.reason})`; return paintChartState(); }
    down = null; received = m.received;
    if (m.type === 'history') {
      const first = !rows.length;
      rows = m.rows;
      candle.setData(rows.map(bar)); area.setData(rows.map(dot)); volume.setData(rows.map(vol));
      if (first) chart.timeScale().setVisibleLogicalRange({ from: rows.length - ($('chart').clientWidth < 600 ? 50 : 130), to: rows.length + 2 });
    } else {
      for (const r of m.rows) {
        const last = rows[rows.length - 1];
        if (last && r[0] < last[0]) continue;
        if (last && r[0] === last[0]) rows[rows.length - 1] = r; else rows.push(r);
        candle.update(bar(r)); area.update(dot(r)); volume.update(vol(r));
      }
    }
    paintLegend(); paintChartState(); paintQuote();
  };
  ws.onclose = () => {
    if (!down) down = 'LOST CONTACT WITH THE TERMINAL PROGRAM ON THIS COMPUTER';
    paintChartState();
    setTimeout(() => { if (view === mine && socket === ws) connect(); }, 3000);
  };
}

function resetChart() {
  feed = feedOf(view); rows = []; received = down = null;
  candle.setData([]); area.setData([]); volume.setData([]);
  const priceFormat = { type: 'price', precision: feed.digits, minMove: feed.tick || 0.01 };
  candle.applyOptions({ priceFormat }); area.applyOptions({ priceFormat });
  $('legend').replaceChildren();
}
// New live prices. The chart moves to the future, or back, only when the market or the choice changed.
function applyLive(fresh, gone = []) {
  Object.assign(live, fresh); for (const id of gone) delete live[id];
  if (!list) return;
  if (view && feed && feedKey(feedOf(view)) !== feedKey(feed)) { resetChart(); connect(); dispatchEvent(new Event('market-changed')); }
  paintTable(); paintQuote(); paintTape(); paintDown();
}
function setMode(on) {
  liveMode = on; try { localStorage.setItem('live-mode', on ? 'on' : 'off'); } catch { /* private mode */ }
  for (const b of $('mode').children) b.setAttribute('aria-pressed', (b.dataset.live === '1') === on);
  if (view) { resetChart(); connect(); dispatchEvent(new Event('market-changed')); }
  paintAll();
}

function show(v, remember = true) {
  if (remember && view && view.id !== v.id) { past.push(view); future.length = 0; }
  view = v; resetChart();
  $('chip').textContent = $('sec').textContent = v.symbol;
  $('c-name').textContent = v.name;
  for (const b of $('tfs').children) b.setAttribute('aria-pressed', b.dataset.tf === v.tf);
  $('back').disabled = !past.length; $('fwd').disabled = !future.length;
  history.replaceState(null, '', '#' + encodeURIComponent(v.symbol.split('/')[0] + (v.exchange === 'yahoo' ? '-US' : v.exchange === 'hl' ? '-LIVE' : '-CRYPTO')));
  paintAll(); connect(); poll();
  dispatchEvent(new Event('market-changed'));
}

// ---------- quotes and watchlist
let polling = false;
async function poll() {
  if (polling || !list) return;
  polling = true;
  try {
    const ids = [...new Set([...(view ? [view.id] : []), ...CLOCKS.map(c => c[2]), ...Object.values(list).flat().map(i => i.id)])];
    const r = await fetch('/api/quotes?' + new URLSearchParams({ ids: ids.join(',') }));
    if (!r.ok) throw new Error();
    const data = await r.json();
    quotes = data.quotes; quoteErrors = data.errors; pageError = null;
    applyLive(data.live); paintAll();
  } catch { pageError = 'LOST CONTACT WITH THE TERMINAL PROGRAM ON THIS COMPUTER'; paintAll(); }
  polling = false;
}
const isOld = (id) => pageError || quoteErrors.some(e => e.source === sourceOf(id)) || !quotes[id]?.received || Date.now() - quotes[id].received > STALE_MS;
const inList = () => view && list && Object.values(list).flat().some(i => i.id === view.id);

function paintQuote() {
  if (!view) return;
  let q = quotes[view.id];
  const box = $('quote'), l = liveOf(view.id);
  if (l) return paintLiveQuote(box, l, q);
  if (q && !q.missing && view.exchange !== 'yahoo' && rows.length && received > q.received) {
    const last = rows[rows.length - 1][4];  // the live chart is fresher than the 5-second quote
    q = { ...q, last, time: received, change: q.prev && last - q.prev, pct: q.prev && (last / q.prev - 1) * 100 };
  }
  const big = el('div', null, 'big'), small = el('div');
  big.append(el('span', `${view.symbol.split('/')[0]} ${view.currency}`));
  if (!q || q.missing) { big.append(el('span', '--')); small.append(el('span', 'Waiting for a quote')); box.replaceChildren(big, small); return; }
  const d = view.digits, crypto = view.exchange !== 'yahoo';
  big.append(el('span', (q.change > 0 ? '↑' : q.change < 0 ? '↓' : '') + num(q.last, d), tone(q.change)),
    el('span', `${signed(q.change, d)} (${signed(q.pct, 2)}%)`, tone(q.change)));
  sparkline(big);
  const part = (k, v) => { const s = el('span', k + ' '); s.append(el('i', v)); return s; };
  small.append(part('At', when(q.time)), part(crypto ? '24h ago' : 'Prev close', num(q.prev, d)), part('Hi', num(q.high, d)), part('Lo', num(q.low, d)),
    part('Vol', short(q.volume)), part('Source', q.source + (q.delay ? `, up to ${q.delay} min late` : '') + (q.state !== 'REGULAR' ? ', market closed' : '')));
  box.replaceChildren(big, small);
  box.classList.toggle('old', !!isOld(view.id));
  document.title = `${isOld(view.id) ? 'OLD ' : ''}${num(q.last, d)} ${view.symbol}`;
}
function paintLiveQuote(box, l, q) {
  const big = el('div', null, 'big'), small = el('div'), d = digitsOf(l.tick), change = l.prev ? l.last - l.prev : null, old = l.down || pageError;
  const part = (k, v) => { const s = el('span', k + ' '); s.append(el('i', v)); return s; };
  big.append(el('span', `${l.symbol} 24/7 USD`), el('span', (change > 0 ? '↑' : change < 0 ? '↓' : '') + num(l.last, d), tone(change)), el('span', change == null ? '' : `${signed(change, d)} (${signed(change / l.prev * 100, 2)}%)`, tone(change)));
  sparkline(big);
  small.append(part('At', when(l.time)), part('24h ago', num(l.prev, d)), part('Bid', num(l.bid, d)), part('Ask', num(l.ask, d)), part('Value', '$' + short(l.value)), part('Source', 'Hyperliquid future'));
  box.replaceChildren(big, small);
  if (q && !q.missing && view.exchange === 'yahoo') { const line = el('div'); line.append(part('Official', `${num(q.last, view.digits)} ${view.currency}`), el('span', `${signed(q.pct, 2)}%`, tone(q.pct)), part('At', when(q.time)), part('Source', q.source + (q.state !== 'REGULAR' ? ', closed' : q.delay ? `, ${q.delay} min late` : ''))); line.classList.toggle('old', !!isOld(view.id)); box.append(line); }
  box.classList.toggle('old', !!old);
  document.title = `${old ? 'OLD ' : ''}${num(l.last, d)} ${l.symbol}`;
}
function sparkline(big) {
  const closes = rows.slice(-60).map(r => r[4]);
  if (closes.length > 1) {
    const lo = Math.min(...closes), span = Math.max(...closes) - lo || 1;
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), p = document.createElementNS(svg.namespaceURI, 'polyline');
    svg.setAttribute('viewBox', '0 0 80 18'); svg.setAttribute('aria-hidden', 'true');
    p.setAttribute('points', closes.map((c, i) => `${(i * 80 / (closes.length - 1)).toFixed(1)},${(17 - (c - lo) / span * 16).toFixed(1)}`).join(' '));
    p.setAttribute('fill', 'none'); p.setAttribute('stroke', '#fff'); svg.append(p); big.append(svg);
  }
}

function rowOf(item) {
  const l = liveOf(item.id), q = quotes[item.id], official = q && !q.missing && item.id.startsWith('yahoo:') ? num(q.last, digitsOf(q.tick)) : '';
  if (l) {
    const change = l.prev ? l.last - l.prev : null;
    return { live: true, raw: l.last, d: digitsOf(l.tick), change, pct: change == null ? null : change / l.prev * 100, time: l.time, bid: l.bid, ask: l.ask, size: '$' + short(l.value), official, old: l.down || pageError };
  }
  if (!q || q.missing) return { text: q ? `Not listed on ${sourceOf(item.id)} now` : 'No data yet' };
  return { raw: q.last, d: digitsOf(q.tick), change: q.change, pct: q.pct, time: q.time, bid: q.bid, ask: q.ask, size: short(q.volume), official: official && 'no future', old: isOld(item.id) };
}
const BASE = { stocks: 21, indices: 41, crypto: 61 };
let tableKey = '';
const flash = (cell, name) => { cell.classList.remove('fu', 'fd', 'fa'); void cell.offsetWidth; cell.classList.add(name); };
// Only the numbers that changed are touched, so a click or the keyboard position is never lost.
function paintTable() {
  const items = list[tab], body = $('mon').tBodies[0], both = liveMode && tab !== 'crypto', data = items.map(rowOf);
  $('h-chg').textContent = both || tab === 'crypto' ? 'Chg 24h' : 'Chg day'; $('h-pct').textContent = both || tab === 'crypto' ? '% 24h' : '% day';
  $('h-size').textContent = both ? 'Value' : 'Volume'; $('h-off').hidden = !both;
  const key = tab + both + JSON.stringify(items) + data.map(r => r.text || '').join('|');
  if (key !== tableKey) {
    tableKey = key;
    body.replaceChildren(...items.map((item, i) => {
      const row = el('tr'), first = el('td'), b = el('button');
      b.append(el('s', `${BASE[tab] + i})`), item.name); first.append(b); row.append(first); row.onclick = () => openItem(item);
      if (data[i].text) { const c = el('td', data[i].text); c.colSpan = both ? 8 : 7; row.append(c); return row; }
      for (let k = 0; k < (both ? 8 : 7); k++) row.append(el('td', null, k > 3 ? 'wide' : ''));
      return row;
    }));
    if (!items.length) { const row = el('tr'), c = el('td', 'Empty. Type ADD and a ticker.'); c.colSpan = 9; row.append(c); body.append(row); }
  }
  items.forEach((item, i) => {
    const r = data[i], row = body.rows[i], c = row.cells;
    row.setAttribute('aria-selected', !!view && view.id === item.id);
    if (r.text) return;
    const text = [num(r.raw, r.d), signed(r.change, r.d), signed(r.pct, 2), when(r.time), num(r.bid, r.d), num(r.ask, r.d), r.size, ...(both ? [r.official] : [])];
    text.forEach((t, k) => {
      const cell = c[k + 1], was = cell.textContent; if (was === t) return;
      cell.textContent = t;
      if (was && was !== '--' && [0, 4, 5].includes(k)) flash(cell, k ? 'fa' : r.raw > row.last ? 'fu' : 'fd');
    });
    row.last = r.raw;
    for (const k of [1, 2, 3]) { c[k].classList.toggle('up', r.change > 0); c[k].classList.toggle('down', r.change < 0); }
    row.classList.toggle('old', !!r.old); row.classList.toggle('late', both && !r.live);
    row.title = both ? (r.live ? '' : 'No 24/7 future follows this. The numbers are the official ones from Yahoo Finance, for the last day.') : '';
  });
}

function paintDown() {
  const errors = pageError ? [pageError] : quoteErrors.map(e => `SOURCE DOWN: ${e.source} (${e.reason}) SINCE ${clockTime(e.at)}`);
  if (!pageError && list[tab].some(i => liveOf(i.id)?.down)) errors.push('SOURCE DOWN: Hyperliquid 24/7 futures');
  $('quotes-alert').hidden = !errors.length;
  $('quotes-alert').textContent = errors.join(' | ') + (errors.length ? ' | DIMMED PRICES ARE OLD | RETRYING' : '');
}

function paintAll() {
  if (!list) return;
  paintTable(); paintQuote(); paintChartState();
  $('toggle').textContent = inList() ? '95) Remove from list' : '95) Add to list';
  paintDown();
  const shown = list[tab].map(i => quotes[i.id]?.received).filter(Boolean);
  const names = [...new Set(list[tab].map(i => sourceOf(i.id)))].join(', ') || '--';
  $('mon-src').textContent = liveMode && tab !== 'crypto' ? `LIVE: Hyperliquid futures, not the exchange | OFFICIAL: Yahoo, up to 20 min late, RECEIVED ${shown.length ? clockTime(Math.min(...shown)) : '--'}` : `PRICES: ${names}${names === 'Yahoo Finance' ? ', may be up to 20 min late' : ''} | RECEIVED ${shown.length ? clockTime(Math.min(...shown)) : '--'} | TIME COLUMN = LAST PRICE`;
  paintTape();
}
let tapeKey = '';
function paintTape() {
  const all = Object.values(list).flat().map(i => [i, rowOf(i)]).filter(([, r]) => !r.text && !r.old), tape = $('tape'), key = all.map(([i]) => i.id).join();
  $('tape-src').textContent = all.length ? (liveMode ? 'Live futures and coins' : 'Yahoo and coins') : 'No live prices';
  if (key !== tapeKey) { tapeKey = key; const one = () => all.map(([i]) => { const n = el('i', i.id.split(':')[1].split('/')[0] + ' '); n.append(el('span'), ' ', el('span')); return n; }); tape.replaceChildren(...one(), ...one()); }
  [...tape.children].forEach((n, i) => {
    const r = all[i % all.length][1], [price, move] = n.querySelectorAll('span'), p = num(r.raw, r.d);
    if (price.textContent !== p) { if (price.textContent) flash(price, r.raw > n.last ? 'fu' : 'fd'); price.textContent = p; n.last = r.raw; }
    move.textContent = (r.pct > 0 ? '↑' : r.pct < 0 ? '↓' : '') + signed(r.pct, 2) + '%'; move.className = tone(r.pct);
  });
}

function paintClocks() {
  $('clocks').replaceChildren(...CLOCKS.map(([name, zone, id]) => {
    const s = el('span', name + ' '), q = quotes[id];
    s.append(el('i', new Date().toLocaleTimeString([], { hour12: false, timeZone: zone })), ' ');
    s.append(!q || isOld(id) ? el('span', 'UNKNOWN') : q.state === 'REGULAR' ? el('span', 'OPEN', 'up') : q.state === 'PRE' ? el('span', 'PRE-MARKET', 'soon') : q.state === 'POST' ? el('span', 'AFTER HOURS', 'soon') : el('span', 'CLOSED', 'down'));
    return s;
  }));
  const s = el('span', speed == null ? 'NOT LIVE' : `${speed} updates a second`); s.prepend(el('i', null, 'led' + (speed ? '' : ' off'))); $('clocks').append(s);
}

async function saveList(next) {
  try {
    const r = await fetch('/api/watchlist', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(next) });
    const data = await r.json();
    if (!r.ok) throw new Error(data.error);
    list = data; paintAll(); poll(); dispatchEvent(new Event('list-changed')); return true;
  } catch (e) { say(`Watchlist not saved. ${e.message || ''}`); return false; }
}
async function addItem(v) {
  if (Object.values(list).flat().some(i => i.id === v.id)) return say(`${v.symbol} is already in your watchlist`);
  if (await saveList({ ...list, [v.tab]: [...list[v.tab], { id: v.id, name: v.name }] })) { selectTab(v.tab); say(`${v.symbol} added`); }
}
async function removeItem(id) {
  if (await saveList(Object.fromEntries(Object.entries(list).map(([k, items]) => [k, items.filter(i => i.id !== id)])))) say(`${id.split(':')[1]} removed`);
}

function openItem(item) {
  const [exchange, symbol] = [item.id.slice(0, item.id.indexOf(':')), item.id.slice(item.id.indexOf(':') + 1)];
  const q = quotes[item.id];
  if (!q || q.missing) return say(`No data for ${symbol} yet`);
  say('');
  show({ id: item.id, exchange, symbol, name: item.name, source: q.source, currency: q.currency, tick: q.tick, digits: digitsOf(q.tick),
    tab: Object.keys(list).find(k => list[k].some(i => i.id === item.id)), tf: view ? view.tf : '1h' });
}
function selectTab(name) {
  tab = name;
  for (const b of $('tabs').children) b.setAttribute('aria-selected', b.dataset.tab === name);
  if (list) paintAll();
}

// ---------- command line
async function resolve(q) {
  const id = ++request;
  let r, data;
  try { r = await fetch('/api/resolve?' + new URLSearchParams({ q })); data = await r.json(); }
  catch { data = { error: 'The terminal program on this computer is not answering' }; }
  if (id !== request) return null;
  if (!r || !r.ok) { say(data.error); return null; }
  say(data.note);
  if (data.live) live[data.id] = data.live;
  return { ...data, digits: digitsOf(data.tick) };
}
async function run(text) {
  const words = text.trim().toUpperCase().split(/\s+/);
  if (words[0] === 'HELP') { $('help').showModal(); return true; }
  if (words.length === 1 && /^\d{1,2}$/.test(words[0])) {   // any number on the screen
    const n = +words[0], item = [tab, ...Object.keys(BASE)].map(k => list?.[k][n - BASE[k]]).find(Boolean);
    if (n >= 1 && n <= PAGES.length) selectPage(PAGES[n - 1][0]);
    else if (n === 95) $('toggle').click(); else if (n === 98) $('sound').click(); else if (n === 96) setMode(true); else if (n === 97) setMode(false);
    else if (item) { selectTab(Object.keys(list).find(k => list[k].includes(item))); openItem(item); } else { say(`Nothing on the screen has the number ${n}`); return false; }
    return true;
  }
  if (window.runPanelCommand && await runPanelCommand(words)) return true;
  const verb = words.length > 1 && ['ADD', 'DEL'].includes(words[0]) ? words.shift() : null;
  if (verb === 'DEL') {
    const hit = Object.values(list || {}).flat().find(i => [i.id.split(':')[1], i.id.split(':')[1].split('/')[0], i.name.toUpperCase()].includes(words.join(' ')));
    if (!hit) { say(`${words.join(' ')} is not in your watchlist`); return false; }
    await removeItem(hit.id); return true;
  }
  let tf = view ? view.tf : '1h';
  const end = words[words.length - 1].toLowerCase();
  if (words.length > 1 && TFS.includes(end)) { tf = end; words.pop(); }
  say('Looking up ' + words.join(' '));
  const v = await resolve(words.join(' '));
  if (!v) return false;
  if (verb) await addItem(v);
  else { selectTab(v.tab); show({ ...v, tf }); }
  return true;
}
$('cmd').onsubmit = async e => {
  e.preventDefault();
  const text = $('ticker').value;
  if (text.trim() && await run(text)) $('ticker').value = '';
};
$('toggle').onclick = () => { if (view && list) inList() ? removeItem(view.id) : addItem(view); };
$('back').onclick = () => { if (past.length) { future.push(view); show({ ...past.pop(), tf: view.tf }, false); } };
$('fwd').onclick = () => { if (future.length) { past.push(view); show({ ...future.pop(), tf: view.tf }, false); } };
$('help-btn').onclick = () => $('help').showModal();
for (const [key, name] of Object.entries(TABS)) {
  const b = el('button', name); b.type = 'button'; b.dataset.tab = key; b.setAttribute('role', 'tab'); b.onclick = () => selectTab(key); $('tabs').append(b);
}
for (const tf of TFS) {
  const b = el('button', tf.toUpperCase()); b.type = 'button'; b.dataset.tf = tf; b.onclick = () => { if (view) show({ ...view, tf }); }; $('tfs').append(b);
}
for (const b of $('mode').children) b.onclick = () => setMode(b.dataset.live === '1');
for (const b of $('types').children) b.onclick = () => setChartType(b.dataset.type);

// ---------- start
setChartType('candle'); selectTab('crypto'); setMode(liveMode);
const fromLink = () => { try { const h = decodeURIComponent(location.hash.slice(1)), i = h.lastIndexOf('-'); return /^[A-Za-z0-9.^=\-]{1,30}$/.test(h) && i > 0 ? h.slice(0, i) + ' ' + h.slice(i + 1) : h && /^[A-Za-z0-9.^=]{1,20}$/.test(h) ? h : null; } catch { return null; } };
addEventListener('hashchange', () => { const t = fromLink(); if (t) run(t); });
addEventListener('keydown', e => { if (!e.ctrlKey && !e.altKey && !e.metaKey && /^[a-z0-9]$/i.test(e.key) && !document.querySelector('dialog[open]') && !/^(INPUT|SELECT|TEXTAREA|PERSPECTIVE-VIEWER)$/.test(document.activeElement?.tagName)) $('ticker').focus(); });
setInterval(() => { paintClocks(); paintChartState(); }, 1000);
setInterval(poll, 5000);
(async function start() {
  try { if (!list) list = await (await fetch('/api/watchlist')).json(); }
  catch { say('The terminal program on this computer is not answering. Retrying'); }
  if (list) { paintAll(); poll(); const t = fromLink(); if (view || (t && await run(t)) || await run('BTC')) return; }
  setTimeout(() => { if (!view) start(); }, 5000);
})();
if (matchMedia('(min-width:981px)').matches) $('ticker').focus();
