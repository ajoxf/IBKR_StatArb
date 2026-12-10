# NEXUS IB — futures spread signals

The Stat_Arb_W3 spread desk — the same ladders, the same Algo with its
arming, re-entry, filters, levels and backtest, the same Trading Monitor
and Analysis — on **Interactive Brokers prices** for **CME, CBOT, NYMEX
and COMEX futures**.

**This program never sends an order.** You place every order by hand in
**TT** (TT Pro, Orient Futures). IBKR is used for prices and contract
details only. Where W3 sent an order, NEXUS IB **records** one: a ladder
click or a "Record it" on an Algo signal books both legs at the price on
screen and tells you exactly what to enter in TT, and the Trading Monitor,
the Algo's exits and Analysis all work from those recorded trades.

## Running it (Windows)

1. Install **Python 3.11, 64-bit** from python.org ("Add python.exe to
   PATH" ticked).
2. Put this folder somewhere of its own, e.g. `C:\Users\Administrator\Nexus-IB`.
3. Start **IB Gateway** (or TWS) and log in — see the setup section below.
4. Double-click **`START-TRADING.bat`** (or run
   `powershell -ExecutionPolicy Bypass -File START-TRADING.ps1`).

The launcher installs the dependencies, **runs the safety tests and
refuses to start if one fails**, then starts the engine and opens the desk
at **http://127.0.0.1:8010** (W3 uses 8000 and FIX-Trader 8765, so the
desks never clash). Everything is UTF-8 and logs go to the console and
`logs/`.

To try it with no IB Gateway at all, choose **Simulator (demo)** as the
source on the Exchanges page: made-up prices on the real contract specs.

To update: `git pull`, then start it again.

## Setting up IB Gateway / TWS for this program

The program connects to IB Gateway (or TWS) **on this PC** over its local
API socket. **No IBKR password is kept, seen or asked for anywhere in this
program**: you log into IB Gateway / TWS yourself.

In **IB Gateway: Configure → Settings → API → Settings**
(TWS: **File / Edit → Global Configuration → API → Settings**):

- tick **Enable ActiveX and Socket Clients**;
- tick **Read-Only API** — this program sends no order, and IB Gateway
  should refuse one as well;
- the **Socket port**: IB Gateway **4001** live / **4002** paper; TWS
  **7496** live / **7497** paper (this program's default is IB Gateway
  live, 4001);
- **Trusted IPs: 127.0.0.1**, and allow connections from localhost only;
- **daily auto-restart**: IB Gateway and TWS restart once a day (and IB
  Gateway may ask you to log in again once a week). NEXUS IB rides through
  it: the badge says **IBKR DISCONNECTED**, every exit alert stays standing
  on the last prices with "prices not live", and every price line is
  requested again when IBKR comes back — no restart of this program.

Then, on the desk's **Exchanges** page, the **IBKR** row: the app (IB
Gateway or TWS), host, port (blank = the app's default), client ID (a
number no other API program on that Gateway uses), live or paper.
**Test** says what answered — which app, its server version, live or
paper, the market-data farms — and if nothing answers on that port it
tries the other app's ports and says, for example, "found IB Gateway on
4001 — use it?". It never switches by itself.

**IBC** (the open-source IB Gateway controller) can automate IB Gateway's
login and daily restart. It is optional and outside this program; this
program never holds its credentials.

### Market-data subscriptions

Subscribe, in IBKR's **Client Portal → Settings → Market Data
Subscriptions**, to the **non-professional, top-of-book** data for the
exchanges your pairs use: **CME, CBOT, NYMEX and COMEX** (a few dollars a
month each). Top of book is all a spread needs. A missing subscription is
said on the ladder, the Algo window and the Pair check in IBKR's own
words — e.g. "IBKR market-data subscription missing for NYMEX — subscribe
in Client Portal" — and **delayed data is never used**.

IBKR streams a limited number of lines at once (100 on most accounts);
the badge counts them and warns before the limit.

## Pairs: picked from IBKR, never typed

**+ → New pair** opens the picker: search a product ("gold", "GC",
"COMEX"), pick a month for each leg from IBKR's own list (expiry, days
left, volume and open interest, the liquid month marked), then **Check
pair**. The Pair check shows each leg's conId, local symbol, exchange,
trading class, multiplier, tick and tick value, currency and hours, the
market-data state, the hours both legs trade, the expiries, **β from
history** with correlation, half-life and an Engle-Granger p-value,
**whole-contract ratios** (β becomes the ratio's own effective β — never a
fraction you cannot trade), and whether one sigma of the spread clears
the round trip. Saving is refused, with the reason, while anything that
prices the pair fails.

**Analysis → Find pairs** compares every two of a basket of contracts on
IBKR history and ranks them. A statistical screen on past prices, not a
promise; nothing is added without your click.

Calendars are two legs, front minus back. CME's exchange-listed spreads
as ONE instrument are not offered until verified: run
`py -3.11 tools\bag_check.py CL NYMEX` against your IB Gateway and
compare its combo quote with TT Pro's quote for the same listed spread.
The crack the same way: `py -3.11 tools\bag_check.py HO NYMEX --vs CL
--scale 42` prints IBKR's HO - CL combo beside what the two legs give
(42 x HO - CL, $/bbl) for the nearest month both list (`--month YYYYMM`
for another). If it matches TT's listed crack and is wider than the
legs, IBKR shows the exchange's spread book; if it equals the legs, it
is IBKR's own synthetic. Prices only.

## Is there an edge? (EDGE-REPORT.bat)

Double-click `EDGE-REPORT.bat` (or `py -3.11 tools\edge_report.py
--pair "HO CL"`) with IB Gateway logged in. For every enabled pair it
replays the saved Algo over the last 30 days of IBKR candles and asks,
in this order: enough trades (20)? profitable after the bid-ask and
commission? better than the same trades entered at RANDOM candles?
profitable in both halves of the window? It also says how fast the
spread reverts against the band's memory, and whether beta and the
pair's tie hold on a year of daily bars. The verdict is the first test
a pair fails. Every pass is in sample - evidence, not proof.

**Over two years: `LONG-BACKTEST.bat`** (or `tools\edge_report.py
--months 24`). The same tests on the contract months each pair would
have held: each leg keeps its place in its chain (front, 2nd...) and
rolls `ROLL_WARN_DAYS` before its last trade; each pair of months is
replayed on its own, its band warmed on its own bars; a trade still on
at a roll is closed there (ROLL) and charged. IBKR keeps expired futures
for about two years, and the report says where its list starts. The
first run reads every month from IBKR at its pace (about an hour a
pair); expired months are kept in `reports\history_cache` after that.
Today's bid-ask is used for every month.

## Book risk (the Risk page)

Click **Risk** in the title bar (or open `http://127.0.0.1:8010/risk`). Set
the **capital managed** there first: until it is set, no limit applies and
VOL sizing is off. Every limit is a % of that capital, and 0 turns one off.

- **Volatility sizing.** In the Algo window, *Size Algo by* -> **VOL**. The
  Algo then trades the number of whole spreads that risks *Risk per trade %*
  of the capital on one day's move of the spread: 1 sigma of its daily
  change x k, where sigma is the larger of the recent EWMA (0.94) and the
  60-day figure. A wilder spread trades smaller.
- **Limits.** The 1-day risk of each pair, each sector and the whole book
  is checked against its own limit. Sector and book risk take the
  correlations between spreads into account, and a correlation with too
  few common days is taken as 1. The margin tied up (Orient's figures) has
  a limit too.
- **What a limit stops.** A limit withholds Algo **entries** only, and
  says why on the panel and on the Risk page. It never stops an exit, and
  never stops an entry that *reduces* the risk it limits.
- **Unmeasured stops entries.** A pair with a position but no measured
  daily move, or a margin that is not entered, withholds entries rather
  than counting as zero.
- **Drawdown.** Equity is the realized P&L since the track record's start
  plus open P&L. Measured from its peak, new entries go on at half size at
  *DD half %* and stop at *DD stop %*. Exits carry on.
- **Correlation break.** A spread is only a hedge while its two legs move
  together. The desk measures how their daily moves correlate over the last
  15 days and compares that with the pair's normal (the whole 60 days).
  New entries on that pair pause, on both sides, if the recent figure drops
  under **0.4**, or more than **0.3** below normal. It is on by default:
  the Algo window's *Corr.* fields change it per pair, and the *Corr* badge
  shows the reading. Exits always carry on. Entries resume once the legs
  move together again. A pause and a resume are both written to the log;
  the Risk page lists any pair that is paused.
- **Volatility stops.** In the Algo window, *Stop sized by* and *Target
  sized by* -> **VOL**. The stop is then break-even less *Stop x daily
  sigma* (default 2.5) of the spread's daily move, and the target is
  break-even plus *Target x daily sigma* (default 1.0). That sigma is the
  same figure the Risk page shows. It is frozen when the trade opens, so a
  stop never moves under a trade. Until the daily sigma is measured, the
  Algo makes no entries. The default is still *% of margin*: choose VOL
  per pair (or per side).
- **Stops wait for the market.** A stop loss or z-stop is not taken on a
  quote while either leg is outside its trading hours (weekend, daily
  break). The panel shows *Stop held* with the price and the reason, and
  the stop fires when both legs trade again if the breach is still there.
  Targets, mean-reversion exits and time stops are never held.
- **Depth-confirmed stops** (on by default). A stop breached while both
  legs trade fires at once if the book can take it: on both legs, at
  least 2x our own contracts showing at the prices we would close at.
  On a thinner book the breach must hold for 5 seconds, then fires
  whatever the book; if it comes back inside that, it is forgotten. If
  the feed publishes no sizes, only the time is checked, and the panel
  says so. Both numbers are in the Algo window (*Stop confirm*, *Stop
  depth*). Backtests take a stop at the candle that breaches it.
- **Also shown:** VaR 95/99 (normal), and today's positions run through
  the last 60 real days (historical VaR and the worst day).

Nothing here sends an order. Like everything else, it has only run against
the simulator and `tests/fake_ib.py` so far.

## What a spread has been (History)

The bottom of each Algo window shows what this spread has been. Every
number is a daily close of a contract that actually traded, read from
IBKR. No continuous or roll-adjusted series is used: an adjusted series
shifts old prices by the roll gaps, so a spread built from it is not a
price anyone could have traded.

- **Which contracts.** Each leg keeps its place in its product's chain,
  as the long backtest does. If today's pair is the front CL month
  against the front RB month, every past day is the front CL month
  against the front RB month of that day. A calendar spread stays a
  calendar spread.
- **When it rolls.** A leg moves to the next month `ROLL_WARN_DAYS`
  before its last trade date. One day is always one pair of contracts.
- **Which days count.** Only days on which both legs have a daily bar.
  Today is left out because its session isn't over; the live mid stands
  for today.
- **How far back.** As far as IBKR keeps expired futures, about 2 years
  (`HISTORY_MONTHS`, 24 by default). The panel always gives the span.
- **The spread.** B − β × A, with today's β on every day, in the quoted
  units (a leg read × 42 is × 42 here too).

It shows:

1. Now (the live mid), and the share of past days it is above, twice:
   over all days and over the last 12 months. Ties count half. The bar
   marks now and the median.
2. The median, the 10–90% range (linear interpolation, the same as
   Excel's `PERCENTILE.INC`), and the low and high with their dates.
3. A month × year table. Each cell is the median of that month's daily
   closes; hover over it for the number of days, the low and the high.
   A month with no days shows "—".

The footnote gives the contracts at each end, and which IBKR price each
contract's bars came from (MIDPOINT, BID_ASK or TRADES).

**How it is read.** The read runs in the background, one pair at a time.
It pauses `HISTORY_REQUEST_GAP_SEC` (15 s) after each request, so the
Algo's own candles always come first. The first read of a pair can take
several minutes. Expired months are kept on disk
(`reports/history_cache`, shared with the long backtest), so later reads
only ask for the live months. Load reads again.

**Kept between runs.** Each pair's finished History is also kept on
disk, in `reports/history_cache/pair_<pair>.json`. After a restart the
panel shows it at once, with "history read <date>", and asks IBKR for
nothing. Once it is more than 6 hours old it is read again in the
background (only the live months go to IBKR) while the kept copy stays
on screen. If that read fails, the kept copy stays and the panel says
so. A kept file for other contracts, or another `HISTORY_MONTHS`, is
ignored.

It is a reading; no signal is taken on it.

## The spread scanner

**+ → Spread scanner.** Every spread in the catalogue (`catalogue.SPREADS`:
calendars, cracks, the crush legs, WTI / Brent, gold / silver, ICE softs,
ICE gasoil, SGX iron ore and more), read from IBKR's daily closes and
ranked. A screen on past prices, not a signal: nothing is built or
recorded from it. **Build pair** opens the picker with both legs.

- **When.** In the background every `SCAN_EVERY_HOURS` (4), the first
  `SCAN_START_DELAY_SEC` (5 min) after the start; **Scan now** at any
  time. Each request takes the History lock for itself only and is
  spaced `HISTORY_REQUEST_GAP_SEC` (15 s) apart, so the Algo's candles
  and the History panel come first. A full scan is about 50 contracts,
  so about 15 minutes. The result is kept in `reports/scan/latest.json`;
  a restart shows it without asking IBKR. While IBKR is not connected
  it waits, and says so.
- **Which markets.** `SCAN_GROUPS`: Energy, Metals, Grains, Softs,
  Livestock. A product IBKR does not give you (no subscription, or a
  symbol IBKR does not know) is listed as NOT SCORED with IBKR's own
  words. IBKR's symbols for ICE gasoil (`GOIL`) and SGX iron ore
  (`FEF`) are not confirmed: the first scan will say.
- **Which contracts.** Liquid months only, none within `ROLL_WARN_DAYS`
  of its last trade: an inter-commodity spread is each product's front
  month, a calendar the front against the next.
- **The scores**, at the last daily close (today is not finished):
  - **z**: the spread against its mean and deviation of the last 60 days;
    beta by least squares over 120 days, turned into whole contracts.
  - **Past year**: the share of the year's days it was below now.
  - **Coint p, half-life**: whether, and how fast, it has come back.
  - **1 day σ** in money against the **round trip**: fees both ways plus
    ONE TICK of bid-ask on each leg - assumed, since nobody is watching
    those books. Check the book in TT.
  - **Replay**: a walk-forward SIGNAL replay on the same daily closes.
    Each day uses only the days before it; in at |z| ≥ 2, out back at the
    mean, at |z| ≥ 4 or after 20 days; each trade pays the round trip.
- **STRETCHED** (green): |z| ≥ 2 now, the replay made money over at least
  3 trades, and a day's move is worth at least 2 round trips. **WATCH**:
  passes, not stretched now. Telegram says each NEW stretched spread
  once.
- Two currencies are never priced (no FX is assumed); a leg with no
  multiplier or tick from IBKR is said, never taken as zero.

## Recorded trades, margin and costs

- A click or "Record it" records both legs **at the touch** in whole
  contracts under a `REC-n` ticket, and a toast says what to place in TT.
  Correct each leg to the **TT fill** (Positions → TT fills…): until you
  do, slippage reads "—", never 0.00.
- Closes (Close, CLOSE ALL, the Algo's TP / SL / z / mean / time exits, a
  level reached, the overnight rule) record the close and raise an **exit
  alert** — a chime, Telegram if set — kept until you acknowledge it.
- **Costs**: commission plus exchange and clearing fees **per contract per
  side**, from Orient — the desk default on the Exchanges page (a
  placeholder until you enter Orient's), or the pair's own.
- **Margin** is entered from Orient's figures per leg, with the pair's
  **basis**: Outright, Spread rate (calendars) or Credit % (CME's
  inter-commodity credit), where the figure came from and the date it was
  checked. Take-profit and stop are a % of it; **no margin entered = no
  levels**, said on the screen.
- **Expiry and roll**: each leg's days to its last trade date, a warning
  before it, and **Roll…** in the pair's settings — a new pair on the new
  months with this one's settings; the band starts afresh. Never silent.

## Licensing caveat — please read

This desk uses IBKR market data for a person who decides and trades by
hand in TT. CME licenses data processed by a program ("non-display") 
separately from data a person reads. Confirm with IBKR that alert-only
use under a **non-professional** subscription is allowed for you. Nothing
in this program may trade on the data — and nothing in it can.

## For developers

- `pytest tests/ -q` must pass before every commit (the launcher refuses to
  start the desk otherwise). Browser tests need Playwright's Chromium.
- `CLAUDE.md` holds this desk's rules; `SHARED.md` lists the files still
  shared with W3 and how to carry a W3 fix across.
- `tests/test_no_order_path.py` fails the build if any module defines,
  imports or calls an order path, or imports the IB library outside
  `ibtrader/ib_feed.py`.
- `tests/fake_ib.py` stands in for IB Gateway / TWS.
