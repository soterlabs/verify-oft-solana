#!/usr/bin/env python3
"""
Verify USDS OFT Store roles, pause status, and governance chain.

Part 1: Solana — Fetch OFT Store account via RPC and deserialize roles.
Part 2: Ethereum — Verify that admin/unpauser is controlled by Sky Governance
         by calling L1GovernanceRelay.wards() and GovernanceOAppSender.owner().

Struct source: https://github.com/sky-ecosystem/sky-oapp-oft/blob/main/programs/oft/src/state/oft.rs

Usage:
    pip install base58
    python3 verify_oft_store.py
"""

import base64
import hashlib
import json
import struct
import sys
from urllib.request import Request, urlopen
from urllib.error import URLError

try:
    import base58
except ImportError:
    print("Missing dependency. Install with: pip install base58")
    sys.exit(1)


# ──────────────────────────────────────────────
# Configuration — Solana
# ──────────────────────────────────────────────

OFT_STORE_PDA = "BEvTHkTyXooyaJzP8egDUC7WQK8cyRrq5WvERZNWhuah"
OFT_PROGRAM = "SKYTAiJRkgexqQqFoqhXdCANyfziwrVrzjhBaCzdbKW"
GOVERNANCE_OAPP_PROGRAM = "SKYGRikJcGSa3jC5HDyzDrVsmkCk3e5SqAurycny8PW"

EXPECTED_ADMIN = "AYPtjx4Hc8us1ikULUedkmZ3wtiD6tmL7gK3qe4V3oHt"
EXPECTED_PAUSER = "5hARLsT1VA2AmuGL2AXUeSyyFG6o2Fcpb9S6aKXNsbeK"
EXPECTED_UNPAUSER = "AYPtjx4Hc8us1ikULUedkmZ3wtiD6tmL7gK3qe4V3oHt"

SOLANA_RPC = "https://api.mainnet-beta.solana.com"

# Anchor discriminator for set_pause = SHA256("global:set_pause")[:8]
SET_PAUSE_DISCRIMINATOR = "3f209a0238674f2d"

# OFTStore struct layout (Anchor account with 8-byte discriminator prefix):
#
# pub struct OFTStore {
#     pub oft_type: OFTType,        // 1 byte  (enum: 0=Native, 1=Adapter)
#     pub ld2sd_rate: u64,          // 8 bytes (little-endian)
#     pub token_mint: Pubkey,       // 32 bytes
#     pub token_escrow: Pubkey,     // 32 bytes
#     pub endpoint_program: Pubkey, // 32 bytes
#     pub bump: u8,                 // 1 byte
#     pub tvl_ld: u64,              // 8 bytes (little-endian)
#     pub admin: Pubkey,            // 32 bytes
#     pub default_fee_bps: u16,     // 2 bytes (little-endian)
#     pub paused: bool,             // 1 byte
#     pub pauser: Option<Pubkey>,   // 1 + 32 bytes
#     pub unpauser: Option<Pubkey>, // 1 + 32 bytes
# }
# Total: 8 + 1+8+32+32+32+1+8+32+2+1+33+33 = 223 bytes

EXPECTED_SIZE = 223

# ──────────────────────────────────────────────
# Configuration — Ethereum
# ──────────────────────────────────────────────

# Public Ethereum RPC (rate-limited but sufficient for read calls)
ETH_RPCS = [
    "https://ethereum-rpc.publicnode.com",
    "https://eth.llamarpc.com",
    "https://rpc.ankr.com/eth",
    "https://cloudflare-eth.com",
]

# Governance chain addresses
PAUSE_PROXY = "0xBE8E3e3618f7474F8cB1d074A26afFef007E98FB"
L1_GOVERNANCE_RELAY = "0x2beBFe397D497b66cB14461cB6ee467b4C3B7D61"
GOVERNANCE_OAPP_SENDER = "0x27FC1DD771817b53bE48Dc28789533BEa53C9CCA"

# Function selectors
# wards(address) = keccak256("wards(address)")[:4]
# owner()        = keccak256("owner()")[:4]
WARDS_SELECTOR = "0xbf353dbb"
OWNER_SELECTOR = "0x8da5cb5b"


# ──────────────────────────────────────────────
# RPC helpers
# ──────────────────────────────────────────────

def solana_rpc(method: str, params: list) -> dict:
    """JSON-RPC request to Solana mainnet."""
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = Request(SOLANA_RPC, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())
    except URLError as e:
        print(f"  ERROR: Solana RPC failed: {e}")
        sys.exit(1)


def eth_rpc(method: str, params: list) -> dict:
    """JSON-RPC request to Ethereum mainnet. Tries multiple RPCs until one works."""
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    headers = {"Content-Type": "application/json", "User-Agent": "verify-oft-store/1.0"}
    for rpc_url in ETH_RPCS:
        req = Request(rpc_url, data=payload, headers=headers)
        try:
            with urlopen(req, timeout=15) as resp:
                result = json.loads(resp.read())
                if "error" not in result:
                    return result
        except (URLError, Exception):
            continue
    print(f"  ERROR: All Ethereum RPCs failed")
    return {"error": "All RPCs failed"}


def eth_call(to: str, data: str) -> str | None:
    """Execute eth_call and return the hex result, or None on error."""
    result = eth_rpc("eth_call", [{"to": to, "data": data}, "latest"])
    if "error" in result:
        print(f"  ERROR: eth_call failed: {result['error']}")
        return None
    return result.get("result")


# ──────────────────────────────────────────────
# Decode helpers
# ──────────────────────────────────────────────

def decode_pubkey(data: bytes, offset: int) -> str:
    return base58.b58encode(data[offset:offset + 32]).decode()


def decode_option_pubkey(data: bytes, offset: int) -> tuple[str | None, int]:
    """Decode Borsh Option<Pubkey>. Returns (pubkey_or_None, bytes_consumed)."""
    tag = data[offset]
    if tag == 1:
        return decode_pubkey(data, offset + 1), 33
    return None, 33


def is_on_ed25519_curve(pubkey_b58: str) -> bool:
    """Check if a Solana pubkey lies on the ed25519 curve (i.e. has a private key).
    PDAs are specifically chosen to NOT be on the curve."""
    try:
        from hashlib import sha512
        # ed25519 curve order
        q = 2**255 - 19
        d = -121665 * pow(121666, q - 2, q) % q

        pubkey_bytes = base58.b58decode(pubkey_b58)
        if len(pubkey_bytes) != 32:
            return True  # can't determine, assume worst case

        # Decompress the y-coordinate and check if a valid x exists
        y = int.from_bytes(pubkey_bytes, "little") & ((1 << 255) - 1)
        y2 = y * y % q
        x2 = (y2 - 1) * pow(d * y2 + 1, q - 2, q) % q

        if x2 == 0:
            return True  # valid point (x=0)

        # Check if x2 is a quadratic residue (Euler's criterion)
        exp = pow(x2, (q - 1) // 2, q)
        return exp == 1
    except Exception:
        return True  # can't determine, assume worst case


# ──────────────────────────────────────────────
# Part 1: Anchor discriminator
# ──────────────────────────────────────────────

def verify_discriminator() -> bool:
    h = hashlib.sha256(b"global:set_pause").hexdigest()
    computed = h[:16]
    ok = computed == SET_PAUSE_DISCRIMINATOR
    print(f"\n{'='*70}")
    print("1. ANCHOR DISCRIMINATOR VERIFICATION")
    print(f"{'='*70}")
    print(f"  SHA256('global:set_pause')[:8] = {computed}")
    print(f"  Expected discriminator         = {SET_PAUSE_DISCRIMINATOR}")
    print(f"  Match: {'PASS' if ok else 'FAIL'}")
    return ok


# ──────────────────────────────────────────────
# Part 2: OFT Store on-chain decode
# ──────────────────────────────────────────────

def verify_oft_store() -> bool:
    print(f"\n{'='*70}")
    print("2. OFT STORE ON-CHAIN VERIFICATION (Solana)")
    print(f"{'='*70}")
    print(f"  Account: {OFT_STORE_PDA}")
    print(f"  RPC:     {SOLANA_RPC}")
    print()

    result = solana_rpc("getAccountInfo", [OFT_STORE_PDA, {"encoding": "base64"}])

    if "error" in result:
        print(f"  ERROR: {result['error']}")
        return False

    value = result.get("result", {}).get("value")
    if value is None:
        print("  ERROR: Account not found")
        return False

    owner = value["owner"]
    owner_ok = owner == OFT_PROGRAM
    print(f"  Owner:   {owner}")
    print(f"  Owner match (OFT Program): {'PASS' if owner_ok else 'FAIL'}")

    data = base64.b64decode(value["data"][0])
    print(f"  Size:    {len(data)} bytes (expected {EXPECTED_SIZE})")
    if len(data) != EXPECTED_SIZE:
        print("  ERROR: Unexpected account size")
        return False

    print(f"\n{'-'*70}")
    print("DECODED FIELDS")
    print(f"{'-'*70}")

    pos = 0

    disc = data[pos:pos + 8].hex()
    print(f"  [0:8]     discriminator:    {disc}")
    pos += 8

    oft_type = data[pos]
    print(f"  [8]       oft_type:         {'Native' if oft_type == 0 else 'Adapter'} ({oft_type})")
    pos += 1

    ld2sd_rate = struct.unpack_from("<Q", data, pos)[0]
    print(f"  [9:17]    ld2sd_rate:       {ld2sd_rate}")
    pos += 8

    token_mint = decode_pubkey(data, pos)
    print(f"  [17:49]   token_mint:       {token_mint}")
    pos += 32

    token_escrow = decode_pubkey(data, pos)
    print(f"  [49:81]   token_escrow:     {token_escrow}")
    pos += 32

    endpoint_program = decode_pubkey(data, pos)
    print(f"  [81:113]  endpoint_program: {endpoint_program}")
    pos += 32

    bump = data[pos]
    print(f"  [113]     bump:             {bump}")
    pos += 1

    tvl_ld = struct.unpack_from("<Q", data, pos)[0]
    print(f"  [114:122] tvl_ld:           {tvl_ld}")
    pos += 8

    admin = decode_pubkey(data, pos)
    print(f"  [122:154] admin:            {admin}")
    pos += 32

    fee_bps = struct.unpack_from("<H", data, pos)[0]
    print(f"  [154:156] default_fee_bps:  {fee_bps}")
    pos += 2

    paused = bool(data[pos])
    print(f"  [156]     paused:           {paused}")
    pos += 1

    pauser, consumed = decode_option_pubkey(data, pos)
    pauser_str = f"Some({pauser})" if pauser else "None"
    print(f"  [157:190] pauser:           {pauser_str}")
    pos += consumed

    unpauser, consumed = decode_option_pubkey(data, pos)
    unpauser_str = f"Some({unpauser})" if unpauser else "None"
    print(f"  [190:223] unpauser:         {unpauser_str}")
    pos += consumed

    # Role checks
    print(f"\n{'-'*70}")
    print("ROLE VERIFICATION")
    print(f"{'-'*70}")

    checks = []

    admin_ok = admin == EXPECTED_ADMIN
    print(f"  Admin:    {admin}")
    print(f"  Expected: {EXPECTED_ADMIN}")
    print(f"  Match:    {'PASS' if admin_ok else 'FAIL'}")
    checks.append(admin_ok)
    print()

    pauser_ok = pauser == EXPECTED_PAUSER
    print(f"  Pauser:   {pauser}")
    print(f"  Expected: {EXPECTED_PAUSER}")
    print(f"  Match:    {'PASS' if pauser_ok else 'FAIL'}")
    checks.append(pauser_ok)
    print()

    unpauser_ok = unpauser == EXPECTED_UNPAUSER
    print(f"  Unpauser: {unpauser}")
    print(f"  Expected: {EXPECTED_UNPAUSER}")
    print(f"  Match:    {'PASS' if unpauser_ok else 'FAIL'}")
    checks.append(unpauser_ok)

    # Bridge status
    print(f"\n{'-'*70}")
    print("BRIDGE STATUS")
    print(f"{'-'*70}")
    if paused:
        print("  ** BRIDGE IS CURRENTLY PAUSED (frozen) **")
        print("  The set_pause(true) tx would be redundant.")
    else:
        print("  Bridge is LIVE (not paused).")
        print("  The set_pause(true) tx is valid to execute.")

    all_ok = owner_ok and all(checks)
    print(f"\n  Section result: {'ALL CHECKS PASSED' if all_ok else 'SOME CHECKS FAILED'}")
    return all_ok


# ──────────────────────────────────────────────
# Part 3: Admin is a PDA (no private key)
# ──────────────────────────────────────────────

def verify_admin_is_pda() -> bool:
    print(f"\n{'='*70}")
    print("3. ADMIN IS A PDA (no private key)")
    print(f"{'='*70}")
    print(f"  Address: {EXPECTED_ADMIN}")
    print()

    on_curve = is_on_ed25519_curve(EXPECTED_ADMIN)
    if not on_curve:
        print("  The address is OFF the ed25519 curve.")
        print("  This means no private key exists — it is a PDA.")
        print("  It can only 'sign' via invoke_signed() from its owning program.")
        print(f"  Result: PASS")
    else:
        print("  WARNING: The address appears to be ON the ed25519 curve.")
        print("  This means a private key COULD exist. Investigate further.")
        print(f"  Result: FAIL")
    return not on_curve


# ──────────────────────────────────────────────
# Part 4: Ethereum governance chain
# ──────────────────────────────────────────────

def verify_ethereum_governance() -> bool:
    print(f"\n{'='*70}")
    print("4. ETHEREUM GOVERNANCE CHAIN VERIFICATION")
    print(f"{'='*70}")
    print()
    print("  Governance chain:")
    print("    Sky Governance (MKR/SKY holders)")
    print(f"      -> PauseProxy          ({PAUSE_PROXY})")
    print(f"      -> L1GovernanceRelay   ({L1_GOVERNANCE_RELAY})")
    print(f"      -> GovernanceOAppSender({GOVERNANCE_OAPP_SENDER})")
    print("      -> [LayerZero cross-chain message]")
    print(f"      -> Governance OApp     ({GOVERNANCE_OAPP_PROGRAM})")
    print(f"      -> CPI Authority PDA   ({EXPECTED_ADMIN})")
    print()

    checks = []

    # Check 4a: L1GovernanceRelay.wards(PauseProxy) == 1
    print(f"{'-'*70}")
    print("4a. L1GovernanceRelay.wards(PauseProxy) should return 1")
    print(f"{'-'*70}")
    # wards(address) calldata: selector + address padded to 32 bytes
    pause_proxy_padded = PAUSE_PROXY[2:].lower().zfill(64)
    calldata = WARDS_SELECTOR + pause_proxy_padded
    result = eth_call(L1_GOVERNANCE_RELAY, calldata)
    if result:
        value = int(result, 16)
        ok = value == 1
        print(f"  Contract: {L1_GOVERNANCE_RELAY}")
        print(f"  Call:     wards({PAUSE_PROXY})")
        print(f"  Result:   {value}")
        print(f"  Expected: 1 (PauseProxy is authorized)")
        print(f"  Match:    {'PASS' if ok else 'FAIL'}")
        checks.append(ok)
    else:
        print("  Could not query L1GovernanceRelay (RPC error)")
        checks.append(False)
    print()

    # Check 4b: GovernanceOAppSender.owner() == PauseProxy
    print(f"{'-'*70}")
    print("4b. GovernanceOAppSender.owner() should return PauseProxy")
    print(f"{'-'*70}")
    result = eth_call(GOVERNANCE_OAPP_SENDER, OWNER_SELECTOR)
    if result:
        # Result is a 32-byte hex, extract the address (last 20 bytes)
        owner_hex = "0x" + result[-40:]
        ok = owner_hex.lower() == PAUSE_PROXY.lower()
        print(f"  Contract: {GOVERNANCE_OAPP_SENDER}")
        print(f"  Call:     owner()")
        print(f"  Result:   {owner_hex}")
        print(f"  Expected: {PAUSE_PROXY}")
        print(f"  Match:    {'PASS' if ok else 'FAIL'}")
        checks.append(ok)
    else:
        print("  Could not query GovernanceOAppSender (RPC error)")
        checks.append(False)

    all_ok = all(checks)
    print(f"\n  Section result: {'ALL CHECKS PASSED' if all_ok else 'SOME CHECKS FAILED'}")
    return all_ok


# ──────────────────────────────────────────────
# Entry point
# ──────────────────────────────────────────────

if __name__ == "__main__":
    results = []

    results.append(("Anchor discriminator", verify_discriminator()))
    results.append(("OFT Store on-chain", verify_oft_store()))
    results.append(("Admin is PDA", verify_admin_is_pda()))
    results.append(("Ethereum governance", verify_ethereum_governance()))

    print(f"\n{'='*70}")
    print("FINAL SUMMARY")
    print(f"{'='*70}")
    all_ok = True
    for name, ok in results:
        status = "PASS" if ok else "FAIL"
        print(f"  {name:30s} {status}")
        if not ok:
            all_ok = False

    print(f"\n  {'ALL VERIFICATIONS PASSED' if all_ok else 'SOME VERIFICATIONS FAILED'}")
    print(f"{'='*70}")

    if not all_ok:
        sys.exit(1)
