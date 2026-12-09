from __future__ import annotations

import pytest

from exceptions import RequestInvalidException
from research.application.results.selection_materialization_service import (
    _materialization_input,
    _stable_selection_id,
)


def _checkpoint() -> dict[str, object]:
    return {
        "research_state": {
            "objective_snapshot": {"analysis_version": 3},
            "paper_experiment_revisions": [
                {"experiment_key": "experiment-1", "revision_id": 42},
            ],
        }
    }


def test_materialization_input_reads_snapshot_and_local_revision_mapping() -> None:
    result = _materialization_input(_checkpoint())

    assert result.analysis_version == 3
    assert result.revision_ids_by_key == {"experiment-1": 42}


def test_materialization_input_rejects_duplicate_local_keys() -> None:
    checkpoint = _checkpoint()
    checkpoint["research_state"]["paper_experiment_revisions"].append(
        {"experiment_key": "experiment-1", "revision_id": 43}
    )

    with pytest.raises(RequestInvalidException):
        _materialization_input(checkpoint)


def test_selection_identity_ignores_reference_order() -> None:
    first = _stable_selection_id(
        workspace_id="workspace-1",
        objective_id="objective-1",
        analysis_version=3,
        experiment_id="experiment-1",
        experiment_version=2,
        outcome="elongation",
        measurement_keys=("m-2", "m-1"),
        comparison_keys=("c-1",),
    )
    second = _stable_selection_id(
        workspace_id="workspace-1",
        objective_id="objective-1",
        analysis_version=3,
        experiment_id="experiment-1",
        experiment_version=2,
        outcome="elongation",
        measurement_keys=("m-1", "m-2"),
        comparison_keys=("c-1",),
    )

    assert first == second
