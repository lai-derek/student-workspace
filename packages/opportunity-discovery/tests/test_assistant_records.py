"""How the Assistant's opportunity decisions are named on the run review page."""

import pytest

from opportunity_discovery.assistant_records import pick_label


@pytest.mark.parametrize(
    ("disposition", "board_state", "label"),
    [
        ("promote", "active", "AI opportunity pick"),
        # The official page didn't show the posting open, so the board holds the pick for research.
        ("promote", "research_needed", "AI opportunity pick, needs research"),
        ("defer", "research_needed", "AI opportunity deferral"),
    ],
)
def test_a_pick_is_named_a_pick_even_when_it_needs_research(disposition, board_state, label):
    assert pick_label(disposition, board_state) == label
