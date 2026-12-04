# Porting ShockFade to Solana: status

## Venue choice (checked 2026-12-04)

| venue | fit | notes |
|---|---|---|
| **Pacifica** | chosen | 80 perps on mainnet (89 markets on testnet), many of the mid-caps the strategy trades; hourly candles; signed REST orders with TP/SL; agent wallets; testnet. Docs: https://docs.pacifica.fi/api-documentation/api |
| Flash Trade v2 | possible | REST + WS, unsigned transactions you sign; fewer markets |
| Jupiter Perps | poor | few majors, API marked work-in-progress |
| Drift / Velocity | no | Drift paused after the April 2026 exploit; successor Velocity had new accounts and deposits disabled as of 2026-11-26 |

## What is built (all in `shockfade/venues/` and `shockfade/runner.py`)

| piece | status |
|---|---|
| Market data: `/info`, `/info/prices`, `/kline` | built; exercised against testnet (read-only) |
| Account reads: `/account`, `/positions`, `/orders` | built; exercised against testnet for a public address |
| Signing (Ed25519, canonical JSON, agent wallet) | built; reproduces the docs' example message byte for byte; sign/verify tested |
| Market order with attached stop / take-profit | built; dry-run verified for real testnet market specs |
| Reduce-only close, position TP/SL, leverage | built; unit-tested with mocked HTTP |
| Hourly runner, state, idempotency, halts | built; unit-tested; dry-run cycle run against live reads |
| **Placing a real order (testnet or mainnet)** | **never done** — needs a wallet; see below |

## Shake-down performed (2026-12-05, `results/testnet_shakedown_output.txt`)
Read-only calls to `https://test-api.pacifica.fi/api/v1` (89 markets parsed, prices, 1h candles, account and positions
for the public example address from Pacifica's docs). Five orders (SOL, ETH, PENGU, kBONK, ZRO) built and signed with a
fixed, public, worthless demo key and verified locally; one historical signal replayed through the runner in
dry-run. Zero POSTs were sent. Not verified: that the venue *accepts* these signatures and payloads, since that
needs a real account. Note testnet prices are synthetic (e.g. SOL ~63) and differ from mainnet.

## What is needed to place a testnet trade
1. A Solana wallet for the main account, registered on Pacifica testnet, with test collateral. The account page I
   queried showed a 100,000 test-USD balance, but how a new testnet account is funded is not documented in the pages
   I could read (the testnet guide is a link to a design file); check the Pacifica app or Discord.
2. A trade-only **agent wallet** bound to that account (https://app.pacifica.fi/apikey, or the SDK's
   `api_agent_keys.py` bind flow). Save its keypair file outside the repo.
3. `.env`: `PACIFICA_ACCOUNT` (main public key), `PACIFICA_AGENT_KEYPAIR_PATH`, `SHOCKFADE_LIVE=1`.
4. `python scripts/run_live.py --once --live`. First check one order by hand with `PacificaTrader` and a tiny size.

## What is needed for a small mainnet run
Everything above on mainnet, a deliberately small funded account (default sizing is $20 per position, max 3 positions,
daily-loss halt $30), `PACIFICA_API_URL=https://api.pacifica.fi/api/v1` and `SHOCKFADE_I_UNDERSTAND_MAINNET=1`.
Run the loop (`--loop`) on an always-on machine; the first cycle pulls ~25 minutes of candle history.

## Open items before relying on it
* Entry timing: the runner acts ~6 minutes after the hour (after the candle refresh), the backtest at the open.
* Pacifica order-book depth and slippage on mid-caps are untested; `slippage_percent` defaults to 0.5.
* A dashboard (positions, every signal, every order) reading from the venue has not been built.
* Deadline for the hackathon brief: Tue 8 Dec 2026, 4:00 pm ET = Wed 9 Dec, 5:00 am Manila.
