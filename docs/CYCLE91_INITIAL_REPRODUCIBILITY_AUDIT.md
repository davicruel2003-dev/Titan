# Cycle 91 — Independent Reproducibility Audit (Initial Finding)

**Repository:** `davicruel2003-dev/Titan`  
**Base reviewed:** PR #63 head `6ea29ab89dc0c6385c38ec73cf65f8b0b2a2378d`  
**Working branch:** `dev/cycle91-100-independent-evidence-certification-2026-12-26`  
**Status:** IN PROGRESS — first code correction committed; full certification pending  
**Decision:** `AGUARDAR`

## Scope actually inspected

Read-only inspection of:
- `docs/CYCLE90_DATA_INTEGRITY_AND_ARCHITECTURE_CERTIFICATION.md`
- `backend/app/settlement_verification.py`
- `backend/app/architecture_registry.py`
- `backend/app/stratified_calibration.py`
- `backend/app/engine_pipeline.py`
- `backend/tests/test_cycle81_90_data_integrity_architecture.py`

The raw historical dataset referenced by the report as `/workspace/gb70-audit/union_obs.json` is not present in the inspected GitHub repository search results. This does **not** prove the file is unavailable in every external workspace; it means this audit has not independently re-read or reproduced its 51 records. Therefore all dataset-derived Cycle 90 metrics remain *previously reported, not independently reproduced in this pass*.

## Finding C91-01 — Receipt authenticity is not established by SHA-256

In `BrokerReceiptImporter.import_receipt()`, the caller supplies a free-form `source_origin`. The importer checks that it is a non-empty string, parses the JSON, validates fields and timestamps, and optionally compares a caller-supplied `expected_sha256`. If those checks pass, it stores the record and returns:

- `accepted = True`
- `status = ACCEPTED`
- `provenance_state = BROKER_VERIFIED`

The current implementation does not cryptographically authenticate the source or prove that the payload was issued by XGlobal. The expected hash is optional and, when supplied by the same caller who supplied the payload, proves byte integrity relative to that caller-provided hash—not issuer authenticity. A string such as `manual_official_export` is descriptive metadata, not proof.

The Cycle 83 unit test constructs its own JSON receipt payload and supplies its own SHA-256, then expects `BROKER_VERIFIED`. That is useful for testing schema and reconciliation logic, but it is not evidence of a real broker-issued receipt.

**Risk:** a structurally valid, self-authored JSON payload can be elevated to `BROKER_VERIFIED` without an independently trusted issuer attestation. This overstates the provenance guarantee and could contaminate future settlement statistics if imported data were treated as official.

## Required remediation before any receipt can be called broker-verified

1. Make the default importer fail closed for source authenticity.
2. Require an independently configured verifier/attestation mechanism before accepting a receipt as `BROKER_VERIFIED`.
3. Keep schema validity, byte integrity, source authenticity, and reconciliation as separate statuses.
4. Treat missing verifier, untrusted source, and caller-only hash as `UNVERIFIABLE`, never as broker verification.
5. Keep test fixtures explicitly labelled as synthetic test fixtures; they must not be used as market-performance or broker-evidence data.
6. Add regression tests proving that a self-authored payload and a caller-supplied hash cannot establish broker authenticity.
7. Do not invent XGlobal signatures, keys, endpoints, or authentication semantics. Until an official verification mechanism exists, the production adapter remains disabled and the real verified-receipt rate remains 0%.

## Current limitations

- No independent raw-dataset reproduction has been performed in this pass.
- No XGlobal private API or official receipt format has been established.
- No new tests have been executed in this pass.
- No production data, credentials, variables, connections, or runtime services were accessed or changed.

## Safety

`REAL_ORDERS=0`, `LIVE_EXECUTION=DISABLED`, `LIVE_COLLECTION_ENABLED=False`, `LIVE_BROKER_CONNECTION_ENABLED=False`, and `HOLDOUT=FROZEN_AND_UNTOUCHED` remain required. No merge, deployment, restart, live collection, or broker operation was performed.

## Remediation committed (not yet CI-validated)

The importer now accepts an optional independently configured `attestation_verifier(raw_bytes, source_origin)` callback. If no verifier is configured, or the callback does not return the literal boolean `True` (including callback exceptions), import fails closed with `UNVERIFIABLE_SOURCE` / `UNVERIFIABLE`. A caller-supplied SHA-256 remains an integrity check only and cannot substitute for issuer authentication.

The existing Cycle 83 and Cycle 88 unit fixtures now use a clearly named test-only attestation callback and `synthetic_test_fixture` origin. A new Cycle 91 regression test verifies that the default importer rejects a self-authored payload even when the caller supplies a matching SHA-256. This test attestation is solely a test double and is not a real broker signature or evidence.

Files changed so far:
- `backend/app/settlement_verification.py`
- `backend/tests/test_cycle81_90_data_integrity_architecture.py`
- `docs/CYCLE91_INITIAL_REPRODUCIBILITY_AUDIT.md`

**CI has not yet been run for these commits.** The historical real-data result remains 0/51 officially verified.

## Next actions

Run the full CI suite, inspect any failures, then continue the independent raw-data and XGlobal source audits. Do not change the historical 0/51 official-verification result based on unit fixtures.
