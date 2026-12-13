"""Chronology and identity boundaries for the all-semesters view."""
from copy import deepcopy
import json

import pandas as pd
import pytest

from src import paths
from src.api.adapters.student import adapt_student
from src.api.settings import ApiSettings
from src.api.timeline_data import (
    actual_registration, as_of_student_response, observed_inputs, registered_courses, registered_terms,
)
from src.api.validators.common import ApiError
from tests.synthetic_api import sample_request


@pytest.fixture
def history():
    request = sample_request()
    identity = request["source_contexts"]["student"]
    response = request["student_api_response"]
    data = response["data"]
    first, summer = data["studentSummaryInfo"]
    first.update(SEMESTER_REG_CREDITS="12", GPA_POINTS="0", END_AGPA_POINTS="2.01")
    summer.update(SEMESTER_REG_COURSES="0", REG_TOTAL_SEMESTERS="4")
    later = dict(first, STUDENT_STATUS_ID="future", PART_ID="20252")
    data["studentSummaryInfo"] = [later, summer, first]
    data["studentDegreeInfo"].update(
        START_TOTAL_REG_CREDITS="57", TOTAL_REG_CREDITS="75", REG_TOTAL_SEMESTERS="5",
        TOTAL_FAIL_COURSES="99", TOTAL_REG_COURSES="42", GPA_POINTS="3", END_AGPA_POINTS="2.2",
    )
    return identity, response


def test_terms_are_sorted_and_registration_is_independent_of_gpa(history):
    identity, response = history
    terms = registered_terms(response, **identity)
    assert terms == [
        {"part_id": 20242, "registered_courses": 5, "registered_credits": "12",
         "actual_gpa": 0.0, "actual_agpa": 2.01},
        {"part_id": 20251, "registered_courses": 6, "registered_credits": "18",
         "actual_gpa": 3.0, "actual_agpa": 2.2},
    ]
    json.dumps(terms, allow_nan=False)


def test_full_discovery_includes_later_registrations_but_does_not_change_prediction_input(history):
    identity, response = history
    terms = registered_terms(response, **identity, through_anchor=False)
    assert [row["part_id"] for row in terms] == [20242, 20251, 20252]
    prior = as_of_student_response(response, **identity)["data"]["studentSummaryInfo"]
    assert [row["PART_ID"] for row in prior] == ["20242", "20243"]


def test_anchor_requires_evidence_and_summary_takes_precedence(history):
    identity, response = history
    data = response["data"]
    data["studentDegreeInfo"].pop("SEMESTER_REG_COURSES")
    assert [row["part_id"] for row in registered_terms(response, **identity)] == [20242]
    anchor = dict(data["studentSummaryInfo"][2], STUDENT_STATUS_ID="anchor", PART_ID="20251",
                  SEMESTER_REG_CREDITS=None, GPA_POINTS=None, END_AGPA_POINTS=None)
    data["studentSummaryInfo"].append(anchor)
    assert registered_terms(response, **identity)[-1] == {
        "part_id": 20251, "registered_courses": 5, "registered_credits": None,
        "actual_gpa": None, "actual_agpa": None,
    }


@pytest.mark.parametrize("operation", [registered_terms, as_of_student_response])
@pytest.mark.parametrize("field", ["STUDENT_ID", "DEGREE_ID"])
def test_unrelated_records_rejected_even_when_outside_date_range(history, operation, field):
    identity, response = history
    response["data"]["studentSummaryInfo"][0][field] = "unrelated"
    with pytest.raises(ApiError) as error:
        operation(response, **identity)
    assert error.value.issue["code"] == "IDENTITY_MISMATCH"


@pytest.mark.parametrize("field", ["PART_ID", "STUDENT_STATUS_ID"])
def test_duplicate_history_fails_closed(history, field):
    identity, response = history
    _, summer, first = response["data"]["studentSummaryInfo"]
    summer[field] = first[field]
    with pytest.raises(ApiError) as error:
        registered_terms(response, **identity)
    assert error.value.issue["code"] == "DUPLICATE_HISTORY"


def test_cannot_relabel_latest_degree_info_as_a_prior_opening_snapshot(history):
    identity, response = history
    with pytest.raises(ApiError) as error:
        as_of_student_response(response, **{**identity, "part_id": 20242})
    assert error.value.issue["code"] == "IDENTITY_MISMATCH"


def test_as_of_excludes_target_future_and_closing_fields_but_keeps_prior_zero_courses(history):
    identity, response = history
    data = response["data"]
    data["studentSummaryInfo"].append(dict(
        data["studentSummaryInfo"][2], STUDENT_STATUS_ID="status-target", PART_ID="20251", GPA_POINTS="4",
    ))
    data["studentAcademicInfo"] = {"DIPLOMA_GPA": "95", "DIPLOMA_TYPE_ID": "school", "END_AGPA_POINTS": "4"}
    original = deepcopy(response)
    snapshot = as_of_student_response(response, **identity)
    assert response == original
    filtered = snapshot["data"]
    assert [row["PART_ID"] for row in filtered["studentSummaryInfo"]] == ["20242", "20243"]
    assert filtered["studentAcademicInfo"] == {"DIPLOMA_GPA": "95", "DIPLOMA_TYPE_ID": "school"}
    info = filtered["studentDegreeInfo"]
    assert not ({"GPA_POINTS", "END_AGPA_POINTS", "TOTAL_FAIL_COURSES", "TOTAL_REG_COURSES",
                 "TOTAL_REG_CREDITS", "SEMESTER_REG_CREDITS", "SEMESTER_REG_COURSES"} & info.keys())
    validated = adapt_student({**identity, "student_api_response": snapshot, "source_contexts": {"student": identity}},
                              settings=ApiSettings())
    assert not validated.errors
    model = validated.normalized
    assert model["gpa_prev_1"] == 0
    assert model["current_gpa_credits"] == model["prior_total_reg_credits"] == 57
    assert model["prior_registered_semesters"] == 4
    assert model["prior_total_fail_courses"] is None


def test_opening_credit_aliases_require_agreement_and_no_closing_total_fallback(history):
    identity, response = history
    info = response["data"]["studentDegreeInfo"]
    info["START_TOTAL__REG_CREDITS"] = "57.00"
    key = "START_TOTAL__REG_CREDITS"
    assert as_of_student_response(response, **identity)["data"]["studentDegreeInfo"][key] == "57"
    info[key] = "59"
    with pytest.raises(ApiError) as error:
        as_of_student_response(response, **identity)
    assert error.value.issue["code"] == "CONFLICTING_ALIASES"
    del info[key], info["START_TOTAL_REG_CREDITS"]
    opening = as_of_student_response(response, **identity)["data"]["studentDegreeInfo"]
    assert "TOTAL_REG_CREDITS" not in opening and key not in opening


def test_registration_for_prediction_is_bound_to_student_degree_term_and_excludes_marks(tmp_path, monkeypatch):
    identity = {"student_id": "S", "degree_id": "D", "part_id": 20251}
    row = {**identity, "course_id": "C", "course_name_sl": "Example", "course_credits": 3,
           "register_status": "R", "finish_status": "P", "final_mark": 90, "points": 4, "in_gpa": "Y"}
    outcomes = tmp_path / "courses.parquet"
    pd.DataFrame([row, dict(row, degree_id="other"), dict(row, student_id="other"),
                  dict(row, part_id=20252), dict(row, register_status="X")]).to_parquet(outcomes)
    monkeypatch.setattr(paths, "STUDENT_COURSE_PATH", outcomes)
    actual = actual_registration(**identity)
    assert actual["actual_mark"].tolist() == [90]
    history_path = tmp_path / "history.parquet"
    prior = {**identity, "part_id": 20242, "course_id": "C", "attempt_number": 1}
    pd.DataFrame([prior, dict(prior, part_id=20251, attempt_number=99),
                  dict(prior, degree_id="other", attempt_number=90)]).to_parquet(history_path)
    monkeypatch.setattr(paths, "CLEAN_STUDENT_COURSE_PATH", history_path)
    catalog = pd.DataFrame([{**row, "requirement_type_id": "1", "year_order": 2, "semester_order": 1,
                             "credits_count": 12}])
    model_input = registered_courses(identity, actual, catalog)
    assert len(model_input) == 1 and model_input[0]["attempt_number"] == 2
    assert not ({"actual_mark", "actual_points", "finish_status", "points", "in_gpa"} & model_input[0].keys())


@pytest.mark.parametrize("numeric_ids", [True, False])
def test_observed_inputs_match_pre_outcome_cleaner_scope_without_target_data(tmp_path, monkeypatch, numeric_ids):
    student, degree = (123.111, 12.111) if numeric_ids else (" S ", " D ")
    identity = {"student_id": str(student).strip(), "degree_id": str(degree).strip(), "part_id": 20251}
    row = {"student_id": student, "degree_id": degree, "course_id": "C", "part_id": 20243,
           "register_status": "X", "finish_status": " W "}
    raw = pd.DataFrame([
        row,                                                        # Prior withdrawal
        dict(row, register_status="r", finish_status=None),          # Registered, ungraded
        dict(row, register_status="E", finish_status="P"),          # Count once
        dict(row, finish_status="FA"),                              # Excluded without R/E
        dict(row, course_id="other"), dict(row, part_id=20193),
        dict(row, degree_id=1.111 if numeric_ids else "other"),
        dict(row, student_id=3.111 if numeric_ids else "other"),
        dict(row, part_id=20251), dict(row, part_id=20252),
    ])
    raw["student_course_id"] = raw.index.astype(str)
    source = tmp_path / "source.parquet"
    raw.to_parquet(source)
    monkeypatch.setattr(paths, "STUDENT_COURSE_PATH", source)
    monkeypatch.setattr(paths, "CLEAN_STUDENT_COURSE_PATH", tmp_path / "unavailable.parquet")
    rows = pd.DataFrame([{"course_id": key, "course_name": "Example", "course_credits": 3,
                         "actual_points": 4, "actual_mark": 100} for key in ["C", "new"]])
    catalog = rows.assign(degree_id=identity["degree_id"], requirement_type_id="1", year_order=2,
                          semester_order=1, credits_count=12, course_name_sl="Example")
    courses = observed_inputs(identity, rows, catalog)
    assert {course["course_id"]: course["attempt_number"] for course in courses} == {"C": 4, "new": 1}
    assert all(not {"actual_points", "actual_mark"}.intersection(course) for course in courses)
    earlier = observed_inputs({**identity, "part_id": 20241}, rows, catalog)
    assert [course["attempt_number"] for course in earlier] == [1, 1]
