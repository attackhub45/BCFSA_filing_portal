"""Unit tests for the pure business rules (no web, no storage)."""
import pytest

from portal import rules
from portal.security import hash_password, verify_password

FIELDS = rules.DEFAULT_FIELDS


def values(**overrides):
    base = {"entity": "Alder Trust Co.", "period": "2026-06-30", "revenue": 1_200_000, "expenses": 900_000,
            "netReported": 300_000, "clients": 4200, "complaintsRec": 40, "complaintsRes": 38,
            "contact": "compliance@alder.example"}
    base.update(overrides)
    return base


def test_complete_consistent_return_has_no_hard_errors():
    assert rules.hard_errors(values(), FIELDS) == []


def test_net_income_must_reconcile():
    errs = rules.hard_errors(values(netReported=250_000), FIELDS)
    assert "Net income reported must equal revenue minus expenses." in errs


def test_complaints_resolved_cannot_exceed_received():
    errs = rules.hard_errors(values(complaintsRes=50, complaintsRec=40), FIELDS)
    assert "Complaints resolved cannot exceed complaints received." in errs


def test_required_fields_checked_only_when_full():
    partial = {"revenue": 1, "expenses": 1, "netReported": 0}
    assert any("is required" in e for e in rules.hard_errors(partial, FIELDS, full=True))
    assert rules.hard_errors(partial, FIELDS, full=False) == []


def test_flags_do_not_appear_for_a_normal_return():
    assert rules.run_flags(values(), None, "") == []


def test_complaint_rate_flag_above_two_percent():
    flags = rules.run_flags(values(clients=2100, complaintsRec=61), None, "")
    assert [f["id"] for f in flags] == ["complaint-rate"]


def test_revenue_jump_flag_above_forty_percent():
    prev = values(revenue=1_000_000, expenses=800_000, netReported=200_000)
    flags = rules.run_flags(values(revenue=1_500_000, expenses=1_100_000, netReported=400_000), prev, "Q1 2026")
    assert "rev-jump" in [f["id"] for f in flags]


def test_expense_ratio_flag_outside_band():
    flags = rules.run_flags(values(revenue=1_000_000, expenses=990_000, netReported=10_000), None, "")
    assert "expense-ratio" in [f["id"] for f in flags]


def test_fast_track_eligible_when_within_band_and_no_flags():
    prev = values(revenue=1_200_000, expenses=900_000, clients=4200, complaintsRec=40)
    cur = values(revenue=1_250_000, expenses=930_000, clients=4000, complaintsRec=45, complaintsRes=44)
    ft = rules.fast_track(cur, [], prev, filing_seq=108)
    assert ft["eligible"] and not ft["sample"]
    assert rules.lane_of(ft) == "fast"


def test_fast_track_blocked_by_an_outlier_figure():
    prev = values(clients=4200)
    cur = values(clients=2100)  # complaints figures unchanged, so only clients is outside the band
    ft = rules.fast_track(cur, [], prev, filing_seq=108)
    assert not ft["eligible"]
    assert [c["key"] for c in ft["changes"]] == ["clients"]
    assert rules.lane_of(ft) == "full"


def test_fast_track_blocked_by_flags_and_contact_change():
    prev = values()
    ft = rules.fast_track(values(contact="new@alder.example"), [{"id": "complaint-rate"}], prev, filing_seq=101)
    assert not ft["eligible"]
    assert ft["contact_changed"] and ft["has_flags"]


def test_fast_track_needs_an_approved_return_to_compare():
    ft = rules.fast_track(values(), [], None, filing_seq=101)
    assert not ft["eligible"] and ft["no_history"]


def test_every_tenth_eligible_return_is_sampled():
    prev = values()
    ft = rules.fast_track(values(), [], prev, filing_seq=110)
    assert ft["eligible"] and ft["sample"]
    assert rules.lane_of(ft) == "full"


def test_diff_keys_lists_changed_fields():
    assert rules.diff_keys(values(), values(clients=2400, complaintsRec=59)) == ["clients", "complaintsRec"]


def test_password_hash_round_trip():
    salt, digest = hash_password("Correct-Horse-1")
    assert verify_password("Correct-Horse-1", salt, digest)
    assert not verify_password("wrong-password", salt, digest)


@pytest.mark.parametrize("text,expected", [("Demo-Admin-1", True), ("x", False)])
def test_password_verification_parametrised(text, expected):
    salt, digest = hash_password("Demo-Admin-1")
    assert verify_password(text, salt, digest) is expected
