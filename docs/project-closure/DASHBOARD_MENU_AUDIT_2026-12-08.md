# Website Dashboard Menu and Route Review — 2026-12-08

## Scope and status

Reviewed the website dashboard snapshot, its two feature modules, the live API screen registry, platform-admin routes, and wallet finance service. Changes are on branch `codex/dashboard-completion-20261208`.

This was a source review only. No project tests, CI jobs, browser interaction, migration, or database operation was run. API wiring in source is not proof of deployed or runtime behavior.

## Menu inventory

The site dashboard now has 34 unique navigation targets. The former duplicate Analytics entry was removed, and Sources, Add source, Processing, and Knowledge gaps are directly reachable from the menu.

| Group | English label | Persian label | Screen |
|---|---|---|---|
| Dashboard | Dashboard | داشبورد | `screen-dashboard` |
| Dashboard | Analytics & demand | تحلیل و تقاضا | `screen-analytics` |
| Dashboard | Traffic & content | ترافیک و محتوا | `screen-traffic` |
| Dashboard | Interface states | وضعیت‌های رابط | `screen-states` |
| Dashboard | Statistics | آمار | `screen-statistics` |
| Knowledge | Knowledge Objects | دانش‌ها | `screen-knowledge` |
| Knowledge | Sources | منابع | `screen-sources` |
| Knowledge | Add source | افزودن منبع | `screen-add` |
| Knowledge | Processing | پردازش | `screen-processing` |
| Knowledge | Research | پژوهش | `screen-research` |
| Knowledge | Knowledge gaps | شکاف‌های دانشی | `screen-gap` |
| Knowledge | Categories & matrix | دسته‌بندی و ماتریس | `screen-matrix` |
| Knowledge | Coverage audit | ممیزی پوشش | `screen-coverage` |
| Knowledge | Publications & citations | انتشارات و ارجاع‌ها | `screen-publications` |
| AI Center | AI Center | مرکز هوش مصنوعی | `screen-ai-center` |
| AI Center | AI executions | اجراهای هوش مصنوعی | `screen-ai-executions` |
| AI Center | AI visibility | دیده‌شدن در هوش مصنوعی | `screen-visibility` |
| AI Center | AI catalog | فهرست هوش مصنوعی | `screen-ai-catalog` |
| AI Center | AI access | دسترسی هوش مصنوعی | `screen-access` |
| AI Center | Memory Center | مرکز حافظه | `screen-memory` |
| AI Center | Chat settings | تنظیمات چت | `screen-chat-settings` |
| AI Center | Command workspace | فضای گفتگو | `screen-chat` |
| AI Center | Inbox | صندوق ورودی | `screen-inbox` |
| AI Center | Connections & logs | اتصال‌ها و گزارش‌ها | `screen-operations` |
| Website | Website: blog | وب‌سایت: وبلاگ | `screen-site-blog` |
| Website | Website: page sections | وب‌سایت: بخش‌های صفحه | `screen-site-sections` |
| Website | Website: subscribers | وب‌سایت: مشترکان | `screen-site-subscribers` |
| Commerce | Products | محصولات | `screen-products` |
| Commerce | Payment | پرداخت | `screen-payment` |
| Commerce | Transactions | تراکنش‌ها | `screen-transactions` |
| Admin | Overview | نمای کلی | `screen-admin-overview` |
| Admin | Wallet & billing | کیف پول و صورتحساب | `screen-admin-billing` |
| Admin | Users | کاربران | `screen-admin-users` |
| Settings | Settings | تنظیمات | `screen-settings` |

The admin group is hidden until the caller-scoped access endpoint confirms the platform-admin grant. Admin user detail routes such as `screen-admin-user-u1` are also covered by the route guard even though they are not menu destinations.

## Source-level API wiring found

The generic live screen registry maps Dashboard, Knowledge, Sources, Processing, AI Visibility, Products, Knowledge Gaps, Visibility Detail, AI Access, Traffic, Statistics, Research, Installations, Admin Users, and Settings to Cloud Core data. Dedicated code also wires AI executions, knowledge authoring, personal wallet and ledger views, admin billing, website blog/sections/subscribers, chat settings, command workspace, support Inbox, memory, analytics/demand, matrix, coverage and publication flows.

The finance review path reads cross-organization requests with status and request-type filters and sends complete/reject actions to the locked wallet-finance service. Completing a request requires a reviewer-supplied external reference. That reference must be verified outside the dashboard; the service records the result but does not initiate a bank or payment-provider transfer.

Known design/reference screens remain distinct from live data screens. Interface states is an interaction reference. Source/product/user detail examples are explicitly identified as fixtures. The stale sample label on the wallet Transactions screen was removed because its current table is populated from the signed-in user's live wallet ledger.

## Changes made in this pass

- Reorganized the site menu into Dashboard, Knowledge, AI Center, Website, Commerce, Admin, and Settings.
- The hash router now separates screen IDs from query parameters, passes query filters to live list controls, maps processing-state aliases to the queue's supported groups, and highlights source/provenance/product/admin detail routes under their owning menu item.
- Added Persian and English labels and accessible names to menu links and disclosures.
- Marked collapsed submenu links as inert and hidden from assistive technology; disclosure state tracks `aria-expanded`; Escape closes a focused submenu and returns focus to its button.
- Disabled submenu motion when reduced motion is requested.
- Replaced CSS-only admin visibility with a caller-specific API grant. Hash routes, the screen picker, and the all-screens action fail closed for admin destinations. Server-side route authorization remains authoritative.
- Added caller-scoped `GET /admin/access` with `Cache-Control: no-store`, and `private, no-store` on platform overview metrics.
- Replaced the Platform Overview's hardcoded organizations, users, failures, and invented spend with live `GET /admin/overview` values. Spend is omitted because the endpoint does not return a verified total.
- Added independent pagination for legacy balances, clamped stale legacy offsets, a finance request-type filter, and organization/active-status filtering for legacy-allocation recipients.
- Corrected stale project notes that said cross-organization finance request review was absent.

## Expanded menu and action audit — source review

A static source scan found 34 unique sidebar destinations and 319 button elements in the self-contained dashboard. The matrix below records the actual API-backed portions and identifies reference/preview surfaces; it does not claim runtime acceptance.

| Menu destination | Source-level backing | Review result |
|---|---|---|
| Dashboard | /dashboard/summary | Live overview module; runtime pending |
| Analytics & demand | /demand/* and /visibility/* | API-backed analytics and demand forms; external integrations still require credentials |
| Traffic & content | /telemetry/page-views | Read-only live table; the unsupported clear action was removed |
| Interface states | static interface-state reference | Reference surface; no account mutation |
| Statistics | /telemetry/content-stats | Live API table |
| Knowledge Objects | /knowledge | Live list/detail path; API exists |
| Sources | /sources and /documents | Live source/document lists and admin account workspace; runtime pending |
| Add source | /sources, /documents/upload, /documents/ingest-url | File and URL pathways have backend routes; deployment/storage behavior remains unverified |
| Processing | /documents/conversions | Live queue with deep-link filters and status groups |
| Research | /research/tasks, /research/projects, /research-planning and federated-research routes | API-backed task and research flows; each action still needs acceptance review |
| Knowledge gaps | /knowledge-gaps and research gap routes | Live list/update API path |
| Categories & matrix | /categories, /knowledge-sections, /section-propagations | API-backed authoring/coverage modules |
| Coverage audit | /coverage-audits and /knowledge/{id}/coverage | API-backed audit flow |
| Publications & citations | /publications | Live publication, sentence and citation-resolution routes |
| AI Center | /ai-center/* and /agent-network/* | Provider, account, routing, job, agent, session and memory APIs are present |
| AI executions | /ai-executions | Live execution history module; runtime pending |
| AI visibility | /visibility/projects and /visibility/observations | Live project/observation tables |
| AI catalog | /ai-center/providers, accounts, models and discovery | API-backed catalog/import flows |
| AI access | /telemetry/access-policies, /telemetry/agents | Live tenant-scoped list, upsert, and delete controls; runtime acceptance pending |
| Memory Center | /ai-center/memory, /memory/search and exports | API-backed memory view and export actions |
| Chat settings | /chat/settings | Route and menu now require a cookie-backed browser login; API remains authenticated |
| Command workspace | /workspace/commands | Route and menu now require a cookie-backed browser login; API remains authenticated |
| Inbox | /support/tickets and /admin/support/tickets | Route now requires browser login; static reply preview no longer claims delivery |
| Connections & logs | /installations and AI Center job/execution events | Live installation and operation data paths |
| Website: blog | /website/posts | Live post CRUD/publish routes |
| Website: page sections | /website/sections | Live section read/update routes |
| Website: subscribers | /website/subscribers and export.csv | Live subscriber management/export routes |
| Products | /products and related commerce routes | Live product/offer/evidence paths |
| Payment | /billing/payments | Payment API exists; payment-provider and deployment configuration remain unverified |
| Transactions | /billing/wallet/ledger | Live personal wallet ledger; static sample label removed |
| Admin: overview | /admin/overview | Caller-scoped, role-gated metrics |
| Admin: wallet & billing | /admin/billing/wallets, finance-requests and legacy allocations | Live review/allocation routes; external transfer still needs independent evidence |
| Admin: users | /admin/users and /admin/support/users/{id}/* | Live account lookup, private workspace, backup, session and audit paths; runtime pending |
| Settings | /users/me/preferences, /users/me/profile, /chat/settings and /admin/email/* | Campaign configuration and outbox, transactional account warning, and idempotent support-email queue are API-backed; plan grants remain open; runtime pending |

### Controls corrected in this follow-up

- Chat, chat settings and Inbox navigation now show a sign-in-required state before a cookie-backed browser session exists. The router and all-screens picker also block these screens, and a direct hash routes to login. The server continues to enforce authorization for API data.
- Removed the Traffic & content Clear log button. The dashboard telemetry router exposes read endpoints but no delete operation; the old text incorrectly promised permanent deletion through a WordPress plugin method.
- Reworded fixture save/reply/email/plan messages so local preview interactions do not claim that an account was changed or a message was sent. Custom-email preview keeps the draft in place.
- Static detail screens with u1–u5 identifiers remain demo fixtures. Live account details are loaded through the platform-admin search panel. Their sample email and deletion-warning actions remain previews; the separate live support workspace can queue configured transactional warnings and one-off admin messages. User plan grants still lack an API-backed workflow.

### Static control scan

Static scanning covered the 319 button tags, menu destinations, explicit event delegation, and backend route families. The list/grid controls are handled by the shared data-view listener; the traffic clear button was the unmatched destructive action. Runtime clicks, accessibility tree, API failures, provider delivery, and deployment behavior were not exercised.

## Standards used as design references

- [W3C WAI-ARIA Disclosure Pattern](https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/)
- [W3C Disclosure Navigation Example](https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/examples/disclosure-navigation/)
- [WCAG 2.2](https://www.w3.org/TR/WCAG22/)
- [OWASP Application Security Verification Standard](https://owasp.org/projects/asvs)
- [RFC 9110, section 9.2.2 — Idempotent Methods](https://www.rfc-editor.org/rfc/rfc9110.html#section-9.2.2)
- [AWS Prescriptive Guidance — Transactional Outbox Pattern](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html)
- [RFC 8058 — One-Click Unsubscribe](https://www.rfc-editor.org/rfc/rfc8058.html)

The navigation follows the disclosure pattern with ordinary links and buttons; it does not claim conformance based on source inspection alone. Server-side authorization is preserved because a hidden menu or client-side route guard cannot substitute for authorization checks on data endpoints. Email retry protection follows the idempotent-effect principle for repeated requests, and mail remains in the transactional outbox until a worker delivers it; one-click unsubscribe headers/routes are documented against RFC 8058. These are source/design references, not runtime conformance claims.

## Remaining work

- Complete runtime and nested-action acceptance for the 34 destinations and their detail routes. Static source mapping is now recorded above; API wiring in source is not proof that deployment or click behavior works.
- When the user later requests verification, check menu keyboard operation, Persian/English changes, browser-login gating, admin deep links, non-admin denial, overview errors, finance filters/pagination, wallet transitions, and the traffic read-only state in an authenticated browser/API environment.
- Confirm deployment configuration, provider credentials, migrations, and external payment/payout handling separately. A reviewer-entered reference is not evidence that a transfer occurred.


Reference for authorization defaults and per-request checks: [OWASP Authorization Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html).


### Account lifecycle controls — 2026-12-08

- The live platform-admin account search now filters active accounts, all accounts, and the deleted-account trash. Its result rows call the existing soft-delete, restore, and permanent-purge API routes; confirmation copy distinguishes reversible and irreversible actions, and API error details are shown to the operator.
- Source review confirmed the backend guards against self-deletion and removal of the last active platform owner, and permanent purge is restricted to trashed accounts. Remaining wallet balance is detached from the deleted owner rather than spent. Runtime outcomes remain unverified.
- The built-in user table, trash, plan, and block controls are explicitly marked as local previews; they do not represent real account changes. Live lifecycle actions are exposed in the API-backed support workspace.
- Still open: browser/API acceptance; one-off custom email, deletion-warning campaigns, and user plan grants. No tests, CI, browser run, migrations, or external actions were run.


### Live per-account email action — 2026-12-08

- The API-backed platform-admin account workspace can now queue one of the three existing configured templates (welcome, profile completion, or opted-in reactivation offer) for the selected active account. Language can follow the account preference or be selected explicitly. The endpoint enforces campaign enablement, account state, profile completion, inactivity, marketing consent, HTTPS URL, and coupon eligibility; the interface reports queue acceptance without claiming delivery.
- Static per-account email cards and delivery history are now labeled as previews. There is no backend route for arbitrary one-off email or a dedicated account-deletion warning, so those actions remain unavailable rather than sending an invented message.
- No tests, CI, browser, migration, or email delivery were run.


### Manual campaign queue dispatch — 2026-12-08

- After recording and committing a per-account campaign request, the API now invokes the durable email outbox dispatcher, matching the existing failed-email retry path. The endpoint still reports queue acceptance; delivery must be confirmed from outbox status.
- No tests or delivery attempts were run.


### Platform administrator grant controls — 2026-12-08

- The API-backed user workspace now exposes the existing audited platform-admin grant and revoke routes. A confirmation explains the cross-organization privilege; the account is reloaded after a change, and deleted accounts cannot be changed through this UI. The server continues to block self-revocation.
- No tests or authenticated browser/API acceptance were run.


### Static screen and admin support route follow-up — 2026-12-08

- A source scan found 52 screen elements and no screen ID missing from the dashboard's hash-reference set. One user-detail destination is generated from a user-ID template, so this scan is not runtime route acceptance.
- The API-backed platform-admin support workspace was checked against its route family: account profile/structure, sources and documents, knowledge edits and archive, conflict/gap review, conversation transcripts/uploads/deletion, audit history, sessions, and session revocation are represented in the source.
- Runtime interaction, role-denial, keyboard, and language-switch acceptance remains open and was not attempted.


### AI access policy management — 2026-12-08

- Replaced the read-only status for this menu with a bilingual policy editor. It lists registered organization agents, creates or updates the subject/purpose rule through tenant-scoped `PUT /telemetry/access-policies`, and deletes a selected rule through the tenant-scoped delete route after confirmation. The existing policy table refreshes after a change.
- The editor clarifies that crawler access policy is separate from a user's internet-search setting in chat. The API remains authoritative for owner/admin write permissions and tenant isolation; read-only roles receive server errors. A failed post-write policy-list refresh remains visible instead of being overwritten by success feedback.
- No tests, CI, browser, or policy changes were run.


### Transactional warning and one-off admin email — 2026-12-08

- Added the bilingual `account_deletion_warning` campaign to the existing campaign settings and outbox. The template is disabled by default and must be configured and enabled by a platform admin before use. It is manually queued for an active account, is rate-deduplicated to one warning per user per UTC day, and does not schedule or perform deletion or suspension.
- The live user support workspace now offers a plain-text one-off admin email endpoint. It requires a platform-admin grant, an active target account, a single-line subject, bounded message body, and a client UUID for idempotent retry. HTML rendering escapes the message; audit records store target and language without the subject/body. The endpoint queues through the durable outbox and triggers dispatch after commit.
- Sample u1–u5 email cards remain preview-only. A queued status is not a delivery receipt; SMTP configuration, worker execution, inbox receipt, and retry behavior remain unverified.
- Migration `0097_account_deletion_warning_campaign.py` extends the campaign-key constraint. It has not been applied. Its downgrade refuses to remove the campaign while configuration or outbox history remains.
- No tests, CI, browser session, migration, or email delivery were run. The user-plan-grant control remains a preview because no entitlement API exists.


### Plan-grant workflow — contract gap

- Source inventory found no Plan, Subscription, or Entitlement model, no user-plan grant API, and no plan/tier field in the User schema. The wallet/billing routes do not by themselves enforce AI usage tiers or product quotas.
- The dashboard therefore leaves sample grant controls preview-only and labels live plan management as unconnected. Adding a record-only “grant” would not change limits or billing and would falsely imply that an entitlement took effect.
- A real implementation needs the plan catalog and policy inputs (included usage/limits, billing period, effective/expiry dates, renewal, and enforcement behavior) so grants can affect the same server-side authorization and metering paths. No values were invented in this pass.


### Inbound email-to-ticket route review — 2026-12-08

- Source review found `POST /support/inbound/email`: a constant-time compared shared webhook token is required; the recipient must be `support+<ticket UUID>@<SUPPORT_EMAIL domain>`; the sender must exactly match the ticket owner's account email; message IDs are deduplicated; accepted text is appended to the existing ticket and audit logged.
- Normal ticket replies use the durable email outbox, with ticket-scoped reply-to addressing. The one-off admin email is deliberately not linked to a ticket, so the interface now directs users to the Inbox when replies must be tracked.
- The inbound provider/adapter must forward only after verifying its own webhook/signature as applicable, use HTTPS, and attach the server-held `INBOUND_EMAIL_WEBHOOK_SECRET`. No provider is configured or contacted here; inbound receipt and SMTP delivery remain unverified.
- Follow-up source review found that reactivation eligibility was accidentally unreachable because the inactivity check was chained as an alternative to the marketing-policy branch. The service now checks inactivity independently after consent, base-URL, and coupon eligibility; this applies to manual and scheduled sends. This correction is source-reviewed only; no tests or delivery attempts were run.
- Manual lifecycle campaign sends now share the scheduled campaign's idempotency key (account-wide for welcome/profile completion, and one key per inactivity period for reactivation). A repeated request returns the existing outbox entry instead of creating another email; a separate intentional contact remains available through the request-ID-protected one-off admin email.
- Per-account manual campaign requests now lock the target user; scheduled campaign selection uses row locks with `skip_locked`, and first-login handling locks before deciding whether welcome mail is due. These serialize the send paths that share an idempotency key and reduce concurrent duplicate inserts.
- Campaign update requests now reject explicit nulls for required fields and trim/reject blank localized subjects and bodies before persistence, avoiding database constraint errors from invalid PATCH input.
- Immediate Celery enqueue failures for campaign and support email are now operator-visible as warnings without logging message contents; the durable outbox remains eligible for the scheduled worker sweep.
