"""Replay one semester. Reuse the same pinned model and history for both plans."""
from src.evaluation.observed_plan import predict_observed_plan
from src.recommendation.two_stage_engine import _json_value

from .timeline_data import actual_registration, as_of_student_response, observed_inputs, recorded_registration
from .validators.common import ApiError, ValidationResult, binding
from .validators.courses import validate_course_sources


def _observed(service, request, identity, rows, matches, student, context):
    cutoff, _, _, _, history, engine = context
    result = {"courses": [], "forecast": None, "status": "unavailable"}
    try:
        if rows is None:
            return {**result, "code": "OBSERVED_INPUTS_UNAVAILABLE"}
        if rows.empty:
            return {**result, "code": "REGISTRATION_UNAVAILABLE"}
        result["courses"] = rows.astype(object).where(rows.notna(), None).to_dict("records")
        # A partial roster would change the 12 plan features for every course.
        if not matches:
            return {**result, "code": "REGISTRATION_MISMATCH"}
        roster = observed_inputs(identity, rows, service.catalog)
        if not service._inference_lock.acquire(blocking=False):
            raise ApiError("INFERENCE_BUSY", "Recommendation worker is busy.", status_code=503)
        try:
            prediction = predict_observed_plan(engine, student.normalized, roster,
                                               history_as_of_part=cutoff, pinned_history=history)
        finally:
            service._inference_lock.release()
    except ApiError:
        raise
    except (OSError, KeyError, TypeError, ValueError):
        return {**result, "code": "OBSERVED_INPUTS_UNAVAILABLE"}
    forecast = _json_value({
        "courses": prediction["courses"].to_dict("records"),
        "prediction_scope": prediction["prediction_scope"],
        **{key: prediction["summary"][key] for key in
           ("total_credits", "expected_plan_gpa", "expected_failed_credits")},
    })
    if request.get("calculate_agpa"):
        forecast["agpa"] = service._agpa(request, forecast)
    return {**result, "status": "ok", "forecast": forecast}


def evaluate_semester(service, request):
    """Keep actual outcomes outside both model inputs and select candidates only from SIS."""
    identity = binding(request, "student")
    response = request["student_api_response"]
    opening = as_of_student_response(
        response, **identity, credit_proof=request["integration_context"].get("total_reg_credits_source"),
        diploma_aliases=service.settings.diploma_gpa_aliases + service.settings.diploma_type_aliases,
    )
    request = {**request, "student_api_response": opening}
    student = service.validate_student(request)
    if student.errors:
        raise ApiError("INVALID_INPUTS", "Invalid opening snapshot.", details={"student": student.public()})
    # Require binding and reject contradictory duplicates even if a course is ineligible.
    validate_course_sources(request, service.catalog, ValidationResult())
    courses = service.validate_courses(request)
    if (not courses.errors and request.get("target_credits") is None
            and request.get("min_credits") is None):
        request["target_credits"] = courses.normalized["registration_rules"]["MAX_CREDITS"]
        request["maximize_available_credits"] = True
    context = service._prepare_recommendation_context(request, student, courses)
    cutoff, target, _, _, _, engine = context
    try:
        rows = actual_registration(**identity)
    except (OSError, KeyError, TypeError, ValueError):
        rows = None
    term, matches = recorded_registration(response, rows, **identity)
    actual = _observed(service, request, identity, rows, matches, student, context)
    result = {"part_id": target, "history_as_of_part": cutoff, "training_as_of_part": service._training_cutoff(engine),
              "recorded": term, "actual_plan": actual}
    if courses.errors:
        return {**result, "status": "proposal_unavailable", "recommendations": [],
                "error": {"code": "INVALID_INPUTS", "details": {"courses": courses.public()}}}
    try:
        proposed = service._recommend_validated(request, student, courses, context)
    except ApiError as error:
        return {**result, "status": "proposal_unavailable", "recommendations": [], "error": error.issue}
    return {**result, **proposed}
