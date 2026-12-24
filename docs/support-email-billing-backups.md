# Support, email, wallet discounts, and account exports

## Deploying the services

Apply database revisions through the repository's normal migration process, then run both a Celery worker and Celery Beat. The worker sends queued mail; Beat schedules lifecycle campaigns every 15 minutes. Keep the durable email outbox in Postgres.

Configure these environment variables in the deployment secret manager:

- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_STARTTLS`, `SMTP_USE_SSL`, and `SMTP_FROM` for outbound mail. Use certificate-verified STARTTLS (normally port 587) or implicit SSL (normally port 465), not both.
- `SUPPORT_EMAIL` for the support mailbox. The mailbox domain must accept plus-addresses such as `support+<ticket-uuid>@example.com`.
- `INBOUND_EMAIL_WEBHOOK_SECRET` as a separate high-entropy secret. An inbound provider adapter must send the normalized JSON described below and the `X-AIOL-Inbound-Token` header.
- `PUBLIC_BASE_URL` as the public HTTPS API origin without `/api/v1`; unsubscribe links are built from it.
- `DASHBOARD_URL` as the dashboard URL placed in emails. If omitted, the application links to `PUBLIC_BASE_URL/dashboard`.

The application queues mail until the host, sender, port, and any supplied authentication pair are complete; it does not consume delivery attempts while SMTP is unconfigured. The admin panel lists missing setting names without exposing secret values, and the outbox can retry a failed delivery after SMTP has been fixed. Configure SPF, DKIM, and DMARC with the sending provider; providers must preserve and DKIM-sign the one-click unsubscribe headers for mailbox-provider compliance.

## Support conversations and email replies

A support ticket is a durable user-to-platform conversation. Users can create tickets, read the paginated message history, reply, close, and delete a ticket with its history. Platform admins can search/filter the queue, read and reply, change status/priority, delete a ticket, and export a user's account or knowledge. Admin read, reply, state-change, delete, and export actions are audit logged. Ticket deletion also scrubs the application-side email notification content and suppresses unsent notifications; messages already delivered to external mailboxes or messaging apps cannot be recalled.

Outbound messages use SMTP and the ticket's selected language. User-submitted message text is stored as plain text and rendered safely; the dashboard sets Persian messages to RTL and uses automatic bidirectional direction for mixed text. Email delivery is asynchronous and does not replace the in-app transcript.

To accept email replies, configure the inbound mail provider to deliver to `POST /api/v1/support/inbound/email` with `X-AIOL-Inbound-Token` and this normalized JSON shape:

```json
{
  "to": "support+<ticket-uuid>@example.com",
  "from_email": "the-ticket-owner@example.com",
  "text": "The plain-text reply",
  "message_id": "<provider-message-id@example.com>"
}
```

The recipient domain must match `SUPPORT_EMAIL`; the sender must match the ticket owner's current account address. Provider webhook retries are idempotent by Message-ID. The adapter from a provider-specific webhook format to this JSON is deployment-specific.

## Lifecycle campaigns

- The welcome message is queued on the first successful login and includes a profile-completion prompt.
- The profile-completion reminder is queued after its configured delay when role or country is missing.
- The 90-day reactivation message is a marketing email: it is sent only after the configured inactivity interval, only with recorded opt-in consent, and only while an active coupon is configured.
- Campaign subjects and bodies are editable in English and Persian. The campaign language follows the user's dashboard preference, and the admin can queue a single campaign in the preferred language or explicitly choose English or Persian.
- Users can opt in or out in profile settings. Marketing messages include a human unsubscribe page and RFC 8058 one-click unsubscribe headers. A successful unsubscribe suppresses future marketing sends.

The email provider still needs its own sending-domain verification and DKIM configuration. The application cannot guarantee a provider's delivery, inbox placement, or header signing.

## Coupons and wallet top-ups

Platform admins can create and schedule percent or fixed-amount coupons, set minimum top-up amounts and redemption limits, and disable a code. The user's quote and top-up request use the same server-side calculation. The request records the wallet credit, discount, and actual amount due.

Wallet funding currently uses a manual external-payment confirmation workflow. The admin verifies the real bank transfer and records its reference before the full requested wallet credit is posted. No live card processor is configured by these routes.

## Knowledge and account exports

Users can export each owned Knowledge Object as Markdown, structured JSON, or JSON-LD. Platform admins can export the same formats for a selected user's Knowledge Object. The user and platform admin can also download a ZIP containing user-owned database records, generated knowledge files, and available original uploaded files.

The ZIP manifest lists files that could not be retrieved. Passwords, active sessions, provider credentials, and storage paths are omitted.

The user settings panel and the platform-admin user detail panel can restore a ZIP created for the exact same existing user and organization. Restore merges the archive into that account: matching rows are restored to the archived values, missing account-owned rows and verified files are re-created, and records created after the backup remain. It does not replace account identity, login credentials, billing or wallet state, or external messaging links, and it does not replay email or support-channel outboxes or restart pending background jobs or restore external sharing grants. ZIP restore is not a full point-in-time rollback. The upload is limited to 512 MiB and its records, tenant ownership, paths, and file hashes are checked before database changes commit.
