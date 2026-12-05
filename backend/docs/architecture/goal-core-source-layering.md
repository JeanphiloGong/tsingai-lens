# Backend Research Layers

## Summary

Lens supports paper-first and question-first research through one traceable
Research flow. The layers are:

1. Goal brief and Work Item intake
2. Workspace and Document Source
3. Research discovery and paper facts
4. Objective comparison and expert decision
5. Published results and optional follow-up work

## Layer responsibilities

### Goal brief and Work Item intake

Captures the decision, document scope, current stage, and uncertainty. Intake
creates a `workspace_analysis` Work Item. Discovery can materialize several
Research Objectives and one `objective_research` child Work Item for each valid
candidate. Intake cannot claim a scientific result.

### Workspace and Document Source

A Workspace assembles papers. Each Document keeps current file metadata and
readiness. Preparation produces a format-neutral Source tree, Profile, and
lightweight Paper Map. Adding one paper does not rebuild prepared peers.

### Research discovery and paper facts

Discovery uses Profiles and Paper Maps for navigation, then reads exact Sources.
The Research Agent reconstructs a paper-local PaperExperiment revision and keeps
SourceReferences on every accepted fact. It does not create a separate evidence
stage or let a Paper Map become a scientific conclusion.

### Objective comparison and expert decision

An Objective Work Item selects experiment outcomes and forms a ComparisonGroup
only when context is compatible. Finding synthesis consumes these fixed
Selections and Groups. Insufficient or non-comparable material becomes an
explicit abstention with limitations. Follow-up Plan generation is an optional
downstream branch and is deferred after the current Finding endpoint.

### Derived views and follow-up

Workbench and export views consume Work Item state, PaperExperiment revisions,
Selections, ComparisonGroups, and Findings. A SourceReference can be rendered
as an evidence card, but no derived view creates another scientific identity.

## Two entry paths

Paper-first exploration:

```text
upload papers
  -> independently prepare papers
  -> admit a workspace_analysis Work Item
  -> run Discovery
  -> materialize objective_research Work Items
```

Question-first work:

```text
researcher question
  -> admit a workspace_analysis Work Item
  -> run Discovery or create an Objective in its timeline
  -> continue the objective_research Work Item
```

Both paths converge on the same Work Item, PaperExperiment, Selection,
ComparisonGroup, and Finding records.

## Invariants

- Relevance means a paper should be inspected. It does not prove an outcome.
- Paper Map relationships are proposal context, not scientific facts.
- Source, Profile, and Paper Map belong to one Document.
- A Research Task can read only the Work Item's intake scope.
- Every accepted PaperExperiment fact has a valid SourceReference.
- Explicit Source claims about jointly varied factors remain joint effects.
- Missing or incompatible conditions remain visible.
- Provider failure is technical failure, not scientific absence.
