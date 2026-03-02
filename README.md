# USDS OFT Bridge Pause — Transaction Verification

Independent verification of a `set_pause(true)` transaction on the [USDS LayerZero OFT bridge](https://solscan.io/account/BEvTHkTyXooyaJzP8egDUC7WQK8cyRrq5WvERZNWhuah) on Solana, to be executed via a [Squads multisig](https://app.squads.so/squads/5hARLsT1VA2AmuGL2AXUeSyyFG6o2Fcpb9S6aKXNsbeK/developer/tx-builder/g9hVSHWyjSHqsfbr34gj3rnOERfxKaX1iA19LzBrmEsB).

## What this repo verifies

1. **OFT Store roles** — Queries the OFT Store PDA on Solana mainnet and deserializes the admin, pauser, unpauser, and pause status from raw account bytes.
2. **Admin is a PDA** — Proves the admin/unpauser address has no private key (off the ed25519 curve), meaning it can only act via CPI from its owning program.
3. **Ethereum governance chain** — Calls `L1GovernanceRelay.wards(PauseProxy)` and `GovernanceOAppSender.owner()` on Ethereum mainnet to confirm the admin is controlled exclusively by Sky Governance.
4. **Transaction decode** — Deserializes the raw base58 v0 versioned transaction byte-by-byte, verifying the program, accounts, Anchor discriminator (`set_pause`), and argument (`true`).
5. **Cross-chain cross-check** — Confirms the transaction's signer matches the on-chain pauser stored in the OFT Store.

## Quick start

```bash
pip install base58
python3 verify_oft_store.py   # Solana roles, PDA check, Ethereum governance
python3 verify_tx.py          # Transaction decode and verification
```

No API keys needed — both scripts use public RPCs.

## Files

| File | Description |
|---|---|
| [`verify_oft_store.py`](verify_oft_store.py) | Queries Solana + Ethereum on-chain state to verify OFT Store roles, PDA status, and governance chain |
| [`verify_tx.py`](verify_tx.py) | Decodes the serialized transaction and verifies every field (format, program, accounts, discriminator, argument) |
| [`verification_report.md`](verification_report.md) | Full written report with findings, governance chain explanation, and address summary |

## Key addresses

| Entity | Address |
|---|---|
| OFT Store PDA | `BEvTHkTyXooyaJzP8egDUC7WQK8cyRrq5WvERZNWhuah` |
| OFT Program | `SKYTAiJRkgexqQqFoqhXdCANyfziwrVrzjhBaCzdbKW` |
| Admin / Unpauser (CPI Authority PDA) | `AYPtjx4Hc8us1ikULUedkmZ3wtiD6tmL7gK3qe4V3oHt` |
| Pauser Multisig (Squads, 2/4) | `5hARLsT1VA2AmuGL2AXUeSyyFG6o2Fcpb9S6aKXNsbeK` |
| PauseProxy (Ethereum) | `0xBE8E3e3618f7474F8cB1d074A26afFef007E98FB` |
| L1GovernanceRelay (Ethereum) | `0x2beBFe397D497b66cB14461cB6ee467b4C3B7D61` |
| GovernanceOAppSender (Ethereum) | `0x27FC1DD771817b53bE48Dc28789533BEa53C9CCA` |
