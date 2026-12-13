from concurrent.futures import Future
from copy import deepcopy
import json
from pathlib import Path
from threading import Event
from unittest.mock import Mock, call

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from src import paths
from src.recommendation.two_stage_engine import TwoStagePlanRecommender
from tests.integration.test_api_stable import api_client
from tests.synthetic_api import sample_catalog
from tools.academic_advisor_streamlit import demo
from tools.academic_advisor_streamlit.ui_client import HttpClient


APP = Path(__file__).resolve().parents[2] / "tools/academic_advisor_streamlit/streamlit_app.py"


def set_saved_replies(app, request, *, target=None):
    app.number_input(key="saved_target_part").set_value(request["part_id"] if target is None else target)
    app.number_input(key="saved_history_part").set_value(request["history_as_of_part"])
    courses = deepcopy(request["courses_api_response"])
    courses["data"]["registserRule"]["MAX_CREDITS"] = str(request["target_credits"])
    for widget, response in (("saved_student", request["student_api_response"]), ("saved_courses", courses)):
        app.file_uploader(key=widget).set_value((f"{widget}.json", json.dumps(response).encode(), "application/json"))


def mock_university_replies(monkeypatch, request):
    courses = deepcopy(request["courses_api_response"])
    courses["data"]["registserRule"]["MAX_CREDITS"] = str(request["target_credits"])
    upstream = Mock()
    upstream.student.return_value = request["student_api_response"]
    upstream.courses.return_value = courses
    upstream.frozen_history.return_value = {"part_id": request["history_as_of_part"], "statistics_row_count": 1}
    for name in ("student", "courses", "frozen_history"):
        monkeypatch.setattr(HttpClient, name, getattr(upstream, name))
    return upstream


def mock_demo_service(monkeypatch, tmp_path, engine, catalog):
    service = demo.DemoService(engine=engine, catalog=catalog, grade_scale=engine.artifacts.grade_scale)
    manifest = tmp_path / "demo-manifest.json"
    manifest.write_text(str(manifest), encoding="utf-8")
    monkeypatch.setattr(paths, "DEMO_MANIFEST_PATH", manifest)
    monkeypatch.setattr(demo, "load_demo_service", lambda: service)
    return service


def test_initial_ui_loads_without_models_or_upstream_connections():
    app = AppTest.from_file(str(APP), default_timeout=20).run()
    assert len(app.exception) == 0
    assert app.title[0].value == "Academic Advisor — Stable"
    source = app.sidebar.radio(key="input_source")
    assert source.value == "JSON محلي"
    assert source.options == ["JSON محلي", "واجهات الجامعة"]
    assert not app.sidebar.checkbox and not app.text_area
    assert {uploader.key for uploader in app.file_uploader} == {"saved_student", "saved_courses"}


def test_a_new_invalid_request_clears_the_previous_evaluation():
    app = AppTest.from_file(str(APP), default_timeout=20).run()
    app.session_state["evaluation"] = {"old": "must not remain visible"}
    app.button(key="run_evaluation").click().run()
    assert len(app.exception) == 0
    assert "evaluation" not in app.session_state
    assert len(app.error) == 1


def test_local_demo_scores_two_students_without_http_or_holdout_rows(api_client, monkeypatch, tmp_path):
    _, engine, request = api_client
    service = mock_demo_service(monkeypatch, tmp_path, engine, sample_catalog(request))
    monkeypatch.setattr(paths, "TEMPORAL_TEST_FEATURES_PATH", tmp_path / "missing-holdout.parquet")
    monkeypatch.setattr(paths, "TWO_STAGE_MANIFEST_PATH", tmp_path / "missing-manifest.json")
    monkeypatch.setattr(paths, "STUDENT_COURSE_PATH", tmp_path / "no-registration.parquet")
    monkeypatch.setenv("ADVISOR_UI_HISTORY_METHOD", "invalid")
    monkeypatch.setattr(HttpClient, "__init__", lambda *a, **k: pytest.fail("JSON must use local scoring"))

    app = AppTest.from_file(str(APP), default_timeout=20).run()
    app.sidebar.button(key="health").click().run()
    assert app.sidebar.success
    set_saved_replies(app, request)
    app.button(key="run_evaluation").click().run()

    assert not app.exception and not app.error
    assert app.session_state["evaluation"]["result"]["status"] == "ok"
    assert len(app.dataframe) == 3
    assert app.dataframe[1].value.empty
    assert app.dataframe[2].value["fail_risk_pct"].notna().all()
    assert next(m.value for m in app.metric if m.label == "المعدل الفصلي المتوقع من 4") == "—"

    state = app.session_state["evaluation"]
    future = Future()
    future.set_result(state["result"])
    app.session_state["pending_demo"] = (future, {**state, "result": None})
    with monkeypatch.context() as duplicate_click:
        duplicate_click.setattr(service, "submit_recommendation",
                                 lambda *args: pytest.fail("A rerun must reuse the pending demo result"))
        app.button(key="run_evaluation").click().run()
    assert not app.exception and not app.error
    assert "pending_demo" not in app.session_state
    assert len(app.dataframe) == 3

    app.session_state["pending_demo"] = (future, state)
    new_request = json.loads(json.dumps(request).replace("student-example", "other-student-example"))
    set_saved_replies(app, new_request)
    app.run()
    assert not app.dataframe
    assert "evaluation" not in app.session_state and "pending_demo" not in app.session_state

    app.button(key="run_evaluation").click().run()
    assert not app.exception and not app.error
    assert app.session_state["evaluation"]["request"]["student_id"] == "other-student-example"
    assert len(app.dataframe) == 3

    app.number_input(key="saved_history_part").set_value(20251)
    app.button(key="run_evaluation").click().run()
    assert not app.exception and len(app.error) == 1
    assert "INVALID_HISTORY_CUTOFF" in app.json[0].value
    assert "evaluation" not in app.session_state

    invalid = deepcopy(new_request)
    courses = invalid["courses_api_response"]["data"]["availableCourses"]
    courses[0].pop("REQUIREMENT_PASSED_CREDITS")
    set_saved_replies(app, invalid)
    app.button(key="run_evaluation").click().run()
    assert not app.exception and not app.dataframe
    assert "ساعات المتطلبات المجتازة" in app.error[0].value
    assert "INVALID_NUMBER" in app.json[0].value

    set_saved_replies(app, request)
    app.button(key="run_evaluation").click().run()
    assert not app.exception and not app.error
    assert len(app.dataframe) == 3
    assert app.session_state["evaluation"]["request"]["student_id"] == request["student_id"]

    app.sidebar.radio(key="input_source").set_value("واجهات الجامعة").run()
    assert not app.exception and not app.dataframe
    assert "evaluation" not in app.session_state


def test_demo_worker_queues_another_request_while_scoring(monkeypatch):
    service = demo.DemoService()
    started, release, second_started = Event(), Event(), Event()

    def recommend(request):
        if request == "first":
            started.set()
            assert release.wait(5)
        else:
            second_started.set()
        return request

    monkeypatch.setattr(service, "recommend", recommend)
    first = service.submit_recommendation("first")
    try:
        assert started.wait(5)
        second = service.submit_recommendation("second")
        assert not second_started.is_set()
    finally:
        release.set()

    assert first.result(timeout=5) == "first"
    assert second.result(timeout=5) == "second"


@pytest.mark.parametrize("local_demo", [False, True], ids=["university-api", "saved-json"])
def test_ui_compares_actual_courses_with_only_the_best_recommendation(api_client, monkeypatch, tmp_path, local_demo):
    client, engine, request = api_client
    identity = {key: request[key] for key in ("student_id", "degree_id", "part_id")}
    actual_ids = ["synthetic-course-2", "synthetic-course-3"]
    actual_marks = [73, 87]
    actual_rows = [
        {**identity, "course_id": course_id, "course_name_sl": f"Registered course {index}",
         "course_credits": 3.0, "register_status": "R", "finish_status": "P",
         "final_mark": mark, "points": points, "in_gpa": "Y"}
        for index, (course_id, mark, points) in enumerate(zip(actual_ids, actual_marks, [3.0, 4.0]))
    ]
    other_degree = {**actual_rows[0], "degree_id": "other-degree", "final_mark": 99}
    catalog = sample_catalog(request).assign(course_name_sl="Catalog name")
    for path_name, table in {
        "STUDENT_COURSE_PATH": pd.DataFrame([*actual_rows, other_degree]),
        "CLEAN_STUDENT_STATUS_PATH": pd.DataFrame([{**identity, "gpa_points": 3.6}]),
        "CLEAN_STUDENT_COURSE_PATH": pd.DataFrame([
            {**identity, "part_id": 20243, "course_id": actual_ids[0], "attempt_number": 1},
        ]),
        "CLEAN_DEGREE_COURSE_PATH": catalog,
    }.items():
        path = tmp_path / f"{path_name}.parquet"
        table.to_parquet(path)
        monkeypatch.setattr(paths, path_name, path)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(str(manifest), encoding="utf-8")
    monkeypatch.setattr(paths, "TWO_STAGE_MANIFEST_PATH", manifest)
    monkeypatch.setattr(TwoStagePlanRecommender, "load", classmethod(lambda cls: engine))
    if local_demo:
        service = mock_demo_service(monkeypatch, tmp_path, engine, catalog)
    else:
        monkeypatch.setattr(demo, "load_demo_service", lambda: pytest.fail("University input must use FastAPI"))
    upstream = mock_university_replies(monkeypatch, request)

    def advisor(self, method, path, *, data=None, admin=False):
        assert not local_demo
        assert (method, path) == ("POST", "/api/v1/recommendations")
        assert data["top_k"] == 1
        response = client.request(method, path, json=data,
                                  headers={"X-API-Key": "synthetic-service"})
        return response.status_code, response.json(), dict(response.headers)

    monkeypatch.setattr(HttpClient, "advisor", advisor)
    app = AppTest.from_file(str(APP), default_timeout=20).run()
    if local_demo:
        set_saved_replies(app, request)
    else:
        app.sidebar.radio(key="input_source").set_value("واجهات الجامعة").run()
        app.text_input[0].set_value(request["student_id"])
    app.button(key="run_evaluation").click().run()
    assert not app.exception and not app.error
    expected_fetches = [
        call.student(identity["student_id"], identity["part_id"]),
        call.courses(identity["student_id"], identity["degree_id"], identity["part_id"]),
        call.frozen_history(request["history_as_of_part"]),
    ]
    assert upstream.mock_calls == ([] if local_demo else expected_fetches)
    plans = app.session_state["evaluation"]["result"]["recommendations"]
    assert [plan["rank"] for plan in plans] == [1]
    assert len(app.dataframe) == (3 if local_demo else 2)
    actual, recommended = app.dataframe[0].value, app.dataframe[-1].value
    assert list(actual.columns) == list(recommended.columns) == [
        "course_id", "course_name", "course_credits", "mark", "fail_risk_pct",
    ]
    assert sorted(actual["course_id"]) == actual_ids
    actual = actual.set_index("course_id").loc[actual_ids]
    assert actual["course_name"].tolist() == ["Registered course 0", "Registered course 1"]
    assert actual["mark"].tolist() == actual_marks
    assert actual["course_credits"].tolist() == [3, 3]
    assert actual["fail_risk_pct"].tolist() == pytest.approx([20, 20])
    assert recommended["course_id"].tolist() == [plans[0]["courses"][0]["course_id"]]
    assert recommended["mark"].tolist() == [60]
    assert recommended["course_credits"].tolist() == [3]
    assert recommended["fail_risk_pct"].tolist() == pytest.approx([20])
    actual_gpa_label = "المعدل الفصلي المسجّل من 4" if local_demo else "المعدل الفصلي من 4"
    forecast_metrics = []
    if local_demo:
        assert app.subheader[1].value == "توقّع الخطة الفعلية"
        forecast = app.dataframe[1].value.set_index("course_id").loc[actual_ids]
        assert forecast["mark"].tolist() == [60, 60]
        pd.testing.assert_frame_equal(forecast.drop(columns="mark"), actual.drop(columns="mark"))
        forecast_metrics = [
            ("إجمالي الساعات", "6"), ("المعدل الفصلي المتوقع من 4", "2.00"), ("ساعات الرسوب المتوقعة", "1.20"),
        ]
    assert [(metric.label, metric.value) for metric in app.metric] == [
        ("إجمالي الساعات", "6"), (actual_gpa_label, "3.60"), ("ساعات الرسوب المتوقعة", "1.20"),
        *forecast_metrics,
        ("إجمالي الساعات", "3"), ("المعدل الفصلي من 4", "2.00"), ("ساعات الرسوب المتوقعة", "0.60"),
    ]

    if local_demo:
        def unavailable_forecast(*args, **kwargs):
            raise ValueError("Observed plan prediction unavailable")

        monkeypatch.setattr(service, "score_observed", unavailable_forecast)
    else:
        monkeypatch.setattr(paths, "TWO_STAGE_MANIFEST_PATH", tmp_path / "missing-manifest.json")
    app.run()
    assert not app.exception and not app.error
    assert any("خطر الرسوب للخطة الفعلية" in warning.value for warning in app.warning)
    if local_demo:
        assert app.metric[1].value == "3.60"
        assert app.metric[4].value == "—"
        assert app.dataframe[1].value.set_index("course_id").loc[actual_ids, "mark"].isna().all()
    assert len(app.dataframe) == (3 if local_demo else 2)
    actual_without_model = app.dataframe[0].value.set_index("course_id").loc[actual_ids]
    assert actual_without_model["mark"].tolist() == actual_marks
    assert actual_without_model["fail_risk_pct"].isna().all()
    assert app.metric[2].value == "—"
    pd.testing.assert_frame_equal(app.dataframe[-1].value, recommended)


@pytest.mark.parametrize("target", [20251, 20252], ids=["matching-semester", "different-semester"])
def test_ui_accepts_saved_university_replies_offline(api_client, monkeypatch, tmp_path, target):
    _, engine, request = api_client
    service = mock_demo_service(monkeypatch, tmp_path, engine, sample_catalog(request))
    identity = {key: request[key] for key in ("student_id", "degree_id", "part_id")}
    context = request["integration_context"]
    context_file = tmp_path / "context.json"
    context_file.write_text(json.dumps({
        "identity": identity,
        "student": {key: context[key] for key in ("student_values", "total_reg_credits_source")},
        "courses": {"registration_policy": context["registration_policy"]},
    }), encoding="utf-8")
    monkeypatch.setenv("ADVISOR_UI_INTEGRATION_CONTEXT_FILE", str(context_file))
    monkeypatch.setattr(paths, "STUDENT_COURSE_PATH", tmp_path / "no-registration.parquet")
    submit = Mock(wraps=service.submit_recommendation)
    monkeypatch.setattr(service, "submit_recommendation", submit)
    app = AppTest.from_file(str(APP), default_timeout=20).run()
    set_saved_replies(app, request, target=target)
    app.button(key="run_evaluation").click().run()

    assert not app.exception
    if target != request["part_id"]:
        submit.assert_not_called()
        assert "لا يطابق الفصل المطلوب" in app.error[0].value
        return
    assert not app.error
    submit.assert_called_once()
    submitted = submit.call_args.args[0]
    assert submitted["source_contexts"] == {"student": identity, "courses": identity}
    assert submitted["target_credits"] == request["target_credits"]
    policy = submitted["integration_context"]["registration_policy"]
    assert policy["source"] == context["registration_policy"]["source"]
    assert policy["requirement_group_modes"] == context["registration_policy"]["requirement_group_modes"]
    result = app.session_state["evaluation"]["result"]
    assert result["status"] == "ok"
    assert (result["metadata"]["part_id"], result["metadata"]["history_as_of_part"]) == (20251, 20243)
    assert any("الفصل المستهدف 20251 · التاريخ حتى الفصل 20243" == caption.value for caption in app.caption)


def test_university_mode_reports_unready_fastapi_without_using_demo(api_client, monkeypatch):
    _, _, request = api_client
    mock_university_replies(monkeypatch, request)
    monkeypatch.setattr(demo, "load_demo_service", lambda: pytest.fail("University input must use FastAPI"))
    monkeypatch.setattr(HttpClient, "health", lambda self: (200, {
        "model_readiness": {"ready": False}, "recommendation_readiness": {"ready": False},
    }))
    monkeypatch.setattr(HttpClient, "advisor", lambda *args, **kwargs: (
        503, {"error": {"code": "DEPENDENCY_UNAVAILABLE"}}, {},
    ))

    app = AppTest.from_file(str(APP), default_timeout=20).run()
    app.sidebar.radio(key="input_source").set_value("واجهات الجامعة").run()
    app.sidebar.button(key="health").click().run()
    assert "حزمة نماذج التوصية" in app.sidebar.warning[0].value
    app.text_input[0].set_value(request["student_id"])
    app.button(key="run_evaluation").click().run()
    assert not app.exception and not app.dataframe
    assert "فحص جاهزية الخدمة" in app.error[0].value
    assert "DEPENDENCY_UNAVAILABLE" in app.json[0].value
