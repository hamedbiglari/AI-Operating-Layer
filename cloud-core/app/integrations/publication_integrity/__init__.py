"""Publication integrity verification providers (master prompt section 20.3)."""

from app.integrations.publication_integrity.base import (
    ProviderOutcome,
    PublicationIntegrityProvider,
    VerificationQuery,
)
from app.integrations.publication_integrity.aggregate import aggregate

__all__ = ["ProviderOutcome", "PublicationIntegrityProvider", "VerificationQuery", "aggregate"]