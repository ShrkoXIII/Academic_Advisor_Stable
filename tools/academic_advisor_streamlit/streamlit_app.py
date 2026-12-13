"""One UI for local JSON evaluation and University API recommendations."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import streamlit as st

from src import paths
from src.api.schemas import RecommendationRequest
from src.api.service import ApiService
from src.api.timeline_data import as_of_student_response
from src.api.catalog import load_catalog
from src.api.validators.common import ApiError, identifier, json_safe, part, response_data
from src.evaluation.observed_plan import predict_observed_plan
from src.features.frozen_history import file_sha256
from src.recommendation.annual import HISTORICAL_CUTOFFS, load_annual_artifacts
from src.recommendation.history_update import FrozenHistoryManager
from src.recommendation.two_stage_engine import TwoStagePlanRecommender
from tools.academic_advisor_streamlit.demo import load_demo_service
from tools.academic_advisor_streamlit.timeline import evaluate_terms, verify_remote_history
from tools.academic_advisor_streamlit.ui_client import (
    ClientError, Config, HttpClient, load_context, parse_json, student_degree_id,
)
from tools.academic_advisor_streamlit.views import (
    actual_plan, apply_actual_results, canonical_identity, combine_request, course_table,
    registered_courses,
)


@st.cache_resource
def local_engine(manifest_hash, historical_year=None):
    if historical_year is not None:
        return TwoStagePlanRecommender.from_loaded_artifacts(
            load_annual_artifacts(historical_year), FrozenHistoryManager.load())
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


def show_recommendation_error(body):
    error = body.get("error")
    message = "تعذّر إنتاج التوصية. راجع تفاصيل الخطأ أدناه."
    if isinstance(error, dict):
        message = error.get("message") or message
        if error.get("code") == "DEPENDENCY_UNAVAILABLE":
            message = "أصول التوصية غير جاهزة. استخدم «فحص جاهزية الخدمة» للمسار المحدد."
        elif error.get("code") == "HISTORY_UNAVAILABLE":
            message = "لقطة تاريخ المقررات المطلوبة لهذا الفصل غير متاحة أو غير متوافقة. تعذّر حساب التوقعات."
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
        year = int(identity["part_id"]) // 10
        if year in HISTORICAL_CUTOFFS:
            engine = local_engine(file_sha256(paths.annual_model_dir(year) / "manifest.json"), year)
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


def show_agpa(label, item):
    if item.get("status") == "ok":
        st.metric(label, f"{item['value']:.3f}")
        if item.get("source") == "first_semester":
            st.caption("هذا أول فصل مسجّل. المعدل التراكمي المتوقع يساوي المعدل الفصلي المتوقع.")
        else:
            st.caption(f"حساب الجامعة انطلاقاً من الفصل {item['semesterId']} · "
                       f"مجموع النقاط الموزونة {item['gpa']} · الساعات المضافة {item['totalSemesterCredits']}")
    else:
        reason = item.get("code", "")
        if reason == "AGPA_MISSING_ATTEMPTS":
            st.warning("التراكمي غير متاح لغياب عدّاد المحاولات لمادة أو أكثر في ردّ الجامعة.")
        elif reason == "AGPA_TLS_ERROR":
            st.warning("فشل اتصال HTTPS بخدمة التراكمي. تحقّق من شهادة الجامعة وإعداد ADVISOR_AGPA_CA_BUNDLE في FastAPI.")
        else:
            st.warning(f"تعذّر حساب المعدل التراكمي لدى الجامعة. {reason}")


def show_selected_load(metadata):
    ceiling = metadata.get("requested_credits")
    selected = metadata.get("target_credits")
    if ceiling is not None and selected is not None and selected != ceiling:
        st.info(f"السقف {ceiling} ساعة. أعلى خطة ممكنة من المواد المتاحة ضمن قيود التسجيل هي {selected} ساعة.")


def show_comparison(results):
    if not results:
        st.info("لم يظهر تسجيل للطالب في ملخّص الجامعة أو ملف التسجيلات المحلي لهذه الدرجة بدءاً من 20231.")
        return
    summary = []
    for result in results:
        term = result["recorded"]
        actual = result.get("actual_plan", {})
        forecast = actual.get("forecast") or {}
        best = next((p for p in result.get("recommendations", []) if p["rank"] == 1), {})
        summary.append({
            "الفصل": str(result["part_id"]),
            "الفصلي الفعلي": term.get("actual_gpa"),
            "التراكمي الفعلي": term.get("actual_agpa"),
            "الفصلي المتوقع للتسجيل الفعلي": forecast.get("expected_plan_gpa"),
            "التراكمي المتوقع للتسجيل الفعلي": forecast.get("agpa", {}).get("value"),
            "الفصلي المتوقع للمقترح": best.get("expected_plan_gpa"),
            "التراكمي المتوقع للمقترح": result.get("agpa", {}).get("value"),
        })
    for row in summary:
        for key, value in row.items():
            if key != "الفصل" and value is not None:
                row[key] = float(value)
    st.subheader("المعدلات حسب الفصل")
    st.dataframe(summary, hide_index=True, width="stretch", column_config={
        name: st.column_config.NumberColumn(format="%.3f") for name in summary[0] if name != "الفصل"
    })
    st.caption("كل فصل يبدأ من السجل الفعلي للطالب. المعدلات المتوقعة للخطة المقترحة لا تُنقل للفصل التالي.")
    for result in results:
        term = result["recorded"]
        actual = result.get("actual_plan", {})
        forecast = actual.get("forecast") or {}
        best = next((p for p in result.get("recommendations", []) if p["rank"] == 1), {})
        with st.expander(f"الفصل {result['part_id']} · تفاصيل الخطط", expanded=len(results) == 1):
            st.caption(f"نهاية تدريب النموذج {result.get('training_as_of_part', '—')} · "
                       f"إحصاءات المقررات حتى {result['history_as_of_part']}")
            if actual:
                show_plan_table("الخطة الفعلية", course_table(actual["courses"], "actual_mark"),
                                term.get("actual_gpa"), None, gpa_label="المعدل الفصلي المسجّل من 4")
                if term.get("actual_agpa") is not None:
                    st.metric("المعدل التراكمي المسجّل من 4", f"{term['actual_agpa']:.3f}")
                if forecast:
                    show_plan_table("توقّع الخطة الفعلية", course_table(forecast["courses"], "predicted_mark"),
                                    forecast["expected_plan_gpa"], forecast["expected_failed_credits"],
                                    mark_label="العلامة المتوقعة من 100", gpa_label="المعدل الفصلي المتوقع من 4")
                    show_agpa("التراكمي المتوقع للخطة الفعلية", forecast["agpa"])
                elif actual.get("code") == "REGISTRATION_MISMATCH":
                    st.warning("عدد المواد أو ساعات التسجيل المحلي لا تطابق ردّ الجامعة. توقّع الخطة الفعلية غير متاح.")
                elif actual.get("code") != "FORECAST_UNAVAILABLE":
                    st.warning(f"تعذّر توقّع التسجيل المحلي لهذا الفصل. {actual.get('code', '')}")
            if result.get("post_registration_availability"):
                st.warning("ردّ الجامعة يتضمّن نتائج مواد من هذا الفصل ويصنّفها غير قابلة للطلب. "
                           "قد تختلف خيارات المقترح عمّا كان متاحاً قبل التسجيل.")
            if best:
                show_selected_load(result["metadata"])
                show_plan_table("أفضل خطة مقترحة", course_table(best["courses"], "predicted_mark"),
                                best["expected_plan_gpa"], best["expected_failed_credits"],
                                mark_label="العلامة المتوقعة من 100", gpa_label="المعدل الفصلي المتوقع من 4")
                show_agpa("التراكمي المتوقع للخطة المقترحة", result["agpa"])
            elif result.get("status") == "no_feasible_plan":
                st.info("لا توجد خطة من المواد المتاحة تحقق الحد الأدنى للساعات وباقي قيود التسجيل.")
            if result.get("error"):
                show_recommendation_error({"error": result["error"]})


def run_comparison(student_id, degree_id, single_part):
    key = (student_id.strip(), degree_id.strip(), single_part)
    if st.session_state.get("timeline", {}).get("key") != key:
        st.session_state.pop("timeline", None)
    st.caption("تأتي المواد الفعلية وعلاماتها من التسجيلات المحلية، والمواد المرشّحة وحدود الساعات من الجامعة. "
               "تختار التوصية أعلى عدد ساعات ممكن ضمن حدود التسجيل.")
    if st.button("جلب السجلات ومقارنة الخطط", type="primary", key="run_comparison"):
        st.session_state.pop("timeline", None)
        bar = st.progress(0, text="جلب ملخّص الطالب")
        try:
            results = evaluate_terms(
                HttpClient(Config.from_env()), key[0], key[1], single_part=single_part,
                progress=lambda i, total, target: bar.progress(i / total, text=f"الفصل {target} · {i + 1} من {total}"),
            )
            st.session_state["timeline"] = {"key": key, "results": results}
        except ClientError as error:
            st.error(str(error))
        except ApiError as error:
            show_recommendation_error({"error": error.issue})
        finally:
            bar.empty()
    if "timeline" in st.session_state:
        show_comparison(st.session_state["timeline"]["results"])


def main():
    st.set_page_config(page_title="Academic Advisor Stable", layout="wide")
    st.title("Academic Advisor — Stable")
    mode = st.sidebar.radio("مصدر المدخلات", ["JSON محلي", "واجهات الجامعة"], key="input_source")
    local_json = mode == "JSON محلي"
    if local_json:
        st.session_state.pop("timeline", None)
        st.caption("عرض تجريبي بالنماذج المدرّبة لطلبات متوافقة مع ميزات التدريب وحزمة التاريخ.")
    st.sidebar.caption("التاريخ المستخدم في التنبؤ هو حزمة Stable المثبتة عند الفصل المحدد.")
    if st.sidebar.button("فحص جاهزية الخدمة", key="health"):
        try:
            if local_json:
                code, health = 200, local_demo_worker().health()
            else:
                code, health = HttpClient(Config.from_env()).health()
            if code == 200 and health.get("recommendation_readiness", {}).get("ready"):
                st.sidebar.success("النماذج والتاريخ والكتالوج جاهزة")
            elif not local_json and code == 200 and health.get("model_readiness", {}).get("ready") is False:
                st.sidebar.warning("حزمة نماذج التوصية غير جاهزة في FastAPI.")
            else:
                st.sidebar.warning("الخدمة أو أصول التوصية غير جاهزة")
        except (ClientError, ValueError) as error:
            st.sidebar.error(str(error))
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
        scope = st.radio("نطاق التقييم", ["توصية فصل واحد", "مقارنة فصل واحد", "كل الفصول المسجّلة"],
                         horizontal=True, key="evaluation_scope")
        if scope != "توصية فصل واحد":
            st.session_state.pop("evaluation", None)
            if scope == "كل الفصول المسجّلة":
                st.caption("تبدأ القراءة من 20231 وتجمع فصول الدرجة نفسها من ملخّص الجامعة والتسجيلات المحلية.")
                target = None
            else:
                target = st.number_input("الفصل المستهدف", value=20251, step=1, key="comparison_part")
            run_comparison(student_id, degree_id, target)
            return
        st.session_state.pop("timeline", None)
        part_id = st.number_input("الفصل المستهدف", value=20251, step=1)
        cutoff = st.number_input("التاريخ حتى الفصل", value=20243, step=1)
        st.caption("تستهدف الخطة سقف الجامعة، وإذا تعذّر بلوغه تختار أعلى عدد ساعات ممكن ضمن قيود التسجيل.")
        st.info("يُجلب رد Frozen History للتحقق من عقده؛ نشر تحديثاته وتفعيلها يتمان عبر إدارة التاريخ، دون استيراد تلقائي أثناء التوصية.")
    if local_json:
        run_key = (mode, part_id, cutoff, upload_digest(student_upload), upload_digest(courses_upload))
    else:
        run_key = (mode, part_id, cutoff, student_id.strip(), degree_id.strip())
    if "pending_demo" in st.session_state:
        previous_future, previous_request = st.session_state["pending_demo"]
        if previous_request.get("run_key") != run_key:
            st.session_state.pop("pending_demo")
            previous_future.cancel()
    if st.session_state.get("evaluation", {}).get("run_key") != run_key:
        st.session_state.pop("evaluation", None)
    submitted = st.button("إنتاج التوصية والتقييم", type="primary", key="run_evaluation")
    if submitted and "pending_demo" not in st.session_state:
        st.session_state.pop("evaluation", None)
        try:
            config = None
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
                config = Config.from_env()
                client = HttpClient(config)
                student = client.student(student_id, int(part_id))
                selected_degree = degree_id.strip() or student_degree_id(student, student_id, int(part_id))
                courses = client.courses(student_id, selected_degree, int(part_id))
                history = client.frozen_history(int(cutoff))
                verify_remote_history(history, int(cutoff))
            student_context, courses_context = load_context(
                config, student_id=student_id, degree_id=selected_degree, part_id=int(part_id)
            )
            histories = response_data(student, "student").get("studentSummaryInfo")
            if isinstance(histories, list) and any(
                isinstance(row, dict) and part(row.get("PART_ID")) >= int(part_id) for row in histories
            ):
                student = as_of_student_response(student, student_id=student_id, degree_id=selected_degree,
                                                 part_id=int(part_id),
                                                 credit_proof=student_context.get("total_reg_credits_source"))
            request = combine_request(student_id, selected_degree, int(part_id), int(cutoff),
                student, courses, student_context, courses_context)
            state = {"request": request, "run_key": run_key}
            if local_json:
                payload = RecommendationRequest.model_validate(request).model_dump()
                future = local_demo_worker().submit_recommendation(payload)
                st.session_state["pending_demo"] = (future, state)
            else:
                with st.spinner("عم يحسب FastAPI خطط التوصية."):
                    code, result, _ = client.advisor("POST", "/api/v1/recommendations", data=request)
                if code == 200:
                    st.session_state["evaluation"] = {**state, "result": result}
                else:
                    show_recommendation_error(result)
        except ApiError as error:
            show_recommendation_error({"error": error.issue})
        except (ClientError, ValueError, OSError, KeyError, TypeError) as error:
            st.error(str(error))
    if local_json and "pending_demo" in st.session_state:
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
    if state is None:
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
                rows, actual_forecast = score_actual_plan(request, identity, rows, demo=local_json)
            except (ClientError, ValueError, OSError, KeyError, TypeError):
                message = ("توقعات العلامات والمعدل الفصلي وخطر الرسوب للخطة الفعلية غير متاحة." if local_json
                           else "خطر الرسوب للخطة الفعلية غير متاح.")
                st.warning(message + " تحقّق من النماذج المحلية والتاريخ وبيانات المقررات.")
    except (ValueError, OSError, KeyError, TypeError) as error:
        st.warning("تعذّرت قراءة الخطة الفعلية: " + str(error))

    actual_table = course_table(rows, "actual_mark")
    actual_risk = actual_forecast.get("expected_failed_credits")
    show_plan_table("الخطة الفعلية", actual_table, actual_gpa, actual_risk,
                    gpa_label="المعدل الفصلي المسجّل من 4" if local_json else "المعدل الفصلي من 4")
    if actual_table.empty:
        st.info("الخطة الفعلية غير متاحة لهذا الفصل.")
    if local_json:
        show_plan_table("توقّع الخطة الفعلية", course_table(rows, "predicted_mark"),
                        actual_forecast.get("expected_plan_gpa"), actual_risk,
                        mark_label="العلامة المتوقعة من 100", gpa_label="المعدل الفصلي المتوقع من 4")

    best = next((plan for plan in result.get("recommendations", []) if plan["rank"] == 1), {})
    show_plan_table("أفضل خطة مقترحة", course_table(best.get("courses", []), "predicted_mark"),
                    best.get("expected_plan_gpa"), best.get("expected_failed_credits"))
    if best:
        show_selected_load(metadata)
    else:
        st.info("لا توجد خطة من المواد المتاحة تحقق الحد الأدنى للساعات وباقي قيود التسجيل.")


if __name__ == "__main__":
    main()
