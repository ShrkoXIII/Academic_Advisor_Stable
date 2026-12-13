"""Input composition and local evaluation views; recommendation remains in FastAPI."""
from copy import deepcopy

import pandas as pd

from src import paths
from src.api.schemas import RecommendationRequest, SemesterEvaluationRequest
from src.api.timeline_data import (
    REGISTRATION_COLUMNS, actual_registration, canonical_identity, registered_courses,
)
from src.evaluation.observed_plan import join_actual_outcomes


def combine_request(student_id, degree_id, part_id, cutoff,
                    student, courses, student_context, courses_context, *, evaluation=False):
    context = deepcopy(student_context)
    for key, value in courses_context.items():
        if key in context and isinstance(value, dict) and isinstance(context[key], dict):
            if any(item in context[key] and context[key][item] != record for item, record in value.items()):
                raise ValueError("Conflicting integration context sources.")
            context[key].update(value)
        elif key in context and context[key] != value:
            raise ValueError("Conflicting integration context sources.")
        else:
            context[key] = deepcopy(value)
    identity = {"student_id": student_id, "degree_id": degree_id, "part_id": part_id}
    rules = courses["data"]["registserRule"]
    request = {**identity, "history_as_of_part": cutoff,
        "target_credits": rules.get("MAX_CREDITS"), "maximize_available_credits": True, "top_k": 1,
        "mode": "normal", "student_api_response": student, "courses_api_response": courses,
        "source_contexts": {"student": identity.copy(), "courses": identity.copy()},
        "integration_context": context}
    if evaluation:
        request["calculate_agpa"] = True
        SemesterEvaluationRequest.model_validate(request)
    else:
        RecommendationRequest.model_validate(request)
    return request


def course_table(rows, mark_column):
    columns = [*REGISTRATION_COLUMNS, mark_column, "fail_probability"]
    table = pd.DataFrame(rows).reindex(columns=columns).rename(columns={mark_column: "mark"})
    table["fail_risk_pct"] = table.pop("fail_probability") * 100
    return table


def _filters(identity):
    identity = canonical_identity(identity)
    return [("student_id", "==", str(identity["student_id"])),
            ("degree_id", "==", str(identity["degree_id"])),
            ("part_id", "==", int(identity["part_id"]))]


def actual_plan(identity, registration=None):
    identity = canonical_identity(identity)
    rows = actual_registration(**identity, registration=registration)
    if rows.empty:
        return rows, None
    gpa = None
    if paths.CLEAN_STUDENT_STATUS_PATH.is_file():
        status = pd.read_parquet(paths.CLEAN_STUDENT_STATUS_PATH, columns=["gpa_points"], filters=_filters(identity))
        if len(status) == 1 and status["gpa_points"].between(0, 4).fillna(False).iloc[0]:
            gpa = float(status["gpa_points"].iloc[0])
    return rows, gpa


def apply_actual_results(identity, rows, gpa, actual):
    if actual is not None:
        supplied, official = join_actual_outcomes(identity, rows[REGISTRATION_COLUMNS], actual)
        rows = rows.copy()
        for column in ("actual_mark", "actual_points"):
            rows[column] = supplied[column].to_numpy()
        if official["semester_gpa"] is not None:
            gpa = official["semester_gpa"]
    if gpa is None and rows["in_gpa"].isin(["Y", "N"]).all():
        eligible = rows.loc[rows["in_gpa"].eq("Y") & rows["course_credits"].gt(0)]
        if not eligible.empty and eligible["actual_points"].notna().all():
            gpa = float((eligible["course_credits"] * eligible["actual_points"]).sum()
                        / eligible["course_credits"].sum())
    return rows, gpa
