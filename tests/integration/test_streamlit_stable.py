import json
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from src import paths
from src.recommendation.two_stage_engine import TwoStagePlanRecommender
from tests.integration.test_api_stable import api_client
from tests.synthetic_api import sample_catalog
from tools.academic_advisor_streamlit.ui_client import HttpClient


APP = Path(__file__).resolve().parents[2] / "tools/academic_advisor_streamlit/streamlit_app.py"


def test_initial_ui_loads_without_models_or_upstream_connections():
    app = AppTest.from_file(str(APP), default_timeout=20).run()
    assert len(app.exception) == 0
    assert app.title[0].value == "Academic Advisor — Stable"
    assert app.sidebar.radio[0].value == "JSON محلي"


def test_a_new_invalid_request_clears_the_previous_evaluation():
    app = AppTest.from_file(str(APP), default_timeout=20).run()
    app.session_state["evaluation"] = {"old": "must not remain visible"}
    app.button(key="run_evaluation").click().run()
    assert len(app.exception) == 0
    assert "evaluation" not in app.session_state
    assert len(app.error) == 1


def test_ui_compares_actual_courses_with_only_the_best_recommendation(api_client, monkeypatch, tmp_path):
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

    def advisor(self, method, path, *, data=None, admin=False):
        assert data["top_k"] == 1
        response = client.request(method, path, json=data,
                                  headers={"X-API-Key": "synthetic-service"})
        return response.status_code, response.json(), dict(response.headers)

    monkeypatch.setattr(HttpClient, "advisor", advisor)
    app = AppTest.from_file(str(APP), default_timeout=20).run()
    app.radio(key="local_json_source").set_value("طلب توصية كامل").run()
    app.text_area[0].set_value(json.dumps(request))
    app.button(key="run_evaluation").click().run()
    assert not app.exception and not app.error
    plans = app.session_state["evaluation"]["result"]["recommendations"]
    assert [plan["rank"] for plan in plans] == [1]
    assert len(app.dataframe) == 2
    actual, recommended = [table.value for table in app.dataframe]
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
    assert [(metric.label, metric.value) for metric in app.metric] == [
        ("إجمالي الساعات", "6"), ("المعدل الفصلي من 4", "3.60"), ("ساعات الرسوب المتوقعة", "1.20"),
        ("إجمالي الساعات", "3"), ("المعدل الفصلي من 4", "2.00"), ("ساعات الرسوب المتوقعة", "0.60"),
    ]

    monkeypatch.setattr(paths, "TWO_STAGE_MANIFEST_PATH", tmp_path / "missing-manifest.json")
    app.run()
    assert not app.exception and not app.error
    assert any("خطر الرسوب للخطة الفعلية غير متاح" in warning.value for warning in app.warning)
    assert len(app.dataframe) == 2
    actual_without_model = app.dataframe[0].value.set_index("course_id").loc[actual_ids]
    assert actual_without_model["mark"].tolist() == actual_marks
    assert actual_without_model["fail_risk_pct"].isna().all()
    assert app.metric[2].value == "—"
    pd.testing.assert_frame_equal(app.dataframe[1].value, recommended)


@pytest.mark.parametrize("target", [20251, 20252], ids=["matching-semester", "different-semester"])
def test_ui_accepts_saved_university_replies_offline(api_client, monkeypatch, tmp_path, target):
    client, _, request = api_client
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
    courses = request["courses_api_response"]
    courses["data"]["registserRule"]["MAX_CREDITS"] = str(request["target_credits"])

    def unexpectedly_called(*args, **kwargs):
        pytest.fail("Saved university replies must not be fetched over HTTP")

    for name in ("student", "courses", "frozen_history"):
        monkeypatch.setattr(HttpClient, name, unexpectedly_called)

    submitted = []

    def advisor(self, method, path, *, data=None, admin=False):
        submitted.append(data)
        response = client.request(method, path, json=data, headers={"X-API-Key": "synthetic-service"})
        return response.status_code, response.json(), dict(response.headers)

    monkeypatch.setattr(HttpClient, "advisor", advisor)
    app = AppTest.from_file(str(APP), default_timeout=20).run()
    app.number_input(key="saved_target_part").set_value(target)
    app.number_input(key="saved_history_part").set_value(20243)
    for key, name, response in (
        ("saved_student", "Student_degree_info", request["student_api_response"]),
        ("saved_courses", "creditlimits", courses),
    ):
        app.file_uploader(key=key).set_value((name, json.dumps(response).encode("utf-8"), "application/json"))
    app.button(key="run_evaluation").click().run()

    assert not app.exception
    if target != request["part_id"]:
        assert not submitted and "لا يطابق الفصل المطلوب" in app.error[0].value
        return
    assert not app.error and len(submitted) == 1
    assert submitted[0]["source_contexts"] == {"student": identity, "courses": identity}
    assert submitted[0]["target_credits"] == str(request["target_credits"])
    result = app.session_state["evaluation"]["result"]
    assert result["status"] == "ok"
    assert (result["part_id"], result["history_as_of_part"]) == (20251, 20243)
    assert any("الفصل المستهدف 20251 · التاريخ حتى الفصل 20243" == caption.value for caption in app.caption)
