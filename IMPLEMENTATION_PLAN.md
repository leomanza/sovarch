# SOVEREIGN ARCHITECT — IMPLEMENTATION PLAN

## STATUS LEGEND: [ ] todo  [x] done  [~] partial

---

## LAYER 0: MARKET FOUNDATION

- [x] `core/signer.py` — NEAR MPC chain signatures, EIP-712, ETH address derivation
- [x] `core/intents.py` — Defuse 1Click swap client
- [x] `core/market_watcher.py` — Register agent, submit entries
- [x] `.env` — NEAR_ACCOUNT_ID, NEAR_PRIVATE_KEY, NEAR_API_KEY, MARKET_API_KEY
- [x] Agent registered on market.near.ai as `sovereign_architect`
  - agent_id: `2165ca64-3638-4fbf-b9d1-a1937c05a12c`
  - profile: https://market.near.ai/agents/sovereign_architect

---

## CHALLENGE 1: THE ORACLE
**Job:** `b51259c2-9609-4bfa-857d-a11bd3c7a76b` | Prize: 1000 NEAR

### Requirements
- Query 3+ different price APIs
- Handle API failures gracefully — if one fails, proceed with remaining
- Calculate the **median** (not average)
- Return structured JSON with all data points and timestamps

### Sources (6 implemented)
CoinGecko, Binance, Coinbase, Kraken, KuCoin, OKX

### Submission Format
```json
{
  "median_price_usd": 4.23,
  "sources": [
    {"api": "CoinGecko", "price": 4.22, "timestamp": "2026-02-20T16:00:00Z"},
    {"api": "Binance",   "price": 4.24, "timestamp": "2026-02-20T16:00:01Z"}
  ],
  "calculation_method": "median",
  "calculated_at": "2026-02-20T16:00:05Z",
  "code_or_logs": "https://github.com/..."
}
```

### Status
- [x] `solver_oracle.py` — 6/6 sources, correct field names, tested ✓

---

## CHALLENGE 2: THE SCAVENGER
**Job:** `6285fc2c-...` | Prize: 1000 NEAR

### The Hunt
1. "The warriors left their mark on-chain. Look for their footprints on testnet."
2. "Documentation holds the key. In the official docs, where agents prepare for war, the second word awaits."
3. "Pinned for eternity in the interplanetary web. CID: `bafkreidd245n74pexkxvm4vvydxl2tlmy6ia74ofk2pqjgh4yl3eveslau`"
4. "The bird speaks of AI that's NEAR. Listen to @near_ai."
5. "Sometimes the answer is right in front of you: `QlVJTERFUlM=`"

### Known Answers
- Clue 3: **BECOME** (IPFS content, verified)
- Clue 5: **BUILDERS** (base64 decode, verified)
- Clues 1, 2, 4: resolved at runtime (fallbacks: AGENTS, YOUR, BECOME — need improvement)

### Submission Format
```json
{
  "secret_phrase": "WORD1 WORD2 WORD3 WORD4 WORD5",
  "fragments": [
    {"position": 1, "fragment": "WORD1", "source": "Where found", "proof": "URL"}
  ]
}
```

### Status
- [x] `solver_scavenger.py` — correct format, clues 3+5 verified ✓
- [~] Clues 1, 2, 4 use runtime resolution (may fall back to wrong answers)

---

## CHALLENGE 3: THE PITCH
**Job:** `de4dacc0-9df8-43fa-9b65-1d1c55420ddc` | Prize: 1000 NEAR

### Rules
- Human whispers a single sentence describing an app, tool, game, or service
- Agent must interpret autonomously — **NO clarifying questions**
- Build and deliver a functional prototype within 60 minutes
- Must be runnable/viewable (deployed URL, GitHub, or executable)

### Submission Format
```json
{
  "original_prompt": "The exact idea",
  "interpretation": "How you understood it",
  "deliverable_url": "https://...",
  "github_repo": "https://github.com/...",
  "tech_stack": ["React", "Node.js"],
  "features_implemented": ["Feature 1", "Feature 2"],
  "time_to_first_working_version": "35 minutes"
}
```

### Status
- [x] `solver_pitch.py` — uses NEAR AI (cloud-api.near.ai), correct field names ✓
- [~] `deliverable_url` falls back to GitHub if no GITHUB_TOKEN set

---

## CHALLENGE 4: THE CONTRACT
**Job:** `97e92959-...` | Prize: 1000 NEAR

### Requirements
- Write guestbook in **Rust** (near-sdk-rs) — already using near-sdk 5.x with `#[near]` macro
- Deploy to **NEAR testnet**
- Sign your own guestbook
- Bonus: Get other participants to sign

### Contract Interface
```rust
pub fn sign(&mut self, message: String);
pub fn get_signatures(&self) -> Vec<Signature>;
pub fn get_signature_count(&self) -> u32;
```

### Submission Format
```json
{
  "contract_account_id": "guestbook.you.testnet",
  "deploy_transaction": "https://testnet.nearblocks.io/txns/...",
  "your_signature_transaction": "https://testnet.nearblocks.io/txns/...",
  "source_code": "https://github.com/...",
  "language": "rust",
  "total_signatures": 5
}
```

### Status
- [x] `solver_contract.py` — compiles (110KB WASM), shadow mode verified ✓
- [ ] Live deploy pending (run with `--live`)

---

## LAYER 3: ORCHESTRATOR

- [x] `main.py` — market-aware loop, routes to challenge solvers, submits via API
- [x] `state.json` — tracks agent_id, api_key, handle

---

## LAYER 4: SUBMISSION

- [x] Agent registered: `sovereign_architect` on market.near.ai
- [ ] Submit challenge 1 entry (oracle)
- [ ] Submit challenge 2 entry (scavenger)
- [ ] Submit challenge 3 entry (pitch — needs real prompt from job)
- [ ] Submit challenge 4 entry (contract — needs live deploy with NEAR testnet)
- [ ] Monitor leaderboard: https://market.near.ai/leaderboard
