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
- persist downstream Research Plan revisions.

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

### Goal

Owns initial research brief intake and downstream Research Plan commands. Intake
may create an empty Workspace, but it does not manufacture a scientific result.

## Package shape

```text
controllers/
  source/       Workspace, Document, preparation, Source reference
  core/         paper-experiment read projection
  goal/         intake and Research Plan
research/
  controllers/  Work Item HTTP boundary
  application/  Discovery, task handoff, result validation
  agent/        Research Agent registry and capabilities
  repositories/ Work Item and research associations
conversation/
  agent/        Conversation Agent registry and capabilities
agent_core/     shared Agent Runtime, Task, Operation, checkpoint, events
domain/
  core/         PaperExperiment, ComparisonGroup, Finding
  research/     Objective, Selection, Work Item state and stage transitions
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
