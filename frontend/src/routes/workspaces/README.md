# Workspace Routes

The workspace route family owns document preparation, Objective discovery reads,
Research Work Item timelines, and fixed-version PaperExperiment and Finding
result reads.

## Active routes

- /workspaces/{workspace_id} shows workspace documents, preparation progress, and
  the link to Objective summaries. The document list supplies readiness. Only
  active preparations and papers with failed or partial preparation need
  individual detail reads. The overview checks the profile list before offering
  new question formation. Papers without a current profile remain readable and
  can be prepared individually by an explicit action. Existing Objectives and
  published results remain accessible independently of this check.
- /workspaces/{workspace_id}/documents supports profile search and browsing
  readable papers by filename. When the server reports `document_profiles_not_ready`,
  the page opens the filename list automatically. A failed or running refresh
  retains the reader link when a saved Source fingerprint exists. Stored uploads
  and first-time parsing failures stay out of this list. Opening a paper never
  creates a profile or changes preparation status. Other failures retain their retry action.
- /workspaces/{workspace_id}/objectives reads Objective summaries from the
  workspace Objective endpoint.
- /workspaces/{workspace_id}/objectives/{objective_id} reads Objective detail,
  the completed review and the published result by their fixed versions. Each
  version can be exported as JSON or CSV. Observations, gaps and comparisons
  retain their paper references and quotes when the preparation changes.
- /workspaces/{workspace_id}/assistant owns Conversation Agent interaction.
- /workspaces/{workspace_id}/graph provides a read-only Svelte Flow view of the
  current published evidence graph. It consumes the Workspace Graph API,
  expands neighbors on demand, and opens node details without creating graph
  records or modifying research facts.

The Objective list and detail routes show the current linked Research Work Item when one exists. Each click handles one stage. A rejected Selection can be rechecked against the original Task or replaced by an explicit retry. The browser can start a new stage, reconnect to an accepted or running Task, revalidate a completed draft, or retry a failed or Research-rejected attempt. It never writes Findings directly, chooses a Work Item ID from an Objective ID, or submits a second Task for an existing active attempt. Published results remain fixed-version reads from the analysis snapshot.

The Graph route starts at the Workspace node. Select a node to read its details.
Each expandable node shows a count button before selection. The number excludes
the node it was reached from. Click the number to open that branch, minus to
collapse it, or double-click the node to toggle it. A complete two-hop graph
read supplies counts for siblings without displaying the extra nodes or edges.
If it is truncated, only visible siblings with unknown counts need detail reads.
Nodes with no further connections have no button. Reopening restores
the loaded group without fetching another page. The detail panel owns Load more,
direction and relationship filters. Expansion pans to new neighbors without
changing the zoom. Drag or scroll to pan, pinch
or use the zoom controls to change scale. Fit to view shows the overview;
the locate control restores the selected node at 100%. Browse loaded neighbors
in groups of five. Collapsing a branch retains nodes reached from another
open branch. Hover highlights direct connections without reading details.
Reduced motion removes branch movement without disabling selection.

The inspector lists related nodes before expansion options. A preview uses
the matching edge, loading the first page in both directions if needed.
Previous and next revisit selections on this page. Returning within the same
workspace layout replays at most twelve successful reads against a fresh root;
refreshing the graph discards that position. Only workspace and paper details
can be reused locally for up to fifteen seconds, never across route entries.

Search previews visible matches locally. Use the arrows to cycle and Enter to
select a result. Evidence-chain mode uses only the selected Finding's published
edge IDs, even when different Findings cite the same table. This route does not
restore the retired Evidence Map or Objective review workflows.
