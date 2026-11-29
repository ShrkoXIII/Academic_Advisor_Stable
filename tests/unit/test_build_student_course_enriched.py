from pathlib import Path
import sys

import pandas as pd
import pytest
from pandas.errors import MergeError


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import src.data.building.build_student_course_enriched as enriched_module  # noqa: E402
from src.data.building.build_temporal_split import build_temporal_split
from src.features.build_temporal_features import build_feature_tables
from src.features.feature_contract import CATEGORY_MISSING, learn_category_levels, prepare_model_matrix
from src.modeling.shortlist_features import prepare_course_matrix


@pytest.fixture
def enrichment_inputs():
    courses = pd.DataFrame(
        {
            "student_course_id": ["SC1", "SC2", "SC3"],
            "student_id": ["S1", "S2", "S3"],
            "degree_id": ["D1", "D1", "D1"],
            "part_id": [20241, 20241, 20241],
            "course_id": ["C1", "C2", "C3"],
            "finish_status": ["passed", "failed", "passed"],
        }
    )
    status = pd.DataFrame(
        {
            "student_status_id": ["ST1", "ST2"],
            "student_id": ["S1", "S2"],
            "degree_id": ["D1", "D1"],
            "part_id": [20241, 20241],
            "finish_status": ["active", "active"],
            "gpa_points": [3.0, 2.0],
        }
    )
    degree_courses = pd.DataFrame(
        {
            "degree_id": ["D1"],
            "course_id": ["C1"],
            "course_name_sl": ["Course One"],
            "year_order": [1],
        }
    )
    return courses, status, degree_courses


def write_enrichment_inputs(tmp_path, monkeypatch, inputs):
    courses, status, degree_courses = inputs
    course_path = tmp_path / "courses.parquet"
    status_path = tmp_path / "status.parquet"
    plan_path = tmp_path / "degree_courses.parquet"
    output_path = tmp_path / "clean" / "enriched.parquet"
    courses.to_parquet(course_path, index=False)
    status.to_parquet(status_path, index=False)
    degree_courses.to_parquet(plan_path, index=False)
    monkeypatch.setattr(enriched_module, "CLEAN_STUDENT_COURSE_PATH", course_path)
    monkeypatch.setattr(enriched_module, "CLEAN_STUDENT_STATUS_PATH", status_path)
    monkeypatch.setattr(enriched_module, "CLEAN_DEGREE_COURSE_PATH", plan_path)
    monkeypatch.setattr(enriched_module, "STUDENT_COURSE_ENRICHED_PATH", output_path)
    return output_path


def test_main_builds_status_inner_join_and_auditable_plan_left_join(
    tmp_path,
    monkeypatch,
    enrichment_inputs,
    capsys,
):
    output_path = write_enrichment_inputs(
        tmp_path,
        monkeypatch,
        enrichment_inputs,
    )

    enriched_module.main()

    summary = capsys.readouterr().out
    assert "Student status: 2 matched, 1 unmatched out of 3 course rows" in summary
    assert "Current curriculum: 1 matched, 1 unmatched out of 2 enriched rows" in summary
    result = pd.read_parquet(output_path)
    assert result["student_course_id"].tolist() == ["SC1", "SC2"]  # NOTE: courses without the exact student-degree-semester status are outside the model population.
    assert result["plan_match"].tolist() == [True, False]  # NOTE: unmatched curriculum rows must be flagged, not dropped.
    assert result["plan_match"].dtype == bool  # NOTE: downstream features need a real boolean rather than pandas merge labels.
    assert result.loc[result["course_id"].eq("C1"), "plan_course_name_sl"].item() == "Course One"  # NOTE: curriculum metadata must be namespaced to preserve provenance.
    assert pd.isna(result.loc[result["course_id"].eq("C2"), "plan_course_name_sl"]).all()  # NOTE: a left join keeps unmatched courses explicitly missing.
    assert {"finish_status_course", "finish_status_status"}.issubset(result.columns)  # NOTE: overlapping course and status fields must not overwrite each other.


def test_historical_outcome_reaches_training_matrices_with_missing_plan(
    tmp_path, monkeypatch, enrichment_inputs,
):
    courses, status, catalog = enrichment_inputs
    courses = courses.assign(
        final_mark=[49, 50, 90], course_outcome_status=["pass", "fail", "pass"],
        course_credits=3.0, attempt_number=1, faculty_id="F1",
    )
    status = status.assign(
        semester_reg_courses=1, total_reg_courses=1, total_reg_credits=3.0,
        total_fail_courses=0, total_fail_credits=0.0, reg_total_semesters=1,
        start_agpa_points=2.5, start_total_in_courses=1, start_total_in_credits=3.0,
        observed_gap_semesters=0, degree_credits_count=120, grade_version_id="V1",
    )
    prior_status = pd.concat([
        status.iloc[[0]].assign(student_status_id=f"ST1-{part}", part_id=part)
        for part in (20221, 20231, 20233)
    ], ignore_index=True)
    status = pd.concat([status, prior_status], ignore_index=True)
    catalog = catalog.assign(semester_order=1, credits_count=3, requirement_type_id="R1")
    output = write_enrichment_inputs(tmp_path, monkeypatch, (courses, status, catalog))
    enriched_module.main()
    outcomes = pd.read_parquet(output).assign(diploma_type_id="DIP", diploma_gpa=80.0)
    train, test, _ = build_temporal_split(outcomes)
    features, _, _ = build_feature_tables(train, test, train.copy(), test.copy(), status)

    features = features.set_index("student_course_id")
    assert features.index.tolist() == ["SC1", "SC2"]
    assert features["plan_match"].tolist() == [True, False]
    assert features["is_fail"].tolist() == [1, 0]
    numeric_plan = ["plan_year_order", "plan_semester_order", "plan_credits_count"]
    assert features.loc["SC2", [*numeric_plan, "plan_requirement_type_id"]].isna().all()
    levels = learn_category_levels(features)
    for matrix in (prepare_model_matrix(features, levels), prepare_course_matrix(features, levels)):
        assert matrix.index.equals(features.index)
        assert matrix.loc["SC2", numeric_plan].isna().all()
        assert matrix.loc["SC2", "plan_requirement_type_id"] == CATEGORY_MISSING
        assert matrix.loc["SC1", "plan_requirement_type_id"] == "R1"
        assert matrix.loc["SC1", "observed_gap_semesters"] == 2
        assert pd.isna(matrix.loc["SC2", "observed_gap_semesters"])


@pytest.mark.parametrize("duplicate_source", ["status", "plan"])
def test_main_rejects_many_to_many_enrichment_sources(
    tmp_path,
    monkeypatch,
    enrichment_inputs,
    duplicate_source,
):
    courses, status, degree_courses = enrichment_inputs
    if duplicate_source == "status":
        status = pd.concat([status, status.iloc[[0]]], ignore_index=True)
    else:
        degree_courses = pd.concat(
            [degree_courses, degree_courses.iloc[[0]]],
            ignore_index=True,
        )
    write_enrichment_inputs(
        tmp_path,
        monkeypatch,
        (courses, status, degree_courses),
    )

    with pytest.raises(MergeError, match="many-to-one"):  # NOTE: duplicate lookup keys would silently multiply course observations.
        enriched_module.main()
