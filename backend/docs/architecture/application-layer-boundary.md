# Backend Application Layer Ownership Boundary

## Status

Active

## Context

The backend contains module-owned layers with explicit ownership boundaries:

- module `controllers/` packages hold public route entrypoints
- module `application/` packages own use-case orchestration
- shared HTTP adapters live under `http_api/`; cross-module configuration lives
  in its owning module such as `model_connections/`
- `infra/source/*` now owns the active Source parser and indexing seam

This has made the intended dependency direction harder to read and easier to
violate.

## Decision

The repository adopts the following backend ownership boundary:

1. Each module's `controllers/` package is its HTTP boundary.
   It owns routes, request parsing, response shaping, and HTTP exception
   translation only.
2. Each module's `application/` package owns use-case orchestration.
   It coordinates domain logic, repositories, and infrastructure adapters, and
   should remain the main dependency target for HTTP-facing route code.
3. Each module's `domain/` package owns its domain models, invariants, and
   domain-level rules.
4. `infra/` and adapter packages own external integrations such as persistence,
   Source parser, vector stores, and other infrastructure dependencies.
5. backend runtime code should reach those external integrations through
   application-owned or infrastructure-owned boundaries rather than ad hoc
   imports from route code.

## Consequences

### Accepted consequences

- module controllers should depend on their owning `application/` packages
  rather than bypassing them with ad hoc orchestration.
- application-owned orchestration should stay explicit and testable.
- backend-specific implementation docs stay in backend-owned locations rather
  than in root shared docs.

### Follow-up implications

- new backend refactors should preserve `api -> application -> domain/infra`
  as the intended dependency direction
- future docs that explain local backend implementation details should prefer
  backend-owned locations rather than root shared docs unless they become
  cross-module authority

## Alternatives Considered

### Keep a shared application package

Rejected because a shared application package obscures module ownership and
encourages route code to bypass the owning use-case orchestration.
