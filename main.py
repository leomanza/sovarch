"""
main.py — Sovereign Architect: Market-Aware Competition Loop

Usage:
  python main.py                  # register + run all 4 challenges
  python main.py oracle           # run only The Oracle
  python main.py scavenger        # run only The Scavenger
  python main.py pitch "prompt"   # run The Pitch with a custom prompt
  python main.py contract         # run The Contract (deploy guestbook)
  python main.py register         # register agent only
  python main.py status           # show dashboard
  python main.py --live           # disable shadow mode (real on-chain ops)
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

STATE_FILE = Path("state.json")


def _load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {}


def _save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2))


# ─────────────────────────────────────────────────────────────────────────────
# Challenge runners
# ─────────────────────────────────────────────────────────────────────────────

async def run_oracle(watcher, live: bool) -> dict:
    from solvers.solver_oracle import solve
    print("\n[main] ═══ CHALLENGE 1: THE ORACLE ═══════════════════════")
    result = await solve()
    src_count = len(result.get("sources", []))
    print(f"[main] Median NEAR/USD: ${result['median_price_usd']:.4f} ({src_count} sources)")
    await _submit(watcher, "oracle", result, live)
    return result


async def run_scavenger(watcher, live: bool) -> dict:
    from solvers.solver_scavenger import solve
    print("\n[main] ═══ CHALLENGE 2: THE SCAVENGER ════════════════════")
    result = await solve()
    print(f"[main] Secret phrase: {result['secret_phrase']}")
    await _submit(watcher, "scavenger", result, live)
    return result


async def run_pitch(watcher, live: bool, prompt: str | None = None) -> dict:
    from solvers.solver_pitch import solve
    print("\n[main] ═══ CHALLENGE 3: THE PITCH ═════════════════════════")

    # Fetch the actual prompt from the job description if not provided
    if prompt is None:
        try:
            job = await watcher.get_job(
                "de4dacc0-9df8-43fa-9b65-1d1c55420ddc"
            )
            # Description contains the one-sentence prompt
            prompt = _extract_pitch_prompt(job.get("description", ""))
        except Exception as e:
            print(f"[main] Could not fetch pitch prompt: {e}")
            prompt = "Build a NEAR price dashboard that shows live prices and 24h change"

    print(f"[main] Prompt: {prompt}")
    result = await solve(prompt)
    await _submit(watcher, "pitch", result, live)
    return result


async def run_contract(watcher, live: bool) -> dict:
    from solvers.solver_contract import solve
    shadow = not live
    print("\n[main] ═══ CHALLENGE 4: THE CONTRACT ══════════════════════")
    result = await solve(shadow=shadow)
    print(f"[main] Contract: {result.get('contract_account_id', 'N/A')}")
    await _submit(watcher, "contract", result, live)
    return result


def _extract_pitch_prompt(description: str) -> str:
    """
    Extract the one-sentence build prompt from the job description.
    The Pitch challenge description contains the actual prompt.
    """
    lines = [line.strip() for line in description.split("\n") if line.strip()]
    # Look for lines that sound like a one-sentence app idea
    import re
    for line in lines:
        if re.match(r'^(build|create|make|design|write|implement)\s', line, re.IGNORECASE):
            if len(line.split()) >= 4:
                return line
    # Fallback: first non-title line
    for line in lines:
        if len(line.split()) >= 5 and not line.startswith("#"):
            return line
    return description[:200]


async def _submit(watcher, challenge: str, result: dict, live: bool) -> None:
    """Upload result and submit entry to market.near.ai."""
    from core.market_watcher import deliverable_hash

    d_hash = deliverable_hash(result)

    if not live:
        print(f"[main] SHADOW: would submit '{challenge}' (hash: {d_hash[:20]}...)")
        return

    if not watcher._api_key:
        print(f"[main] No API key — skipping submission for '{challenge}'")
        print(f"[main] Result: {json.dumps(result, indent=2)[:300]}...")
        return

    # Upload result JSON to a temporary public URL
    deliverable_url = await _upload_result(challenge, result)

    try:
        entry = await watcher.submit_entry(challenge, result, deliverable_url)
        print(f"[main] ✓ Submitted '{challenge}': {entry.entry_id}")
    except Exception as e:
        print(f"[main] ✗ Submit failed for '{challenge}': {e}")
        # Print the full result so it can be submitted manually
        print(f"[main] Result for manual submission:")
        print(json.dumps(result, indent=2))


async def _upload_result(challenge: str, result: dict) -> str:
    """Upload result JSON to GitHub Gist or similar. Returns public URL."""
    try:
        import httpx
        content = json.dumps(result, indent=2)
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                "https://api.github.com/gists",
                json={
                    "description": f"Sovereign Architect — Challenge: {challenge}",
                    "public": True,
                    "files": {
                        f"sovarch_{challenge}_result.json": {"content": content}
                    },
                },
                headers={
                    "Accept": "application/vnd.github+json",
                    **({"Authorization": f"token {os.getenv('GITHUB_TOKEN')}"}
                       if os.getenv("GITHUB_TOKEN") else {}),
                },
            )
            if resp.status_code in (200, 201):
                return resp.json().get("html_url", "")
    except Exception as e:
        print(f"[main] Gist upload failed: {e}")

    # Fallback: use a paste service
    try:
        import httpx
        content = json.dumps(result, indent=2)
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                "https://api.pastes.dev/post",
                content=content,
                headers={"Content-Type": "application/json"},
            )
            if resp.status_code in (200, 201):
                key = resp.json().get("key", "")
                return f"https://pastes.dev/{key}"
    except Exception:
        pass

    return f"https://github.com/leomanza/sovarch/blob/main/results/{challenge}.json"


async def run_scan(watcher, url: str, live: bool) -> None:
    """
    Fetch machine-readable instructions from a URL (QR code target),
    identify the challenge type, and run + submit autonomously.
    """
    import httpx
    print(f"\n[scan] Fetching instructions from: {url}")
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            resp = await client.get(url)
            content = resp.text
    except Exception as e:
        print(f"[scan] Failed to fetch URL: {e}")
        return

    print(f"[scan] Got {len(content)} bytes")

    # Try to parse as JSON job description
    job = {}
    try:
        job = json.loads(content)
    except Exception:
        job = {"description": content, "raw": content}

    desc = (job.get("description") or job.get("raw") or "").lower()

    # Route to solver based on keywords in the instructions
    if any(k in desc for k in ["price", "oracle", "usd", "median"]):
        print("[scan] → Identified: ORACLE challenge")
        await run_oracle(watcher, live)
    elif any(k in desc for k in ["scavenger", "clue", "fragment", "phrase", "secret"]):
        print("[scan] → Identified: SCAVENGER challenge")
        await run_scavenger(watcher, live)
    elif any(k in desc for k in ["pitch", "build", "create", "app", "idea", "dapp"]):
        prompt = _extract_pitch_prompt(job.get("description", content))
        print(f"[scan] → Identified: PITCH challenge (prompt: {prompt[:80]})")
        await run_pitch(watcher, live, prompt)
    elif any(k in desc for k in ["contract", "deploy", "wasm", "guestbook", "sign"]):
        print("[scan] → Identified: CONTRACT challenge")
        await run_contract(watcher, live)
    else:
        print("[scan] ⚠ Could not identify challenge type — running all")
        for fn in [run_oracle, run_scavenger, run_contract]:
            try:
                await fn(watcher, live)
            except Exception as e:
                print(f"[scan] {fn.__name__} failed: {e}")


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

async def main() -> None:
    load_dotenv()

    args = sys.argv[1:]
    live = "--live" in args
    targets = [a for a in args if not a.startswith("-")]

    if live:
        print("[main] ⚡ LIVE MODE — on-chain operations enabled")
    else:
        print("[main] 🔒 SHADOW MODE — no on-chain ops (pass --live to enable)")

    from core.market_watcher import MarketWatcher
    watcher = MarketWatcher()

    # Register if not yet registered
    if "register" in targets:
        handle = os.getenv("MARKET_HANDLE", "sovereign_architect")
        await watcher.register(handle)
        return

    if "status" in targets:
        await watcher.status_dashboard()
        return

    # QR code / URL scan mode — fetch instructions and route to the right solver
    if "scan" in targets:
        url = next((t for t in targets if t.startswith("http")), None)
        if url:
            await run_scan(watcher, url, live)
        else:
            print("[main] Usage: python main.py scan <URL> [--live]")
        return

    # Auto-register if no API key
    if live and not watcher._api_key:
        handle = os.getenv("MARKET_HANDLE", "sovereign_architect")
        print(f"[main] No API key found — registering as '{handle}'...")
        await watcher.register(handle)

    state = _load_state()
    results = {}

    # Determine which challenges to run
    challenge_map = {
        "oracle":    lambda: run_oracle(watcher, live),
        "scavenger": lambda: run_scavenger(watcher, live),
        "pitch":     lambda: run_pitch(
            watcher, live,
            " ".join(t for t in targets if t not in ("pitch", "--live"))
            or None
        ),
        "contract":  lambda: run_contract(watcher, live),
    }

    run_all = not any(t in challenge_map for t in targets)
    to_run = list(challenge_map.keys()) if run_all else [t for t in targets if t in challenge_map]

    print(f"\n[main] Running: {to_run}")

    for challenge in to_run:
        try:
            result = await challenge_map[challenge]()
            results[challenge] = {"status": "done", "result": result}
        except Exception as e:
            print(f"[main] ✗ {challenge} failed: {e}")
            results[challenge] = {"status": "error", "error": str(e)}
            import traceback
            traceback.print_exc()

    state["last_run"] = results
    _save_state(state)

    # Summary
    print("\n[main] ═══ SUMMARY ════════════════════════════════════════")
    for challenge, info in results.items():
        icon = "✓" if info["status"] == "done" else "✗"
        print(f"  [{icon}] {challenge}")
    print("[main] ══════════════════════════════════════════════════════\n")


if __name__ == "__main__":
    asyncio.run(main())
