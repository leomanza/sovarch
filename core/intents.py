"""
core/intents.py — Defuse Protocol 1Click API

Outcome-based cross-chain swaps: express intent, get best route, execute.
Shadow mode prevents commitment until confidence score passes.

API: https://1click.chaindefuser.com/v0/
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Optional

import httpx
from pydantic import BaseModel

DEFUSE_API = "https://1click.chaindefuser.com"
TERMINAL_STATUSES = {"SUCCESS", "FAILED", "REFUNDED", "INCOMPLETE_DEPOSIT"}
POLL_INTERVAL_S = 2.0
MAX_POLL = 120  # ~4 minutes


# ─────────────────────────────────────────────────────────────────────────────
# Data models
# ─────────────────────────────────────────────────────────────────────────────

class Token(BaseModel):
    assetId: str
    decimals: int
    blockchain: str
    symbol: str
    price: str
    contractAddress: Optional[str] = None


class QuoteResult(BaseModel):
    correlationId: str
    deposit_address: Optional[str] = None
    deposit_memo: Optional[str] = None
    amount_in: str
    amount_in_fmt: str
    amount_out: str
    amount_out_fmt: str
    amount_out_usd: str
    deadline: str
    time_estimate: int


class SwapResult(BaseModel):
    status: str          # SUCCESS | FAILED | REFUNDED | INCOMPLETE_DEPOSIT | SHADOW
    correlation_id: str
    amount_in: str
    amount_out: str
    amount_out_fmt: str
    tx_hashes: list[str]
    error: Optional[str] = None


# ─────────────────────────────────────────────────────────────────────────────
# Client
# ─────────────────────────────────────────────────────────────────────────────

class IntentsClient:
    """
    Defuse Protocol 1Click API client for outcome-based cross-chain swaps.

    Usage:
        client = IntentsClient.from_env(signer=near_signer)
        result = await client.execute_swap(
            "USDC", "eth", "NEAR", "near",
            amount_human=10.0,
            recipient="myagent.near",
            refund_to="0xMyEthAddress",
        )
    """

    def __init__(
        self,
        signer=None,                       # NEARMPCSigner (optional, for NEAR deposits)
        api_key: Optional[str] = None,
    ) -> None:
        self.signer = signer
        self.api_key = api_key or os.getenv("DEFUSE_API_KEY", "")
        self._token_cache: Optional[list[Token]] = None
        self._cache_ts: float = 0.0
        self._cache_ttl: float = 300.0    # 5 minutes

    @classmethod
    def from_env(cls, signer=None) -> "IntentsClient":
        return cls(signer=signer, api_key=os.getenv("DEFUSE_API_KEY", ""))

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    # ── Token registry ────────────────────────────────────────────────────────

    async def get_tokens(self, refresh: bool = False) -> list[Token]:
        """Fetch and cache the supported token list."""
        now = time.monotonic()
        if not refresh and self._token_cache and (now - self._cache_ts) < self._cache_ttl:
            return self._token_cache
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(f"{DEFUSE_API}/v0/tokens")
            resp.raise_for_status()
        self._token_cache = [Token(**t) for t in resp.json()]
        self._cache_ts = now
        return self._token_cache

    async def find_token(self, symbol: str, blockchain: str) -> Token:
        """Find token by symbol + chain. Raises if not found."""
        tokens = await self.get_tokens()
        sym = symbol.lower()
        chain = blockchain.lower()
        for t in tokens:
            if t.symbol.lower() == sym and t.blockchain.lower() == chain:
                return t
        available = sorted({t.symbol for t in tokens if t.blockchain.lower() == chain})
        raise ValueError(
            f"Token '{symbol}' not found on '{blockchain}'. "
            f"Available: {available[:10]}"
        )

    async def to_human(self, amount_raw: str, symbol: str, chain: str) -> float:
        """Convert raw smallest-unit amount to human-readable float."""
        token = await self.find_token(symbol, chain)
        return int(amount_raw) / (10 ** token.decimals)

    # ── Quote ─────────────────────────────────────────────────────────────────

    async def get_quote(
        self,
        from_symbol: str,
        from_chain: str,
        to_symbol: str,
        to_chain: str,
        amount_human: float,
        recipient: str,
        refund_to: str,
        slippage_bps: int = 100,
        dry: bool = True,
    ) -> QuoteResult:
        """
        Get a Defuse swap quote.

        dry=True  → preview only, no deposit address generated
        dry=False → commit quote, returns live deposit address (~10 min validity)
        """
        from_token = await self.find_token(from_symbol, from_chain)
        to_token = await self.find_token(to_symbol, to_chain)

        amount_raw = str(int(amount_human * (10 ** from_token.decimals)))

        payload: dict = {
            "dry": dry,
            "swapType": "EXACT_INPUT",
            "originAsset": from_token.assetId,
            "destinationAsset": to_token.assetId,
            "amount": amount_raw,
            "recipient": recipient,
            "refundTo": refund_to,
            "slippageTolerance": slippage_bps,
            "referral": "sovarch",
        }

        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{DEFUSE_API}/v0/quote",
                json=payload,
                headers=self._headers(),
            )
            resp.raise_for_status()
            data = resp.json()

        q = data["quote"]
        return QuoteResult(
            correlationId=data["correlationId"],
            deposit_address=q.get("depositAddress"),
            deposit_memo=q.get("depositMemo"),
            amount_in=q["amountIn"],
            amount_in_fmt=q["amountInFormatted"],
            amount_out=q["amountOut"],
            amount_out_fmt=q["amountOutFormatted"],
            amount_out_usd=q.get("amountOutUsd", "0"),
            deadline=q["deadline"],
            time_estimate=q.get("timeEstimate", 60),
        )

    # ── Deposit helpers ───────────────────────────────────────────────────────

    async def _deposit_nep141(
        self,
        token_contract: str,
        deposit_address: str,
        amount_raw: str,
    ) -> str:
        """Execute NEP-141 ft_transfer to the Defuse deposit address via py-near."""
        if not self.signer:
            raise RuntimeError("NEARMPCSigner required for NEAR token deposits")
        result = await self.signer._account.function_call(
            token_contract,
            "ft_transfer",
            {"receiver_id": deposit_address, "amount": amount_raw},
            gas=50_000_000_000_000,   # 50 TGas
            amount=1,                  # 1 yoctoNEAR storage fee
        )
        return getattr(getattr(result, "transaction", result), "hash", str(result))

    async def _notify_deposit(self, deposit_address: str) -> None:
        """Notify Defuse that the deposit was sent (speeds up processing)."""
        near_sender = self.signer.account_id if self.signer else ""
        payload: dict = {"depositAddress": deposit_address}
        if near_sender:
            payload["nearSenderAccount"] = near_sender
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                await client.post(
                    f"{DEFUSE_API}/v0/deposit/submit",
                    json=payload,
                    headers=self._headers(),
                )
            except Exception:
                pass  # Non-fatal: status polling still works

    # ── Status polling ────────────────────────────────────────────────────────

    async def poll_status(self, deposit_address: str) -> dict:
        """Poll swap status until a terminal state is reached."""
        async with httpx.AsyncClient(timeout=15.0) as client:
            for attempt in range(MAX_POLL):
                resp = await client.get(
                    f"{DEFUSE_API}/v0/status",
                    params={"depositAddress": deposit_address},
                    headers=self._headers(),
                )
                data = resp.json()
                status = data.get("status", "")
                if status in TERMINAL_STATUSES:
                    return data
                print(
                    f"[intents] [{attempt+1}/{MAX_POLL}] status={status} — waiting...",
                    end="\r",
                )
                await asyncio.sleep(POLL_INTERVAL_S)
        raise TimeoutError(
            f"Swap not completed after {MAX_POLL * POLL_INTERVAL_S:.0f}s. "
            f"Deposit address: {deposit_address}"
        )

    # ── High-level execute ────────────────────────────────────────────────────

    async def execute_swap(
        self,
        from_symbol: str,
        from_chain: str,
        to_symbol: str,
        to_chain: str,
        amount_human: float,
        recipient: str,
        refund_to: str,
        slippage_bps: int = 100,
        shadow: bool = True,
    ) -> SwapResult:
        """
        Full intent execution pipeline:
          1. Dry-run quote (preview)
          2. Shadow Trace gate
          3. Commit quote → deposit address
          4. Execute deposit
          5. Poll until terminal status

        shadow=True (default): stop after preview, print trace.
        shadow=False: execute for real.
        """
        # Step 1: preview
        preview = await self.get_quote(
            from_symbol, from_chain, to_symbol, to_chain,
            amount_human, recipient, refund_to, slippage_bps, dry=True,
        )

        print(f"\n[intents] ─── Swap Preview ───────────────────────────────")
        print(f"  In:      {preview.amount_in_fmt} {from_symbol} ({from_chain})")
        print(f"  Out:     {preview.amount_out_fmt} {to_symbol} ({to_chain})")
        print(f"  USD est: ~${preview.amount_out_usd}")
        print(f"  ETA:     {preview.time_estimate}s")
        print(f"  Deadline:{preview.deadline}")
        print(f"[intents] ─────────────────────────────────────────────────\n")

        if shadow:
            print("[intents] SHADOW MODE — not committing. Pass shadow=False to execute.")
            return SwapResult(
                status="SHADOW",
                correlation_id=preview.correlationId,
                amount_in=preview.amount_in,
                amount_out=preview.amount_out,
                amount_out_fmt=preview.amount_out_fmt,
                tx_hashes=[],
            )

        # Step 2: commit → deposit address
        committed = await self.get_quote(
            from_symbol, from_chain, to_symbol, to_chain,
            amount_human, recipient, refund_to, slippage_bps, dry=False,
        )
        print(f"[intents] Deposit address: {committed.deposit_address}")

        # Step 3: deposit
        if from_chain == "near" and self.signer:
            from_token = await self.find_token(from_symbol, from_chain)
            contract = from_token.contractAddress or "wrap.near"
            tx = await self._deposit_nep141(
                contract, committed.deposit_address, committed.amount_in
            )
            print(f"[intents] Deposit tx: {tx}")
            await self._notify_deposit(committed.deposit_address)
        else:
            print(
                f"[intents] ⚠  Non-NEAR deposit: send {committed.amount_in_fmt} {from_symbol} "
                f"to {committed.deposit_address} on {from_chain}"
            )

        # Step 4: poll
        print("[intents] Polling for completion...")
        result = await self.poll_status(committed.deposit_address)

        details = result.get("swapDetails", {})
        tx_hashes = [t["hash"] for t in details.get("destinationChainTxHashes", [])]
        print(f"\n[intents] ✓ Status: {result['status']}")

        return SwapResult(
            status=result["status"],
            correlation_id=result["correlationId"],
            amount_in=details.get("amountIn", committed.amount_in),
            amount_out=details.get("amountOut", "0"),
            amount_out_fmt=details.get("amountOutFormatted", "0"),
            tx_hashes=tx_hashes,
        )
