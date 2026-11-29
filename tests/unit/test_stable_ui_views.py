from copy import deepcopy

import pytest
import pandas as pd

from tools.academic_advisor_streamlit.views import (
    actual_plan, apply_actual_results, combine_request, course_table, registered_courses,
)
from src import paths
from src.evaluation.local_course_inputs import normalize_registered_courses
from tests.synthetic_api import sample_request


def test_live_inputs_use_the_same_combined_api_contract():
    source = sample_request()
    result = combine_request(source["student_id"], source["degree_id"], source["part_id"],
        source["history_as_of_part"], source["student_api_response"],
        source["courses_api_response"], source["integration_context"], {})
    for key in ("student_id", "degree_id", "part_id", "student_api_response", "courses_api_response"):
        assert result[key] == source[key]
    assert result["top_k"] == 1
    rules = source["courses_api_response"]["data"]["registserRule"]
    assert result["target_credits"] == rules["MAX_CREDITS"]
    assert "min_credits" not in result and "max_credits" not in result


def test_conflicting_context_is_not_silently_overwritten():
    source = sample_request()
    with pytest.raises(ValueError):
        combine_request(source["student_id"], source["degree_id"], 20251, 20243,
            source["student_api_response"], source["courses_api_response"],
            {"student_values": {"x": 1}}, {"student_values": {"x": 2}})


def test_actual_plan_uses_raw_registrations_and_only_shows_final_marks(tmp_path, monkeypatch):
    path = tmp_path / "student_courses.parquet"
    columns = ["student_id", "degree_id", "part_id", "course_id", "course_name_sl",
               "course_credits", "register_status", "finish_status", "final_mark", "points", "in_gpa"]
    frame = pd.DataFrame([
        (12.0, 3.0, 20252.0, 101.0, "Final", 3.0, "R", "P", 73.0, 3.0, "Y"),
        (12.0, 3.0, 20252.0, 102.0, "In progress", 2.0, "E", "I", 0.0, 0.0, "N"),
        (12.0, 3.0, 20252.0, 103.0, "Non-registered", 1.0, "X", "P", 88.0, 4.0, "Y"),
        (12.0, 4.0, 20252.0, 104.0, "Other degree", 3.0, "R", "P", 81.0, 4.0, "Y"),
        (13.0, 3.0, 20252.0, 105.0, "Other student", 2.0, "R", "P", 61.0, 2.0, "Y"),
        (12.0, 3.0, 20251.0, 106.0, "Prior", 3.0, "R", "P", 99.0, 4.0, "Y"),
    ], columns=columns)
    frame.to_parquet(path, index=False)
    monkeypatch.setattr(paths, "STUDENT_COURSE_PATH", path)
    monkeypatch.setattr(paths, "CLEAN_STUDENT_STATUS_PATH", tmp_path / "unavailable.parquet")
    identity = {"student_id": " 12.0 ", "degree_id": "3", "part_id": 20252}

    rows, gpa = actual_plan(identity)
    rows, gpa = apply_actual_results(identity, rows, gpa, None)
    displayed = course_table(rows, "actual_mark").reset_index(drop=True)

    assert displayed["course_id"].tolist() == ["101", "102"]
    assert displayed["course_credits"].tolist() == [3.0, 2.0]
    assert displayed.loc[0, "mark"] == 73.0
    assert pd.isna(displayed.loc[1, "mark"])
    assert displayed["fail_risk_pct"].isna().all()
    assert gpa == 3.0

    rows.loc[rows["course_id"].eq("102"), "in_gpa"] = "Y"
    assert apply_actual_results(identity, rows, None, None)[1] is None


def test_verified_outcome_upload_can_be_displayed_before_any_scoring():
    identity = {"student_id": "S", "degree_id": "D", "part_id": 20252}
    registration = {**identity, "source": "registration",
                    "courses": [{"course_id": "C", "course_name": "Course", "course_credits": 3}]}
    official = {**identity, "source": "grade ledger", "finalized": True, "semester_gpa": 3.1,
                "courses": [{"course_id": "C", "course_credits": 3, "actual_mark": 75, "actual_points": 3.0}]}
    rows, gpa = actual_plan(identity, registration)
    rows, gpa = apply_actual_results(identity, rows, gpa, official)
    assert rows["actual_mark"].tolist() == [75]
    assert gpa == 3.1

    wrong_semester = {**official, "part_id": 20251}
    with pytest.raises(ValueError, match="identity"):
        apply_actual_results(identity, rows, gpa, wrong_semester)


def test_registered_courses_use_prior_attempts_within_the_requested_degree(tmp_path, monkeypatch):
    rows = pd.DataFrame({"course_id": ["C"], "course_name": ["Synthetic"], "course_credits": [3.0],
                         "actual_mark": [70.0]})
    catalog = pd.DataFrame({"degree_id": ["D"], "course_id": ["C"],
        "course_credits": [3.0], "course_name_sl": ["Synthetic"], "course_type_id": ["3"],
        "requirement_type_id": ["R"], "year_order": [1], "semester_order": [1], "credits_count": [12.0]})
    history = pd.DataFrame({"student_id": ["S"] * 3, "degree_id": ["D", "D", "other"],
        "course_id": ["C"] * 3, "part_id": [20243, 20251, 20243], "attempt_number": [1, 99, 98]})
    history_path = tmp_path / "history.parquet"
    history.to_parquet(history_path)
    monkeypatch.setattr(paths, "CLEAN_STUDENT_COURSE_PATH", history_path)

    result = registered_courses({"student_id": " S ", "degree_id": " D ", "part_id": "20251"}, rows, catalog)
    assert len(result) == 1
    assert result[0]["course_id"] == "C" and result[0]["attempt_number"] == 2
    assert "actual_mark" not in result[0]


def test_local_course_normalizer_ignores_target_and_future_attempts_with_canonical_ids():
    raw = pd.DataFrame({"course_id": [" 12.0 "], "course_credits": [3.0]})
    catalog = pd.DataFrame({"degree_id": [" D "], "course_id": ["12"],
        "course_credits": [3.0], "course_name_sl": ["Synthetic"],
        "requirement_type_id": ["R"], "year_order": [1], "semester_order": [1],
        "credits_count": [12.0]})
    history = pd.DataFrame({"student_id": ["S", " S ", "S"], "course_id": [12, "12.0", "12"],
        "part_id": [20243, 20251, 20252], "attempt_number": [2, 99, 100]})

    normalized, report = normalize_registered_courses(raw, catalog, history, " S ", "D", 20251)

    assert normalized.loc[0, "course_id"] == "12"
    assert normalized.loc[0, "attempt_number"] == 3
    assert report["history_latest_part"] == 20243


@pytest.mark.parametrize("raw,catalog", [
    (pd.DataFrame({"course_id": ["missing"], "course_credits": [3.0]}),
     pd.DataFrame({"degree_id": ["D"], "course_id": ["C"], "course_credits": [3.0],
                   "course_name_sl": ["Synthetic"], "requirement_type_id": ["R"],
                   "year_order": [1], "semester_order": [1], "credits_count": [12.0]})),
    (pd.DataFrame({"course_id": ["C"], "course_credits": [4.0]}),
     pd.DataFrame({"degree_id": ["D"], "course_id": ["C"], "course_credits": [3.0],
                   "course_name_sl": ["Synthetic"], "requirement_type_id": ["R"],
                   "year_order": [1], "semester_order": [1], "credits_count": [12.0]})),
])
def test_local_course_normalizer_preserves_catalog_rejections(raw, catalog):
    history = pd.DataFrame(columns=["student_id", "course_id", "part_id", "attempt_number"])
    with pytest.raises(ValueError):
        normalize_registered_courses(raw, catalog, history, "S", "D", 20251)
