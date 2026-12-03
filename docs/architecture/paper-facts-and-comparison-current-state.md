# Paper Facts And Comparison Current State

## Purpose

This note explains the maintained research hierarchy. `PaperExperiment` is the
primary paper-local scientific object. A SourceReference preserves the exact
origin of every accepted fact, and comparison records decide whether facts can
support a Finding.

## Current research chain

For a researcher asking whether platform preheating changes 316L elongation,
the chain is:

```text
Research Objective Work Item
  -> inspect exact Sources
  -> incremental PaperExperiment draft
  -> immutable PaperExperiment revision
  -> ObjectiveExperimentSelection
  -> ComparisonGroup when context is compatible
  -> Finding or scientific abstention
  -> Follow-up Plan
```

Sources may be distributed across Methods, a result table, captions, and prose.
Each PaperExperiment field retains its SourceReference. Facts from multiple
papers are never merged into one PaperExperiment. Cross-paper synthesis begins
only after fixed Objective selections establish compatible measurements.

## Model hierarchy

### Core research records

| Object | Responsibility | Persistence |
| --- | --- | --- |
| `ResearchObjective` | Owns one research question and scope | Objective repository and Work Item lineage |
| `PaperExperiment` | Reconstructs one paper-reported experiment | Immutable revision rows |
| `ObjectiveExperimentSelection` | Chooses one experiment outcome for an Objective | Immutable selection rows |
| `ComparisonGroup` | Groups compatible selections for one comparison | Immutable comparison-group rows |
| `Finding` | States one dimension-level conclusion or abstention | Immutable Finding rows |
| `ResearchPlan` | Describes a follow-up decision and proposed experiment | Immutable plan revisions |

`SourceObservation` and model drafts are execution-time inputs. They help form a
revision and are retained in checkpoints or audit metadata when needed. They are
not independent user-facing stages. SourceReferences are provenance values,
not a separate Objective result aggregate.

### Component values

`SampleVariant`, `ExperimentTestCondition`, `MeasurementResult`,
`ScientificAttribute`, `ScientificComparison`, and `ScientificContext` belong to
PaperExperiment or Finding records. They are typed because their invariants
matter. The UI should present them as parts of an experiment or conclusion.

## Comparison semantics

A baseline is a role inside a Source-supported comparison, not a standalone paper
entity. `ExperimentComparison` keeps baseline and target labels, changed
variables, reported outcome, comparability, and SourceReferences. A Selection
chooses whether that comparison answers the current Objective.

A ComparisonGroup records why selections are comparable, what was normalized,
and which limitations remain. It does not copy measurement values. Jointly
varied factors remain a joint effect. Missing or incompatible context remains
explicit and prevents a causal claim.

## Runtime and persistence boundaries

1. Document preparation exposes stable text, table, figure, block, and section
   Sources.
2. A Work Item fixes the document scope and starts a Research Agent Task.
3. The Agent reads exact Sources and accumulates a PaperExperiment draft in
   Operations and checkpoints.
4. Research Service resolves Source labels, assigns experiment identity and
   version, validates the draft, and persists the immutable revision.
5. Objective selection chooses the outcome or comparison that answers the
   question.
6. Comparison-group validation decides comparable, conditional, conflicting, or
   insufficient status.
7. Finding synthesis publishes a dimension-level conclusion or explicit
   abstention. A Follow-up Plan can then record the next experiment.

Agent Runtime owns Task status, Operation results, ModelCalls, checkpoints, and
SSE events. Research Service owns scientific identity, provenance, invariants,
and Work Item stage transitions. A completed Task is not itself a published
scientific result.

## Invariants

- A relevant Source is not automatically a scientific conclusion.
- A measurement is not comparable merely because it has a number.
- Facts from different papers cannot be bound into one PaperExperiment.
- Missing Methods or test context remains missing. It is never inferred from a
  result table.
- Baseline and target roles require Source-supported comparison.
- Technical failure is not scientific absence.
- Finding synthesis consumes fixed experiment selections, never raw model output
  or the latest mutable revision.
- A SourceReference can be projected into a reader citation or evidence card,
  but no separate Objective-scoped evidence lifecycle is created.

## Related docs

- [Research Work Item and Objective Contract](../contracts/research-objective-workspace-contract.md)
- [PaperExperiment Domain Contract](../../backend/docs/architecture/paper-experiment-domain-contract.md)
- [Research Work Item HTTP API](../../backend/docs/specs/research-work-item/api.md)
