"""Synthetic, network-free university AGPA contract checks."""
from copy import deepcopy
from decimal import Decimal
import ssl
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from src.api import agpa
from src.api.settings import ApiSettings


def summary(term, registered="3", **kwargs):
    return {"STUDENT_ID": "00.01", "DEGREE_ID": "D", "PART_ID": str(term),
            "SEMESTER_REG_COURSES": registered, **kwargs}


@pytest.fixture
def plan():
    return {
        "student_id": "00.01", "degree_id": "D", "part_id": 20251,
        "summaries": [summary(20242), summary(20243, "0"), summary(20241)],
        "courses": [
            {"course_id": "A", "course_credits": "4", "expected_points": 2.5, "predicted_mark": 99},
            {"course_id": "B", "course_credits": "3", "expected_points": 2},
            {"course_id": "C", "course_credits": 4, "expected_points": 1.0},
        ],
        "retake_counts": {"A": 0, "B": "1", "C": 0},
    }


def test_sends_four_parameters_once_without_changing_the_plan(plan):
    original = deepcopy(plan)
    client = Mock()
    client.fetch.return_value = 2.35
    result = agpa.calculate_agpa(client, **plan)
    fields = {"semesterId": "20242", "gpa": "20", "totalSemesterCredits": "8"}
    client.fetch.assert_called_once_with({"studentId": "00.01", **fields})
    assert result == {"status": "ok", "value": 2.35, **fields}
    assert plan == original


def test_only_earlier_registered_semesters_of_matching_degree_and_student(plan):
    plan["summaries"].extend([summary(20251), summary(20252), summary(20243, DEGREE_ID="X"),
                              summary(20243, STUDENT_ID="Y")])
    assert agpa.build_agpa_params(**plan)["semesterId"] == "20242"
    plan["summaries"][1]["SEMESTER_REG_COURSES"] = 1
    assert agpa.build_agpa_params(**plan)["semesterId"] == "20243"


def test_fractional_credits_repeated_courses_and_zero_points(plan):
    plan["courses"][0].update(course_credits=Decimal("3.125"), expected_points="2.67")
    plan["courses"][1].update(expected_points=0)
    plan["retake_counts"].update(A=2, C=3)
    params = agpa.build_agpa_params(**plan)
    assert params["gpa"] == "12.34375"
    assert params["totalSemesterCredits"] == "0"


@pytest.mark.parametrize("mutate", [
    lambda p: p.update(summaries=[]),
    lambda p: p.update(summaries=[summary(20251), summary(20243, "0")]),
    lambda p: p["summaries"].append(summary(20242)),
    lambda p: p["summaries"][0].pop("SEMESTER_REG_COURSES"),
    lambda p: p.update(student_id=1),
    lambda p: p.update(courses=[]),
    lambda p: p["courses"].append(p["courses"][0]),
    lambda p: p["courses"][0].update(degree_id="other"),
    lambda p: p["courses"][0].update(expected_points="NaN"),
    lambda p: p["courses"][0].update(expected_points=4.01),
    lambda p: p["courses"][0].pop("expected_points"),
    lambda p: p["courses"][0].update(course_credits=-1),
    lambda p: p["courses"][0].update(course_credits="inf"),
    lambda p: p["retake_counts"].pop("A"),
    lambda p: p["retake_counts"].update(A=-1),
    lambda p: p["retake_counts"].update(A=1.5),
])
def test_incomplete_or_conflicting_input_never_calls_university(plan, mutate):
    mutate(plan)
    client = Mock()
    result = agpa.calculate_agpa(client, **plan)
    assert result["status"] == "unavailable"
    assert "value" not in result and result["code"]
    client.fetch.assert_not_called()


@pytest.fixture
def connection(monkeypatch):
    transport = Mock()
    monkeypatch.setattr(agpa, "HTTPSConnection", transport)
    response = transport.return_value.getresponse.return_value
    response.status = 200
    response.read.return_value = b"2.213"
    return transport


def test_authenticated_query_no_redirect_or_local_key_and_verified_tls(connection, monkeypatch, plan):
    monkeypatch.setenv("ADVISOR_UI_STUDENT_API_URL", "https://neptune/student")
    monkeypatch.setenv("ADVISOR_UI_BACKEND_HEADERS", '{"X-Upstream":"synthetic"}')
    monkeypatch.setenv("ADVISOR_UI_DEV_INSECURE_TLS_HOST", "neptune")
    client = agpa.AgpaClient.from_env(ApiSettings(service_key="local", backend_token="upstream"))
    assert agpa.calculate_agpa(client, **plan)["value"] == 2.213
    assert connection.call_args.args[0] == "neptune"
    assert connection.call_args.kwargs["context"].verify_mode == ssl.CERT_REQUIRED
    assert connection.call_args.kwargs["timeout"] == 10
    conn = connection.return_value
    method, url = conn.request.call_args.args
    assert method == "GET"
    assert urlsplit(url).path == "/api/sis/add/calculateStudentAgpA"
    assert parse_qs(urlsplit(url).query) == {"studentId": ["00.01"], "semesterId": ["20242"],
                                           "gpa": ["20"], "totalSemesterCredits": ["8"]}
    headers = conn.request.call_args.kwargs["headers"]
    assert headers["Authorization"] == "Bearer upstream"
    assert headers["X-Upstream"] == "synthetic"
    assert "local" not in str(headers)
    conn.close.assert_called_once()


def test_credentials_not_inherited_from_different_origin(connection, monkeypatch, plan):
    monkeypatch.setenv("ADVISOR_UI_STUDENT_API_URL", "https://university.example/student")
    monkeypatch.setenv("ADVISOR_UI_BACKEND_HEADERS", '{"X-Upstream":"synthetic"}')
    monkeypatch.setenv("ADVISOR_UI_BACKEND_TOKEN", "private")
    client = agpa.AgpaClient.from_env(ApiSettings())
    agpa.calculate_agpa(client, **plan)
    headers = connection.return_value.request.call_args.kwargs["headers"]
    assert "X-Upstream" not in headers and "Authorization" not in headers


@pytest.mark.parametrize("body,expected", [
    (b'{"success":true,"data":2.7949193548387097}', 2.7949193548387097),
    (b'{"success":true,"data":2}', 2.0),
    (b'{"success":true,"data":0}', 0.0),
    (b'{"success":true,"data":4}', 4.0),
    (b"0", 0.0),
    (b"2.213", 2.213),
])
def test_numeric_agpa_envelope_and_direct_response(connection, plan, body, expected):
    connection.return_value.getresponse.return_value.read.return_value = body
    result = agpa.calculate_agpa(agpa.AgpaClient(), **plan)
    assert result["status"] == "ok" and result["value"] == expected
    assert type(result["value"]) is float
    assert "code" not in result


@pytest.mark.parametrize("status,body,error,expected", [
    (302, b"", None, "AGPA_HTTP_ERROR"),
    (500, b"", None, "AGPA_HTTP_ERROR"),
    (200, b"<html>private</html>", None, "AGPA_INVALID_JSON"),
    (200, b'{"success":false,"error":"private"}', None, "AGPA_REJECTED"),
    (200, b'{"success":false,"data":2}', None, "AGPA_REJECTED"),
    (200, b'{"data":2}', None, "AGPA_INVALID_RESPONSE"),
    (200, b'{"success":1,"data":2}', None, "AGPA_INVALID_RESPONSE"),
    (200, b'{"success":"true","data":2}', None, "AGPA_INVALID_RESPONSE"),
    (200, b'{"success":true}', None, "AGPA_INVALID_RESPONSE"),
    (200, b'{"success":true,"data":null}', None, "AGPA_INVALID_RESPONSE"),
    (200, b'{"success":true,"data":false}', None, "AGPA_INVALID_RESPONSE"),
    (200, b'{"success":true,"data":"2.213"}', None, "AGPA_INVALID_RESPONSE"),
    (200, b'{"success":true,"data":{"agpa":2}}', None, "AGPA_INVALID_RESPONSE"),
    (200, b'{"success":true,"data":-0.01}', None, "AGPA_INVALID_RESPONSE"),
    (200, b'{"success":true,"data":4.001}', None, "AGPA_INVALID_RESPONSE"),
    (200, b'{"success":true,"data":NaN}', None, "AGPA_INVALID_RESPONSE"),
    (200, b"4.1", None, "AGPA_INVALID_RESPONSE"),
    (200, b"-0.02", None, "AGPA_INVALID_RESPONSE"),
    (200, b"true", None, "AGPA_INVALID_RESPONSE"),
    (200, b'"2.213"', None, "AGPA_INVALID_RESPONSE"),
    (200, b"NaN", None, "AGPA_INVALID_RESPONSE"),
    pytest.param(200, b"x" * 65537, None, "AGPA_RESPONSE_TOO_LARGE", id="oversized"),
    (200, b"", TimeoutError("private"), "AGPA_TIMEOUT"),
    (200, b"", OSError("private"), "AGPA_CONNECTION_ERROR"),
    (200, b"", ssl.SSLError("private"), "AGPA_TLS_ERROR"),
])
def test_isolates_failures_without_raw_payload_identifiers_or_retries(
        plan, connection, status, body, error, expected):
    conn = connection.return_value
    conn.getresponse.side_effect = error
    conn.getresponse.return_value.status = status
    conn.getresponse.return_value.read.return_value = body
    result = agpa.calculate_agpa(agpa.AgpaClient(), **plan)
    assert result["status"] == "unavailable" and result["code"] == expected
    assert "value" not in result and "private" not in str(result) and "00.01" not in str(result)
    conn.request.assert_called_once()
    conn.close.assert_called_once()
