#!/usr/bin/env python3
"""
Decode and verify the set_pause(true) serialized transaction.

Deserializes the base58 v0 versioned transaction and verifies:
- Transaction format (v0, single instruction, no address table lookups)
- Program ID matches the OFT Program
- Accounts match expected pauser (signer+writable) and OFT Store (writable)
- Instruction data contains the correct set_pause discriminator + true argument
- Cross-checks accounts against the OFT Store on-chain state

Usage:
    pip install base58
    python3 verify_tx.py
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
# Configuration
# ──────────────────────────────────────────────

SERIALIZED_TX = (
    "dPgTmyDuAgYZ871N9hKchU8PZQQAtmyYSLpPBrn3HZd2nP4JGzzLmzEds7G6c55v"
    "vPvgCzDsRqGYuHMVG2CexTBykgdfkSFyK7iTS3rZzCUHJb9NqnBRXbhqioo1XhbE"
    "JcjiFQuriFSyHC351Gq7c5vqTTZuThTN6bQaPiuHtJ5KGFJC86YomL3JHFV9UEeW"
    "MB8khdZ7GhgucqE6GyXCuKuhY2UByd2oVvXomUdX4TVFBUuaLjzNkj6sMV4YqiDw"
    "yvAdzdme71J4eUE8pqQB1rryFJwy9p7Krj9"
)

OFT_PROGRAM = "SKYTAiJRkgexqQqFoqhXdCANyfziwrVrzjhBaCzdbKW"
OFT_STORE_PDA = "BEvTHkTyXooyaJzP8egDUC7WQK8cyRrq5WvERZNWhuah"
EXPECTED_PAUSER = "5hARLsT1VA2AmuGL2AXUeSyyFG6o2Fcpb9S6aKXNsbeK"

SET_PAUSE_DISCRIMINATOR = "3f209a0238674f2d"
EXPECTED_IX_DATA_B58 = "oc55b1rv7Bb6"

SOLANA_RPC = "https://api.mainnet-beta.solana.com"


# ──────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────

def read_compact_u16(data: bytes, offset: int) -> tuple[int, int]:
    """Read a Solana compact-u16 encoded value. Returns (value, bytes_consumed)."""
    first = data[offset]
    if first < 0x80:
        return first, 1
    second = data[offset + 1]
    if first < 0xC0:
        return ((first & 0x7F) | (second << 7)), 2
    third = data[offset + 2]
    return ((first & 0x7F) | ((second & 0x7F) << 7) | (third << 14)), 3


def solana_rpc(method: str, params: list) -> dict:
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = Request(SOLANA_RPC, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())
    except URLError as e:
        print(f"  ERROR: RPC failed: {e}")
        return {"error": str(e)}


# ──────────────────────────────────────────────
# Transaction decoder
# ──────────────────────────────────────────────

def decode_v0_transaction(raw: bytes) -> dict:
    """Decode a Solana v0 versioned transaction from raw bytes."""
    pos = 0

    # --- Signatures ---
    num_sigs, consumed = read_compact_u16(raw, pos)
    pos += consumed

    signatures = []
    for _ in range(num_sigs):
        sig = raw[pos:pos + 64]
        signatures.append(sig.hex())
        pos += 64

    # --- Message prefix (version byte) ---
    version_byte = raw[pos]
    # v0 uses a prefix byte with high bit set: 0x80 = version 0
    if version_byte != 0x80:
        raise ValueError(f"Expected v0 version byte 0x80, got 0x{version_byte:02x}")
    pos += 1

    # --- Message header ---
    num_required_sigs = raw[pos]
    pos += 1
    num_readonly_signed = raw[pos]
    pos += 1
    num_readonly_unsigned = raw[pos]
    pos += 1

    # --- Static account keys ---
    num_accounts, consumed = read_compact_u16(raw, pos)
    pos += consumed

    accounts = []
    for i in range(num_accounts):
        pubkey = base58.b58encode(raw[pos:pos + 32]).decode()
        pos += 32
        accounts.append(pubkey)

    # --- Recent blockhash ---
    blockhash = base58.b58encode(raw[pos:pos + 32]).decode()
    pos += 32

    # --- Instructions ---
    num_instructions, consumed = read_compact_u16(raw, pos)
    pos += consumed

    instructions = []
    for _ in range(num_instructions):
        program_id_idx = raw[pos]
        pos += 1

        num_acct_idxs, consumed = read_compact_u16(raw, pos)
        pos += consumed
        account_indices = list(raw[pos:pos + num_acct_idxs])
        pos += num_acct_idxs

        data_len, consumed = read_compact_u16(raw, pos)
        pos += consumed
        ix_data = raw[pos:pos + data_len]
        pos += data_len

        instructions.append({
            "program_id_index": program_id_idx,
            "account_indices": account_indices,
            "data": ix_data,
        })

    # --- Address table lookups ---
    num_lookups, consumed = read_compact_u16(raw, pos)
    pos += consumed

    lookups = []
    for _ in range(num_lookups):
        lookup_key = base58.b58encode(raw[pos:pos + 32]).decode()
        pos += 32
        num_writable, consumed = read_compact_u16(raw, pos)
        pos += consumed
        writable_idxs = list(raw[pos:pos + num_writable])
        pos += num_writable
        num_readonly, consumed = read_compact_u16(raw, pos)
        pos += consumed
        readonly_idxs = list(raw[pos:pos + num_readonly])
        pos += num_readonly
        lookups.append({
            "key": lookup_key,
            "writable": writable_idxs,
            "readonly": readonly_idxs,
        })

    # Derive account flags
    account_flags = []
    for i in range(num_accounts):
        is_signer = i < num_required_sigs
        is_writable = True
        if is_signer and i >= (num_required_sigs - num_readonly_signed):
            is_writable = False
        if not is_signer and i >= (num_accounts - num_readonly_unsigned):
            is_writable = False
        account_flags.append({
            "address": accounts[i],
            "signer": is_signer,
            "writable": is_writable,
        })

    return {
        "version": 0,
        "signatures": signatures,
        "num_required_sigs": num_required_sigs,
        "num_readonly_signed": num_readonly_signed,
        "num_readonly_unsigned": num_readonly_unsigned,
        "accounts": account_flags,
        "blockhash": blockhash,
        "instructions": instructions,
        "address_table_lookups": lookups,
    }


# ──────────────────────────────────────────────
# Verification
# ──────────────────────────────────────────────

def verify_transaction() -> bool:
    print(f"\n{'='*70}")
    print("1. TRANSACTION DECODE")
    print(f"{'='*70}")

    raw = base58.b58decode(SERIALIZED_TX)
    print(f"  Raw size: {len(raw)} bytes")
    print()

    tx = decode_v0_transaction(raw)

    checks = []

    # 1a. Version
    print(f"  Version:             v{tx['version']}")
    version_ok = tx["version"] == 0
    checks.append(version_ok)

    # 1b. Signatures
    is_unsigned = all(c == '0' for c in tx["signatures"][0])
    print(f"  Signatures:          {len(tx['signatures'])} (unsigned: {is_unsigned})")

    # 1c. Header
    print(f"  Required signers:    {tx['num_required_sigs']}")
    print(f"  Read-only signed:    {tx['num_readonly_signed']}")
    print(f"  Read-only unsigned:  {tx['num_readonly_unsigned']}")

    # 1d. Accounts
    print(f"  Static accounts:     {len(tx['accounts'])}")
    for i, acct in enumerate(tx["accounts"]):
        flags = []
        if acct["signer"]:
            flags.append("Signer")
        if acct["writable"]:
            flags.append("Writable")
        else:
            flags.append("ReadOnly")
        print(f"    [{i}] {acct['address']}  [{', '.join(flags)}]")

    # 1e. Blockhash
    print(f"  Recent blockhash:    {tx['blockhash']}")

    # 1f. Instructions
    print(f"  Instructions:        {len(tx['instructions'])}")
    num_ix_ok = len(tx["instructions"]) == 1
    checks.append(num_ix_ok)

    # 1g. Address table lookups
    print(f"  Address lookups:     {len(tx['address_table_lookups'])}")
    no_lookups_ok = len(tx["address_table_lookups"]) == 0
    checks.append(no_lookups_ok)

    # --- Instruction verification ---
    print(f"\n{'='*70}")
    print("2. INSTRUCTION VERIFICATION")
    print(f"{'='*70}")

    ix = tx["instructions"][0]
    program = tx["accounts"][ix["program_id_index"]]["address"]
    ix_accounts = [tx["accounts"][i] for i in ix["account_indices"]]
    ix_data = ix["data"]
    ix_data_b58 = base58.b58encode(ix_data).decode()

    print(f"\n  Program:        {program}")
    program_ok = program == OFT_PROGRAM
    print(f"  Expected:       {OFT_PROGRAM}")
    print(f"  Match:          {'PASS' if program_ok else 'FAIL'}")
    checks.append(program_ok)

    print(f"\n  Accounts:")
    for i, acct in enumerate(ix_accounts):
        flags = []
        if acct["signer"]:
            flags.append("Signer")
        if acct["writable"]:
            flags.append("Writable")
        else:
            flags.append("ReadOnly")
        print(f"    [{i}] {acct['address']}  [{', '.join(flags)}]")

    # Account 0: pauser (signer + writable)
    acct0_ok = (
        ix_accounts[0]["address"] == EXPECTED_PAUSER
        and ix_accounts[0]["signer"]
        and ix_accounts[0]["writable"]
    )
    print(f"\n  Account 0 (pauser):")
    print(f"    Address:   {ix_accounts[0]['address']}")
    print(f"    Expected:  {EXPECTED_PAUSER}")
    print(f"    Signer:    {ix_accounts[0]['signer']} (expected True)")
    print(f"    Writable:  {ix_accounts[0]['writable']} (expected True)")
    print(f"    Match:     {'PASS' if acct0_ok else 'FAIL'}")
    checks.append(acct0_ok)

    # Account 1: OFT Store (writable)
    acct1_ok = (
        ix_accounts[1]["address"] == OFT_STORE_PDA
        and ix_accounts[1]["writable"]
    )
    print(f"\n  Account 1 (OFT Store):")
    print(f"    Address:   {ix_accounts[1]['address']}")
    print(f"    Expected:  {OFT_STORE_PDA}")
    print(f"    Writable:  {ix_accounts[1]['writable']} (expected True)")
    print(f"    Match:     {'PASS' if acct1_ok else 'FAIL'}")
    checks.append(acct1_ok)

    # Instruction data
    print(f"\n  Instruction data:")
    print(f"    Hex:       {ix_data.hex()}")
    print(f"    Base58:    {ix_data_b58}")
    print(f"    Length:    {len(ix_data)} bytes (expected 9: 8 discriminator + 1 arg)")

    data_len_ok = len(ix_data) == 9
    checks.append(data_len_ok)

    # Discriminator
    disc = ix_data[:8].hex()
    expected_disc = hashlib.sha256(b"global:set_pause").hexdigest()[:16]
    disc_ok = disc == expected_disc
    print(f"\n  Discriminator:")
    print(f"    In tx:     {disc}")
    print(f"    Computed:  {expected_disc}  (SHA256('global:set_pause')[:8])")
    print(f"    Match:     {'PASS' if disc_ok else 'FAIL'}")
    checks.append(disc_ok)

    # Argument
    arg = ix_data[8]
    arg_ok = arg == 0x01
    print(f"\n  Argument:")
    print(f"    Value:     0x{arg:02x} ({'true (PAUSE)' if arg == 1 else 'false (UNPAUSE)'})")
    print(f"    Expected:  0x01 (true = pause)")
    print(f"    Match:     {'PASS' if arg_ok else 'FAIL'}")
    checks.append(arg_ok)

    # Instruction data base58
    b58_ok = ix_data_b58 == EXPECTED_IX_DATA_B58
    print(f"\n  Instruction data base58:")
    print(f"    Actual:    {ix_data_b58}")
    print(f"    Expected:  {EXPECTED_IX_DATA_B58}")
    print(f"    Match:     {'PASS' if b58_ok else 'FAIL'}")
    checks.append(b58_ok)

    # --- Cross-check with on-chain state ---
    print(f"\n{'='*70}")
    print("3. CROSS-CHECK: TX PAUSER vs ON-CHAIN OFT STORE PAUSER")
    print(f"{'='*70}")

    result = solana_rpc("getAccountInfo", [OFT_STORE_PDA, {"encoding": "base64"}])
    value = result.get("result", {}).get("value")
    if value:
        data = base64.b64decode(value["data"][0])
        if len(data) == 223:
            # pauser is at offset 157 (Option<Pubkey>: 1 tag + 32 bytes)
            pauser_tag = data[157]
            if pauser_tag == 1:
                on_chain_pauser = base58.b58encode(data[158:190]).decode()
                cross_ok = on_chain_pauser == ix_accounts[0]["address"]
                print(f"  TX signer:        {ix_accounts[0]['address']}")
                print(f"  On-chain pauser:  {on_chain_pauser}")
                print(f"  Match:            {'PASS' if cross_ok else 'FAIL'}")
                checks.append(cross_ok)
            else:
                print("  On-chain pauser:  None (no pauser set!)")
                checks.append(False)
        else:
            print("  ERROR: OFT Store has unexpected size")
            checks.append(False)
    else:
        print("  WARNING: Could not fetch OFT Store for cross-check (RPC error)")
        # Non-fatal: don't append a failure

    # --- Summary ---
    all_ok = all(checks)

    print(f"\n{'='*70}")
    print("TRANSACTION VERIFICATION SUMMARY")
    print(f"{'='*70}")
    summary = [
        ("v0 versioned transaction", version_ok),
        ("Single instruction", num_ix_ok),
        ("No address table lookups", no_lookups_ok),
        ("Program = OFT Program", program_ok),
        ("Account 0 = pauser (Signer+Writable)", acct0_ok),
        ("Account 1 = OFT Store (Writable)", acct1_ok),
        ("Data length = 9 bytes", data_len_ok),
        ("Discriminator = set_pause", disc_ok),
        ("Argument = 0x01 (true/pause)", arg_ok),
        ("Instruction data base58", b58_ok),
    ]
    for label, ok in summary:
        print(f"  {label:45s} {'PASS' if ok else 'FAIL'}")

    print(f"\n  {'ALL CHECKS PASSED' if all_ok else 'SOME CHECKS FAILED'}")
    print(f"{'='*70}")

    return all_ok


# ──────────────────────────────────────────────
# Entry point
# ──────────────────────────────────────────────

if __name__ == "__main__":
    ok = verify_transaction()
    if not ok:
        sys.exit(1)
