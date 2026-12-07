# Working on NEXUS IB — futures spread signals

A copy of the Stat_Arb_W3 desk (`ajoxf/Stat_Arb_W3`, branch
`claude/crypto-arbitrage-system-RN3Jr-c2Lx8`). It reads its prices from
Interactive Brokers (IB Gateway or TWS) for CME / CBOT / NYMEX / COMEX
futures, and it **never sends an order**: the trader places every order
by hand in TT (Orient Futures). Where W3 sent an order, this desk
RECORDS one.

W3 is the specification. When in doubt, do what W3 does; `SHARED.md`
lists the files that are still W3's and how to carry a fix across.

## Hard rules

- **`pytest tests/ -q` must pass before any commit**, and the launcher
  refuses to start the desk without it. Check the exit code; never hide
  it behind `| tail`.
- **No order path, anywhere.** No module defines, imports or calls
  `placeOrder`, `cancelOrder`, `reqGlobalCancel`, `place_order` or the
  like, and `ib_async` is imported ONLY by `ibtrader/ib_feed.py`.
  `tests/test_no_order_path.py` fails the build otherwise, and has a
  control (a planted module that does so makes it fail).
- **Read-only twice:** in code (above) and in the app (the user ticks
  "Read-Only API" in IB Gateway / TWS, trusted IP 127.0.0.1 only).
- **No IBKR password** is stored, seen or logged. The user logs into IB
  Gateway / TWS themselves (optionally via IBC, outside this program).
- **The spread is `Leg B - beta x Leg A`**, built from the MID OF EACH
  LEG'S BOOK, never the last trade. Triggers read the EXECUTABLE side
  for their own direction; a position reads the OPPOSITE side to close.
- **`L_B = L_A x C_A / (beta x C_B)`**, and `k = L_B x C_B` is the one
  multiplier every spread-to-money conversion uses. C is the futures
  contract's MULTIPLIER from IBKR. Futures trade in whole contracts: leg
  B is rounded, the rounding is shown with the beta the rounded
  quantities actually give, never hidden.
- **Contracts are picked from IBKR, never typed.** The saved key is
  IBKR's `conId`, always shown with trading class, multiplier and local
  symbol. Never pick by symbol alone (GC / MGC differ by 10x).
- **A leg whose tick, multiplier or currency is unknown records
  nothing**, and its pair enters nothing; the screen says which leg and
  why. Mixed-currency pairs cannot be priced; no silent FX.
- **The Algo switch is OFF / SIGNALS.** The word LIVE appears nowhere.
  Recorded trades are labelled RECORDED, tickets `REC-n`.
- **A click or an Algo entry RECORDS** both legs at the executable side
  at that moment, in whole contracts, and tells the trader exactly what
  to enter in TT. Recorded fill prices are editable to the TT fill;
  until corrected, slippage is `None` ("—"), never 0.00.
- **Guards withhold ENTRY signals only**, each saying why. No guard
  (stale, jump, session, kill) ever withholds an EXIT alert - with ONE
  exception, asked for by the trader (7 Dec): a STOP (stop loss, z-stop)
  is not taken on a quote while either leg's market is shut; the breach
  is held and said on the panel, and fires at the reopen if still there.
  Targets, mean reversion and time stops are never held. Exit
  alerts are said once and kept until acknowledged; while IBKR is
  disconnected they stand on the last prices with "prices not live".
- **Margin is never read as zero.** No margin entered = no TP/SL levels,
  and the window says so. Pair margin basis is Outright, Spread rate or
  Credit %, with its source and the date it was checked. Defaults are
  marked "check with Orient" until confirmed.
- **Never roll silently.** One pair's history never mixes two contract
  months; a roll is a new pair or an explicit Roll that restarts the
  band.
- **Credentials live only in `.env`** — never in code, config, chat or a
  log line. Personal details never go into code, config, logs or the
  screen.
- **The book is persisted and recovered.** Only one engine per book.
- **Telegram is a remote desk, not a trader.** It may switch an Algo
  between OFF and SIGNALS and change its settings, and deliver alerts —
  nothing that would be an order.

## Conventions that are easy to lose in a refactor

- **Unmeasured is not zero.** Return None and render "—".
- A refusal or a missing price is said in **IBKR's own words**
  (`354 Requested market data is not subscribed`), never "check the
  log". Feed states: LIVE, EMPTY, REFUSED, NO_SUCH_CONTRACT,
  NO_SESSION; an unchanged price on a live connection reads "LIVE ·
  unchanged Ns", never a red STALE.
- **The figures a decision was made on are recorded at the time** (z,
  prices, filters at the signal), not read off the window later.
- **The backtest is a SIGNAL replay and says so.** Costs are the
  configured budget (commission + exchange/clearing fees per contract,
  plus both legs' bid-ask).
- Every test that asserts a guard withholds something needs a
  **control** that turns the guard off and asserts the opposite.
- No native `alert()` / `confirm()` / `prompt()` in the desk.
- Hours are on the exchange's clock (US Central). A pair is quoted only
  while BOTH legs trade; candles do not bridge the daily break.
- Browser tests wait for `domcontentloaded`, never `networkidle` (the
  page polls). Run them with `PLAYWRIGHT_BROWSERS_PATH` pointing at an
  installed Chromium.
- Windows is where it runs: UTF-8 end to end, logging on stdout,
  `atomicfile` for reads and writes, web port 8010.
- The user runs IB Gateway on Windows; this repository's sessions run on
  Linux against `tests/fake_ib.py`. Never claim something works against
  real IBKR until the user has seen it work.
