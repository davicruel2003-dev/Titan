from app.service import _paper_entry_allowed


def test_paper_entry_allows_certified_asset():
    assert _paper_entry_allowed({"approved": True}) is True


def test_paper_entry_allows_explicit_unlocked_paper_mode():
    assert _paper_entry_allowed({"approved": False, "unlocked_paper_mode": True}) is True


def test_paper_entry_rejects_unapproved_without_unlocked_mode():
    assert _paper_entry_allowed({"approved": False, "unlocked_paper_mode": False}) is False
