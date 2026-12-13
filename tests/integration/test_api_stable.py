"""HTTP contract coverage with generated identities and synthetic two-stage models."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Event
from types import SimpleNamespace

import pandas as pd
import pytest
from pandas.testing import assert_frame_equal
from fastapi.testclient import TestClient

from src.api.app import create_app
from src.api.service import ApiService
from src.api.settings import ApiSettings
from src.grade_scale import GradeScale
from src.recommendation.cumulative_history import CumulativeHistoryStore
from src.recommendation.two_stage_engine import TwoStagePlanRecommender
from tests.synthetic_api import sample_catalog, sample_request
from tests.unit.test_cumulative_history import payload as history_delta, source as cumulative_source
from tests.unit.test_two_stage_activation import approve_manifest
from tests.unit.two_stage_fixtures import history_manager, synthetic_artifacts
from tools.academic_advisor_streamlit.views import combine_request


HISTORY_ADMIN = "/api/v1/admin/history"
ADMIN_HEADERS = {"X-API-Key": "synthetic-admin"}
FINALIZATION_HEADERS = {"X-API-Key": "synthetic-finalization"}


@pytest.fixture
def api_client(tmp_path):
    request = sample_request()
    scale = GradeScale(pd.DataFrame({"grade_version_id": [3.111] * 3,
        "from_percent": [50, 60, 80], "points": [1, 2, 4], "grade_show": ["D", "C", "A"]}))
    assets = synthetic_artifacts()
    assets = type(assets)(assets.stage1, assets.stage2, scale, assets.manifest)
    approve_manifest(assets.manifest)
    engine = TwoStagePlanRecommender.from_loaded_artifacts(assets, history_manager(tmp_path / "history"))
    settings = ApiSettings(service_key="synthetic-service", admin_key="synthetic-admin",
        finalization_key="synthetic-finalization", history_baseline_source_root=tmp_path / "baseline",
        request_store_path=tmp_path / "requests.sqlite3",
        incremental_history_root=tmp_path / "updates")
    api = ApiService(engine=engine, catalog=sample_catalog(request), grade_scale=scale, settings=settings)
    with TestClient(create_app(service=api)) as client:
        yield client, engine, request


def post(client, request, path="/api/v1/recommendations"):
    return client.post(path, json=request, headers={"X-API-Key": "synthetic-service"})


def split_inputs(request):
    common = {key: request[key] for key in ("student_id", "degree_id", "part_id")}
    common["request_id"] = "synthetic-split"
    integration = request["integration_context"]
    context_fields = {
        "student": ("student_values", "total_reg_credits_source"),
        "courses": ("registration_policy", "previous_course_statuses"),
    }
    payloads = {}
    for component, fields in context_fields.items():
        payloads[component] = {
            **common,
            f"{component}_api_response": request[f"{component}_api_response"],
            "source_contexts": {component: request["source_contexts"][component]},
            "integration_context": {key: integration[key] for key in fields if key in integration},
        }
    option_fields = ("history_as_of_part", "target_credits", "min_credits", "max_credits", "top_k", "mode",
                     "maximize_available_credits")
    payloads["student"]["recommendation"] = {key: request[key] for key in option_fields if key in request}
    return payloads


def test_http_recommendation_runs_both_stages_and_alias(api_client):
    client, engine, request = api_client
    assert client.get("/health").json()["recommendation_readiness"]["ready"]
    request.update(part_id="20251", history_as_of_part="20243")
    result = post(client, request)
    assert result.status_code == 200, result.json()
    body = result.json()
    assert body["status"] == "ok" and len(body["recommendations"]) == 3
    assert body["part_id"] == body["metadata"]["part_id"] == 20251
    assert body["history_as_of_part"] == body["metadata"]["history_as_of_part"] == 20243
    assert engine.artifacts.stage1.grade_model.matrices[-1].shape[1] == 31
    assert engine.artifacts.stage2.grade_model.matrices[-1].shape[1] == 43
    alias = post(client, request, "/recommend")
    assert alias.status_code == 200
    assert alias.json() == body


@pytest.mark.parametrize("component", ["student", "courses"])
def test_identity_conflict_is_rejected_before_model_execution(api_client, component):
    client, engine, request = api_client
    request["source_contexts"][component]["student_id"] = "conflicting-synthetic-id"
    assert post(client, request).status_code == 422
    assert engine.artifacts.stage1.grade_model.matrices == []


@pytest.mark.parametrize("field", ["START_AGPA_POINTS", "diploma_gpa", "GRADE_VERSION_ID"])
def test_missing_student_fields_never_become_guessed_inputs(api_client, field):
    client, engine, request = api_client
    del request["student_api_response"]["data"]["studentDegreeInfo"][field]
    assert post(client, request).status_code == 422
    assert engine.artifacts.stage1.grade_model.matrices == []


def test_university_registered_credits_are_used_for_gpa_without_a_separate_attestation(api_client):
    client, _, request = api_client
    del request["integration_context"]["total_reg_credits_source"]
    info = request["student_api_response"]["data"]["studentDegreeInfo"]
    assert info["TOTAL_REG_CREDITS"] == "75"
    assert info["START_TOTAL_IN_CREDITS"] == "72"

    response = post(client, request)
    assert response.status_code == 200, response.json()
    result = response.json()
    assert result["status"] == "ok"
    plan = result["recommendations"][0]
    assert plan["projected_cumulative_gpa"] == pytest.approx((2.8 * 75 + 6) / (75 + 3))

    payloads = split_inputs(request)
    pending = post(client, payloads["student"], "/api/v1/recommendation-inputs/student")
    assert pending.status_code == 202, pending.json()
    completed = post(client, payloads["courses"], "/api/v1/recommendation-inputs/courses")
    assert completed.status_code == 200, completed.json()
    assert completed.json() == result


def test_target_outcomes_cannot_enter_student_history(api_client):
    client, _, request = api_client
    row = deepcopy(request["student_api_response"]["data"]["studentSummaryInfo"][-1])
    row.update(PART_ID="20251", STUDENT_STATUS_ID="synthetic-target-outcome", GPA_POINTS="4")
    request["student_api_response"]["data"]["studentSummaryInfo"].append(row)
    assert post(client, request).status_code == 422


@pytest.mark.parametrize("credits", [{"target_credits": 4}, {"min_credits": 3, "max_credits": 4}],
                         ids=["exact", "range-with-feasible-lower-end"])
def test_no_exact_credit_plan_has_explicit_empty_result(api_client, credits):
    client, _, request = api_client
    request.pop("target_credits")
    request.update(credits)
    response = post(client, request)
    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["status"] == "no_feasible_plan"
    assert body["recommendations"] == []
    assert body["part_id"] == request["part_id"]
    assert body["history_as_of_part"] == request["history_as_of_part"]
    assert body["metadata"]["target_credits"] == "4"
    assert body["metadata"]["feasible_plan_count"] == body["metadata"]["returned_plan_count"] == 0


def test_credit_range_uses_upper_end_of_provider_intersection(api_client):
    client, _, request = api_client
    request["courses_api_response"]["data"]["registserRule"]["MAX_STUDY_CREDITS"] = "6"
    request["target_credits"] = 6
    exact = post(client, request)
    assert exact.status_code == 200, exact.json()
    request.pop("target_credits")
    request.update(min_credits=3, max_credits=9)
    ranged = post(client, request)
    assert ranged.status_code == 200, ranged.json()
    body = ranged.json()
    assert body == exact.json()
    assert body["status"] == "ok"
    assert body["metadata"]["target_credits"] == "6"
    assert body["metadata"]["credit_policy"] == "upper_bound_exact"
    assert len(body["recommendations"]) == 3
    assert all(plan["total_credits"] == 6 for plan in body["recommendations"])


@pytest.mark.parametrize("maximum", ["6", "9"], ids=["eligible", "conflicts-with-policy"])
def test_university_ui_requests_exact_student_maximum(api_client, maximum):
    client, engine, source = api_client
    courses = source["courses_api_response"]
    courses["data"]["registserRule"].update(MAX_CREDITS=maximum, MAX_STUDY_CREDITS="6")
    request = combine_request(source["student_id"], source["degree_id"], source["part_id"],
        source["history_as_of_part"], source["student_api_response"], courses,
        source["integration_context"], {})

    response = post(client, request)
    body = response.json()
    if maximum == "9":
        assert response.status_code == 422, body
        assert body["error"]["code"] == "CREDIT_RANGE_CONFLICT"
        assert engine.artifacts.stage1.grade_model.matrices == []
    else:
        assert response.status_code == 200, body
        assert body["metadata"]["target_credits"] == maximum
        assert body["recommendations"]
        assert all(plan["total_credits"] == 6 for plan in body["recommendations"])


@pytest.mark.parametrize("maximum,eligible,expected", [
    (21, 6, 18),  # Every available course is needed.
    (18, 7, 18),  # More hours are available but the ceiling is reachable.
    (17, 7, 15),  # The ceiling is not a sum of three-credit courses.
])
def test_university_ui_chooses_highest_feasible_total_once(api_client, maximum, eligible, expected):
    client, engine, source = api_client
    data = source["courses_api_response"]["data"]
    data["registserRule"].update(MAX_CREDITS=str(maximum), MAX_STUDY_CREDITS="21",
                                 GRAD_MAX_LOAD="21", MAX_NEW_COURSES="10", MIN_CREDITS="12")
    first = data["availableCourses"][0]
    data["availableCourses"] = [dict(first, COURSE_ID=f"c-{i}", CREDITS_COUNT="30",
                                    IS_REQUESTABLE="Y" if i < eligible else "N") for i in range(8)]
    client.app.state.api_service.catalog = sample_catalog(source)
    data["availableCourses"].append(deepcopy(data["availableCourses"][0]))
    request = combine_request(source["student_id"], source["degree_id"], source["part_id"],
        source["history_as_of_part"], source["student_api_response"], source["courses_api_response"],
        source["integration_context"], {})
    response = post(client, request)
    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["status"] == "ok" and body["recommendations"]
    assert body["metadata"]["requested_credits"] == str(maximum)
    assert body["metadata"]["target_credits"] == str(expected)
    assert body["metadata"]["candidate_count"] == eligible
    assert body["metadata"]["credit_policy"] == "highest_feasible"
    assert {plan["total_credits"] for plan in body["recommendations"]} == {expected}
    assert len(engine.artifacts.stage1.grade_model.matrices) == 1
    assert len(engine.artifacts.stage2.grade_model.matrices) == 1
    parts = split_inputs(request)
    assert post(client, parts["student"], "/api/v1/recommendation-inputs/student").status_code == 202
    assert post(client, parts["courses"], "/api/v1/recommendation-inputs/courses").json() == body


@pytest.mark.parametrize("minimum,expected", [("3", 6), ("7", None)])
def test_automatic_target_respects_new_course_limit_and_minimum(api_client, minimum, expected):
    client, engine, request = api_client
    request["courses_api_response"]["data"]["registserRule"].update(MAX_CREDITS="9", MIN_CREDITS=minimum)
    request.update(target_credits=9, maximize_available_credits=True)
    response = post(client, request)
    assert response.status_code == 200, response.json()
    body = response.json()
    if expected is None:
        assert body["status"] == "no_feasible_plan" and not body["recommendations"]
        assert not engine.artifacts.stage2.grade_model.matrices
    else:
        assert body["metadata"]["target_credits"] == str(expected)
        assert body["metadata"]["feasible_plan_count"] == 6
        assert {plan["total_credits"] for plan in body["recommendations"]} == {expected}


@pytest.mark.parametrize(("mode", "completed", "overflow", "feasible_count"), [
    ("strict_remaining", "9.00", None, 0),
    ("approved_overflow", "11.00", "5.00", 6),
    ("approved_overflow", "16.00", "0", 0),
    ("unbounded", "20", None, 6),
])
def test_provider_group_modes_restrict_the_same_exact_target(api_client, mode, completed, overflow, feasible_count):
    client, _, request = api_client
    request["target_credits"] = 6
    rows = request["courses_api_response"]["data"]["availableCourses"]
    for row in rows:
        row["REQUIREMENT_PASSED_CREDITS"] = completed
    rows.append(deepcopy(rows[0]))
    policy = request["integration_context"]["registration_policy"]
    policy["requirement_group_modes"]["group-example"] = mode
    if overflow is not None:
        policy["group_overflow_credits"] = {"group-example": overflow}

    response = post(client, request)
    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["metadata"]["target_credits"] == "6"
    assert body["metadata"]["candidate_count"] == 4
    assert body["metadata"]["feasible_plan_count"] == feasible_count
    assert body["status"] == ("ok" if feasible_count else "no_feasible_plan")
    assert len(body["recommendations"]) == min(feasible_count, request["top_k"])


def test_university_reply_only_works_when_all_supported_policies_give_the_same_plans(api_client):
    client, _, request = api_client
    data = request["courses_api_response"]["data"]
    data["registserRule"].update(MAX_CREDITS="9", MAX_STUDY_CREDITS="12", GRAD_MAX_LOAD="15")
    request["target_credits"] = 6
    official = post(client, request)
    assert official.status_code == 200, official.json()
    del request["integration_context"]["registration_policy"]

    inferred = post(client, request)
    assert inferred.status_code == 200, inferred.json()
    body = inferred.json()
    assert body["status"] == "ok"
    assert body["recommendations"] == official.json()["recommendations"]
    assert body["metadata"]["feasible_plan_count"] == official.json()["metadata"]["feasible_plan_count"] == 6

    components = split_inputs(request)
    waiting = post(client, components["courses"], "/api/v1/recommendation-inputs/courses")
    assert waiting.status_code == 202, waiting.json()
    completed = post(client, components["student"], "/api/v1/recommendation-inputs/student")
    assert completed.status_code == 200, completed.json()
    assert completed.json() == body


@pytest.mark.parametrize(("change", "code"), [
    ("load", "UNRESOLVED_LOAD_PROFILE"),
    ("repeat", "UNRESOLVED_ATTEMPT_SCOPE"),
    ("group", "UNRESOLVED_GROUP_POLICY"),
])
def test_registration_policy_still_required_when_it_can_change_the_plan(api_client, change, code):
    client, engine, request = api_client
    del request["integration_context"]["registration_policy"]
    data = request["courses_api_response"]["data"]
    rows = data["availableCourses"]
    if change != "group":
        for row in rows:
            row["REQUIREMENT_PASSED_CREDITS"] = "0"
    if change == "load":
        data["registserRule"]["MAX_STUDY_CREDITS"] = "6"
    elif change == "repeat":
        rows[0].update(ATTEMPTS_COUNT="1", LAST_FINISH_STATUS="F", LAST_FINAL_MARK="40",
                       LAST_REGISTER_SEMESTER_ID="20243")

    response = post(client, request)
    assert response.status_code == 422, response.json()
    details = response.json()["error"]["details"]["courses"]
    assert [issue["code"] for issue in details["errors"]] == [code]
    assert engine.artifacts.stage1.grade_model.matrices == []


@pytest.mark.parametrize("legacy_limits", [False, True])
def test_repeat_courses_share_the_general_credit_limit(api_client, legacy_limits):
    client, engine, request = api_client
    request["target_credits"] = 6
    rows = request["courses_api_response"]["data"]["availableCourses"]
    del rows[2:]
    rows[0].update(ATTEMPTS_COUNT="1", LAST_PART_ID="20243", LAST_FINISH_STATUS="F", LAST_FINAL_MARK="40")
    rows[1].update(ATTEMPTS_COUNT="2", LAST_PART_ID="20242", LAST_FINISH_STATUS="W", LAST_FINAL_MARK="")
    if legacy_limits:
        request["integration_context"]["registration_policy"].update(
            allowed_failed_repeat_credits=0, allowed_withdrawn_repeat_credits=0,
        )
    else:
        del request["integration_context"]["registration_policy"]

    response = post(client, request)
    assert response.status_code == 200, response.json()
    result = response.json()
    assert result["status"] == "ok"
    plan = result["recommendations"][0]
    assert plan["total_credits"] == 6
    assert {course["course_id"] for course in plan["courses"]} == {row["COURSE_ID"] for row in rows}
    assert engine.artifacts.stage1.grade_model.matrices[-1]["attempt_number"].tolist() == [2, 3]


def test_course_flags_are_authoritative_and_null_passed_credits_equal_zero(api_client):
    client, _, request = api_client
    del request["integration_context"]["registration_policy"]
    rows = request["courses_api_response"]["data"]["availableCourses"]
    for row in rows:
        row["REQUIREMENT_PASSED_CREDITS"] = "0"
    rows[0].update(REQUIREMENT_PASSED_CREDITS=None, STATUS_REASON_CODE="EXCEPTION")
    rows[1].pop("STATUS_REASON_CODE")
    rows[2].update(IS_REQUESTABLE="N", STATUS_REASON_CODE="REQUESTABLE")
    rows.append(dict(rows[0], REQUIREMENT_PASSED_CREDITS="0", STATUS_REASON_CODE="OTHER"))

    response = post(client, request)
    assert response.status_code == 200, response.json()
    assert response.json()["status"] == "ok"
    assert response.json()["metadata"]["candidate_count"] == 3


@pytest.mark.parametrize(("flag", "status"), [("N", "no_feasible_plan"), ("Y", "ok")])
def test_university_elective_flag_is_sufficient_when_other_policy_choices_are_immaterial(api_client, flag, status):
    client, _, request = api_client
    del request["integration_context"]["registration_policy"]
    data = request["courses_api_response"]["data"]
    data["registserRule"]["MAX_NEW_COURSES"] = "4"
    for row in data["availableCourses"]:
        row.update(REQUIREMENT_TYPE_ID="4", REQUIREMENT_PASSED_CREDITS="4")
    client.app.state.api_service.catalog = sample_catalog(request)
    request["target_credits"] = 9
    data["allowRegisterAllOptional"] = flag

    response = post(client, request)
    assert response.status_code == 200, response.json()
    assert response.json()["status"] == status


@pytest.mark.parametrize("requirement_type", ["2", "4", "6", "R"], ids=[
    "university-elective", "faculty-elective", "program-elective", "other-requirement",
])
def test_university_optional_flag_allows_only_the_final_elective_course(api_client, requirement_type):
    client, _, request = api_client
    data = request["courses_api_response"]["data"]
    data["registserRule"]["MAX_NEW_COURSES"] = "4"
    rows = data["availableCourses"]
    for row in rows:
        row.update(REQUIREMENT_TYPE_ID=requirement_type, REQUIREMENT_PASSED_CREDITS="4")
    client.app.state.api_service.catalog = sample_catalog(request)
    policy = request["integration_context"]["registration_policy"]
    if requirement_type != "R":
        del policy["requirement_group_modes"]["group-example"]

    for flag, target in (("N", 9), ("Y", 9), ("N", 12), ("Y", 12)):
        data["allowRegisterAllOptional"] = flag
        request["target_credits"] = target
        response = post(client, request)
        body = response.json()
        assert response.status_code == 200, body
        feasible = requirement_type != "R" and flag == "Y" and target == 9
        assert body["status"] == ("ok" if feasible else "no_feasible_plan"), (flag, target, body)
        assert body["metadata"]["feasible_plan_count"] == (4 if feasible else 0)
        if feasible:
            components = split_inputs(request)
            waiting = post(client, components["courses"], "/api/v1/recommendation-inputs/courses")
            assert waiting.status_code == 202, waiting.json()
            completed = post(client, components["student"], "/api/v1/recommendation-inputs/student")
            assert completed.status_code == 200, completed.json()
            assert completed.json() == body


def test_university_optional_flag_uses_each_group_and_takes_precedence_over_manual_modes(api_client):
    client, _, request = api_client
    data = request["courses_api_response"]["data"]
    data["registserRule"]["MAX_NEW_COURSES"] = "6"
    rows = data["availableCourses"]
    rows.extend([dict(rows[0], COURSE_ID=f"synthetic-course-{index}") for index in (4, 5)])
    for index, row in enumerate(rows):
        row.update(REQUIREMENT_TYPE_ID="4", REQUIREMENT_PASSED_CREDITS="4",
                   REQUIREMENT_ID="group-a" if index < 3 else "group-b")
    client.app.state.api_service.catalog = sample_catalog(request)
    request["target_credits"] = 18
    policy = request["integration_context"]["registration_policy"]

    data["allowRegisterAllOptional"] = "Y"
    policy["requirement_group_modes"] = {"group-a": "strict_remaining", "group-b": "strict_remaining"}
    permits_final_courses = post(client, request)
    assert permits_final_courses.status_code == 200, permits_final_courses.json()
    assert permits_final_courses.json()["metadata"]["feasible_plan_count"] == 1

    data["allowRegisterAllOptional"] = "N"
    policy["requirement_group_modes"] = {"group-a": "unbounded", "group-b": "unbounded"}
    enforces_remaining = post(client, request)
    assert enforces_remaining.status_code == 200, enforces_remaining.json()
    assert enforces_remaining.json()["status"] == "no_feasible_plan"


def test_conflicting_strict_group_evidence_keeps_course_diagnostics(api_client):
    client, engine, request = api_client
    for row in request["courses_api_response"]["data"]["availableCourses"]:
        row["REQUIREMENT_PASSED_CREDITS"] = "13"

    validation = {key: request[key] for key in (
        "student_id", "degree_id", "part_id", "courses_api_response", "source_contexts", "integration_context",
    )}
    diagnostic = post(client, validation, "/api/v1/inputs/courses/validate")
    assert diagnostic.status_code == 422
    failure = diagnostic.json()
    assert failure["summary"]["candidate_count"] == 0
    assert [(error["code"], error["field"]) for error in failure["errors"]] == [
        ("CONFLICTING_GROUP", f"availableCourses[{index}]") for index in range(4)
    ]
    response = post(client, request)
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "INVALID_INPUTS"
    assert error["details"]["courses"] == failure
    assert engine.artifacts.stage1.grade_model.matrices == []


@pytest.mark.parametrize(("credits", "code"), [
    ({"target_credits": 3, "min_credits": 3, "max_credits": 6}, "INVALID_REQUEST_SCHEMA"),
    ({"min_credits": 3}, "INVALID_REQUEST_SCHEMA"),
    ({"min_credits": 6, "max_credits": 3}, "INVALID_CREDIT_BOUNDS"),
    ({"min_credits": 19, "max_credits": 21}, "CREDIT_RANGE_CONFLICT"),
], ids=["both-modes", "missing-upper-bound", "reversed-range", "outside-provider-range"])
def test_invalid_credit_requests_report_the_rejecting_boundary(api_client, credits, code):
    client, engine, request = api_client
    request.pop("target_credits")
    request.update(credits)
    response = post(client, request)
    assert response.status_code == 422, response.json()
    assert response.json()["error"]["code"] == code
    assert engine.artifacts.stage1.grade_model.matrices == []
    if code == "INVALID_REQUEST_SCHEMA":
        response = post(client, split_inputs(request)["student"], "/api/v1/recommendation-inputs/student")
        assert response.status_code == 422
        assert response.json()["error"]["code"] == code


def test_source_evidence_errors_keep_component_and_field_diagnostics(api_client):
    client, engine, request = api_client
    del request["integration_context"]["total_reg_credits_source"]
    del request["student_api_response"]["data"]["studentDegreeInfo"]["TOTAL_REG_CREDITS"]
    rows = request["courses_api_response"]["data"]["availableCourses"]
    rows[0]["ALLOW_REGISTER"] = True
    rows[1]["IS_REQUESTABLE"] = "N"
    rows[2]["COURSE_NAME_SL"] = None

    diagnostics = {}
    for component, payload in split_inputs(request).items():
        validation_body = {key: value for key, value in payload.items()
                           if key not in {"request_id", "recommendation"}}
        response = post(client, validation_body, f"/api/v1/inputs/{component}/validate")
        assert response.status_code == 422, response.json()
        diagnostic = response.json()
        assert diagnostic["validation_status"] == "invalid"
        assert diagnostic["validation_completed"] is False
        diagnostics[component] = diagnostic

        split = post(client, payload, f"/api/v1/recommendation-inputs/{component}")
        assert split.status_code == 422, split.json()
        assert split.json()["error"]["code"] == "INVALID_INPUTS"
        assert split.json()["error"]["details"] == {component: diagnostic}

    assert {(issue["code"], issue["field"]) for issue in diagnostics["student"]["errors"]} == {
        ("GPA_DENOMINATOR_TEMPORALLY_AMBIGUOUS", "current_gpa_credits"),
    }
    assert diagnostics["student"]["summary"]["field_readiness"]["current_gpa_credits"] == "unavailable"
    assert {(issue["code"], issue["field"]) for issue in diagnostics["courses"]["errors"]} == {
        ("INVALID_ELIGIBILITY", "availableCourses[0].ALLOW_REGISTER"),
        ("MISSING_FIELD", "availableCourses[2].COURSE_NAME_SL"),
    }
    assert diagnostics["courses"]["summary"]["rejected_count"] == 1

    combined = post(client, request)
    assert combined.status_code == 422, combined.json()
    assert combined.json()["error"]["code"] == "INVALID_INPUTS"
    assert combined.json()["error"]["details"] == diagnostics
    assert engine.artifacts.stage1.grade_model.matrices == []


@pytest.mark.parametrize(("current_status", "current_mark", "prior_mark"), [
    ("P", "84", "0"), (None, None, " "),
], ids=[
    "current-pass", "no-current-result",
])
def test_withdrawn_repeat_uses_prior_result_even_with_target_registration(
    api_client, current_status, current_mark, prior_mark,
):
    client, engine, request = api_client
    rows = request["courses_api_response"]["data"]["availableCourses"]
    del rows[1:]
    rows[0].update(ATTEMPTS_COUNT="2", LAST_REGISTER_SEMESTER_ID="20252", LAST_PART_ID="20243",
                   LAST_FINISH_STATUS="W", LAST_FINAL_MARK=prior_mark, FINISH_STATUS=current_status,
                   FINAL_MARK=current_mark)
    policy = request["integration_context"]["registration_policy"]
    policy.pop("allowed_failed_repeat_credits")
    policy.pop("allowed_withdrawn_repeat_credits")
    allowed = post(client, request)
    assert allowed.status_code == 200, allowed.json()
    result = allowed.json()
    assert result["status"] == "ok"
    assert result["recommendations"][0]["projected_gpa_requires_repeat_policy"] is True
    assert engine.artifacts.stage1.grade_model.matrices[-1]["attempt_number"].tolist() == [3]


@pytest.mark.parametrize("prior_mark", [None, "", "  ", " NULL "])
def test_first_attempt_ignores_current_outcome_and_target_registration(api_client, prior_mark):
    client, engine, request = api_client
    rows = request["courses_api_response"]["data"]["availableCourses"]
    del rows[1:]
    rows[0].update(LAST_REGISTER_SEMESTER_ID="20252", LAST_PART_ID="", LAST_FINISH_STATUS=None,
                   LAST_FINAL_MARK=prior_mark, FINISH_STATUS="F", FINAL_MARK="41")

    response = post(client, request)
    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["status"] == "ok"
    assert body["recommendations"][0]["projected_gpa_requires_repeat_policy"] is False
    assert engine.artifacts.stage1.grade_model.matrices[-1]["attempt_number"].tolist() == [1]


@pytest.mark.parametrize(("prior_mark", "expected_code", "expected_field"), [
    ("0", "CONFLICTING_STATUS", "availableCourses[0]"),
    ("invalid", "INVALID_NUMBER", "availableCourses[0].LAST_FINAL_MARK"),
    (False, "INVALID_NUMBER", "availableCourses[0].LAST_FINAL_MARK"),
    ("-1", "INVALID_NUMBER", "availableCourses[0].LAST_FINAL_MARK"),
    ("NaN", "INVALID_NUMBER", "availableCourses[0].LAST_FINAL_MARK"),
])
def test_previous_mark_still_rejects_conflicting_or_invalid_values(api_client, prior_mark, expected_code, expected_field):
    client, engine, request = api_client
    request["courses_api_response"]["data"]["availableCourses"][0]["LAST_FINAL_MARK"] = prior_mark

    response = post(client, request)
    assert response.status_code == 422, response.json()
    issues = response.json()["error"]["details"]["courses"]["errors"]
    assert [(issue["code"], issue["field"]) for issue in issues] == [(expected_code, expected_field)]
    assert engine.artifacts.stage1.grade_model.matrices == []


def test_duplicate_courses_compare_missing_marks_equally(api_client):
    client, _, request = api_client
    rows = request["courses_api_response"]["data"]["availableCourses"]
    rows[0]["LAST_FINAL_MARK"] = None
    rows.append(dict(rows[0], LAST_FINAL_MARK=" "))

    response = post(client, request)
    assert response.status_code == 200, response.json()
    assert response.json()["metadata"]["candidate_count"] == 4


@pytest.mark.parametrize(("prior_fields", "latest_part", "expected_code"), [
    ({}, None, "MISSING_PREVIOUS_STATUS"),
    ({"LAST_FINISH_STATUS": None, "LAST_FINAL_MARK": "0"}, "20243", "MISSING_PREVIOUS_STATUS"),
    ({"LAST_FINISH_STATUS": None, "LAST_FINAL_MARK": ""}, "", "MISSING_PREVIOUS_STATUS"),
    ({"LAST_FINISH_STATUS": "F"}, "", "MISSING_PREVIOUS_PART"),
    ({"LAST_FINISH_STATUS": "F"}, "20251", "FUTURE_SOURCE"),
    ({"LAST_FINISH_STATUS": "F"}, "20252", "FUTURE_SOURCE"),
], ids=["last-fields-absent", "last-mark-only", "last-mark-blank", "undated-result", "target-result", "future-result"])
def test_current_outcome_cannot_supply_a_missing_prior_status(api_client, prior_fields, latest_part, expected_code):
    client, engine, request = api_client
    row = request["courses_api_response"]["data"]["availableCourses"][0]
    row.update(ATTEMPTS_COUNT="1", LAST_REGISTER_SEMESTER_ID="20252", LAST_PART_ID=latest_part,
               FINISH_STATUS="F", FINAL_MARK="41")
    row.update(prior_fields)

    response = post(client, request)
    assert response.status_code == 422, response.json()
    issues = response.json()["error"]["details"]["courses"]["errors"]
    assert [issue["code"] for issue in issues] == [expected_code]
    assert engine.artifacts.stage1.grade_model.matrices == []


@pytest.mark.parametrize(("prior_field", "changed_value"), [
    ("LAST_FINISH_STATUS", "F"), ("LAST_FINAL_MARK", "40"), ("LAST_PART_ID", "20242"),
])
def test_duplicate_courses_compare_prior_evidence_only(api_client, prior_field, changed_value):
    client, _, request = api_client
    rows = request["courses_api_response"]["data"]["availableCourses"]
    rows[0].update(ATTEMPTS_COUNT="1", LAST_REGISTER_SEMESTER_ID="20243", LAST_PART_ID="20243", LAST_FINISH_STATUS="W",
                   LAST_FINAL_MARK="0", FINISH_STATUS="F", FINAL_MARK="42")
    duplicate = dict(rows[0], LAST_REGISTER_SEMESTER_ID="20252", FINISH_STATUS="P", FINAL_MARK="89")
    rows.append(duplicate)
    same_prior = post(client, request)
    assert same_prior.status_code == 200, same_prior.json()
    assert same_prior.json()["metadata"]["candidate_count"] == 4

    duplicate[prior_field] = changed_value
    different_prior = post(client, request)
    assert different_prior.status_code == 409, different_prior.json()
    issues = different_prior.json()["error"]["details"]["courses"]["errors"]
    assert [issue["code"] for issue in issues] == ["CONFLICTING_DUPLICATE"]


def test_authentication_is_required(api_client):
    client, engine, request = api_client
    assert client.post("/recommend", json=request).status_code == 401
    assert engine.artifacts.stage1.grade_model.matrices == []


@pytest.mark.parametrize(("first", "credits"), [
    ("student", {"target_credits": 3}),
    ("courses", {"target_credits": 3}),
    ("courses", {"min_credits": 3, "max_credits": 6}),
], ids=["student-first-exact", "courses-first-exact", "courses-first-range"])
def test_split_inputs_wait_then_return_the_same_owned_result(api_client, first, credits):
    client, _, request = api_client
    request.pop("target_credits")
    request.update(credits)
    payloads = split_inputs(request)
    second = "courses" if first == "student" else "student"
    pending = post(client, payloads[first], "/api/v1/recommendation-inputs/" + first)
    assert pending.status_code == 202
    assert pending.headers["X-Request-ID"] == "synthetic-split"
    assert pending.json() == {"request_id": "synthetic-split", "status": "pending",
                              "received": [first], "missing": [second]}
    response = post(client, payloads[second], "/api/v1/recommendation-inputs/" + second)
    assert response.status_code == 200, response.json()
    assert response.headers["X-Request-ID"] == "synthetic-split"
    result = response.json()
    assert len(result["recommendations"]) == 3
    assert result["part_id"] == request["part_id"]
    assert result["history_as_of_part"] == request["history_as_of_part"]
    combined = post(client, request)
    assert combined.status_code == 200, combined.json()
    assert "X-Request-ID" not in combined.headers
    assert result == combined.json()
    lookup = client.get("/api/v1/recommendation-requests/synthetic-split",
                        headers={"X-API-Key": "synthetic-service"})
    assert lookup.status_code == 200 and lookup.json()["result"] == result
    assert lookup.json()["status"] == "completed"
    assert lookup.headers["X-Request-ID"] == "synthetic-split"
    replay = post(client, payloads[second], "/api/v1/recommendation-inputs/" + second)
    assert replay.status_code == 200 and replay.json() == result


@pytest.fixture
def initialized_history(api_client, tmp_path):
    client, _, _ = api_client
    _, source_hash = cumulative_source(tmp_path / "baseline")
    response = client.post(f"{HISTORY_ADMIN}/initialize", headers=ADMIN_HEADERS, json={
        "expected_source_hash": source_hash, "approval_reference": "synthetic-approved-prefix",
        "confirmation": True, "cumulative_history_confirmed": True,
    })
    assert response.status_code == 200, response.json()
    assert response.json()["active_as_of_part"] == 20251
    return response.json()["new_history_sha256"]


def history_status(client):
    response = client.get(f"{HISTORY_ADMIN}/status", headers=ADMIN_HEADERS)
    assert response.status_code == 200, response.json()
    return response.json()


def history_event():
    delta = history_delta()
    return {"part_id": delta["delta_part"], "rows": delta["aggregates"], "finalization": {
        "finalized_part_id": delta["delta_part"], "approval_reference": "synthetic-finalized-20252",
    }}


def request_for_history(request, *, target, cutoff):
    request = deepcopy(request)
    request.update(part_id=target, history_as_of_part=cutoff)
    for context in request["source_contexts"].values():
        context["part_id"] = target
    request["student_api_response"]["data"]["studentDegreeInfo"]["STATUS_SEMESTER_ID"] = str(target)
    integration = request["integration_context"]
    integration["total_reg_credits_source"].update(target_part=target, as_of_part=cutoff)
    integration["registration_policy"]["part_id"] = target
    return request


def history_files(root):
    return {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_http_manual_history_workflow_keeps_reads_and_activation_distinct(api_client, initialized_history, tmp_path):
    client, engine, request = api_client
    baseline_hash = initialized_history
    root = tmp_path / "updates"
    event = history_event()
    old_request = request_for_history(request, target=20252, cutoff=20251)
    new_request = request_for_history(request, target=20253, cutoff=20252)
    # Make the served prediction reveal which frozen-history data reached Stage 2.
    engine.artifacts.stage2.grade_model.value = lambda matrix: matrix["course_history_avg_mark"]

    before_reads = history_files(root)
    initial_status = history_status(client)
    assert initial_status["active_history_sha256"] == baseline_hash
    assert initial_status["pending_delta"] is None

    diagnostic = client.post("/api/v1/history/deltas/validate", json=event, headers=ADMIN_HEADERS)
    assert diagnostic.status_code == 200, diagnostic.json()
    summary = diagnostic.json()["summary"]
    assert diagnostic.json()["checks"]["lineage"] == "verified"
    assert summary["base_history_sha256"] == baseline_hash
    assert summary["published"] is summary["activated"] is False
    assert history_status(client) == initial_status
    assert history_files(root) == before_reads

    response = client.post(f"{HISTORY_ADMIN}/preview", json=event, headers=ADMIN_HEADERS)
    assert response.status_code == 200, response.json()
    preview = response.json()
    assert preview["status"] == "previewed"
    assert preview["delta_sha256"] == summary["delta_sha256"]
    pending = history_status(client)
    assert pending["pending_delta"]["preview_token"] == preview["preview_token"]
    assert pending["available_versions"] == [20251]
    assert pending["active_history_sha256"] == baseline_hash

    before_reads = history_files(root)
    old = post(client, old_request)
    assert old.status_code == 200, old.json()
    assert old.json()["status"] == "ok"
    assert old.json()["metadata"]["history_as_of_part"] == 20251
    assert history_status(client) == pending
    assert history_files(root) == before_reads

    pinned = engine.history_manager.capture(target_part=20252, history_as_of_part=20251)
    pinned_metadata = pinned.metadata
    assert pinned_metadata["artifact_sha256"]["course_history_state.pkl"] == baseline_hash
    course = old.json()["recommendations"][0]["courses"][0]
    probe = pd.DataFrame([{
        "part_id": 20253, "degree_id": request["degree_id"], "faculty_id": "faculty-example",
        "course_id": course["course_id"], "course_credits": 3, "plan_requirement_type_id": "R",
    }])
    pinned_data = pinned.apply(probe)
    old_mark = pinned_data["course_history_avg_mark"].iat[0]
    assert course["predicted_mark"] == pytest.approx(old_mark)

    response = client.post(f"{HISTORY_ADMIN}/commit", headers=ADMIN_HEADERS, json={
        **event, "preview_token": preview["preview_token"], "confirmation": True,
    })
    assert response.status_code == 200, response.json()
    committed = response.json()
    assert committed["status"] == "committed" and committed["activated"] is False
    new_hash = committed["new_history_sha256"]
    assert new_hash != baseline_hash
    status = history_status(client)
    assert status["available_versions"] == [20251, 20252]
    assert status["active_history_sha256"] == baseline_hash
    unavailable = post(client, new_request)
    assert unavailable.status_code == 503
    assert unavailable.json()["error"]["code"] == "HISTORY_UNAVAILABLE"

    response = client.post(f"{HISTORY_ADMIN}/activate", headers=ADMIN_HEADERS, json={
        "history_as_of_part": 20252, "expected_history_sha256": new_hash, "confirmation": True,
    })
    assert response.status_code == 200, response.json()
    assert response.json()["activated"] is True
    status = history_status(client)
    assert status["active_as_of_part"] == 20252 and status["active_history_sha256"] == new_hash
    assert status["pending_delta"] is None
    assert pinned.as_of_part == 20251 and pinned.metadata == pinned_metadata
    assert_frame_equal(pinned.apply(probe), pinned_data, check_exact=True)

    new = post(client, new_request)
    assert new.status_code == 200, new.json()
    assert new.json()["status"] == "ok"
    assert new.json()["metadata"]["history_as_of_part"] == 20252
    active = engine.history_manager.capture(target_part=20253, history_as_of_part=20252)
    assert active.metadata["artifact_sha256"]["course_history_state.pkl"] == new_hash
    new_mark = active.apply(probe)["course_history_avg_mark"].iat[0]
    assert new_mark != pytest.approx(old_mark)
    new_courses = [course for plan in new.json()["recommendations"] for course in plan["courses"]]
    assert [row["predicted_mark"] for row in new_courses if row["course_id"] == course["course_id"]] == [
        pytest.approx(new_mark),
    ]

    rollback = {"history_as_of_part": 20251, "expected_history_sha256": baseline_hash, "confirmation": True}
    rejected = client.post(f"{HISTORY_ADMIN}/activate", json=rollback, headers=ADMIN_HEADERS)
    assert rejected.status_code == 409
    assert rejected.json()["error"]["code"] == "ROLLBACK_CONFIRMATION_REQUIRED"
    assert history_status(client)["active_history_sha256"] == new_hash
    response = client.post(f"{HISTORY_ADMIN}/activate", json={**rollback, "rollback": True}, headers=ADMIN_HEADERS)
    assert response.status_code == 200, response.json()
    status = history_status(client)
    assert status["active_history_sha256"] == baseline_hash
    assert status["available_versions"] == [20251, 20252]
    assert status["last_successful_update"]["operation"] == "rollback"
    assert post(client, old_request).json() == old.json()
    unavailable = post(client, new_request)
    assert unavailable.status_code == 503
    assert unavailable.json()["error"]["code"] == "HISTORY_UNAVAILABLE"


def test_http_finalization_requires_its_credential_and_auto_mode(api_client, initialized_history, tmp_path):
    client, _, _ = api_client
    path = f"{HISTORY_ADMIN}/finalization-events"
    event = history_event()
    response = client.post(path, json=event, headers=FINALIZATION_HEADERS)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "AUTO_MODE_REQUIRED"
    rejected = history_status(client)
    assert rejected["active_history_sha256"] == initialized_history
    assert rejected["available_versions"] == [20251]
    assert rejected["pending_delta"] is None
    assert rejected["failures"][-1]["code"] == "AUTO_MODE_REQUIRED"

    mode = client.put(f"{HISTORY_ADMIN}/mode", json={"mode": "auto_on_finalization"}, headers=ADMIN_HEADERS)
    assert mode.status_code == 200, mode.json()
    assert mode.json()["active_history_sha256"] == initialized_history
    before = history_files(tmp_path / "updates")
    response = client.post(path, json=event, headers=ADMIN_HEADERS)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "AUTH_FORBIDDEN"
    response = client.post(path, json={**event, "finalization": None}, headers=FINALIZATION_HEADERS)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "FINALIZATION_REQUIRED"
    assert history_files(tmp_path / "updates") == before

    response = client.post(path, json=event, headers=FINALIZATION_HEADERS)
    assert response.status_code == 200, response.json()
    assert response.json()["activated"] is True
    status = history_status(client)
    assert status["active_as_of_part"] == 20252
    assert status["active_history_sha256"] == response.json()["new_history_sha256"]
    assert status["active_history_sha256"] != initialized_history
    assert status["pending_delta"] is None


def test_http_request_keeps_the_same_history_after_cross_worker_rollback(
    api_client, initialized_history, tmp_path, monkeypatch,
):
    client, engine, request = api_client
    api = client.app.state.api_service
    store = api.history_store
    delta = history_delta()
    preview = store.preview(history_payload=delta)
    committed = store.commit(history_payload=delta, preview_token=preview["preview_token"],
                             confirmation=True, approval_reference="synthetic-finalized-20252")
    store.activate(cutoff=20252, expected_history_sha256=committed["new_history_sha256"], confirmation=True)
    other_worker = CumulativeHistoryStore(tmp_path / "updates", compatibility_check=api._history_compatibility,
                                          legacy_root=tmp_path / "baseline")
    request = request_for_history(request, target=20253, cutoff=20252)
    engine.artifacts.stage2.grade_model.value = lambda matrix: matrix["course_history_avg_mark"]
    before = post(client, request)
    assert before.status_code == 200, before.json()

    captured, resume = Event(), Event()
    real_capture = store.capture
    cutoffs = []

    def pause_after_capture(**kwargs):
        snapshot = real_capture(**kwargs)
        cutoffs.append(snapshot.as_of_part)
        if len(cutoffs) == 1:
            captured.set()
            assert resume.wait(15)
        return snapshot

    monkeypatch.setattr(store, "capture", pause_after_capture)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(post, client, request)
        try:
            assert captured.wait(15)
            other_worker.activate(cutoff=20251, expected_history_sha256=initialized_history,
                                  confirmation=True, rollback=True)
        finally:
            resume.set()
        response = pending.result(timeout=15)

    assert response.status_code == 200, response.json()
    assert response.json() == before.json()
    assert cutoffs == [20252]
    rejected = post(client, request)
    assert rejected.status_code == 503
    assert rejected.json()["error"]["code"] == "HISTORY_UNAVAILABLE"


def test_http_preserves_inference_and_history_operation_busy_errors(api_client):
    client, engine, request = api_client
    scoring, resume = Event(), Event()

    def wait_for_other_calls(matrix):
        scoring.set()
        assert resume.wait(15)
        return matrix["course_credits"] * 0 + 90

    engine.artifacts.stage1.grade_model.value = wait_for_other_calls
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(post, client, request)
        try:
            assert scoring.wait(15)
            rejected = post(client, request)
            assert rejected.status_code == 503
            assert rejected.json()["error"]["code"] == "INFERENCE_BUSY"
            rejected = client.post(f"{HISTORY_ADMIN}/preview", json=history_event(), headers=ADMIN_HEADERS)
            assert rejected.status_code == 503
            assert rejected.json()["error"]["code"] == "HISTORY_OPERATION_BUSY"
        finally:
            resume.set()
        response = pending.result(timeout=15)
    assert response.status_code == 200, response.json()


def test_http_preserves_the_public_call_for_an_injected_engine(api_client):
    client, engine, request = api_client
    api = client.app.state.api_service
    expected = post(client, request)
    assert expected.status_code == 200
    seen = []

    def recommend(**options):
        seen.append((options["history_as_of_part"], options["allow_older_history"]))
        return engine.recommend_from_payloads(**options)

    api.engine = SimpleNamespace(recommend_from_payloads=recommend)
    api.history_manager = SimpleNamespace(capture=engine.history_manager.capture)
    response = post(client, request)

    assert response.status_code == 200, response.json()
    assert response.json() == expected.json()
    assert seen == [(20243, False)]
