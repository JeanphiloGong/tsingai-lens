# Research Objectives

This package prepares paper inputs for Objective discovery and binds researcher-
or Agent-authored PaperExperiment drafts to their original Sources.

- `objective_input_service.py` resolves prepared Documents and their fingerprints.
- `discovery/paper_understanding/` builds paper maps for research question formation.
- `paper_experiment_authoring_service.py` validates each submitted Source label
  against the selected Document and fingerprint before writing an experiment revision.

Research owns Objective discovery, Work Item execution and fixed-version experiment
queries. A researcher can retrieve the selected measurement, the experiment version
and the original Source through the experiment-analysis endpoint.

[Research Objective API](../../../docs/specs/research/objective-api.md) ·
[Research Work Item contracts](../../../docs/specs/research-work-item/README.md)
