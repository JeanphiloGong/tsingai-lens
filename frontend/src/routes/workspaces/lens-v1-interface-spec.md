# Lens V1 Frontend Interface Spec

## Purpose

This document defines the maintained workspace-facing information architecture
for document preparation, Objective reads, Research Work Item execution and
fixed PaperExperiment result inspection.

## Workspace navigation

- /workspaces/[id] owns workspace files and preparation progress.
- /workspaces/[id]/documents owns paper and Source reading.
- /workspaces/[id]/objectives lists Objective summaries.
- /workspaces/[id]/objectives/[objective_id] reads Objective detail and a fixed
  experiment-analysis projection.
- /workspaces/[id]/graph is a secondary, read-only view of papers, Objectives,
  currently published Findings and their supporting experiments and sources.
- /workspaces/[id]/assistant owns Conversation Agent interaction.

The workspace navigation has no legacy Evidence Map, Finding review page or
Objective Analysis action.

## Reading the workspace graph

A researcher comparing two porosity measurements can reach the same table
through a paper section and through the measurements behind a published
Finding. The table has one node, but each citation keeps its own excerpt.
The [Workspace Graph API](../../../../backend/docs/specs/api.md#workspace-graph)
owns the directed edges, published evidence and source versions.

- Neighbor previews identify places to explore. Only returned edges connect
  nodes, even when the reader follows a citation backwards. A paper's direct
  paragraph must not appear to belong to an unrelated section.
- Collapsing a branch changes the view, not the evidence. Keep the table
  visible while another open path reaches it. Previewing a search match or
  hovering a node must not read details or change the selected Finding.
- Keep the reader's anchor and scale when paging. Keyboard and touch actions
  must work without hover or waiting for an animation to finish.
- A reading position is not an authorization grant. Recheck the workspace and
  its graph on return, discard an obsolete selection, and clear the view if
  access is denied. Keep unavailable excerpts without offering a source link.

## Objective reads

The Objective list reads the paginated Objective list endpoint. Each row shows
the question, material scope, variables, outcomes, source count and publication
version. The row links to Objective detail.

Objective detail reads the Objective detail endpoint. A published analysis
version is loaded through the fixed experiment-analysis endpoint. The page
renders Finding projections, PaperExperiment measurements, comparisons,
comparison groups and SourceReference links. Selecting a Finding filters the
supporting comparison rows through the same snapshot. Candidate Objectives show
their current metadata without starting an analysis.

## Research execution

Research execution starts from the Work Item Task API. The browser renders
committed task events and reloads the persisted Work Item timeline after
completion. It does not submit formal Research revision identities or create
Finding records.

## Source navigation

SourceReference values returned inside PaperExperiment fields identify the
document, preparation fingerprint, Source kind, Source identity and quote.
Opening a SourceReference navigates to the document reader with the exact Source
context.

## State and failure handling

- Objective list and detail reads show loading and error states.
- An absent published version shows an empty result state.
- A missing fixed analysis projection shows a retryable error.
- Task execution progress comes from persisted Work Item events.
- Document preparation progress comes from persisted Document Preparation state.

The browser contract remains same-origin and is implemented through the shared
request helpers in `frontend/src/routes/_shared`.
