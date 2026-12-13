# Academic Advisor Stable

[دليل المشروع وتاريخ قراراته وعثراته، من نقل البيانات إلى اختبار التوصية](docs/reports/PROJECT_HISTORY_AND_ENGINEERING_GUIDE_AR.md)

[شرح مبسّط للميزات والتدريب وطريقة توليد التوصية](docs/README_RECOMMENDATION_AR.md)

مسار مستقل لإعادة بناء بيانات التوصية الأكاديمية من الخام، وتدريب نماذج LightGBM، وتشغيل `TwoStagePlanRecommender`. تتيح واجهة Streamlit رفع ردود الجامعة المحفوظة لتشغيل العرض المحلي، أو جلب الردود من الجامعة وإرسالها إلى FastAPI للتوصية.

ملفات تنظيف Stable الحالية هي الأساس المعتمد. يحافظ النقل على السياسات والحسابات الحالية، بما فيها `diploma_gpa` و`null` والمحاولات والتقسيم والميزات والأوزان والقيود والترتيب. لا يحتاج التشغيل إلى المشروع القديم أو مخرجاته.

## التشغيل بعد البناء

شغّل Streamlit وافتح الواجهة على `http://127.0.0.1:8501`. خيار **JSON محلي** هو الافتراضي ويحمّل حزمة العرض من `models/demo/manifest.json` مع أصولها المحلية.

```powershell
.\.venv\Scripts\python.exe -m streamlit run tools/academic_advisor_streamlit/streamlit_app.py --server.address 127.0.0.1 --server.port 8501 --server.headless true --browser.gatherUsageStats false
```

لاستخدام **واجهات الجامعة**، جهّز أصول النشر الموثّقة أدناه، واضبط الروابط ومفاتيح الخدمة والإدارة والتحديث النهائي في `.env.local` وفق `.env.example`. شغّل FastAPI في نافذة أخرى.

```powershell
.\.venv\Scripts\python.exe -m uvicorn src.api.app:create_app --factory --env-file .env.local --host 127.0.0.1 --port 8000
```

تحقّق من `recommendation_readiness.ready=true` عبر `/health` أو زر **فحص جاهزية الخدمة** عند اختيار واجهات الجامعة. أعد تشغيل الخدمتين بعد اعتماد أصول جديدة. [عقد HTTP](http://127.0.0.1:8000/docs) · [جاهزية FastAPI](http://127.0.0.1:8000/health)

### مقارنة كل فصول طالب

في **واجهات الجامعة** أدخل معرّف الطالب كما هو، واختر **كل الفصول المسجّلة** ثم **جلب السجلات ومقارنة الخطط**. يبدأ الاستعلام عن `getStudentDegreeInfo` بالفصل `20231`. قد يقتصر `studentSummaryInfo` على الفصول الأسبق، لذا تجمع البوابة فصول الملخّص مع تواريخ التسجيل المحلي بحالتي `R` و`E` للطالب والدرجة نفسيهما ابتداءً من `20231`. قد تُظهر ملخّصات الفصول اللاحقة فصولاً إضافية. يعالج خيار **مقارنة فصل واحد** فصلاً تختاره. تستدعي البوابة خدمات الطالب والمقررات والإحصاءات لكل فصل وتعيد استخدام ردّ الطالب الخاص بالفصل نفسه ضمن المقارنة.

إذا تعذّر جلب سجلّ `20231` وكان أول تسجيل محلي لاحقاً، تستعلم البوابة عن فصل التسجيل الأول وتتحقّق من هوية الطالب ودرجته. عند تعدّد الدرجات يلزم تحديد الدرجة المقصودة. يظلّ خيار **مقارنة فصل واحد** محصوراً بالفصل المطلوب.

إذا غاب الفصل المستهدف عن الملخّص وغاب عدد مواده عن `studentDegreeInfo`، تؤخذ معدلاته المسجّلة من `GPA_POINTS` و`END_AGPA_POINTS` في ردّه عند تطابق ساعاته الموجبة مع التسجيل المحلي. تُستخدم النتائج للعرض فقط. عند تعذّر جلب مدخلات التوقع يمكن إبقاء التسجيل المحلي ظاهراً. تحذّر الواجهة إذا احتوى ردّ المقررات نتائج للفصل نفسه لمواد مصنّفة غير قابلة للطلب، إذ قد تختلف خيارات الجامعة عن تلك المتاحة قبل التسجيل.

| الفصل المستهدف | نهاية تدريب المرحلتين | الحزمة |
|---|---|---|
| 20231 إلى 20233 | 20223 | `models/by_year/2023` |
| 20241 إلى 20243 | 20233 | `models/by_year/2024` |
| 20251 وما بعده | 20243 | حزمة FastAPI الأساسية |

تحتاج كل مقارنة إلى تاريخ مقررات تراكمي معتمد حتى الفصل التقويمي السابق، وإلى أرصدة بداية الفصل. يُقبل `START_TOTAL_REG_CREDITS` و`START_TOTAL__REG_CREDITS` ويجب أن يتطابقا إذا وردا معاً. تقتصر ميزات المعدلات على الصفوف الأسبق من الهدف. تُقرأ المواد الفعلية وعلاماتها من التسجيل المحلي، ويُتوقّع أداؤها بالمرحلة الثانية. تقتصر بدائل التوصية على المقررات المتاحة في ردّ الجامعة وتُرتّب بالآلية المعتادة. لا تؤثر نتائج المقترح في الفصل التالي.

تستخدم المقارنة `POST /api/v1/semester-evaluations` مرة لكل فصل بعقد التوصية و`mode=normal` مع `calculate_agpa=true`. يردّ المسار بملخّص `recorded`، والتسجيل المحلي `actual_plan`، وتوقّعه `actual_plan.forecast`، والخطط `recommendations`. يظهر التراكمي المتوقع للتسجيل في `actual_plan.forecast.agpa` وللمقترح الأول في `agpa`. يمكن أيضاً تفعيل الحساب للمقترح الأول وحده بإضافة `calculate_agpa=true` إلى طلب التوصية المعتاد أو خيارات الإدخال المنفصل. الحساب الخارجي معطّل افتراضياً.

يرسل FastAPI طلب GET إلى `ADVISOR_AGPA_API_URL` مع معرّف الطالب النصي وآخر فصل مسجّل فعلياً قبل الهدف، ولو تجاوز صيفياً غير مسجّل. يجمع `gpa` نقاط كل مادة متوقعة مضروبة بساعاتها. يجمع `totalSemesterCredits` ساعات المواد ذات `ATTEMPTS_COUNT=0` فقط، ويُرسل صفر إذا كانت كلها إعادات. الانسحاب السابق الموثّق `W/0` يُحسب محاولة سابقة للنموذج، وتبقى ساعاته في طلب الجامعة. يقرأ العميل الرقم من `data` عند `success=true` ويقبل أيضاً رقماً مباشراً بين صفر وأربعة. في أول فصل يكون التراكمي المتوقع مساوياً للفصلي دون اتصال بالجامعة. يبقى التراكمي غير متاح عند غياب العدّاد أو فشل الخدمة، مع بقاء توقعات المواد. يستخدم الطلب التحقق من شهادة HTTPS ويمكن تحديد شهادة الجامعة في `ADVISOR_AGPA_CA_BUNDLE`.

لإعداد حزمة تاريخية مفقودة بعد بناء الميزات استخدم `python -m src.modeling.train_by_year --year 2023` أو غيّر السنة إلى `2024`. لا تُستبدل الحزم المنشورة. استخدم أداة `src.features.build_frozen_history` للقطات المفقودة من `20223` إلى `20242` بعد توثيق الإقفال وفق تعليمات بناء التاريخ. تحفظ الحزم واللقطات محلياً خارج Git.

## التثبيت على جهاز جديد

تحقق النقل على Windows وPython 3.11. الاعتماديات المقفلة الحالية تتطلب Python 3.11 على الأقل؛ التشغيل على نظام آخر يحتاج تحققًا مناسبًا لذلك النظام.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -m pip install -e ".[api,ui,dev]"
.\.venv\Scripts\python.exe -m pip check
```

`pyproject.toml` هو تعريف الاعتماديات، و`requirements.lock` يسجل البيئة المختبرة. على Linux/macOS يكون Python داخل `.venv/bin/python`.

## الخام المطلوب

ضع الملفات الأصلية دون تعديل محتواها في `data/raw/`:

| الملف | الاستخدام |
|---|---|
| `v_crg_student_course_raw.parquet` | سجل المقررات والتسجيل والـroster |
| `v_add_student_degree_status.parquet` | حالة الطالب وتاريخه الأكاديمي |
| `v_acd_degree_course.parquet` | كتالوج الدرجة والمقررات |
| `v_add_academic_info.parquet` | بيانات الدبلوم |
| `v_acs_grade.parquet` | سلم تحويل العلامة إلى نقاط ودرجات |

ملف طلبات المقررات الخام الإضافي الموجود محليًا غير مطلوب للمسار الأساسي الحالي. لا تستخدم بيانات تنظيف أو ميزات أو نماذج قديمة لتعويض أي مرحلة مفقودة.

## البناء الكامل من الصفر

الأوامر التالية لبناء جديد يحتوي الكود والخام فقط. حزم التاريخ وshortlist ترفض الاستبدال المتعمد؛ لا تحذف مخرجات معتمدة لتجاوز ذلك. للبناء المستقل استخدم نسخة جديدة من الكود والخام، أو أرشفة معتمدة للمخرجات السابقة. تغيير الخام يستلزم إعادة بناء المراحل التابعة.

```powershell
.\.venv\Scripts\python.exe -m src.main --section data
.\.venv\Scripts\python.exe -m src.main --section features
.\.venv\Scripts\python.exe -m src.features.build_frozen_history --as-of-part 20243 --finalized-through-part 20243
.\.venv\Scripts\python.exe -m src.features.build_frozen_history --as-of-part 20251 --finalized-through-part 20251
.\.venv\Scripts\python.exe -m src.main --section modeling
.\.venv\Scripts\python.exe -m src.modeling.build_artifact_manifest --approval-reference "Preserve Business Logic: user decision 2026-11-05" --approval-date 2026-11-05
.\.venv\Scripts\python.exe -m src.main --section evaluation
```

مرجع الاعتماد في المثال يوثق قرار المستخدم بالحفاظ على سياسة Pareto/Balance الحالية. دون مرجع صريح يبقى manifest غير مفعل للترتيب. لا يعد هذا المرجع اعتمادًا أكاديميًا جديدًا لجودة النماذج أو البدائل.

```text
Standard: Data → Features → Modeling → Evaluation

Data: clean_degree_course → clean_student_course → clean_student_status
    → filter_common_students → build_student_course_enriched
    → clean_student_diploma → clean_outliers → build_temporal_split
    → build_registration_roster
Features: temporal outcomes + registration rosters → temporal features
Modeling: 43-feature grade/fail → 31-feature grade/fail
Evaluation: observed-plan GPA from test features and the 43-feature grade model

Explicit serving preparation:
    Temporal features → Frozen history by finalized cutoff
    Trained models → Fresh manifest
    Frozen history + Fresh manifest → TwoStagePlanRecommender → FastAPI → Streamlit
```

ترتيب البناء الحقيقي محفوظ في `src/main.py`. استعرضه بـ`--list` أو افحص الخطوات بـ`--all --dry-run`. التاريخ ذو cutoff محدد ونشر الأصول عمليتان صريحتان؛ لا ينفذهما `--all` تلقائيًا.

| الموضع | الناتج |
|---|---|
| `data/clean/` | التنظيف والربط والإثراء والـroster |
| `data/merged/` | مواضع الدبلوم والشذوذ المعتمدة سابقًا في Stable، محفوظة أثناء النقل |
| `data/temporal/` | التدريب والاختبار ونسختا الـroster |
| `data/features/` | ميزات التدريب والاختبار |
| `data/artifacts/history/as_of_*/` | حزم تاريخ ثابتة ومتحقق منها |
| `models/` | زوج 43 ميزة وmetadata؛ `shortlist_training/` ناتج تدريب زوج 31 ميزة، و`shortlist/` الحزمة المنشورة |
| `data/artifacts/category_levels.json` | ترتيب فئات زوج 43 ميزة |
| `data/evaluation/` | تنبؤات ومقاييس التقييم الجديدة |
| `.api-state/` | SQLite للطلبات المنفصلة؛ ليست جزءًا من بيانات التدريب |

يستخدم المشروع مسار إنتاج واحدًا. الـmanifest يثبت بصمات النماذج والفئات وGradeScale والمدخلات، ويتحقق من توافق الأهداف وترتيب الميزات والـcutoff.

تأتي مسارات المراحل من `src/paths.py` دون aliases أو لاحقات إصدارات للبيانات. فرع الـroster يقرأ الخام والحالة والكتالوج وسجل المستبعدين، ثم يغذي الميزات مع نتائج التقسيم الزمني؛ ليس نسخة بديلة من خط التنظيف. يبقى `data/artifacts/course_history_state.pkl` ناتج تاريخ التدريب، بينما `history/as_of_<part>/` حزم serving مستقلة حسب القطع الزمني.

لا يُشترط اسم ملف خاص عند تمرير `--sources` لبناء التاريخ؛ يجب أن تطابق المصادر عقد الميزات الحالي، مع بقاء فحوص البصمات والنهائية والـcutoff وعدم الاستبدال. `shortlist_training/` مصدر تدريب و`shortlist/` حزمة serving ضمن المسار نفسه.

يسجّل `data/artifacts/build_manifest.json` بصمات البناء عند إنشائه. عند نشر حزمة `shortlist`، يتحقق الناشر من الأوزان والفئات وبصمات مدخلات التدريب المسجّلة. توقّف النشر عند اختلاف إحدى البصمات يعني أن الحزمة تحتاج إلى أصول تدريب تطابق العقد الحالي.

## النماذج والتاريخ

Stage 1 يستعمل 31 ميزة لتقييم كل مرشح، ثم يرتب الخطط المطابقة لعدد الساعات المختار ويحتفظ بما يصل إلى 50 خطة. Stage 2 يحسب 12 ميزة لسياق الخطة والمقررات الأخرى ويعيد التقييم باستخدام 43 ميزة. بعدها يجمع المحرك مؤشرات كل خطة ويمرّرها للترتيب النهائي. لكل مرحلة نموذجان للعلامة والرسوب، والترتيب النهائي محصور بالخطط المختصرة.

الأهداف الحالية `final_mark` و`final_mark < 50`. بقيت شبكة المرشحين والأوزان والتحقق الزمني كما في المصدر؛ التدريب حتى 20243، والتحقق في 2023/2024، والتقييم المحفوظ في 20251/20252. لم يضف النقل تجربة تحسين أو اختيارًا بناءً على أرقام الاختبار. بيانات 2025 سبق استخدامها تاريخيًا وليست اختبارًا جديدًا أعمى.

يبنى التاريخ من prefix نتائج معتمد. لتقييم 20251 تُستخدم نسخة 20243، ولـ20252 نسخة 20251. لا تسمح الحزمة بنتائج الهدف أو المستقبل. يدعم API التحديثات النهائية والتحقق والنشر والتفعيل والرجوع وفق العقود الحالية. خط الأساس الإداري ما زال 20251 كما في المصدر.

## إدخال الطالب وعرض النتائج

في وضع **JSON محلي**، حدّد الفصل المستهدف وفصل التاريخ، وارفع ردَّي `Student_degree_info` و`creditlimits` كما حفظتهما، بما في ذلك الملفات بلا امتداد. يحمّل Streamlit حزمة العرض `models/demo/manifest.json` وتاريخ المقررات المحلي، ويختار حزمة السنة التاريخية لأهداف 2023 و2024. يعمل هذا الخيار من دون اتصال بالجامعة.

يقبل العرض الطلبات التي تجتاز فحوص المدخلات والتوقيت والتاريخ، بما فيها طلبات خارج مجموعة الاختبار المحفوظة. يُحسب انقطاع الطالب حسب تعريف النماذج المؤرشفة، من آخر فصل مسجّل قبل الفصل المستهدف إلى الفصل المستهدف، بافتراض تسجيل الخطة المقترحة. تحفظ الحزمة نسخة المرحلة الثانية وبصماتها ضمن `models/demo/stage2` لاستمرار العرض بعد تحديث نماذج FastAPI. لإعادة إنشاء الحزمة استخدم `python -m src.modeling.build_artifact_manifest --local-demo --archived-feature-contract <path>` في نسخة تحتوي أصول التدريب المؤرشفة المطابقة لبصماتها.

في وضع **واجهات الجامعة**، اضبط الروابط الثلاثة في `.env.local`. ترسل الواجهة `studentId,semesterId` للطالب، و`studentId,degreeId,semesterId` للمقررات، و`part_id` للتاريخ افتراضياً. يمكن ضبط أسماء المعاملات بالمتغيرات `ADVISOR_UI_STUDENT_PARAMS` و`ADVISOR_UI_COURSES_PARAMS` و`ADVISOR_UI_HISTORY_PARAMS`. يحمّل FastAPI حزمة النشر المعتمدة من `models/shortlist/manifest.json`.

تجلب الواجهة ردود الطالب والمقررات والتاريخ قبل إرسال طلب التوصية إلى FastAPI. عند فشل الاتصال، تعرض الرسالة اسم الخدمة التي تعثّر طلبها. لمقارنة السلوك مع Postman، طابق طريقة الطلب والعنوان وأسماء المعاملات وقيم الفصل في الطلب نفسه.

تنتظر الواجهة ردّ حساب التوصية من FastAPI حتى 300 ثانية افتراضياً. يمكن ضبط هذا الانتظار في `.env.local` عبر `ADVISOR_UI_RECOMMENDATION_TIMEOUT`. تبقى مهلة فتح الاتصال وطلبات الجامعة وفحص الجاهزية ضمن `ADVISOR_UI_HTTP_TIMEOUT`.

تستخدم التوصية والمقارنة في Streamlit سقف `data.registserRule.MAX_CREDITS`. إذا تعذّر بلوغه، يختار المحرك أعلى مجموع ساعات يمكن تشكيله من المواد المؤهلة دون تكرار، مع احترام الحد الأدنى وقيود التسجيل والمتطلبات والإعادة. إذا كان السقف 21 والمتاح 18 ساعة صالحة، تُرتّب خطط 18 ساعة فقط. وإذا كان السقف 17 وكل مادة 3 ساعات، يمكن اختيار 15 ساعة عندما تسمح القيود. عند غياب أي خطة صالحة ضمن الحدود يعود `no_feasible_plan`. يبقى التسجيل الفعلي مستقلاً عن اختيار ساعات المقترح.

تُفعّل الواجهة `maximize_available_credits=true` في طلب FastAPI مع `target_credits`، وتُفعّل المقارنة هذا الخيار تلقائياً عند ترك حقول الساعات فارغة. في الطلبات المنفصلة يمرّ الخيار ضمن `recommendation` في جزء الطالب. تحتفظ طلبات الساعات الصريحة التي لا تفعّل الخيار بسلوك المطابقة الدقيقة. يعرض `metadata.requested_credits` السقف، ويعرض `metadata.target_credits` الساعات المختارة عند النجاح. يُحسب التراكمي للمقترح الأول من مواده الفعلية بعد اختيار الساعات.

يعتمد التحقق حدود الرد عندما تتطابق حدود الدراسة والتخرج الفعلية، ويتوفر توثيق عدّ المحاولات عند الحاجة، وتكفي أرصدة مجموعات المقررات غير الاختيارية لكل الخطط الممكنة. تعتمد أهلية المقرر على `IS_REQUESTABLE` و`ALLOW_REGISTER`، وتعني `null` في `REQUIREMENT_PASSED_CREDITS` صفر ساعات مجتازة للمجموعة.

للتجربة على طالب واحد، يمكن تحديد ملف JSON خاص عبر `ADVISOR_UI_INTEGRATION_CONTEXT_FILE`. ضع هوية الطلب في `identity` بالحقول `student_id` و`degree_id` و`part_id`، وسياسة التسجيل عند الحاجة في `courses.registration_policy`. يعطي FastAPI الأولوية لرصيد ساعات بداية الفصل `START_TOTAL__REG_CREDITS` إذا أرسله رد الطالب، ويقرأ حالة المحاولة السابقة من `LAST_FINISH_STATUS`. يمكن إرفاق مصادر بديلة موثقة عند الحاجة في `student.student_values.current_gpa_credits` و`courses.previous_course_statuses`. تتحقق الواجهة من تطابق الهوية مع الطلب. احفظ الملف محلياً تحت `data/` المتجاهل في Git.

رد الجامعة المتوقع للتاريخ هو `part_id, rows[], finalization?`. يحتاج صفّ التحديث إلى `degree_id, course_id, faculty_id, plan_requirement_type_id, course_credits, count, fail_count, retake_count, mark_sum`، ويُرفض الحقل القديم `attempt_sum`. صيغة `CoursesStatistsic` غير المكتملة لا تُحوّل تخمينيًا. يجلب وضع الجامعة الرد ويتحقق من عقده. يثبّت طلب التوصية نسخة التاريخ المحلية المتحقّق منها حتى انتهاء التنبؤ. استيراد تحديثات الجامعة ونشرها وتفعيلها يتم عبر إدارة التاريخ.

تعرض الواجهة **الخطة الفعلية** و**أفضل خطة مقترحة**، ويعرض **JSON محلي** أيضاً جدول **توقّع الخطة الفعلية**. تعرض الجداول المقررات والساعات والعلامة واحتمال الرسوب، وملخصاً لمجموع الساعات والمعدل الفصلي وساعات الرسوب المتوقعة. تُقرأ التسجيلات والعلامات النهائية الفعلية من تصدير `v_crg_student_course` حسب الطالب والدرجة والفصل، ويُقرأ المعدل الفصلي من سجل حالة الطالب عند توفره. عند اكتمال النقاط لمقررات المعدل، يمكن حسابه من النقاط مرجّحةً بالساعات. يحسب النموذج خطر الرسوب للخطة المسجلة باستخدام مدخلات بداية الفصل. تظهر القيم غير المتوفرة فارغة.

## API والمصادقة

الخدمة تستقبل `X-API-Key`. مفاتيح الخدمة والإدارة والتحديث النهائي مختلفة. الإعدادات النسبية تُحل بالنسبة إلى جذر المشروع؛ `.env.local` يحمل محليًا بواسطة `--env-file` عند تشغيل Uvicorn، وتقرأ الواجهة `.env.local` من جذر المشروع، مع دعم `.env` عند غياب الملف المحلي.

| الوظيفة | المسار |
|---|---|
| الجاهزية | `GET /health` |
| مقارنة الخطتين لفصل واحد | `POST /api/v1/semester-evaluations` |
| تحقق الطالب والمقررات | `POST /api/v1/inputs/{student,courses}/validate` |
| التوصية | `POST /api/v1/recommendations`؛ alias: `POST /recommend` |
| الإدخال المنفصل | `POST /api/v1/recommendation-inputs/{student,courses}` |
| حالة الطلب المملوك للمتصل | `GET /api/v1/recommendation-requests/{request_id}` |
| تحقق delta دون نشر | `POST /api/v1/history/deltas/validate` |
| حالة التاريخ | `GET /api/v1/admin/history/status` |
| الوضع | `PUT /api/v1/admin/history/mode` |
| الإدارة الصريحة | `POST /api/v1/admin/history/{initialize,preview,commit,activate,finalization-events}` |

الإدخال المنفصل يعيد 202 حتى اكتمال المكونين، ويمنع التنفيذ المزدوج وإعادة الطلب المتعارضة. `preview` الإداري يكتب حالة معلقة؛ `commit` و`activate` عمليتان مختلفتان. لا تشغل عمليات الإدارة كاختبارات قراءة.

## الاختبارات والتحقق المستقل

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider
.\.venv\Scripts\python.exe tools/verify_standalone.py --approval-reference "Preserve Business Logic: user decision 2026-11-05" --approval-date 2026-11-05
```

الفحص المستقل ينسخ الكود والخام فقط إلى مجلد OS مؤقت، وينشئ بيئة جديدة ويثبت القفل، ثم يعيد البناء والتاريخ والتدريب والنشر والتقييم والاختبارات. يرفض قراءات Python المدققة للمشروع الأصلي وLegacy، ويفحص العمل من دليل مختلف وثبات الخام. تدقيق Python ليس عزلًا على مستوى نظام التشغيل ولا يغطي كل I/O داخل المكتبات الأصلية؛ يكمله فحص اعتماديات المصدر ومسارات الأصول المرتبطة بجذر النسخة الجديدة. لا ينسخ مخرجات التحقق إلى المشروع؛ تنظف بيئته المؤقتة بعد إيقاف عماله المملوكين لها.

تتضمن الاختبارات الفلاتر والربط والحدود الزمنية والفئات والأصول والقيود والترتيب والتاريخ وSQLite وHTTP وJSON المحلي وفصل النتائج عن التنبؤ وعرض Streamlit. بعض بيئات Windows المعزولة تمنع إنشاء حلقة asyncio؛ عند ظهور ذلك شغّل اختبارات HTTP/Streamlit في بيئة تسمح بالاتصال المحلي. اختبار POSIX الخاص بصلاحيات الملفات متجاوز على Windows.

## حدود السلوك المحفوظة والتسليم

بقيت سياسة الدبلوم والقيم المفقودة واستبعاد تاريخ الطالب الكامل وفق الشذوذ كما اعتمدها المستخدم. بقي نطاق تاريخ GPA في الوحدات المنقولة كما في المصدر، مع الحفاظ على تصحيح حدود الدرجة الموجود أصلًا في تنظيف Stable. استبعاد المجموعة قبل التقسيم قد يتأثر بسجلات لاحقة؛ نجاح النقل لا يحوله إلى إثبات خلو كل مراحل الاختيار من التسرب. يُحسب رقم المحاولة في التدريب لكل طالب ودرجة ومقرر ضمن الفصول بعد 20193. [تقرير تصحيحات المرحلة 8A](docs/reports/PHASE_8A_TARGETED_CORRECTIONS.md)

يتطلب تقييم T0 إثبات توقيت لقطة الطالب والأهلية والكتالوج. التراكمي المتوقع لا يطبق الاستبدال الرسمي، وحدود الأداء التشغيلي ما زالت غير محسومة. نجاح الاختبارات والتنبؤ بالخطة المرصودة لا يثبت النتيجة الفعلية لخطة بديلة.

يتكون تسليم قابل لإعادة البناء من `src/`, `tools/`, `tests/`, `pyproject.toml`, `requirements.lock`, `.env.example`, هذا README و`docs/api_contract.md` والخام المصرح به. تُولد البيانات المعالجة والنماذج داخله. لا تُسلّم `.venv`, `.env.local`, SQLite أو تقارير الطلاب دون حاجة وصلاحية محددتين. التغييرات مسجلة بإيجاز في `docs/CHANGELOG.md`؛ لم يُنشأ commit أو merge ضمن النقل.

## سجل ملفات النقل والتعديلات التقنية

الاختصارات بين الأقواس أدناه تسرد الملفات الفعلية داخل الدليل المذكور. لم تُستبدل ملفات التنظيف أو `academic_calendar.py` أو ملفات `__init__.py` القائمة بنسخ Legacy.

| الملفات | السبب |
|---|---|
| `src/data/building/{filter_common_students,build_student_course_enriched,build_temporal_split,build_registration_roster}.py` | نقل بناء البيانات وتكييف الاستيرادات والمسارات |
| `src/features/{feature_contract,temporal_features,build_temporal_features,frozen_history,build_frozen_history}.py` | نقل الميزات والتاريخ؛ مصادر metadata نسبية |
| `src/modeling/{training_config,train_models,shortlist_features,train_shortlist_models,build_artifact_manifest}.py` | تدريب الزوجين من الجديد، واستخراج الاعتماد الضروري من experiments ونشر manifest متوافق |
| `src/recommendation/{two_stage_engine,two_stage_artifacts,inputs,registration_policy,constraints,course_status,plan_generation,plan_scoring,shortlist,ranking,ranking_policy,balance_policy,serving,history_update,cumulative_history}.py` | مسار TwoStage، الحسابات المشتركة، تثبيت تاريخ الطلب، والتحقق من أصول النموذج وسياسة الترتيب |
| `src/grade_scale.py` | تحويل العلامات والنقاط الحالي دون تغيير |
| `src/api/{app,schemas,service,settings,request_store}.py` | خدمة HTTP وعقودها وإعداداتها وحالة الإدخال المنفصل في SQLite |
| `src/api/adapters/{__init__,student,courses,history}.py`؛ `src/api/validators/{__init__,common,student,courses,history}.py` | المسارات الرئيسية لتحويل مدخلات الجامعة والتحقق من مصادرها وحقولها |
| `src/api/{validation,student_adapter,courses_adapter,history_adapter}.py` | مسارات استيراد قديمة تمرّر الأسماء إلى تطبيقاتها الأصلية. للتكاملات الجديدة استخدم المسارات في [عقد API](docs/api_contract.md#python-imports). |
| `src/evaluation/{__init__,evaluate_plan_gpa,observed_plan}.py` | تقييم جديد؛ فصل التنبؤ بالخطة المسجلة عن ربط نتائجها، ومنع طباعة معرفات الطلاب |
| `src/{main,paths}.py` | نقطة تشغيل وترتيب اعتماديات ومسارات مركزية canonical |
| `tools/__init__.py`؛ `tools/academic_advisor_streamlit/{__init__,ui_client,views,streamlit_app}.py` | واجهة تقييم مخصصة وعميل HTTP ومقارنات بمدخلات محققة |
| `tools/verify_standalone.py` | بناء مستقل من الكود والخام وبيئة جديدة، مع تنظيف العمليات المملوكة عند timeout |
| `pyproject.toml`؛ `requirements.lock` | اعتماديات المراحل والقفل المختبر وPython 3.11 واكتشاف حزمة tools |
| `.gitignore`؛ `.env.example` | إهمال حالة API والأسرار المحلية وشرح متغيرات التشغيل |
| `README.md`؛ `docs/api_contract.md`؛ `docs/CHANGELOG.md` | تعليمات إعادة البناء والعقود ومرجع قرار الحفاظ على السياسة وسجل التحقق |

اختبارات المرحلة المنقولة أو المضافة والتعديل التقني الوحيد على اختبارات التنظيف:

| الملفات داخل `tests/` | الغرض |
|---|---|
| `unit/test_{filter_common_students,build_student_course_enriched,build_temporal_split,build_registration_roster}.py`؛ `unit/test_clean_student_status.py` | بناء البيانات وفحص مجموعة المسارات canonical بدقة |
| `unit/test_{temporal_features,feature_contract_responsibilities,frozen_history}.py` | الميزات وحدود التاريخ وسلامة الحزم |
| `unit/test_{train_models,training_config,main_runner,fresh_artifact_metadata,migration_ranking_provenance}.py` | عقود التدريب والتشغيل والفائز الفعلي ومرجع السياسة |
| `unit/test_two_stage_{artifacts,engine,constraints,shortlist,payloads,matrix,activation}.py`؛ `unit/test_{ranking_strategies,balance_policy,history_update,grade_scale}.py` | الأصول والقيود والمصفوفات والحساب والترتيب والتاريخ |
| `unit/{two_stage_fixtures,recommendation_fixtures}.py` | مساعدات اصطناعية للاختبارات دون بيانات طلاب محفوظة |
| `unit/test_{api_request_store,api_portable_settings,cumulative_history}.py`؛ `integration/test_api_stable.py`؛ `synthetic_api.py` | SQLite والإعدادات والتاريخ وعقد HTTP بمدخلات اصطناعية |
| `unit/test_{evaluate_plan_gpa,observed_plan}.py` | حساب GPA، فصل النتائج، الهوية والقيم المفقودة والمدخلات المشوهة |
| `unit/test_{ui_client,stable_ui_views,standalone_staging,standalone_timeout}.py`؛ `integration/{__init__,test_streamlit_stable}.py` | النقل والإعدادات الخاصة وعرض الخطط والبناء المستقل وتنظيف العمال |

المخرجات المولدة في المواضع المبينة أعلاه، ومنها `data/artifacts/build_manifest.json`، ليست ملفات منقولة من Legacy. بقيت بقية اختبارات التنظيف السابقة ضمن مجموعة الانحدار دون تغيير سياساتها.

نتيجة التحقق بتاريخ 2026-11-05: نجح البناء الكامل من الكود والخام في بيئة Python جديدة ومجلد مؤقت مستقل، بما فيه التاريخ والنماذج الأربعة والنشر والتقييم وجاهزية API. نجح 951 اختبارًا في Stable، و951 في النسخة المستقلة؛ تجاوز اختبار صلاحيات POSIX على Windows، وبقي تحذير deprecation من TestClient. تطابقت AST لـ38 وحدة بعد تكييف الاستيرادات والمسارات، وثبتت بصمات الخام وملفات التنظيف. لم يختبر النقل الاتصال الفعلي بواجهات الجامعة، واعتمد فحص عرض الواجهة على Streamlit AppTest لعدم توفر متصفح IAB.
