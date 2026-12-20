from __future__ import annotations

from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas import OptimizerRunInput, OptimizerSelectionInput


def test_fresh_request_rejects_prototype_sizing_fields() -> None:
    with pytest.raises(ValidationError, match="Extra inputs"):
        OptimizerRunInput.model_validate(
            {
                "request_id": str(uuid4()),
                "max_total_orders_per_batch": 12,
            }
        )


def test_selection_requires_explicit_unique_intent_without_arbitrary_length_cutoff() -> None:
    payload = {"request_id": str(uuid4()), "basket_revision": 1}
    with pytest.raises(ValidationError, match="selected_group_ids"):
        OptimizerSelectionInput.model_validate(payload)
    with pytest.raises(ValidationError, match="duplicates"):
        OptimizerSelectionInput.model_validate({**payload, "selected_group_ids": ["same", "same"]})
    groups = list(map(str, range(101)))
    assert (
        OptimizerSelectionInput.model_validate(
            {**payload, "selected_group_ids": groups}
        ).selected_group_ids
        == groups
    )
    assert (
        OptimizerSelectionInput.model_validate(
            {**payload, "selected_group_ids": []}
        ).selected_group_ids
        == []
    )
