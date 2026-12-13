"""Calculate a plan's university AGPA after inference, independently of local ranking."""
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal, DecimalException, localcontext
from http.client import HTTPException, HTTPSConnection
import json
import os
from pathlib import Path
import re
import ssl
from urllib.parse import urlencode, urlsplit

from src import paths
from src.recommendation.registration_policy import sum_credit_values

from .settings import validate_backend_url
from .validators.common import ApiError, check_record_identity, identifier, number, part


DEFAULT_URL = "https://neptune/api/sis/add/calculateStudentAgpA"
MAX_RESPONSE_BYTES = 65536


class AgpaError(ValueError):
    """Public diagnostic code only. Never include a URL, response body or credential."""


def _previous_registration(summaries, expected):
    if not isinstance(summaries, list):
        raise AgpaError("AGPA_INVALID_HISTORY")
    seen, registered = set(), []
    for row in summaries:
        if not isinstance(row, Mapping):
            raise AgpaError("AGPA_INVALID_HISTORY")
        if (identifier(row.get("STUDENT_ID"), "STUDENT_ID") != expected["student_id"]
                or identifier(row.get("DEGREE_ID"), "DEGREE_ID") != expected["degree_id"]):
            continue
        semester = part(row.get("PART_ID"))
        if semester >= expected["part_id"]:
            continue
        check_record_identity(row, expected, historical=True)
        if semester in seen:
            raise AgpaError("AGPA_DUPLICATE_SEMESTER")
        seen.add(semester)
        if number(row.get("SEMESTER_REG_COURSES"), "SEMESTER_REG_COURSES", integer=True) > 0:
            registered.append(semester)
    if not registered:
        raise AgpaError("AGPA_NO_PREVIOUS_REGISTRATION")
    return max(registered)


def _wire_decimal(value):
    if not value:
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def build_agpa_params(*, student_id, degree_id, part_id, summaries, courses, retake_counts):
    """Use only the selected Stage 2 rows and their raw pre-target ATTEMPTS_COUNT.

    The model's attempt_number may include a withdrawal even when its official
    ATTEMPTS_COUNT is zero. Cohort-level retake counts are unrelated.
    """
    expected = {"student_id": identifier(student_id, "student_id"),
                "degree_id": identifier(degree_id, "degree_id"), "part_id": part(part_id)}
    previous = _previous_registration(summaries, expected)
    if not isinstance(courses, list) or not courses or not isinstance(retake_counts, Mapping):
        raise AgpaError("AGPA_INCOMPLETE_PLAN")
    seen, weighted, increments = set(), [], []
    for row in courses:
        if not isinstance(row, Mapping):
            raise AgpaError("AGPA_INCOMPLETE_PLAN")
        check_record_identity(row, expected)
        course = identifier(row.get("course_id"), "course_id")
        if course in seen:
            raise AgpaError("AGPA_DUPLICATE_COURSE")
        seen.add(course)
        if retake_counts.get(course) is None:
            raise AgpaError("AGPA_MISSING_ATTEMPTS")
        attempts = number(retake_counts[course], "ATTEMPTS_COUNT", integer=True)
        credits = number(row.get("course_credits"), "course_credits")
        points = number(row.get("expected_points"), "expected_points")
        if points > 4 or any(abs(v.as_tuple().exponent) > 1024 for v in (points, credits)):
            raise AgpaError("AGPA_INVALID_PLAN")
        with localcontext() as context:
            context.prec = len(points.as_tuple().digits) + len(credits.as_tuple().digits)
            weighted.append(points * credits)
        if attempts == 0:
            increments.append(credits)
    return {"studentId": student_id, "semesterId": str(previous),
            "gpa": _wire_decimal(sum_credit_values(weighted)),
            "totalSemesterCredits": _wire_decimal(sum_credit_values(increments))}


def _headers(settings, same_origin):
    headers = json.loads(os.getenv("ADVISOR_UI_BACKEND_HEADERS", "{}")) if same_origin else {}
    forbidden = {"host", "content-length", "transfer-encoding", "connection", "content-type"}
    if not isinstance(headers, dict) or any(
        not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", key) or key.lower() in forbidden
        or not isinstance(value, str) or not value or any(ord(c) < 32 or ord(c) == 127 for c in value)
        for key, value in headers.items()
    ):
        raise ValueError
    names = {key.lower() for key in headers}
    token = settings.backend_token or (os.getenv("ADVISOR_UI_BACKEND_TOKEN") if same_origin else None)
    if len(names) != len(headers) or (token and "authorization" in names):
        raise ValueError
    if token:
        headers["Authorization"] = "Bearer " + token
    if "accept" not in names:
        headers["Accept"] = "application/json"
    return headers


@dataclass(frozen=True)
class AgpaClient:
    """One trusted HTTPS destination, no proxy, redirect, retry or TLS bypass."""

    url: str = field(default=DEFAULT_URL, repr=False)
    timeout: float = 10.0
    headers: dict = field(default_factory=dict, repr=False)
    ca_bundle: Path | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls, settings):
        url = os.getenv("ADVISOR_AGPA_API_URL", DEFAULT_URL)
        try:
            endpoint = urlsplit(url)
            student = urlsplit(os.getenv("ADVISOR_UI_STUDENT_API_URL", ""))
            same_origin = (student.scheme == endpoint.scheme == "https"
                           and student.hostname == endpoint.hostname
                           and (student.port or 443) == (endpoint.port or 443))
            ca = os.getenv("ADVISOR_AGPA_CA_BUNDLE") or (
                os.getenv("ADVISOR_UI_BACKEND_CA_BUNDLE") if same_origin else None)
            return cls(url, settings.api_timeout_seconds, _headers(settings, same_origin),
                       paths.PROJECT_ROOT / Path(ca).expanduser() if ca else None)
        except ValueError:
            # A configuration error in this optional call must not disable recommendations.
            return cls(url="")

    def fetch(self, params):
        try:
            validate_backend_url(self.url)
            target = urlsplit(self.url)
            context = ssl.create_default_context(cafile=self.ca_bundle)
        except (OSError, ValueError):
            raise AgpaError("AGPA_CONFIGURATION_ERROR") from None
        conn = HTTPSConnection(target.hostname, target.port, timeout=self.timeout, context=context)
        try:
            conn.request("GET", (target.path or "/") + "?" + urlencode(params), headers=self.headers)
            response = conn.getresponse()
            if not 200 <= response.status < 300:
                raise AgpaError("AGPA_HTTP_ERROR")
            body = response.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
                raise AgpaError("AGPA_RESPONSE_TOO_LARGE")
        finally:
            conn.close()
        try:
            value = json.loads(body, parse_float=Decimal, parse_int=Decimal)
        except (ValueError, DecimalException, RecursionError):
            raise AgpaError("AGPA_INVALID_JSON") from None
        if isinstance(value, dict):
            if value.get("success") is False:
                raise AgpaError("AGPA_REJECTED")
            if value.get("success") is not True:
                raise AgpaError("AGPA_INVALID_RESPONSE")
            value = value.get("data")
        if not isinstance(value, Decimal) or not value.is_finite() or not 0 <= value <= 4:
            raise AgpaError("AGPA_INVALID_RESPONSE")
        return float(value)


def calculate_agpa(client, **plan):
    """Return a separate, non-identifying result even when the university is unavailable."""
    result = {"status": "unavailable"}
    try:
        params = build_agpa_params(**plan)
        result.update({k: v for k, v in params.items() if k != "studentId"})
        if client is None:
            raise AgpaError("AGPA_NOT_CONFIGURED")
        result.update(status="ok", value=client.fetch(params))
    except AgpaError as error:
        result["code"] = str(error)
    except ApiError as error:
        result["code"] = error.issue["code"]
    except TimeoutError:
        result["code"] = "AGPA_TIMEOUT"
    except ssl.SSLError:
        result["code"] = "AGPA_TLS_ERROR"
    except (OSError, HTTPException):
        result["code"] = "AGPA_CONNECTION_ERROR"
    except (ValueError, ArithmeticError):
        result["code"] = "AGPA_INVALID_INPUT"
    return result
