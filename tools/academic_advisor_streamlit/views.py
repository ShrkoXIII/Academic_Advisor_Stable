"""Input composition and local evaluation views; recommendation remains in FastAPI."""
from copy import deepcopy

import pandas as pd

from src import paths
from src.api.schemas import RecommendationRequest
from src.data.cleaning.clean_student_course import FINISH_STATUS_MAP, REGISTER_STATUSES
from src.data.cleaning.cleaning_utils import clean_id
from src.evaluation.local_course_inputs import normalize_registered_courses
from src.evaluation.observed_plan import join_actual_outcomes
from src.recommendation.inputs import _payload_id, _payload_number, _payload_part


REGISTRATION_COLUMNS = ["course_id", "course_name", "course_credits"]


def combine_request(student_id, degree_id, part_id, cutoff,
                    student, courses, student_context, courses_context):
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
        "target_credits": rules["MAX_CREDITS"], "top_k": 1,
        "mode": "normal", "student_api_response": student, "courses_api_response": courses,
        "source_contexts": {"student": identity.copy(), "courses": identity.copy()},
        "integration_context": context}
    RecommendationRequest.model_validate(request)
    return request


def course_table(rows, mark_column):
    columns = [*REGISTRATION_COLUMNS, mark_column, "fail_probability"]
    table = pd.DataFrame(rows).reindex(columns=columns).rename(columns={mark_column: "mark"})
    table["fail_risk_pct"] = table.pop("fail_probability") * 100
    return table


def canonical_identity(identity):
    return {"student_id": _payload_id(identity.get("student_id"), "student_id"),
            "degree_id": _payload_id(identity.get("degree_id"), "degree_id"),
            "part_id": _payload_part(identity.get("part_id"))}


def _filters(identity):
    identity = canonical_identity(identity)
    return [("student_id", "==", str(identity["student_id"])),
            ("degree_id", "==", str(identity["degree_id"])),
            ("part_id", "==", int(identity["part_id"]))]


def _actual_registration(identity, registration):
    columns = [*REGISTRATION_COLUMNS, "actual_mark", "actual_points", "in_gpa"]
    if registration is not None:
        if not isinstance(registration.get("source"), str) or not registration["source"].strip():
            raise ValueError("Actual registration requires a source.")
        if canonical_identity(registration) != identity:
            raise ValueError("Actual registration identity does not match the request.")
        rows = pd.DataFrame(registration.get("courses", [])).reindex(columns=REGISTRATION_COLUMNS)
        return rows.assign(actual_mark=float("nan"), actual_points=float("nan"), in_gpa="Y")

    if not paths.STUDENT_COURSE_PATH.is_file():
        return pd.DataFrame(columns=columns)
    raw = pd.read_parquet(paths.STUDENT_COURSE_PATH,
        columns=["student_id", "degree_id", "course_id", "course_name_sl", "course_credits",
                 "register_status", "finish_status", "final_mark", "points", "in_gpa"],
        filters=[("part_id", "==", identity["part_id"])])
    selected = (clean_id(raw["student_id"]).eq(identity["student_id"])
                & clean_id(raw["degree_id"]).eq(identity["degree_id"])
                & raw["register_status"].str.strip().str.upper().isin(REGISTER_STATUSES))
    rows = raw.loc[selected].rename(columns={"course_name_sl": "course_name"})
    finalized = rows["finish_status"].str.strip().str.upper().isin(FINISH_STATUS_MAP)
    for source, target, upper_bound in (("final_mark", "actual_mark", 100), ("points", "actual_points", 4)):
        values = pd.to_numeric(rows[source], errors="coerce")
        rows[target] = values.where(finalized & values.between(0, upper_bound))
    rows["in_gpa"] = rows["in_gpa"].str.strip().str.upper()
    return rows[columns]


def actual_plan(identity, registration=None):
    identity = canonical_identity(identity)
    rows = _actual_registration(identity, registration)
    if rows.empty:
        return rows, None
    rows["course_id"] = rows["course_id"].map(lambda value: _payload_id(value, "course_id"))
    rows["course_credits"] = rows["course_credits"].map(
        lambda value: float(_payload_number(value, "course_credits", nonnegative=True)))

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


def registered_courses(identity, rows, catalog):
    identity = canonical_identity(identity)
    supplied = rows[REGISTRATION_COLUMNS]
    history = pd.read_parquet(paths.CLEAN_STUDENT_COURSE_PATH,
        columns=["student_id", "course_id", "part_id", "attempt_number"],
        filters=[("student_id", "==", identity["student_id"]),
                 ("degree_id", "==", identity["degree_id"]),
                 ("part_id", "<", identity["part_id"])])
    normalized, _ = normalize_registered_courses(supplied, catalog, history, **identity)
    if len(normalized) != len(supplied):
        raise ValueError("Actual registration contains ambiguous or missing courses.")
    return normalized.to_dict("records")
