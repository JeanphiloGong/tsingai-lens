# Research Work Item Contracts

This directory owns the target HTTP, persistence, and direct-task contracts for
the long-lived Research Work Item. A Work Item records the research scope,
current stage, stage handoffs, and associated Agent Tasks. Research Objective,
PaperExperiment, Evidence, Finding, and Research Plan remain owned by the
Research module.

These documents describe the target module-first contract. The current runtime
still has Conversation-only Agent Tasks and legacy PipelineRun paths. Those
implementations are migration inputs and are not evidence that the target
direct-task contract is already available.

- [HTTP API](api.md) defines resource routes, actions, responses, and errors.
- [Data model](data-model.md) defines Work Item and stage-lineage tables.
- [Direct Task execution](task-execution.md) defines non-Conversation Agent Task
  identity, authorization, recovery, and result handoff.

Read the API first, then the data model, and finally the execution contract.
