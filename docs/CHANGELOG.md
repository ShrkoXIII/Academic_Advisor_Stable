# Changelog

سجل موحد لتغييرات المشروع؛ لكل تعديل عنوان وتاريخ وأربعة أسطر موجزة كحد أقصى. تُضاف البنود الجديدة في نهاية الملف دون تعديل البنود السابقة.
البنود التاريخية أدناه تلخص الأدلة الموجودة ونتائج التشغيل السابقة؛ لم تُعد الاختبارات أو خطوط البيانات أثناء توحيد التوثيق.

## 2026-11-03 — Phase 01 — Data Cleaning Migration

- التغيير: نقل سبع وحدات للتنظيف والتقويم واختباراتها إلى المشروع الجديد، واعتماد مسارات موحدة قابلة للنقل.
- السبب: تأسيس مرحلة تنظيف مستقلة مع الحفاظ على السلوك؛ بقي اعتماد الدبلوم على ناتج Data Building خارج نطاق النقل.
- التحقق السابق: 219 اختبارًا ناجحًا دون فشل أو تجاوز؛ لم يُشغّل تنظيف البيانات الكاملة ضمن مهمة النقل.
- الملفات: `src/data/cleaning/`، `src/data/academic_calendar.py`، `src/paths.py`، `tests/unit/`، `pyproject.toml`.

## 2026-11-03 — Academic Calendar Tests

- التغيير: إضافة أربع حالات لحدود الفصل الصيفي وترتيب الفصول العكسي، ليصبح مجموع حالات التقويم 22.
- السبب: تثبيت استبعاد الصيفي من الانقطاع ورفض التسلسل الزمني العكسي، دون تغيير كود التقويم.
- التحقق السابق: شملها تشغيل 2026-11-04 الموثق؛ نجحت اختبارات المرحلة الـ249 دون فشل أو تجاوز.
- الملفات: `tests/unit/test_academic_calendar.py`؛ بقي `src/data/academic_calendar.py` دون تعديل.

## 2026-11-04 — Degree-Scoped Enrollment History Correction

- التغيير: فصل تاريخ المعدل والتسجيل بالمفتاح `(student_id, degree_id)` مع ترتيب زمني حاسم واستمرار التاريخ عند العودة للدرجة.
- السبب: منع انتقال المعدل والانقطاع بين الدرجات، مع إبقاء الفلاتر وسياسة `prev_gpa_points` وinitial fallback.
- التحقق السابق: أثبتت 7 حالات فشل الخلل أولًا؛ بعد الإصلاح نجح 63 اختبارًا للملف و249 للمرحلة، دون فشل أو تجاوز.
- الملفات: `src/data/cleaning/clean_student_status.py`، `tests/unit/test_clean_student_status.py`؛ لم يحتج `src/paths.py` إلى تعديل.

## 2026-11-04 — Student Status Data Rebuild

- التغيير: إعادة بناء `student_status_pre_common.parquet` ونشره بعد التحقق؛ الناتج 108,974 صفًا و36 عمودًا، دون تكرارات.
- السبب: تطبيق استقلال تاريخ الدرجة على بيانات Student Status وتجهيز المدخل المنظف للمرحلة التالية.
- التحقق السابق: تغيرت الميزتان التاريخيتان في 542 صفًا تخص 492 طالبًا؛ تطابقت الأعمدة الأخرى الـ34 ولم يُرصد تسرب مستقبلي.
- الملفات: `data/raw/v_add_student_degree_status.parquet` (قراءة فقط)، `data/clean/student_status_pre_common.parquet` (الناتج).

## 2026-11-04 — Unified Change Documentation

- التغيير: إنشاء هذا السجل وإضافة Change Documentation Policy إلى تعليمات الجذر، مع مراجعة تقارير الترحيل الحالية.
- السبب: توحيد توثيق التعديلات في بنود قصيرة ومنع تقارير المهام المنفصلة إلا بطلب صريح أو حاجة تحقق محددة.
- التحقق: مراجعة تنسيق البنود وحفظ التعليمات السابقة ونطاق الملفات؛ لم تُعد اختبارات المشروع أو خطوط البيانات ولم تُحذف تقارير.
- الملفات: `docs/CHANGELOG.md`، `Agents.md` (ملف تعليمات الجذر الموجود).

## 2026-11-04 — Canonical Data Cleaning Path Names
- إزالة أسماء المسارات المحلية القديمة من وحدات التنظيف الخمس واعتماد ثوابت `src/paths.py` مباشرة، دون تغيير المسارات أو منطق التنظيف.
- تحديث `monkeypatch` في ملفات الاختبارات الخمسة المقابلة ووصف `src/paths.py`؛ لم يحتج التقويم إلى تعديل ولم تُعد بناء البيانات.
- التحقق: نجح 203 اختبارات مركزة ثم جميع اختبارات `tests/unit` وعددها 249؛ أزيلت أسماء المسارات القديمة من نطاق التنظيف والتقويم والاختبارات.

## 2026-11-05 — Data Building Migration and Raw Rebuild
- نقل وحدات common-student/enrichment/temporal split/registration roster واختباراتها إلى `src/data/building/` و`tests/unit/` دون تغيير المنطق؛ تطابقت AST بعد تطبيع الاستيرادات والمسارات.
- إضافة المسارات اللازمة في `src/paths.py` وتوسيع اختبار قابلية النقل؛ أضيفت اعتماديات المراحل اللاحقة إلى `pyproject.toml`.
- التحقق: 16 اختبار نقل ثم 266 اختبار وحدة ناجحًا؛ أعيد بناء البيانات من خام Stable مع ثبات SHA256 للخام، ونتج 356882 صف تدريب و67548 صف اختبار.
- بقيت سياسة الدبلوم/null والفلاتر ونطاق المحاولات وحدود التقسيم كما هي؛ لم يُكتب أو يُشغّل شيء داخل Legacy.

## 2026-11-05 — Temporal Features Migration and Rebuild
- نقل `feature_contract.py` و`temporal_features.py` و`build_temporal_features.py` إلى `src/features/`، مع اعتمادياتها واختباراتها؛ اقتصر التغيير على المسارات والاستيرادات.
- التحقق: 83 اختبارًا مركزًا ثم 286 اختبار وحدة ناجحًا؛ تطابقت AST للوحدات الثلاث بعد تكييف المسارات، دون تغيير الحسابات أو سياسة القيم المفقودة.
- بُنيت ميزات 356882 صف تدريب و67548 صف اختبار داخل Stable، بواقع 95 عمودًا تشمل الميزات الـ47؛ انتهت حالة تاريخ التدريب عند 20243.
- بقي نطاق GPA التاريخي في كود الميزات كما في المصدر دون تطبيق تصحيح مقترح؛ الملفات: `src/features/`، `src/modeling/training_config.py`، `src/paths.py` واختباراتها.

## 2026-11-05 — Frozen History Build from Stable Outcomes
- نقل `src/features/frozen_history.py` و`build_frozen_history.py` واختبارات الحزم الأساسية؛ إضافة مساعدات المسارات إلى `src/paths.py` دون تغيير التجميع أو القطع الزمني.
- جرى تكييف أسماء المسارات وتسجيل مصادر البناء بمسارات نسبية وبصمات، مع إبقاء فحوص الإصدار والسلامة وعدم الاستبدال.
- التحقق: 17 اختبار تاريخ ثم 303 اختبارات وحدة ناجحة ونجاح `pip check`؛ بُنيت وأعيد تحميل نسختي 20243 و20251 من 356882 و391296 صف نتيجة جديد داخل Stable.
- لم تُنسخ بيانات أو حزم تاريخ أو نماذج Legacy؛ ثبتت اعتماديات المراحل التالية في بيئة Stable فقط.

## 2026-11-05 — Fresh Primary and Shortlist Model Training
- نقل `train_models.py` واستخراج trainer ومصفوفة shortlist إلى `src/modeling/` مع بقاء الأهداف والأوزان والمرشحين والتحقق الزمني كما هي؛ تحقق تطابق AST لدوال التدريب.
- أُعيد تدريب النماذج الأربعة من ميزات Stable؛ اختير regularized_47 للعلامة وbalanced_31 للرسوب في زوج 47، دون فرض اختيارات التدريب القديم.
- التحقق: 19 اختبار تدريب ثم 324 اختبار وحدة ناجحًا؛ حُمّلت الأصول الأربعة وتحققت الميزات والفئات والتواقيع الجديدة؛ MAE الاختبار 9.72786 لزوج 47 و9.74439 لزوج 33.
- الملفات: `src/modeling/`، `src/main.py`، `src/paths.py`، اختبارات التدريب والـrunner، `requirements.lock`؛ بصمات البناء الجديدة في `data/artifacts/build_manifest.json` دون قراءة أصول Legacy.

## 2026-11-05 — Two-Stage Recommendation and Fresh Manifest
- نقل وحدات TwoStage والقيود والحساب والترتيب وHistoryManager وGradeScale؛ بقيت العمليات الحسابية وسياسة Pareto/Balance كما هي، مع تكييف الاستيرادات والمسارات فقط.
- كُيّف التحقق ليربط المرشح الفائز بتقرير التحقق الزمني الجديد؛ أُنشئ manifest من الأصول الجديدة مع مرجع تفويض المستخدم بالحفاظ على السياسة، دون نسخ أدلة أو تواقيع تدريب قديمة.
- التحقق: 811 اختبارًا ناجحًا؛ حمّل المحرك النماذج والتاريخ الجديدين وأنتج 3 خطط من 70 خطة اصطناعية صالحة، عبر shortlist من 50؛ استُبعدت أربع مقارنات تخص المحرك الأحادي/التقارير القديمة من نطاق النقل.
- الملفات: `src/recommendation/`، `src/grade_scale.py`، `src/modeling/build_artifact_manifest.py`، `src/paths.py`، `docs/api_contract.md` واختباراتها؛ جودة البدائل الأكاديمية وحدود التشغيل ليست اعتمادًا جديدًا ضمن هذا النقل.

## 2026-11-05 — FastAPI and Durable Input State
- نقل `src/api/` اللازم وعقود التحقق وSQLite و`cumulative_history.py` مع الحفاظ على السلوك؛ بقي خط الأساس الإداري 20251 كما في المصدر ومتوافقًا مع التاريخ المعاد بناؤه.
- تكييف مسارات إعدادات البيئة النسبية إلى جذر Stable، وتحديث `.env.example` و`.gitignore`؛ أضيفت اختبارات HTTP ببيانات اصطناعية مولدة من مثال العقد، دون نسخ استجابات طلاب أو fixtures قديمة.
- التحقق: 903 اختبارات ناجحة، اختبار POSIX متجاوز على Windows وتحذير deprecation في TestClient؛ نجحت الصحة الفعلية وتوصية ثلاث خطط اصطناعية بالأصول الجديدة.
- نُفذت اختبارات HTTP خارج العزل بعد إثبات تعليق إنشاء asyncio داخله؛ لم يُغير كود الخدمة لتعويض قيد البيئة، ولم يحدث اتصال بواجهات الجامعة.

## 2026-11-05 — Fresh Observed-Plan Evaluation
- نقل `src/evaluation/evaluate_plan_gpa.py` مع مساراته واختباراته، ومنع طباعة معرفات الطلاب فقط؛ بقيت صيغ العلامات والنقاط وGPA كما هي.
- إضافة `observed_plan.py` كموصل لحسابات Stage 2 الحالية على الخطة الفعلية، مع ربط النتائج النهائية في واجهة لاحقة منفصلة والتحقق من الهوية والساعات والمصدر.
- التحقق: 13 اختبارًا مركزًا ناجحًا؛ قُيّمت 67548 مادة ضمن 12715 خطة من مخرجات Stable الجديدة؛ MAE=0.4563 وRMSE=0.6431، والمقارنة وصفية للمواد المقيمة.
- الملفات: `src/evaluation/`، `src/paths.py` واختبارات التقييم؛ لم يُنقل تحليل يعيد التدريب خفية، ولا استُخدمت نتائج Legacy أو معدلات بديلة مختلقة.

## 2026-11-05 — Focused Streamlit Evaluation UI
- إعادة استخدام عميل HTTP في `tools/academic_advisor_streamlit/ui_client.py` وإنشاء `streamlit_app.py` و`views.py` لمسار TwoStage واحد، مع JSON محلي وواجهات الجامعة والخطة الفعلية والمقارنة.
- فصل النتائج النهائية عن التنبؤ؛ عولجت ملاحظات المراجعة باختبارات فشل ثم نجاح: حفظ جميع مواد الخطة الفعلية، توحيد الهوية، ورفض القيم العددية المشوهة/المنطقية دون تعطيل Top3؛ لم يتغير منطق Legacy.
- التحقق: 42 اختبارًا مركزًا ثم 24 اختبار تكامل/انحدار ناجحًا، تشمل عرض ثلاث خطط ومسح الحالة القديمة؛ تعمل الخدمتان محليًا. لم يتوفر متصفح IAB للفحص البصري المباشر.
- الملفات التقنية: `.env` محلي مهمل بأسرار مولدة دون عرضها أو نسخها، `pyproject.toml` (Python 3.11 وحزمة tools)، `README.md`، `src/main.py` واختبارات الواجهة؛ التاريخ المبني محليًا هو المستخدم، وتحديث API التاريخ يحتاج نشرًا وتفعيلًا صريحين.

## 2026-11-05 — Standalone Verification and Private Local Configuration
- إضافة `tools/verify_standalone.py` واختباري staging/timeout لإعادة البناء من الكود والخام داخل بيئة جديدة، مع إيقاف شجرة العمليات المملوكة قبل التنظيف؛ تدقيق الوصول يغطي أحداث Python فقط.
- تصحيح وصف الإعدادات السابق: `.env` متتبع أصلًا وأعيد إلى بايتاته السابقة؛ الإعدادات والمفاتيح المولدة في `.env.local` المهمل، ويختاره عميل الواجهة افتراضيًا؛ تحديث `.env.example` و`README.md`.
- توثيق قائمة ملفات النقل وأسبابها في README؛ نجح اختبارا الاستقلال و18 اختبار عميل، واعتمدت المراجعة إصلاحات التحقق والمدخلات دون تغيير السياسات والحسابات.
- الملفات: أداة التحقق واختباراتها و`ui_client.py` و`test_ui_client.py` وREADME والإعدادات المذكورة؛ إعادة البناء المستقلة الكاملة قيد التحقق.

## 2026-11-05 — Complete Independent Rebuild Verified
- نجح `tools/verify_standalone.py`: بيئة جديدة من الكود والخام فقط، ثم البيانات والميزات والتاريخ والنماذج الأربعة والنشر والتقييم وجاهزية API والعمل من دليل مختلف؛ نظفت البيئة المؤقتة بنجاح.
- التحقق: 951 اختبارًا ناجحًا في Stable و951 في النسخة المستقلة، مع تجاوز POSIX واحد وتحذير TestClient واحد؛ تطابقت AST لـ38 وحدة، وثبتت بصمات الخام والتنظيف وخلت ملفات JSON التسعة للأصول من مسارات جهاز مطلقة.
- نواتج Stable: 356882 صف تدريب و67548 اختبار وحزمتا تاريخ و4 نماذج جديدة؛ لم تتغير السياسات والحسابات، ولم تنسخ مخرجات Legacy أو تظهر محاولة وصول Python مدققة إليه أثناء البناء المستقل.
- تحديث `README.md` و`docs/CHANGELOG.md` بنتيجة PASS WITH WARNINGS؛ الاتصال الفعلي بالجامعة والفحص البصري عبر IAB غير متحققين، بينما نجحت اختبارات HTTP وStreamlit AppTest؛ لا commit أو merge.

## 2026-11-07 — Canonical Pipeline Labels and History Source Paths
- Removed runner dataset labels and mixed dataset handling; custom history no longer requires a specially suffixed filename. Preserved CLI order, serialized contracts, cutoffs, and academic/null/diploma behavior.
- Clarified canonical paths, branches, and staging labels in `src/{main,paths}.py`, `src/data/building/filter_common_students.py`, `src/features/{build_frozen_history,frozen_history}.py`, `src/modeling/build_artifact_manifest.py`, `src/recommendation/two_stage_artifacts.py`, and `README.md`.
- Updated `tests/unit/test_{main_runner,frozen_history,filter_common_students}.py`: 28 focused and 837 relevant unit tests passed; 67 source imports/compilation, 49 unique paths, dependency connections, and CLI checks passed without executing pipeline stages or training.
- Preserved data/models/manifests and all 11 shortlist input/source hashes; the build manifest retains historical source fingerprints for five edited files. No datasets, history, models, or evaluation artifacts were rebuilt, overwritten, published, or deleted.

## 2026-11-11 — Remove Average-Attempt Features
- Removed `plan_course_type_id` and all average-attempt model signals; contracts now expose 31 Stage 1 and 43 Stage 2 features.
- Removed `attempt_sum` from frozen history and finalized delta rows; retained `attempt_number`, retake-rate features, and `retake_sum`; updated `src/features/`, `src/modeling/`, `src/recommendation/`, and `src/api/`.
- Updated cumulative baseline provenance to distinguish source and newly serialized history hashes; documented the new model contract in `docs/api_contract.md`.
- Validation: 193 focused tests passed; full unit collection is blocked by missing `pydantic`. Models were not retrained and data/history artifacts were not rebuilt.

## 2026-11-12 — توحيد عقد الميزات والتاريخ
- أزيلت أرقام عقد الميزات والتاريخ من الكود والـmetadata المحفوظة؛ نُظفت خصائص Parquet وحزم Frozen History دون إعادة تدريب أو تغيير صفوفها.
- السبب: تثبيت مسار واحد نهائي للتاريخ والتدريب دون تسميات عقد رقمية.
- التحقق: لم تُشغّل الاختبارات أو مراحل البيانات ضمن هذا التعديل.
- الملفات: `src/features/`، `src/modeling/`، `src/recommendation/`، `src/api/service.py`، `src/evaluation/`، `models/`، `data/features/`، `data/artifacts/`، `tests/unit/`، `README.md`.

## 2026-11-14 — حذف نماذج بعقود ميزات قديمة
- حُذفت أوزان 33/47 ميزة وmetadata والـmanifests والفئات المرتبطة بها؛ لم يُجر تدريب جديد.
- السبب: منع استخدام أصول لا تطابق العقد الحالي 31/43.
- التحقق: تأكدت إزالة الملفات المحددة؛ لم تُشغّل اختبارات أو تدريب.
- الملفات: `models/grade_regressor.txt`، `models/fail_risk_classifier.txt`، `models/model_metadata.json`، `models/shortlist/`، `models/shortlist_training/`، `data/artifacts/build_manifest.json`، `data/artifacts/category_levels.json`.

## 2026-11-14 — تنظيف نتائج تدريب النماذج القديمة
- حُذفت تقارير تحقق ونتائج holdout ومقارنة مرتبطة بنماذج shortlist القديمة.
- السبب: ترك مخارج التدريب الحالية فارغة قبل تدريب العقود الجديدة لاحقًا.
- التحقق: مجلد `data/evaluation/shortlist/` لم يعد موجودًا؛ لم يُشغّل تدريب أو اختبار.
- الملفات: `data/evaluation/shortlist/`.

## 2026-11-17 — Backend-Driven Recommendation Inputs
- Removed the local-file recommendation adapter from `src/recommendation/inputs.py`; moved registered-course normalization to `src/evaluation/local_course_inputs.py` for observed-plan evaluation.
- Removed the stale CLI branch and documented the Backend→API→two-stage path and local runtime dependencies in README/docs; clarified request-store use and Streamlit evaluation wording; added regression tests.
- Validation: payload/UI 69 passed; request-store 48 passed/1 skipped; API adapter/settings 2 passed; CLI rejection 1 passed; constraint/shortlist/ranking 111 passed/5 fixture failures; observed-plan 16 fixture failures; runner 2 passed/1 existing assertion failure.
- Full suite collected 963 tests but could not finish: API fixtures hit the pre-existing feature-contract mismatch, then Windows AppTest blocked creating `asyncio.socketpair` in the sandbox. No live University Backend integration was available.

## 2026-11-17 — Recommendation Stabilization Verification
- Restored the canonical feature name, aligned the dry-run assertion with the CLI, and corrected manifest validation while preserving production approval checks.
- Backend payload, two-stage engine, API, and Streamlit tests passed with synthetic fixtures. Full suite finished with 956 passed, 5 failed, and 2 skipped.
- Production remains blocked by missing approved models, incompatible history bundles, and unverified University Backend payloads.
- See `docs/reports/STABILIZATION_VERIFICATION_REPORT.md` for changes, test details, and release requirements.

## 2026-11-18 — Safe API and recommendation consolidation
- Removed the duplicate candidate count and protected root and the unused startup import.
- Shared course-group and request ID definitions across their consumers to prevent drift.
- Added parity coverage in `tests/unit/test_two_stage_payloads.py`. The full suite had 970 passes, 2 known failures and 2 skips.
- The [Phase 3 report](reports/API_RECOMMENDATION_PHASE_3_REPORT.md) lists the affected files and before-and-after checks.

## 2026-11-18 — Consolidate registration policy calculations
- Centralized credit bounds, exact arithmetic and registration caps in `src/recommendation/registration_policy.py`.
- Updated the API course validators, adapter, service and core inputs and constraints to share calculations while retaining their validation.
- Added policy and HTTP parity coverage. The full suite had 981 passes, 2 known failures and 2 skips.
- See the [Phase 4A report](reports/API_RECOMMENDATION_PHASE_4A_REPORT.md) for affected files and verification.

## 2026-11-18 — Phase 4B student snapshot consolidation
- Shared semester and GPA trend derivation in `src/recommendation/inputs.py`, preserving each boundary's missing values.
- Delegated failed-credit ratio and enrollment-gap calculations from `src/api/adapters/student.py` while retaining source evidence checks.
- Added nine cases in `tests/unit/test_student_snapshot_parity.py` and matched before-and-after responses for 13 synthetic student scenarios.
- All 26 HTTP cases passed. The full suite had 990 passes, 2 known frozen-history filename failures and 2 skips.

## 2026-11-18 — Phase 5 scoring and ranking separation
- Split aggregation from the legacy sorted summary in `src/recommendation/plan_scoring.py`. `src/recommendation/two_stage_engine.py` uses aggregation before final ranking.
- Shared GPA metrics in `src/recommendation/shortlist.py` and the final scorer while preserving each stage's weighted totals.
- Added three checks in `tests/unit/test_plan_scoring.py`. Synthetic recommendation and observed-plan outputs matched before and after.
- Passed 200 focused and 26 HTTP cases. The full suite had 993 passes, 2 known frozen-history filename failures and 2 skips.

## 2026-11-18 — Phase 6 readiness and frozen history selection
- Shared Pareto and history compatibility checks in `src/recommendation/serving.py` and consolidated readiness in `src/api/service.py`.
- Passed one verified history snapshot per built-in engine request into `src/recommendation/two_stage_engine.py`, preserving the public injected-engine call.
- Added rollback, busy-worker and injected-engine checks in `tests/integration/test_api_stable.py`. All 16 before-and-after serving scenarios matched.
- All 29 HTTP tests passed. The full suite had 996 passes, 2 known frozen-history filename failures and 2 skips.

## 2026-11-19 — Phase 7 API compatibility audit and documentation
- Audited four Python compatibility paths and retained them because downstream usage remains unverified.
- Updated README, the architecture and API contract, and the pipeline map to reflect serving, ranking, and the 31/43 feature contracts.
- Confirmed all 23 forwarded names and all 29 HTTP cases. Full suite matched Phase 6 with 996 passed, 2 known failures and 2 skips.
- Recorded the consumer matrix and the actual Phase 4B, 5 and 6 sequence in the [Phase 7 report](reports/API_RECOMMENDATION_PHASE_7_REPORT.md).

## 2026-11-20 — Phase 8A training attempts and historical curriculum matches
- Corrected degree-scoped, status-qualified attempts after 20193 in `clean_student_course.py`. Updated the Backend docstring in `inputs.py`, README and the pipeline map.
- Corrected separate join counts in `build_student_course_enriched.py`. All 67 historical curriculum misses reached both training matrices.
- Extended `test_clean_student_course.py` and `test_build_student_course_enriched.py`. Passed 209 related unit tests and 32 integration tests.
- Full suite had 1,010 passes, two known failures and two skips. [Arabic handover report](reports/PHASE_8A_TARGETED_CORRECTIONS.md)

## 2026-11-21 — Data Cleaning pilot build and validation

- Ran all nine data stages through `src.main` and verified 15 new Parquet outputs under `data/clean/`, `data/merged/`, and `data/temporal/`.
- Confirmed 356,988 train and 67,569 test outcomes and 39,472 additional temporal registrations. Later outlier triggers excluded 4,104 training outcomes.
- Passed 283 focused tests. The full suite had 1,010 passes, two known frozen-history filename failures, and two skips.
- Updated `PROJECT_PIPELINE_SUMMARY.md`, `SECTION_DATA_CLEANING.md`, and `PIPELINE_REVIEW_STATUS.md` in `docs/project_overview/` with actual results and the pending decision on temporal data acceptance.

## 2026-11-21 — Features build and grade-history validation

- Built and reopened both 92-column temporal feature tables, the training Course History state, and frozen bundles for 20243 and 20251.
- Verified ordered 31/43 matrices and historical course and roster context. Degree-scoped GPA recalculation changed 4,728 train and 9 test rows, blocking Modeling readiness.
- Focused suite had 158 passes and two known filename failures. Full suite had 1,010 passes, the same two failures, and two skips.
- Recorded results in `docs/project_overview/SECTION_FEATURES.md`, `PROJECT_PIPELINE_SUMMARY.md`, and `PIPELINE_REVIEW_STATUS.md`.

## 2026-11-21 — Phase 8B degree-scoped GPA history

- Scoped both GPA lags to student and degree in `src/features/temporal_features.py` and verified seven cases in `tests/unit/test_temporal_features.py`.
- Rebuilt seven Features outputs, verified all input fingerprints, and matched both model matrices and cutoff bundles to their contracts.
- Focused tests had 164 passes and the two known filename failures. The full suite had 1,016 passes, the same failures, and two skips.
- Recorded GPA changes and diagnosed source counter discrepancies in `SECTION_FEATURES.md`, `PROJECT_PIPELINE_SUMMARY.md`, and `PIPELINE_REVIEW_STATUS.md`.

## 2026-11-21 — Train both model stages on degree-scoped GPA features

- Trained the 43- and 31-feature grade and fail models on the corrected Features data. All 33 input and source fingerprints matched before and after fitting.
- Saved four models and supporting files under `models/`, `data/artifacts/`, and `data/evaluation/shortlist/`.
- Reopened the four models and reproduced the predictions and metrics on 67,569 holdout rows. All 102 focused tests passed.
- Recorded holdout results and limits in `PROJECT_PIPELINE_SUMMARY.md` and `PIPELINE_REVIEW_STATUS.md`.

## 2026-11-25 — Count cumulative missing regular semesters

- Share one chronological count between the API adapter and temporal feature builder, using only history before each target.
- Keep the Cleaning outlier input and `attempt_number` and `total_*` mappings under their existing contracts.
- Passed 188 focused and 245 broader tests. Read-only build changed only `observed_gap_semesters` on 2,748 train and 1,554 test rows.
- Recorded the approved definition in `SECTION_FEATURES.md` and the pending rebuild and retraining in `PIPELINE_REVIEW_STATUS.md`.

## 2026-11-25 — Map diploma and degree counters from the university response

- Read diploma fields from `studentAcademicInfo` and prefer the five specified `studentDegreeInfo` counters over legacy supplements.
- Compute the failure credit ratio from those counters and retain separate attestation for `current_gpa_credits`.
- Passed 87 focused and 257 broader tests. The real sample's mapped credits and semester count differ from its saved holdout features.
- Documented the API mapping and temporal comparison in `api_contract.md`, `SECTION_FEATURES.md`, and `PIPELINE_REVIEW_STATUS.md`.

## 2026-11-25 — Read university credit bounds in Streamlit

- Removed manual credit entry in university mode and forwarded `registserRule` bounds to FastAPI for its existing registration policy.
- Clarified the optional academic degree identifier. Updated the Streamlit request test; 25 focused tests passed.

## 2026-11-25 — Identify upstream HTTP errors in Streamlit

- University errors now identify the endpoint, HTTP method and parameter names without exposing their values.
- Updated `ui_client.py` and its error regression test; 26 focused tests passed.

## 2026-11-25 — Accept university history statistics in Streamlit

- Validate the semester of raw `CoursesStatistsic` responses in `ui_client.py` and use the local Frozen History bundle for scoring.
- Updated the Streamlit history check and added cutoff regression cases. All 28 focused tests passed.

## 2026-11-25 — Recommend exactly the student's university credit maximum

- Submit `registserRule.MAX_CREDITS` as the exact plan target from Streamlit `views.py` and document it in `README.md`.
- Cover the UI request and FastAPI policy conflict in `test_stable_ui_views.py` and `test_api_stable.py`.
- Passed 28 focused and 233 related tests. The saved university response produced an exact target of 21 credits.

## 2026-11-25 — Bind university evidence and stage cumulative-gap features

- Bind local evidence to the requested student, degree and semester in `ui_client.py` and `streamlit_app.py`.
- Document the private file format in `README.md` and `.env.example` and cover identity matches in `test_ui_client.py`.
- Stage both feature tables and course-history state. Verified cumulative gaps, 31/43 projections and both frozen cutoffs.
- Passed 123 tests. The saved university response still needs official GPA credits, previous statuses and registration policy.

## 2026-11-29 — Apply university GPA, prior attempts, and elective rules

- Use opening `TOTAL_REG_CREDITS` for projections and use `LAST_*` for prior attempts in the student and course adapters and validators.
- Apply `Y/N` to each university, faculty, or degree elective group through the API and plan engine. With `Y`, permit one course needed to complete a group.
- Document the provider contract in `README.md` and `api_contract.md` and cover the changes in HTTP, student snapshot, and engine tests.
- Passed 143 focused tests. Full suite had 1,056 passes, 2 skips, 2 known frozen-history filename failures, and 1 standalone timeout cleanup failure.

## 2026-11-29 — Compare the registered plan with the top recommendation

- `streamlit_app.py` now requests one recommendation and shows two tables with course hours, marks, modeled failure risk, and semester GPA.
- Read recorded courses from the StudentCourse export in `views.py` and reuse outcome validation from `observed_plan.py`. Score the registered plan using earlier data.
- Updated `README.md`, `verify_release.py`, `test_stable_ui_views.py`, and `test_streamlit_stable.py` for the two-table workflow.
- Passed 245 related tests and verified actual data lookup for 20252. Live local scoring requires the serving manifest.

## 2026-11-29 — Generate from saved university JSON replies

- `streamlit_app.py` accepts both saved replies and the two semester fields, using the local FastAPI and Frozen History.
- `app.py` exposes both semesters in direct, completed and replayed recommendation JSON. Updated `README.md` and `api_contract.md`.
- Added coverage in `test_api_stable.py` and `test_streamlit_stable.py`. Passed 9 focused and 133 related tests, with 1 platform skip.
- Saved files passed request parsing. Scoring requires the serving manifest, official registration policy and 14 missing prior course statuses.

## 2026-11-29 — Accept blank prior marks in course replies

- `courses.py` interprets blank and text-null `LAST_FINAL_MARK` values as absent for first attempts and duplicate checks.
- Preserve numeric zero and report the row index for malformed marks. Documented the provider contract in `api_contract.md`.
- Added `test_api_stable.py` coverage for blank marks, invalid values and prior-status requirements. Passed 18 focused and 112 related tests.

## 2026-11-29 — Validate university credit limits and opening counters

- The course adapter, course validator and service accept self-sufficient university limits and report missing evidence when it can change a plan.
- The student adapter and validator prefer explicit opening credits and recover prior enrolled semesters when the closing total is corroborated.
- Updated Streamlit, `README.md`, `api_contract.md`, `test_api_stable.py` and `test_student_snapshot_parity.py`.
- Passed 244 related tests. The attached replies yielded 4,155 feasible plans at 21 credits. Local scoring remains blocked by the serving assets.

## 2026-11-29 — Run the historical demo in the existing Streamlit app

- `demo.py` verifies the trained model files and saved test features before scoring compatible historical requests locally.
- `streamlit_app.py` adds a sidebar demo switch and uses the same two plan tables for local scoring. Updated `README.md`.
- Passed 103 related tests and scored the attached 20251 case through the Streamlit UI test with both tables populated. Added coverage in `test_streamlit_stable.py`.

## 2026-11-30 — Use the previous result semester for course validation

- `courses.py` validates prior result timing with `LAST_PART_ID` and ignores `LAST_REGISTER_SEMESTER_ID` in validation and duplicate checks.
- Updated the Streamlit error and API contract. `test_api_stable.py` covers blank dates, future and target outcomes, and duplicate evidence.
- Passed 72 integration tests. The updated university reply yields all eight candidates and still needs confirmed repeat-policy evidence.

## 2026-11-30 — Confirm dated university attempt counts

- `courses.py` and the course adapter accept the confirmed count for dated prior outcomes and report missing repeat-credit policy separately.
- Aligned the service comment and API contract. Added failed and withdrawn repeat cases in `test_api_stable.py`.
- Passed 74 integration tests. The updated university reply verified all eight candidates and still requires repeat-credit limits.

## 2026-11-30 — Count repeat hours only toward the general load

- Removed the separate university repeat-credit gate in `courses.py` and used the plan target as the core bound in `service.py`.
- `schemas.py` accepts both legacy limits as optional. Updated `api_contract.md` and tested plans containing both kinds of repeats in `test_api_stable.py`.
- Passed 190 related tests. The second university reply yielded nine feasible 18-credit plans. Its demo snapshot is absent from the saved holdout.

## 2026-11-30 — Load a verified demo bundle for additional students

- `build_artifact_manifest.py`, `paths.py` and `two_stage_artifacts.py` support a separate, verified `models/demo` bundle for the archived models.
- The student adapter computes the archived enrollment-gap definition in the demo. `demo.py` and `streamlit_app.py` use the manifest and validate requests without a held-out row lookup.
- Updated `README.md` and the artifact, snapshot and Streamlit tests for the wider demo path.
- Passed 170 tests. Ran both supplied cases in one Streamlit session, returning 21 and 18 hours with both plan tables.

## 2026-11-30 — Read the actual plan directly in Streamlit

- Removed the alternative registration and outcome upload section from `streamlit_app.py`. The actual plan uses the local university export.
- Updated `README.md` and made `verify_release.py` exercise the normal lookup with a synthetic export.
- Updated `test_streamlit_stable.py` to verify the remaining upload fields. Passed 32 related tests.

## 2026-11-30 — Simplify local recommendation input in Streamlit

- Removed the full-request upload and paste option from `streamlit_app.py`. Local input uses the two university replies and semester fields.
- Updated `README.md`, the Streamlit integration tests and `verify_release.py` to use the saved-reply form.
- Passed 42 related tests.

## 2026-11-30 — Explain saved-reply validation failures in Streamlit

- `streamlit_app.py` shows Arabic reasons for missing attempt evidence, missing earned credits, and unconfirmed exceptions, with the original error details available.
- Updated `test_streamlit_stable.py` to cover a reply with multiple errors and successful retry after switching inputs.
- Passed 108 related tests. Verified the five real reply pairs in a mixed order and confirmed that earlier results clear on each switch.

## 2026-11-30 — Use course availability flags and treat null earned credits as zero

- `courses.py` and its adapter use the availability flags for eligibility and ignore the reason code in duplicate checks.
- An explicit null earned-credit balance becomes zero. Updated the API schema, Streamlit diagnostics, documentation, and HTTP and UI tests.
- Passed 135 tests. The real UI returned 18-credit plans for cases 3 and 5. Case 4 completed with no exact 18-credit plan.

## 2026-11-30 — Show the actual plan’s predicted semester GPA in the demo

- `streamlit_app.py` displays the Stage 2 forecast alongside the recorded semester GPA using the existing observed-plan prediction.
- `test_streamlit_stable.py` covers both entries, missing predictions, and regular API mode. Updated `README_RECOMMENDATION_AR.md`.
- Passed 185 tests and verified both actual-plan GPA metrics with a real saved reply pair in Streamlit.

## 2026-11-30 — Display forecasts for registered courses in a separate demo table

- `streamlit_app.py` shows predicted marks, course hours, failure risk, and expected semester GPA for the actual registration in its own table.
- Updated `test_streamlit_stable.py` and `README_RECOMMENDATION_AR.md` to cover the three-table display and missing predictions.
- Passed 91 tests and confirmed per-course predictions in Streamlit using a real saved reply pair.

## 2026-12-02 — Use the local demo for Streamlit JSON input

- `streamlit_app.py` offers two input sources. JSON runs the existing demo and University replies still go to FastAPI.
- `ui_client.py` loads JSON context without HTTP configuration. Updated `README.md` and `README_RECOMMENDATION_AR.md`.
- `test_streamlit_stable.py` and `verify_release.py` cover source routing, readiness, and plan tables.
- Passed 194 tests and a JSON smoke test with real archived models. Standard publication stopped on a training-source hash mismatch.

## 2026-12-02 — Publish retrained LightGBM models with cumulative gap features

- Rebuilt the feature tables, fitted both model pairs, regenerated evaluation outputs, and published `models/shortlist` with verified training fingerprints.
- `paths.py`, `two_stage_artifacts.py`, `build_artifact_manifest.py`, and `demo.py` preserve the pinned archive in `models/demo/stage2`. Updated `README.md`.
- Updated path, history, and artifact regression tests. Pinned the supported TestClient dependency in `pyproject.toml` and `requirements.lock`.
- Reproduced 67,569 holdout predictions and passed local HTTP and JSON checks. Full suite passed 1,101 tests with one Windows skip and zero warnings. Live University DNS remains unavailable.

## 2026-12-02 — Identify timed-out Streamlit API requests

- `ui_client.py` names the affected University endpoint or FastAPI and distinguishes connection and response timeouts.
- `test_ui_client.py` verifies endpoint identification and keeps private request details out of the message. Updated `README.md`.
- Passed 114 focused tests with warnings treated as errors. Local FastAPI was ready. The University hostname configured on Windows still failed DNS resolution.

## 2026-12-03 — Package the offline beta assets

- Updated `tools/prepare_release.py` to include the verified offline demo bundle and Arabic guide, and use the current frozen-history loader.
- Removed the obsolete build manifest from the runtime package prerequisites; serving and the offline demo load without it.
- The local demo loaded both model stages and produced three plans for a synthetic registration.

## 2026-12-03 — Allow more time for FastAPI recommendation responses

- `ui_client.py` uses a separate configurable response timeout for direct recommendations. Streamlit displays a spinner while plans are calculated.
- Updated `.env.example`, `README.md`, and `test_ui_client.py`. Passed 107 focused tests with warnings treated as errors.
- A synthetic request with 18,564 feasible plans returned HTTP 200 in 252 seconds. The recommendation response timeout defaults to 300 seconds.

## 2026-12-05 — Document academic performance and release readiness

- Filled `docs/limitations.md` with the Arabic handover assessment, observed course combinations, semester and cumulative GPA comparisons, and criteria for rollout.
- Reproduced the deployed predictions on 67,569 marks and 12,720 observed plans. All 220 selected tests passed.
- The source packaging check remains blocked by a tracked environment file.

## 2026-12-12 — توثيق تاريخ المرشد الأكاديمي وقرارات التنفيذ

- أضيف `docs/reports/PROJECT_HISTORY_AND_ENGINEERING_GUIDE_AR.md` لتتبع 31 محادثة ومقارنة العثرات والقرارات بالكود الحالي.
- رُبط الدليل من `README.md` لتسهيل الوصول إلى قاموس الميزات وخريطة التغيير والتشخيص وحدود الاعتماد.
- نجح 597 اختباراً محلياً وتطابقت تنبؤات النماذج الأربعة على 67,569 صفاً لكل نموذج دون تدريب أو اتصال بالجامعة.

## 2026-12-13 — نماذج سنوية ومقارنة الخطتين وحساب التراكمي

- أضيفت حزمتا 2023 و2024 وست لقطات تاريخية مع إبقاء النموذج الأساسي في `paths.py` و`modeling/{train_by_year,build_artifact_manifest}.py` و`recommendation/annual.py`.
- فُصل التسجيل المحلي عن المقترح وحُفظ عدّاد الإعادات في `api/{app,schemas,service,semester,timeline_data,agpa,adapters/courses,validators/{courses,student}}.py` و`clean_student_course.py` و`observed_plan.py`.
- أضيفت مقارنة الفصول وإعدادات الجامعة في `academic_advisor_streamlit/{timeline,views,streamlit_app,ui_client,demo}.py` و`.env.example` و`README.md`.
- نجح 1189 اختباراً وتخطّى Windows اختباراً واحداً. تحقّقنا من ثمانية فصول محلياً بخدمات جامعة محاكاة لتعذّر حلّ اسم الخادم.

## 2026-12-13 — قراءة تراكمي الجامعة واستعادة الفصول الغائبة عن الملخّص

- يقرأ `src/api/agpa.py` القيمة الرقمية من `data` عند نجاح الطلب، ويختبر `tests/unit/test_agpa.py` صيغ النجاح والرفض.
- يطابق `src/api/{timeline_data,semester}.py` ساعات التسجيل المحلي بردّ الفصل لعرض المعدلات دون تمريرها للنموذج.
- يجمع `tools/academic_advisor_streamlit/{timeline,streamlit_app}.py` تواريخ التسجيل وينبّه لقيود الإتاحة بعد التسجيل، مع شرح في `README.md`.
- غطّى `tests/integration/test_semester_evaluations.py` الملخّصات الناقصة والقبول المتأخر. نجح 1215 اختباراً وتخطّى Windows واحداً، وطابقت المحاكاة ثمانية فصول.

## 2026-12-13 — اختيار أعلى عدد ساعات ممكن للخطة المقترحة

- تختار `src/recommendation/{constraints,inputs,two_stage_engine}.py` أعلى مجموع صالح عند تعذّر بلوغ السقف قبل ترتيب الخطط.
- أضافت `src/api/{schemas,service,semester}.py` خيار تعظيم الساعات مع حفظ الحد الأدنى وطلبات الساعات الدقيقة.
- تفعّل `tools/academic_advisor_streamlit/{views,streamlit_app}.py` الخيار وتعرض السقف والساعات المختارة. حُدّث `README.md` و`docs/README_RECOMMENDATION_AR.md`.
- غطّت `tests/unit/test_two_stage_constraints.py` و`tests/integration/{test_api_stable,test_semester_evaluations}.py` القيود والتراكمي. نجح 1227 اختباراً وتخطّى Windows واحداً.
