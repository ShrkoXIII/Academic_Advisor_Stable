"""FastAPI recommendations with real synthetic two-stage scoring and a fake registrar."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock

import pytest

from tests.integration.test_api_stable import api_client, post, split_inputs


@pytest.fixture
def registrar(api_client):
    client, _, _ = api_client
    registrar = Mock()
    registrar.fetch.return_value = 2.213
    client.app.state.api_service.agpa_client = registrar
    return registrar


@pytest.mark.parametrize("route", ["/api/v1/recommendations", "/recommend"])
def test_only_first_rank_of_final_stage_is_sent_when_requested(api_client, registrar, route):
    client, _, request = api_client
    # No summer enrollment. Frozen history still needs all finalized summer statistics.
    request["student_api_response"]["data"]["studentSummaryInfo"].pop()
    baseline = post(client, request, route)
    assert baseline.status_code == 200, baseline.json()
    assert "agpa" not in baseline.json()
    registrar.fetch.assert_not_called()
    response = post(client, dict(request, calculate_agpa=True), route)
    assert response.status_code == 200, response.json()
    result = response.json()
    assert len(result["recommendations"]) == 3 and result["history_as_of_part"] == 20243
    best = result["recommendations"][0]
    assert best["rank"] == 1 and best["expected_quality_points"] == 6
    # Stage 1 predicts 4 points. The final model predicts 2 points for 3 credits.
    params = {"semesterId": "20242", "gpa": "6", "totalSemesterCredits": "3"}
    registrar.fetch.assert_called_once_with({"studentId": request["student_id"], **params})
    assert result.pop("agpa") == {"status": "ok", "plan_id": best["plan_id"], "value": 2.213, **params}
    assert result == baseline.json()


def test_dated_withdrawal_and_failure_use_model_attempt_two_but_distinct_credit_rules(api_client, registrar):
    client, engine, request = api_client
    request.update(calculate_agpa=True, target_credits=6)
    data = request["courses_api_response"]["data"]
    data["registserRule"]["MAX_NEW_COURSES"] = "0"
    rows = data["availableCourses"]
    del rows[2:]
    rows[0].update(ATTEMPTS_COUNT="0", LAST_PART_ID="20243", LAST_FINISH_STATUS="W", LAST_FINAL_MARK="0")
    rows[1].update(ATTEMPTS_COUNT="1", LAST_PART_ID="20242", LAST_FINISH_STATUS="F", LAST_FINAL_MARK="42")
    response = post(client, request)
    assert response.status_code == 200, response.json()
    result = response.json()
    assert result["recommendations"][0]["total_credits"] == 6
    for stage in (engine.artifacts.stage1, engine.artifacts.stage2):
        assert stage.grade_model.matrices[-1]["attempt_number"].tolist() == [2, 2]
    registrar.fetch.assert_called_once_with({"studentId": request["student_id"], "semesterId": "20243",
                                             "gpa": "12", "totalSemesterCredits": "3"})


def test_all_repeats_are_sent_with_zero_added_credits(api_client, registrar):
    client, _, request = api_client
    for row in request["courses_api_response"]["data"]["availableCourses"]:
        row.update(ATTEMPTS_COUNT="1", LAST_PART_ID="20242", LAST_FINISH_STATUS="F")
    response = post(client, dict(request, calculate_agpa=True))
    assert response.status_code == 200 and response.json()["agpa"]["value"] == 2.213
    registrar.fetch.assert_called_once_with({"studentId": request["student_id"], "semesterId": "20243",
                                             "gpa": "6", "totalSemesterCredits": "0"})


@pytest.mark.parametrize("status,prior", [("W", None), ("W", "20251"), ("F", "20243")])
def test_zero_counter_cannot_override_missing_or_conflicting_evidence(api_client, registrar, status, prior):
    client, engine, request = api_client
    row = request["courses_api_response"]["data"]["availableCourses"][0]
    row.update(ATTEMPTS_COUNT="0", LAST_PART_ID=prior, LAST_FINISH_STATUS=status, LAST_FINAL_MARK="0")
    response = post(client, dict(request, calculate_agpa=True))
    assert response.status_code == 422 and response.json()["error"]["code"] == "INVALID_INPUTS"
    assert not engine.artifacts.stage1.grade_model.matrices
    registrar.fetch.assert_not_called()


def test_no_plan_does_not_contact_university(api_client, registrar):
    client, _, request = api_client
    response = post(client, dict(request, calculate_agpa=True, target_credits=4))
    assert response.status_code == 200, response.json()
    assert response.json()["status"] == "no_feasible_plan"
    assert response.json()["agpa"] == {"status": "unavailable", "code": "NO_FEASIBLE_PLAN"}
    registrar.fetch.assert_not_called()


def test_provider_failure_preserves_ranking_and_local_projections(api_client, registrar):
    client, _, request = api_client
    baseline = post(client, request)
    registrar.fetch.side_effect = TimeoutError("private university response")
    response = post(client, dict(request, calculate_agpa=True))
    assert response.status_code == 200, response.json()
    result = response.json()
    diagnosis = result.pop("agpa")
    assert diagnosis["status"] == "unavailable" and diagnosis["code"] == "AGPA_TIMEOUT"
    assert "value" not in diagnosis and "private" not in response.text
    assert result == baseline.json()
    registrar.fetch.assert_called_once()


def test_waiting_for_university_does_not_hold_the_inference_lock(api_client, registrar):
    client, _, request = api_client
    entered, release = Event(), Event()

    def wait_for_second_prediction(params):
        entered.set()
        assert release.wait(15)
        return 2.213

    registrar.fetch.side_effect = wait_for_second_prediction
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(post, client, dict(request, calculate_agpa=True))
        try:
            assert entered.wait(15)
            concurrent = post(client, request)
            assert concurrent.status_code == 200, concurrent.json()
        finally:
            release.set()
        assert pending.result(timeout=15).json()["agpa"]["value"] == 2.213
    registrar.fetch.assert_called_once()


def test_completed_split_submission_lookup_and_replay_use_stored_agpa(api_client, registrar):
    client, _, request = api_client
    parts = split_inputs(request)
    parts["student"]["recommendation"]["calculate_agpa"] = True
    base = "/api/v1/recommendation-inputs/"
    assert post(client, parts["student"], base + "student").status_code == 202
    registrar.fetch.assert_not_called()
    response = post(client, parts["courses"], base + "courses")
    assert response.status_code == 200, response.json()
    assert response.json()["agpa"]["value"] == 2.213
    lookup = client.get("/api/v1/recommendation-requests/synthetic-split",
                        headers={"X-API-Key": "synthetic-service"})
    assert lookup.status_code == 200 and lookup.json()["result"] == response.json()
    replay = post(client, parts["courses"], base + "courses")
    assert replay.status_code == 200 and replay.json() == response.json()
    registrar.fetch.assert_called_once()
