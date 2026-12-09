/* THE SPREAD SCANNER window: every spread in the catalogue, read from
 * IBKR on the engine's schedule, scored and ranked (`scanner.py`).
 *
 * A screen on past daily closes, not a signal: nothing is built or
 * recorded from here. "Build pair" opens the picker with both legs, and
 * the trader decides.
 */

(function () {
  'use strict';

  var UI = window.MT5Trader;
  var DASH = '—';
  var local = {body: null, error: null, asking: false, timer: null,
               all: false};

  function esc(value) {
    return String(value === null || value === undefined ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function num(value, digits) {
    return value === null || value === undefined ? DASH
      : UI.fmt(value, digits);
  }

  function money(value) {
    if (value === null || value === undefined) { return DASH; }
    return (value < 0 ? '−$' : '$') +
      Math.round(Math.abs(value)).toLocaleString('en-US');
  }

  function when(at) {
    if (!at) { return DASH; }
    var d = new Date(at * 1000);
    var pad = function (n) { return (n < 10 ? '0' : '') + n; };
    return d.getUTCFullYear() + '-' + pad(d.getUTCMonth() + 1) + '-' +
      pad(d.getUTCDate()) + ' ' + pad(d.getUTCHours()) + ':' +
      pad(d.getUTCMinutes()) + ' UTC';
  }

  function node() {
    var existing = document.querySelector('.window.scanwin');
    if (existing) { return existing; }
    var panel = document.createElement('section');
    panel.className = 'window scanwin';
    panel.innerHTML =
      '<div class="titlebar"><span class="swatch"></span>' +
      '<span class="title">Spread scanner</span><span class="winbtns">' +
      '<button class="winbtn close">&times;</button></span></div>' +
      '<div class="sc-head"><button class="btn sc-run">Scan now</button> ' +
      '<label class="sc-all-l"><input type="checkbox" class="sc-all"> ' +
      'show every spread</label> <span class="sc-status"></span></div>' +
      '<div class="sc-body"></div>';
    panel.querySelector('.close').addEventListener('click', function () {
      UI.closePanel(UI.panelId('scanner'));
    });
    panel.addEventListener('click', onClick);
    panel.addEventListener('change', function (e) {
      if (e.target.classList.contains('sc-all')) {
        local.all = e.target.checked;
        draw();
      }
    });
    document.getElementById('desktop').appendChild(panel);
    ask(false);
    return panel;
  }

  function ask(refresh) {
    if (local.asking) { return; }
    local.asking = true;
    fetch('/api/command', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({kind: 'spread_scan',
                            payload: {refresh: !!refresh}})
    }).then(function (r) { return r.json(); }).then(function (sent) {
      if (!sent.ok) { throw new Error(sent.error || 'refused'); }
      var tries = 0;
      (function poll() {
        fetch('/api/result/' + sent.id).then(function (r) {
          return r.json();
        }).then(function (result) {
          if (result && result.pending && ++tries < 120) {
            return window.setTimeout(poll, 250);
          }
          local.asking = false;
          local.body = (result && result.data) || null;
          local.error = result && result.ok === false
            ? (result.error || 'refused') : null;
          draw();
          // While it reads, look again every 5 s.
          window.clearTimeout(local.timer);
          if (local.body && local.body.reading &&
              document.querySelector('.window.scanwin')) {
            local.timer = window.setTimeout(function () { ask(false); },
                                            5000);
          }
        });
      })();
    }).catch(function (err) {
      local.asking = false;
      local.error = String(err.message || err);
      draw();
    });
  }

  function zCell(row) {
    if (row.z === null || row.z === undefined) { return DASH; }
    var cls = Math.abs(row.z) >= 2 ? (row.z > 0 ? 'sc-hi' : 'sc-lo') : '';
    return '<b class="' + cls + '">' + (row.z > 0 ? '+' : '') +
      UI.fmt(row.z, 2) + '</b>';
  }

  function replayCell(row) {
    var r = row.replay;
    if (!r) { return DASH; }
    return r.trades + ' · ' + (r.wins === null || r.wins === undefined
      ? DASH : r.wins + ' won') + ' · ' + money(r.net) +
      (r.worst !== null && r.worst !== undefined && r.worst < 0
        ? ' <small>worst ' + money(r.worst) + '</small>' : '');
  }

  function verdict(row) {
    if (row.candidate && row.stretched) {
      return '<span class="sc-tag sc-go">STRETCHED · ' +
        esc(row.side) + '</span>';
    }
    if (row.candidate) { return '<span class="sc-tag sc-watch">WATCH</span>'; }
    if (row.z === null || row.z === undefined) {
      return '<span class="sc-tag sc-none">NOT SCORED</span>';
    }
    return '<span class="sc-tag sc-pass">—</span>';
  }

  function html() {
    var body = local.body;
    if (local.error) {
      return '<p class="down">' + esc(local.error) + '</p>';
    }
    if (!body) { return '<p class="hint">asking the engine…</p>'; }
    var result = body.result;
    if (!result) {
      return '<p class="hint">No scan yet. ' + (body.every_hours
        ? 'The engine scans every ' + body.every_hours + ' h, the first a ' +
          'few minutes after it starts' : 'The schedule is off ' +
          '(SCAN_EVERY_HOURS = 0)') + ' - or press Scan now.</p>';
    }
    var rows = result.rows || [];
    var shown = local.all ? rows : rows.filter(function (r) {
      return r.candidate;
    });
    var out = '<table class="an-table sc-table"><thead><tr>' +
      '<th></th><th class="l">Spread</th><th class="l">Contracts</th>' +
      '<th title="Whole contracts, B : A">Ratio</th>' +
      '<th title="(spread - its mean of the last 60 days) / their ' +
      'deviation, at the last daily close">z</th>' +
      '<th title="Share of the last year’s days the spread was ' +
      'below the last close (ties half)">Past year</th>' +
      '<th title="Engle-Granger p-value (below 0.05: they have moved ' +
      'together)">Coint p</th><th title="Days for the spread to close ' +
      'half its gap to its mean">Half-life</th>' +
      '<th title="One day’s move of the spread, in money, at the ' +
      'whole-contract ratio">1 day σ</th>' +
      '<th title="Fees both ways plus ONE TICK of bid-ask on each leg ' +
      '(assumed - check the book in TT)">Round trip</th>' +
      '<th title="Walk-forward signal replay on daily closes: trades, ' +
      'won, net after the round trip">Replay</th><th></th></tr></thead>' +
      '<tbody>';
    if (!shown.length) {
      out += '<tr><td colspan="12" class="hint">Nothing passes today: no ' +
        'spread has both paid in the replay and a day’s move worth ' +
        'twice its round trip. Tick "show every spread" to see them ' +
        'all.</td></tr>';
    }
    shown.forEach(function (row) {
      var i = rows.indexOf(row);
      var a = row.a || {}, b = row.b || {};
      out += '<tr' + (row.candidate && row.stretched ? ' class="sc-row-go"'
        : '') + '><td>' + verdict(row) + '</td>' +
        '<td class="l"><b>' + esc(row.name) + '</b><br><small>' +
        esc(row.group) + ' · ' + esc(row.kind) + '</small></td>' +
        '<td class="l">' + esc(b.local_symbol || DASH) + ' / ' +
        esc(a.local_symbol || DASH) + '<br><small>' +
        esc(b.exchange || '') + (a.exchange && a.exchange !== b.exchange
          ? ' / ' + esc(a.exchange) : '') + '</small></td>' +
        '<td>' + (row.ratio ? esc(row.ratio.label) : DASH) + '</td>' +
        '<td>' + zCell(row) + '</td>' +
        '<td>' + (row.pct === null || row.pct === undefined ? DASH
          : UI.fmt(row.pct, 0) + '%') + '</td>' +
        '<td>' + num(row.coint_p, 2) + '</td>' +
        '<td>' + (row.half_life_days === null ||
          row.half_life_days === undefined ? DASH
          : UI.fmt(row.half_life_days, 1) + 'd') + '</td>' +
        '<td>' + money(row.sigma_day_money) + '</td>' +
        '<td>' + money(row.round_trip) + '</td>' +
        '<td>' + replayCell(row) + '</td>' +
        '<td>' + (row.z !== null && row.z !== undefined && a.con_id &&
          b.con_id ? '<button class="btn sc-build" data-i="' + i +
          '">Build pair</button>' : '') + '</td></tr>' +
        (row.note ? '<tr class="sc-note"><td></td><td colspan="11" ' +
          'class="l"><small>' + esc(row.note) + '</small></td></tr>' : '');
    });
    out += '</tbody></table>';
    var rules = result.rules || {};
    out += '<div class="note">As of the last daily close; scanned ' +
      when(result.at) + (body.next_at ? ' · next ' + when(body.next_at)
        : '') + ' · ' + result.asked + ' request(s) to IBKR. ' +
      '<b>STRETCHED</b>: |z| ≥ ' + rules.entry_z + ', and the replay ' +
      'made money over at least ' + rules.min_trades + ' trades with one ' +
      'day’s move worth at least ' + rules.min_multiple + 'x the ' +
      'round trip. <b>WATCH</b>: passes, not stretched now. The replay ' +
      'walks forward (each day only the days before it), in at |z| ≥ ' +
      rules.entry_z + ', out back at the mean, at |z| ≥ ' +
      rules.stop_z + ' or after ' + rules.max_hold + ' days. ' +
      esc(result.say) + '</div>';
    return out;
  }

  function status() {
    var body = local.body || {};
    if (body.reading) {
      return '<span class="hint">scanning — ' + esc(body.progress ||
        '') + '</span>';
    }
    if (body.progress) {
      return '<span class="down">' + esc(body.progress) + '</span>';
    }
    return '';
  }

  function draw() {
    var panel = document.querySelector('.window.scanwin');
    if (!panel) { return; }
    panel.querySelector('.sc-body').innerHTML = html();
    panel.querySelector('.sc-status').innerHTML = status();
    panel.querySelector('.sc-run').disabled = !!(local.body &&
                                                 local.body.reading);
  }

  function onClick(e) {
    if (e.target.closest('.sc-run')) {
      local.body = dict(local.body, {reading: true, progress: 'starting'});
      draw();
      return ask(true);
    }
    var build = e.target.closest('.sc-build');
    if (build && local.body && local.body.result) {
      var row = local.body.result.rows[Number(build.dataset.i)];
      if (row && window.NexusPicker) {
        window.NexusPicker.open({a: row.a, b: row.b});
      }
    }
  }

  function dict(base, extra) {
    var out = {};
    Object.keys(base || {}).forEach(function (k) { out[k] = base[k]; });
    Object.keys(extra).forEach(function (k) { out[k] = extra[k]; });
    return out;
  }

  window.MT5Scanner = {
    render: function () { node(); },
    html: html, local: local, ask: ask
  };
})();
