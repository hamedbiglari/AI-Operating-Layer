# Dashboard audit — 2026-12-08

## Scope and evidence

This pass reviewed the canonical interface in `visual-harness/index.html`, the separately maintained site dashboard snapshot in `website/dashboard/index.html`, and the Cloud Core routes, wallet service/model, and migration contracts used by the dashboard. The files are distinct implementations and are not safely synchronized by the existing build path.

The canonical harness has 47 screen sections and 32 navigation targets. Every navigation target maps to a screen, and the static HTML has no duplicate IDs. The website snapshot has 52 screen sections. These are source-structure checks, not proof that every control works in a browser.

## Changes committed

- Replaced the canonical harness's fixture-only Inbox with the bilingual live support workspace and kept it separate from the command workspace. Ticket history remains ordered by last-message timestamp; reopening, continuing, closing after a reply, attachments, channel links, and the platform-admin vacation assistant use the existing support API.
- Kept ticket/message deletion and AI-chat conversation deletion on platform-admin-only paths. Ordinary users have no delete route. User ticket closure is enabled only after a support reply, and closed tickets have a read-only composer.
- Replaced the canonical billing directory's old organization-wallet display with separate per-user wallets and frozen legacy balances in both dashboard files.
- Added explicit legacy allocation controls: an administrator searches active users, the UI restricts recipients to the source organization, requests an exact currency amount and reason, asks for confirmation, and posts an idempotency key. The server verifies ownership, active status, currency, available balance, and records paired ledger entries, notification, and audit data. No legacy balance moves automatically.
- Added independent pagination for user wallets and legacy wallets; corrected personal-wallet versus organization-request wording in the site dashboard; retained Persian/English labels and Persian-digit amount entry.
- Fixed the duplicate `ws-page` HTML ID in the website snapshot, which caused the page-section editor to read the command-workspace selector, and changed its references to a unique ID.
- Added the Support inbox to each screen picker, removed the duplicate AI Center picker option, and verified that both pickers now contain each screen exactly once.
- Corrected the earlier audit and project handoff that incorrectly described the wallet as organization-shared. Migration 0096 and the per-user wallet service already exist; legacy rows without an owner remain frozen until an explicit allocation.
- Updated `visual-harness/README.md` and the debt register to explain the two dashboard snapshots and the verified source-level wallet model.

## Static validation performed

- Earlier billing-snapshot pass: parsed those dashboard modules with a JavaScript parser. The later dashboard-menu and email changes were not syntax-checked or runtime-tested in this session.
- Checked source structure: 47 canonical screens and 32 navigation targets in the canonical harness; 52 screens and 31 navigation targets in the website snapshot; no unresolved targets or duplicate static IDs; both screen pickers include every screen exactly once; and each dashboard has one live Inbox host.
- Matched the allocation UI request fields and paths to the active-user directory and platform-admin allocation API in `admin.py`; checked the user-owned wallet lookup and migration 0096 contracts.
- Confirmed the source does not add an ordinary-user ticket/message deletion route or relax existing platform-admin deletion guards.

No project tests, CI jobs, migrations, database changes, or browser interactions were run. Runtime status remains unverified.

## Dashboard work still open

- Verify migration 0096 and user-wallet isolation against a disposable database, then check personal balance visibility, legacy allocations, concurrent retries, and permission failures in the browser/API suite.
- Platform admins can explicitly allocate frozen legacy credit and the site dashboard now wires cross-organization finance-request filters plus complete/reject review through the locked ledger service. A reviewer must supply an external reference verified outside the dashboard; no bank/payment-provider transfer is initiated. Platform-wide credit/refund/adjustment and plan-grant actions remain unavailable.
- Password reset remains incomplete or unverified. The website dashboard now has source-level wiring for transactional account warnings and one-off support email through the durable outbox; SMTP delivery and worker behavior remain unverified.
- Several screens are representative fixtures or still lack end-to-end API wiring. A valid navigation target alone does not mean its controls work.
- Email delivery, scheduled work, provider credentials/webhooks, migrations, and deployment configuration still need environment-level verification.

Keep the status code-complete only where source contracts exist. Do not mark the dashboard operational until the deferred browser/API/database checks pass.

## Website dashboard menu/access follow-up — 2026-12-08

The isolated branch codex/dashboard-completion-20261208 reorganizes the website dashboard menu into 34 unique targets, adds the missing Sources, Add source, Processing, and Knowledge gaps links, adds bilingual labels and keyboard-operable disclosure behavior, and gates platform-admin screens using the caller's server-derived grant. The static platform-overview values were replaced with data from /admin/overview; no provider spend is displayed because the endpoint does not provide that verified total. Finance request type filtering, independent legacy-wallet pagination, stale-offset clamping, and organization-scoped active recipient search are also wired.

This follow-up was source review only. No tests, CI, browser session, migration, or database operation was run. See DASHBOARD_MENU_AUDIT_2026-12-08.md for the full menu map, API wiring inventory, remaining checks, and standards references. Do not treat source-level API wiring as runtime acceptance.

## Website dashboard email follow-up — 2026-12-08

- Added a disabled-by-default bilingual account-deletion warning campaign. A platform admin must configure and enable it, then manually queue it for an active account. It is not scheduled and does not change account lifecycle state.
- Added a platform-admin-only, idempotent one-off plain-text admin email route with active-account checks, bounded inputs, HTML escaping, and audit metadata that omits message content. Both warning and one-off admin messages use the existing outbox; queueing does not prove delivery.
- Added migration 0097 to widen the existing campaign-key constraint. It is committed but not applied. The static demo email controls remain previews, and user plan grants remain unavailable.
- No tests, CI, browser session, migration, SMTP send, or inbox-receipt check was run. Runtime status remains unverified.


## Inbound email-to-ticket source review — 2026-12-08

- The existing `POST /support/inbound/email` maps replies addressed to `support+<ticket UUID>@<SUPPORT_EMAIL domain>` back to a ticket. It requires the shared webhook secret, verifies the sender against the ticket owner, deduplicates by message ID, and writes the reply and audit record.
- Ticket email replies are dispatched through the durable outbox. The one-off account email added in this pass is not linked to a ticket; tracked replies should use the existing Inbox ticket workflow.
- No inbound-mail provider or SMTP worker was configured or exercised. Production delivery and incoming receipt are unverified, and no tests, CI, browser session, migration, or message send occurred.
