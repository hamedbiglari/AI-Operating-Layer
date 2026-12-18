# User-owned wallet transition

Migration 0096 creates one wallet per organization member. It does not split, duplicate, delete, or automatically assign any pre-migration organization balance. Existing wallet rows remain visible as unallocated legacy balances with a null owner, and ordinary wallet operations cannot spend from them.

A platform administrator can explicitly allocate an amount from a legacy wallet to one active user in the same organization. Each allocation records equal debit and credit manual-adjustment ledger entries, uses an idempotency key, records the operator and reason in the audit log, and notifies the recipient. The ledger remains append-only.

After migration, a user's wallet balance, ledger, reservations, sandbox payments, withdrawal holds, and AI execution settlement are scoped to that user. Organization owners and administrators may still review organization finance requests and reports. Legacy pending reservations remain in the legacy wallet and are not silently charged to a new user's balance; they require reconciliation before a user-specific settlement can close.

Apply alembic upgrade head during deployment after taking the normal database backup. The migration is additive to balance records and has a guarded downgrade that refuses to collapse multiple personal wallets into one organization wallet.
