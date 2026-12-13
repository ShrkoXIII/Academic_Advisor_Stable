"""Map verified course sources into candidate records and registration policies."""
from decimal import Decimal
import json

from src.recommendation.registration_policy import (
    candidate_credit_caps, remaining_requirement_credits, requirement_group_cap,
)

from ..validators.common import ApiError, ValidationResult
from ..validators.courses import (
    ELECTIVE_REQUIREMENT_TYPE_IDS, check_candidate_duplicate, validate_course_catalog,
    validate_course_fields, validate_course_rules, validate_course_sources, validate_group_policy,
    validate_previous_course_status,
)


def group_identity(degree_id, requirement_id):
    return json.dumps([degree_id, requirement_id], ensure_ascii=False, separators=(",", ":"))


def adapt_courses(request, *, catalog=None):
    result = ValidationResult(checks={"identity": "unavailable", "catalog": "unavailable"})
    try:
        expected, data, rows, rules, context, policy, selected_catalog = validate_course_sources(request, catalog, result)
        candidates, seen, group_sources, group_policies = [], {}, {}, {}
        for index, raw in enumerate(rows):
            try:
                _course(raw, index, expected, context, policy, selected_catalog, candidates, seen,
                        group_sources, group_policies, result)
            except ApiError as error:
                result.add(error)
        result.summary["candidate_count"] = len(candidates)
        rule_values, optional_flag = validate_course_rules(data, rules, policy, candidates, rows, result)
        if policy is None:
            _resolve_nonbinding_groups(expected["degree_id"], candidates, group_sources, group_policies,
                                       rule_values.get("effective_max", rule_values["MAX_CREDITS"]), result)
        completion_groups = []
        if optional_flag == "Y":
            completion_groups = sorted({row["requirement_group_id"] for row in candidates
                                        if row["plan_requirement_type_id"] in ELECTIVE_REQUIREMENT_TYPE_IDS})
        result.normalized = {"candidates": sorted(candidates, key=lambda row: row["course_id"]),
                             "requirement_group_policies": group_policies, "registration_rules": rule_values,
                             "completion_overflow_group_ids": completion_groups,
                             "allow_register_all_optional": optional_flag, "registration_policy": policy}
    except ApiError as error:
        result.add(error)
    return result


def _resolve_nonbinding_groups(degree, candidates, sources, policies, max_load, result):
    """Use the recorded remainder where every possible plan fits within it."""
    candidate_groups = {row["requirement_group_id"]: None for row in candidates
                        if row["plan_requirement_type_id"] not in ELECTIVE_REQUIREMENT_TYPE_IDS}
    _, totals = candidate_credit_caps(
        ((row["plan_requirement_type_id"], row["requirement_group_id"], row["course_credits"])
         for row in candidates), candidate_groups,
    )
    for group, (_, maximum, passed) in sources.items():
        key = group_identity(degree, group)
        if key not in totals:
            continue
        remaining = remaining_requirement_credits(maximum, overflow=Decimal(0), completed=passed)
        if passed > maximum or min(totals[key], max_load) > remaining:
            result.add(ApiError("UNRESOLVED_GROUP_POLICY", "A requirement-group limit may change eligible plans.",
                                field="registration_policy.requirement_group_modes"))
        else:
            policies[key] = remaining


def _course(raw, index, expected, context, policy, catalog, candidates, seen, group_sources, group_policies, result):
    """Keep validation phases ordered around mapping and deduplication."""
    field = f"availableCourses[{index}]"
    values = validate_course_fields(raw, field, group_sources, result)
    if values is None:
        return
    course, maximum, passed = values["course"], values["maximum"], values["passed"]
    group_id = group_identity(expected["degree_id"], values["group"])
    record = {"course_id": course, "course_name": values["name"], "course_credits": values["credits"],
              "attempt_number": values["attempts"] + 1, "plan_requirement_type_id": values["requirement"],
              "plan_year_order": values["year"], "plan_semester_order": values["semester"],
              "plan_credits_count": maximum, "requirement_group_id": group_id}
    record["previous_course_status"] = validate_previous_course_status(raw, values, field, expected, context, result)
    if values["attempts"] == 0 and record["previous_course_status"] == "WITHDRAWN":
        record["attempt_number"] = 2
    validate_course_catalog(values, catalog, field, result)
    if values["requirement"] in ELECTIVE_REQUIREMENT_TYPE_IDS:
        group_policies[group_id] = remaining_requirement_credits(maximum, overflow=Decimal(0), completed=passed)
    else:
        mode, overflow = validate_group_policy(values, policy, field, result)
        if mode in ("strict_remaining", "approved_overflow", "unbounded"):
            group_policies[group_id] = requirement_group_cap(mode, maximum, passed, overflow)
    if check_candidate_duplicate(record, seen, field):
        result.summary["duplicate_count"] += 1
        return
    candidates.append(record)
