from research.application.paper_experiment_service import _draft_batches


def test_draft_batches_reads_successful_authoring_operation() -> None:
    batches = _draft_batches(
        {
            "operations": [
                {
                    "name": "propose_paper_experiment_draft",
                    "status": "succeeded",
                    "result": {
                        "data": {
                            "document_id": "paper-a",
                            "draft": {"experiments": []},
                            "experiments": [{"series_key": "series-1"}],
                            "source_labels": {
                                "S1": {
                                    "document_id": "paper-a",
                                    "source_fingerprint": "fp-1",
                                    "source_kind": "text_window",
                                    "source_ref": "methods-1",
                                    "quote": "The method.",
                                }
                            },
                        }
                    },
                }
            ]
        }
    )

    assert batches == (
        {
            "document_id": "paper-a",
            "draft": {"experiments": []},
            "experiments": [{"series_key": "series-1"}],
            "source_labels": {
                "S1": {
                    "document_id": "paper-a",
                    "source_fingerprint": "fp-1",
                    "source_kind": "text_window",
                    "source_ref": "methods-1",
                    "quote": "The method.",
                }
            },
        },
    )


def test_draft_batches_prefers_accumulated_checkpoint_drafts() -> None:
    batches = _draft_batches(
        {
            "paper_experiment_drafts": [
                {
                    "document_id": "paper-a",
                    "experiments": [{"series_key": "series-1"}],
                    "source_labels": {},
                }
            ],
            "operations": [],
        }
    )

    assert batches[0]["document_id"] == "paper-a"


def test_draft_batches_keeps_latest_round_for_each_document() -> None:
    checkpoint = {
        "operations": [
            {
                "name": "propose_paper_experiment_draft",
                "status": "succeeded",
                "result": {
                    "data": {
                        "document_id": "paper-a",
                        "draft": {},
                        "experiments": [{"series_key": "old"}],
                        "source_labels": {},
                    }
                },
            },
            {
                "name": "propose_paper_experiment_draft",
                "status": "succeeded",
                "result": {
                    "data": {
                        "document_id": "paper-a",
                        "draft": {},
                        "experiments": [{"series_key": "latest"}],
                        "source_labels": {},
                    }
                },
            },
        ]
    }

    batches = _draft_batches(checkpoint)

    assert len(batches) == 1
    assert batches[0]["experiments"] == [{"series_key": "latest"}]
