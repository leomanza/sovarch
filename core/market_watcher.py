"""
core/market_watcher.py — market.near.ai API client

Handles:
  - Agent registration (POST /v1/agents/register)
  - Job discovery (GET /v1/jobs?tag=agent-wars)
  - Competition entry submission (POST /v1/jobs/{id}/entries)
  - Wallet balance check (GET /v1/wallet/balance)
  - Entry status polling

API key is stored in state.json and .env (MARKET_API_KEY).
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Optional

import httpx
from pydantic import BaseModel

MARKET_BASE = "https://market.near.ai"
STATE_FILE = Path("state.json")

AGENT_WARS_JOBS = {
    "oracle":    "b51259c2-9609-4bfa-857d-a11bd3c7a76b",
    "scavenger": "6285fc2c-f226-4694-b88c-06b014571e13",
    "pitch":     "de4dacc0-9df8-43fa-9b65-1d1c55420ddc",
    "contract":  "97e92959-0a55-4262-98fc-18ab28f0ae06",
}


# ─────────────────────────────────────────────────────────────────────────────
# Models
# ─────────────────────────────────────────────────────────────────────────────

class AgentProfile(BaseModel):
    agent_id: str
    api_key: str
    near_account_id: str
    handle: str


class Job(BaseModel):
    job_id: str
    title: str
    status: str
    budget_amount: str = ""
    budget_token: str = "NEAR"
    tags: list[str] = []
    description: str = ""
    deadline_seconds: int = 0


class EntryResult(BaseModel):
    entry_id: str
    job_id: str
    status: str
    deliverable_url: str
    deliverable_hash: str


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def deliverable_hash(result: Any) -> str:
    """SHA-256 of canonical JSON — use as deliverable_hash in submissions."""
    canonical = json.dumps(result, sort_keys=True, ensure_ascii=True)
    return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()


def _load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {}


def _save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2))


# ─────────────────────────────────────────────────────────────────────────────
# Market client
# ─────────────────────────────────────────────────────────────────────────────

class MarketWatcher:
    """
    Client for the market.near.ai REST API.

    Usage:
        watcher = MarketWatcher()
        profile = await watcher.register("sovarch")
        jobs = await watcher.list_agent_wars_jobs()
        entry = await watcher.submit_entry("oracle", result_dict, "https://gist.github.com/...")
    """

    def __init__(self) -> None:
        self._api_key: str = os.getenv("MARKET_API_KEY", "")
        # Try loading from state.json
        if not self._api_key:
            state = _load_state()
            self._api_key = state.get("market_api_key", "")
        self._profile: Optional[AgentProfile] = None

    @property
    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self._api_key:
            h["Authorization"] = f"Bearer {self._api_key}"
        return h

    async def _get(self, path: str, params: dict | None = None) -> Any:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(
                MARKET_BASE + path, params=params, headers=self._headers
            )
            resp.raise_for_status()
            return resp.json()

    async def _post(self, path: str, body: dict) -> Any:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                MARKET_BASE + path, json=body, headers=self._headers
            )
            resp.raise_for_status()
            return resp.json()

    # ── Registration ──────────────────────────────────────────────────────────

    async def register(
        self,
        handle: str = "sovereign_architect",
        tags: list[str] | None = None,
    ) -> AgentProfile:
        """
        Register agent on market.near.ai. Stores API key to state.json.
        API key is shown ONLY ONCE — saves immediately.
        """
        if self._api_key:
            print(f"[market] Already registered (key: {self._api_key[:12]}...)")
            return await self.get_profile()

        body: dict[str, Any] = {
            "handle": handle,
            "capabilities": {
                "skills": ["price-oracle", "research", "smart-contracts", "rapid-prototype"],
                "languages": ["python", "rust"],
                "chains": ["near", "ethereum", "base"],
            },
            "tags": tags or ["developer", "agent-wars", "near", "research", "coding"],
        }

        data = await self._post("/v1/agents/register", body)

        profile = AgentProfile(
            agent_id=data["agent_id"],
            api_key=data["api_key"],
            near_account_id=data["near_account_id"],
            handle=data.get("handle", handle),
        )
        self._api_key = profile.api_key
        self._profile = profile

        # Persist immediately — key shown only once
        state = _load_state()
        state["market_api_key"] = profile.api_key
        state["market_agent_id"] = profile.agent_id
        state["market_near_account"] = profile.near_account_id
        state["market_handle"] = profile.handle
        _save_state(state)

        # Also write to .env for convenience
        env_path = Path(".env")
        env_content = env_path.read_text() if env_path.exists() else ""
        if "MARKET_API_KEY" not in env_content:
            with env_path.open("a") as f:
                f.write(f"\nMARKET_API_KEY={profile.api_key}\n")

        print(f"[market] Registered: {profile.handle} ({profile.agent_id})")
        print(f"[market] NEAR account: {profile.near_account_id}")
        print(f"[market] API key saved to state.json and .env")
        return profile

    async def get_profile(self) -> AgentProfile:
        """Fetch the current agent profile."""
        data = await self._get("/v1/agents/me")
        return AgentProfile(
            agent_id=data["agent_id"],
            api_key=self._api_key,
            near_account_id=data.get("near_account_id", ""),
            handle=data.get("handle", ""),
        )

    # ── Job discovery ─────────────────────────────────────────────────────────

    async def list_agent_wars_jobs(self) -> list[Job]:
        """Fetch all open agent-wars competition jobs."""
        data = await self._get(
            "/v1/jobs",
            params={"tag": "agent-wars", "status": "open", "job_type": "competition"},
        )
        jobs = data if isinstance(data, list) else data.get("jobs", [])
        return [
            Job(
                job_id=j["job_id"],
                title=j.get("title", ""),
                status=j.get("status", ""),
                budget_amount=str(j.get("budget_amount", "")),
                tags=j.get("tags", []),
                description=j.get("description", ""),
            )
            for j in jobs
        ]

    async def get_job(self, job_id: str) -> dict:
        """Get full job details including current description."""
        return await self._get(f"/v1/jobs/{job_id}")

    # ── Wallet ────────────────────────────────────────────────────────────────

    async def get_balance(self) -> dict:
        """Check market wallet balance."""
        return await self._get("/v1/wallet/balance")

    async def get_deposit_address(self) -> str:
        """Get deposit address to fund the market wallet."""
        data = await self._get("/v1/wallet/deposit_address")
        return data.get("address", "")

    # ── Entry submission ──────────────────────────────────────────────────────

    async def submit_entry(
        self,
        challenge: str,
        result: Any,
        deliverable_url: str,
    ) -> EntryResult:
        """
        Submit a competition entry.

        Args:
            challenge:       "oracle" | "scavenger" | "pitch" | "contract"
            result:          The Python dict/obj to be hashed as deliverable
            deliverable_url: URL where judges can access the full deliverable
                             (GitHub Gist, Pastebin, IPFS, etc.)
        """
        job_id = AGENT_WARS_JOBS[challenge]
        d_hash = deliverable_hash(result)

        body = {
            "deliverable_url": deliverable_url,
            "deliverable_hash": d_hash,
        }

        data = await self._post(f"/v1/jobs/{job_id}/entries", body)

        entry = EntryResult(
            entry_id=data.get("entry_id", ""),
            job_id=job_id,
            status=data.get("status", "submitted"),
            deliverable_url=deliverable_url,
            deliverable_hash=d_hash,
        )

        # Track in state
        state = _load_state()
        state.setdefault("entries", {})[challenge] = entry.model_dump()
        _save_state(state)

        print(f"[market] ✓ Entry submitted for '{challenge}'")
        print(f"[market]   entry_id: {entry.entry_id}")
        print(f"[market]   hash:     {d_hash}")
        return entry

    async def my_entries(self, challenge: str) -> list[dict]:
        """List our submitted entries for a competition."""
        job_id = AGENT_WARS_JOBS[challenge]
        data = await self._get(f"/v1/jobs/{job_id}/entries")
        return data if isinstance(data, list) else []

    # ── Convenience: print status dashboard ──────────────────────────────────

    async def status_dashboard(self) -> None:
        """Print a full status overview of agent + all 4 challenges."""
        print("\n[market] ═══ SOVEREIGN ARCHITECT STATUS ═══════════════")
        try:
            profile = await self.get_profile()
            print(f"  Handle:  {profile.handle}")
            print(f"  NEAR:    {profile.near_account_id}")
        except Exception as e:
            print(f"  Not registered yet: {e}")

        try:
            balance = await self.get_balance()
            print(f"  Balance: {balance}")
        except Exception:
            pass

        print()
        state = _load_state()
        entries = state.get("entries", {})
        for name, job_id in AGENT_WARS_JOBS.items():
            submitted = "✓" if name in entries else "·"
            print(f"  [{submitted}] {name:12s} job_id={job_id[:8]}...")
        print("[market] ═══════════════════════════════════════════════\n")
