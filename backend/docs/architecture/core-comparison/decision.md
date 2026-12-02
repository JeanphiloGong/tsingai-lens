# Retired Core Comparison Decision

## Summary

This page records why the old comparison-semantic substrate is no longer a
Lens v1 product surface.

The maintained research-results rule is:

`Source -> PaperExperimentRevision -> ObjectiveExperimentSelection -> ComparisonGroup -> Finding`

The retired comparison rows, comparable results, workspace overlays, Evidence
cards, Materials, and Graph projections cannot become a parallel conclusion
identity.

## Accepted Boundaries

- Source owns parsed paper content and exact locators.
- Objective analysis owns scientific comparison and uncertainty.
- Finding owns the published conclusion.
- PaperExperiment owns versioned SourceReference support and Source traceback.
- Evidence is a read projection over those SourceReferences, not a separate
  Work Item result stage.
- Legacy comparison records are removed rather than retained as a second
  persistence model.

## Current Scientific Objects

- `PaperExperimentRevision` records one versioned, Source-grounded experiment
  reported by a paper and can be reused by multiple Objectives.
- `ObjectiveExperimentSelection` records the outcome and measurements or
  comparisons chosen for one Objective analysis version.
- `ComparisonGroup` records cross-experiment comparability and limitations.
- `ScientificComparison` records a grounded within-paper comparison and its
  limits as a shared value inside Source observations and formal Evidence.
- `Finding` records the published cross-paper conclusion and its uncertainty.

Published Finding, Selection, ComparisonGroup, and PaperExperiment records are
the evaluation and export inputs. They do not depend on a comparison row,
comparable result, workspace overlay, or material-first reassessment policy.

## Ownership Rules

- no comparison repository or compatibility read remains
- current HTTP resources are defined only by
  [`../../specs/api.md`](../../specs/api.md)

## Guardrails

- no compatibility route for retired comparison resources
- no hidden Finding reconstruction in exports or browser clients
- no material-first comparison substrate or compatibility layer

Earlier field-level boundaries remain available in Git history when needed for
offline data archaeology.

## Related Docs

- [`current-state.md`](current-state.md)
- [`../../specs/api.md`](../../specs/api.md)
- [`../overview.md`](../overview.md)
- [`../goal-core-source-layering.md`](../goal-core-source-layering.md)
