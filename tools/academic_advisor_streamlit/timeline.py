"""Replay only enrolled terms. Keep a failure in one term local to that term."""
from src.api.adapters.history import adapt_history_delta
from src.api.schemas import HistoryDeltaRequest
from src.api.timeline_data import (
    actual_registration, local_registration_dates, recorded_registration, registered_terms,
)
from src.api.validators.common import ApiError, identifier, number, part
from src.features.frozen_history import previous_academic_part
from .ui_client import ClientError, load_context, student_degree_id
from .views import combine_request


START_PART = 20231
EVALUATION_PATH = "/api/v1/semester-evaluations"


def _include_discovered_history(student, first, student_id, degree, target):
    """Keep the per-term opening record, even if its own summary is only partial."""
    registered_terms(student, student_id=student_id, degree_id=degree, part_id=target)
    data = student["data"]
    by_term = {part(row["PART_ID"]): row for row in data["studentSummaryInfo"]}
    for row in first["data"]["studentSummaryInfo"]:
        semester = part(row["PART_ID"])
        if semester > target:
            continue
        current = by_term.get(semester)
        if current is None:
            by_term[semester] = row
            continue
        merged = dict(current)
        for field in ("SEMESTER_REG_COURSES", "SEMESTER_REG_CREDITS", "GPA_POINTS", "END_AGPA_POINTS"):
            if row.get(field) is None:
                continue
            if current.get(field) is None:
                merged[field] = row[field]
            elif number(row[field], field) != number(current[field], field):
                raise ClientError("تعارضت بيانات التسجيل أو المعدل بين الملخص وردّ الفصل.")
        by_term[semester] = merged
    return {**student, "data": {**data, "studentSummaryInfo": list(by_term.values())}}


def verify_remote_history(history, cutoff):
    if int(history.get("part_id", -1)) != int(cutoff):
        raise ValueError("History API returned a different cutoff.")
    if "statistics_row_count" in history:
        # The HTTP client checked the semester of every upstream row. FastAPI
        # uses its own pinned cumulative snapshot and never publishes these rows.
        return
    request = HistoryDeltaRequest.model_validate(history).model_dump()
    validation = adapt_history_delta(request)
    if validation.errors:
        raise ValueError("History API aggregates do not match the existing model contract.")


def _local_dates(student_id, degree):
    try:
        return local_registration_dates(student_id=student_id, degree_id=degree, start_part=START_PART)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ClientError("تعذّرت قراءة فصول الطالب من ملف التسجيلات المحلي.") from exc


def _first_response(client, student_id, degree, single_part):
    anchor = START_PART if single_part is None else part(single_part)
    try:
        first = client.student(student_id, anchor)
        if not isinstance(first.get("data"), dict) or not first["data"].get("studentDegreeInfo"):
            raise ClientError("لم تُرجع الجامعة سجل الطالب للفصل المطلوب.")
    except ClientError:
        if single_part is not None:
            raise
        # A student admitted after 20231 may have no SIS record for the initial query.
        local = _local_dates(student_id, degree)
        if len(local) > 1:
            raise ClientError("للطالب أكثر من درجة في التسجيلات المحلية. حدّد معرّف الدرجة الأكاديمية.")
        if not local:
            raise
        degree, dates = next(iter(local.items()))
        anchor = dates[0]
        if anchor <= START_PART:
            raise
        first = client.student(student_id, anchor)
    verified = student_degree_id(first, student_id, anchor)
    if degree and degree != verified:
        raise ClientError("الدرجة المختارة لا تطابق ردّ الجامعة.")
    return first, verified, anchor


def _discover_terms(client, first, student_id, degree, anchor, responses):
    terms = registered_terms(first, student_id=student_id, degree_id=degree, part_id=anchor,
                             through_anchor=False)
    by_part = {term["part_id"]: term for term in terms if term["part_id"] >= START_PART}
    # A prior-only summary cannot enumerate the requested term or any later enrollments.
    # Use local registration dates, never local courses as recommendation candidates.
    for target in _local_dates(student_id, degree).get(degree, []):
        by_part.setdefault(target, {"part_id": target})
        if target == anchor or "registered_courses" in by_part[target]:
            continue
        # A later summary can reveal a gap in the extract. Use it for dates and
        # display only. Each prediction still requires its own opening snapshot.
        try:
            student = client.student(student_id, target)
            responses[target] = student
            earlier = registered_terms(student, student_id=student_id, degree_id=degree, part_id=target)
        except (ClientError, ApiError, KeyError, TypeError, ValueError, OSError) as exc:
            responses[target] = exc
            continue
        for term in earlier:
            semester = term["part_id"]
            if START_PART <= semester < target and "registered_courses" not in by_part.get(semester, {}):
                by_part[semester] = term
    return [by_part[target] for target in sorted(by_part)]


def _show_registration_only(result, student, student_id, degree):
    """Keep local results visible when an upstream input or model snapshot is unavailable."""
    identity = {"student_id": student_id, "degree_id": degree, "part_id": result["part_id"]}
    try:
        rows = actual_registration(**identity)
        term, matches = recorded_registration(student, rows, **identity) if student is not None else (None, None)
    except (ApiError, OSError, KeyError, TypeError, ValueError):
        return
    result["recorded"] = term or result["recorded"]
    if not rows.empty:
        result["actual_plan"] = {
            "status": "unavailable", "forecast": None,
            "code": "REGISTRATION_MISMATCH" if matches is False else "FORECAST_UNAVAILABLE",
            "courses": rows.astype(object).where(rows.notna(), None).to_dict("records"),
        }


def evaluate_terms(client, student_id, degree_id="", *, single_part=None, progress=None):
    student_id = identifier(student_id, "student_id")
    first, degree, anchor = _first_response(client, student_id, (degree_id or "").strip(), single_part)
    responses = {anchor: first}
    if single_part is None:
        terms = _discover_terms(client, first, student_id, degree, anchor, responses)
    else:
        terms = registered_terms(first, student_id=student_id, degree_id=degree, part_id=anchor)
        terms = [next((term for term in terms if term["part_id"] == anchor), {"part_id": anchor})]
    results = []
    for index, term in enumerate(terms):
        target = term["part_id"]
        cutoff = previous_academic_part(target)
        if progress:
            progress(index, len(terms), target)
        result = {"part_id": target, "recorded": term, "history_as_of_part": cutoff}
        student = verified_student = None
        try:
            student = responses[target] if target in responses else client.student(student_id, target)
            if isinstance(student, Exception):
                raise student
            if student_degree_id(student, student_id, target) != degree:
                raise ClientError("تغيّرت الدرجة الأكاديمية في ردّ الفصل.")
            if target != anchor:
                student = _include_discovered_history(student, first, student_id, degree, target)
            verified_student = student
            courses = client.courses(student_id, degree, target)
            if any(isinstance(row, dict) and str(row.get("LAST_REGISTER_SEMESTER_ID")) == str(target)
                   and row.get("FINISH_STATUS") and row.get("IS_REQUESTABLE") == "N"
                   for row in courses["data"]["availableCourses"]):
                result["post_registration_availability"] = True
            verify_remote_history(client.frozen_history(cutoff), cutoff)
            contexts = load_context(client.config, student_id=student_id, degree_id=degree, part_id=target)
            payload = combine_request(student_id, degree, target, cutoff, student, courses, *contexts, evaluation=True)
            code, body, _ = client.advisor("POST", EVALUATION_PATH, data=payload)
            if code == 200:
                if body.get("part_id") != target or body.get("history_as_of_part") != cutoff:
                    raise ClientError("نتيجة FastAPI لا تطابق الفصل المطلوب.")
                result.update(body)
                result["recorded"] = body.get("recorded") or term
            else:
                result["error"] = body.get("error") or {"code": f"HTTP_{code}"}
        except ClientError as error:
            result["error"] = {"code": "UPSTREAM_ERROR", "message": str(error)}
        except ApiError as error:
            result["error"] = error.issue
        except (KeyError, TypeError, ValueError, OSError):
            result["error"] = {"code": "INVALID_TERM_INPUTS"}
        if ((verified_student is not None or isinstance(student, ClientError)) and "actual_plan" not in result
                and result.get("error", {}).get("code") in {"HISTORY_UNAVAILABLE", "MODEL_YEAR_UNAVAILABLE",
                                                           "UPSTREAM_ERROR", "INVALID_TERM_INPUTS"}):
            _show_registration_only(result, verified_student, student_id, degree)
        results.append(result)
    return results
