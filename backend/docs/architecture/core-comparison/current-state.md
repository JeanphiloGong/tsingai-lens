# Retired Core Comparison Current State

## Summary

The retired material-first comparison substrate has been removed. Comparable
results, workspace overlays, row projections, and their assembly and
assessment helpers are not maintained runtime, evaluation, or browser
resources.

The maintained research-results chain is:

`Source -> PaperExperimentRevision -> ObjectiveExperimentSelection -> ComparisonGroup -> Finding`

New Work Item execution stores SourceReference inside PaperExperiment and
exposes source-backed observations through the experiment analysis projection.

## Retired Artifact Chain

### Semantic Truth

- `comparable_results`
  Former reusable normalized comparison records.

### Scope Truth

- `workspace_comparable_results`
  Former Workspace overlays over comparable results.

### Deterministic Projection

- `comparison_rows`
  Former deterministic row projection.

## Product Read Path

The frontend comparison overview reads Objectives and their published Findings.
Finding review reads versioned Findings and their Selection, ComparisonGroup,
and PaperExperiment references. SourceReference locators open the document
reader. No comparison-row, comparable-result, comparison-semantics, or graph
endpoint is registered.

## Current Ownership In Code

Objective analysis owns comparison through PaperExperiment selections and
ComparisonGroups. `ScientificComparison` remains a shared value object for a
grounded within-paper comparison, while `Finding` synthesizes agreement,
conflict, and limits across fixed selections. There is no comparison repository,
comparison-row fallback substrate, or separate Evidence execution stage.

## Current Contract Notes

- public API authority is [`../../specs/api.md`](../../specs/api.md)
- readiness is per Document; selected ready Documents feed Objective discovery
  and analysis
- comparison records are not task artifacts or browser readiness signals

## Remaining Guardrails

- do not reintroduce retired product routes or browser clients
- do not rebuild Findings from comparison records
- keep evaluation snapshots tied to published Objective Findings and Evidence

## Related Docs

- [`decision.md`](decision.md)
- [`../../specs/api.md`](../../specs/api.md)
- [`../overview.md`](../overview.md)
