"""Network-free semester replay across the three serving windows."""
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from src import paths
from src.features.frozen_history import previous_academic_part
from src.recommendation import annual
from tests.integration.test_api_stable import api_client, post, request_for_history
from tests.unit.two_stage_fixtures import history_manager
from tools.academic_advisor_streamlit.timeline import EVALUATION_PATH, evaluate_terms
from tools.academic_advisor_streamlit.ui_client import ClientError, HttpClient


TERMS = (20231, 20241, 20251)


@pytest.fixture
def replay(api_client, tmp_path, monkeypatch):
    client, base, template = api_client
    api = client.app.state.api_service
    api.catalog["course_name_sl"] = "Example"
    api.agpa_client = Mock()
    api.agpa_client.fetch.return_value = 2.213
    deployments = {}
    for year, mark in ((2023, 55.), (2024, 88.)):
        assets = deepcopy(base.artifacts)
        for stage in assets.manifest["stages"].values():
            stage["training_as_of_part"] = (year - 1) * 10 + 3
        assets.stage2.grade_model.value = mark
        deployments[year] = assets
        history_manager(base.history_manager.root, part=(year - 1) * 10 + 3)
    monkeypatch.setattr(annual, "load_annual_artifacts", deployments.__getitem__)
    source = template["student_api_response"]["data"]["studentSummaryInfo"][0]
    summaries = [dict(source, STUDENT_STATUS_ID=f"status-{target}", PART_ID=str(target),
                      SEMESTER_REG_COURSES="2", SEMESTER_REG_CREDITS="6",
                      GPA_POINTS="3.3", END_AGPA_POINTS="3.15") for target in reversed(TERMS)]
    summaries.append(dict(source, STUDENT_STATUS_ID="no-summer", PART_ID="20243", SEMESTER_REG_COURSES="0"))
    requests, records = {}, []
    for target in TERMS:
        body = request_for_history(template, target=target, cutoff=previous_academic_part(target))
        body.update(integration_context={}, calculate_agpa=True, top_k=1)
        data = body["student_api_response"]["data"]
        data["studentDegreeInfo"].update(START_SEMESTER_ID="20231", START_TOTAL_REG_CREDITS="0" if target == 20231 else "18")
        data["studentSummaryInfo"] = deepcopy(summaries)
        body["courses_api_response"]["data"]["registserRule"]["MAX_CREDITS"] = "3"
        requests[target] = body
        for index in (2, 3):
            records.append({**body["source_contexts"]["student"], "student_course_id": f"{target}-{index}",
                "course_id": f"synthetic-course-{index}", "course_name_sl": "Local",
                "course_credits": 3.0, "register_status": "R", "finish_status": "P", "final_mark": 80 + index,
                "points": 4.0, "in_gpa": "Y"})
    path = tmp_path / "roster.parquet"
    pd.DataFrame(records).to_parquet(path)
    monkeypatch.setattr(paths, "STUDENT_COURSE_PATH", path)
    return client, api, requests


def test_target_routes_both_forecasts_without_mutating_current_engine(replay):
    client, api, requests = replay
    original = api.engine
    for target, mark, gpa in ((20241, 88, 4), (20231, 55, 1), (20251, 60, 2)):
        api.agpa_client.reset_mock()
        response = post(client, requests[target], EVALUATION_PATH)
        assert response.status_code == 200, response.json()
        result = response.json()
        assert result["status"] == "ok" and result["recorded"]["actual_agpa"] == 3.15
        assert result["training_as_of_part"] == result["history_as_of_part"] == previous_academic_part(target)
        assert result["metadata"]["training_as_of_part"] == result["training_as_of_part"]
        assert [row["actual_mark"] for row in result["actual_plan"]["courses"]] == [82, 83]
        observed, best = result["actual_plan"]["forecast"], result["recommendations"][0]
        assert observed["expected_plan_gpa"] == best["expected_plan_gpa"] == gpa
        assert len(observed["courses"]) == 2 and len(best["courses"]) == 1
        assert all(row["predicted_mark"] == mark for row in observed["courses"] + best["courses"])
        assert api.engine is original and api.artifacts is original.artifacts
        if target == 20231:
            assert observed["agpa"]["source"] == result["agpa"]["source"] == "first_semester"
            assert observed["agpa"]["value"] == result["agpa"]["value"] == gpa
            api.agpa_client.fetch.assert_not_called()
        else:
            assert observed["agpa"]["value"] == result["agpa"]["value"] == 2.213
            params = [call.args[0] for call in api.agpa_client.fetch.call_args_list]
            assert [row["semesterId"] for row in params] == [str(target - 10)] * 2
            assert [row["gpa"] for row in params] == [str(gpa * 6), str(gpa * 3)]


def test_missing_official_attempts_only_suppresses_observed_agpa(replay):
    client, api, requests = replay
    body = requests[20251]
    body["courses_api_response"]["data"]["availableCourses"].pop()
    result = post(client, body, EVALUATION_PATH).json()
    assert result["actual_plan"]["forecast"]["agpa"]["code"] == "AGPA_MISSING_ATTEMPTS"
    assert result["agpa"]["value"] == 2.213
    api.agpa_client.fetch.assert_called_once()


def test_automatic_load_feeds_only_selected_plan_to_agpa_and_preserves_observed_plan(replay, monkeypatch):
    client, api, requests = replay
    university(monkeypatch, replay)
    body = requests[20251]
    original = post(client, body, EVALUATION_PATH).json()
    body["courses_api_response"]["data"]["registserRule"]["MAX_CREDITS"] = "9"
    body.pop("target_credits")
    for mode in ("implicit", "single", "all"):
        api.agpa_client.reset_mock()
        if mode == "implicit":
            result = post(client, body, EVALUATION_PATH).json()
        else:
            results = evaluate_terms(HttpClient(Mock(context_file=None)), "student-example",
                                     single_part=20251 if mode == "single" else None)
            result = results[-1]
        assert result["actual_plan"] == original["actual_plan"]
        assert result["metadata"]["target_credits"] == "6"
        assert result["recommendations"][0]["total_credits"] == 6
        assert result["agpa"]["value"] == 2.213
        assert api.agpa_client.fetch.call_count == (4 if mode == "all" else 2)
        params = api.agpa_client.fetch.call_args.args[0]
        assert (params["semesterId"], params["totalSemesterCredits"], params["gpa"]) == ("20241", "6", "12")


def test_ineligible_row_cannot_inject_future_attempts_into_observed_agpa(replay):
    client, api, requests = replay
    body = requests[20251]
    body["courses_api_response"]["data"]["availableCourses"][-1].update(
        ALLOW_REGISTER="N", ATTEMPTS_COUNT=1, LAST_PART_ID="20251")
    response = post(client, body, EVALUATION_PATH).json()
    assert response["actual_plan"]["forecast"]["agpa"]["code"] == "AGPA_INVALID_ATTEMPTS"
    assert response["agpa"]["value"] == 2.213
    api.agpa_client.fetch.assert_called_once()


def test_a_truncated_history_of_non_enrolled_terms_does_not_prove_a_first_semester(replay):
    client, api, requests = replay
    body = requests[20251]
    data = body["student_api_response"]["data"]
    data["studentSummaryInfo"] = [row for row in data["studentSummaryInfo"] if int(row["PART_ID"]) >= 20243]
    response = post(client, body, EVALUATION_PATH).json()
    assert response["actual_plan"]["forecast"]["agpa"]["code"] == "AGPA_NO_PREVIOUS_REGISTRATION"
    assert response["agpa"]["code"] == "AGPA_NO_PREVIOUS_REGISTRATION"
    api.agpa_client.fetch.assert_not_called()


def test_missing_credit_limit_still_returns_registered_forecast_through_ui(replay, monkeypatch):
    university(monkeypatch, replay)
    replay[2][20251]["courses_api_response"]["data"]["registserRule"].pop("MAX_CREDITS")
    result, = evaluate_terms(HttpClient(Mock(context_file=None)), "student-example", single_part=20251)
    assert result["status"] == "proposal_unavailable"
    assert result["actual_plan"]["forecast"]["agpa"]["value"] == 2.213


def test_discovery_supplements_partial_summary_without_reusing_another_degree_record(replay, monkeypatch):
    university(monkeypatch, replay)
    data = replay[2][20251]["student_api_response"]["data"]
    data["studentSummaryInfo"] = []
    results = evaluate_terms(HttpClient(Mock(context_file=None)), "student-example")
    assert results[-1]["recorded"]["actual_gpa"] == 3.3
    assert results[-1]["actual_plan"]["forecast"]["agpa"]["semesterId"] == "20241"
    assert results[-1]["training_as_of_part"] == 20243


def test_manifest_year_and_both_cutoffs_are_required(tmp_path, monkeypatch):
    manifest = {"holdout_year": 2024, "stages": {
        "stage1": {"training_as_of_part": 20233}, "stage2": {"training_as_of_part": 20223}}}
    monkeypatch.setattr(annual, "read_artifact_json", lambda _: manifest)
    with pytest.raises(ValueError, match="cutoff"):
        annual.load_annual_artifacts(2024, project_root=tmp_path)
    manifest["stages"]["stage2"]["training_as_of_part"] = 20233
    manifest["holdout_year"] = 2023
    with pytest.raises(ValueError, match="cutoff"):
        annual.load_annual_artifacts(2024, project_root=tmp_path)


def test_partial_local_registration_does_not_change_proposal(replay):
    client, api, requests = replay
    body = requests[20251]
    body["student_api_response"]["data"]["studentSummaryInfo"][0]["SEMESTER_REG_COURSES"] = "3"
    result = post(client, body, EVALUATION_PATH).json()
    assert result["actual_plan"]["code"] == "REGISTRATION_MISMATCH"
    assert result["actual_plan"]["forecast"] is None
    assert result["recommendations"] and api.agpa_client.fetch.call_count == 1


def test_target_and_future_outcomes_are_display_only(replay):
    client, api, requests = replay
    body = requests[20241]
    original = post(client, body, EVALUATION_PATH).json()
    data = body["student_api_response"]["data"]
    for row in data["studentSummaryInfo"]:
        if int(row["PART_ID"]) >= 20241:
            row.update(GPA_POINTS="0", END_AGPA_POINTS="0")
    data["studentDegreeInfo"].update(TOTAL_FAIL_CREDITS="999", TOTAL_REG_CREDITS="999")
    changed = post(client, body, EVALUATION_PATH).json()
    assert changed["recorded"]["actual_agpa"] == 0
    assert changed["actual_plan"] == original["actual_plan"]
    assert changed["metadata"]["input_sha256"] == original["metadata"]["input_sha256"]
    assert changed["recommendations"] == original["recommendations"]


def test_year_without_a_safe_model_never_uses_base(replay, monkeypatch):
    client, api, requests = replay
    monkeypatch.setattr(annual, "load_annual_artifacts", Mock(side_effect=FileNotFoundError))
    result = post(client, requests[20231], EVALUATION_PATH)
    assert result.status_code == 503 and result.json()["error"]["code"] == "MODEL_YEAR_UNAVAILABLE"
    assert not api.engine.artifacts.stage1.grade_model.matrices


def test_comparison_survives_invalid_proposal_and_requires_auth(replay):
    client, api, requests = replay
    body = requests[20251]
    body["courses_api_response"]["data"]["registserRule"].pop("MAX_CREDITS")
    assert client.post(EVALUATION_PATH, json=body).status_code == 401
    result = post(client, body, EVALUATION_PATH).json()
    assert result["status"] == "proposal_unavailable" and not result["recommendations"]
    assert result["actual_plan"]["forecast"]["expected_plan_gpa"] == 2
    assert api.agpa_client.fetch.call_count == 1


def university(monkeypatch, replay):
    client, _, requests = replay
    student = Mock(side_effect=lambda sid, target: requests[target]["student_api_response"])
    courses = Mock(side_effect=lambda sid, degree, target: requests[target]["courses_api_response"])
    history = Mock(side_effect=lambda cutoff: {"part_id": cutoff, "statistics_row_count": 1})
    for name, method in (("student", student), ("courses", courses), ("frozen_history", history)):
        monkeypatch.setattr(HttpClient, name, method)

    def advisor(self, method, path, *, data, **kwargs):
        assert method == "POST" and path == EVALUATION_PATH and data["calculate_agpa"]
        response = post(client, data, path)
        return response.status_code, response.json(), {}

    monkeypatch.setattr(HttpClient, "advisor", advisor)
    monkeypatch.delenv("ADVISOR_UI_INTEGRATION_CONTEXT_FILE", raising=False)
    return student, courses, history


def test_streamlit_discovers_later_terms_from_first_request_and_does_not_replay_on_rerun(replay, monkeypatch):
    student, courses, history = university(monkeypatch, replay)
    app_path = Path(__file__).resolve().parents[2] / "tools/academic_advisor_streamlit/streamlit_app.py"
    app = AppTest.from_file(str(app_path), default_timeout=45).run()
    app.sidebar.radio(key="input_source").set_value("واجهات الجامعة").run()
    app.text_input[0].set_value("student-example")
    app.radio(key="evaluation_scope").set_value("كل الفصول المسجّلة").run()
    app.button(key="run_comparison").click().run()
    assert not app.exception and not app.error
    assert len(app.dataframe) == 10 and len(app.expander) == 3
    assert app.dataframe[0].value["الفصل"].tolist() == ["20231", "20241", "20251"]
    assert [call.args[-1] for call in student.call_args_list] == list(TERMS)
    assert [call.args[-1] for call in courses.call_args_list] == list(TERMS)
    assert [call.args[-1] for call in history.call_args_list] == [20223, 20233, 20243]
    app.run()
    assert student.call_count == 3 and replay[1].agpa_client.fetch.call_count == 4
    app.text_input[0].set_value("different").run()
    assert not app.dataframe


def test_streamlit_explains_the_lower_selected_load_and_displays_agpa(replay, monkeypatch):
    university(monkeypatch, replay)
    replay[2][20251]["courses_api_response"]["data"]["registserRule"]["MAX_CREDITS"] = "9"
    app_path = Path(__file__).resolve().parents[2] / "tools/academic_advisor_streamlit/streamlit_app.py"
    app = AppTest.from_file(str(app_path), default_timeout=45).run()
    app.sidebar.radio(key="input_source").set_value("واجهات الجامعة").run()
    app.text_input[0].set_value("student-example")
    app.radio(key="evaluation_scope").set_value("مقارنة فصل واحد").run()
    app.button(key="run_comparison").click().run()
    assert not app.exception and not app.error
    assert any("السقف 9 ساعة" in item.value and "6 ساعة" in item.value for item in app.info)
    assert app.dataframe[-1].value["course_credits"].sum() == 6
    assert app.dataframe[0].value["التراكمي المتوقع للمقترح"].tolist() == [2.213]


def test_one_missing_term_keeps_later_results(replay, monkeypatch):
    _, _, history = university(monkeypatch, replay)
    history.side_effect = [{"part_id": 20223, "statistics_row_count": 1}, ClientError("unavailable"),
                           {"part_id": 20243, "statistics_row_count": 1}]
    client = HttpClient(Mock(context_file=None))
    result = evaluate_terms(client, "student-example")
    assert result[1]["error"]["code"] == "UPSTREAM_ERROR"
    assert result[0]["status"] == result[2]["status"] == "ok"


def prior_only_responses(requests):
    for target, request in requests.items():
        data = request["student_api_response"]["data"]
        data["studentSummaryInfo"] = [
            row for row in data["studentSummaryInfo"] if int(row["PART_ID"]) < target
        ]
        info = data["studentDegreeInfo"]
        info.pop("SEMESTER_REG_COURSES", None)
        info.update(SEMESTER_REG_CREDITS="6", GPA_POINTS="3.3", END_AGPA_POINTS="3.15")


def test_prior_only_summaries_discover_same_degree_and_show_target_grades(replay, monkeypatch):
    student, courses, history = university(monkeypatch, replay)
    prior_only_responses(replay[2])
    path = paths.STUDENT_COURSE_PATH
    roster = pd.read_parquet(path)
    extra = roster.iloc[:1]
    pd.concat([roster, extra.assign(student_course_id="other-s", student_id="other", part_id=20232),
               extra.assign(student_course_id="other-d", degree_id="other", part_id=20233),
               extra.assign(student_course_id="dropped", register_status="D", finish_status=None, part_id=20242),
               extra.assign(student_course_id="past", part_id=20222)]).to_parquet(path)
    results = evaluate_terms(HttpClient(Mock(context_file=None)), "student-example")
    assert [row["part_id"] for row in results] == list(TERMS)
    assert [call.args[-1] for call in student.call_args_list] == list(TERMS)
    assert [call.args[-1] for call in courses.call_args_list] == list(TERMS)
    assert [call.args[-1] for call in history.call_args_list] == [20223, 20233, 20243]
    for row in results:
        assert row["recorded"] == {"part_id": row["part_id"], "registered_courses": 2,
                                   "registered_credits": "6", "actual_gpa": 3.3, "actual_agpa": 3.15}
        assert row["actual_plan"]["status"] == row["status"] == "ok"
    assert results[0]["actual_plan"]["forecast"]["agpa"]["source"] == "first_semester"
    assert results[-1]["agpa"]["semesterId"] == "20241"


def test_prior_only_target_credits_must_match_local_roster(replay):
    client, api, requests = replay
    prior_only_responses(requests)
    body = requests[20251]
    body["student_api_response"]["data"]["studentDegreeInfo"]["SEMESTER_REG_CREDITS"] = "9"
    result = post(client, body, EVALUATION_PATH).json()
    assert result["recorded"] is None
    assert result["actual_plan"]["code"] == "REGISTRATION_MISMATCH"
    assert result["actual_plan"]["forecast"] is None
    assert result["recommendations"] and api.agpa_client.fetch.call_count == 1


def test_prior_only_target_grades_cannot_change_predictions(replay):
    client, _, requests = replay
    prior_only_responses(requests)
    body = requests[20241]
    original = post(client, body, EVALUATION_PATH).json()
    body["student_api_response"]["data"]["studentDegreeInfo"].update(GPA_POINTS="0", END_AGPA_POINTS="0")
    changed = post(client, body, EVALUATION_PATH).json()
    assert changed["recorded"]["actual_agpa"] == changed["recorded"]["actual_gpa"] == 0
    assert original["recorded"]["actual_agpa"] == 3.15
    assert changed["actual_plan"] == original["actual_plan"]
    assert changed["recommendations"] == original["recommendations"]
    assert changed["metadata"]["input_sha256"] == original["metadata"]["input_sha256"]


def test_missing_statistics_keeps_verified_registration_without_forecast(replay, monkeypatch):
    _, _, history = university(monkeypatch, replay)
    prior_only_responses(replay[2])
    history.side_effect = ClientError("no statistics")
    result, = evaluate_terms(HttpClient(Mock(context_file=None)), "student-example", single_part=20241)
    assert result["error"]["code"] == "UPSTREAM_ERROR"
    assert result["recorded"]["actual_agpa"] == 3.15
    assert len(result["actual_plan"]["courses"]) == 2
    assert result["actual_plan"]["forecast"] is None
    assert "recommendations" not in result
    replay[1].agpa_client.fetch.assert_not_called()


def test_later_summary_fills_missing_registration_date_without_reusing_its_opening(replay, monkeypatch):
    student, courses, _ = university(monkeypatch, replay)
    prior_only_responses(replay[2])
    path = paths.STUDENT_COURSE_PATH
    roster = pd.read_parquet(path)
    roster[roster.part_id != 20241].to_parquet(path)
    results = evaluate_terms(HttpClient(Mock(context_file=None)), "student-example")
    assert [row["part_id"] for row in results] == list(TERMS)
    assert sorted(call.args[-1] for call in student.call_args_list) == list(TERMS)
    assert [call.args[-1] for call in courses.call_args_list] == list(TERMS)
    assert results[1]["recorded"]["actual_agpa"] == 3.15
    assert results[1]["actual_plan"]["code"] == "REGISTRATION_UNAVAILABLE"
    assert results[1]["recommendations"] and results[1]["agpa"]["semesterId"] == "20231"


def test_later_admission_starts_with_20231_then_verifies_first_local_semester(replay, monkeypatch):
    student, courses, _ = university(monkeypatch, replay)
    prior_only_responses(replay[2])
    path = paths.STUDENT_COURSE_PATH
    roster = pd.read_parquet(path)
    roster[roster.part_id > 20231].to_parquet(path)
    for target in (20241, 20251):
        data = replay[2][target]["student_api_response"]["data"]
        data["studentDegreeInfo"].update(START_SEMESTER_ID="20241", START_TOTAL_REG_CREDITS="0" if target == 20241 else "6")
        data["studentSummaryInfo"] = [r for r in data["studentSummaryInfo"] if int(r["PART_ID"]) >= 20241]
    student.side_effect = [ClientError("no enrollment"), replay[2][20241]["student_api_response"],
                           replay[2][20251]["student_api_response"]]
    results = evaluate_terms(HttpClient(Mock(context_file=None)), "student-example")
    assert [row["part_id"] for row in results] == [20241, 20251]
    assert [call.args[-1] for call in student.call_args_list] == list(TERMS)
    assert [call.args[-1] for call in courses.call_args_list] == [20241, 20251]
    assert results[0]["actual_plan"]["forecast"]["agpa"]["source"] == "first_semester"
    assert results[1]["agpa"]["semesterId"] == "20241"


def test_missing_anchor_never_guesses_between_degrees_or_changes_single_term(replay, monkeypatch):
    student, courses, _ = university(monkeypatch, replay)
    path = paths.STUDENT_COURSE_PATH
    roster = pd.read_parquet(path)
    later = roster[roster.part_id > 20231]
    pd.concat([later, later.assign(degree_id="other")]).to_parquet(path)
    student.side_effect = ClientError("no enrollment")
    client = HttpClient(Mock(context_file=None))
    with pytest.raises(ClientError):
        evaluate_terms(client, "student-example")
    with pytest.raises(ClientError, match="no enrollment"):
        evaluate_terms(client, "student-example", "other", single_part=20231)
    assert [call.args[-1] for call in student.call_args_list] == [20231, 20231]
    courses.assert_not_called()


def test_missing_student_response_retains_local_plan_but_never_borrows_a_later_snapshot(replay, monkeypatch):
    student, courses, _ = university(monkeypatch, replay)
    prior_only_responses(replay[2])
    student.side_effect = [replay[2][20231]["student_api_response"], ClientError("no response"),
                           replay[2][20251]["student_api_response"]]
    results = evaluate_terms(HttpClient(Mock(context_file=None)), "student-example")
    assert [row["part_id"] for row in results] == list(TERMS)
    assert [call.args[-1] for call in courses.call_args_list] == [20231, 20251]
    assert results[1]["recorded"]["actual_agpa"] == 3.15
    assert results[1]["error"]["code"] == "UPSTREAM_ERROR"
    assert len(results[1]["actual_plan"]["courses"]) == 2
    assert results[1]["actual_plan"]["forecast"] is None
    assert results[-1]["status"] == "ok"


def test_post_registration_availability_is_flagged_for_display_only(replay, monkeypatch):
    university(monkeypatch, replay)
    client = HttpClient(Mock(context_file=None))
    original, = evaluate_terms(client, "student-example", single_part=20251)
    course = replay[2][20251]["courses_api_response"]["data"]["availableCourses"][-1]
    course.update(IS_REQUESTABLE="N", LAST_REGISTER_SEMESTER_ID="20251", FINISH_STATUS="P")
    result, = evaluate_terms(client, "student-example", single_part=20251)
    assert not original.get("post_registration_availability")
    assert result["post_registration_availability"]
    assert result["actual_plan"] == original["actual_plan"]
