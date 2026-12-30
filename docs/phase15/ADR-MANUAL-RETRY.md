# ADR: Manual Retry (P14-CORRECTION-001)

## Classification
`PHASE14_REQUIREMENT_GAP_DISCOVERED_IN_PHASE15`. The Phase 14 master
prompt (Section 18, Processing Center) explicitly required real
controls including "Retry, Retry failed" — this was never implemented.
Not a Phase-15-only gap; it was owed by Phase 14 and missed.

## Decision: Model A
Same `job_id`. `attempts` keeps counting from wherever automatic retry
left off. No new job/execution row.

## Why, not a third model
`SyncJob.attempts`, `MAX_ATTEMPTS`, and the documented state machine
(`QUEUED -> RUNNING -> SUCCEEDED | RETRYING -> ... | FAILED`) are all
built around one persistent row per logical ingestion. A second row per
retry would fork that history and break the 1:1
`idempotency_key -> job` relationship `create_url_ingestion_job` already
depends on. Model B was rejected for this reason, not by preference.

## Eligibility
Only `FAILED` or `DEAD_LETTER` jobs may be retried. `409 CONFLICT`
otherwise (RUNNING/QUEUED/RETRYING/SUCCEEDED/CANCELLED all rejected,
each with the job's real current status in the message).

## Idempotency
Retry transitions the job to `QUEUED` and dispatches to Celery exactly
once per FAILED->QUEUED transition. A repeated `POST .../retry` against
a job that already left the eligible-state set (because the first call
already moved it to QUEUED) returns the current job unchanged and does
not dispatch again — verified at the DB level in
`docs/phase15/runtime-evidence/p14-correction-001/`.

## Failure history
`error_message` is deliberately NOT cleared on retry — it is left as-is
until the next real outcome (`succeed()` or `fail()`) overwrites it, so
the dashboard can show the original failure alongside the retry attempt
in progress, not a blank slate.

## Security
Enforced identically to job creation: `require_roles(*KNOWLEDGE_EDITOR_ROLES)`
plus tenant-scoped lookup (`WHERE organization_id = caller's own`) inside
the service function itself — a foreign-tenant job and a nonexistent job
both return `404`, with no distinguishing signal.

## Owner-only ordinary endpoints — 2026-12-30 policy decision
Commit `6b31105` introduced owner-scoped ingestion jobs and source files,
while retaining a delegated-admin retry path through the service's explicit
`can_access_all` option. That historical behavior and its service-level
regression test remain recorded. The owner has now approved a narrower rule
for ordinary `GET /documents/ingestion-jobs/{job_id}` and
`POST /documents/ingestion-jobs/{job_id}/retry`: both require the job owner
even when another caller is an owner or administrator of the same tenant.
The role requirement for retry still applies. Unknown, other-user, and
other-tenant jobs return the same `404` before job metadata or state is
exposed or changed. Separately authorized platform-admin support functions
retain their own scope and audit policy; this decision adds no admin route.
The generic `/sync-jobs` detail and list endpoints also hide ingestion jobs
owned by another user, including their payload and their contribution to
list totals. Commerce sync jobs retain their existing tenant visibility.
URL job creation and worker fetch verify the source's tenant and owner before
creating a job or making a network request. This preserves the source-owner
check introduced on the historical source-storage branch.
The conversion worker also requires the conversion row to belong to the
specified document before reading retained bytes, preventing a mismatched
same-tenant document/conversion pair from using legacy-file migration to
cross an owner boundary.

## Cost safety
This job type (`documents.ingest`) does not call a billable AI provider;
it re-enters the same worker path (`ingest_document_job` ->
`run_ingestion_job`) that budget/cost accounting already governs for the
original submission. No new bypass surface introduced.
