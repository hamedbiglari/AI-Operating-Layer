# Dashboard audit — 2026-12-08

## Scope and evidence

This pass reviewed the canonical product UI in `visual-harness/index.html`, the static/live dashboard snapshot in `website/dashboard/index.html`, and the Cloud Core chat and support route declarations. The two HTML files are separate, non-identical dashboard implementations; their existing build path is not a safe synchronization mechanism.

The canonical harness has 47 screen sections and 32 navigation targets. All targets map to a screen, and the static HTML now has no duplicate IDs. The website snapshot has 52 screen sections. These are source-structure findings only; they do not prove that every button, API interaction, or role transition works in a browser.

## Changes in this pass

- Replaced the canonical harness's fixture-only Inbox with the bilingual, live support workspace already present in the website snapshot. It uses authenticated Cloud Core routes for ticket history, replies, attachments, channel linking, and the platform-admin vacation assistant.
- Kept the command workspace separate from support chat. The support panel is no longer moved into the command screen.
- Changed polling so it refreshes the ticket list without rebuilding the open thread or unsent draft. New conversations open in their transcript after creation; the user can reopen older conversations and continue them.
- Kept history ordered by the backend's `last_message_at DESC, id DESC` query, with localized timestamps, search, and pagination.
- Made closed user conversations read-only in the composer. The close action stays disabled until the ticket is waiting on the user; Cloud Core enforces the same rule.
- Kept ticket and message deletion behind the platform-admin-only UI path. The backend has no user ticket/message delete route; admin deletes require `require_platform_admin`. The chat conversation delete route has the same platform-admin requirement.
- Removed the stale “no backend” fixture notice for Inbox, localized the Inbox heading and connection state, and added transcript/attachment styles using dashboard tokens.
- Updated `visual-harness/README.md` to distinguish file preview from live API requirements and document the support behavior and separate snapshot maintenance.
- Removed duplicate HTML ID `ws-msg` from the command workspace status node while keeping the website-sections status target intact.
- Replaced hard-coded personal-looking fixture contacts and identifiers with reserved `example.test` contacts and synthetic identity values.

## Static validation performed

- Parsed the modified support module with Node's JavaScript parser.
- Checked source structure: 47 canonical screens, 32 navigation targets, no unresolved targets, no duplicate HTML IDs, and one live Inbox host in each dashboard file.
- Compared support UI API paths with the existing `support.py` and `support_channels.py` routes. Confirmed the platform-admin deletion guards and user close-state guard in source.

No project tests, CI jobs, migrations, database changes, or browser interactions were run. Runtime status remains unverified.

## Dashboard work still open

- The wallet is still organization-shared in the current backend, while the owner selected a separate wallet for each user. The data migration and per-user finance workflow remain to be implemented and verified.
- Cross-organization finance review and mutation are not complete; the platform wallet directory is read-only.
- Password reset, admin email, plan grants, and credit/refund actions are not complete.
- Some screens intentionally remain representative fixtures, and several workflows still need real API wiring or browser acceptance. A valid navigation target alone is not evidence that a control works.
- Email delivery, scheduled work, provider credentials/webhooks, migrations, and deployment configuration still need environment-level verification.

Keep the feature status code-complete only where source contracts exist. Do not mark the dashboard operational until the deferred browser/API/database checks pass.
