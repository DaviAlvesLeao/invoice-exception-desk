from itertools import product

import pytest

from invoice_desk.domain.states import InvalidTransition, InvoiceState, advance

ALLOWED = {
    ("received", "extracting"),
    ("received", "failed"),
    ("extracting", "matching"),
    ("extracting", "needs_review"),
    ("extracting", "failed"),
    ("matching", "investigating"),
    ("matching", "needs_review"),
    ("matching", "failed"),
    ("investigating", "needs_review"),
    ("investigating", "failed"),
    ("needs_review", "reviewed"),
    ("needs_review", "matching"),
    ("failed", "extracting"),
    ("failed", "matching"),
    ("failed", "investigating"),
}


@pytest.mark.parametrize(("current", "target"), list(product(InvoiceState, repeat=2)))
def test_only_the_planned_transitions_are_allowed(current, target):
    if (current.value, target.value) in ALLOWED:
        assert advance(current, target) is target
    else:
        with pytest.raises(InvalidTransition, match=f"{current.value}.*{target.value}"):
            advance(current, target)
