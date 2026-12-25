'use strict';
// Right-hand window. Uses the helpers and the open market ("view") from app.js.
const PAGES = [['sum', 'Summary', 'Price and Volume Dashboard']];
const pages = {};            // key -> { open(), changed() }
let page = 'sum';
const store = {              // small per-browser preferences
  get(k, d) { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* private mode */ } },
};
const td = (text, cls) => el('td', text, cls);
const tr = (...cells) => { const r = el('tr'); r.append(...cells); return r; };
const usd = n => n == null ? '--' : '$' + short(n);
const ticker = id => id.split(':')[1].split('/')[0];
const isCoin = () => view && view.exchange !== 'yahoo';
// The live market behind the order book and the trades: the coin itself, or the 24/7 future that follows a stock.
const twin = () => !isCoin() && lastMarket?.twin?.id ? lastMarket.twin : null;
const liveId = () => isCoin() ? view.id : twin()?.id;
const liveDigits = b => isCoin() ? view.digits : Math.max(2, ...[...(b?.bids || []), ...(b?.asks || []), ...trades.slice(-10).map(t => [t.price])].map(x => (String(x[0]).split('.')[1] || '').length));
const noLive = what => { const s = lastMarket?.twin?.state; return !s || s === 'looking' ? `Looking for live ${what}` : s === 'down' ? `SOURCE DOWN: Hyperliquid (${lastMarket.twin.reason}). Trying again` : `No free live ${what} for ${view.symbol}: no 24/7 future follows it.`; };
async function api(path, params = {}) {
  let r;
  try { r = await fetch(`/api/${path}?` + new URLSearchParams(params)); } catch { throw new Error('The terminal program on this computer is not answering'); }
  const data = await r.json().catch(() => ({ error: `The terminal program had a problem (${r.status})` }));
  if (!r.ok) throw new Error(data.error || `Problem ${r.status}`);
  return data;
}
function noteRow(body, text, span) { const c = td(text, 'note'); c.colSpan = span; body.replaceChildren(tr(c)); }

function addPage(key, name, title, handlers) { PAGES.push([key, name, title]); pages[key] = handlers; }
function selectPage(key) {
  page = key;
  for (const [k] of PAGES) $('p-' + k).hidden = k !== key;
  for (const b of $('r-tabs').children) b.setAttribute('aria-selected', b.dataset.page === key);
  $('r-title').textContent = PAGES.find(p => p[0] === key)[2];
  $('r-alert').hidden = true;
  pages[key]?.open?.();
}
function buildTabs() {
  $('r-tabs').replaceChildren(...PAGES.map(([k, name], i) => {
    const b = el('button', `${i + 1}) ${name}`); b.type = 'button'; b.dataset.page = k; b.setAttribute('role', 'tab'); b.onclick = () => selectPage(k); return b;
  }));
}

// ---------- summary: VWAP and volume at price
let profileFor = 0;
async function loadProfile() {
  if (!view || page !== 'sum') return;
  const mine = ++profileFor, v = view;
  let p;
  const l = v.exchange === 'yahoo' && liveOf(v.id);
  try { p = await api('profile', { id: l ? l.id : v.id }); }
  catch (e) {
    if (mine !== profileFor) return;
    noteRow($('vw'), e.message, 9); $('vap').replaceChildren(el('p', 'Nothing to show', 'note')); $('vap-src').textContent = $('vw-src').textContent = `SOURCE ${v.source}`;
    return;
  }
  if (mine !== profileFor) return;
  const d = l ? digitsOf(l.tick) : v.digits, future = p.source.startsWith('Hyperliquid');
  $('vw').replaceChildren(...p.windows.map(w => w.vwap == null ? tr(td(w.name), td('No trades')) :
    tr(td(w.name), td(num(w.vwap, d)), td(short(w.volume)), td(future || /^USDT?$/.test(v.currency) ? usd(w.value) : short(w.value) + ' ' + v.currency), td(num(w.high, d), 'wide'), td(num(w.low, d), 'wide'), td(num(w.dev, d), 'wide'), td(w.trades == null ? '--' : short(w.trades), 'wide'), td(w.trades ? short(w.volume / w.trades) : '--', 'wide'))));
  const src = `SOURCE ${p.source}, ${p.minutes}-minute candles | ${when(p.from)} TO ${when(p.to)} | RECEIVED ${clockTime(p.received)}`;
  $('vw-src').textContent = src;
  const top = Math.max(...p.bins.map(b => b.up + b.down));
  const cols = p.bins.map(b => {
    const c = el('div', null, 'col' + (b.up + b.down === top ? ' busy' : '')), dn = el('i'), up = el('i');
    dn.style.height = `${b.down / top * 100}%`; up.style.height = `${b.up / top * 100}%`;
    c.title = `Near ${num(b.price, d)}: ${short(b.up + b.down)} traded`; c.append(dn, up); return c;
  });
  const lo = p.bins[0].price, hi = p.bins[p.bins.length - 1].price, now = el('span', 'now', 'now');
  now.style.left = `${Math.min(97, Math.max(1, (p.last - lo) / (hi - lo || 1) * 98))}%`;
  $('vap').replaceChildren(...cols, now);
  const axis = el('div', null, 'axis'); axis.append(...[lo, (lo + hi) / 2, hi].map(x => el('span', num(x, d))));
  $('vap-src').replaceChildren(axis, `ESTIMATE FROM CANDLES, ${p.label.toUpperCase()} | ${p.source} ${clockTime(p.received)}`);
}
setInterval(loadProfile, 30000);

// ---------- summary: order book, trades, whales
let flow = [], trKind = store.get('tr-kind', 'one'), whSort = store.get('wh-sort', 'new'), counted = null;
let marketSocket = null, marketAt = 0, trades = [], whaleList = [], lastMarket = null;
let whaleMin = store.get('whale-min', 25000), band = store.get('band', '0.1'), sound = false;
for (const b of ['0.05', '0.1', '0.25', '0.5', '1.0']) { const o = el('option', `±${+b}%`); o.value = b; $('band').append(o); }
$('band').value = band; $('whale-min').value = whaleMin.toLocaleString('en-US');
$('band').onchange = e => { band = e.target.value; store.set('band', band); paintBook(); };
$('whale-min').onchange = e => {
  const n = Number(e.target.value.replace(/[^\d.]/g, ''));
  whaleMin = Math.max(1000, n || 25000); e.target.value = whaleMin.toLocaleString('en-US'); store.set('whale-min', whaleMin);
  paintWhales(); dispatchEvent(new Event('whale-min'));
};

$('tr-kind').value = trKind; $('wh-sort').value = whSort;
$('tr-kind').onchange = e => { trKind = e.target.value; store.set('tr-kind', trKind); paintTrades(); paintMarketState(); };
$('wh-sort').onchange = e => { whSort = e.target.value; store.set('wh-sort', whSort); paintWhales(); };
function connectMarket() {
  if (marketSocket) { marketSocket.onclose = marketSocket.onmessage = null; marketSocket.close(); }
  const id = view ? view.id : '';
  trades = []; flow = []; whaleList = []; lastMarket = null; counted = null;
  const ws = marketSocket = new WebSocket(`ws://${location.host}/ws/market?` + new URLSearchParams({ id }));
  let first = true;
  ws.onmessage = e => {
    const m = lastMarket = JSON.parse(e.data); marketAt = Date.now();
    applyLive(m.live, m.gone);
    if (!counted || m.at - counted.at >= 1000) { if (counted) speed = Math.round((m.count - counted.count) / (m.at - counted.at) * 1000); counted = { at: m.at, count: m.count }; }
    if (m.flow.length) flow = [...flow, ...m.flow].sort((a, b) => a.time - b.time).slice(-60);
    if (m.trades?.length) trades = [...trades, ...m.trades].slice(-60);
    if (m.whales.length) {
      whaleList = [...whaleList, ...m.whales].sort((a, b) => a.time - b.time).slice(-20000);
      if (!first) alertWhales(m.whales.filter(w => w.value >= whaleMin && Date.now() - w.time < 60000));
      dispatchEvent(new CustomEvent('whales', { detail: { rows: m.whales, first } }));
    }
    if (m.moves?.length) { const fresh = m.moves.filter(x => Date.now() - x.time < 600000).slice(-3); for (const x of fresh) addAlert(x.time, `${ticker(x.id)} moved ${signed(x.pct, 2)}% in the last minute, now ${x.price.toLocaleString('en-US', { maximumSignificantDigits: 7 })}`, first ? null : x.pct > 0, 'mv' + x.n, sourceOf(x.id)); }
    first = false;
    if (page === 'sum') { paintBook(); paintTrades(); if (m.whales.length || first) paintWhales(); paintMarketState(); }
  };
  ws.onclose = () => setTimeout(() => { if (marketSocket === ws) connectMarket(); }, 3000);
  paintBook(); paintTrades(); paintWhales(); paintMarketState();
}

function paintBook() {
  const b = lastMarket?.book, box = $('balance');
  if (!view) { box.replaceChildren(); noteRow($('ob'), 'Nothing is open yet', 4); $('ob-src').textContent = 'SOURCE --'; return; }
  if (!isCoin()) {
    if (!twin()) { box.replaceChildren(); noteRow($('ob'), noLive('order book'), 4); $('ob-src').textContent = 'SOURCE --'; return; }
  }
  if (!b?.bids) { box.replaceChildren(); noteRow($('ob'), b?.error ? `SOURCE DOWN: ${sourceOf(liveId())} (${b.error.reason})` : 'Waiting for the order book', 4); return; }
  const near = b.bands[band], w = near || (b.reach < +band ? b.seen : null), digits = liveDigits(b);
  if (w) {
    const share = w.buy / (w.buy + w.sell) * 100, l = el('span', `Buyers ${num(share, 0)}%  ${usd(w.buy)}`), r = el('span', `${usd(w.sell)}  ${num(100 - share, 0)}% Sellers`);
    l.style.flex = Math.max(share, 32); r.style.flex = Math.max(100 - share, 32); box.replaceChildren(l, r); box.title = near ? '' : `This book is short: it reaches ±${num(b.reach, 2)}%`;
  } else box.replaceChildren(el('span', `The book we receive reaches ±${num(b.reach, 2)}%. Choose a smaller range.`, 'none'));
  const biggest = Math.max(...b.bids.map(x => x[1]), ...b.asks.map(x => x[1]));
  $('ob').replaceChildren(...Array.from({ length: Math.max(b.bids.length, b.asks.length) }, (_, i) => {
    const [bp, bs] = b.bids[i] || [], [ap, as] = b.asks[i] || [];
    const bid = td(num(bp, digits), 'up'), ask = td(num(ap, digits), 'down');
    const fill = (cell, size, color, side) => { cell.style.backgroundImage = `linear-gradient(${color},${color})`; cell.style.backgroundSize = `${(size || 0) / biggest * 100}% 100%`; cell.style.backgroundPosition = side; };
    fill(bid, bs, '#0c5a2899', 'right'); fill(ask, as, '#8a1c1499', 'left'); ask.style.textAlign = 'left';
    return tr(td(short(bs)), bid, ask, td(short(as)));
  }));
}
function paintTrades() {
  const every = trKind === 'all'; ['Time', every ? 'Stock' : 'Price', every ? 'Price' : 'Size', 'Value'].forEach((t, i) => { $('tr-head').cells[i].textContent = t; });
  if (every) {
    $('tr-coin').textContent = '';
    if (!flow.length) return noteRow($('tr'), 'Waiting for trades', 4);
    return $('tr').replaceChildren(...flow.slice(-40).reverse().map(t => { const r = tr(td(clockTime(t.time)), td(ticker(t.id)), td(t.price.toLocaleString('en-US', { maximumSignificantDigits: 7 }) + (t.side === 'buy' ? ' ↑' : ' ↓'), t.side === 'buy' ? 'up' : 'down'), td(usd(t.value))); if (t.value >= whaleMin) r.classList.add('hot'); return r; }));
  }
  $('tr-coin').textContent = isCoin() ? view.symbol : twin() ? `${twin().symbol} 24/7 future` : '';
  if (!view) return noteRow($('tr'), 'Nothing is open yet', 4);
  if (!liveId()) return noteRow($('tr'), noLive('trades'), 4);
  if (!trades.length) return noteRow($('tr'), 'Waiting for trades', 4);
  const digits = liveDigits(lastMarket?.book);
  $('tr').replaceChildren(...trades.slice(-40).reverse().map(t => tr(td(clockTime(t.time)), td(num(t.price, digits) + (t.side === 'buy' ? ' ↑' : ' ↓'), t.side === 'buy' ? 'up' : 'down'), td(short(t.amount)), td(usd(t.value)))));
}
const seen = w => w.value >= whaleMin;
function paintWhales() {
  const all = whaleList.filter(seen), big = whSort === 'big' ? all.sort((a, b) => b.value - a.value).slice(0, 100) : all.slice(-100).reverse();
  if (!big.length) return noteRow($('wh'), `No trade over $${whaleMin.toLocaleString('en-US')} yet`, 4);
  $('wh').replaceChildren(...big.map(t => {
    const r = tr(td(clockTime(t.time)), td(ticker(t.id)), td(t.price.toLocaleString('en-US', { maximumSignificantDigits: 7 }) + (t.side === 'buy' ? ' ↑' : ' ↓'), t.side === 'buy' ? 'up' : 'down'), td(usd(t.value)));
    if (t.value >= whaleMin * 10) r.classList.add('hot');
    return r;
  }));
}
function paintMarketState() {
  const m = lastMarket, lost = !m || Date.now() - marketAt > 5000;
  const status = s => lost ? 'NOT LIVE' : s?.error ? `SOURCE DOWN SINCE ${clockTime(s.error.at)} (${s.error.reason}), RETRYING` : s?.received ? `RECEIVED ${clockTime(s.received)} | LIVE` : 'CONNECTING';
  const liveNow = view && liveId();
  $('twin').hidden = !twin() || liveMode;
  if (twin()) { const t = twin(); $('twin').replaceChildren(el('span', `${t.symbol} 24/7 FUTURE`), el('b', num(t.price, Math.max(2, (String(t.price).split('.')[1] || '').length))), el('span', t.pct == null ? '' : `${signed(t.pct, 2)}% in 24h`, tone(t.pct)), el('small', `Not the stock exchange: a future that follows ${view.name}. SOURCE Hyperliquid ${clockTime(t.at)}`)); }
  if (liveNow) {
    const tape = m?.tapes[liveNow], gap = tape?.gaps.at(-1);
    const short20 = m?.book?.reach != null && m.book.reach < +band ? ` | REACHES ±${num(m.book.reach, 2)}% ONLY` : '';
    $('ob-src').textContent = `SOURCE ${sourceOf(liveNow)} | ${status(m?.book)}${short20}`;
    $('tr-src').textContent = `SOURCE ${sourceOf(liveNow)} | ${status(tape)}` + (gap ? ` | SOME TRADES MISSED ${clockTime(gap.from)} TO ${clockTime(gap.to)}` : '');
  } else $('tr-src').textContent = 'SOURCE --';
  if (trKind === 'all') $('tr-src').textContent = lost ? 'NOT LIVE' : 'SOURCE Hyperliquid 24/7 futures | YOUR STOCKS AND INDICES, OVER $50';
  if (lost) speed = null;
  const all = Object.entries(m?.tapes || {}), bad = all.filter(([, t]) => t.error).map(([i]) => ticker(i)), gaps = all.filter(([, t]) => t.gaps.length).map(([i]) => ticker(i));
  $('wh-src').textContent = lost ? 'NOT LIVE, RECONNECTING' : `${[...new Set(all.map(([i]) => sourceOf(i)))].join(', ')} | WATCHING ${all.length} MARKETS`.replace('Hyperliquid 24/7 futures', 'Hyperliquid') + (bad.length ? ` | DOWN: ${bad.join(' ')}` : '') + (gaps.length ? ` | SOME TRADES MISSED: ${gaps.join(' ')}` : '');
  $('wh-src').title = 'Watching ' + all.map(([i]) => ticker(i)).join(' ');
  for (const [box, old] of [['ob', lost || m?.book?.error], ['balance', lost || m?.book?.error], ['tr', lost || (trKind !== 'all' && m?.tapes[liveNow]?.error)], ['wh', lost]]) $(box).classList.toggle('old', !!old);
}
setInterval(() => { if (page === 'sum') paintMarketState(); }, 2000);

let audio = null;
function beep(high) {
  if (!sound || !audio) return;
  const o = audio.createOscillator(), g = audio.createGain();
  o.frequency.value = high ? 880 : 440; g.gain.setValueAtTime(0.08, audio.currentTime); g.gain.exponentialRampToValueAtTime(0.0001, audio.currentTime + 0.25);
  o.connect(g).connect(audio.destination); o.start(); o.stop(audio.currentTime + 0.25);
}
$('sound').onclick = () => { sound = !sound; audio ??= new AudioContext(); $('sound').textContent = `98) Sound ${sound ? 'on' : 'off'}`; $('sound').setAttribute('aria-pressed', sound); beep(true); };
let hotTimer = 0;
function alertWhales(big) {
  if (!big.length) return;
  const w = big.reduce((a, b) => b.value > a.value ? b : a);
  addAlert(w.time, `${ticker(w.id)} ${usd(w.value)} ${w.side === 'buy' ? 'bought' : 'sold'} in one trade at ${w.price.toLocaleString('en-US', { maximumSignificantDigits: 7 })}`, w.side === 'buy', 'wh' + w.n, sourceOf(w.id));
}
let alertList = [];
// up: true or false makes a sound and lights the strip, null adds it quietly (something from before this page opened)
function addAlert(time, text, up, key, source) {
  if (alertList.some(a => a.key === key)) return;
  alertList = [{ time, text, key, source }, ...alertList].sort((a, b) => b.time - a.time).slice(0, 3);
  $('alerts').replaceChildren(el('b', 'ALERT'), ...alertList.map((a, i) => { const s = el('span', `${clockTime(a.time)} ${a.text}`, i ? 'then' : 'now'); s.title = `Source: ${a.source}`; return s; }));
  if (up == null) return;
  $('alerts').classList.add('hot'); clearTimeout(hotTimer); hotTimer = setTimeout(() => $('alerts').classList.remove('hot'), 4000);
  beep(up);
}

// ---------- headlines along the bottom
let headlines = null, bandAt = 0;
const bandTime = t => { const d = new Date(t), two = n => String(n).padStart(2, '0'); return d.toDateString() === new Date().toDateString() ? `${two(d.getHours())}:${two(d.getMinutes())}` : `${two(d.getMonth() + 1)}/${two(d.getDate())}`; };
async function loadHeadlines() {
  try { headlines = await api('headlines'); paintBand(0); }
  catch (e) { if (!headlines) $('band-news').replaceChildren(el('p', e.message)); }
}
function paintBand(step = 1) {
  const l = headlines?.data.filter(n => n.market).slice(0, 24); if (!l?.length) return;
  bandAt = (bandAt + step) % l.length;
  $('band-news').classList.toggle('old', !!headlines.stale);
  $('band-news').title = `Source: newsrooms on Bluesky, received ${clockTime(headlines.received)}${headlines.stale ? ' | ' + headlines.stale : ''}`;
  $('band-news').replaceChildren(...[0, 1, 2].filter(k => k < l.length).map(k => {
    const j = (bandAt + k) % l.length, n = l[j], a = el('a'); a.href = n.url; a.target = '_blank'; a.rel = 'noopener noreferrer';
    a.append(el('span', String(1001 + j)), el('span', bandTime(n.time)), el('span', n.publisher), el('span', n.title)); return a;
  }));
}
loadHeadlines(); setInterval(() => { if (!document.hidden) loadHeadlines(); }, 60000);
setInterval(() => { if (!document.hidden && !$('band-news').matches(':hover,:focus-within')) paintBand(); }, 4000);

// ---------- start
pages.sum = { open: () => { loadProfile(); paintBook(); paintTrades(); paintWhales(); paintMarketState(); } };
let marketFor = null;
addEventListener('market-changed', () => {
  $('r-sec').textContent = view.symbol;
  if (marketFor !== view.id) { marketFor = view.id; connectMarket(); }
  pages[page]?.changed ? pages[page].changed() : pages[page]?.open?.();
});
