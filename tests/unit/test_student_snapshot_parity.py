"""Request-time student features through the API and ready-input boundaries."""
import math

import pandas as pd
import pytest

from src.api.adapters.student import adapt_student
from src.api.settings import ApiSettings
from src.features.build_temporal_features import observed_gap_by_target
from src.recommendation.inputs import normalize_student_payload
from tests.synthetic_api import sample_request


def student_snapshot(request):
    result = adapt_student(request, settings=ApiSettings())
    assert not result.errors, result.public()
    return result, result.normalized


def ready_student(snapshot):
    identity = {key: snapshot[key] for key in ("student_id", "degree_id", "part_id")}
    return normalize_student_payload(snapshot, **identity)


@pytest.mark.parametrize("target_courses", ["0", "6"])
def test_archived_model_gap_uses_the_last_prior_enrolled_semester(target_courses):
    request = sample_request()
    data = request["student_api_response"]["data"]
    data["studentSummaryInfo"][0].update(PART_ID="20241", SEMESTER_REG_COURSES="2")
    data["studentSummaryInfo"][1].update(PART_ID="20242", SEMESTER_REG_COURSES="0")
    data["studentDegreeInfo"]["SEMESTER_REG_COURSES"] = target_courses

    result = adapt_student(request, settings=ApiSettings(), gap_at_target=True)
    assert not result.errors
    assert result.normalized["observed_gap_semesters"] == 1
    assert student_snapshot(request)[1]["observed_gap_semesters"] == 0


@pytest.mark.parametrize(("keep_earliest", "trend"), [(True, 0.5), (False, None)])
def test_snapshot_trend_and_readiness_preserve_boundary_missing_values(keep_earliest, trend):
    request = sample_request()
    if not keep_earliest:
        request["student_api_response"]["data"]["studentSummaryInfo"].pop(0)

    diagnostic, snapshot = student_snapshot(request)
    ready = ready_student(snapshot)
    assert snapshot["part_semester"] == ready["part_semester"] == 1
    assert snapshot["gpa_trend_missing"] == ready["gpa_trend_missing"] == int(trend is None)
    readiness = diagnostic.summary["field_readiness"]
    if trend is None:
        assert snapshot["gpa_trend_delta"] is None
        assert math.isnan(ready["gpa_trend_delta"])
        assert readiness["gpa_trend_delta"] == "unavailable"
        assert "gpa_prev_2" in diagnostic.unavailable_fields
    else:
        assert snapshot["gpa_trend_delta"] == ready["gpa_trend_delta"] == pytest.approx(trend)
        assert readiness["gpa_trend_delta"] == "ready"


@pytest.mark.parametrize(("courses", "credits"), [("0", "0"), (None, "18"), (None, "0")])
def test_observed_gap_accumulates_through_history_independently_of_target(courses, credits):
    request = sample_request()
    data = request["student_api_response"]["data"]
    data["studentDegreeInfo"].update(SEMESTER_REG_COURSES=courses, SEMESTER_REG_CREDITS=credits)
    template = data["studentSummaryInfo"][0]
    data["studentSummaryInfo"] = [
        dict(template, STUDENT_STATUS_ID=f"status-{part}", PART_ID=str(part),
             SEMESTER_REG_COURSES="0" if part == 20242 else "2")
        for part in [20242, 20233, 20221, 20231]
    ]

    diagnostic, snapshot = student_snapshot(request)
    # The absent regular terms are 20222, 20232 and 20241. A row with zero
    # courses still describes an observed term, and optional 20223 is omitted.
    assert snapshot["observed_gap_semesters"] == 3
    assert "observed_gap_semesters" not in diagnostic.unavailable_fields
    assert diagnostic.summary["field_readiness"]["observed_gap_semesters"] == "ready"
    identity = [request["student_id"], request["degree_id"]]
    target = (*identity, request["part_id"])
    offline = pd.DataFrame(
        [[*identity, int(row["PART_ID"])] for row in data["studentSummaryInfo"]]
        + [list(target), [*identity, 20261], [identity[0], "other-degree", 20222]],
        columns=["student_id", "degree_id", "part_id"],
    )
    assert observed_gap_by_target(offline).loc[target] == snapshot["observed_gap_semesters"]


@pytest.mark.parametrize(("history_rows", "expected"), [(0, None), (1, 0)])
def test_observed_gap_preserves_the_boundary_of_supplied_history(history_rows, expected):
    request = sample_request()
    data = request["student_api_response"]["data"]
    data["studentSummaryInfo"] = data["studentSummaryInfo"][:history_rows]
    diagnostic, snapshot = student_snapshot(request)
    assert snapshot["observed_gap_semesters"] == expected
    assert ("observed_gap_semesters" in diagnostic.unavailable_fields) == (expected is None)


def test_academic_info_and_degree_counters_take_precedence_over_legacy_values():
    request = sample_request()
    data = request["student_api_response"]["data"]
    data["studentAcademicInfo"] = {"DIPLOMA_GPA": "94.75", "DIPLOMA_TYPE_ID": "15.111"}
    data["studentDegreeInfo"].update(
        TOTAL_REG_COURSES="42", TOTAL_REG_CREDITS=127, TOTAL_FAIL_COURSES="1",
        TOTAL_FAIL_CREDITS="3", REG_TOTAL_SEMESTERS="9", SEMESTER_REG_CREDITS="16",
    )
    historic_fields = dict(LAST_ENROLLED_GPA=None, TOTAL_REG_COURSES="40", TOTAL_REG_CREDITS="111",
                           TOTAL_FAIL_COURSES="1", TOTAL_FAIL_CREDITS="3", REG_TOTAL_SEMESTERS="8")
    for row in data["studentSummaryInfo"]:
        row.update(historic_fields)
    context = request["integration_context"]
    context["student_values"]["prior_total_reg_credits"] = {"value": 111, "source": "ledger", "as_of_part": 20243}
    context["total_reg_credits_source"].update(
        as_of_part=20251, timing="end_of_semester", semester_complete=True,
        additive_credit_accounting=True, semester_gpa_counted_credits="16",
    )

    result, snapshot = student_snapshot(request)
    expected = {
        "diploma_gpa": 94.75, "diploma_type_id": "15.111", "prior_total_reg_courses": 42,
        "prior_total_reg_credits": 127, "prior_total_fail_courses": 1, "prior_total_fail_credits": 3,
        "prior_registered_semesters": 9, "prior_fail_credit_ratio": 3 / 127, "current_gpa_credits": 111,
    }
    ready = ready_student(snapshot)
    assert {key: snapshot[key] for key in expected} == expected
    assert {key: ready[key] for key in expected} == expected
    assert result.summary["gpa_credit_provenance"] == {
        "denominator": "php_attested_total_reg_credits_derived",
        "prior_total_reg_credits": "studentDegreeInfo.TOTAL_REG_CREDITS",
    }


def test_legacy_degree_diploma_and_supplement_are_accepted_when_primary_fields_are_absent():
    _, snapshot = student_snapshot(sample_request())
    assert snapshot["diploma_gpa"] == 92
    assert snapshot["diploma_type_id"] == "diploma-example"
    assert snapshot["prior_total_reg_courses"] == 25
    assert snapshot["prior_registered_semesters"] == 4


@pytest.mark.parametrize("credits", ["75.5", "0"])
def test_current_degree_total_supplies_gpa_credits_without_timing_attestation(credits):
    request = sample_request()
    request["student_api_response"]["data"]["studentDegreeInfo"]["TOTAL_REG_CREDITS"] = credits
    request["integration_context"].pop("total_reg_credits_source")

    result, snapshot = student_snapshot(request)

    assert snapshot["current_gpa_credits"] == snapshot["prior_total_reg_credits"] == float(credits)
    assert result.summary["gpa_credit_provenance"]["denominator"] == "studentDegreeInfo.TOTAL_REG_CREDITS"


@pytest.mark.parametrize("attested", [False, True], ids=["default-total", "explicit-total"])
def test_sourced_gpa_override_only_conflicts_with_explicit_credit_attestation(attested):
    request = sample_request()
    context = request["integration_context"]
    context["student_values"]["current_gpa_credits"] = {
        "value": "70", "source": "synthetic GPA ledger", "as_of_part": 20243,
    }
    if not attested:
        context.pop("total_reg_credits_source")

    result = adapt_student(request, settings=ApiSettings())

    if attested:
        assert [(error["code"], error["field"]) for error in result.errors] == [
            ("CONFLICTING_STUDENT_SOURCE", "current_gpa_credits"),
        ]
    else:
        assert not result.errors
        assert result.normalized["current_gpa_credits"] == 70
        assert result.normalized["prior_total_reg_credits"] == 75
        assert result.summary["gpa_credit_provenance"]["denominator"] == "sourced_override"


def test_explicit_end_total_without_accounting_proof_never_uses_degree_default():
    request = sample_request()
    request["integration_context"]["total_reg_credits_source"].update(
        as_of_part=20251, timing="end_of_semester",
    )

    result = adapt_student(request, settings=ApiSettings())

    assert [(error["code"], error["field"]) for error in result.errors] == [
        ("GPA_DENOMINATOR_DERIVATION_UNPROVEN", "current_gpa_credits"),
    ]
    assert result.normalized["current_gpa_credits"] is None


def test_invalid_direct_counter_does_not_fall_back_to_legacy_supplement():
    request = sample_request()
    request["student_api_response"]["data"]["studentDegreeInfo"]["TOTAL_REG_COURSES"] = "2.5"
    result = adapt_student(request, settings=ApiSettings())
    assert [(error["code"], error["field"]) for error in result.errors] == [
        ("INVALID_NUMBER", "prior_total_reg_courses"),
    ]
    assert result.normalized["prior_total_reg_courses"] is None


@pytest.mark.parametrize(("registered", "has_failed_credits", "ratio"), [
    ("75", True, 3 / 75),
    ("0", True, None),
    ("75", False, None),
], ids=["attested-total", "zero-total", "unavailable-failed-credits"])
def test_prior_fail_credit_ratio_keeps_unavailable_totals_unknown(registered, has_failed_credits, ratio):
    request = sample_request()
    info = request["student_api_response"]["data"]["studentDegreeInfo"]
    info["TOTAL_REG_CREDITS"] = registered
    request["integration_context"]["student_values"].pop("prior_total_fail_credits")
    if not has_failed_credits:
        info.pop("TOTAL_FAIL_CREDITS")

    diagnostic, snapshot = student_snapshot(request)
    assert snapshot["prior_fail_credit_ratio"] == ratio
    ready = ready_student(snapshot)
    if ratio is None:
        assert math.isnan(ready["prior_fail_credit_ratio"])
        assert diagnostic.summary["field_readiness"]["prior_fail_credit_ratio"] == "unavailable"
    else:
        assert ready["prior_fail_credit_ratio"] == ratio
        assert diagnostic.summary["field_readiness"]["prior_fail_credit_ratio"] == "ready"


@pytest.fixture
def request_with_opening_credits():
    request = sample_request()
    info = request["student_api_response"]["data"]["studentDegreeInfo"]
    info.update(START_TOTAL__REG_CREDITS="57", TOTAL_REG_CREDITS="75", SEMESTER_REG_CREDITS="18",
                START_SEMESTER_ID="20242", REG_TOTAL_SEMESTERS="3")
    request["integration_context"].pop("total_reg_credits_source")
    return request


def test_explicit_opening_credits_exclude_the_target_enrollment(request_with_opening_credits):
    diagnostic, snapshot = student_snapshot(request_with_opening_credits)
    ready = ready_student(snapshot)

    assert snapshot["prior_total_reg_credits"] == ready["prior_total_reg_credits"] == 57
    assert snapshot["current_gpa_credits"] == ready["current_gpa_credits"] == 57
    assert snapshot["prior_fail_credit_ratio"] == ready["prior_fail_credit_ratio"] == pytest.approx(3 / 57)
    assert snapshot["prior_registered_semesters"] == ready["prior_registered_semesters"] == 2
    assert (snapshot["gpa_prev_1"], snapshot["gpa_prev_2"]) == pytest.approx((3.1, 2.6))
    assert diagnostic.summary["gpa_credit_provenance"] == {
        "denominator": "studentDegreeInfo.START_TOTAL__REG_CREDITS",
        "prior_total_reg_credits": "studentDegreeInfo.START_TOTAL__REG_CREDITS",
    }


@pytest.mark.parametrize("updates", [
    {"START_SEMESTER_ID": "20241"},
    {"START_SEMESTER_ID": None},
    {"SEMESTER_REG_CREDITS": "17"},
    {"SEMESTER_REG_CREDITS": "0", "TOTAL_REG_CREDITS": "57"},
    {"REG_TOTAL_SEMESTERS": "4"},
], ids=["partial-history", "unknown-start", "credits-do-not-reconcile", "no-target-enrollment", "counter-mismatch"])
def test_opening_credits_preserve_the_reported_counter_when_timing_is_unproven(
    request_with_opening_credits, updates,
):
    info = request_with_opening_credits["student_api_response"]["data"]["studentDegreeInfo"]
    info.update(updates)

    _, snapshot = student_snapshot(request_with_opening_credits)

    assert snapshot["prior_total_reg_credits"] == snapshot["current_gpa_credits"] == 57
    assert snapshot["prior_registered_semesters"] == int(info["REG_TOTAL_SEMESTERS"])


def test_attested_gpa_credit_derivation_takes_precedence_over_opening_registration_credits(
    request_with_opening_credits,
):
    evidence = sample_request()["integration_context"]["total_reg_credits_source"]
    evidence.update(as_of_part=20251, timing="end_of_semester", semester_complete=True,
                    additive_credit_accounting=True, semester_gpa_counted_credits="16")
    request_with_opening_credits["integration_context"]["total_reg_credits_source"] = evidence

    result, snapshot = student_snapshot(request_with_opening_credits)

    assert snapshot["current_gpa_credits"] == 59
    assert snapshot["prior_total_reg_credits"] == 57
    assert result.summary["gpa_credit_provenance"]["denominator"] == "php_attested_total_reg_credits_derived"


def test_sourced_gpa_override_is_independent_of_opening_registration_credits(request_with_opening_credits):
    request_with_opening_credits["integration_context"]["student_values"]["current_gpa_credits"] = {
        "value": "56", "source": "synthetic GPA ledger", "as_of_part": 20243,
    }

    result, snapshot = student_snapshot(request_with_opening_credits)

    assert snapshot["current_gpa_credits"] == 56
    assert snapshot["prior_total_reg_credits"] == 57
    assert result.summary["gpa_credit_provenance"]["denominator"] == "sourced_override"


def test_beginning_total_attestation_conflicts_with_a_distinct_explicit_opening_total(request_with_opening_credits):
    context = request_with_opening_credits["integration_context"]
    context["total_reg_credits_source"] = sample_request()["integration_context"]["total_reg_credits_source"]

    result = adapt_student(request_with_opening_credits, settings=ApiSettings())

    assert [(error["code"], error["field"]) for error in result.errors] == [
        ("CONFLICTING_STUDENT_SOURCE", "current_gpa_credits"),
    ]
