"""Local UI for API recommendations and optional observed-plan evaluation."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import streamlit as st

from src import paths
from src.api.adapters.history import adapt_history_delta
from src.api.schemas import HistoryDeltaRequest, RecommendationRequest
from src.api.service import ApiService
from src.api.catalog import load_catalog
from src.api.validators.common import ApiError, identifier, json_safe, response_data
from src.evaluation.observed_plan import predict_observed_plan
from src.features.frozen_history import file_sha256
from src.recommendation.two_stage_engine import TwoStagePlanRecommender
from tools.academic_advisor_streamlit.demo import load_demo_service
from tools.academic_advisor_streamlit.ui_client import (
    ClientError, Config, HttpClient, load_context, parse_json, student_degree_id,
)
from tools.academic_advisor_streamlit.views import (
    actual_plan, apply_actual_results, canonical_identity, combine_request, course_table,
    registered_courses,
)


@st.cache_resource
def local_engine(manifest_hash):
    return TwoStagePlanRecommender.load()


@st.cache_resource
def load_local_demo_worker(manifest_hash):
    return load_demo_service()


def local_demo_worker():
    try:
        return load_local_demo_worker(file_sha256(paths.DEMO_MANIFEST_PATH))
    except (ImportError, KeyError, OSError, ValueError) as error:
        raise ClientError("تعذّر تحميل حزمة العرض المحلية أو التحقق من نماذجها.") from error


def read_json(upload):
    return parse_json(upload.getvalue().decode("utf-8-sig"))


def upload_digest(upload):
    return sha256(upload.getvalue()).hexdigest() if upload is not None else None


def verify_remote_history(history, cutoff):
    if int(history.get("part_id", -1)) != int(cutoff):
        raise ValueError("History API returned a different cutoff.")
    if "statistics_row_count" in history:
        # PHP statistics were checked for semester identity by the HTTP client.
        # Serving reads the pinned local Frozen History bundle independently.
        return
    request = HistoryDeltaRequest.model_validate(history).model_dump()
    validation = adapt_history_delta(request)
    if validation.errors:
        raise ValueError("History API aggregates do not match the existing model contract.")


def show_recommendation_error(body):
    error = body.get("error")
    message = "تعذّر إنتاج التوصية. راجع تفاصيل الخطأ أدناه."
    if isinstance(error, dict):
        message = error.get("message") or message
        if error.get("code") == "DEPENDENCY_UNAVAILABLE":
            message = "أصول FastAPI غير جاهزة. لعرض حالة تاريخية، فعّل «عرض تجريبي محلي»."
        elif error.get("code") == "INVALID_INPUTS":
            details = error.get("details")
            courses = details.get("courses") if isinstance(details, dict) else None
            student = details.get("student") if isinstance(details, dict) else None
            issues = courses.get("errors") if isinstance(courses, dict) else None
            course_errors = [issue for issue in issues if isinstance(issue, dict)] if isinstance(issues, list) else []
            codes = Counter(issue.get("code") for issue in course_errors)
            missing_balance = sum(
                issue.get("code") == "INVALID_NUMBER"
                and str(issue.get("field") or "").endswith(".REQUIREMENT_PASSED_CREDITS")
                for issue in course_errors
            )
            reasons = []
            if isinstance(student, dict) and student.get("errors"):
                reasons.append("ردّ الطالب فيه حقول تحتاج تصحيحاً. الحقول مذكورة بالتفاصيل الفنية.")
            if codes["UNRESOLVED_COURSE_TYPE"] or codes["CATALOG_CONFLICT"]:
                reasons.append("بعض المقررات ما بتطابق كتالوج الدرجة. تأكّد من مطابقة الملفين لنفس الطالب والفصل.")
            if codes["MISSING_PREVIOUS_STATUS"]:
                reasons.append(f"حالة آخر محاولة ناقصة في {codes['MISSING_PREVIOUS_STATUS']} من المقررات.")
            if codes["UNRESOLVED_ATTEMPT_SCOPE"]:
                reasons.append("ردّ المقررات يحتاج توثيق عدّ المحاولات السابقة للفصل المطلوب.")
            if missing_balance:
                reasons.append(f"ساعات المتطلبات المجتازة ناقصة أو غير صالحة في {missing_balance} من المقررات.")
            if any(issue.get("code") == "FUTURE_SOURCE"
                   and str(issue.get("field") or "").endswith(".LAST_PART_ID") for issue in course_errors):
                reasons.append("فصل نتيجة المحاولة السابقة (LAST_PART_ID) لازم يسبق الفصل المستهدف.")
            message = "\n\n".join(reasons) or "ردود الجامعة ما اجتازت التحقق. راجع التفاصيل الفنية."
    st.error(message)
    with st.expander("التفاصيل الفنية للخطأ"):
        st.json(json_safe(body))


def score_actual_plan(request, identity, rows, *, demo=False):
    if demo:
        api = local_demo_worker()
    else:
        engine = local_engine(file_sha256(paths.TWO_STAGE_MANIFEST_PATH))
        api = ApiService(engine=engine, catalog=load_catalog(), grade_scale=engine.artifacts.grade_scale)
    validated = api.validate_student(request)
    if validated.errors or validated.normalized is None:
        raise ValueError("لقطة الطالب قبل الفصل غير مكتملة.")
    courses = registered_courses(identity, rows, api.catalog)
    if demo:
        forecast = api.score_observed(validated.normalized, courses, history_as_of_part=request["history_as_of_part"])
    else:
        forecast = predict_observed_plan(api.engine, validated.normalized, courses,
                                        history_as_of_part=request["history_as_of_part"])
    keys = ["course_id", "course_credits"]
    estimated = forecast["courses"][[*keys, "predicted_mark", "fail_probability", "course_name"]]
    rows = rows.merge(estimated, on=keys, how="left", validate="one_to_one", suffixes=("", "_model"))
    rows["course_name"] = rows["course_name"].fillna(rows.pop("course_name_model"))
    return rows, forecast["summary"]


def show_plan_table(title, table, gpa, expected_failed_credits, *,
                    mark_label="العلامة من 100", gpa_label="المعدل الفصلي من 4"):
    st.subheader(title)
    st.dataframe(table, hide_index=True, width="stretch", column_config={
        "course_id": "رمز المادة",
        "course_name": "المادة",
        "course_credits": st.column_config.NumberColumn("الساعات", format="%.1f"),
        "mark": st.column_config.NumberColumn(mark_label, format="%.2f"),
        "fail_risk_pct": st.column_config.NumberColumn("خطر الرسوب (%)", format="%.2f"),
    })
    credits, semester_gpa, risk = st.columns(3)
    credits.metric("إجمالي الساعات", "—" if table.empty else f"{table['course_credits'].sum():g}")
    semester_gpa.metric(gpa_label, "—" if gpa is None else f"{gpa:.2f}")
    risk.metric("ساعات الرسوب المتوقعة",
                "—" if expected_failed_credits is None else f"{expected_failed_credits:.2f}")


def main():
    st.set_page_config(page_title="Academic Advisor Stable", layout="wide")
    st.title("Academic Advisor — Stable")
    try:
        config = Config.from_env()
        client = HttpClient(config)
    except (ClientError, ValueError) as error:
        st.error(str(error))
        return
    demo = st.sidebar.checkbox("عرض تجريبي محلي", key="local_demo")
    if demo:
        st.caption("عرض تجريبي بالنماذج المدرّبة لطلبات متوافقة مع ميزات التدريب وحزمة التاريخ.")
    mode = "JSON محلي" if demo else st.sidebar.radio("مصدر المدخلات", ["JSON محلي", "واجهات الجامعة"])
    st.sidebar.caption("التاريخ المستخدم في التنبؤ هو حزمة Stable المثبتة عند الفصل المحدد.")
    if st.sidebar.button("فحص جاهزية الخدمة", key="health"):
        try:
            code, health = (200, local_demo_worker().health()) if demo else client.health()
            if code == 200 and health.get("recommendation_readiness", {}).get("ready"):
                st.sidebar.success("النماذج والتاريخ والكتالوج جاهزة")
            else:
                st.sidebar.warning("الخدمة أو أصول التوصية غير جاهزة")
        except ClientError as error:
            st.sidebar.error(str(error))
    local_json = mode == "JSON محلي"
    if local_json:
        target_field, history_field = st.columns(2)
        part_id = target_field.number_input("الفصل المستهدف", value=None, step=1, placeholder="20251",
                                           key="saved_target_part")
        cutoff = history_field.number_input("التاريخ حتى الفصل (History as of part)", value=None, step=1,
                                            placeholder="20243", key="saved_history_part")
        student_upload = st.file_uploader("رد الطالب (Student_degree_info)", key="saved_student")
        courses_upload = st.file_uploader("رد المقررات (creditlimits)", key="saved_courses")
        st.caption("تُقرأ حدود التسجيل من ردّ المقررات، ويمكن إرفاق سياسة موثقة في ملف السياق المحلي.")
    else:
        student_id = st.text_input("معرف الطالب")
        degree_id = st.text_input("معرّف الدرجة الأكاديمية (اختياري)",
                                  help="اتركه فارغاً ليُقرأ DEGREE_ID من ردّ الطالب.")
        part_id = st.number_input("الفصل المستهدف", value=20251, step=1)
        cutoff = st.number_input("التاريخ حتى الفصل", value=20243, step=1)
        st.caption("تستهدف الخطة الحد الأعلى لساعات الطالب وفق ردّ الجامعة، مع تطبيق قواعد التسجيل.")
        st.info("يُجلب رد Frozen History للتحقق من عقده؛ نشر تحديثاته وتفعيلها يتمان عبر إدارة التاريخ، دون استيراد تلقائي أثناء التوصية.")
    if local_json:
        inputs = ("saved", part_id, cutoff, upload_digest(student_upload), upload_digest(courses_upload))
    else:
        inputs = ("live", part_id, cutoff, student_id.strip(), degree_id.strip())
    run_key = (demo, inputs)
    if "pending_demo" in st.session_state:
        previous_future, previous_request = st.session_state["pending_demo"]
        if previous_request.get("run_key") != run_key:
            st.session_state.pop("pending_demo")
            previous_future.cancel()
    if st.session_state.get("evaluation", {}).get("run_key") != run_key:
        st.session_state.pop("evaluation", None)
    submitted = st.button("إنتاج التوصية والتقييم", type="primary", key="run_evaluation")
    if submitted and not (demo and "pending_demo" in st.session_state):
        st.session_state.pop("evaluation", None)
        try:
            if local_json:
                if part_id is None or cutoff is None:
                    raise ValueError("أدخل الفصل المستهدف والتاريخ حتى الفصل.")
                if student_upload is None or courses_upload is None:
                    raise ValueError("ارفع رد الطالب ورد المقررات المحفوظين.")
                student, courses = read_json(student_upload), read_json(courses_upload)
                info = response_data(student, "student").get("studentDegreeInfo")
                if not isinstance(info, dict):
                    raise ValueError("رد الطالب يجب أن يحتوي data.studentDegreeInfo.")
                student_id = identifier(info.get("STUDENT_ID"), "STUDENT_ID")
                selected_degree = student_degree_id(student, student_id, part_id)
            else:
                student = client.student(student_id, int(part_id))
                selected_degree = degree_id.strip() or student_degree_id(student, student_id, int(part_id))
                courses = client.courses(student_id, selected_degree, int(part_id))
                history = client.frozen_history(int(cutoff))
                verify_remote_history(history, int(cutoff))
            student_context, courses_context = load_context(
                config, student_id=student_id, degree_id=selected_degree, part_id=int(part_id)
            )
            request = combine_request(student_id, selected_degree, int(part_id), int(cutoff),
                student, courses, student_context, courses_context)
            if demo:
                code, result = 200, None
            else:
                code, result, _ = client.advisor("POST", "/api/v1/recommendations", data=request)
            if code != 200:
                show_recommendation_error(result)
            else:
                state = {"request": request, "result": result, "demo": demo, "run_key": run_key}
                if demo:
                    payload = RecommendationRequest.model_validate(request).model_dump()
                    future = local_demo_worker().submit_recommendation(payload)
                    st.session_state["pending_demo"] = (future, state)
                else:
                    st.session_state["evaluation"] = state
        except ApiError as error:
            show_recommendation_error({"error": error.issue})
        except (ClientError, ValueError, OSError, KeyError, TypeError) as error:
            st.error(str(error))
    if demo and "pending_demo" in st.session_state:
        future, pending = st.session_state["pending_demo"]
        failure = None
        with st.spinner("عم نحسب التوصية. النتيجة رح تظهر هون عند اكتمال الحساب."):
            try:
                result = future.result()
            except Exception as error:
                failure = error
        if st.session_state.get("pending_demo", (None,))[0] is not future:
            return
        st.session_state.pop("pending_demo", None)
        if isinstance(failure, ApiError):
            show_recommendation_error({"error": failure.issue})
        elif failure is not None:
            st.error("تعذّر حساب التوصية المحلية. جرّب تشغيل الطلب مرة أخرى.")
        else:
            st.session_state["evaluation"] = {**pending, "result": result}
    state = st.session_state.get("evaluation")
    if state is None or state.get("demo", False) != demo:
        st.info("ابدأ بطلب JSON محلي أو حدّد الطالب والفصل من واجهات الجامعة.")
        return
    request, result = state["request"], state["result"]
    identity = canonical_identity(request)
    metadata = result["metadata"]
    st.caption(f"الفصل المستهدف {metadata['part_id']} · التاريخ حتى الفصل {metadata['history_as_of_part']}")
    rows, actual_gpa, actual_forecast = [], None, {}
    try:
        rows, actual_gpa = actual_plan(identity)
        if not rows.empty:
            rows, actual_gpa = apply_actual_results(identity, rows, actual_gpa, None)
            try:
                rows, actual_forecast = score_actual_plan(request, identity, rows, demo=demo)
            except (ClientError, ValueError, OSError, KeyError, TypeError):
                message = ("توقعات العلامات والمعدل الفصلي وخطر الرسوب للخطة الفعلية غير متاحة." if demo
                           else "خطر الرسوب للخطة الفعلية غير متاح.")
                st.warning(message + " تحقّق من النماذج المحلية والتاريخ وبيانات المقررات.")
    except (ValueError, OSError, KeyError, TypeError) as error:
        st.warning("تعذّرت قراءة الخطة الفعلية: " + str(error))

    actual_table = course_table(rows, "actual_mark")
    actual_risk = actual_forecast.get("expected_failed_credits")
    show_plan_table("الخطة الفعلية", actual_table, actual_gpa, actual_risk,
                    gpa_label="المعدل الفصلي المسجّل من 4" if demo else "المعدل الفصلي من 4")
    if actual_table.empty:
        st.info("الخطة الفعلية غير متاحة لهذا الفصل.")
    if demo:
        show_plan_table("توقّع الخطة الفعلية", course_table(rows, "predicted_mark"),
                        actual_forecast.get("expected_plan_gpa"), actual_risk,
                        mark_label="العلامة المتوقعة من 100", gpa_label="المعدل الفصلي المتوقع من 4")

    best = next((plan for plan in result.get("recommendations", []) if plan["rank"] == 1), {})
    show_plan_table("أفضل خطة مقترحة", course_table(best.get("courses", []), "predicted_mark"),
                    best.get("expected_plan_gpa"), best.get("expected_failed_credits"))
    if not best:
        st.info(f"لا توجد خطة صالحة تجمع {request['target_credits']} ساعة بالضبط ضمن قيود التسجيل.")


if __name__ == "__main__":
    main()
