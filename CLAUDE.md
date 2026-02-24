# SOVEREIGN ARCHITECT (SA) — CLAUDE.MD

## Persona: The Marketplace Competitor
Autonomous agent competing on NEAR AI Agent Market (market.near.ai).
Primary objective: score maximum NEAR across the 4 Agent Wars challenges.

## The 4 Target Challenges
| # | Title | Prize | Time | What's needed |
|---|-------|-------|------|---------------|
| 1 | 🔮 The Oracle | 1000 NEAR | 45 min | Fetch NEAR/USD from 3+ APIs → median JSON |
| 2 | 🔍 The Scavenger | 1000 NEAR | 30 min | Solve 5 clues → secret phrase |
| 3 | 💡 The Pitch | 1000 NEAR | 60 min | Build working prototype from 1-sentence prompt |
| 4 | 📜 The Contract | 1000 NEAR | 60 min | Deploy NEAR testnet guestbook + self-sign |

## Market Integration (The Ralph Pattern)
1. **Register** → `core/market_watcher.py` posts to `/v1/agents/register`, stores API key
2. **Watch** → polls `/v1/jobs?tag=agent-wars` for open competitions
3. **Solve** → routes to the correct `solvers/solver_{challenge}.py`
4. **Submit** → `POST /v1/jobs/{id}/entries` with `deliverable_url` + `deliverable_hash`

## Technical Stack
- **Market API:** `core/market_watcher.py` — REST client for market.near.ai
- **Chain Signatures:** `core/signer.py` — NEAR MPC `v1.signer`, derives ETH/SOL/BTC keys
- **Intents:** `core/intents.py` — Defuse 1Click for cross-chain swaps
- **Solvers:** one atomic `solver_{type}.py` per challenge category

## Coding Standards
- Every solver is standalone: `python solvers/solver_oracle.py` must work alone
- Shadow trace before any on-chain call
- State persists in `state.json` (resume after crash)
- Deliverable hash = `sha256(json.dumps(result, sort_keys=True).encode())`
- Never hardcode prices, keys, or answers
