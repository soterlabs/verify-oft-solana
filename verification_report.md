# USDS OFT Pause Transaction — Verification Report

**Date:** 2026-03-02

---

## 1. OFT Store Roles (On-Chain Verification)

> Reproduced by **step 2 in [`verify_oft_store.py`](verify_oft_store.py)** — fetches the account via Solana RPC and deserializes all fields.

The OFT Store PDA (`BEvTHkTyXooyaJzP8egDUC7WQK8cyRrq5WvERZNWhuah`) was queried directly via Solana mainnet RPC (`getAccountInfo`) and deserialized using the [OFTStore struct definition](https://github.com/sky-ecosystem/sky-oapp-oft/blob/main/programs/oft/src/state/oft.rs).

### Method

1. Fetched raw account bytes (223 bytes) from `https://api.mainnet-beta.solana.com`
2. Deserialized using the Anchor/Borsh layout of the `OFTStore` struct (source: [sky-ecosystem/sky-oapp-oft](https://github.com/sky-ecosystem/sky-oapp-oft) and [LayerZero-Labs/devtools](https://github.com/LayerZero-Labs/devtools/tree/main/examples/oft-solana))

### Full Account Decode

| Offset | Field | Value |
|---|---|---|
| 0:8 | Anchor discriminator | `c3d76886b9c3f072` |
| 8 | `oft_type` | `Native` (0) |
| 9:17 | `ld2sd_rate` | `1` |
| 17:49 | `token_mint` | `USDSwr9ApdHk5bvJKMjzff41FfuX8bSxdKcR81vTwcA` |
| 49:81 | `token_escrow` | `8GVwe5nYwqkC9udmj1LsGMD5pYDq2ZtKH9YNrzWzV3Z2` |
| 81:113 | `endpoint_program` | `76y77prsiCMvXMjuoZ5VRrhG5qYBrUMYTE5WgHqgjEn6` |
| 113 | `bump` | `255` |
| 114:122 | `tvl_ld` | `0` |
| **122:154** | **`admin`** | **`AYPtjx4Hc8us1ikULUedkmZ3wtiD6tmL7gK3qe4V3oHt`** |
| 154:156 | `default_fee_bps` | `0` |
| **156** | **`paused`** | **`false` (0x00)** |
| **157:190** | **`pauser`** | **`Some(5hARLsT1VA2AmuGL2AXUeSyyFG6o2Fcpb9S6aKXNsbeK)`** |
| **190:223** | **`unpauser`** | **`Some(AYPtjx4Hc8us1ikULUedkmZ3wtiD6tmL7gK3qe4V3oHt)`** |

### Roles Summary

| Role | Address | Confirmed |
|---|---|---|
| **Admin** | `AYPtjx4Hc8us1ikULUedkmZ3wtiD6tmL7gK3qe4V3oHt` | Yes (offset 122) |
| **Pauser** | `5hARLsT1VA2AmuGL2AXUeSyyFG6o2Fcpb9S6aKXNsbeK` (Squads multisig) | Yes (offset 158) |
| **Unpauser** | `AYPtjx4Hc8us1ikULUedkmZ3wtiD6tmL7gK3qe4V3oHt` (same as admin) | Yes (offset 191) |

### Bridge Status

**`paused: false`** — the bridge is currently live (not yet frozen). The `set_pause(true)` transaction is valid to execute.

---

## 2. Admin/Unpauser is Controlled by Sky Governance

> Reproduced by **step 3 in [`verify_oft_store.py`](verify_oft_store.py)** (PDA curve check) and **step 4 in [`verify_oft_store.py`](verify_oft_store.py)** (Ethereum governance calls).

The address `AYPtjx4Hc8us1ikULUedkmZ3wtiD6tmL7gK3qe4V3oHt` is a **CPI Authority PDA** — it has **no private key** (verified off the ed25519 curve). It can only "sign" transactions when the Governance OApp program on Solana invokes it via `invoke_signed()`.

### Full Governance Chain

```
Sky Governance (MKR/SKY holders)
  -> Executive Vote Spell
    -> PauseProxy (0xBE8E3e3618f7474F8cB1d074A26afFef007E98FB)
      -> L1GovernanceRelay (0x2beBFe397D497b66cB14461cB6ee467b4C3B7D61)
        -> GovernanceOAppSender (0x27FC1DD771817b53bE48Dc28789533BEa53C9CCA)
          -> [LayerZero cross-chain message]
            -> Governance OApp on Solana (SKYGRikJcGSa3jC5HDyzDrVsmkCk3e5SqAurycny8PW)
              -> CPI Authority PDA (AYPtjx4Hc8us1ikULUedkmZ3wtiD6tmL7gK3qe4V3oHt)
                -> OFT Store
```

### Key Security Properties

- The PDA is derived from seeds: `"CpiAuthority"` + governance PDA + Ethereum endpoint ID (30001) + L1GovernanceRelay address
- No human holds a private key for this address — it's cryptographically impossible (see step 3 in `verify_oft_store.py`)
- Only a valid LayerZero message from the authorized Ethereum peer can trigger it
- The GovernanceOAppSender's owner is the PauseProxy (see step 4b in `verify_oft_store.py`)
- The L1GovernanceRelay uses a `wards` auth system — only PauseProxy is authorized (see step 4a in `verify_oft_store.py`)
- Multiple security audits: **ChainSecurity** and **Cantina** (Oct 2025)

### How to Verify Yourself (Ethereum Side)

These checks are automated in step 4 of `verify_oft_store.py`. You can also verify manually:

1. On [L1GovernanceRelay (Etherscan)](https://etherscan.io/address/0x2beBFe397D497b66cB14461cB6ee467b4C3B7D61), call `wards(0xBE8E3e3618f7474F8cB1d074A26afFef007E98FB)` — should return `1`
2. On [GovernanceOAppSender (Etherscan)](https://etherscan.io/address/0x27FC1DD771817b53bE48Dc28789533BEa53C9CCA), call `owner()` — should return `0xBE8E3e3618f7474F8cB1d074A26afFef007E98FB` (PauseProxy)

### References

- Sky Atlas: https://sky-atlas.io/#A.2.11.1.2.2.3.3.2
- Source code: https://github.com/sky-ecosystem/sky-oapp-oft (`programs/governance/`)
- Solana Bridge Migration Executive Vote: https://raw.githubusercontent.com/sky-ecosystem/executive-votes/main/2025/oos-executive-vote-2025-11-17-solana-bridge-migration.md

---

## 3. Transaction Verification — ALL CHECKS PASS

> Reproduced by **steps 1-2 in [`verify_tx.py`](verify_tx.py)** — decodes the raw transaction and verifies every field.

The base58-serialized versioned transaction was decoded byte-by-byte.

### Serialized Transaction

```
dPgTmyDuAgYZ871N9hKchU8PZQQAtmyYSLpPBrn3HZd2nP4JGzzLmzEds7G6c55vvPvgCzDsRqGYuHMVG2CexTBykgdfkSFyK7iTS3rZzCUHJb9NqnBRXbhqioo1XhbEJcjiFQuriFSyHC351Gq7c5vqTTZuThTN6bQaPiuHtJ5KGFJC86YomL3JHFV9UEeWMB8khdZ7GhgucqE6GyXCuKuhY2UByd2oVvXomUdX4TVFBUuaLjzNkj6sMV4YqiDwyvAdzdme71J4eUE8pqQB1rryFJwy9p7Krj9
```

### Verification Results

| Check | Expected | Actual | Result |
|---|---|---|---|
| Tx type | v0 versioned, 1 instruction | v0 versioned, 1 instruction | **PASS** |
| Program | `SKYTAiJRkgexqQqFoqhXdCANyfziwrVrzjhBaCzdbKW` (OFT Program) | `SKYTAiJRkgexqQqFoqhXdCANyfziwrVrzjhBaCzdbKW` | **PASS** |
| Anchor discriminator | `3f209a0238674f2d` (`set_pause`) | `3f209a0238674f2d` | **PASS** |
| Argument | `0x01` (true = pause) | `0x01` | **PASS** |
| Account 0 | `5hARLsT1VA2AmuGL2AXUeSyyFG6o2Fcpb9S6aKXNsbeK` (pauser, Signer+Writable) | Matches (Signer+Writable) | **PASS** |
| Account 1 | `BEvTHkTyXooyaJzP8egDUC7WQK8cyRrq5WvERZNWhuah` (OFT Store, Writable) | Matches (Writable) | **PASS** |
| Data base58 | `oc55b1rv7Bb6` | `oc55b1rv7Bb6` | **PASS** |

### Discriminator Proof

> Reproduced by **step 1 in [`verify_oft_store.py`](verify_oft_store.py)** and **step 2 (Discriminator) in [`verify_tx.py`](verify_tx.py)**.

The Anchor discriminator is the first 8 bytes of `SHA256("global:<function_name>")`:

```bash
echo -n "global:set_pause" | sha256sum
# Output: 3f209a0238674f2daf19fdfbcf91851329b6e77699b06ed247eee148f4e1f806
# First 8 bytes (16 hex chars) = 3f209a0238674f2d
```

This cryptographically proves the instruction being called is `set_pause`.

### Argument Encoding

Anchor uses Borsh serialization. A `bool` is encoded as a single byte:
- `0x00` = `false` (unpause)
- `0x01` = `true` (pause)

The argument `0x01` means **`set_pause(true)`** — freeze the bridge.

### Cross-Check with On-Chain State

> Reproduced by **step 3 in [`verify_tx.py`](verify_tx.py)** — confirms the TX signer matches the on-chain pauser.

The transaction's signer (`5hARLsT1VA2AmuGL2AXUeSyyFG6o2Fcpb9S6aKXNsbeK`) was cross-checked against the `pauser` field stored in the OFT Store account on-chain. They match.

---

## 4. Bridge Status

> Reproduced by **step 2 (Bridge Status) in [`verify_oft_store.py`](verify_oft_store.py)**.

As of the on-chain query, **`paused: false`** (byte at offset 156 = `0x00`). The bridge is live.

Re-check at any time before signing:

```bash
pip install base58
python3 verify_oft_store.py   # roles, pause status, PDA check, Ethereum governance
python3 verify_tx.py          # transaction decode and verification
```

---

## 5. Key Addresses Summary

| Entity | Address / Link |
|---|---|
| OFT Store PDA | `BEvTHkTyXooyaJzP8egDUC7WQK8cyRrq5WvERZNWhuah` |
| OFT Program | `SKYTAiJRkgexqQqFoqhXdCANyfziwrVrzjhBaCzdbKW` |
| Admin / Unpauser (CPI Authority PDA) | `AYPtjx4Hc8us1ikULUedkmZ3wtiD6tmL7gK3qe4V3oHt` |
| Pauser Multisig (Squads, 2/4) | `5hARLsT1VA2AmuGL2AXUeSyyFG6o2Fcpb9S6aKXNsbeK` |
| Governance OApp (Solana) | `SKYGRikJcGSa3jC5HDyzDrVsmkCk3e5SqAurycny8PW` |
| PauseProxy (Ethereum) | `0xBE8E3e3618f7474F8cB1d074A26afFef007E98FB` |
| L1GovernanceRelay (Ethereum) | `0x2beBFe397D497b66cB14461cB6ee467b4C3B7D61` |
| GovernanceOAppSender (Ethereum) | `0x27FC1DD771817b53bE48Dc28789533BEa53C9CCA` |

## 6. Useful Tools

- Sky OFT Tooling (generates pause tx): https://sky-oft-tooling.vercel.app/
- Solana Explorer TX Inspector (decode raw tx): https://explorer.solana.com/tx/inspector
- Squads Multisig: https://app.squads.so/squads/5hARLsT1VA2AmuGL2AXUeSyyFG6o2Fcpb9S6aKXNsbeK/developer/tx-builder/g9hVSHWyjSHqsfbr34gj3rnOERfxKaX1iA19LzBrmEsB

---

## Conclusion

- The roles in the OFT Store match expectations — admin, pauser, unpauser all confirmed on-chain (see step 2 in `verify_oft_store.py`)
- The admin/unpauser address is a PDA with no private key — only controllable via Sky Governance on Ethereum through the verified LayerZero relay chain (see steps 3-4 in `verify_oft_store.py`)
- The transaction is a correctly formed `set_pause(true)` call that will freeze the bridge when signed by the 2/4 Squads multisig (see steps 1-2 in `verify_tx.py`)
- The transaction's signer matches the on-chain pauser (see step 3 in `verify_tx.py`)
- **The transaction is safe to sign**, pending confirmation that the bridge isn't already paused
