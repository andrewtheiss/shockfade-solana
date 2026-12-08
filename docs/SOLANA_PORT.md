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
| **Placing a real order on mainnet** | **done 2026-12-08** with real funds: deposit, agent bind, BTC open + reduce-only close, hourly runner live — [results/mainnet_run.md](../results/mainnet_run.md) |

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

## Small mainnet run (done — see results/mainnet_run.md)
Everything above on mainnet, a deliberately small funded account (default sizing is $20 per position, max 3 positions,
daily-loss halt $30), `PACIFICA_API_URL=https://api.pacifica.fi/api/v1` and `SHOCKFADE_I_UNDERSTAND_MAINNET=1`.
Run the loop (`--loop`) on an always-on machine; the first cycle pulls ~25 minutes of candle history.

Mainnet deposit path (`scripts/mainnet_fund.py`): Anchor `deposit(u64)` on program `PCFA5iYgmqK6MqPhWNKg7Yv7auX7VZ4Cx7T1eJyrAMH`,
central state `9Gdmhq4Gv1LnNMp7aiS1HSVd7pNnXNMsbuXALCQRmGjY`, vault `72R843XwZxqWhsJceARQQTTbYtWy6Zw9et2YV4FpRHTa`
(a USDC token account owned by the central state), USDC mint `EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v`; same account
order as the devnet path and as Pacifica's python-sdk `rest/deposit.py`. Minimum deposit 10 USDC. `scripts/mainnet_proof.py`
binds the agent (POST `/agent/bind`, main-key signed) and does one tiny agent-signed BTC open + reduce-only close.
`scripts/live_runner.sh` is the network-agnostic hourly loop (`testnet_runner.sh` is an alias).

## Open items before relying on it
* Entry timing: the runner acts ~6 minutes after the hour (after the candle refresh), the backtest at the open.
* Pacifica order-book depth and slippage on mid-caps are untested; `slippage_percent` defaults to 0.5.
* A dashboard (positions, every signal, every order) reading from the venue has not been built.
* Deadline for the hackathon brief: Tue 8 Dec 2026, 4:00 pm ET = Wed 9 Dec, 5:00 am Manila.

## Testnet funding and proof run (Pacifica on Solana devnet)
The Pacifica testnet is Solana **devnet** (REST `https://test-api.pacifica.fi/api/v1`). Everything below is scripted
and uses a throwaway wallet whose key lives outside the repo (default `/home/box/secrets/pacifica-testnet/`).

1. **Devnet SOL** (fees and rent, about 0.05 SOL is plenty). The public RPC `requestAirdrop` is closed (HTTP 410) and
   https://faucet.solana.com needs a GitHub sign-in, so this one step is manual: send SOL to the main wallet address.
2. **Mock USDP**: `python scripts/testnet_fund.py mint 5000` calls Pacifica's devnet program `mint_test_usdc`
   (program `peRPsYCcB1J9jvrs29jiGdjkytxs8uHLmSPLKKP9ptm`, mint `USDPqRbLidFGufty2s3oizmDEKdqx7ePTqzDMbf5ZKM`), the
   same instruction as the Faucet page of test-app.pacifica.fi.
3. **Collateral**: `python scripts/testnet_fund.py deposit 5000` calls the program's `deposit`; Pacifica credits the account.
4. **Agent wallet**: `POST /agent/bind` signed by the main wallet binds the trade-only agent key (done by the e2e script).
5. **Proof**: `python scripts/testnet_e2e.py` does 2-4 and then places one minimal agent-signed BTC order and closes it,
   appending order ids and explorer links to `results/testnet_run.md`.
6. **Hourly**: `scripts/testnet_runner.sh start|stop|status` loops `run_live.py --live` on testnet, logging outside the repo.

`testnet_fund.py` and `testnet_e2e.py` need `pip install solders`; they refuse any non-devnet RPC and any mainnet URL.
