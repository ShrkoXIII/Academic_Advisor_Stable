"""University enrollment discovery and as-of inputs for individual academic terms.

Outcome fields are for display. Only a target-specific opening snapshot and
strictly earlier history may be passed to the existing student adapter.
"""
from collections.abc import Mapping
from decimal import Decimal
import math

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from src import paths
from src.data.cleaning.clean_student_course import (
    FINISH_STATUS_MAP, LAST_EXCLUDED_PART, REGISTER_STATUSES, prepare_course_attempts,
)
from src.data.cleaning.cleaning_utils import clean_id
from src.evaluation.local_course_inputs import normalize_registered_courses
from src.recommendation.inputs import _payload_id, _payload_number, _payload_part

from .validators.common import ApiError, ValidationResult, check_record_identity, identifier, number, part
from .validators.student import DIRECT, OPENING_REGISTERED_CREDITS, extract_student_info


REGISTRATION_COLUMNS = ["course_id", "course_name", "course_credits"]
_DIPLOMA_FIELDS = {"DIPLOMA_GPA", "diploma_gpa", "DIPLOMA_TYPE_ID", "diploma_type_id"}
_OPENING_FIELDS = {
    "STUDENT_STATUS_ID", "STUDENT_ID", "DEGREE_ID", "STATUS_SEMESTER_ID", "PART_ID",
    "student_id", "degree_id", "part_id", "SEMESTER_ID",
    "START_SEMESTER_ID", *DIRECT.values(), *_DIPLOMA_FIELDS,
}


def _student_source(student_response, student_id, degree_id, part_id):
    """Validate identities before filtering out any part of the summary."""
    identity = {"student_id": student_id, "degree_id": degree_id, "part_id": part_id}
    request = {**identity, "student_api_response": student_response, "source_contexts": {"student": identity}}
    expected, info, academic, summaries = extract_student_info(request, ValidationResult())
    by_part, status_ids = {}, set()
    for row in summaries:
        if not isinstance(row, Mapping):
            raise ApiError("INVALID_HISTORY_ROW", "Semester summaries must be records.")
        semester = part(row.get("PART_ID"), "PART_ID")
        check_record_identity(row, {**expected, "part_id": semester}, required=True)
        status = identifier(row["STUDENT_STATUS_ID"], "STUDENT_STATUS_ID") if "STUDENT_STATUS_ID" in row else None
        if semester in by_part or (status is not None and status in status_ids):
            raise ApiError("DUPLICATE_HISTORY", "Semester summary keys must be unique.")
        by_part[semester] = row
        status_ids.add(status)
    return expected["part_id"], info, academic, by_part


def _grade(row, field):
    value = number(row.get(field), field, nullable=True)
    if value is not None and value > 4:
        raise ApiError("INVALID_GPA", "Reported GPA must be between zero and four.", field=field)
    return None if value is None else float(value)


def _term_record(semester, row, count):
    credits = number(row.get("SEMESTER_REG_CREDITS"), "SEMESTER_REG_CREDITS", nullable=True)
    return {
        "part_id": semester,
        "registered_courses": count,
        "registered_credits": None if credits is None else format(credits, "f"),
        "actual_gpa": _grade(row, "GPA_POINTS"),
        "actual_agpa": _grade(row, "END_AGPA_POINTS"),
    }


def registered_terms(student_response, *, student_id, degree_id, part_id, through_anchor=True):
    """List enrolled terms in order, optionally including summary rows after the query semester."""
    anchor, info, _, by_part = _student_source(student_response, student_id, degree_id, part_id)
    if anchor not in by_part and info.get("SEMESTER_REG_COURSES") is not None:
        by_part[anchor] = info
    terms = []
    for semester, row in sorted(by_part.items()):
        if through_anchor and semester > anchor:
            continue
        count = number(row.get("SEMESTER_REG_COURSES"), "SEMESTER_REG_COURSES", integer=True)
        if count == 0:
            continue
        terms.append(_term_record(semester, row, count))
    return terms


def recorded_registration(student_response, rows, *, student_id, degree_id, part_id):
    """Reconcile the display record with the local roster, never the prediction input."""
    target, info, _, by_part = _student_source(student_response, student_id, degree_id, part_id)
    row = by_part.get(target, info)
    count = number(row.get("SEMESTER_REG_COURSES"), "SEMESTER_REG_COURSES", integer=True,
                   nullable=target not in by_part)
    term = _term_record(target, row, count) if count else None
    if rows is None or rows.empty:
        return term, False
    credits = number(row.get("SEMESTER_REG_CREDITS"), "SEMESTER_REG_CREDITS", nullable=True)
    if count is not None and count != len(rows):
        return term, False
    if credits is not None and credits != sum(Decimal(str(value)) for value in rows.course_credits):
        return term, False
    # Some SIS responses list only earlier terms and omit the target's course count.
    if count is None and credits is not None and credits > 0:
        term = _term_record(target, row, len(rows))
    return term, True


def as_of_student_response(student_response, *, student_id, degree_id, part_id,
                           credit_proof=None, diploma_aliases=()):
    """Build prediction input from the degree record for this exact semester.

    A summary cannot recreate another semester's opening balances. The plain
    TOTAL_* fields may reflect the closing balance on historical responses.
    Leave them unavailable unless the caller provides sourced supplements.
    """
    target, info, academic, by_part = _student_source(student_response, student_id, degree_id, part_id)
    prior = [dict(row) for semester, row in sorted(by_part.items()) if semester < target]
    opening = {key: value for key, value in info.items() if key in _OPENING_FIELDS or key in diploma_aliases}
    if info.get(OPENING_REGISTERED_CREDITS) is not None:
        opening[OPENING_REGISTERED_CREDITS] = format(number(info[OPENING_REGISTERED_CREDITS],
                                                           OPENING_REGISTERED_CREDITS), "f")
    if prior and prior[-1].get("REG_TOTAL_SEMESTERS") is not None:
        opening["REG_TOTAL_SEMESTERS"] = prior[-1]["REG_TOTAL_SEMESTERS"]
    if credit_proof is not None:
        # Only the existing attestation validator may interpret a closing
        # GPA ledger. A closing balance must never become a prior feature.
        if credit_proof.get("timing") == "end_of_semester" and OPENING_REGISTERED_CREDITS not in opening:
            raise ApiError("GPA_DENOMINATOR_TEMPORALLY_AMBIGUOUS",
                           "A separate opening registered credit balance is required for historical comparison.")
        for field in ("TOTAL_REG_CREDITS", "SEMESTER_REG_CREDITS"):
            if field in info:
                opening[field] = info[field]
    data = {"studentDegreeInfo": opening, "studentSummaryInfo": prior}
    if "studentAcademicInfo" in student_response["data"]:
        data["studentAcademicInfo"] = {key: value for key, value in academic.items()
                                       if key in _DIPLOMA_FIELDS or key in diploma_aliases}
    return {"success": True, "data": data}


def canonical_identity(identity):
    return {"student_id": _payload_id(identity.get("student_id"), "student_id"),
            "degree_id": _payload_id(identity.get("degree_id"), "degree_id"),
            "part_id": _payload_part(identity.get("part_id"))}


def _read_student_rows(identity, columns, filters, *, keys=("student_id", "degree_id")):
    """Push down numeric keys on the university extract, then verify canonical text IDs.

    String exports can contain padded IDs or suffixes such as '.0'. Comparing
    before the project's text normalization would miss valid registrations.
    """
    schema = pq.read_schema(paths.STUDENT_COURSE_PATH)
    for key in keys:
        if pa.types.is_float64(schema.field(key).type):
            try:
                token = float(identity[key])
            except ValueError:
                return pd.DataFrame(columns=columns)
            if not math.isfinite(token):
                return pd.DataFrame(columns=columns)
            filters.append((key, "==", token))
    raw = pd.read_parquet(paths.STUDENT_COURSE_PATH, columns=columns, filters=filters)
    for key in keys:
        raw = raw.loc[clean_id(raw[key]).eq(identity[key])]
    return raw


def local_registration_dates(*, student_id, degree_id, start_part):
    """Group dates by degree. Only a verified SIS response can select the degree for predictions."""
    if not paths.STUDENT_COURSE_PATH.is_file():
        return {}
    identity = {"student_id": _payload_id(student_id, "student_id")}
    if degree_id:
        identity["degree_id"] = _payload_id(degree_id, "degree_id")
    start = paths.academic_part(start_part)
    raw = _read_student_rows(identity,
        columns=["student_id", "degree_id", "part_id", "register_status"],
        filters=[("part_id", ">=", start)], keys=tuple(identity))
    selected = raw["register_status"].str.strip().str.upper().isin(REGISTER_STATUSES)
    dates = pd.to_numeric(raw.loc[selected, "part_id"], errors="coerce")
    valid = dates.between(start, 99999) & (dates % 10).isin([1, 2, 3])
    degrees = clean_id(raw.loc[selected, "degree_id"])
    return {degree_id or str(degree): sorted({int(value) for value in terms})
            for degree, terms in dates[valid].groupby(degrees)}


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
    raw = _read_student_rows(identity,
        columns=["student_id", "degree_id", "course_id", "course_name_sl", "course_credits",
                 "register_status", "finish_status", "final_mark", "points", "in_gpa"],
        filters=[("part_id", "==", identity["part_id"])])
    selected = raw["register_status"].str.strip().str.upper().isin(REGISTER_STATUSES)
    rows = raw.loc[selected].rename(columns={"course_name_sl": "course_name"})
    finalized = rows["finish_status"].str.strip().str.upper().isin(FINISH_STATUS_MAP)
    for source, target, upper_bound in (("final_mark", "actual_mark", 100), ("points", "actual_points", 4)):
        values = pd.to_numeric(rows[source], errors="coerce")
        rows[target] = values.where(finalized & values.between(0, upper_bound))
    rows["in_gpa"] = rows["in_gpa"].str.strip().str.upper()
    return rows[columns]


def actual_registration(*, student_id, degree_id, part_id, registration=None):
    """Get registration rows and display-only outcomes for one student, degree and semester."""
    identity = canonical_identity({"student_id": student_id, "degree_id": degree_id, "part_id": part_id})
    rows = _actual_registration(identity, registration)
    if not rows.empty:
        rows["course_id"] = rows["course_id"].map(lambda value: _payload_id(value, "course_id"))
        rows["course_credits"] = rows["course_credits"].map(
            lambda value: float(_payload_number(value, "course_credits", nonnegative=True)))
    return rows


def registered_courses(identity, rows, catalog):
    """Keep the original single-semester view's graded-history contract."""
    identity = canonical_identity(identity)
    history = pd.read_parquet(paths.CLEAN_STUDENT_COURSE_PATH,
        columns=["student_id", "course_id", "part_id", "attempt_number"],
        filters=[("student_id", "==", identity["student_id"]),
                 ("degree_id", "==", identity["degree_id"]),
                 ("part_id", "<", identity["part_id"])])
    return _model_courses(identity, rows, catalog, history)


def observed_inputs(identity, rows, catalog):
    """Match the training attempt scope on the timeline, independent of AGPA counters."""
    identity = canonical_identity(identity)
    raw = _read_student_rows(identity,
        columns=["student_course_id", "student_id", "degree_id", "part_id", "course_id",
                 "register_status", "finish_status"],
        filters=[("part_id", ">", LAST_EXCLUDED_PART), ("part_id", "<", identity["part_id"])])
    return _model_courses(identity, rows, catalog, prepare_course_attempts(raw))


def _model_courses(identity, rows, catalog, history):
    supplied = rows[REGISTRATION_COLUMNS]
    normalized, _ = normalize_registered_courses(supplied, catalog, history, **identity)
    if len(normalized) != len(supplied):
        raise ValueError("Actual registration contains ambiguous or missing courses.")
    return normalized.to_dict("records")
