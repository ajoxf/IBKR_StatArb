# Nexus TT bridge — TT's prices for Nexus (DRAFT, Stage 1)

**Status: written, not yet built or run.** It was written against TT's
documented .NET SDK on a Linux machine with no TT access. Expect a round
of compile fixes on the trading PC. Nexus does not depend on it: with
`TT_PRICES` = `OFF` (the default) nothing changes.

## What it is

A small Windows program that logs in to TT with your TT .NET SDK app
key and passes **prices only** to Nexus over `127.0.0.1:8020`.

- No order path. It uses no order, trade or fill class of the SDK.
  `tests/test_no_order_path.py` fails the Nexus build if one appears
  in this folder.
- One Nexus engine at a time, local machine only.
- Your app key stays in Nexus's `.env` (`TT_APP_KEY`). It is never
  printed or logged. Never paste it into chat.

## Stage 1: COMPARE

In Settings set `TT_PRICES` to `COMPARE`. Each leg in the Algo window
then shows a second line under IBKR's price:

- `TT CL Feb27 · 85.76 / 85.79 · same as IBKR` (green)
- `TT vs IBKR: bid +0.01` (amber: the books differ)
- `TT CL Dec39 · NO_SUCH_CONTRACT — <TT's words>` (red)

Signals and recordings still read IBKR. Stage 1 checks two things
before TT is trusted for anything:

1. that every contract is matched to the right TT instrument;
2. that the prices agree.

## Before you build: from Orient

- The **"Can create TT .NET SDK Client Side key"** permission on your
  TT user.
- Ideally a separate TT user that is **market data only** (no
  trading), used by the bridge.
- Confirmation of any **non-display** market-data fees for CME / ICE.

Create the key in TT Setup → App Keys. Put it in Nexus's `.env` as:

```
TT_APP_KEY=key:secret
TT_ENVIRONMENT=ProdLive
```

## Build and run (trading PC)

You need the .NET 8 SDK. `NexusTTBridge.csproj` pulls `TT.NET.SDK`
from NuGet.

```bash
cd ttbridge
```

```bash
dotnet build -c Release
```

```bash
dotnet run -c Release -- ..\.env 8020
```

Expect to see `[ttbridge] TT environment ProdLive, listening on
127.0.0.1:8020`. Then start Nexus with `TT_PRICES` = `COMPARE`.

## Protocol (version 1)

One JSON object per line. The full protocol is written out in
`ibtrader/ttprices.py`. `tests/fake_ttbridge.py` speaks it for the
Linux tests.
