# Objective Analysis

This package answers one confirmed research question using the paper Sources
that were prepared for that question. A relevant Source is a reason to inspect
the paper; it is not Evidence until its reported content and attribution have
been checked. Technical failure is not a scientific conclusion.

## Runtime Chain

The automatic path follows the order in which a researcher would work. A model
does not own the database graph or the final scientific status.

```text
confirmed Objective + prepared Documents
  -> screen Sources for recall
  -> route bounded Source inspection work
  -> reuse sufficient current fixed revisions, or extract PaperExperiment Draft content
  -> reconcile boundaries and local references in the service
  -> resolve Source labels and binding states
  -> write an immutable PaperExperiment revision
  -> create an ObjectiveExperimentSelection only for a ready slice
  -> optionally synthesize a cross-paper ComparisonGroup and Finding
```

`PaperExperimentDraft` is a candidate content graph. It may contain broad or
unknown sample/test facts, local keys, Source labels, and unresolved issues.
That is useful archive content, but it is not an exact binding. The service
must preserve the value and mark the affected measurement or revision
`partial`/`uncertain`; it must not infer a sample or test from a generic label.
Only a ready, source-grounded selection can enter Finding synthesis.

## Responsibilities

| Stage | Owning code | Input -> output | Model calls | Durable writes |
|---|---|---|---|---|
| Screen | `source_screening.screen_sources` | Objective and paper Sources -> transient frames | Bounded | None |
| Route | `evidence_routing.route_sources` | Frames and Source tree -> deterministic inspection routes | None | None |
| Reuse | `paper_experiment_reuse.reusable_paper_experiments` | All latest paper experiments and current routed Sources -> fixed revisions, or fresh extraction | None | None |
| Extract | `PaperExperimentExtractor.extract` in [`paper_experiment_extraction.py`](paper_experiment_extraction.py) | Routed Source bundle -> `PaperExperimentModelOutput`/Draft | Bounded extraction and targeted retries | None |
| Prepare | `prepare_model_output` in [`backend/research/application/results/paper_experiment_contract.py`](../../../../research/application/results/paper_experiment_contract.py) | Raw response -> validated local keys, source-label use, candidate direction and audit issues | None | None |
| Reconcile | `reconcile_model_output` | Candidate scopes -> service-owned accepted scopes | None | None |
| Bind | `bind_model_output` | Reconciled Draft -> formal Source references and `PaperExperimentRevision` | None | None |
| Write/select | `experiment_analysis_writer.write_experiment_analysis` | Revisions -> immutable revisions and Objective selections | None | Revisions and selections |
| Synthesize | `research/application/results/experiment_finding_synthesis.py` | Ready selections -> optional groups and Findings | Optional assertion annotation | Groups/Findings |
| Project | `experiment_projection` functions | Fixed experiment graph -> existing Objective/Evidence/Finding read values | None | None |

`source_extraction.py` supplies Source payload and context helpers used by
screening, routing, and experiment bundle construction. Its legacy
`extract_and_validate_source_facts` orchestrator has no production caller; the
active service uses `build_bundle_from_routes` and `PaperExperimentExtractor`.
The dormant orchestrator is retained pending a separate deletion task; do not
add new callers. None of these payload helpers allocates experiment identities.
The old `paper_experiment.py` assembly and revision-converter path is retired.

Raw response parsing owns field formats. Preparation and binding consume those
parsed values directly; repository reads reconstruct the stored facts without
cleaning identifiers, dropping records, or changing numeric values. Domain
objects retain scientific relationships and version rules. Source-local
response validation uses those same domain rules inside the existing model
repair loop, so an invalid attribution is rejected before persistence.

Scientific reads choose their owner from the saved completed analysis version.
All `experiment_graph` analyses use the experiment projection, including authored
versions that publish fixed selections. Authored and historical snapshots with
other record sources retain their saved scientific records. A missing or unfinished
analysis is rejected before record selection. Projection module availability is
not a storage-source flag, and a view that already loaded its analysis reuses
that source decision rather than rereading the same metadata. Both sources return
existing Finding, ObjectiveEvidence and PaperContribution values; internal readers
use their fields directly. Experiment display statuses and reasons retain the
established client vocabulary in the concrete read views. Evaluation snapshots
use the same domain identities, so a single-paper Finding keeps its document ID.
Experiment-backed Findings retain the synthesis established from their fixed
selections, including conflicting or condition-dependent results. Projected
paper links support navigation; they do not replace comparison-level synthesis
with the Evidence-backed paper-count rule. Evidence-backed Findings continue to
validate synthesis against their paper contributions.

## Candidate Contract and Scientific Gates

The model receives service-created `Sxxx` labels, not database IDs. Its output
contains only:

- one or more bounded Drafts with response-local `series_key`, `variant_key`,
  `test_key`, `measurement_key`, and `comparison_key` values;
- reported sample/condition/test/result content and candidate local edges;
- the supplied Source labels used by each fact or binding edge; and
- unresolved boundary, conflict, or attribution issues.

The extraction prompt shows the complete comparison contract: both declared
variant keys, both measurement-key lists, the outcome, changed factors, and
Source labels. A supported comparison must close over those reported results;
when either side is missing, the model retains the gap and returns no comparison.
Reported interpretations likewise declare their statement, kind and Sources.

The model must not emit formal IDs, workspace/objective ownership, revision
numbers, `SourceReference` records, or final `binding_status`, `direction`,
`basis`, or attribution decisions. The service supplies those values after
validation. A model-provided `identity_specificity=exact` or
`protocol_completeness=complete` is advisory and cannot promote a broad label.

`protocol_completeness` and `missing_parameters` record how much protocol
coverage the Source provides. `partial` or `unknown` coverage alone does not
block an Objective Selection. A measurement still needs a concrete sample and
test identity, Source-backed variant and test binding edges, and an explicit
`outcome_scope` (when present) that includes the reported outcome. Missing
protocol details remain visible as a limitation on the resulting Finding.

The gates are intentionally separate:

1. **Content gate:** a reported result has a value/text and a reviewable Source.
2. **Binding gate:** the result has a source-backed sample edge and test edge;
   the sample identity is concrete and the test protocol is applicable.
3. **Boundary gate:** an independent experiment split has positive
   Source-backed evidence. A section, table, outcome, or model response order
   is not a split by itself. Overlapping scopes are retained as views of a
   parent, not silently promoted to new experiments.
4. **Conflict gate:** competing reports remain separate measurements with an
   unresolved issue. The service never chooses a value merely because it was
   returned first.
5. **Objective gate:** only measurements/comparisons needed by the current
   Objective and satisfying the preceding gates create a Selection.

Paper-native identifiers are content, not Lens identities. To keep the Draft
contract usable across research fields, names such as `stimulus_id` or
`condition_id` may be preserved only inside an explicit
`population_scope.reported_identifiers` or
`measurement_scope.reported_identifiers` map. Lens-owned identities and every
other `*_id`/`*_ids` field remain prohibited outside those maps; the service
still allocates all formal IDs after the source and boundary gates.

Failure at a gate is visible. The revision can retain an auditable partial
archive, and an exact source-bound subset may still create a Selection and
Finding; the blocked measurements remain out of that slice. A provider or
parser failure is recorded as a technical failure and is retryable; it is never
converted into scientific absence.

Automatic extraction declares experiment `label`/`scope_description` and
test-condition fields in the provider schema. Each declared test candidate
requires a non-empty response-local `test_key`; this key does not certify
concrete scientific identity. A measurement's `test_key` may still be null
when the Source does not establish its test binding. Reported operating values
belong in test `parameters`, while absent conditions remain explicit gaps.

Schema and content-contract rejection reasons enter the next bounded repair
request. If every attempt is rejected and no valid Draft or scientific empty
response was obtained, extraction returns `technical_failure`. The document
coverage records `extraction_failed`; when all relevant papers fail this way,
the existing analysis failure path prevents successful publication. A valid
empty response remains scientific abstention, and valid incomplete content
remains a partial archive. Zero Findings alone is therefore not a failure.

## Handling Known Extraction Failures

Live extraction has exposed three distinct problems, and they require different
responses:

| Observation | Correct response |
|---|---|
| `sample`/`condition`/`test` is too broad to bind a result | Keep the reported value and Source; add candidate keys or an unresolved issue; set the binding to partial/uncertain. Read the specific Methods row, caption, or footnote before retrying. |
| `boundary-first` creates too many experiments | Treat boundary proposals as advisory. Do not allocate identity from a section/table boundary. Reconcile only explicit parent scopes, selected strata with a matching selector, or physical splits with positive Source evidence. |
| `fact-first`/`hybrid` merge independent work or drop conflicts | Merge only same-local-key complementary facts with overlapping Source lineage and no conflicting scalar report. Preserve conflicting values as separate measurements and run a targeted follow-up for the missing relation. |

The next attempt is therefore a bounded repair request, not an unconstrained
second reading of the paper. It names the missing binding edge, boundary
evidence, conflicting Source pair, or omitted result rows. If the repair cannot
close that item, keep the revision partial and stop; do not fill it from general
knowledge or from another paper.

## Tests and Verification

See [Objective Analysis Verification](../../../../tests/objective-analysis-verification.md)
for the end-to-end scenario and commands. Focused regression tests are:

- `tests/unit/application/test_paper_experiment_extraction.py`
- `tests/unit/application/test_paper_experiment_authoring_contract.py`
- `tests/unit/research/test_experiment_analysis_writer.py` (Research Results writer)
- `tests/unit/application/test_experiment_projection.py`
- `tests/unit/application/test_objective_analysis_service.py`

The live benchmark is evidence about a particular model, prompt, Source bundle,
and endpoint. Report raw model recall separately from deterministic
canonicalization. A JSON response or a high measurement count is not a pass:
boundary precision/recall, result-level Source traceability, conflict recall,
and exact binding must be checked before claiming strict analysis.

## Changing This Module

Change the owner of the failed decision and its focused regression test. For
Source layout, start with `table_repair.py`; for fact acceptance or binding,
start with `source_validation.py` or
`backend/research/application/results/paper_experiment_contract.py`; for
boundary reconciliation, start with the contract and writer tests; for
cross-paper eligibility, start with
`backend/research/application/results/experiment_finding_synthesis.py`.

Do not add a second fact ledger, a compatibility wrapper, or a new public API to
hide an extraction failure. Preserve descriptive, associative, unresolved, and
non-comparable outcomes, and remove obsolete assembly/converter references when
the owning implementation changes.
