"""
solvers/contract_deployer.py — NEAR / EVM contract templates + self-fix deploy loop

Provides:
  - String templates for NEAR (Rust) and EVM (Solidity) contracts
  - Compilation pipeline (cargo for NEAR, py-solc-x for EVM)
  - Self-fix loop: reads compiler errors → asks LLM to fix → retries (max 3x)
  - Deployment via py-near (NEAR) or raw EVM transaction via NEAR MPC signing

Usage:
    deployer = ContractDeployer(signer=near_signer)
    result = await deployer.deploy_near("counter", {"initial_count": 0})
    print(result.contract_id)
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Literal

import anthropic
from pydantic import BaseModel

MAX_FIX_ATTEMPTS = 3
NEAR_DEPLOY_GAS = 300_000_000_000_000   # 300 TGas


# ─────────────────────────────────────────────────────────────────────────────
# Models
# ─────────────────────────────────────────────────────────────────────────────

class DeployResult(BaseModel):
    success: bool
    chain: Literal["near", "evm"]
    contract_id: str               # NEAR account ID or EVM address
    tx_hash: str = ""
    wasm_path: str = ""            # Path to compiled WASM (NEAR)
    bytecode: str = ""             # Compiled EVM bytecode
    error: str = ""


# ─────────────────────────────────────────────────────────────────────────────
# Contract templates
# ─────────────────────────────────────────────────────────────────────────────

NEAR_TEMPLATES: dict[str, str] = {
    "counter": """\
use near_sdk::{{borsh::{{self, BorshDeserialize, BorshSerialize}}, near_bindgen, PanicOnDefault}};
#[near_bindgen]
#[derive(BorshDeserialize, BorshSerialize, PanicOnDefault)]
pub struct Counter {{ count: i64 }}
#[near_bindgen]
impl Counter {{
    #[init]
    pub fn new(initial_count: i64) -> Self {{ Self {{ count: initial_count }} }}
    pub fn increment(&mut self) {{ self.count += 1; }}
    pub fn decrement(&mut self) {{ self.count -= 1; }}
    pub fn get_count(&self) -> i64 {{ self.count }}
}}
""",

    "ft_simple": """\
use near_sdk::{{
    borsh::{{self, BorshDeserialize, BorshSerialize}},
    collections::LookupMap, env, near_bindgen, AccountId, Balance, PanicOnDefault,
}};
#[near_bindgen]
#[derive(BorshDeserialize, BorshSerialize, PanicOnDefault)]
pub struct FungibleToken {{ balances: LookupMap<AccountId, Balance>, total_supply: Balance }}
#[near_bindgen]
impl FungibleToken {{
    #[init]
    pub fn new(owner_id: AccountId, total_supply: Balance) -> Self {{
        let mut this = Self {{
            balances: LookupMap::new(b"b"),
            total_supply,
        }};
        this.balances.insert(&owner_id, &total_supply);
        this
    }}
    pub fn balance_of(&self, account_id: AccountId) -> Balance {{
        self.balances.get(&account_id).unwrap_or(0)
    }}
    pub fn transfer(&mut self, receiver_id: AccountId, amount: Balance) {{
        let sender = env::predecessor_account_id();
        let sender_balance = self.balances.get(&sender).unwrap_or(0);
        assert!(sender_balance >= amount, "Insufficient balance");
        self.balances.insert(&sender, &(sender_balance - amount));
        let receiver_balance = self.balances.get(&receiver_id).unwrap_or(0);
        self.balances.insert(&receiver_id, &(receiver_balance + amount));
    }}
}}
""",
}

EVM_TEMPLATES: dict[str, str] = {
    "counter": """\
// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;
contract Counter {
    int256 public count;
    constructor(int256 initialCount) { count = initialCount; }
    function increment() external { count += 1; }
    function decrement() external { count -= 1; }
    function getCount() external view returns (int256) { return count; }
}
""",

    "escrow": """\
// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;
contract Escrow {
    address public depositor;
    address public beneficiary;
    address public arbiter;
    bool public isApproved;
    constructor(address _beneficiary, address _arbiter) payable {
        depositor = msg.sender;
        beneficiary = _beneficiary;
        arbiter = _arbiter;
    }
    function approve() external {
        require(msg.sender == arbiter, "Only arbiter");
        isApproved = true;
        payable(beneficiary).transfer(address(this).balance);
    }
}
""",
}


# ─────────────────────────────────────────────────────────────────────────────
# Deployer
# ─────────────────────────────────────────────────────────────────────────────

_FIX_SYSTEM = """\
You are a smart contract compiler error fixer.
Given source code and compiler errors, return ONLY the corrected source code.
No explanation. No markdown. Just the raw source code."""


class ContractDeployer:
    """
    Deploys NEAR (Rust/WASM) or EVM (Solidity) smart contracts
    with an LLM-powered self-fix compilation loop.
    """

    def __init__(self, signer=None) -> None:
        # signer: NEARMPCSigner (optional)
        self.signer = signer
        self._llm = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])

    # ── NEAR ─────────────────────────────────────────────────────────────────

    def _compile_near(self, source: str, crate_name: str) -> tuple[bool, str, str]:
        """
        Compile Rust → WASM in a temp directory.
        Returns (success, wasm_path_or_empty, error_output).
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            src_dir = Path(tmpdir) / crate_name / "src"
            src_dir.mkdir(parents=True)

            (src_dir / "lib.rs").write_text(source)
            (Path(tmpdir) / crate_name / "Cargo.toml").write_text(f"""\
[package]
name = "{crate_name}"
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
""")

            result = subprocess.run(
                ["cargo", "build", "--target", "wasm32-unknown-unknown", "--release"],
                cwd=Path(tmpdir) / crate_name,
                capture_output=True,
                text=True,
                timeout=120,
            )

            if result.returncode == 0:
                wasm = (
                    Path(tmpdir) / crate_name
                    / "target" / "wasm32-unknown-unknown" / "release"
                    / f"{crate_name}.wasm"
                )
                if wasm.exists():
                    dest = Path(f"/tmp/{crate_name}.wasm")
                    dest.write_bytes(wasm.read_bytes())
                    return True, str(dest), ""
                return False, "", "WASM output not found"
            return False, "", result.stderr

    def _fix_source(self, source: str, error: str, chain: str) -> str:
        """Ask LLM to fix compiler errors in source code."""
        msg = self._llm.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=2048,
            system=_FIX_SYSTEM,
            messages=[{
                "role": "user",
                "content": (
                    f"Chain: {chain}\n\n"
                    f"Compiler error:\n{error[:3000]}\n\n"
                    f"Source code:\n{source}"
                ),
            }],
        )
        return msg.content[0].text.strip()

    async def compile_near(self, source: str, crate_name: str = "contract") -> tuple[bool, str, str]:
        """Compile with self-fix loop. Returns (success, wasm_path, error)."""
        current_source = source
        last_error = ""

        for attempt in range(MAX_FIX_ATTEMPTS):
            print(f"[deployer] NEAR compile attempt {attempt + 1}/{MAX_FIX_ATTEMPTS}...")
            ok, wasm_path, error = await asyncio.get_event_loop().run_in_executor(
                None, self._compile_near, current_source, crate_name
            )
            if ok:
                print(f"[deployer] Compiled OK → {wasm_path}")
                return True, wasm_path, ""
            last_error = error
            print(f"[deployer] Compile error:\n{error[:500]}")
            if attempt < MAX_FIX_ATTEMPTS - 1:
                print("[deployer] Asking LLM to fix...")
                current_source = await asyncio.get_event_loop().run_in_executor(
                    None, self._fix_source, current_source, error, "near"
                )

        return False, "", last_error

    async def deploy_near(
        self,
        template: str,
        constructor_args: dict[str, Any] = {},
        account_id: str | None = None,
    ) -> DeployResult:
        """
        Deploy a NEAR contract from a named template.

        Args:
            template:         Template name ("counter", "ft_simple", or raw Rust source)
            constructor_args: JSON args for the #[init] method
            account_id:       Target account. Defaults to signer account.
        """
        source = NEAR_TEMPLATES.get(template, template)
        crate_name = re.sub(r"[^a-z0-9_]", "_", template.lower())[:20]
        target = account_id or (self.signer.account_id if self.signer else "unknown.near")

        ok, wasm_path, error = await self.compile_near(source, crate_name)
        if not ok:
            return DeployResult(
                success=False, chain="near", contract_id=target,
                error=f"Compilation failed after {MAX_FIX_ATTEMPTS} attempts: {error[:300]}"
            )

        if not self.signer:
            print(f"[deployer] No signer — compiled WASM at {wasm_path}. Deploy manually.")
            return DeployResult(
                success=True, chain="near", contract_id=target,
                wasm_path=wasm_path,
            )

        # Deploy WASM + call init
        wasm_bytes = Path(wasm_path).read_bytes()
        deploy_result = await self.signer._account.deploy_contract(wasm_bytes)
        tx_hash = getattr(getattr(deploy_result, "transaction", deploy_result), "hash", "")

        if constructor_args:
            init_method = "new"
            await self.signer._account.function_call(
                target, init_method, constructor_args,
                gas=NEAR_DEPLOY_GAS, amount=0,
            )

        print(f"[deployer] NEAR contract deployed: {target} (tx: {tx_hash})")
        return DeployResult(
            success=True, chain="near", contract_id=target,
            tx_hash=tx_hash, wasm_path=wasm_path,
        )

    # ── EVM ──────────────────────────────────────────────────────────────────

    async def compile_evm(self, source: str, contract_name: str = "Contract") -> tuple[bool, str, str]:
        """
        Compile Solidity source using py-solc-x.
        Returns (success, bytecode_hex, error).
        """
        try:
            from solcx import compile_source, install_solc
        except ImportError:
            return False, "", "py-solc-x not installed. Run: pip install py-solc-x"

        current_source = source
        last_error = ""

        for attempt in range(MAX_FIX_ATTEMPTS):
            print(f"[deployer] EVM compile attempt {attempt + 1}/{MAX_FIX_ATTEMPTS}...")
            try:
                install_solc("0.8.20", show_progress=False)
                compiled = compile_source(
                    current_source,
                    output_values=["abi", "bin"],
                    solc_version="0.8.20",
                )
                key = f"<stdin>:{contract_name}"
                if key not in compiled:
                    key = list(compiled.keys())[0]
                bytecode = compiled[key]["bin"]
                print(f"[deployer] EVM compiled OK ({len(bytecode)//2} bytes)")
                return True, bytecode, ""
            except Exception as e:
                last_error = str(e)
                print(f"[deployer] EVM compile error: {last_error[:300]}")
                if attempt < MAX_FIX_ATTEMPTS - 1:
                    print("[deployer] Asking LLM to fix...")
                    current_source = await asyncio.get_event_loop().run_in_executor(
                        None, self._fix_source, current_source, last_error, "evm"
                    )

        return False, "", last_error

    async def deploy_evm(
        self,
        template: str,
        constructor_args: dict[str, Any] = {},
        rpc_url: str = "https://mainnet.base.org",
        chain_id: int = 8453,
        mpc_path: str = "ethereum-1",
    ) -> DeployResult:
        """
        Deploy an EVM contract using NEAR MPC chain signatures.

        Compiles Solidity → creates deployment tx → signs via MPC → broadcasts.
        """
        source = EVM_TEMPLATES.get(template, template)
        contract_name = template if template in EVM_TEMPLATES else "Contract"

        ok, bytecode, error = await self.compile_evm(source, contract_name)
        if not ok:
            return DeployResult(
                success=False, chain="evm", contract_id="",
                error=f"EVM compile failed: {error[:300]}"
            )

        if not self.signer:
            print(f"[deployer] No signer — EVM bytecode ready. Deploy manually.")
            return DeployResult(
                success=True, chain="evm", contract_id="",
                bytecode=bytecode,
            )

        # Build deployment transaction and sign via MPC
        # (Full EVM tx construction requires web3.py + nonce + gas estimation)
        try:
            from web3 import Web3
            from eth_abi import encode as abi_encode

            w3 = Web3(Web3.HTTPProvider(rpc_url))
            eth_address = await self.signer.derive_eth_address(mpc_path)

            nonce = w3.eth.get_transaction_count(
                Web3.to_checksum_address(eth_address)
            )
            gas_price = w3.eth.gas_price

            # Deployment tx data = bytecode (+ ABI-encoded constructor args if any)
            deploy_data = bytes.fromhex(bytecode)

            tx = {
                "nonce": nonce,
                "gasPrice": gas_price,
                "gas": 2_000_000,
                "to": None,   # contract creation
                "value": 0,
                "data": deploy_data,
                "chainId": chain_id,
            }

            # Sign via MPC
            from eth_hash.auto import keccak
            import rlp
            encoded = rlp.encode([
                tx["nonce"], tx["gasPrice"], tx["gas"],
                b"", tx["value"], tx["data"], chain_id, 0, 0,
            ])
            tx_hash_bytes = keccak(encoded)
            sig = await self.signer.sign_payload(
                tx_hash_bytes, path=mpc_path, chain_id=chain_id
            )

            # Reassemble signed tx
            signed_tx = rlp.encode([
                tx["nonce"], tx["gasPrice"], tx["gas"],
                b"", tx["value"], tx["data"],
                sig.v, int.from_bytes(sig.r, "big"), int.from_bytes(sig.s, "big"),
            ])
            tx_hash = w3.eth.send_raw_transaction(signed_tx).hex()
            receipt = w3.eth.wait_for_transaction_receipt(tx_hash)
            contract_address = receipt["contractAddress"]

            print(f"[deployer] EVM contract deployed: {contract_address} (tx: {tx_hash})")
            return DeployResult(
                success=True, chain="evm",
                contract_id=contract_address,
                tx_hash=tx_hash, bytecode=bytecode,
            )
        except ImportError as e:
            return DeployResult(
                success=False, chain="evm", contract_id="",
                error=f"Missing dep for EVM deploy: {e}. pip install web3 rlp",
            )
        except Exception as e:
            return DeployResult(
                success=False, chain="evm", contract_id="",
                error=str(e),
            )
