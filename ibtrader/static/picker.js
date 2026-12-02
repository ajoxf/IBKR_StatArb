/* NEW PAIR: contracts and pairs are PICKED FROM IBKR, never typed.
 *
 * One window, W3's flow:
 *   1. Product - a search over the starting catalogue ("gold", "GC",
 *      "COMEX"), checked against IBKR when picked.
 *   2. Month - every listed month from IBKR, sorted by expiry, with the
 *      last trade date, days left, today's volume and open interest
 *      where IBKR gives them; the liquid month is marked, the trader picks.
 *   3. The same for leg B.
 *   4. The Pair check - both legs' facts, their market data, the hours
 *      overlap, expiries, beta from history, whole-contract ratios and
 *      whether one sigma clears the round trip. Saving is refused, with
 *      the reason, while anything that prices the pair fails.
 *
 * The saved key is IBKR's conId, always shown with the trading class,
 * multiplier and local symbol: GC and MGC differ only by those.
 */

(function () {
  'use strict';

  var UI = window.MT5Trader || {};
  var DASH = '—';
  var local = {legs: {a: null, b: null}, products: {a: [], b: []},
               months: {a: null, b: null}, check: null, choice: null,
               busy: false, error: null};

  function el(id) { return document.getElementById(id); }

  function esc(value) {
    return String(value === null || value === undefined ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function num(value, digits) {
    if (value === null || value === undefined || value !== value) {
      return DASH;
    }
    return Number(value).toLocaleString(undefined, {
      minimumFractionDigits: digits || 0, maximumFractionDigits: digits || 0});
  }

  function getJson(url, options) {
    return fetch(url, options).then(function (response) {
      return response.json().then(function (body) {
        body.status = response.status;
        return body;
      });
    }).catch(function (e) {
      return {ok: false, error: 'could not reach the web process: ' +
                                e.message};
    });
  }

  function node() {
    var box = el('picker');
    if (box) { return box; }
    box = document.createElement('div');
    box.id = 'picker';
    box.className = 'modal hidden';
    box.innerHTML =
      '<div class="modal-box picker-box">' +
      '<h2>New pair <small>picked from IBKR</small>' +
      '<button type="button" class="btn picker-close">&times;</button></h2>' +
      // TT's own name for the spread fills both legs: the contracts,
      // which one is bought (leg B) and the month, from IBKR's list.
      '<div class="picker-tt">From TT <input type="search" ' +
      'class="picker-tt-q" placeholder="the spread as TT names it: ' +
      'Feb27 RB-CL Crack · CL Feb27 - BZ Feb27 · CL Feb27-Mar27"> ' +
      '<button type="button" class="btn picker-tt-fill">Fill both legs' +
      '</button> <span class="picker-tt-why"></span></div>' +
      '<div class="picker-legs">' +
      ['a', 'b'].map(function (leg) {
        return '<div class="picker-leg" data-leg="' + leg + '">' +
          '<h3>Leg ' + leg.toUpperCase() + (leg === 'b'
            ? ' <small>spread = B − β × A</small>' : '') +
          '</h3><input type="search" class="picker-q" placeholder="' +
          'product: gold, GC, crude, COMEX…">' +
          '<div class="picker-products"></div>' +
          // ABOVE the months: IBKR lists 60-odd months of a product,
          // and a "Picked" line under them was off the bottom of the
          // screen - a pick looked like nothing happened.
          '<div class="picker-chosen"></div>' +
          '<div class="picker-months"></div></div>';
      }).join('') + '</div>' +
      '<div class="picker-options">History <select class="picker-days">' +
      '<option value="10">10 days</option><option value="30" selected>' +
      '30 days</option><option value="60">60 days</option></select> of ' +
      '<select class="picker-bar"><option value="5">5-min</option>' +
      '<option value="15" selected>15-min</option><option value="60">' +
      '1-hour</option></select> bars · ratios up to ' +
      '<input type="number" class="picker-cap" value="5" min="1" max="20">' +
      ' contracts a leg <button type="button" class="btn picker-run">' +
      'Check pair</button></div>' +
      '<div class="picker-check"></div>' +
      '<div class="picker-save-row">Name <input class="picker-name" ' +
      'placeholder="e.g. Gold / Silver"> <button type="button" ' +
      'class="btn picker-save" disabled>Save pair</button> ' +
      '<span class="picker-why"></span></div>' +
      '</div>';
    document.body.appendChild(box);
    box.addEventListener('click', onClick);
    box.addEventListener('input', onInput);
    box.addEventListener('change', onChange);
    box.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' && e.target.closest('.picker-tt-q')) {
        e.preventDefault();
        fillFromTT();
      }
    });
    return box;
  }

  function fillFromTT() {
    var box = node();
    var text = box.querySelector('.picker-tt-q').value.trim();
    var why = box.querySelector('.picker-tt-why');
    if (!text) {
      why.className = 'picker-tt-why down';
      why.textContent = 'type the spread as TT names it first';
      return;
    }
    why.className = 'picker-tt-why';
    why.textContent = 'asking IBKR for both contracts…';
    getJson('/api/tt_spread?q=' + encodeURIComponent(text))
      .then(function (body) {
        if (!body.ok) {
          why.className = 'picker-tt-why down';
          why.textContent = body.error || 'no answer';
          return;
        }
        why.className = 'picker-tt-why up';
        why.textContent = 'B ' + body.b.local_symbol + ' (bought) − A ' +
          body.a.local_symbol + ' — check the price below against TT';
        local.legs.a = body.a;
        local.legs.b = body.b;
        local.check = null;
        local.choice = null;
        renderLegs();
        ['a', 'b'].forEach(function (leg) {
          var input = box.querySelector('.picker-leg[data-leg="' + leg +
                                        '"] .picker-q');
          input.value = body[leg].product.code;
          loadMonths(leg, body[leg].product.code);
        });
        runCheck();
      });
  }

  function open(prefill) {
    var box = node();
    local.check = null;
    local.choice = null;
    local.error = null;
    local.rollFrom = (prefill || {}).roll_from || null;
    node().querySelector('h2').firstChild.textContent = local.rollFrom
      ? 'Roll ' + local.rollFrom + ' ' : 'New pair ';
    if (prefill) {
      ['a', 'b'].forEach(function (leg) {
        if (prefill[leg]) { local.legs[leg] = prefill[leg]; }
      });
    }
    box.classList.remove('hidden');
    renderLegs();
    renderCheck();
    if (local.legs.a && local.legs.b) { runCheck(); }
  }

  function close() { node().classList.add('hidden'); }

  // -- products and months ----------------------------------------------

  var searchTimer = {};

  function onInput(e) {
    if (e.target.closest('.picker-scale-a, .picker-scale-b')) {
      // Kept across a redraw (a ratio picked after a scale was typed),
      // and the spread line follows it as it is typed.
      local.scales = {a: scaleOf('a'), b: scaleOf('b'),
                      unit: ((local.check || {}).quote_scale || {}).unit};
      return renderSpreadNow();
    }
    var input = e.target.closest('.picker-q');
    if (!input) { return; }
    var leg = input.closest('.picker-leg').dataset.leg;
    window.clearTimeout(searchTimer[leg]);
    searchTimer[leg] = window.setTimeout(function () {
      getJson('/api/catalogue?q=' + encodeURIComponent(input.value))
        .then(function (body) {
          local.products[leg] = body.products || [];
          renderProducts(leg);
        });
    }, 150);
  }

  function renderProducts(leg) {
    var box = node().querySelector('.picker-leg[data-leg="' + leg +
                                   '"] .picker-products');
    box.innerHTML = (local.products[leg] || []).slice(0, 8)
      .map(function (p) {
        return '<button type="button" class="picker-product" data-code="' +
          esc(p.code) + '"><b>' + esc(p.code) + '</b> ' + esc(p.name) +
          ' <small>' + esc(p.exchange) + (p.ib_symbol !== p.code
            ? ' · IBKR symbol ' + esc(p.ib_symbol) : '') +
          '</small></button>';
      }).join('');
  }

  function loadMonths(leg, code) {
    var box = node().querySelector('.picker-leg[data-leg="' + leg +
                                   '"] .picker-months');
    box.innerHTML = '<div class="hint">asking IBKR for every listed ' +
      'month of ' + esc(code) + '…</div>';
    getJson('/api/contracts?symbol=' + encodeURIComponent(code))
      .then(function (body) {
        if (!body.ok) {
          box.innerHTML = '<div class="down">' + esc(body.error) + '</div>';
          return;
        }
        local.months[leg] = body.months;
        renderMonths(leg);
      });
  }

  function renderMonths(leg) {
    var box = node().querySelector('.picker-leg[data-leg="' + leg +
                                   '"] .picker-months');
    var rows = local.months[leg] || [];
    box.innerHTML = '<table class="picker-table"><thead><tr><th>Contract' +
      '</th><th>Last trade</th><th>Days</th><th title="today’s volume' +
      '">Vol</th><th title="open interest, where IBKR gives it">OI</th>' +
      '<th>Class · mult</th><th>conId</th></tr></thead><tbody>' +
      rows.map(function (row) {
        var picked = local.legs[leg] &&
          String(local.legs[leg].con_id) === String(row.con_id);
        return '<tr class="picker-month' + (row.liquid ? ' liquid' : '') +
          (picked ? ' picked' : '') +
          '" data-con="' + esc(row.con_id) + '"><td><b>' +
          esc(row.local_symbol) + '</b>' + (row.liquid
            ? ' <small class="up">liquid</small>' : '') + '</td><td>' +
          esc(row.last_trade_date) + '</td><td>' + num(row.days_left) +
          '</td><td>' + num(row.volume) + '</td><td>' +
          num(row.open_interest) + '</td><td>' + esc(row.trading_class) +
          ' · ' + esc(row.multiplier) + '</td><td>' + esc(row.con_id) +
          '</td></tr>';
      }).join('') + '</tbody></table>';
  }

  function renderLegs() {
    ['a', 'b'].forEach(function (leg) {
      var box = node().querySelector('.picker-leg[data-leg="' + leg +
                                     '"] .picker-chosen');
      var row = local.legs[leg];
      box.innerHTML = row ? 'Picked: <b>' + esc(row.local_symbol) +
        '</b> ' + esc(row.exchange) + ' · class ' +
        esc(row.trading_class) + ' · mult ' + esc(row.multiplier) +
        ' · conId ' + esc(row.con_id) : '<span class="hint">no ' +
        'contract picked yet</span>';
    });
  }

  // -- the Pair check -----------------------------------------------------------

  function options() {
    var box = node();
    return {days: box.querySelector('.picker-days').value,
            bar: box.querySelector('.picker-bar').value,
            cap: box.querySelector('.picker-cap').value};
  }

  function runCheck() {
    if (!local.legs.a || !local.legs.b) {
      local.error = 'pick a contract for both legs first';
      return renderCheck();
    }
    var o = options();
    local.busy = true;
    local.error = null;
    renderCheck();
    getJson('/api/pair_check', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({a: local.legs.a.con_id, b: local.legs.b.con_id,
                            window_days: o.days, bar_min: o.bar,
                            cap: o.cap})
    }).then(function (body) {
      local.busy = false;
      if (!body.ok) { local.error = body.error; local.check = null; }
      else {
        local.check = body;
        local.choice = body.chosen || null;
        local.scales = null;            // the new pair's own quoting
      }
      renderCheck();
    });
  }

  function checkRows(check) {
    return (check.checks || []).map(function (row) {
      return '<tr><td class="' + (row.status === 'FAIL' ? 'down'
        : row.status === 'WARN' ? 'warn' : 'up') + '">' +
        esc(row.status) + '</td><td>' + esc(row.name) + '</td><td>' +
        esc(row.message) + '</td></tr>';
    }).join('');
  }

  function price(x) {
    /* A price as IBKR gave it: up to 7 significant figures, nothing
     * rounded away that TT would show. */
    if (x === null || x === undefined || x !== x) { return DASH; }
    return String(Number(Number(x).toPrecision(7)));
  }

  function bidAsk(leg) {
    if (!leg || !leg.bid || !leg.ask) {
      return '<span class="down">no price</span>';
    }
    return price(leg.bid) + ' / ' + price(leg.ask);
  }

  function spreadNow() {
    /* The spread this pair would read NOW, the way its ladder reads it:
     * B x scale - beta x A x scale, from IBKR's live bid / ask, at the
     * chosen ratio. Shown to compare with TT before saving: a wrong
     * month or a leg the wrong way round is a number that does not
     * match. Selling the spread sells B at its bid and buys A at its
     * ask; buying it pays B's ask and sells A at its bid. */
    var check = local.check || {};
    var a = (check.legs || {}).a || {}, b = (check.legs || {}).b || {};
    var choice = local.choice;
    var sa = scaleOf('a'), sb = scaleOf('b');
    var head = '<b>Spread now</b> ' + esc(b.local_symbol || 'B') +
      (sb !== 1 ? ' &times; ' + sb : '') + ' &minus; β &times; ' +
      esc(a.local_symbol || 'A') + (sa !== 1 ? ' &times; ' + sa : '');
    if (!choice || !choice.effective_beta) {
      return head + ': ' + DASH + ' — pick a ratio';
    }
    if (!a.bid || !a.ask || !b.bid || !b.ask) {
      return head + ': ' + DASH + ' — ' + (!a.bid || !a.ask
        ? 'leg A' : 'leg B') + ' has no price from IBKR';
    }
    // The ratio's beta is in IBKR's own prices; quoted with scales it
    // is beta x sB / sA (each leg's size is divided by its scale).
    var beta = choice.effective_beta * sb / sa;
    var sell = sb * b.bid - beta * sa * a.ask;
    var buy = sb * b.ask - beta * sa * a.bid;
    var mid = (sell + buy) / 2;
    var digits = 4;
    var say = head + ' (β ' + num(beta, 4) + '): <b>' + num(mid, digits) +
      '</b> mid · sell ' + num(sell, digits) + ' / buy ' +
      num(buy, digits) + ' — check it against TT before saving.';
    if (check.market && check.market.flipped) {
      say += ' <span class="down">The market quotes this the other way ' +
        'round (≈ ' + num(-mid, digits) + ').</span>';
    }
    return say;
  }

  function renderSpreadNow() {
    var line = node().querySelector('.picker-now');
    if (line) { line.innerHTML = spreadNow(); }
  }

  function legRow(label, leg) {
    leg = leg || {};
    var feed = leg.feed || {};
    return '<tr><td>' + label + '</td><td><b>' + esc(leg.local_symbol) +
      '</b></td><td>' + esc(leg.con_id) + '</td><td>' + esc(leg.exchange) +
      '</td><td>' + esc(leg.trading_class) + '</td><td>' +
      esc(leg.multiplier) + '</td><td>' + esc(leg.tick_words) + '</td><td>' +
      esc(leg.currency) + '</td><td>' + esc(leg.last_trade_date) + ' (' +
      num(leg.days_left) + 'd)</td><td class="picker-bidask">' +
      bidAsk(leg) + '</td><td class="' + (feed.state === 'LIVE'
        ? 'up' : 'down') + '">' + esc(feed.text || feed.state || DASH) +
      '</td></tr>';
  }

  function renderCheck() {
    var box = node().querySelector('.picker-check');
    var save = node().querySelector('.picker-save');
    var why = node().querySelector('.picker-why');
    var check = local.check;
    if (local.busy) {
      box.innerHTML = '<div class="hint">reading both legs and their ' +
        'history from IBKR (paced)…</div>';
      save.disabled = true;
      return;
    }
    if (local.error) {
      box.innerHTML = '<div class="down">' + esc(local.error) + '</div>';
      save.disabled = true;
      why.textContent = '';
      return;
    }
    if (!check) {
      box.innerHTML = '';
      save.disabled = true;
      return;
    }
    var stats = check.stats || {};
    var legs = check.legs || {};
    var html = '<h3>Pair check</h3><table class="picker-table"><thead><tr>' +
      '<th></th><th>Contract</th><th>conId</th><th>Exchange</th>' +
      '<th>Class</th><th>Mult</th><th>Tick</th><th>Ccy</th><th>Expiry</th>' +
      '<th>Bid / Ask</th><th>Market data</th></tr></thead><tbody>' +
      legRow('A', legs.a) + legRow('B', legs.b) + '</tbody></table>';
    html += '<table class="picker-table"><tbody>' + checkRows(check) +
      '</tbody></table>';
    if (check.market) {
      html += '<div class="note' + (check.market.flipped ? ' mismatch' :
        '') + '"><b>' + (check.market.flipped ? 'Legs reversed' :
        'Market spread') + ':</b> ' + esc(check.market.say) +
        (check.market.flipped ? ' <button type="button" class="btn ' +
          'picker-swap">Swap legs</button>' : '') + '</div>';
    }
    if (check.calendar) {
      html += '<div class="note">Calendar: ' + esc(check.calendar_sign) +
        (check.swap_for_cme ? ' <button type="button" class="btn ' +
          'picker-swap">Swap legs</button>' : '') + '</div>';
    }
    html += '<div class="note">β from history ' +
      num(stats.beta, 4) + ' over ' + num(stats.bars) + ' common bars' +
      ' · correlation ' + num(stats.correlation, 3) +
      ' (changes ' + num(stats.correlation_changes, 3) + ')' +
      ' · half-life ' + (stats.half_life_days === null ||
        stats.half_life_days === undefined ? DASH
        : num(stats.half_life_days, 1) + ' days') +
      ' · Engle-Granger p ' + num(stats.coint_p, 3) +
      (stats.note ? ' · ' + esc(stats.note) : '') +
      '. A statistical screen on past prices, not a promise.</div>';
    html += '<h4>Whole-contract ratio <small>B : A contracts — β ' +
      'becomes the ratio’s, never a fraction the account cannot ' +
      'trade</small></h4><table class="picker-table"><thead><tr><th></th>' +
      '<th>B : A</th><th>Effective β</th><th>Off β by</th>' +
      '<th title="the leg-A exposure the rounding leaves, per one-sigma ' +
      'daily move of leg A">Hedge error / 1σ day</th></tr></thead>' +
      '<tbody>' + (check.ratios || []).map(function (row, i) {
        var picked = local.choice && local.choice.lots_a === row.lots_a &&
          local.choice.lots_b === row.lots_b;
        return '<tr><td><input type="radio" name="picker-ratio" ' +
          'data-i="' + i + '"' + (picked ? ' checked' : '') + '></td><td>' +
          esc(row.label) + (row.market ? ' <small class="up">as the ' +
            'market trades it</small>' : '') + '</td><td>' +
          num(row.effective_beta, 4) +
          '</td><td>' + num(100 * row.error, 1) + '%</td><td>' +
          (row.hedge_error_money === null ||
           row.hedge_error_money === undefined ? DASH
            : '$' + num(row.hedge_error_money, 2)) + '</td></tr>';
      }).join('') + '</tbody></table>';
    // How the spread is QUOTED: each leg's price x a scale (the crack:
    // HO x 42, so the ladder reads 42 x HO - CL in $/bbl). The money is
    // the same; only the number on the screen changes.
    var qs = local.scales || check.quote_scale || {a: 1, b: 1};
    var legA = (check.legs || {}).a || {}, legB = (check.legs || {}).b || {};
    html += '<div class="note picker-quote"><b>Quoted as</b> ' +
      '<label>leg B ' + esc(legB.local_symbol || 'B') + ' &times; ' +
      '<input type="number" class="picker-scale-b" min="0.0001" step="any" ' +
      'value="' + esc(qs.b) + '" style="width:5em"></label> &minus; β &times; ' +
      '<label>leg A ' + esc(legA.local_symbol || 'A') + ' &times; ' +
      '<input type="number" class="picker-scale-a" min="0.0001" step="any" ' +
      'value="' + esc(qs.a) + '" style="width:5em"></label>' +
      (qs.unit ? ' — <b>' + esc(qs.unit) + '</b>, as the market quotes it' :
        '') + '. 1 is IBKR\u2019s own price. A scale changes the number ' +
      'on the ladder, never the money; TT orders and TT fills stay in ' +
      'TT\u2019s own prices.</div>';
    html += '<div class="note picker-now"></div>';
    var worth = check.worth || {};
    html += '<div class="note ' + (worth.clears === false ? 'mismatch' : '') +
      '"><b>Is it worth trading?</b> ' + esc(worth.say || DASH) + '</div>';
    if (check.recognised) {
      html += '<div class="note">CME recognises this as a ' +
        (check.recognised.kind === 'calendar' ? 'calendar (spread rate)'
          : 'inter-commodity spread (credit %)') + ' for margin — ' +
        '<b>check with Orient</b> for the figure, and enter it in the ' +
        'pair’s settings.</div>';
    }
    box.innerHTML = html;
    renderSpreadNow();
    var refusals = check.refusals || [];
    save.disabled = !!refusals.length || !local.choice;
    why.textContent = refusals.length ? 'Cannot be saved: ' +
      refusals.join('; ') : (local.choice ? '' : 'pick a ratio');
    why.className = 'picker-why ' + (refusals.length ? 'down' : '');
  }

  function scaleOf(leg) {
    var input = node().querySelector('.picker-scale-' + leg);
    var value = input ? Number(input.value) : 1;
    return value > 0 ? value : 1;
  }

  function save() {
    var name = node().querySelector('.picker-name').value.trim();
    var button = node().querySelector('.picker-save');
    var why = node().querySelector('.picker-why');
    // Said at once: a save checks the contracts with IBKR again first.
    button.disabled = true;
    why.className = 'picker-why';
    why.textContent = 'saving — checking both contracts with IBKR…';
    getJson('/api/pairs/build', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({a: local.legs.a.con_id, b: local.legs.b.con_id,
                            lots_a: local.choice.lots_a,
                            lots_b: local.choice.lots_b, name: name,
                            scale_a: scaleOf('a'), scale_b: scaleOf('b'),
                            roll_from: local.rollFrom})
    }).then(function (body) {
      if (!body.ok) {
        button.disabled = false;
        why.className = 'picker-why down';
        why.textContent = 'Not saved: ' + (body.error || 'no answer');
        return;
      }
      button.disabled = false;
      why.textContent = '';
      if (UI.toast) {
        UI.toast('saved ' + (name || body.pair) + ' — ' + body.note,
                 'ok');
      }
      close();
    });
  }

  // -- events ---------------------------------------------------------------------

  function onClick(e) {
    var target = e.target;
    if (target.closest('.picker-close')) { return close(); }
    var product = target.closest('.picker-product');
    if (product) {
      var leg = product.closest('.picker-leg').dataset.leg;
      return loadMonths(leg, product.dataset.code);
    }
    var month = target.closest('.picker-month');
    if (month) {
      var which = month.closest('.picker-leg').dataset.leg;
      var con = String(month.dataset.con);
      local.legs[which] = (local.months[which] || []).filter(function (r) {
        return String(r.con_id) === con;
      })[0] || null;
      local.check = null;
      renderLegs();
      renderMonths(which);
      renderCheck();
      // Both legs picked: check the pair straight away - the button is
      // below two long lists.
      if (local.legs.a && local.legs.b) {
        runCheck();
        var panel = node().querySelector('.picker-check');
        if (panel && panel.scrollIntoView) {
          panel.scrollIntoView({block: 'start', behavior: 'smooth'});
        }
      }
      return;
    }
    if (target.closest('.picker-run')) { return runCheck(); }
    if (target.closest('.picker-tt-fill')) { return fillFromTT(); }
    if (target.closest('.picker-swap')) {
      var a = local.legs.a;
      local.legs.a = local.legs.b;
      local.legs.b = a;
      renderLegs();
      return runCheck();
    }
    if (target.closest('.picker-save')) { return save(); }
  }

  function onChange(e) {
    if (e.target.name === 'picker-ratio') {
      local.choice = (local.check.ratios || [])[Number(e.target.dataset.i)];
      renderCheck();
    }
  }

  window.NexusPicker = {open: open, close: close};

  // -- FIND PAIRS -----------------------------------------------------------
  //
  // A basket of contracts picked from IBKR; every two of them compared on
  // IBKR's history, ranked. "Build pair" opens the picker with both legs
  // filled in. Nothing is added without the trader's click.

  var finder = {basket: [], rows: null, busy: false, error: null,
                products: []};

  function finderNode() {
    var box = el('finder');
    if (box) { return box; }
    box = document.createElement('div');
    box.id = 'finder';
    box.className = 'modal hidden';
    box.innerHTML = '<div class="modal-box picker-box">' +
      '<h2>Find pairs <small>a statistical screen on past prices, not a ' +
      'promise</small><button type="button" class="btn finder-close">' +
      '&times;</button></h2>' +
      '<input type="search" class="finder-q" placeholder="add a product ' +
      'to the basket: gold, SI, crude…"><div class="finder-products">' +
      '</div><div class="finder-basket"></div>' +
      '<div class="picker-options">History <select class="finder-days">' +
      '<option value="10">10 days</option><option value="30" selected>' +
      '30 days</option><option value="60">60 days</option></select> ' +
      '<button type="button" class="btn finder-run">Compare every two' +
      '</button></div><div class="finder-out"></div></div>';
    document.body.appendChild(box);
    box.addEventListener('click', finderClick);
    box.addEventListener('input', function (e) {
      if (!e.target.closest('.finder-q')) { return; }
      getJson('/api/catalogue?q=' + encodeURIComponent(e.target.value))
        .then(function (body) {
          finder.products = body.products || [];
          finderRender();
        });
    });
    return box;
  }

  function finderRender() {
    var box = finderNode();
    box.querySelector('.finder-products').innerHTML =
      finder.products.slice(0, 6).map(function (p) {
        return '<button type="button" class="picker-product finder-add" ' +
          'data-code="' + esc(p.code) + '"><b>' + esc(p.code) + '</b> ' +
          esc(p.name) + ' <small>' + esc(p.exchange) + ' — adds its ' +
          'liquid month</small></button>';
      }).join('');
    box.querySelector('.finder-basket').innerHTML = 'Basket: ' +
      (finder.basket.length ? finder.basket.map(function (row, i) {
        return '<span class="chip">' + esc(row.local_symbol) +
          ' <small>' + esc(row.trading_class) + ' · ' +
          esc(row.multiplier) + '</small> <a href="#" class="finder-drop" ' +
          'data-i="' + i + '">×</a></span>';
      }).join(' ') : '<span class="hint">empty</span>');
    var out = box.querySelector('.finder-out');
    if (finder.busy) {
      out.innerHTML = '<div class="hint">reading the history from IBKR ' +
        '(paced, cached for next time)…</div>';
      return;
    }
    if (finder.error) {
      out.innerHTML = '<div class="down">' + esc(finder.error) + '</div>';
      return;
    }
    if (!finder.rows) { out.innerHTML = ''; return; }
    out.innerHTML = '<table class="picker-table"><thead><tr><th>B</th>' +
      '<th>A</th><th>Corr</th><th>\u03b2</th><th>EG p</th><th>Half-life' +
      '</th><th>Ratio B:A</th><th>1\u03c3 $</th><th>\u03c3 \u00f7 round ' +
      'trip</th><th></th></tr></thead><tbody>' +
      finder.rows.map(function (row, i) {
        var grey = row.clears === false || row.clears === null;
        return '<tr class="' + (grey ? 'greyed' : '') + '"><td>' +
          esc(row.b.local_symbol) + '</td><td>' + esc(row.a.local_symbol) +
          '</td><td>' + num(row.correlation, 3) + '</td><td>' +
          num(row.beta, 4) + '</td><td>' + num(row.coint_p, 3) + '</td><td>' +
          (row.half_life_days === null || row.half_life_days === undefined
            ? DASH : num(row.half_life_days, 1) + 'd') + '</td><td>' +
          (row.ratio ? esc(row.ratio.label) : DASH) + '</td><td>' +
          num(row.sigma_money, 0) + '</td><td>' + (row.multiple === null ||
            row.multiple === undefined ? DASH : num(row.multiple, 1) + 'x') +
          (row.note ? ' <small>' + esc(row.note) + '</small>' : '') +
          '</td><td><button type="button" class="btn finder-build" ' +
          'data-i="' + i + '">Build pair</button></td></tr>';
      }).join('') + '</tbody></table>';
  }

  function finderClick(e) {
    var target = e.target;
    if (target.closest('.finder-close')) {
      return finderNode().classList.add('hidden');
    }
    var add = target.closest('.finder-add');
    if (add) {
      getJson('/api/contracts?symbol=' + encodeURIComponent(add.dataset.code))
        .then(function (body) {
          if (!body.ok) { finder.error = body.error; return finderRender(); }
          var liquid = (body.months || []).filter(function (m) {
            return m.liquid;
          })[0] || (body.months || [])[0];
          if (liquid) { finder.basket.push(liquid); }
          finder.error = null;
          finderRender();
        });
      return;
    }
    var drop = target.closest('.finder-drop');
    if (drop) {
      e.preventDefault();
      finder.basket.splice(Number(drop.dataset.i), 1);
      return finderRender();
    }
    if (target.closest('.finder-run')) {
      finder.busy = true;
      finder.error = null;
      finderRender();
      getJson('/api/find_pairs', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          con_ids: finder.basket.map(function (r) { return r.con_id; }),
          days: finderNode().querySelector('.finder-days').value})
      }).then(function (body) {
        finder.busy = false;
        if (!body.ok) { finder.error = body.error; finder.rows = null; }
        else { finder.rows = body.rows; }
        finderRender();
      });
      return;
    }
    var build = target.closest('.finder-build');
    if (build) {
      var row = finder.rows[Number(build.dataset.i)];
      var legs = {};
      finder.basket.forEach(function (c) { legs[c.con_id] = c; });
      finderNode().classList.add('hidden');
      open({a: legs[row.a.con_id] || row.a, b: legs[row.b.con_id] || row.b});
    }
  }

  window.NexusFinder = {
    open: function () {
      finderNode().classList.remove('hidden');
      finderRender();
    }
  };
}());
