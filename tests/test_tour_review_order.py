"""Preserve the tour's owning implementation when regenerating the review order."""

from scripts.n1_batches import dependency_map
from tests.test_review_batches import row


def test_reporting_branch_consumes_the_freeze_branch_tour_reset_until_landed():
    owner = row(1075, "R-04a")
    report = row(1122, "F-04d")
    parents = {item["headRefOid"]: [] for item in (report, owner)}
    assert dependency_map([report, owner], parents, {}) == {1075: set(), 1122: {1075}}
    assert dependency_map([report], parents, {}, landed={"R-04a"}) == {1122: set()}
