# Backend Domain Architecture

## Purpose

This document records the maintained backend boundaries. Code follows the
research process rather than a workspace-wide technical build graph.

## Domain map

### Source

Owns Workspace membership and one paper's preparation:

- create, read, and delete Workspaces;
- upload and list current Documents;
- prepare one Document into Source, Profile, and Paper Map;
- expose per-document preparation status and failure;
- provide exact Source content for verification.

### Research

Owns Work Items and scientific records:

- admit a fixed document scope and create a Work Item timeline;
- run Discovery and materialize Research Objectives;
- reconstruct source-grounded PaperExperiment revisions;
- select experiment outcomes and form ComparisonGroups;
- synthesize Findings or explicit scientific abstentions;
- expose the published Finding graph. Follow-up Plan revisions are a deferred
  optional branch and are not part of the current runtime.

SourceReference is provenance attached to the scientific record that uses it.
It is not an independent Objective-stage record.

### Agent Runtime

Owns Task execution, Operations, ModelCalls, checkpoints, tool results, and
streaming events. Conversation Agent and Research Agent use separate
registries. Agent Runtime does not decide whether a scientific result is
accepted.

### Conversation

Owns user-visible message paths and the Conversation Agent composition. A Work
Item timeline may use a Conversation for user messages, while Research Task
assistant output remains tied to its Task and Work Item identity.

## Package shape

```text
http_api/       shared HTTP authentication, responses, and exception handling
document/
  controllers/  Document, preparation, and Source reference routes
  application/  preparation and Source orchestration
workspace/
  controllers/  Workspace routes
  application/  Workspace lifecycle
research/
  controllers/  Objective, Work Item, and PaperExperiment HTTP boundaries
  application/  Discovery, task handoff, result validation
  discovery/    Paper Maps and candidate formation
  agent/        Research Agent registry and capabilities
  repositories/ Work Item and research associations
conversation/
  controllers/  Conversation and feedback routes
  agent/        Conversation Agent registry and capabilities
model_connections/
  controllers/  Provider connection and assignment routes
  application/  Configuration and connectivity operations
  repositories/ Provider configuration persistence
agent_training_data/
  controllers/  SFT candidate and export routes
  repositories/ Training-data persistence
agent_core/     shared Agent Runtime, Task, Operation, checkpoint, and events
infra/
  persistence/  PostgreSQL connections, ORM tables, transactions, file storage
```

## Boundary rules

- Controllers translate HTTP input and output. They do not assemble scientific
  state from repository internals.
- Workspace groups Documents but does not own scientific conclusions.
- Document preparation produces structural Source, Profile, and Paper Map data.
- Discovery and Research Tasks may inspect only Documents in the Work Item scope.
- A model proposes facts and judgments. Research Service owns identity,
  provenance, validation, persistence, and stage transitions.
- A Task completion event does not itself publish a Research revision.
- Technical retry state remains separate from scientific absence or uncertainty.
- No retired objective-scoped evidence API, repository, capability, or
  compatibility read path remains in the runtime.

## Related docs

- [`overview.md`](overview.md)
- [`persistence-model.md`](persistence-model.md)
- [`goal-core-source-layering.md`](goal-core-source-layering.md)
- [`../specs/api.md`](../specs/api.md)
- [`../specs/research-work-item/README.md`](../specs/research-work-item/README.md)
