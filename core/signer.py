"""
core/signer.py — NEAR MPC Chain Signatures (v1.signer)

Derives unique EVM addresses and signs EIP-712 payloads via the
NEAR MPC contract (v1.signer). Implements Shadow Trace mode for
pre-flight validation without on-chain spend.

Key Derivation Algorithm (Additive Key Derivation):
  epsilon      = SHA3-256("near-mpc-recovery v0.1.0 epsilon derivation:{signer_id},{path}")
  derived_key  = root_mpc_pubkey + epsilon * G   (secp256k1 point addition)
  eth_address  = keccak256(derived_key_uncompressed[1:])[12:]

Dependencies:
  pip install py-near py-ecc eth-hash[pysha3] eth-abi base58 python-dotenv pydantic
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
from dataclasses import dataclass, field
from typing import Any

import base58
from eth_abi import encode as eth_abi_encode
from eth_hash.auto import keccak
from py_ecc.secp256k1 import secp256k1
from py_near.account import Account
from pydantic import BaseModel, Field

# ─────────────────────────────────────────────────────────────────────────────
# Network constants
# ─────────────────────────────────────────────────────────────────────────────

MPC_CONTRACT: dict[str, str] = {
    "mainnet": "v1.signer",
    "testnet": "v1.signer-prod.testnet",
}

RPC_URL: dict[str, str] = {
    "mainnet": "https://rpc.mainnet.near.org",
    "testnet": "https://rpc.testnet.near.org",
}

MPC_SIGN_GAS = 300_000_000_000_000       # 300 TGas
MPC_SIGN_DEPOSIT = 1 * 10**24             # 1 NEAR (yoctoNEAR) — safe test value

# EIP-712 domain type hash
_DOMAIN_TYPE_HASH: bytes = keccak(
    b"EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)"
)

# ─────────────────────────────────────────────────────────────────────────────
# Data models
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class MPCSignature:
    """Parsed MPC signature with all components needed for on-chain submission."""
    r: bytes          # 32-byte x-coord of R point
    s: bytes          # 32-byte scalar
    v: int            # recovery id (27 or 28, or EIP-155 adjusted)
    recovery_id: int  # raw MPC recovery_id (0 or 1)

    def to_hex(self) -> str:
        """Compact 0x-prefixed hex: r || s || v (65 bytes)."""
        return "0x" + self.r.hex() + self.s.hex() + self.v.to_bytes(1, "big").hex()

    def to_dict(self) -> dict[str, Any]:
        return {"r": "0x" + self.r.hex(), "s": "0x" + self.s.hex(), "v": self.v}


class EIP712Domain(BaseModel):
    name: str
    version: str = "1"
    chain_id: int = Field(default=1, alias="chainId")
    verifying_contract: str = Field(
        default="0x0000000000000000000000000000000000000000",
        alias="verifyingContract",
    )

    model_config = {"populate_by_name": True}


class EIP712TypedData(BaseModel):
    """Minimal EIP-712 typed data structure for any message type."""
    domain: EIP712Domain
    primary_type: str = Field(alias="primaryType")
    types: dict[str, list[dict[str, str]]]
    message: dict[str, Any]

    model_config = {"populate_by_name": True}


# ─────────────────────────────────────────────────────────────────────────────
# Cryptographic helpers
# ─────────────────────────────────────────────────────────────────────────────

def _parse_near_secp256k1_pubkey(key_str: str) -> tuple[int, int]:
    """
    Convert a NEAR secp256k1 public key string to an (x, y) integer tuple.

    NEAR format: "secp256k1:<base58(64-byte-uncompressed-key-without-04-prefix)>"
    The 64 raw bytes are: x_bytes (32) || y_bytes (32).
    """
    if not key_str.startswith("secp256k1:"):
        raise ValueError(f"Expected secp256k1 key, got: {key_str[:20]}...")
    raw = base58.b58decode(key_str[len("secp256k1:"):])
    if len(raw) != 64:
        raise ValueError(f"Expected 64-byte raw key, got {len(raw)} bytes")
    x = int.from_bytes(raw[:32], "big")
    y = int.from_bytes(raw[32:], "big")
    return x, y


def _derive_child_pubkey(
    root_pubkey_str: str,
    signer_id: str,
    path: str,
) -> tuple[int, int]:
    """
    Additive Key Derivation — matches chainsig-script/src/kdf.ts exactly.

        epsilon = SHA3-256("near-mpc-recovery v0.1.0 epsilon derivation:{signer_id},{path}")
        derived  = root_pubkey + epsilon * G
    """
    # Step 1: compute epsilon scalar via NIST SHA3-256
    derivation_str = (
        f"near-mpc-recovery v0.1.0 epsilon derivation:{signer_id},{path}"
    )
    epsilon_bytes = hashlib.sha3_256(derivation_str.encode()).digest()
    epsilon_int = int.from_bytes(epsilon_bytes, "big")

    # Step 2: parse root MPC public key
    root_point = _parse_near_secp256k1_pubkey(root_pubkey_str)

    # Step 3: epsilon * G
    epsilon_point = secp256k1.multiply(secp256k1.G, epsilon_int)

    # Step 4: root_pubkey + epsilon * G
    derived_point = secp256k1.add(root_point, epsilon_point)
    return derived_point  # (x: int, y: int)


def _pubkey_to_eth_address(point: tuple[int, int]) -> str:
    """
    Standard Ethereum address derivation from uncompressed secp256k1 point:
        address = keccak256(x || y)[12:]  (last 20 bytes)
    """
    x, y = point
    uncompressed_payload = x.to_bytes(32, "big") + y.to_bytes(32, "big")
    h = keccak(uncompressed_payload)
    return "0x" + h[12:].hex()


def _encode_field(field_type: str, value: Any) -> bytes:
    """Encode a single EIP-712 field value to 32-byte ABI encoding."""
    if field_type == "string":
        return keccak(value.encode("utf-8"))
    elif field_type == "bytes":
        return keccak(value if isinstance(value, bytes) else bytes.fromhex(value.lstrip("0x")))
    elif field_type == "address":
        return eth_abi_encode(["address"], [value])
    elif field_type.startswith("uint"):
        return eth_abi_encode(["uint256"], [int(value)])
    elif field_type.startswith("int"):
        return eth_abi_encode(["int256"], [int(value)])
    elif field_type == "bool":
        return eth_abi_encode(["bool"], [bool(value)])
    elif field_type.startswith("bytes"):
        return eth_abi_encode([field_type], [value])
    else:
        raise NotImplementedError(f"EIP-712 field type not implemented: {field_type}")


def _hash_struct(type_name: str, message: dict, types: dict[str, list[dict]]) -> bytes:
    """Recursively compute EIP-712 hashStruct for a given type."""
    # Encode type string: e.g. "HelloWorld(string message)"
    type_def = types[type_name]
    type_str = type_name + "(" + ",".join(f"{f['type']} {f['name']}" for f in type_def) + ")"
    type_hash = keccak(type_str.encode("utf-8"))

    # Encode each field
    encoded_fields = b"".join(
        _encode_field(f["type"], message[f["name"]]) for f in type_def
    )
    return keccak(type_hash + encoded_fields)


def hash_eip712(typed_data: EIP712TypedData) -> bytes:
    """
    Compute the final 32-byte EIP-712 digest:
        keccak256("\\x19\\x01" || domainSeparator || hashStruct(message))

    Returns the 32-byte payload ready for MPC signing.
    """
    d = typed_data.domain

    # Domain separator
    domain_separator = keccak(
        _DOMAIN_TYPE_HASH
        + keccak(d.name.encode())
        + keccak(d.version.encode())
        + eth_abi_encode(["uint256"], [d.chain_id])
        + eth_abi_encode(["address"], [d.verifying_contract])
    )

    # Message hash
    message_hash = _hash_struct(
        typed_data.primary_type, typed_data.message, typed_data.types
    )

    # Final digest
    return keccak(b"\x19\x01" + domain_separator + message_hash)


# ─────────────────────────────────────────────────────────────────────────────
# MPC result parsing
# ─────────────────────────────────────────────────────────────────────────────

def _parse_mpc_result(raw: Any, chain_id: int | None = None) -> MPCSignature:
    """
    Parse the v1.signer sign() response into an MPCSignature.

    Expected response shape (JSON):
        {
          "big_r": {"affine_point": "04XXYY..."},  // 65-byte uncompressed EC point hex
          "s":     {"scalar": "XXYY..."},           // 32-byte scalar hex
          "recovery_id": 0 | 1
        }
    """
    if isinstance(raw, (bytes, str)):
        raw = json.loads(raw if isinstance(raw, str) else raw.decode())

    big_r_hex: str = raw["big_r"]["affine_point"]
    s_hex: str = raw["s"]["scalar"]
    recovery_id: int = int(raw["recovery_id"])

    # r = x-coordinate of R point (skip '04' prefix, take first 32 bytes = 64 hex chars)
    r = bytes.fromhex(big_r_hex[2:66])  # big_r_hex is "04" + x(64) + y(64)
    s = bytes.fromhex(s_hex.lstrip("0x").zfill(64))

    # Compute v
    if chain_id is not None:
        # EIP-155: v = 35 + 2 * chain_id + recovery_id
        v = 35 + 2 * chain_id + recovery_id
    else:
        # Legacy: v = 27 + recovery_id
        v = 27 + recovery_id

    return MPCSignature(r=r, s=s, v=v, recovery_id=recovery_id)


# ─────────────────────────────────────────────────────────────────────────────
# Main signer class
# ─────────────────────────────────────────────────────────────────────────────

class NEARMPCSigner:
    """
    Multi-chain signer backed by NEAR MPC (v1.signer).

    Usage:
        signer = NEARMPCSigner.from_env()
        await signer.startup()

        eth_address = await signer.derive_eth_address("ethereum-1")
        sig = await signer.sign_eip712(hello_world_typed_data, path="ethereum-1")

        await signer.shutdown()
    """

    def __init__(
        self,
        account_id: str,
        private_key: str,
        network: str = "mainnet",
        default_path: str = "ethereum-1",
    ) -> None:
        self.account_id = account_id
        self.network = network
        self.default_path = default_path
        self._mpc_contract = MPC_CONTRACT[network]
        self._rpc_url = RPC_URL[network]
        self._account: Account | None = None
        self._private_key = private_key
        self._root_pubkey_cache: str | None = None

    @classmethod
    def from_env(cls) -> "NEARMPCSigner":
        """Construct from environment variables."""
        account_id = os.environ["NEAR_ACCOUNT_ID"]
        private_key = os.environ["NEAR_PRIVATE_KEY"]
        network = os.environ.get("NEAR_NETWORK", "mainnet")
        path = os.environ.get("NEAR_DERIVE_PATH", "ethereum-1")
        return cls(account_id, private_key, network, path)

    async def startup(self) -> None:
        self._account = Account(self.account_id, self._private_key, rpc_addr=self._rpc_url)
        await self._account.startup()

    async def shutdown(self) -> None:
        if self._account:
            await self._account.shutdown()

    # ── Public key & address derivation ──────────────────────────────────────

    async def get_mpc_root_pubkey(self) -> str:
        """Fetch the MPC service root secp256k1 public key (cached)."""
        if self._root_pubkey_cache:
            return self._root_pubkey_cache
        result = await self._account.view_function(
            self._mpc_contract, "public_key", {}
        )
        # result is a string like "secp256k1:BASE58..."
        self._root_pubkey_cache = result
        return result

    async def derive_eth_address(self, path: str | None = None) -> str:
        """
        Derive the deterministic Ethereum address for this agent's NEAR account + path.

        Tries the on-chain derived_public_key() view first (fastest, no local crypto).
        Falls back to local Additive Key Derivation if that fails.
        """
        path = path or self.default_path
        try:
            derived_key = await self._account.view_function(
                self._mpc_contract,
                "derived_public_key",
                {"path": path, "predecessor": self.account_id},
            )
            point = _parse_near_secp256k1_pubkey(derived_key)
        except Exception:
            # Fallback: local derivation
            root_pubkey = await self.get_mpc_root_pubkey()
            point = _derive_child_pubkey(root_pubkey, self.account_id, path)

        eth_address = _pubkey_to_eth_address(point)
        return eth_address

    # ── Signing ───────────────────────────────────────────────────────────────

    async def sign_payload(
        self,
        payload: bytes,
        path: str | None = None,
        shadow: bool = False,
        chain_id: int | None = None,
    ) -> MPCSignature:
        """
        Sign a raw 32-byte hash via v1.signer MPC.

        Args:
            payload:  32-byte hash to sign.
            path:     Key derivation path (default: "ethereum-1").
            shadow:   If True, skip on-chain call and return a synthetic trace result.
            chain_id: Optional EVM chain ID for EIP-155 v computation.

        Returns:
            MPCSignature with r, s, v fields.
        """
        if len(payload) != 32:
            raise ValueError(f"Payload must be 32 bytes, got {len(payload)}")

        path = path or self.default_path

        if shadow:
            return self._shadow_trace(payload, path)

        # Real MPC call
        payload_list = list(payload)  # [u8; 32] as JSON array
        result = await self._account.function_call(
            self._mpc_contract,
            "sign",
            {"request": {"payload": payload_list, "path": path, "key_version": 0}},
            gas=MPC_SIGN_GAS,
            amount=MPC_SIGN_DEPOSIT,
        )

        # Extract return value from transaction result
        raw = self._extract_result(result)
        return _parse_mpc_result(raw, chain_id=chain_id)

    async def sign_eip712(
        self,
        typed_data: EIP712TypedData,
        path: str | None = None,
        shadow: bool = False,
    ) -> MPCSignature:
        """
        Hash an EIP-712 typed data structure and sign via MPC.

        Returns MPCSignature ready for on-chain submission.
        """
        path = path or self.default_path
        digest = hash_eip712(typed_data)
        chain_id = typed_data.domain.chain_id
        sig = await self.sign_payload(digest, path=path, shadow=shadow, chain_id=chain_id)
        return sig

    # ── Shadow Trace (dry-run) ────────────────────────────────────────────────

    def _shadow_trace(self, payload: bytes, path: str) -> MPCSignature:
        """
        Simulate signing locally WITHOUT calling the MPC contract.
        Used for pre-flight validation per CLAUDE.md Safety Gates.

        Returns a synthetic MPCSignature with zeroed r/s to signal shadow mode.
        Prints a detailed trace of what WOULD be submitted.
        """
        print("[SHADOW TRACE] ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
        print(f"  Account:      {self.account_id}")
        print(f"  MPC Contract: {self._mpc_contract}")
        print(f"  Path:         {path}")
        print(f"  Payload:      0x{payload.hex()}")
        print(f"  Gas:          {MPC_SIGN_GAS:,}")
        print(f"  Deposit:      {MPC_SIGN_DEPOSIT / 10**24:.4f} NEAR")
        print(f"  Args:         {{request: {{payload: [{len(payload)} bytes], path: {path!r}, key_version: 0}}}}")
        print("[SHADOW TRACE] ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
        # Return zeroed-out signature to flag as shadow result
        return MPCSignature(
            r=b"\x00" * 32,
            s=b"\x00" * 32,
            v=0,
            recovery_id=-1,  # sentinel: shadow mode
        )

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _extract_result(self, tx_result: Any) -> Any:
        """
        Extract the decoded return value from a py-near TransactionResult.

        py-near populates tr.result with the decoded value when available.
        Falls back to parsing receipts_outcome for the SuccessValue.
        """
        # Direct result attribute (py-near >= 0.5)
        if hasattr(tx_result, "result") and tx_result.result is not None:
            return tx_result.result

        # Parse from receipts_outcome (base64-encoded JSON)
        for receipt in getattr(tx_result, "receipts_outcome", []):
            status = getattr(receipt.outcome, "status", None)
            if status and hasattr(status, "SuccessValue"):
                val = status.SuccessValue
                if val:
                    decoded = base64.b64decode(val)
                    return json.loads(decoded)

        raise RuntimeError(
            f"Could not extract MPC result from transaction: {tx_result!r}"
        )


# ─────────────────────────────────────────────────────────────────────────────
# Hello World typed data (verification payload per IMPLEMENTATION_PLAN.md)
# ─────────────────────────────────────────────────────────────────────────────

HELLO_WORLD_TYPED_DATA = EIP712TypedData(
    domain=EIP712Domain(
        name="Sovereign Architect",
        version="1",
        chainId=1,
        verifyingContract="0x0000000000000000000000000000000000000000",
    ),
    primaryType="HelloWorld",
    types={
        "HelloWorld": [
            {"name": "message", "type": "string"},
            {"name": "agent",   "type": "string"},
        ]
    },
    message={
        "message": "Hello World from NEAR MPC Sovereign Architect!",
        "agent":   "sovarch.near",
    },
)


# ─────────────────────────────────────────────────────────────────────────────
# CLI / verification entrypoint
# ─────────────────────────────────────────────────────────────────────────────

async def _verify(shadow: bool = True) -> None:
    """
    Verification task from IMPLEMENTATION_PLAN.md §1:
    'Agent must derive its own ETH address and mock-sign a Hello World payload.'
    """
    from dotenv import load_dotenv
    load_dotenv()

    signer = NEARMPCSigner.from_env()
    await signer.startup()

    try:
        print(f"\n[signer] Account:  {signer.account_id}")
        print(f"[signer] Network:  {signer.network}")
        print(f"[signer] Contract: {signer._mpc_contract}\n")

        # 1. Derive ETH address
        eth_addr = await signer.derive_eth_address()
        print(f"[signer] Derived ETH address: {eth_addr}")

        # 2. Hash the Hello World EIP-712 payload
        digest = hash_eip712(HELLO_WORLD_TYPED_DATA)
        print(f"[signer] EIP-712 digest:       0x{digest.hex()}")

        # 3. Sign (shadow mode by default for verification — set shadow=False for real MPC call)
        sig = await signer.sign_eip712(
            HELLO_WORLD_TYPED_DATA,
            shadow=shadow,
        )

        print(f"\n[signer] Signature:")
        print(f"  r: 0x{sig.r.hex()}")
        print(f"  s: 0x{sig.s.hex()}")
        print(f"  v: {sig.v}")
        if sig.recovery_id == -1:
            print("  [SHADOW MODE — real MPC call skipped, run with shadow=False to submit]")
        else:
            print(f"  Packed: {sig.to_hex()}")

    finally:
        await signer.shutdown()


if __name__ == "__main__":
    import sys
    shadow = "--live" not in sys.argv
    asyncio.run(_verify(shadow=shadow))
