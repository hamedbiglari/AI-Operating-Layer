# DeepSeek coverage progress

This branch is the shared record for AIOL V2 coverage-remediation work. It is intended to be readable by DeepSeek, ChatGPT, and other reviewers.

## How to record a run

For every controller run or meaningful test review, add a dated Markdown file under `reports/`, for example `reports/2026-12-25-run-001.md`. Keep previous reports unchanged. Include:

- Date and timezone
- Controller version and command scope
- Task IDs attempted, completed, failed, deferred, and still pending
- Pytest totals and exact pass/fail/skip counts
- Coverage totals, with line and branch counts shown separately
- Whether results came from the controller's accepted evidence or a temporary/manual review
- Current source hash when relevant
- Exact error summary and next action
- Whether full regression was run and its result

Never record secrets, API keys, passwords, session cookies, or database credentials. Do not claim a task is complete from a temporary test copy. Completion requires successful controller evidence for the current source hash.

## Who can write reports

A public GitHub URL gives a chat model read access to the guide and reports. DeepSeek web chat does not automatically get permission to push commits to this repository. Unless the user has explicitly connected an authenticated GitHub integration to DeepSeek, ask DeepSeek to produce the complete Markdown report in chat. The user can then provide that report to ChatGPT or another authorized GitHub client to commit it to this branch.

## Related handoff

Read `docs/DEEPSEEK-COVERAGE-HANDOFF.md` before making recommendations.
