'use strict';
// 11) Paper bot, the harder test and the recording status.
let botBusy = false, botAsk = '', botPlot = '';
box('p-bot', ...['bot-top', 'bot-chart', 'bot-tables', 'bot-hard', 'bot-rec'].map(id => Object.assign(el('div'), { id })));

async function botDo(what) {
  if (botBusy) return;
  botBusy = true; botAsk = '';
  try {
    const r = await fetch('/api/bot/' + what, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }), d = await r.json();
    if (!r.ok) throw new Error(d.error);
    say('');
  } catch (e) { say(e.message); }
  botBusy = false; paintBot();
}

function botButton(text, what, off, sure) {
  const x = el('button', botAsk === what ? 'Press again to confirm' : text);
  x.type = 'button'; x.disabled = off;
  x.onclick = () => {
    if (!sure || botAsk === what) return botDo(what);
    botAsk = what; paintBot();
    setTimeout(() => { if (botAsk === what) { botAsk = ''; if (page === 'bot') paintBot(); } }, 5000);
  };
  return x;
}

function botState(b, s, on) {
  if (!b.installed) return 'freqtrade is not installed';
  if (b.mode === 'halted') return 'STOPPED BY THE TOTAL LOSS LIMIT';
  if (b.mode === 'stop') return 'STOPPING, SELLING EVERYTHING';
  if (!on) return 'OFF';
  return s ? s.reason : 'STARTING, ABOUT HALF A MINUTE';
}

async function paintBot() {
  let b;
  try { b = await api('bot'); } catch (e) { return box('bot-top', el('div', e.message, 'alert')); }
  const s = b.status, coin = p => p.split('/')[0], on = b.mode === 'run' || b.mode === 'stop', late = on && s && b.at - s.alive > 120000;
  const bar = el('div', null, 'form');
  bar.append(botButton('Start paper bot', 'start', on || b.mode === 'halted' || !b.installed), botButton('Stop and sell all', 'stop', b.mode !== 'run', true),
    botButton('Start over', 'again', on || !s, true), el('span', botState(b, s, on)));
  const top = [bar, note(`Pretend money only: $${num(b.capital, 0)} at live prices, no keys, no real orders. It owns ${b.pairs.map(coin).join(' and ')} while the daily close is above the ${b.params[0]}-day average, and holds dollars otherwise. Costs ${num(b.cost, 2)}% on every buy and sell. No new buys for the day after a loss of ${b.daily}%; everything is sold ${b.total}% below its highest value.`)];
  const bad = b.error || (on && s && s.error) || (late ? `THE BOT HAS NOT ANSWERED SINCE ${when(s.alive)}` : '');
  if (bad) top.unshift(el('div', bad, 'alert'));
  if (s && s.time) {
    const p = (s.equity / s.capital - 1) * 100, h = (s.hold / s.capital - 1) * 100;
    top.push(table(['Since ' + when(s.started), 'Value now', 'Result', 'Today', 'Below its high'], [
      tr(td('Paper bot'), td('$' + num(s.equity, 2)), pctCell(p, 2), pctCell(s.today, 2), pctCell(s.fall, 2)),
      tr(td('Just holding'), td('$' + num(s.hold, 2)), pctCell(h, 2), td('--'), td('--'))]));
    top.push(src(`SOURCE Binance prices, freqtrade paper account | ${on && !late && !s.error ? 'CHECKED' : 'OLD, FROM'} ${when(s.time)}`));
  }
  box('bot-top', ...top);
  paintBotChart(b, s);
  const out = [];
  if (s && s.signals) {
    out.push(table(['Coin', 'Price now', 'Daily close', `${b.params[0]}-day average`, 'Rule says', 'Bot owns', 'Profit'], b.pairs.map(p => {
      const g = s.signals[p], o = s.open.find(x => x.pair === p);
      return tr(td(coin(p)), td(num(s.prices[p], 2)), td(g ? num(g.close, 2) : '--'), td(g && g.line ? num(g.line, 2) : '--'),
        td(!g ? '--' : g.own ? 'OWN IT' : 'WAIT', g && g.own ? 'up' : ''), td(o ? num(o.amount, 5) : 'nothing'), o ? pctCell(o.profit, 2) : td('--'));
    })));
    out.push(s.closed.length
      ? table(['Finished trades', 'Bought', 'Sold', 'Buy price', 'Sell price', 'Profit', 'Why sold'], s.closed.map(t =>
        tr(td(coin(t.pair)), td(when(t.from)), td(when(t.to)), td(num(t.bought, 2)), td(num(t.sold, 2)), pctCell(t.profit, 2), td(t.why === 'exit_signal' ? 'rule' : t.why))))
      : note('No finished trades yet. This rule trades rarely: expect a few trades in three months, sometimes none.'));
  }
  box('bot-tables', ...out);
}

function paintBotChart(b, s) {
  const key = b.history.length + '|' + (b.history[0]?.[0] || 0);
  if (b.history.length < 2) { dropChart('bot'); botPlot = ''; box('bot-chart', ...(s ? [note('The chart starts after the first hour.')] : [])); return; }
  if (key === botPlot && charts.bot) return;
  botPlot = key;
  const k = el('p', null, 'key'), line = i => b.history.map(x => ({ time: Math.floor(x[0] / 1000), value: x[i] / b.capital })).filter((x, n, a) => !n || x.time > a[n - 1].time);
  for (const [t, c] of [['Paper bot', '#ffa028'], ['Just holding', '#7fbfff']]) { const e = el('span'), i = el('i'); i.style.background = c; e.append(i, t); k.append(e); }
  box('bot-chart', k, plot('bot', [{ color: '#7fbfff', data: line(2) }, { color: '#ffa028', data: line(1) }], { percent: true }));
}

let hardAt = 0;
async function paintHard() {
  if (Date.now() - hardAt < 3600000) return;
  hardAt = Date.now();
  const title = () => el('h2', 'The harder test');
  box('bot-hard', title(), note('Running on every coin in your list. This takes up to a minute.'));
  let r;
  try { r = await api('robust'); } catch (e) { hardAt = 0; return box('bot-hard', title(), el('div', e.message, 'alert')); }
  const d = r.data, h = d.hold, ys = Object.keys(h.years), w = el('div');
  const rows = d.rules.map(x => tr(td(x.name), pctCell(x.return, 0), pctCell(x.drop, 0), td(`${x.beat_coins} of ${d.coins}`), td(`${num(x.luck, 0)}%`), ...ys.map(y => pctCell(x.years[y], 0))));
  rows.push(tr(td('Just holding'), pctCell(h.return, 0), pctCell(h.drop, 0), td('--'), td('--'), ...ys.map(y => pctCell(h.years[y], 0))));
  w.style.overflowX = 'auto'; w.append(table(['Rule', 'Return', 'Worst fall', 'Coins beaten', 'Beats luck', ...ys], rows));
  box('bot-hard', title(), w,
    note('Settings for each year were chosen from earlier years only. "Beats luck" compares the rule with 500 copies that trade just as often at random times: near 50% means no skill, and with four rules tried even 95% can be chance. These coins are the ones still popular today, so every result looks better than it would have been at the time.'),
    src(`SOURCE ${r.source}, daily candles ${d.from} TO ${d.to}, ${d.coins} coins in equal shares each year, cost ${num(d.cost, 2)}% a side | CALCULATED ${when(r.received)}${d.down.length ? ' | MISSING: ' + d.down.map(ticker).join(' ') : ''}`));
}

async function paintRec() {
  const title = el('h2', 'Recording for later tests');
  let r;
  try { r = await api('recorder'); } catch (e) { return box('bot-rec', title, el('div', e.message, 'alert')); }
  const hours = r.covered.map(c => c.ms / 3600000), parts = r.covered.reduce((a, c) => a + c.parts, 0);
  const cover = hours.length ? ` Trades are covered for ${num(Math.min(...hours), 1)} to ${num(Math.max(...hours), 1)} hours per coin, in ${parts} unbroken stretches.` : '';
  const kids = [title];
  if (r.error) kids.push(el('div', r.error, 'alert'));
  kids.push(note(`Saved on this computer: ${num(r.trades, 0)} trades over $${num(r.floor, 0)}, and ${num(r.books, 0)} order book pictures (one per coin every ${r.every / 60} minutes).${cover} It records only while the terminal is running, and every break is noted.`),
    src(`SOURCE exchanges, public data | SAVED ${r.saved ? when(r.saved) : '--'} | ${num(r.size / 1048576, 1)} MB`));
  box('bot-rec', ...kids);
}

addPage('bot', 'Bot', 'Paper Bot, Pretend Money', { open() { paintBot(); paintRec(); paintHard(); }, changed() {} });
setInterval(() => { if (!document.hidden && page === 'bot' && !botBusy) paintBot(); }, 5000);
setInterval(() => { if (!document.hidden && page === 'bot') paintRec(); }, 30000);
