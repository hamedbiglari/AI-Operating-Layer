# Native Sign Up Continuation — 2026-12-29

## Status

**Implemented, client-tested, backend-runtime verification blocked.** This is an incremental continuation record, not release acceptance.

## Change

- `cloud-core/app/api/v1/auth.py` adds `POST /api/v1/auth/native/signup/session/verify`. It reuses the established eight-digit signup verifier, checks current terms consent before consuming the single-use code, records terms acceptance, then opens the existing native refresh-session flow.
- `apps/shared/app/src/ui/signin.js` adds a Sign Up path with organization name, owner name, email and eight-digit verification. Existing password and six-digit OTP sign-in remain available.
- `apps/shared/app/src/core/session.js` sends signup requests to the existing signup endpoint and keeps the returned refresh secret in the same platform secure vault used by sign-in.
- `apps/shared/app/src/core/i18n.js` adds English and Persian labels. `npm run export` regenerated Windows, macOS, Android and iOS client projections from this one shared source.
- `cloud-core/tests/test_client_suite.py` covers consent rejection before code consumption, native session creation, terms audit state and replay rejection.
- `apps/shared/test/session-device.test.js` checks the eight-digit request and verification contract, session establishment, vault storage and absence of verification-code persistence.

## Evidence

- `apps/shared`: `npm.cmd run export` completed and wrote 12 changed platform files.
- `apps/shared`: `npm.cmd test` passed **48/48**, zero failures and zero skips. This includes the new native signup client test and export drift checks.
- `node --check` passed for the shared `signin.js` and `session.js` modules.
- Python `py_compile` passed for `cloud-core/app/api/v1/auth.py`.
- Backend test execution was not possible: the active Python 3.13 environment has neither `pytest` nor the backend dependency `pydantic_settings`. No packages were installed and no database was accessed.

## Remaining authentication gates

- The backend signup endpoint integration test is present but has not run against disposable PostgreSQL.
- Native visual/browser acceptance, real backend signup and cross-platform account acceptance remain unverified.
- Password recovery/reset endpoints were not found in the current backend API and remain unimplemented.
- The web dashboard and visual harness still have separate authentication UI implementations; shared UI extraction and OTP visual parity remain open.
- No production API origin has been approved in the inspected release configuration. Current native configuration is development-only; no release client package is claimed from this change.

## Safety

No production database, owner registry, owner installation, external email service or provider API was touched. No commits, pushes or merges were made.
