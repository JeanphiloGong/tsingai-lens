# Model Connections

This module owns provider connection configuration and assignment.

- `controllers/` exposes the existing model catalog, administration, assignment,
  audit, and connectivity routes.
- `application/` handles credential encryption and connection probes.
- `repositories/` owns PostgreSQL queries and configuration projections.

Agent Core, Document, and Research consume assigned connection facts from this
module. Provider clients and credentials remain in `infra/llm/`, while ORM
mappings remain in `infra/persistence/postgres/models/`.
