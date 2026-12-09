# Workspace Routes

The workspace route family owns document preparation, Objective discovery reads,
Research Work Item timelines, and fixed-version PaperExperiment and Finding
result reads.

## Active routes

- /workspaces/{workspace_id} shows workspace documents, preparation progress, and
  the link to Objective summaries.
- /workspaces/{workspace_id}/objectives reads Objective summaries from the
  workspace Objective endpoint.
- /workspaces/{workspace_id}/objectives/{objective_id} reads Objective detail
  and, when a published version exists, the fixed experiment-analysis
  projection.
- /workspaces/{workspace_id}/assistant owns Conversation Agent interaction.

Objective pages are read-oriented. They render Finding projections embedded in
the fixed analysis snapshot. They do not start an Objective analysis, write or
review Findings, load a separate evidence graph, or submit review decisions.
Research execution begins through the Research Work Item Task API and its event
stream. PaperExperiment SourceReference values and Finding support views are
rendered from the fixed analysis projection.

The Graph route and old Objective review surfaces were removed with the retired
backend contracts. Workspace navigation keeps the active document, Objective,
assistant, and Work Item entry points.
