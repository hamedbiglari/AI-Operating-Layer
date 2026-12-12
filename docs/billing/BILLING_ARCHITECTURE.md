# Billing / Entitlement / AI-Wallet — Architecture

**Status update (2026-12-06):** The ChatGPT branch now includes an
organization-scoped wallet ledger and manual top-up, withdrawal, and monthly
renewal request flows. These changes have not been run against PostgreSQL or
a browser in this turn. Migrations 0086 and 0087, a running Celery worker and
beat process, and configured SMTP are prerequisites for scheduled renewal
notices and email delivery. No live card/bank gateway or automatic card
renewal is configured; account staff must verify external payment and record
its reference. Sections 1–6 below describe the broader planned
subscription/entitlement architecture and are not evidence that every
component in that design is implemented.

This document assumes the reader has `docs/DECISIONS.md`,
`docs/MASTER_SPEC.md` and `cloud-core/app/models/page_view.py` open — it
follows their conventions rather than restating them.

## 1. Where this sits in the existing architecture

The owner's prompt asks for a layered pipeline:

```
Provider Adapters -> Domain Services -> Application Services ->
Dashboard Query Layer -> API / BFF -> Web Dashboard
```

This project already has half of that pipeline for analytics
(`app/services/telemetry_service.py`, `app/services/access_policy_service.py`
consumed by `app/api/v1/telemetry.py`). Billing adds three new domain
services and one new cross-cutting service, following the exact same
shape — a service module per aggregate, an API router that calls the
service and never touches the ORM directly, no vendor SDK object crossing
the service boundary:

```
app/services/
    plan_service.py            # catalog read, plan/version resolution
    subscription_service.py    # subscription lifecycle, trial claim
    wallet_service.py          # reserve / settle / release, ledger writes
    entitlement_service.py     # THE gate — see §3

app/services/integrations/
    payment/
        port.py                # PaymentProvider interface
        stripe_adapter.py       # (or whichever provider is chosen)
```

`PaymentProvider` is a port in the same sense `AnalyticsProvider` would
be for GA4 — the domain services never see a Stripe (or any vendor)
response object; the adapter normalizes it into the project's own
`PaymentEvent`/`Invoice` shapes first. This is not a new pattern for the
project — it's the same normalization discipline ADR-075/ADR-081 already
apply to search data (`normalize_query`) applied to money instead.

## 2. Three separate aggregates, not one "billing record"

See ADR-082. `Subscription`, `Wallet` and `Entitlement` are modelled and
queried independently:

| Aggregate | Answers | Persisted? |
|---|---|---|
| `Subscription` | What plan, what status, until when? | Yes — current-state row |
| `Wallet` + `LedgerEntry` | How much AI budget is available? | Yes — cache + append-only ledger |
| `Entitlement` | Can this org do *this* right now? | **No** — resolved per-request |

`Entitlement` is deliberately not a table of booleans. A resolved
entitlement is `EntitlementService.check(org, capability)` reading:

1. the org's current `Subscription.status` + `Plan.tier`,
2. any `TrialClaim` with `status = ACTIVE` and `end_at > now()`,
3. the `ENTITLEMENT_MATRIX.md` capability table (versioned, admin-edited
   data — never an `if plan == "pro"` scattered across call sites).

## 3. Entitlement enforcement — server-side only, one call site pattern

Every Pro-gated mutation endpoint follows the same shape (owner's prompt
§60, §116):

```
authenticate
  -> authorize (tenant, role)
  -> EntitlementService.require(org, CAPABILITY)   # raises 402/403-style
     domain error if denied — never a bare 500, never a silent no-op
  -> resolve quota
  -> resolve/reserve AI budget if the operation spends one
  -> validate request body
  -> execute
  -> audit
```

`EntitlementService.require(...)` is the ONLY thing that may deny a
mutation for plan reasons. Frontend-disabled buttons are a UX courtesy,
not the control — the same "frontend hiding is not authorization"
principle `access_policy_service.py`'s docstring already states for AI
access policy, applied here to commercial plan gates.

## 4. Wallet: reserve -> settle -> release (ADR-086)

Before any AI-provider call that spends wallet budget:

```
1. estimate_cost(operation)                     -> estimated_cents
2. wallet_service.reserve(wallet_id, estimated_cents, event_key)
   -- atomic: UPDATE ... WHERE available_cents >= :amount
   -- (a conditional UPDATE, not read-then-write, closes the race
   --  the owner's prompt names at §83/§235)
   -- writes a LedgerEntry(type=RESERVATION, amount=-estimated_cents)
3. run the AI job
4. wallet_service.settle(reservation_id, actual_cents)
   -- writes LedgerEntry(type=AI_USAGE_CHARGE, amount=-actual_cents)
   -- writes LedgerEntry(type=RELEASE, amount=+(estimated - actual))
      when actual < estimated
5. if the job fails before any provider usage: release the full
   reservation (LedgerEntry(type=RELEASE, amount=+estimated_cents))
```

If step 1's estimate exceeds `wallet.available_cents`, the provider is
never called (owner's prompt §82: "If insufficient budget: do not call
provider"). The user sees "Insufficient AI budget", not a failed
provider call.

## 5. What is genuinely out of scope for a design document

This document does not — and a design document should not — settle:

* which payment provider (Stripe vs. a regional processor the owner may
  need for Iran-market payment rails is a real, non-trivial decision that
  needs the owner's input, not an assumption);
* actual tax/VAT logic (owner's prompt §113 explicitly requires
  jurisdiction-specific legal review before this is implemented, not
  invented here);
* the actual entitlement matrix values (drafted in
  `ENTITLEMENT_MATRIX.md` as a starting proposal, but "what Basic
  includes" is a business decision, not an engineering one).

## 6. Files this follow-up produced

```
docs/billing/BILLING_ARCHITECTURE.md      (this file)
docs/billing/BILLING_DATA_MODEL.md        schema-level column tables
docs/billing/ENTITLEMENT_MATRIX.md        capability x plan proposal
docs/billing/BILLING_API.md               endpoint contracts
docs/DECISIONS.md                          ADR-082 .. ADR-086 appended
cloud-core/app/models/_draft_billing_not_wired/billing.py
    draft SQLAlchemy models: Plan, Subscription, TrialClaim, Wallet,
    LedgerEntry (syntax-checked, not migrated, not wired)
```


## 7. Implemented organization wallet finance flow

The current finance request path is deliberately manual and auditable:

- A top-up request remains pending and adds no credit until an owner/admin
  verifies the external payment and enters its reference.
- A withdrawal request reserves available wallet credit. Completing it
  records both the reservation release and the withdrawal; rejecting or
  cancelling it releases the hold.
- A monthly renewal plan creates a finance request and durable in-app notice
  during the configured reminder window. Celery beat checks plans hourly;
  wallet notification emails are retried after six hours when delivery fails.
- Every posted movement remains in the append-only wallet ledger. The ledger
  API returns a computed balance after each row, and the dashboard supports
  type filters and pages. Offline exports are limited to 200 rows per page
  and can be reviewed without changing the ledger.
- Wallets and balances are organization-scoped and shared by members of that
  organization. Requests, notices and renewal reminders are attributed to a
  user. This is not a separate balance for each member.
- Manual bank-transfer instructions come from
  `WALLET_MANUAL_PAYMENT_INSTRUCTIONS`. Actual card/bank automation is not
  present and must not be presented as active.

Before enabling scheduled mail, apply migrations 0086/0087, run both Celery
worker and beat, configure `SMTP_HOST` and the sender settings, and verify
the end-to-end path in the deployment environment. Tests were deferred in
this turn as requested.
