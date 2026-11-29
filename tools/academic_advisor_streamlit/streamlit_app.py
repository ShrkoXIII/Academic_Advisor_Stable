"""Local UI for API recommendations and optional observed-plan evaluation."""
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
from src.api.validators.common import identifier, response_data
from src.evaluation.observed_plan import predict_observed_plan
from src.features.frozen_history import file_sha256
from src.recommendation.two_stage_engine import TwoStagePlanRecommender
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


def read_json(upload, text=""):
    if upload is not None:
        return parse_json(upload.getvalue().decode("utf-8-sig"))
    return parse_json(text) if text.strip() else None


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


def score_actual_plan(request, identity, rows):
    engine = local_engine(file_sha256(paths.TWO_STAGE_MANIFEST_PATH))
    catalog = load_catalog()
    api = ApiService(engine=engine, catalog=catalog, grade_scale=engine.artifacts.grade_scale)
    validated = api.validate_student(request)
    if validated.errors or validated.normalized is None:
        raise ValueError("لقطة الطالب قبل الفصل غير مكتملة.")
    courses = registered_courses(identity, rows, catalog)
    forecast = predict_observed_plan(engine, validated.normalized, courses,
                                    history_as_of_part=request["history_as_of_part"])
    keys = ["course_id", "course_credits"]
    estimated = forecast["courses"][[*keys, "fail_probability", "course_name"]]
    rows = rows.merge(estimated, on=keys, how="left", validate="one_to_one", suffixes=("", "_model"))
    rows["course_name"] = rows["course_name"].fillna(rows.pop("course_name_model"))
    return rows, forecast["summary"]["expected_failed_credits"]


def show_plan_table(title, table, gpa, expected_failed_credits):
    st.subheader(title)
    st.dataframe(table, hide_index=True, width="stretch", column_config={
        "course_id": "رمز المادة",
        "course_name": "المادة",
        "course_credits": st.column_config.NumberColumn("الساعات", format="%.1f"),
        "mark": st.column_config.NumberColumn("العلامة من 100", format="%.2f"),
        "fail_risk_pct": st.column_config.NumberColumn("خطر الرسوب (%)", format="%.2f"),
    })
    credits, semester_gpa, risk = st.columns(3)
    credits.metric("إجمالي الساعات", "—" if table.empty else f"{table['course_credits'].sum():g}")
    semester_gpa.metric("المعدل الفصلي من 4", "—" if gpa is None else f"{gpa:.2f}")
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
    mode = st.sidebar.radio("مصدر المدخلات", ["JSON محلي", "واجهات الجامعة"])
    st.sidebar.caption("التاريخ المستخدم في التنبؤ هو حزمة Stable المثبتة عند الفصل المحدد.")
    if st.sidebar.button("فحص جاهزية الخدمة", key="health"):
        try:
            code, health = client.health()
            if code == 200 and health.get("recommendation_readiness", {}).get("ready"):
                st.sidebar.success("النماذج والتاريخ والكتالوج جاهزة")
            else:
                st.sidebar.warning("الخدمة أو أصول التوصية غير جاهزة")
        except ClientError as error:
            st.sidebar.error(str(error))
    local_json = mode == "JSON محلي"
    saved_responses = local_json and st.radio("صيغة JSON", ["ردود الجامعة المحفوظة", "طلب توصية كامل"],
        key="local_json_source", horizontal=True) == "ردود الجامعة المحفوظة"
    full_request = local_json and not saved_responses
    if full_request:
        request_upload = st.file_uploader("طلب التوصية JSON", type=["json"])
        request_text = st.text_area("أو الصق طلب JSON", height=170)
    elif saved_responses:
        target_field, history_field = st.columns(2)
        part_id = target_field.number_input("الفصل المستهدف", value=None, step=1, placeholder="20251",
                                           key="saved_target_part")
        cutoff = history_field.number_input("التاريخ حتى الفصل (History as of part)", value=None, step=1,
                                            placeholder="20243", key="saved_history_part")
        student_upload = st.file_uploader("رد الطالب (Student_degree_info)", key="saved_student")
        courses_upload = st.file_uploader("رد المقررات (creditlimits)", key="saved_courses")
        st.caption("يقرأ هذا الوضع سياسة التسجيل الموثقة من ملف السياق المحلي.")
    else:
        student_id = st.text_input("معرف الطالب")
        degree_id = st.text_input("معرّف الدرجة الأكاديمية (اختياري)",
                                  help="اتركه فارغاً ليُقرأ DEGREE_ID من ردّ الطالب.")
        part_id = st.number_input("الفصل المستهدف", value=20251, step=1)
        cutoff = st.number_input("التاريخ حتى الفصل", value=20243, step=1)
        st.caption("تستهدف الخطة الحد الأعلى لساعات الطالب وفق ردّ الجامعة، مع تطبيق قواعد التسجيل.")
        st.info("يُجلب رد Frozen History للتحقق من عقده؛ نشر تحديثاته وتفعيلها يتمان عبر إدارة التاريخ، دون استيراد تلقائي أثناء التوصية.")
    with st.expander("مصدر بديل للخطة الفعلية"):
        registration_upload = st.file_uploader("تسجيل فعلي موثق JSON", type=["json"])
        outcomes_upload = st.file_uploader("نتائج نهائية موثقة JSON — للتقييم فقط", type=["json"])
        st.caption("تُقرأ التسجيلات والعلامات من v_crg_student_course للفصل المطلوب.")
    if st.button("إنتاج التوصية والتقييم", type="primary", key="run_evaluation"):
        st.session_state.pop("evaluation", None)
        try:
            if full_request:
                request = read_json(request_upload, request_text or "")
                if request is None:
                    raise ValueError("أدخل طلب JSON أولًا.")
            else:
                if saved_responses:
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
            RecommendationRequest.model_validate(request)
            request["top_k"] = 1
            code, result, _ = client.advisor("POST", "/api/v1/recommendations", data=request)
            if code != 200:
                st.error("تعذر إنتاج التوصية؛ راجع نقص المدخلات أو التوافق أو جاهزية الأصول.")
                st.json(result)
            else:
                state = {"request": request, "result": result, "registration": None, "actual": None}
                for key, upload in (("registration", registration_upload), ("actual", outcomes_upload)):
                    try:
                        state[key] = read_json(upload)
                    except (ClientError, ValueError, OSError):
                        state[f"{key}_unreadable"] = True
                st.session_state["evaluation"] = state
        except (ClientError, ValueError, OSError, KeyError, TypeError) as error:
            st.error(str(error))
    state = st.session_state.get("evaluation")
    if state is None:
        st.info("ابدأ بطلب JSON محلي أو حدّد الطالب والفصل من واجهات الجامعة.")
        return
    request, result = state["request"], state["result"]
    identity = canonical_identity(request)
    metadata = result["metadata"]
    st.caption(f"الفصل المستهدف {metadata['part_id']} · التاريخ حتى الفصل {metadata['history_as_of_part']}")
    rows, actual_gpa, actual_risk = [], None, None
    try:
        rows, actual_gpa = actual_plan(identity, state.get("registration"))
        if state.get("registration_unreadable"):
            st.warning("تعذّرت قراءة ملف التسجيل المرفق. جرى البحث في بيانات Stable.")
        if not rows.empty:
            supplied = state.get("actual")
            try:
                rows, actual_gpa = apply_actual_results(identity, rows, actual_gpa, supplied)
            except (ValueError, KeyError, TypeError):
                rows, actual_gpa = apply_actual_results(identity, rows, actual_gpa, None)
                st.warning("تعذّر مطابقة النتائج المرفقة مع التسجيل الفعلي.")
            if state.get("actual_unreadable"):
                st.warning("تعذّرت قراءة ملف النتائج المرفق.")
            try:
                rows, actual_risk = score_actual_plan(request, identity, rows)
            except (ValueError, OSError, KeyError, TypeError):
                st.warning("خطر الرسوب للخطة الفعلية غير متاح. تحقّق من النماذج المحلية والتاريخ وبيانات المقررات.")
    except (ValueError, OSError, KeyError, TypeError) as error:
        st.warning("تعذّرت قراءة الخطة الفعلية: " + str(error))

    actual_table = course_table(rows, "actual_mark")
    show_plan_table("الخطة الفعلية", actual_table, actual_gpa, actual_risk)
    if actual_table.empty:
        st.info("الخطة الفعلية غير متاحة لهذا الفصل.")

    best = next((plan for plan in result.get("recommendations", []) if plan["rank"] == 1), {})
    show_plan_table("أفضل خطة مقترحة", course_table(best.get("courses", []), "predicted_mark"),
                    best.get("expected_plan_gpa"), best.get("expected_failed_credits"))
    if not best:
        st.info("لا توجد خطة صالحة تحقق القيود والساعات المطلوبة بالضبط.")


if __name__ == "__main__":
    main()
