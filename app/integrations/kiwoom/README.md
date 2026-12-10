# Kiwoom integration

Keep Kiwoom authentication and account API calls inside this integration module. The rest of the application should consume a normalized portfolio representation rather than Kiwoom-specific response fields.

Before implementing the adapter, confirm the bootcamp's in-app authentication flow, mock-account permissions, exact request/response fields, and token refresh rules. This scaffold intentionally does not guess Kiwoom environment-variable names or make account/API requests.

## Prices (implemented)

`client.py` issues the access token (`/oauth2/token`) and reads current prices: many stocks at once with 관심종목정보요청 `ka10095` (`stk_cd` joined by `|`, at most 100 per call, so more go in several calls; list `atn_stk_infr`), and 주식기본정보요청 `ka10001` one by one only for what that call left out (both `POST /api/dostk/stkinfo`, field `cur_prc`). If no token can be issued (Kiwoom down or in maintenance), a price request gives up at once and serves whatever is cached. `realtime.py` keeps one websocket (`wss://…:10000/api/dostk/websocket`) open: LOGIN with the token, REG the symbols for `0B` 주식체결, echo every PING, and read FID 10 (현재가), 11 (전일대비), 12 (등락율) from `REAL` messages. `app/prices.py` puts one shared cache in front of both, so each symbol is fetched once per minute at most however many players hold it, and `GET /api/v1/prices?symbols=005930,000660` serves it.

| Variable | Meaning |
|---|---|
| `KIWOOM_MODE` | `mock` (모의투자 server) or `live` |
| `KIWOOM_APP_KEY`, `KIWOOM_SECRET_KEY` | From the Kiwoom REST API portal; without them `/prices` answers 503 |
| `KIWOOM_REALTIME` | `true` to subscribe priced symbols to real-time ticks |

Tokens are bound to the IP that issued them (error 8010), so each server issues its own; never copy a token between machines. Real-time ticks only flow during trading hours; outside them `ka10001` gives the last trade.
