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

## Standards used as design references

- [W3C WAI-ARIA Disclosure Pattern](https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/)
- [W3C Disclosure Navigation Example](https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/examples/disclosure-navigation/)
- [WCAG 2.2](https://www.w3.org/TR/WCAG22/)
- [OWASP Application Security Verification Standard](https://owasp.org/projects/asvs)

The navigation follows the disclosure pattern with ordinary links and buttons; it does not claim conformance based on source inspection alone. Server-side authorization is preserved because a hidden menu or client-side route guard cannot substitute for authorization checks on data endpoints.

## Remaining work

- Finish the button-by-button review for all 34 destinations and their detail routes. The menu inventory and API module map are complete at source level, but not every nested action has been traced in this pass.
- After tests are requested, verify menu keyboard operation, Persian/English changes, admin deep links, non-admin denial, overview error handling, finance pagination/filtering, and wallet request transitions in an authenticated browser/API environment.
- Confirm deployment configuration, provider credentials, migrations, and external payment/payout handling separately. A reviewer-entered reference is not evidence that a transfer occurred.
