# What NEXUS IB still shares with Stat_Arb_W3

This repository started from `ajoxf/Stat_Arb_W3`, branch
`claude/crypto-arbitrage-system-RN3Jr-c2Lx8` (W3's commit `fe765c8`), with
its whole history, so a W3 fix can usually be carried across with
`git cherry-pick`. W3's package is named after its old exchange; here it is `ibtrader/`,
and W3's exchange-named stylesheet is `static/desk.css`.

**Never push to Stat_Arb_W3** from here.

## Still identical to W3 (after the rename)

A fix to one of these in W3 applies here as it is:

| Area | Files |
|---|---|
| The Algo's arithmetic | `algofilters.py`, `bands.py`, `combined.py`, `signals.py`, `zones.py`, `shadow.py` |
| Backtest and Analysis | `backtest.py`, `analysis.py`, `chart.py` |
| Exits and costs | `takeprofit.py`, `costs.py`, `carry.py`, `fairvalue.py` |
| Spread and sizing | `spread.py`, `sizing.py`, `hedgeratio.py`, `depth.py`, `book.py` |
| Plumbing | `atomicfile.py`, `logsetup.py`, `screenlock.py`, `econcal.py` |
| The desk's look | `static/ladder.css`, `static/calendar.js`, `static/favicon.svg` |

## Shared but CHANGED here — carry a fix by hand

| File | What differs |
|---|---|
| `algo.py` | modes are OFF / SIGNALS only (`clean_mode`); no LIVE |
| `algodesk.py` | SIGNALS: entries are alerts ("Record it"); exits record the close (`exits`); history from IBKR in UTC (`bars_utc`) |
| `coordinator.py` | the recorder in place of the executor; no maker, mirror, reconciler, sweeps, exchange fee tiers; alerts, TT fills, entered margin, expiry warnings, pair hours |
| `quoter.py` | only W3's held levels (trigger entries, closing levels); nothing rests anywhere |
| `models.py`, `database.py` | TT-fill flags; REC-n counter; recorded legs journalled into `fills` |
| `session.py` | CME Globex hours and each pair's IBKR hours on the exchange's clock |
| `slippage.py` | a recorded leg is unmeasured until its TT fill |
| `config.py` | IBKR connection (`AccountConfig`), entered margin, roll warning, fee placeholders |
| `legs.py` | price-only leg: no order, position or account methods |
| `commands.py`, `telegram.py`, `diagnostics.py`, `webapp.py`, `report.py`, `appwindow.py` | no order paths; IBKR words; recorded book; picker and finder routes |
| `static/app.js`, `static/settings.js`, `static/sessions.js`, `static/desk.css`, `templates/index.html` | OFF / SIGNALS, TT toasts, exit alerts, TT fills, recorded Accounts, IBKR row, Globex strip, picker |

## NEXUS IB's own

`recorder.py`, `ib_feed.py` (the ONE module that imports `ib_async`),
`simfeed.py`, `catalogue.py`, `contracts.py`, `hours.py`, `margin.py`,
`pairstats.py`, `pairbuild.py`, `pairfinder.py`, `static/picker.js`,
`tools/bag_check.py`, `tests/fake_ib.py`.

## Removed from W3

W3's exchange modules (its `*_api.py`, `*_broker.py`, `*_ws.py`, `*_sim.py`), `executor.py`,
`algoexec.py`, `maker.py`, `mirror.py`, `reconcile.py`, `shutdown.py`,
`dominance.py`, `client_portal.py`, `clientbook.py`, `clientdash.py`,
`run_client_portal.py`, `static/managed.js`. The Client report stays,
built from recorded trades.

## Carrying a W3 fix across

```bash
git remote add w3 https://github.com/ajoxf/Stat_Arb_W3   # once
git fetch w3 claude/crypto-arbitrage-system-RN3Jr-c2Lx8
git cherry-pick <w3-commit>
```

A W3 commit touches W3's old package path; git follows the rename for files it
recognises. Where it cannot (a file listed as CHANGED above, or a commit
that touches an order path), apply it by hand: keep the rule, drop
anything that would send, amend or cancel an order. Then
`pytest tests/ -q` — and `tests/test_no_order_path.py` must stay green.
