# Practicalities of speculative commodity futures spread trading for a small trader (IBKR data, TT/Orient execution, no delivery)

Research date: 2026-12-02. Not investment advice.

Method note: web search worked, but direct fetches of www.cmegroup.com, www.ice.com and www.interactivebrokers.com failed (those hosts are not on this session's network allowlist). Every figure below therefore comes from search-result text taken from those primary pages, or from secondary sources. Margin and price figures were NOT read live. Re-check every number on the primary page, and with Orient Futures, before relying on it.

## Margin: how CME SPAN 2 and ICE IRM treat calendar and inter-commodity spreads, with typical figures

### Takeaway
Exchanges margin a recognised calendar spread at a small fraction of an outright. Under legacy SPAN this is done with intra-commodity "spread charges" and inter-commodity "spread credits"; under SPAN 2 (VaR-style, portfolio level) the offset is computed from the portfolio. Third-party CL examples put a calendar spread at about $1,200–2,500 against about $6,600–8,000 for an outright. No current (Dec 2026) exchange rate table could be read directly. The trader's real figure is whatever Orient charges, which may differ from the exchange minimum. Orient must also recognise the two legs as a spread, which can fail if they are entered separately.

### Cited Findings
- **SPAN 2 status.** SPAN 2 went live first for NYMEX energy futures and options; CME's advisory set the go-live date as 8 Sep 2023 — [CME SPAN 2 launch page](https://www.cmegroup.com/clearing/risk-management/span-overview/launching-span-2.html); [CME Chadv23-267](https://www.cmegroup.com/notices/clearing/2023/09/Chadv23-267.pdf)
- **SPAN 2 method.** SPAN 2 is VaR-based and portfolio-level. Its components are historical risk, stress risk, liquidity, concentration, and a cross-model offset against products still on SPAN — [CFTC-hosted CME presentation (Dec 2023)](https://cftc.gov/media/10226/AAC121423presentation_SuzanneSprague/download); [CME SPAN 2 methodology](https://www.cmegroup.com/clearing/risk-management/span-overview/span-2-methodology.html)
- **SPAN 2 timetable (sources conflict).** CME's plan listed "Q3-Q4 2025: Agriculture and any Remaining Products" — [CFTC presentation](https://cftc.gov/media/10226/AAC121423presentation_SuzanneSprague/download). Nasdaq reported a target of all commodities by end-2025 — [Nasdaq](https://www.nasdaq.com/articles/fintech/new-portfolio-margin-models-bring-benefits-but-also-challenges-to-risk-management). A Feb 2026 CME notice says products "added to the In-Scope Products list will be margined under the SPAN 2 methodology", so migration was still under way in 2026 — [CME notice 26-085](https://www.cmegroup.com/notices/clearing/2026/02/26-085.html). The CME launch page reportedly still showed ag as "Upcoming". **Conflicting / unconfirmed** whether grains, softs and metals are on SPAN 2 as of Dec 2026.
- **Legacy SPAN calendar spreads.** These are charged per tier pair, e.g. separate dollar charges for Dubai crude months 1 vs 3–8 and months 2 vs 9+, with different speculative and hedge rates. Butterflies are charged by the distance between months — [CME Chadv18-393](https://www.cmegroup.com/notices/clearing/2018/09/Chadv18-393.pdf); [CME Chadv20-169](https://www.cmegroup.com/notices/clearing/2020/04/Chadv20-169.pdf)
- **Legacy SPAN inter-commodity spreads.** These get percentage "spread credits" at a recognised ratio, e.g. Brent vs WTI. Crack spreads against their products are margined as "super spreads"; CME gives a worked example where the spread charge came to $315 — [CME Chadv17-285](https://www.cmegroup.com/notices/clearing/2017/07/Chadv17-285.pdf); [CME ChAdv09-293](https://www.cmegroup.com/tools-information/lookups/advisories/clearing/files/ChAdv09-293.pdf)
- **Calendar spread arithmetic (illustrative).** Month 2 at $500 outright, month 4 at $750, intra-spread charge $50: the spread costs $750 − $500 + $50 = $300 — [Tradeify](https://tradeify.co/education/futures-spreads)
- **Inter-commodity example (CME course, illustrative).** Soybeans $3,000 and corn $1,500 outright = $4,500 as two legs. With a 75% spread credit the requirement is $1,125 — [TradeStation / CME course](https://www.tradestation.com/learn/futures-education-center/an-introduction-to-futures-spread-trading/)
- **Credit only at the recognised ratio.** Contracts beyond the recognised ratio (e.g. trading 3:1 where 2:1 is recognised) carry outright margin — [Tradeify](https://tradeify.co/education/futures-spreads). Some brokers grant the offset only when the legs are recognised as a spread — [Flattrade (MCX context)](https://flattrade.in/learn/glossary/commodity-spreads/)
- **CL (crude), third-party.** A calendar spread is about $1,200 against $8,000 outright — [Aquafutures](https://www.aquafutures.io/blogs/calendar-spread-margin-benefit). Another source gives about $1,500–2,500 against $6,600+ — [NexusFi](https://nexusfi.com/a/strategies/spread-trading). Both are undated and illustrative, not CME rates.
- **Coffee (ICE KC).** ICE margin notices publish per-expiry outright initial margins plus "inter-month add-on" margins for KC calendar spreads (e.g. Dec24/Mar25). Effective after the 17 Sep 2025 close, KC Jul26 initial margin was listed at **$10,991** — [ICE Futures US margin notice 2025-09-17](https://www.ice.com/publicdocs/futures_us/exchange_notices/ICE_Futures_US_NewMarginRequirements20250917.pdf); [ICE notice 2024-12-06](https://www.ice.com/publicdocs/futures_us/exchange_notices/ICE_Futures_US_NewMarginRequirements20241206.pdf). The add-on values themselves could not be read.
- **No cross-exchange offset found** between CME KT (cash-settled coffee) and ICE KC. They clear at different clearing houses (search on ICE notices).

### Inferences
- Margin per spread is typically about 10–30% of an outright in quiet markets. This is the main reason a small trader spreads, but the ratio widens sharply in stress: calendar charges are raised when spreads themselves become volatile, e.g. front energy spreads near expiry and the NG March/April spread.
- Inter-exchange pairs (ICE Brent vs NYMEX WTI legs; ICE KC vs anything on CME) are likely margined as two outrights at the broker unless Orient offers cross-margining. Assume full outright margin until Orient confirms otherwise. This matches the desk rule that margin defaults are "check with Orient".
- Under SPAN 2 the spread margin is a portfolio VaR result, not a published per-pair table. It can be checked with CME's margin tools or Orient's pre-trade margin, not by reading a static table.

### Gaps
- Current (Dec 2026) exchange margins for calendar vs outright in CL, NG, ZC/ZS/ZW, KC, GC/SI could not be retrieved; CME/ICE/IBKR pages were unreachable. Get them from CME's margin page / CME CORE, ICE Clear US/Europe margin rate files, and Orient's sheet.
- I found no source describing ICE IRM 2's specific treatment of calendar spreads (IRM is ICE's VaR-style model for ICE Clear Europe). Unverified.
- I found no current figures for gold/silver (GC/SI) inter-commodity credits or GC/MGC calendar charges.

## Exchange-listed spreads: one order fills both legs

### Takeaway
CME and ICE list calendar spreads as their own instruments with their own order books. CME's matching engine adds implied prices between the outright and spread books. A spread order therefore fills both legs at once with no legging risk, and the trader crosses one bid-ask instead of two. ICE lists inter-commodity spreads as instruments as well: Brent/WTI and Brent cracks such as heating oil/Brent. Whether TAS orders can be used on spreads was not confirmed.

### Cited Findings
- **Calendar spread books.** Calendar spreads trade in a dedicated book: a $0.25 bid means buy front / sell back at a $0.25 difference, and "the two legs of the spread are traded simultaneously. There is no legging risk" — [CME FX calendar spread FAQ](https://www.cmegroup.com/articles/faqs/frequently-asked-questions-cme-fx-futures-calendar-spreads.html)
- **One bid-ask.** Rolling via a calendar spread is "just one trade" and crosses "only one B/A spread" — [CME Treasury calendar spreads](https://www.cmegroup.com/trading/interest-rates/files/treasury-futures-calendar-spreads.pdf)
- **Implied orders.** "An implied order is a spread order created based on orders available in the outright market ('IN') or an outright order created based on orders available in the spread market ('OUT')". Implied orders have no time priority. CME lists calendar implied spreads for many ag products and also implied inter-commodity spreads — [CME: Liquidity in implied inter-commodity spread markets (2023)](https://www.cmegroup.com/articles/2023/liquidity-in-implied-inter-commodity-spread-markets.html); [CME ag intercommodity spreads (2026)](https://www.cmegroup.com/articles/2026/agricultural-futures-intercommodity-spreads.html)
- **Academic study.** An academic paper studies the electronic design of exchange-traded calendar spreads ("One Contract, Two Deals") — [farmdoc, Univ. of Illinois](https://farmdoc.illinois.edu/publications/one-contract-two-deals-electronic-trading-design-of-exchange-traded-calendar-spreads); [NCCC-134 2026 paper](https://farmdoc.illinois.edu/assets/meetings/nccc134/conf_2026/pdf/Richie_Ma_Ma_Serra_Peterson_Irwin_NCCC-134_2026.pdf)
- **ICE Brent/WTI Futures Spread (product 1242).** Opening a position creates two legs (long Brent future, short WTI future); both legs are financially settled — [ICE Brent/WTI Futures Spread](https://www.ice.com/products/1242/Brent-WTI-Futures-Spread)
- **ICE crack spreads.** ICE lists crack spreads such as Heating Oil/Brent. Each leg follows the expiry dates and terms of its own leg market — [ICE Heating Oil/Brent Crack Spread](https://www.ice.com/products/2634468/Heating-Oil/Brent-Crack-Spread)
- **CME crack spread futures.** CME listed a "Crude Oil Crack Spread Futures Contract" — [CME SER-7065](https://www.cmegroup.com/tools-information/lookups/advisories/ser/SER-7065.html). NYMEX also lists many financially settled crack-spread *swap futures*, e.g. Singapore Fuel Oil 180 cst vs Dubai — [CFTC filings of NYMEX rule certifications](https://cftc.gov/stellent/groups/public/@rulesandproducts/documents/ifdocs/rul051712nymex001.pdf)
- **CME Direct.** CME Direct promotes trading energy spreads (calendar and inter-commodity) as single instruments — [CME: Trade energy spreads on CME Direct (2025)](https://www.cmegroup.com/articles/2025/trade-energy-spreads-on-cme-direct.html)

### Inferences
- For calendar spreads in CL, NG, HO, RB, ZC, ZS, ZW, GC, KC and similar, the exchange spread instrument is the default choice for a hand trader in TT: one order, one fill, a spread price, and margin recognised automatically.
- For inter-commodity pairs that have no listed spread, e.g. arbitrary ratio pairs, or pairs on two exchanges such as ICE Brent vs NYMEX WTI legs traded separately, the trader must leg in or use TT Autospreader. Both carry legging risk.
- Futures trade in whole contracts, so the desk's beta-hedged ratios seldom match an exchange-listed ratio (usually 1:1, or for cracks e.g. 3:2:1). A listed spread lowers execution cost, but the ratio is fixed.

### Gaps
- TAS (Trading at Settlement) on calendar spreads: not confirmed in sources found. Check the CME TAS product list.
- I could not confirm the current CME list of single-contract crack-spread futures, or whether their liquidity is enough for a small trader.

## Delivery risk: cash-settled contracts, and FND / LTD on physical ones

### Takeaway
Cash-settled contracts let a speculator hold to expiry without delivery risk. Confirmed: CME lean hogs (cash against the CME Lean Hog Index), CME KT coffee (financially settled, mirroring ICE KC), the ICE Brent/WTI spread, and ICE Brent, which is EFP-deliverable but in practice open positions at expiry cash-settle against the ICE Brent Index. On physical contracts (CL, NG, GC, ZC, KC) the binding exit is the earliest of: the broker's cut-off, first notice day (FND), and last trading day (LTD). For CL, LTD comes before the notice period; for grains, metals and KC, FND comes first.

### Cited Findings
- **CME lean hogs.** "There shall be no delivery of hogs in settlement of this contract"; open positions cash-settle on the CME Lean Hog Index (2-day period) — [CME Lean Hog final settlement procedures](https://www.cmegroup.com/trading/agricultural/files/final-settlement-procedures-cme-lean-hogs-futures.pdf). LTD sources conflict: "10th business day of the contract month" — [USDA-hosted CME overview](https://www.ams.usda.gov/sites/default/files/media/AnneKrema_CMELeanHogOverview.pdf); vs a different date on [RJO](https://rjofutures.rjobrien.com/futures-markets/agriculturals/lean-hog-futures). Check the CME rulebook, Chapter 152.
- **Feeder cattle.** Settlement references the CME Feeder Cattle Index (7-day period) — [CME Lean Hog final settlement procedures](https://www.cmegroup.com/trading/agricultural/files/final-settlement-procedures-cme-lean-hogs-futures.pdf). Feeder cattle's own cash settlement was not separately sourced here; it is widely known but unverified in this session.
- **CME KT coffee.** CME's coffee futures are financially settled, with 23 monthly listings. Trading terminates "on the business day prior to the first notice day of the corresponding trading month of Coffee C futures at ICE Futures U.S." — [CME Coffee contract specs](https://cmegroup.com/markets/agriculture/lumber-and-softs/coffee.contractSpecs.html). ICE Coffee C itself is physically delivered — [ICE Coffee C](https://www.ice.com/products/15/Coffee-C-Futures)
- **ICE Brent.** ICE Brent is "a deliverable contract based on EFP delivery with an option to cash settle against the ICE Brent Index price for the last trading day". Positions open at expiry are cash-settled via the index, averaging 79,545 lots per expiry in 2024. The expiry position limit is 7,000 lots in the last five business days — [ICE Brent Index benchmark statement](https://www.ice.com/publicdocs/ICE_Brent_Index_Benchmark_Statement.pdf); [ICE Brent Crude Futures specs](https://www.ice.com/products/219/specs)
- **Dubai crude.** NYMEX lists Dubai Crude Oil (Platts) Financial Futures (Chapter 511, codes DCB/DC). Related Brent-Dubai contracts are financially settled — [CFTC filing ptc082120nymexdcm001](https://cftc.gov/filings/ptc/ptc082120nymexdcm001.pdf). ICE also lists ICE Platts Dubai — [ICE global crudes](https://www.ice.com/global-crudes)
- **Binding exit.** For a delivered contract the binding exit is the earliest of the broker cut-off, FND and LTD. For CL (Jan 2027 example), LTD is 21 Dec 2026 and FND is 23 Dec 2026, so LTD binds — [Tradeify](https://tradeify.co/education/first-notice-day-and-last-trading-day) (single blog; verify on the CME calendar). For gold, LTD is the third-last business day of the delivery month and FND is earlier — [Optimus Futures](https://learn.optimusfutures.com/futures-contract-expiration?hsLang=en)
- **Broker liquidation.** Brokers may liquidate physically settled positions not closed by FND or LTD "regardless of profit or loss" — [tastytrade support](https://tastyworks.freshdesk.com/support/solutions/articles/43000601988-what-is-first-notice-and-why-should-i-care-); see also [StoneX: finding FND and LTD](https://futures.stonex.com/blog/finding-fnd-and-ltd-for-positions)

### Inferences
- Orient Futures will almost certainly have its own cut-off before FND or LTD, so the desk's roll and close calendar should use Orient's date, not the exchange's.
- For a no-delivery speculator, cash-settled versions remove the forced roll and the delivery-period squeeze. Their liquidity is usually thinner than the physical benchmark: KT versus ICE KC, and NYMEX Dubai versus ICE Dubai. Spreading a physical contract against its cash-settled twin also mixes two clearing houses, which loses the margin offset.
- Physical calendar spreads whose front leg nears FND (KC, GC, ZC) should be closed or rolled before the delivery window. Near-expiry spread volatility (see Pitfalls) also argues for exiting early.

### Gaps
- I could not confirm the current list of single-contract cash-settled crack futures, or whether NYMEX "Dubai" DCB is financially settled; this rests on an inference from a related contract's filing.
- I did not source Orient Futures' specific FND/LTD cut-off policy; ask Orient.

## Data: IBKR market-data subscriptions and their cost

### Takeaway
CME, CBOT, NYMEX and COMEX top-of-book comes cheaply through IBKR's US futures bundle; around USD 10/month was reported in search results, waivable with enough commissions. ICE Futures U.S. (KC, CC, SB, CT) and ICE Futures Europe (Brent, gasoil) are separate and dearer. Search snippets put them at about USD 128.50 and USD 75/month, with no non-professional discount. Whether IBKR carries ICE Futures Abu Dhabi (Murban) was not confirmed. All prices are from search snippets (IBKR's pages were unreachable) and must be checked in IBKR's Market Data Subscriptions screen.

### Cited Findings
- **CME complex.** Real-time CME futures quotes are delivered through the "US Securities Snapshot and Futures Value Bundle", about USD 10/month. The base fee is waived with ≥ USD 30/month in commissions; snapshot fees are not waived. Depth (Level 2) for CBOT/CME/COMEX/NYMEX is in the "Futures Value PLUS" bundle — [IBKR market data pricing](https://investors.interactivebrokers.com/en/pricing/market-data-pricing.php) (search snippet, not fetched)
- **ICE Futures Europe (IPE).** USD 75.00/month, the same for non-pro and pro. 10-minute delayed data is free — [IBKR market data pricing](https://investors.interactivebrokers.com/en/pricing/market-data-pricing.php?menu=B) (search snippet)
- **ICE Futures U.S. (NYBOT).** USD 128.50/month on an IBKR Ireland page — [IBKR Ireland](https://www.interactivebrokers.ie/en/index.php?f=37645). ICE's own 2026 schedule lists "ICE Futures U.S. Ags & Financials" at $132 per ID per month — [ICE Market Data Subscriber Fees 2026](https://www.ice.com/publicdocs/data/Market_Data_Subscriber_Fees_2026.pdf). These two sources conflict; IBKR's figure may be stale.
- **Non-professional status.** Requires the subscriber not to be registered with financial regulators, not to act as an investment adviser, and not to be employed by a financial institution in registration-exempt functions — [IBKR FAQ](https://www.interactivebrokers.com/support/faq/content/subscription-considerations-u-s-market-1136177958)
- **ICE Futures Abu Dhabi.** IFAD (Murban) data is distributed by ICE: real-time/delayed L1/L2, settlements and history, via ICE Connect, ICE Data API and others — [ICE developer catalog](https://developer.ice.com/fixed-income-data-services/catalog/ice-futures-abu-dhabi). I found no source on whether IBKR offers IFAD data or trading.

### Inferences
- A desk trading only CME-group spreads (CL, NG, HO, RB, GC, SI, ZC, ZS, ZW, livestock) needs only the cheap CME bundle. Adding softs (KC, CC, SB, CT) adds about USD 130/month; adding Brent or gasoil adds about USD 75/month. The desk's CLAUDE.md rule ("354 Requested market data is not subscribed" shown verbatim) is exactly what an unsubscribed ICE leg will produce.
- The desk builds spreads from the MID of each leg's book, so it needs only top-of-book (L1), not depth. Depth is useful only for judging liquidity holes.
- IBKR data does not include exchange-listed spread books unless the spread contract (BAG/combo or exchange spread symbol) is requested. The desk's mid-of-legs spread can differ from the exchange spread book, where implied prices may be better.

### Gaps
- Current Dec 2026 IBKR prices for every bundle; IBKR's pages could not be fetched.
- IFAD availability on IBKR is unknown; check IBKR's Exchange Listings page.
- Whether Orient's TT feed duplicates any of these fees is unknown.

## Execution: TT Autospreader, legging risk, and spread vs outright costs

### Takeaway
TT Autospreader builds a synthetic spread from outright legs. It works a quoting order in one leg and sends a hedge order to the other leg only after a fill, so between fill and hedge the trader holds an outright position (legging risk), and the hedge may slip. Exchange-listed spreads avoid this and cross one bid-ask instead of two. I found no independent figures for typical Autospreader slippage.

### Cited Findings
- **Hedge timing.** Hedge orders are sent only after a fill on the quoting leg. A "Pre Hedge Rule" runs after the quote fill and before the hedge is sent; a "Post Hedge Rule" runs while hedge orders rest, and can e.g. get more aggressive if the hedge falls out of the top five price levels. A tick-adjustment setting controls how far Autospreader moves the hedge price — [TT Autospreader reference](https://library.tradingtechnologies.com/trade/spread-trading/autospreader/reference-autospreader/autospreader-reference/); [TT Autospreader orders](https://library-test.tradingtechnologies.com/trade/spread-trading/autospreader/description-autospreader/autospreader-orders/)
- **Pre-trade checks and legged state.** All potential quoting and hedge orders are risk-checked before the spread goes to market. If a contract closes while hedges are working, quoting orders are pulled but hedge orders "remain working in a legged state" — [TT Autospreader reference](https://library.tradingtechnologies.com/trade/spread-trading/autospreader/reference-autospreader/autospreader-reference/)
- **No native stops.** Autospreader does not support stops on Autospreader instruments; stop logic must be built in ADL — [TT blog on ADL with Autospreader](https://tradingtechnologies.com/blog/2021/06/01/optimize-your-autospreader-experience-with-adl/). TT Hedge Manager exists for managing hedges — [TT Hedge Manager overview](https://library-test.tradingtechnologies.com/trade/spread-trading/hedge-manager/description-hedge-manager/hedge-manager-overview/)
- **Practitioner caution.** Managing partial fills, legging risk, re-quoting and venue rules "often turns 'riskless' spreads into dangerous outright exposure" (practitioner commentary, not authoritative) — [search result: LinkedIn commentary](https://cy.linkedin.com/in/denis-denisov-32519515a)
- **One bid-ask.** A listed calendar spread crosses one bid-ask spread, against two when legging outrights — [CME Treasury calendar spreads](https://www.cmegroup.com/trading/interest-rates/files/treasury-futures-calendar-spreads.pdf)

### Inferences
- For a hand trader, the cost hierarchy is: (1) a listed spread or implied book, one bid-ask, no legging; (2) Autospreader with a passive quote in the less-liquid leg and an aggressive hedge in the more-liquid leg, usually the cheapest synthetic, but carrying legging and hedge-slippage risk; (3) manual legging, the worst. This matches the desk rule to record entries at the executable side of both legs as a conservative estimate.
- Whether Orient's TT licence includes Autospreader (it is often an add-on, and may be co-located or server-side at Orient) must be asked of Orient.
- Spread bid-ask cost as a share of expected spread move matters more than for outrights, because spread moves are small. A one-tick round-trip cost in both legs can be a large fraction of a typical calendar-spread swing.

### Gaps
- I found no quantitative data on typical Autospreader slippage, or on bid-ask widths of listed spreads versus legged spreads for CL/NG/ZC/KC/GC.
- Orient Futures' TT configuration (Autospreader / ADL / server-side availability, fees) is unknown.

## Opportunity vs risk: how professionals rank spread trades

### Takeaway
Practitioner ranking combines: (1) seasonality statistics (Moore-style historical win rate, average profit and drawdown per entry/exit window), read in the right direction and with entry timing; (2) a relative-value measure (z-score of the spread versus its history, or carry/roll yield of the curve, which a factor literature supports); (3) risk normalised by margin (expected move or vol per dollar of margin); and (4) context such as COT positioning and fundamentals. Academic evidence supports carry/term-structure premia in US commodities. Calendar-spread momentum on its own showed no significant returns.

### Cited Findings
- **Carry and momentum factors.** A three-factor model (average commodity, carry, momentum) explains cross-sectional and time-series commodity returns; momentum carries information beyond carry — [Szymanowska et al., NBER](https://conference.nber.org/conf_papers/f69874/f69874.pdf)
- **Spread momentum does not pay.** Calendar-spread time-series momentum across 22 US commodity futures over more than 30 years produced returns "not statistically different from a benchmark", with "very low or negative returns" — [Shang, Serra & Garcia (2023), J. Agric. Econ.](https://ideas.repec.org/a/bla/jageco/v74y2023i1p24-47.html); [Illinois Experts](https://experts.illinois.edu/en/publications/ride-the-trend-is-there-spread-momentum-profit-in-the-us-commodit/)
- **Term premia.** Term premia captured by calendar-spread factors are significant in US markets but weak in Chinese markets — [AUT/ACFR paper](https://acfr.aut.ac.nz/__data/assets/pdf_file/0010/34858/Chaohua-643838-ChineseCommodities20160503.pdf)
- **Roll yield vs seasonality.** In seasonal markets (NG, grains, softs), high roll yield often reflects seasonality rather than true tightness — [WisdomTree](https://www.wisdomtree.com/pl/insights/blog/please-mind-the-slope-why-futures-curves-matter)
- **Seasonal statistics (vendor, self-reported).** About 5,200 historical seasonal trades with a 77% win rate in aggregate, but results change substantially by entry week. The same heating-oil spread showed 82% wins on the buy side (602 trades, avg +$1,874) against 37% wins and a 43% large-loss frequency on the sell side (832 trades, avg −$269), so direction matters — [Barchart: biggest surprise from 15 years of seasonal spread research](https://www.barchart.com/story/news/2102435/the-biggest-surprise-from-15-years-of-seasonal-spread-research-direction-matters); [Barchart: beyond carry](https://www.barchart.com/story/news/3014501/beyond-carry-why-direction-matters-in-commodity-spread-trading); [Barchart: timing is more than a calendar](https://www.barchart.com/story/news/3464275/building-better-commodity-spreads-part-2-timing-is-more-than-a-calendar)
- **Set exit rules in advance.** Define holding period, risk commitment and exit conditions before entry; seasonal patterns can stop working — [Webull/Barchart: when a seasonal spread stops following the pattern](https://www.webull.com/news/15724490359972864); [FXEmpire](https://www.fxempire.com/education/article/the-truth-about-trading-commodity-seasonality-what-still-works-and-what-doesnt-1531337)
- **COT.** COT is described as "an important source" for seasonal traders — [Wikipedia: seasonal traders](https://www.wikipedia.org/wiki/Seasonal_traders). I found no rigorous study of COT as a filter for spreads.

### Inferences
- A practical ranking score for the desk could be computed from data it already has:
  - **Edge:** |z| at entry, where expected reversion ≈ (z × σ_spread × k), in money.
  - **Risk:** σ_spread × k over the expected holding period, plus a stress move (the worst historical N-day move).
  - **Capital:** Orient's margin for the pair.
  - **Return on margin:** edge / margin.
  - **Reward-to-risk:** edge / stress move.
  - **Cost hurdle:** both legs' bid-ask plus commissions.
  A trade passes only if edge exceeds the cost hurdle by a multiple, and the stress move fits the account. This is consistent with the desk's existing margin-based TP/SL.
- Seasonality and carry should be used as a prior or filter on direction, not as the trigger, given the direction asymmetry and the weak spread-momentum evidence.

### Gaps
- No Moore Research primary material was retrieved (paywalled / not in results), so I cannot cite their exact methodology. It is widely described as historical seasonal windows with win-rate ≥ 80% over 15 years, but that is unverified here.
- I found no published prop-desk ranking framework; the inferences above are synthesis, not a cited professional standard.

## Common pitfalls: trending spreads (regime change), squeezes near expiry, overnight liquidity holes

### Takeaway
The classic failure is a spread that "looks cheap" by history but is in a new regime. The best-known case is the NG March/April "widowmaker": Amaranth lost over $6bn in 2006 when it collapsed, and the spread broke down to record lows again in 2023 on weather forecasts. Front-month spreads near expiry can be squeezed, and the binding exit date matters. Overnight books in softs and deferred months are thin.

### Cited Findings
- **Amaranth.** Amaranth bet that the 2007 (and 2008) March/April NG spread would widen. The 2007 Mar/Apr difference peaked at $2.60 in July 2006 and then collapsed; Amaranth lost over $6bn — [Senate PSI report on excessive speculation in natural gas](https://www.hsgac.senate.gov/imo/media/doc/REPORTExcessiveSpeculationintheNaturalGasMarket.pdf); [NYT via Kellogg](https://kellogg.northwestern.edu/faculty/mcdonald/ftp/common/articles/nyt_092906_amaranthtrade.html); [Wikipedia: Amaranth Advisors](https://en.wikipedia.org/wiki/Amaranth_Advisors)
- **Why "widowmaker".** The name comes from rapid moves driven by changing weather forecasts. In Jan 2023 the March/April spread fell to a record low, toward unusual contango, as cold-weather hopes faded — [BOE Report / Reuters, Jan 2023](https://boereport.com/2023/01/18/u-s-natgas-price-slump-pushes-widow-maker-toward-unusual-contango/); [Oilprice](https://oilprice.com/Latest-Energy-News/World-News/Widowmaker-Natural-Gas-Trade-Collapses-On-Mild-Winter-Forecast.amp.html)
- **Seasonal patterns break.** They "can change" and need constant checking; "this time it's different" and noise both cut against the trader — [FXEmpire](https://www.fxempire.com/education/article/the-truth-about-trading-commodity-seasonality-what-still-works-and-what-doesnt-1531337); [Webull/Barchart](https://www.webull.com/news/15724490359972864)
- **Expiry.** Exit by the earliest of broker cut-off, FND and LTD; brokers may force-liquidate — [Tradeify](https://tradeify.co/education/first-notice-day-and-last-trading-day); [tastytrade](https://tastyworks.freshdesk.com/support/solutions/articles/43000601988-what-is-first-notice-and-why-should-i-care-). ICE Brent caps positions at 7,000 lots in the last five days, a sign of expiry concentration risk — [ICE Brent Index statement](https://www.ice.com/publicdocs/ICE_Brent_Index_Benchmark_Statement.pdf)
- **Legging when one leg closes.** If one leg's market closes mid-hedge, the spread is left "in a legged state" — [TT Autospreader reference](https://library.tradingtechnologies.com/trade/spread-trading/autospreader/reference-autospreader/autospreader-reference/)

### Inferences
- Regime checks before trusting a z-score:
  - Has the curve flipped between contango and backwardation?
  - Has storage or inventory moved to an extreme?
  - Has the spread's rolling mean drifted, i.e. is the band itself trending?
  - Is the history long enough to contain an analogous regime?
  The desk's rule that a roll restarts the band (no mixing of contract months) helps, but it does not detect a regime shift inside one contract pair.
- Squeeze risk concentrates in the front month near the delivery period: NG front spreads into expiry, KC/CC certified-stock squeezes, CL Cushing storage (the April 2020 negative WTI front month is the famous case, though it was not sourced in this session). Using deferred months, or cash-settled twins, reduces it.
- Overnight liquidity holes: the desk already quotes a pair only while BOTH legs trade and does not bridge the daily break. ICE softs have much shorter sessions than CME energy, so a cross-exchange pair has long periods with one leg closed. This is where TT's "legged state" bites.

### Gaps
- I found no quantitative source on overnight bid-ask widening by product, or on MotherRock or other post-2006 NG spread failures.
- The April 2020 negative-WTI episode and 2024 cocoa squeezes were not sourced in this session; the report writer should not cite figures for them from these notes.
