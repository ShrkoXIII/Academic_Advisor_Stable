"""Normalize student sources and derive the recommendation features."""
import pandas as pd

from src.data.academic_calendar import count_regular_semesters_between, cumulative_missing_regular_semesters
from src.features.temporal_features import compute_student_gpa_history, add_student_history_features
from src.recommendation.inputs import (
    BACKEND_SNAPSHOT_COLUMNS, derive_prior_fail_credit_ratio, derive_semester_and_gpa_trend,
)

from ..validators.common import ApiError, ValidationResult, number
from ..validators.student import (
    DIRECT, OPENING_REGISTERED_CREDITS, PRIOR_TOTAL_FIELDS, SOURCED_FIELDS, _official_gpa_credits, diploma_value,
    extract_student_info, missing_student_supplement, normalize_student_history, prior_semesters_from_closing_counter,
    student_field_value, student_supplement_value,
    validate_diploma_gpa, validate_grade_version, validate_history_target, validate_mapped_student_value,
    validate_student_counter, validate_student_source_match, validate_student_supplements,
)


def adapt_student(request, *, settings, grade_scale=None, gap_at_target=False):
    """Return the existing diagnostic result, with a snapshot when construction completes."""
    result = ValidationResult(checks={"identity": "unavailable", "grade_scale": "unavailable"})
    try:
        expected, info, academic_info, histories = extract_student_info(request, result)
        result.normalized = build_student_snapshot(
            info, histories, expected, request.get("integration_context") or {},
            academic_info=academic_info, settings=settings, grade_scale=grade_scale, result=result,
            gap_at_target=gap_at_target)
    except ApiError as error:
        result.add(error)
    return result


def build_student_snapshot(info, histories, expected, context, *, settings, grade_scale, result,
                           academic_info=None, gap_at_target=False):
    """Map sources, add historical features, and retain field-level diagnostics."""
    snapshot = {key: None for key in BACKEND_SNAPSHOT_COLUMNS}
    snapshot.update(expected)
    map_student_fields(snapshot, info, settings, result, academic_info=academic_info)
    add_sourced_student_values(snapshot, info, expected, context, result)
    add_history_features(histories, info, expected, snapshot, result, gap_at_target=gap_at_target)
    snapshot["prior_fail_credit_ratio"] = derive_prior_fail_credit_ratio(
        snapshot["prior_total_fail_credits"], snapshot["prior_total_reg_credits"],
    )
    validate_grade_version(snapshot, grade_scale, result)
    add_snapshot_features(snapshot, expected)
    result.summary["field_readiness"] = {key: "unavailable" if value is None else "ready"
                                         for key, value in snapshot.items() if key not in expected}
    return snapshot


def map_student_fields(snapshot, info, settings, result, *, academic_info=None):
    """Map degree fields and configured diploma aliases, preserving partial values."""
    for key, source in DIRECT.items():
        try:
            value = student_field_value(info, key, source)
            snapshot[key] = value if key in {"faculty_id", "grade_version_id"} else float(value)
            if key not in {"faculty_id", "grade_version_id"}:
                validate_mapped_student_value(key, snapshot[key])
        except ApiError as error:
            result.add(error)
    diploma_source = info if academic_info is None else academic_info
    for key, aliases in (("diploma_gpa", settings.diploma_gpa_aliases),
                         ("diploma_type_id", settings.diploma_type_aliases)):
        try:
            value = diploma_value(diploma_source, key, aliases)
            snapshot[key] = value if key.endswith("id") else float(value)
            if key == "diploma_gpa":
                validate_diploma_gpa(snapshot[key])
        except ApiError as error:
            result.add(error)


def add_sourced_student_values(snapshot, info, expected, context, result):
    """Read degree counters and resolve beginning-of-semester GPA credits."""
    values = context.get("student_values", {})
    validate_student_supplements(values)
    official_credits, official_provenance = None, None
    try:
        official_credits, official_provenance = _official_gpa_credits(
            info, context.get("total_reg_credits_source"), expected,
            use_degree_default="current_gpa_credits" not in values,
        )
        if official_credits is not None:
            value = float(official_credits)
            validate_mapped_student_value("current_gpa_credits", value)
            snapshot["current_gpa_credits"] = value
    except ApiError as error:
        result.add(error)
        official_credits, official_provenance = None, None
    registered_credit_source = "unavailable"
    for key in SOURCED_FIELDS:
        try:
            direct_source = PRIOR_TOTAL_FIELDS.get(key)
            if key == "prior_total_reg_credits" and info.get(OPENING_REGISTERED_CREDITS) is not None:
                direct_source = OPENING_REGISTERED_CREDITS
            if direct_source is not None and info.get(direct_source) is not None:
                value = float(student_field_value(info, key, direct_source))
                validate_mapped_student_value(key, value)
                snapshot[key] = value
                if key in {"prior_total_reg_courses", "prior_total_reg_credits"}:
                    result.summary["registration_totals_require_timing_contract"] = True
                if key == "prior_total_reg_credits":
                    registered_credit_source = f"studentDegreeInfo.{direct_source}"
                continue
            if key not in values:
                missing_student_supplement(key, official_credits, result)
                continue
            numeric_value = student_supplement_value(values[key], key, expected, official_credits)
            value = float(numeric_value)
            validate_student_source_match(info, key, numeric_value, value)
            snapshot[key] = value
            if key == "prior_total_reg_credits":
                registered_credit_source = "sourced_supplement"
        except ApiError as error:
            result.add(error)
    result.summary["gpa_credit_provenance"] = {
        "denominator": official_provenance or ("sourced_override" if snapshot["current_gpa_credits"] is not None else "unavailable"),
        "prior_total_reg_credits": registered_credit_source,
    }


def add_history_features(histories, info, expected, snapshot, result, *, gap_at_target=False):
    """Reuse the feature builders after validating the historical semester rows."""
    records = normalize_student_history(histories, expected, result)
    if records is None:
        return
    target_count, target_status = validate_history_target(info, expected, records)
    if info.get(PRIOR_TOTAL_FIELDS["prior_registered_semesters"]) is not None:
        prior_semesters = prior_semesters_from_closing_counter(info, records, snapshot["prior_registered_semesters"])
        if prior_semesters is not None:
            snapshot["prior_registered_semesters"] = float(prior_semesters)
            result.summary["prior_registered_semesters_source"] = "studentSummaryInfo.prior_enrolled_semesters"
    target = {"student_status_id": target_status, **expected, "semester_reg_courses": target_count, "gpa_points": None}
    for key, source in (("total_reg_courses", "prior_total_reg_courses"), ("total_reg_credits", "prior_total_reg_credits"),
                        ("total_fail_courses", "prior_total_fail_courses"), ("total_fail_credits", "prior_total_fail_credits")):
        target[key] = snapshot[source]
    full_columns = {"last_enrolled_gpa", "total_reg_courses", "total_reg_credits", "total_fail_courses", "total_fail_credits", "reg_total_semesters"}
    frame = pd.DataFrame([*records, target])
    if (info.get(PRIOR_TOTAL_FIELDS["prior_registered_semesters"]) is None and records
            and all(full_columns.issubset(row) for row in records)):
        target["last_enrolled_gpa"], target["reg_total_semesters"] = None, None
        frame = pd.DataFrame([*records, target])
        lookup, _ = add_student_history_features(frame[["student_status_id"]], frame[["student_status_id"]].iloc[:0], frame)
        computed = lookup[lookup.student_status_id.eq(target_status)].iloc[0]
        key = "prior_registered_semesters"
        value = None if pd.isna(computed[key]) else float(computed[key])
        validate_student_counter(snapshot, key, value)
        if snapshot[key] is None and value is not None:
            snapshot[key] = value
            result.unavailable_fields = [field for field in result.unavailable_fields if field != key]
    else:
        lookup = compute_student_gpa_history(frame)
    last = lookup[lookup.student_status_id.eq(target_status)].iloc[0]
    for key in ("gpa_prev_1", "gpa_prev_2"):
        snapshot[key] = None if pd.isna(last[key]) else float(last[key])
        if snapshot[key] is None:
            result.unavailable_fields.append(key)
    if gap_at_target:
        # The archived models measured the gap to an enrolled target. A proposed
        # plan assumes enrollment, so only strictly prior registrations are used.
        last_enrolled = max((row["part_id"] for row in records if row["semester_reg_courses"] > 0),
                            default=None)
        if last_enrolled is not None:
            snapshot["observed_gap_semesters"] = count_regular_semesters_between(last_enrolled, expected["part_id"])
    elif records:
        snapshot["observed_gap_semesters"] = cumulative_missing_regular_semesters(
            sorted(row["part_id"] for row in records))[-1]
    if snapshot["observed_gap_semesters"] is None:
        result.unavailable_fields.append("observed_gap_semesters")
    result.checks["student_history_schema"] = "verified"
    result.summary["historical_semester_count"] = len(records)


def add_snapshot_features(snapshot, expected):
    snapshot["part_semester"], snapshot["gpa_trend_delta"] = derive_semester_and_gpa_trend(
        expected["part_id"], snapshot["gpa_prev_1"], snapshot["gpa_prev_2"],
    )
    snapshot["gpa_trend_missing"] = int(snapshot["gpa_trend_delta"] is None)
