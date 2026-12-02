# Research Work Item Contracts

This directory owns the target HTTP, persistence, and direct-task contracts for
the long-lived Research Work Item. A Work Item records the research scope,
current stage, stage handoffs, and associated Agent Tasks. Research Objective,
PaperExperiment, Finding, and Research Plan remain owned by the Research
module. Source-bound Evidence projections are read models over those records
and do not own a Work Item stage.

These documents describe the module-first contract. The runtime has a direct
Research Task path with Research Agent capabilities, while legacy PipelineRun
paths remain migration inputs. Conversation Tasks and Research Tasks use
separate Agent compositions and registries.

- [HTTP API](api.md) defines resource routes, actions, responses, and errors.
- [Data model](data-model.md) defines Work Item and stage-lineage tables.
- [Direct Task execution](task-execution.md) defines non-Conversation Agent Task
  identity, authorization, recovery, and result handoff.

Read the API first, then the data model, and finally the execution contract.
