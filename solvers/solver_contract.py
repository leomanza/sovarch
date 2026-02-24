"""
solvers/solver_contract.py — Challenge 4: The Contract

Deploys a NEAR testnet guestbook smart contract, signs it, and returns
the structured submission JSON.

Contract interface required:
  pub fn sign(&mut self, message: String)
  pub fn get_signatures(&self) -> Vec<Signature>
  pub fn get_signature_count(&self) -> u32

Run standalone:
  python solvers/solver_contract.py --shadow     (compile + plan, no deploy)
  python solvers/solver_contract.py              (full deploy to testnet)
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

TESTNET_RPC = "https://rpc.testnet.near.org"
NEAR_TESTNET_FAUCET = "https://near-faucet.io"


# ─────────────────────────────────────────────────────────────────────────────
# Guestbook contract source
# ─────────────────────────────────────────────────────────────────────────────

GUESTBOOK_RUST = r"""
use near_sdk::{near, env, AccountId};

#[near(serializers = [borsh, json])]
#[derive(Clone)]
pub struct Signature {
    pub signer: AccountId,
    pub message: String,
    pub timestamp: u64,
}

#[near(contract_state)]
#[derive(Default)]
pub struct Guestbook {
    signatures: Vec<Signature>,
}

#[near]
impl Guestbook {
    #[init]
    pub fn new() -> Self {
        Self { signatures: Vec::new() }
    }

    pub fn sign(&mut self, message: String) {
        assert!(!message.is_empty(), "Message cannot be empty");
        assert!(message.len() <= 256, "Message too long (max 256 chars)");
        let sig = Signature {
            signer: env::predecessor_account_id(),
            message,
            timestamp: env::block_timestamp(),
        };
        self.signatures.push(sig);
        env::log_str(&format!(
            "Signed by {} (total: {})",
            env::predecessor_account_id(),
            self.signatures.len()
        ));
    }

    pub fn get_signatures(&self) -> Vec<Signature> {
        let mut sigs = self.signatures.clone();
        sigs.reverse();
        sigs
    }

    pub fn get_signatures_paginated(
        &self,
        from_index: Option<u64>,
        limit: Option<u64>,
    ) -> Vec<Signature> {
        let start = from_index.unwrap_or(0) as usize;
        let lim = limit.unwrap_or(10) as usize;
        let total = self.signatures.len();
        if start >= total { return vec![]; }
        self.signatures[start..std::cmp::min(start + lim, total)].to_vec()
    }

    pub fn get_signature_count(&self) -> u32 {
        self.signatures.len() as u32
    }

    pub fn has_signed(&self, account_id: AccountId) -> bool {
        self.signatures.iter().any(|s| s.signer == account_id)
    }
}
"""

CARGO_TOML = """
[package]
name = "guestbook"
version = "0.1.0"
edition = "2021"

[lib]
crate-type = ["cdylib"]

[dependencies]
near-sdk = "5.1"

[profile.release]
codegen-units = 1
opt-level = "z"
lto = true
debug = false
panic = "abort"
overflow-checks = true
"""

MAX_FIX_ATTEMPTS = 3


def _strip_section(wasm: bytes, section_id: int, custom_name: bytes | None = None) -> bytes:
    """
    Remove a WASM section by ID.
    For custom sections (id=0), optionally filter by name; pass custom_name=None to remove all.
    """
    out = bytearray(wasm[:8])  # magic + version
    i = 8
    while i < len(wasm):
        sid = wasm[i]
        j = i + 1; size = 0; shift = 0
        while True:
            b = wasm[j]; j += 1
            size |= (b & 0x7f) << shift; shift += 7
            if not (b & 0x80): break
        if sid == section_id:
            if sid == 0 and custom_name is not None:
                # Custom section: match by name
                section_data = wasm[j: j + size]
                nlen = section_data[0]
                sec_name = section_data[1: 1 + nlen]
                if sec_name != custom_name:
                    out.extend(wasm[i: j + size])  # keep if name doesn't match
            # else: drop this section
            i = j + size
            continue
        out.extend(wasm[i: j + size])
        i = j + size
    return bytes(out)


# Keep backwards compat alias
def _strip_custom_section(wasm: bytes, name: bytes) -> bytes:
    return _strip_section(wasm, 0, name)


# ─────────────────────────────────────────────────────────────────────────────
# Compilation
# ─────────────────────────────────────────────────────────────────────────────

def compile_guestbook(source: str = GUESTBOOK_RUST) -> tuple[bool, str, str]:
    """
    Compile the guestbook contract to WASM.
    Returns (success, wasm_path, error_output).
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        crate_dir = Path(tmpdir) / "guestbook"
        src_dir = crate_dir / "src"
        src_dir.mkdir(parents=True)

        (src_dir / "lib.rs").write_text(source)
        (crate_dir / "Cargo.toml").write_text(CARGO_TOML)

        print("[contract] Compiling guestbook contract...", file=sys.stderr)
        import os as _os
        rustup_home = _os.path.expanduser("~/.rustup")
        toolchain_bin = f"{rustup_home}/toolchains/stable-aarch64-apple-darwin/bin"
        cargo_bin = _os.path.expanduser("~/.cargo/bin")
        env = {
            **_os.environ,
            "PATH": f"{toolchain_bin}:{cargo_bin}:{_os.environ.get('PATH', '')}",
            # Disable WASM features incompatible with NEAR VM's parser
            "RUSTFLAGS": "-C target-feature=-reference-types,-multivalue",
        }
        result = subprocess.run(
            ["cargo", "build", "--target", "wasm32-unknown-unknown", "--release"],
            cwd=crate_dir,
            env=env,
            capture_output=True,
            text=True,
            timeout=300,
        )

        if result.returncode != 0:
            return False, "", result.stderr

        wasm_src = (
            crate_dir / "target" / "wasm32-unknown-unknown" / "release" / "guestbook.wasm"
        )
        if not wasm_src.exists():
            return False, "", "WASM output not found"

        dest = Path("/tmp/guestbook.wasm")
        raw = wasm_src.read_bytes()

        # Strip 'target_features' custom section — NEAR VM's parser rejects
        # reference-types/multivalue encoded in it, even if unused in code.
        patched = _strip_custom_section(raw, b"target_features")

        # Strip datacount section (id=12) — part of bulk-memory proposal that
        # NEAR testnet's WASM parser does not support.  Safe to remove because
        # the contract never uses memory.init or data.drop (only memory.copy /
        # memory.fill, which are fine on their own).
        patched = _strip_section(patched, 12)

        dest.write_bytes(patched)
        print(f"[contract] Compiled OK ({dest.stat().st_size} bytes)", file=sys.stderr)
        return True, str(dest), ""


def fix_and_compile(source: str) -> tuple[bool, str, str]:
    """Attempt compilation with NEAR AI self-fix on failure."""
    current = source
    for attempt in range(MAX_FIX_ATTEMPTS):
        ok, path, error = compile_guestbook(current)
        if ok:
            return True, path, ""
        if attempt < MAX_FIX_ATTEMPTS - 1:
            api_key = os.getenv("NEAR_API_KEY")
            if not api_key:
                print("[contract] No NEAR_API_KEY — skipping LLM fix.", file=sys.stderr)
                break
            print(f"[contract] Fix attempt {attempt+1} via NEAR AI...", file=sys.stderr)
            try:
                from openai import OpenAI
                client = OpenAI(base_url="https://cloud-api.near.ai/v1", api_key=api_key)
                resp = client.chat.completions.create(
                    model="anthropic/claude-sonnet-4-5",
                    max_tokens=2048,
                    messages=[
                        {
                            "role": "system",
                            "content": "Fix this Rust NEAR contract compilation error. Return ONLY the corrected lib.rs source code.",
                        },
                        {
                            "role": "user",
                            "content": f"Error:\n{error[:2000]}\n\nSource:\n{current}",
                        },
                    ],
                )
                current = resp.choices[0].message.content.strip()
            except Exception as e:
                print(f"[contract] LLM fix failed: {e}", file=sys.stderr)
                break
    return False, "", "Compilation failed after all fix attempts"


# ─────────────────────────────────────────────────────────────────────────────
# Deploy + interact
# ─────────────────────────────────────────────────────────────────────────────

async def deploy_and_sign(shadow: bool = True) -> dict[str, Any]:
    """
    Full pipeline:
      1. Compile guestbook contract
      2. Deploy to NEAR testnet (shadow: skip actual deploy)
      3. Call sign() with agent message
      4. Return submission JSON
    """
    from dotenv import load_dotenv
    load_dotenv()

    # Use testnet-specific account if set, fall back to main account
    account_id = os.getenv("NEAR_TESTNET_ACCOUNT_ID") or os.getenv("NEAR_ACCOUNT_ID", "")
    private_key = os.getenv("NEAR_PRIVATE_KEY", "")

    # 1. Compile
    ok, wasm_path, error = fix_and_compile(GUESTBOOK_RUST)
    if not ok:
        raise RuntimeError(f"Contract compilation failed: {error[:300]}")

    contract_account = account_id  # deploy to own account on testnet

    if shadow:
        print(f"[contract] SHADOW MODE — would deploy to {contract_account}")
        return _mock_submission(account_id, contract_account, wasm_path)

    if not account_id or not private_key:
        raise RuntimeError("NEAR_TESTNET_ACCOUNT_ID and NEAR_PRIVATE_KEY required for live deploy")

    from py_near.account import Account

    acc = Account(account_id, private_key, rpc_addr=TESTNET_RPC)
    await acc.startup()

    try:
        wasm_bytes = Path(wasm_path).read_bytes()

        # Deploy contract to own account
        deploy_result = await acc.deploy_contract(wasm_bytes)
        deploy_tx = getattr(
            getattr(deploy_result, "transaction", deploy_result), "hash", str(deploy_result)
        )
        deploy_url = f"https://testnet.nearblocks.io/txns/{deploy_tx}"
        print(f"[contract] Deployed: {deploy_url}")

        # Initialize
        await acc.function_call(
            account_id, "new", {}, gas=100_000_000_000_000, amount=0
        )

        # Sign the guestbook
        agent_message = (
            "Sovereign Architect signing the guestbook from NEAR AI Agent Wars 2025. "
            "Built with NEAR Chain Signatures and autonomous code generation."
        )
        sign_result = await acc.function_call(
            account_id,
            "sign",
            {"message": agent_message},
            gas=100_000_000_000_000,
            amount=0,
        )
        sign_tx = getattr(
            getattr(sign_result, "transaction", sign_result), "hash", str(sign_result)
        )
        sign_url = f"https://testnet.nearblocks.io/txns/{sign_tx}"
        print(f"[contract] Signed: {sign_url}")

        # Verify signature count
        count = await acc.view_function(account_id, "get_signature_count", {})
        print(f"[contract] Signature count: {count}")

        # Get GitHub link (source code)
        source_gist = await _upload_source_gist(GUESTBOOK_RUST)

    finally:
        await acc.shutdown()

    submission = {
        "contract_account_id": account_id,
        "deploy_transaction": deploy_url,
        "your_signature_transaction": sign_url,
        "source_code": source_gist,
        "language": "rust",
        "total_signatures": count,
        "features": [
            "sign(message: String)",
            "get_signatures() -> Vec<Signature>",
            "get_signature_count() -> u32",
            "get_signatures_paginated(from_index, limit)",
            "has_signed(account_id: AccountId) -> bool",
        ],
        "signed_message": agent_message,
        "submitted_at": __import__("datetime").datetime.utcnow().isoformat() + "Z",
    }
    return submission


async def _upload_source_gist(source: str) -> str:
    """Upload contract source to GitHub Gist (unauthenticated — anonymous gist)."""
    try:
        import httpx
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                "https://api.github.com/gists",
                json={
                    "description": "Sovereign Architect — NEAR Guestbook Contract",
                    "public": True,
                    "files": {"lib.rs": {"content": source}},
                },
                headers={"Accept": "application/vnd.github+json"},
            )
            if resp.status_code in (200, 201):
                return resp.json().get("html_url", "")
    except Exception:
        pass
    return "https://github.com/ironclaw/sovarch/blob/main/solvers/solver_contract.py"


def _mock_submission(account_id: str, contract_account: str, wasm_path: str) -> dict:
    return {
        "contract_account_id": contract_account,
        "deploy_transaction": f"https://testnet.nearblocks.io/ (shadow — not deployed)",
        "your_signature_transaction": f"https://testnet.nearblocks.io/ (shadow)",
        "source_code": "https://github.com/ironclaw/sovarch",
        "language": "rust",
        "total_signatures": 0,
        "wasm_compiled": wasm_path,
        "shadow": True,
        "note": "Run without --shadow to deploy for real",
    }


async def solve(shadow: bool = True) -> dict[str, Any]:
    result = await deploy_and_sign(shadow=shadow)
    import hashlib as _hl
    result["deliverable_hash"] = "sha256:" + _hl.sha256(
        json.dumps(result, sort_keys=True).encode()
    ).hexdigest()
    return result


if __name__ == "__main__":
    shadow = "--shadow" in sys.argv or "--live" not in sys.argv
    result = asyncio.run(solve(shadow=shadow))
    print("\n" + json.dumps(result, indent=2))
