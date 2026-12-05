/* The Risk page: the book's risk as the engine reads it (snapshot.risk),
 * polled from /api/status. Reads only; the one write is the limits form,
 * to /api/settings like every other setting. Unmeasured is not zero:
 * a missing figure is a dash, never 0.00. */
(function () {
  'use strict';

  const DASH = '—';
  const $ = (id) => document.getElementById(id);

  function esc(text) {
    return String(text == null ? '' : text)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }
  function money(v, dp) {
    if (v === null || v === undefined || !isFinite(v)) return DASH;
    return Number(v).toLocaleString('en-US', {
      minimumFractionDigits: dp || 0, maximumFractionDigits: dp || 0});
  }
  function pct(v, dp) {
    if (v === null || v === undefined || !isFinite(v)) return DASH;
    return Number(v).toFixed(dp === undefined ? 2 : dp) + '%';
  }
  function num(v, dp) {
    if (v === null || v === undefined || !isFinite(v)) return DASH;
    return Number(v).toFixed(dp === undefined ? 4 : dp);
  }
  function state(s) {
    const word = s || 'UNMEASURED';
    return `<span class="st st-${esc(word.replace(/ /g, '-'))}">${esc(word)}</span>`;
  }
  function bar(row) {
    if (!row || row.used === null || row.used === undefined) return '';
    const width = Math.max(0, Math.min(100, row.used * 100));
    return `<div class="rk-bar ${esc(row.state || '')}"><i style="width:${width.toFixed(1)}%"></i></div>`;
  }

  function banner(text, bad) {
    const el = $('rk-banner');
    el.hidden = !text;
    el.textContent = text || '';
    el.classList.toggle('bad', !!bad);
  }

  function tiles(risk) {
    const dd = risk.drawdown || {};
    const cells = [
      ['Capital managed', money(risk.capital),
       risk.capital ? '' : 'not set - no limit applies'],
      ['Equity', money(dd.equity), dd.open_pnl === null && risk.capital
        ? 'open P&L not marked' : 'realized + open'],
      ['Peak', money(dd.peak), ''],
      ['Drawdown', pct(dd.pct, 1), state(dd.state)],
      ['New-entry size', dd.multiplier === null || dd.multiplier === undefined
        ? DASH : (dd.multiplier * 100).toFixed(0) + '%',
       `half at ${pct(dd.half_pct, 0)}, stop at ${pct(dd.stop_pct, 0)}`],
      ['Risk per trade (VOL)', pct(risk.per_trade_pct),
       risk.capital ? money(risk.capital * (risk.per_trade_pct || 0) / 100)
         + ' a day' : DASH],
    ];
    $('rk-tiles').innerHTML = cells.map(([k, v, s]) =>
      `<div class="rk-tile"><div class="k">${esc(k)}</div>` +
      `<div class="v">${v}</div><div class="s">${s}</div></div>`).join('');
    if (dd.note) $('rk-tiles').insertAdjacentHTML('beforeend',
      `<div class="rk-muted" style="grid-column:1/-1">${esc(dd.note)}</div>`);
  }

  function limitRow(label, row) {
    row = row || {};
    return `<tr><td>${esc(label)}</td><td class="n">${money(row.money)}</td>` +
      `<td class="n">${pct(row.pct)}</td>` +
      `<td class="n">${row.limit_pct ? pct(row.limit_pct) : 'off'}</td>` +
      `<td>${bar(row)}</td><td>${state(row.state)}</td></tr>`;
  }

  function limits(risk) {
    let html = '<tr><th>Measure</th><th>Money</th><th>% capital</th>' +
      '<th>Limit</th><th>Used</th><th>State</th></tr>';
    html += limitRow('Book (all pairs)', risk.book);
    (risk.sectors || []).forEach((s) => {
      html += limitRow(`Sector: ${s.name}  (${(s.pairs || []).join(', ')})`, s);
    });
    html += limitRow('Margin tied up', risk.margin);
    $('rk-limits').innerHTML = html;
  }

  function vars(risk) {
    const st = risk.stress || {};
    const rows = [
      ['1-day sigma, diversified', money(risk.book && risk.book.money)],
      ['1-day sigma, if every spread moved together', money(risk.undiversified)],
      ['Diversification (undiversified / diversified)',
       risk.diversification ? risk.diversification.toFixed(2) + 'x' : DASH],
      ['VaR 95% (normal, 1.645 sigma)', money(risk.var95)],
      ['VaR 99% (normal, 2.326 sigma)', money(risk.var99)],
      [`Historical VaR 95% (today's positions through ${st.days || 0} real days)`,
       money(st.var95)],
      ['Worst of those days', money(st.worst) + (st.worst_day
        ? '  (' + new Date(st.worst_day * 1000).toISOString().slice(0, 10) + ')'
        : '')],
    ];
    $('rk-var').innerHTML = rows.map(([k, v]) =>
      `<tr><td>${esc(k)}</td><td class="n">${esc(v)}</td></tr>`).join('');
  }

  function blocks(risk) {
    const items = (risk.blocks || []).map((b) =>
      `<li><b>${esc(b.pair)}</b> ${esc(b.side)} ${esc(b.qty)}: ${esc(b.reason)}</li>`);
    (risk.unmeasured || []).forEach((name) => items.push(
      `<li>${esc(name)}: has a position and no measured daily move - ` +
      'the book cannot be measured, so entries wait</li>'));
    (risk.guessed || []).forEach((name) => items.push(
      `<li class="rk-muted">correlation ${esc(name)}: too few common days - taken as 1</li>`));
    $('rk-blocks').innerHTML = items.length ? items.join('')
      : '<li class="rk-muted">nothing - every limit has room</li>';
  }

  function pairs(risk) {
    const sizing = risk.sizing || {};
    let html = '<tr><th>Pair</th><th>Sector</th><th>Net qty</th>' +
      '<th>Sigma/day</th><th>EWMA</th><th>Window</th><th>k</th>' +
      '<th>1 spread/day</th><th>Risk now</th><th>% capital</th>' +
      '<th>State</th><th>Legs corr. recent / normal</th>' +
      '<th>VOL size</th><th>Note</th></tr>';
    (risk.pairs || []).forEach((p) => {
      const vol = sizing[p.name];
      html += `<tr><td>${esc(p.name)}</td><td>${esc(p.sector)}</td>` +
        `<td class="n">${esc(p.net_qty)}</td><td class="n">${num(p.sigma)}</td>` +
        `<td class="n">${num(p.sigma_ewma)}</td><td class="n">${num(p.sigma_window)}</td>` +
        `<td class="n">${money(p.k, 2)}</td><td class="n">${money(p.sigma_per_qty)}</td>` +
        `<td class="n">${money(p.money)}</td><td class="n">${pct(p.pct)}</td>` +
        `<td>${state(p.state)}</td>` +
        `<td class="n">${legs(p.legs)}</td>` +
        `<td class="n">${vol ? (vol.qty === null ? DASH : esc(vol.qty)) : ''}</td>` +
        `<td class="note">${esc((vol && vol.note) || p.note ||
          (p.days ? p.days + ' days of daily closes' : ''))}</td></tr>`;
    });
    $('rk-pairs').innerHTML = html;
  }

  function legs(reading) {
    if (!reading || !reading.on) return '<span class="rk-muted">off</span>';
    const text = num(reading.recent, 2) + ' / ' + num(reading.long, 2);
    if (reading.state === 'BROKEN') {
      return `${text} <span class="st st-BREACH" title="${esc(reading.reason)}">PAUSED</span>`;
    }
    return reading.state === 'HOLDING' ? `${text} <span class="st st-OK">OK</span>` : text;
  }

  function corr(risk) {
    const names = (risk.pairs || []).map((p) => p.name);
    if (names.length < 2) {
      $('rk-corr').innerHTML = '<span class="rk-muted">one pair - nothing to correlate</span>';
      return;
    }
    const at = {};
    (risk.correlations || []).forEach((c) => {
      at[c.a + '\u0000' + c.b] = c.rho;
      at[c.b + '\u0000' + c.a] = c.rho;
    });
    let html = '<table><tr><th></th>' +
      names.map((n) => `<th>${esc(n)}</th>`).join('') + '</tr>';
    names.forEach((a) => {
      html += `<tr><th>${esc(a)}</th>`;
      names.forEach((b) => {
        const rho = a === b ? 1 : at[a + '\u0000' + b];
        const known = rho !== null && rho !== undefined;
        const shade = known ? Math.abs(rho) : 0;
        const hue = known && rho < 0 ? '48,125,79' : '192,52,47';
        html += `<td style="background:rgba(${hue},${(shade * 0.45).toFixed(2)})">` +
          `${known ? rho.toFixed(2) : DASH}</td>`;
      });
      html += '</tr>';
    });
    $('rk-corr').innerHTML = html + '</table>';
  }

  const FIELDS = [
    ['CAPITAL_MANAGED', 'Capital managed'],
    ['RISK_PER_TRADE_PCT', 'Risk per trade %'],
    ['PAIR_RISK_LIMIT_PCT', 'Pair limit %'],
    ['SECTOR_RISK_LIMIT_PCT', 'Sector limit %'],
    ['BOOK_RISK_LIMIT_PCT', 'Book limit %'],
    ['MARGIN_LIMIT_PCT', 'Margin limit %'],
    ['DD_HALF_PCT', 'Drawdown: half size at %'],
    ['DD_STOP_PCT', 'Drawdown: stop entries at %'],
    ['RISK_DAYS', 'Days of daily closes'],
    ['TRACK_RECORD_FROM', 'Equity counted from (YYYY-MM-DD)'],
  ];
  let formFilled = false;

  function fillForm(settings) {
    if (formFilled) return;          // never overwrite what is being typed
    $('rk-fields').innerHTML = FIELDS.map(([name, label]) =>
      `<label>${esc(label)}<input name="${name}" ` +
      `value="${esc(settings[name] === null || settings[name] === undefined ? '' : settings[name])}"></label>`).join('');
    formFilled = true;
  }

  $('rk-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const fields = {};
    FIELDS.forEach(([name]) => {
      const raw = $('rk-form').elements[name].value.trim();
      if (name === 'TRACK_RECORD_FROM') fields[name] = raw;
      else if (raw !== '') fields[name] = Number(raw);
    });
    const bad = Object.entries(fields).filter(
      ([k, v]) => k !== 'TRACK_RECORD_FROM' && !isFinite(v));
    if (bad.length) {
      $('rk-saved').textContent = 'not a number: ' + bad.map((b) => b[0]).join(', ');
      return;
    }
    $('rk-saved').textContent = 'saving...';
    try {
      const reply = await fetch('/api/settings', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({fields})});
      const body = await reply.json();
      $('rk-saved').textContent = body.ok
        ? 'saved - in force now' + (body.restart_required && body.restart_required.length
          ? '; on restart: ' + body.restart_required.join(', ') : '')
        : 'not saved: ' + (body.error || reply.status);
    } catch (err) {
      $('rk-saved').textContent = 'not saved: ' + err;
    }
  });

  function render(snapshot) {
    const risk = snapshot && snapshot.risk;
    $('rk-clock').textContent = snapshot && snapshot.at
      ? new Date(snapshot.at * 1000).toLocaleTimeString() : '';
    if (!risk) {
      banner('The engine is not running - no risk reading. ' +
        'Start the desk; this page fills in on its own.', true);
      return;
    }
    if (risk.error) { banner(risk.error, true); return; }
    banner(risk.capital ? '' :
      'No capital managed is set: every limit and VOL sizing is off. ' +
      'Enter it below.', false);
    tiles(risk);
    limits(risk);
    vars(risk);
    blocks(risk);
    pairs(risk);
    corr(risk);
  }

  async function poll() {
    try {
      const reply = await fetch('/api/status', {cache: 'no-store'});
      render(await reply.json());
    } catch (err) {
      banner('The desk is not answering: ' + err, true);
    }
    setTimeout(poll, 2000);
  }
  // The form is filled from the saved settings, so it works with the
  // engine down too.
  fetch('/api/settings', {cache: 'no-store'})
    .then((r) => r.json()).then((body) => fillForm(body.settings || {}))
    .catch(() => {});
  poll();
}());
