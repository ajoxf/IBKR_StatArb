@echo off
REM  NEXUS IB - LONG BACKTEST. The edge report over about 24 months:
REM  each pair's Algo replayed month by month on the contract months it
REM  would have held (each leg keeps its place in its chain and rolls
REM  ROLL_WARN_DAYS before its last trade; the band restarts at every
REM  roll). IBKR keeps expired futures for about two years.
REM
REM  The FIRST run reads every month from IBKR at its pace - about an
REM  hour a pair. Expired months are then kept in reports\history_cache
REM  and read from there. Nothing is ever sent. Plain ASCII on purpose.

call "%~dp0EDGE-REPORT.bat" --months 24 %*
