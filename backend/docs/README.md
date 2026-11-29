# Backend Docs

This directory contains the maintained backend architecture, HTTP contract, and
operations documentation. Proposed work belongs in issues and pull requests,
not in a parallel plan-doc tree.

## Reading Order

1. [`architecture/overview.md`](architecture/overview.md) for ownership and the
   end-to-end research flow.
2. [`specs/api.md`](specs/api.md) for browser and Agent contract navigation and
   shared conventions.
3. [`architecture/persistence-model.md`](architecture/persistence-model.md) for
   identities, document ownership, and deletion behavior.
4. [`architecture/database.md`](architecture/database.md) for the schema
   catalog grouped by logic flow and module ownership.
5. [`runbooks/backend-ops.md`](runbooks/backend-ops.md) for local operation and
   verification.

## Module Contracts

- Model connections: [HTTP API](specs/model-connections/api.md) and
  [data model](specs/model-connections/data-model.md).
- Research: [Objective HTTP API](specs/research/objective-api.md) and
  [data model](specs/research/data-model.md).
- Research Work Item: [contract index](specs/research-work-item/README.md),
  including the Work Item API, stage-lineage data model, and direct Agent Task
  execution contract.
- Conversation and Agent: [contract index](specs/conversation-agent/README.md),
  including API, durable Task, tree, Feedback, and persistence contracts.
- Document V2: [contract index](specs/document/README.md), including storage, API, and preparation boundaries.

## Code-Owned Neighbors

- [`../application/source/README.md`](../application/source/README.md): current
  Document preparation.
- [`../application/core/README.md`](../application/core/README.md): Objective,
  Evidence, and Finding orchestration.
- [`../application/core/objectives/README.md`](../application/core/objectives/README.md):
  detailed Objective analysis behavior.
- [Conversation and Agent](specs/conversation-agent/README.md) describes the
  message path, Task execution, and approval boundaries.
- [`../infra/source/README.md`](../infra/source/README.md): parser boundary and
  Source artifacts.
- [`../infra/persistence/README.md`](../infra/persistence/README.md): repository
  ownership.

Shared product and cross-module contracts remain under repository root
[`docs/`](../../docs/README.md).
