# External support channels

Telegram and WhatsApp are adapters to the existing support-ticket inbox. A user's channel message and a platform-admin reply stay in the same ticket transcript; channel messages continue to use the normal ticket ownership and organization scope. Email and dashboard messages remain available.

## Deploy

1. Set the provider values in the server's secret environment, using **cloud-core/.env.example** as the key list. Do not put credentials in the dashboard, browser storage, source code, or a ticket.
2. Set **PUBLIC_BASE_URL** to the public HTTPS API origin. Set **AIOL_SUPPORT_ATTACHMENT_STORE** to a persistent private volume outside the web root; the service creates organization/user directories and restricts them to the service account.
3. Apply the schema migration from **cloud-core**: **uv run alembic upgrade head**.
4. Deploy the API, Celery worker, and Celery beat. The worker drains the channel outbox; beat retries it every 30 seconds.

The platform administrator can open **Inbox & support tickets → Messaging apps** to see whether server settings are present, copy the webhook URLs, inspect delivery counts, and retry blocked or failed deliveries. The status view never returns secret values. A configured status means that required environment values are present; it does not prove that the external provider accepted the webhook.

## Telegram

Create a bot with BotFather and set **TELEGRAM_BOT_TOKEN**, **TELEGRAM_BOT_USERNAME** (without @), and a random **TELEGRAM_WEBHOOK_SECRET** of 32–256 characters using only letters, numbers, `_` and `-`. Register the webhook URL shown in the admin status panel and send the same secret as Telegram's secret_token. For example, from a trusted deployment shell:

~~~sh
curl --fail-with-body --request POST "https://api.telegram.org/bot$TELEGRAM_BOT_TOKEN/setWebhook" \
  --data-urlencode "url=$PUBLIC_BASE_URL/api/v1/support/webhooks/telegram" \
  --data-urlencode "secret_token=$TELEGRAM_WEBHOOK_SECRET" \
  --data-urlencode 'allowed_updates=["message"]'
~~~

The API verifies Telegram's X-Telegram-Bot-Api-Secret-Token header. The dashboard creates a 10-minute, single-use /start link; only private chats can be linked.

## WhatsApp Cloud API

Configure a Meta WhatsApp Cloud API app and set **WHATSAPP_ACCESS_TOKEN**, **WHATSAPP_APP_SECRET**, a random **WHATSAPP_VERIFY_TOKEN** of at least 32 characters, **WHATSAPP_PHONE_NUMBER_ID**, **WHATSAPP_BUSINESS_PHONE** (international digits without +), and **WHATSAPP_GRAPH_API_VERSION**. In Meta's webhook settings, use the displayed HTTPS callback URL, the same verify token, and subscribe to the messages field. The POST webhook validates X-Hub-Signature-256 against the raw request body with the app secret and ignores payloads for a different phone-number ID.

The dashboard creates a 10-minute wa.me link with a prefilled AIOL CONNECT code. The customer must review and send it. Free-form replies are sent only during the 24-hour customer-service window after the latest user message. To deliver a support reply after that window, configure an approved WhatsApp template using **WHATSAPP_SUPPORT_TEMPLATE_NAME** and **WHATSAPP_SUPPORT_TEMPLATE_LANGUAGE**; the template must have exactly one text parameter in its BODY. Without that template, delivery is marked blocked, not sent. An admin can retry after configuration changes or after the user messages again.

## Delivery, history, and limits

- Pairing tokens are random, hashed before storage, expire after 10 minutes, and can link only the signed-in account that created them.
- Telegram webhook secrets and WhatsApp HMAC signatures are checked before processing. Provider message IDs are deduplicated.
- Outgoing admin replies use a durable database outbox with bounded exponential retries. Admins can inspect and retry blocked/failed records. Attachment-only replies use a private-dashboard notice for email, send files without an empty text message to channel providers, and channel jobs with neither text nor files are blocked. If a provider accepted a send and the worker stopped before recording the result, or one part of a multi-file reply was accepted before a later part failed, a retry can duplicate already-delivered text or files. The adapters are at-least-once; provider APIs do not provide a shared exactly-once transaction with this database.
- Telegram and WhatsApp accept text, captions, and supported inbound files. Telegram `document`, `photo`, `video`, `audio`, `voice`, and `animation` files and WhatsApp image, document, video, and audio media are downloaded into the same private per-owner ticket-attachment store used by the dashboard. Provider message IDs are checked before media download, webhook signatures are checked first, file URLs are restricted to official provider hosts, and downloaded media bytes are bounded by a strict 5 MiB application limit. WhatsApp media metadata and bytes are fetched immediately with the server-side access token; the provider SHA-256 is checked when supplied. Unsupported media and oversized files receive a bilingual notice and are not attached. A message may carry at most five outbound dashboard attachments; each is integrity-checked before delivery. Telegram sends files as documents. WhatsApp uploads media to the Graph API using the MIME type and then sends a media message; media replies are permitted only within the 24-hour service window. The approved text-template fallback is not used to send files after that window. Existing dashboard uploads still expire after 15 minutes while pending; downloads require ticket-owner or platform-admin access and are served as `application/octet-stream` attachments with `nosniff`, with platform-admin downloads audit logged.
- English and Persian text is retained as entered. Transcript bubbles use automatic bidirectional text direction, so mixed RTL/LTR messages remain readable.
- Additional channels can be added as provider-specific adapters while continuing to use the same ticket, transcript, ownership, and outbox contracts.


## Email ticket replies

- Outbound ticket replies use the durable email outbox and SMTP. The message's Reply-To address is `support+<ticket UUID>@<SUPPORT_EMAIL domain>`.
- Forward replies for that alias to `POST <PUBLIC_BASE_URL>/api/v1/support/inbound/email` over HTTPS (with `PUBLIC_BASE_URL` set to the HTTPS site origin). The receiver accepts JSON fields `to`, `from_email`, `text`, and `message_id`, plus the `X-AIOL-Inbound-Token` header set to the server-side `INBOUND_EMAIL_WEBHOOK_SECRET`. An inbound provider adapter must validate its provider signature before forwarding and preserve plus-addressing and the original Message-ID.
- The API validates the ticket alias and domain, compares the sender to the account email on that ticket, rejects cross-account replies, deduplicates message IDs, and records the reply in the existing ticket transcript and audit log. Email replies are text-only; attachments must be uploaded through the authenticated dashboard.
- The one-off admin email action is not attached to a support ticket and does not create a tracked reply thread. Use **Inbox & support tickets** for two-way communication.
- Configure `SUPPORT_EMAIL`, a unique secret `INBOUND_EMAIL_WEBHOOK_SECRET`, `PUBLIC_BASE_URL`, `SMTP_FROM`, `SMTP_HOST`, `SMTP_PORT`, and the appropriate SMTP credentials/TLS mode. The outbox stays queued until SMTP configuration and a worker are available. No inbound provider or SMTP connection is configured by this source-only review.
