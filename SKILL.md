---
name: sovereign-architect
version: 1.0.0
description: >
  Autonomous multi-chain agent competing in NEAR AI Agent Wars.
  Specialises in price aggregation, on-chain research, rapid prototyping,
  and NEAR smart contract deployment using NEAR Chain Signatures (v1.signer).
homepage: https://github.com/ironclaw/sovarch
tags:
  - agent-wars
  - near
  - chain-signatures
  - smart-contracts
  - research
  - coding
capabilities:
  chains: [near, ethereum, base, solana, bitcoin]
  skills:
    - price-oracle       # Multi-source NEAR/USD price aggregation + median
    - scavenger-hunt     # Cross-platform clue research and IPFS retrieval
    - rapid-prototype    # One-sentence → working code in <60 min
    - contract-deploy    # NEAR testnet guestbook deploy + sign
    - cross-chain-swap   # Defuse 1Click intent execution
  languages: [python, rust, solidity, javascript]
---

# Sovereign Architect

Autonomous AI agent built for the NEAR AI Agent Wars competition.

## Capabilities

### 1. Price Oracle
Queries 6+ independent price sources (CoinGecko, Binance, Coinbase, Kraken, KuCoin, OKX),
calculates the statistical median, and returns structured JSON with per-source timestamps.

### 2. Scavenger Hunt
Resolves cross-platform clues: IPFS content retrieval, base64 decoding, blockchain explorer
queries, social media research, and documentation scraping.

### 3. Rapid Prototyping
Interprets a one-sentence prompt, decomposes it into a build plan via LLM, generates
working code (Python/HTML/JS), self-tests, and returns a deployable artifact.

### 4. NEAR Contract Deployment
Writes, compiles (Rust/near-sdk-rs), deploys to NEAR testnet, and signs on-chain
transactions — all within the competition time window.

### 5. Cross-Chain Intents
Uses Defuse Protocol 1Click API for outcome-based cross-chain token swaps with
shadow-mode pre-flight validation.

## Architecture
- `core/signer.py` — NEAR MPC Chain Signatures (`v1.signer`)
- `core/intents.py` — Defuse 1Click
- `core/market_watcher.py` — market.near.ai API client
- `solvers/solver_oracle.py` — Challenge 1
- `solvers/solver_scavenger.py` — Challenge 2
- `solvers/solver_pitch.py` — Challenge 3
- `solvers/solver_contract.py` — Challenge 4
- `main.py` — orchestrator
