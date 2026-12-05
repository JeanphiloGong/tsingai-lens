# Research Work Item Contracts

This directory owns the target HTTP, persistence, and direct-task contracts for
the long-lived Research Work Item. A Work Item records the research scope,
current stage, stage handoffs, and associated Agent Tasks. Research Objective,
PaperExperiment, Selection, ComparisonGroup, and Finding remain owned by the
Research module. Follow-up Plan is a deferred optional branch. SourceReference stays attached to those records
as provenance and does not own a Work Item stage.

These documents describe the module-first contract. The runtime has a direct
Research Task path with Research Agent capabilities. Conversation Tasks and
Research Tasks use separate Agent compositions and registries.

- [HTTP API](api.md) defines resource routes, actions, responses, and errors.
- [Data model](data-model.md) defines Work Item and stage-lineage tables.
- [Direct Task execution](task-execution.md) defines non-Conversation Agent Task
  identity, authorization, recovery, and result handoff.

Read the API first, then the data model, and finally the execution contract.
