# Shared HTTP API Boundary

This package owns HTTP-only adapters shared by module route packages.

- `authentication.py` resolves the authenticated user from the identity session
  cookie and exposes FastAPI dependencies.
- `response.py` defines the public JSON response envelope.
- `exception_handlers.py` maps application and framework failures to the public
  HTTP error contract.

Business routes remain in their owning modules. Identity transport remains in
`infra/identity/`.
