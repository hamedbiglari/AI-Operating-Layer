# Knowledge refresh scheduling

The shared knowledge-search dashboard exposes owner-scoped refresh schedules in English and Persian. The API requires the authenticated knowledge owner; organization membership alone does not grant access.

## API

- `GET /api/v1/knowledge-web-search/schedules/{knowledge_id}` reads a schedule.
- `PUT /api/v1/knowledge-web-search/schedules/{knowledge_id}` saves settings.
- `POST /api/v1/knowledge-web-search/schedules/{knowledge_id}/{pause|resume|cancel}` changes its state.

Supported recurrence values are manual, daily, weekly, monthly, quarterly, semiannual, annual, and custom. Times use an IANA timezone. Quarterly occurrences use calendar quarters; semiannual occurrences use January/July. Annual schedules specify a month. Monthly dates currently support days 1–28. DST gaps advance to the next valid minute; ambiguous times use the first occurrence.

Celery beat checks due schedules every five minutes. PostgreSQL row locks prevent simultaneous claims of a due schedule. Existing active search/import work defers another occurrence. Modes independently revisit previously associated URLs, repeat saved discovery queries, or do both.

Automatic source ingestion requires explicit authorization with a future timezone-aware expiry. Scheduled discovery checks cancellation between provider requests; queued ingestion checks authorization before processing. Already running network/conversion operations are not forcibly interrupted.

Source-count and provider-request limits are resource budgets, not monetary budgets. Provider requests are reserved in persistent run metadata before each external call. Exhausting the request budget records partial discovery and its limitation. Source selection is bounded by the configured processing allowance; remaining discovered records remain available for manual handling.

## Verification and limitations

Migrations 0102–0104 introduce schedules and their safeguards. Disposable PostgreSQL upgrades from an empty database through 0104 and Alembic metadata checks passed locally. Targeted tests cover recurrence, DST, owner/tenant checks, expiring authorization, bounded source selection and request budgets. A controlled-API browser harness checks the Persian dashboard and schedule save/pause requests; it is not a live-provider integration test.

This scheduler queues discovery and source ingestion. It does not yet provide automatic semantic claim reconciliation, independent component-to-claim completeness auditing/requeue, or automatic knowledge-section/version reconstruction. Monetary spending limits, a one-off scheduled date, and comprehensive concurrent-worker recovery verification remain outstanding. Existing explicit knowledge-analysis workflows remain separate.

The explicit Knowledge Transfer Package path now rejects output whose `processing_status` says source segments remain unprocessed. It keeps the raw package for review, fails the extraction item, and creates no claims from that partial output. A producer that incorrectly declares `complete` can still omit facts; this guard is not an independent semantic completeness audit.

The complete requested exhaustive-refresh feature is therefore not accepted as production-complete. Repository coverage remains below the required 92% gate. No paid provider verification or deployment was performed.
