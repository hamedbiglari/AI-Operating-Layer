# Current repository entry points

| Directory | Responsibility |
| --- | --- |
| website | Public site. The operational browser application lives in web-app. The dashboard entry is a bookmark compatibility page. |
| ui-test-harness | Design scenarios, synthetic fixtures, accessibility checks and browser regression drivers. Its entry point is index.html and its checks start with check.js. Keep this directory outside production packages. |
| frontend | Canonical design tokens and approved brand assets. |
| apps/shared | Native UI, secure platform bridge and generator for platform builds under apps. |
| cloud-core | FastAPI application, migrations, data services and backend tests. |
| tools/owner-preview | Local Docker preview, account provisioning and email capture. |
| release-artifacts | Build manifests, checksums and runtime acceptance evidence. |

The browser navigation route is /web-app/. The /dashboard/ entry forwards query parameters and fragments on the same origin. The backend dashboard API retains its existing route. Historic receipts retain the paths used when they were produced. Direct legacy asset URLs require a hosting rewrite if they are part of the deployment contract.

The shared design system and branding are in use. Web and harness OTP implementations and native authentication still require component reconciliation. Record the browser and native acceptance results against the final source revision before checking off the engineering handover.
