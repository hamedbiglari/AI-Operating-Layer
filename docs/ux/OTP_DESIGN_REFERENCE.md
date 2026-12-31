# OTP Design Reference — Preservation Record (master prompt section 26)

**Recorded:** 2026-12-25
**Purpose:** preserve the location and integrity fingerprint of the existing OTP
login design so later work cannot lose or silently alter the reference.

## Located design reference

| Item | Value |
| --- | --- |
| File | `website/dashboard/index.html` (single-file dashboard mock-up) |
| Size at recording | 1,680,719 bytes |
| SHA-256 at recording | `625804B7A32D28CC9F9FCF5250885BB209FC6C07BCD248659D7338EFEDA63F48` |
| Screen anchor | `#screen-login-code` (six `.otp-box` inputs, `#otp-verify-btn`, `#otp-resend-btn`, `#otp-message`) |
| Behaviour hooks | `window.AIOL_OTP_V8`, `window.AIOL_OTP_EXPIRED`, `window.AIOL_START_CODE_RESEND_TIMER` |
| Preview code | `123456` (preview only; no API route exists) |

## Status (FACT)

The OTP login is a UI mock-up only. No OTP/verification-code API route exists in
`cloud-core` (see `docs/project-closure/PROJECT_CLOSURE_INITIAL_AUDIT.md` and
`docs/project-closure/FULL_PROJECT_REQUIREMENT_MATRIX.md`, row R-17).

## Integrity check

The fingerprint is a point-in-time record of the reference file, not a lock on
future edits. To detect drift, recompute and compare:

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath website/dashboard/index.html
```

A different hash means the design file was edited after this record; inspect the
diff before treating the design as unchanged.