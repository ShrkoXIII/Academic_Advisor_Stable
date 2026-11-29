# مراجعة قسم البيانات

- تاريخ البناء والتحقق 2026-11-21. استُخدمت ملفات العمل على فرع `data_cleaning` فوق الالتزام `4e55177`، بما فيها تعديلات التنظيف والإثراء الموجودة عند بدء المهمة.
- يتبع الجدول ترتيب مراحل `data` في [`src/main.py`](../../src/main.py). تُشتق مسارات الإدخال والحفظ من [`src/paths.py`](../../src/paths.py).

## السكريبتات بالترتيب ومدخلاتها ومخرجاتها

| # | السكريبت | المدخلات | المخرجات ومكان الحفظ |
| --- | --- | --- | --- |
| 1 | [`clean_degree_course.py`](../../src/data/cleaning/clean_degree_course.py) | `data/raw/v_acd_degree_course.parquet` | `data/clean/degree_course.parquet` |
| 2 | [`clean_student_course.py`](../../src/data/cleaning/clean_student_course.py) | `data/raw/v_crg_student_course_raw.parquet` | `data/clean/student_course_pre_common.parquet` |
| 3 | [`clean_student_status.py`](../../src/data/cleaning/clean_student_status.py) | `data/raw/v_add_student_degree_status.parquet` | `data/clean/student_status_pre_common.parquet` |
| 4 | [`filter_common_students.py`](../../src/data/building/filter_common_students.py) | `data/clean/student_course_pre_common.parquet` و`data/clean/student_status_pre_common.parquet` | `data/clean/student_course.parquet` و`data/clean/student_status.parquet` |
| 5 | [`build_student_course_enriched.py`](../../src/data/building/build_student_course_enriched.py) | `data/clean/student_course.parquet` و`data/clean/student_status.parquet` و`data/clean/degree_course.parquet` | `data/clean/student_course_enriched.parquet` |
| 6 | [`clean_student_diploma.py`](../../src/data/cleaning/clean_student_diploma.py) | `data/raw/v_add_academic_info.parquet` و`data/clean/student_course_enriched.parquet` | `data/clean/student_diploma.parquet` و`data/merged/student_course_enriched_with_diploma.parquet` |
| 7 | [`clean_outliers.py`](../../src/data/cleaning/clean_outliers.py) | `data/merged/student_course_enriched_with_diploma.parquet` | `data/merged/student_course_enriched_without_outliers.parquet` و`data/merged/outlier_students.parquet` |
| 8 | [`build_temporal_split.py`](../../src/data/building/build_temporal_split.py) | `data/merged/student_course_enriched_without_outliers.parquet` | `data/temporal/temporal_train.parquet` و`data/temporal/temporal_test.parquet` |
| 9 | [`build_registration_roster.py`](../../src/data/building/build_registration_roster.py) | `data/raw/v_crg_student_course_raw.parquet` و`data/clean/student_status.parquet` و`data/clean/degree_course.parquet` و`data/merged/outlier_students.parquet` | `data/clean/registration_roster.parquet` و`data/temporal/temporal_train_roster.parquet` و`data/temporal/temporal_test_roster.parquet` |

## ملفات مساندة تمت قراءتها

- [`src/main.py`](../../src/main.py) يأخذ اختيار القسم أو المرحلة، ويشغّل السكريبتات بالترتيب من جذر المشروع ويتوقف عند أول فشل. يطبع `--dry-run` الأوامر فقط.
- [`src/paths.py`](../../src/paths.py) يعرّف المسارات انطلاقًا من جذر المشروع. يعيد المسارات للسكريبتات المستدعية.
- [`cleaning_utils.py`](../../src/data/cleaning/cleaning_utils.py) يستقبل الجداول أو الحقول ويعيد القيم في الذاكرة. يوحّد صيغة أسماء الحقول والمعرّفات، ويعامل النصوص الفارغة وشبيهاتها كقيم مفقودة، ويحذف اللاحقة العشرية الصفرية للمعرّف العددي، ويحوّل الحقول الرقمية إلى أنواع تقبل القيم المفقودة.
- [`academic_calendar.py`](../../src/data/academic_calendar.py) يستقبل `part_id` أو فصلين ويعيد نوع الفصل أو عدد الفصول النظامية الواقعة بينهما. اللاحقتان `1` و`2` نظاميتان و`3` اختيارية.
- [`src/data/__init__.py`](../../src/data/__init__.py) و[`cleaning/__init__.py`](../../src/data/cleaning/__init__.py) و[`building/__init__.py`](../../src/data/building/__init__.py) ملفات حزم فارغة.

## العمليات المنفذة

### 1. الخطة الدراسية

- يوحّد معرّفات الخطة والمقرر والدرجة ونوع المقرر. يحوّل `year_order` و`semester_order` و`requirement_type_id` إلى أعداد صحيحة، و`course_credits` و`credits_count` إلى أعداد عشرية.
- يزيل المسافات الطرفية من الأسماء و`active`، ويحتفظ بـ14 حقلاً. يرتّب حسب `degree_id` ثم `year_order` ثم `semester_order` ثم `course_id`، ويُبقي الصفوف بصرف النظر عن قيمة `active`.

### 2. سجل المقررات والمحاولات

- يطبّع `register_status` و`finish_status`. بعد `20193`، يدخل السجل في العد إذا كان تسجيله `R/E` أو انتهى بـ`W/F/FE/P`، حتى عند غياب العلامة. تكفي أي من الحالتين، ويُحسب السجل مرة واحدة.
- يسقط صفوف `course_id` أو `part_id` المفقودين، ويعامل الفصل غير القابل للتحويل كقيمة مفقودة. يرفض غياب أي مفتاح مطلوب في الصفوف المتبقية وتكرار `student_course_id`. تُفحص سجلات `R/E` قبل تطبيق حد الفصل النهائي.
- يبدأ `attempt_number` من 1 لكل `(student_id, degree_id, course_id)`، بالترتيب الزمني للفصل ثم بالترتيب النصي لمعرّف التسجيل داخل الفصل.
- بعد العد، يقتصر المخرج على تسجيلات `R/E` بحالة إنهاء `P/F/FE/FA`. يحوّل `P` إلى `pass` والبقية إلى `fail` في `course_outcome_status`. يستبعد الصف إذا كانت قيمة أي من `in_agpa` أو `in_gpa` أو `in_credits` تساوي `N`. يحوّل `final_mark` إلى عدد صحيح و`points` و`course_credits` إلى أعداد عشرية.

### 3. حالة الطالب وتاريخه في الدرجة

- يحتفظ بـ`part_id > 20193` ويستبعد اللاحقة `4` قبل حساب التاريخ. يتحقق التقويم بعد ذلك من أن لاحقة الفصل `1` أو `2` أو `3`.
- يحسب `last_enrolled_gpa` لكل `(student_id, degree_id)` من أحدث `gpa_points` متاح في صف سابق يحقق `semester_reg_courses > 0`، بما فيه الفصل الصيفي.
- يستخدم `prev_gpa_points` لأول صف للمجموعة في `20201` عند غياب المعدل السابق ووجود قيمة موجبة في أحد `total_reg_courses` أو `total_reg_credits` أو `start_total_in_courses` أو `start_total_in_credits`.
- يحسب `observed_gap_semesters` من عدد الفصول النظامية بين آخر تسجيل مرصود والفصل الحالي، ويضيف الفصل الحالي إذا كان نظاميًا ولم يسجّل الطالب فيه. تبقى القيمة مفقودة عند غياب تسجيل سابق.
- بعد حساب التاريخ، يستبعد حالات `permanent_status_id` ذات القيم `1, 4, 11, 12, 15, 16, 41`، وصفوف `finish_status = WITHDRAWN`، وصفوف `study_mode` خارج `C` أو المفقودة، وصفوف `degree_id` المفقود. تبقى حالة الإنهاء المفقودة مؤهلة إن اجتازت الشروط الأخرى.

### 4. الطلاب المشتركون

- يحسب التقاطع حسب `student_id` وحده، ويُبقي جميع صفوف الطلاب المشتركين في الجدولين حتى عند اختلاف الدرجات أو الفصول.

### 5. إثراء النتائج

- يربط النتائج داخليًا مع الحالة حسب `(student_id, degree_id, part_id)`، ثم يربطها يساريًا مع الخطة حسب `(degree_id, course_id)`. يرفض تعدد مطابقات الحالة أو الخطة للمفتاح نفسه.
- يميّز الحقول المشتركة بين المقررات والحالة باللاحقتين `_course` و`_status`. يضيف بادئة `plan_` لحقول الخطة خارج مفتاح الربط. يُبقي النتيجة بلا مطابقة خطة ويضع `plan_match = False` وحقول خطة مفقودة. يطبع أعداد المطابقات والاستبعادات.

### 6. الدبلوم

- يحتفظ بـ`student_id` و`diploma_type_id` و`diploma_gpa`. يستبعد النوع المفقود، ويجمع الأنواع خارج الأربعة الأكثر تكرارًا في المصدر تحت `55.111`.
- يملأ `diploma_gpa` المفقود بآخر قيمة متاحة بحسب ترتيب الصفوف بعد فلترة النوع. تبقى القيم المفقودة في بداية الجدول. يرفض معرّف طالب مفقودًا أو مكررًا.
- يضيف الدبلوم إلى النتائج بربط يساري حسب `student_id`، مع الحفاظ على عدد النتائج وترك حقول الدبلوم مفقودة عند غياب المطابقة.

### 7. الشذوذ

- يفحص مؤشرات الحالة مرة لكل `student_status_id` يمثّله جدول النتائج المثرى، ومؤشرات المقرر على مستوى الصف. تُتجاهل المقارنات ذات القيم المفقودة.
- يفحص وقوع `final_mark` ضمن `0–100`، و`points` ومؤشرات المعدل `prev_gpa_points` و`last_enrolled_gpa` و`gpa_points` و`start_agpa_points` و`end_agpa_points` ضمن `0–4`، و`attempt_number` ضمن `1–5`. يفحص أن `course_credits` غير سالب، دون سقف عام للساعات.
- يفحص الحدود العليا الثابتة لـ`observed_gap_semesters` عند 2، و`total_semesters` عند 38، و`reg_total_semesters` عند 36. ويفحص حقول التسجيل والنجاح والرسوب بالترتيب التالي.

| نوع القياس | `semester_reg_*` / `semester_pass_*` / `semester_fail_*` | `total_reg_*` / `total_pass_*` / `total_fail_*` |
| --- | --- | --- |
| `*_courses` | 10 / 10 / 6 | 176 / 87 / 96 |
| `*_credits` | 39 / 27 / 24 | 573.706 / 275.379 / 340.5 |

- يشترط عدم سلبية الحقول ذات السقوف، وحقول البداية والنهاية `start_total_in_courses` و`start_total_in_credits` و`end_total_in_courses` و`end_total_in_credits`، و`degree_credits_count`.
- يفحص ألّا يتجاوز مجموع النجاح والرسوب المسجّل في عدد المقررات والساعات على مستوى الفصل والإجمالي، وألّا يتجاوز `reg_total_semesters` قيمة `total_semesters`، وألّا تقل إجماليات النهاية عن البداية.
- يستبعد جميع نتائج `student_id` عند أي مخالفة، ويحفظ التدقيق حسب الطالب و`scope` و`rule` مع `expected` و`trigger_count` و`min_observed` و`max_observed`.

### 8. التقسيم الزمني

- يختار للتدريب الفصول الثلاثة من كل سنة بين 2020 و2024، وللاختبار `20251` و`20252`. يحصي `20253` كفصل غير مكتمل ويستبعده من المخرجين، ويغفل الفصول خارج القوائم. يعرض نسبة `course_outcome_status = fail` لكل فصل في التقسيم.

### 9. قائمة التسجيل

- يبدأ سجل التسجيل من كشف المقررات الخام ويحتفظ بـ`R/E` و`part_id > 20193`. يطابق حالة الطالب حسب `(student_id, degree_id, part_id)`، ويستبعد طلاب الشذوذ، ويربط بيانات الخطة يساريًا.
- يُبقي التسجيلات التي اجتازت شروط القائمة بصرف النظر عن حالة الإنهاء أو توفر العلامة أو أعلام الإدراج. تتضمن القائمة `student_status_id` و`course_credits` وحالتي التسجيل والإنهاء وحقول الخطة الخمسة، وتبقى حقول الخطة مفقودة عند غياب المطابقة.
- يحفظ القائمة الكاملة مرتبة حسب `part_id` ثم `student_id` ثم `course_id` ثم `student_course_id`، ويقصّ منها قائمتَي التدريب والاختبار باستخدام حدود الفصول نفسها.
- يعتمد قسم الميزات على ملفات النتائج وقوائم التسجيل الزمنية وجدول حالة الطالب. [نقطة الربط في الكود](../../src/features/build_temporal_features.py)

## نقاط تؤثر في تفسير المخرجات

- يعتمد ترتيب المحاولات داخل الفصل على `student_course_id` بسبب غياب طابع زمني داخل الفصل. وقد تساهم صفوف حالة استُبعدت لاحقًا في تاريخ الدرجة، لأن حسابه يسبق تلك الفلاتر. وفي حال وجود صفّين للدرجة نفسها في الفصل نفسه، قد يدخل الأول في تاريخ الثاني وفق ترتيب `student_status_id`، ويُرفض الربط إذا بقي المفتاح مكرّرًا بعد الفلترة. [المحاولات](../../src/data/cleaning/clean_student_course.py) · [الحالة](../../src/data/cleaning/clean_student_status.py) · [الإثراء](../../src/data/building/build_student_course_enriched.py)
- يمكن أن ينقل ملء `diploma_gpa` قيمة من طالب آخر. وتُحسب الأنواع الأربعة من الملف كله بلا حد زمني، لذلك لا يمكن تأكيد إتاحة كل قيمة عند الفصل التاريخي. [الدبلوم](../../src/data/cleaning/clean_student_diploma.py)
- يجري العزل قبل التقسيم الزمني وعلى مستوى الطالب. لذلك يمكن لمخالفة في فصل لاحق استبعاد نتائج أقدم من التدريب. [الشذوذ](../../src/data/cleaning/clean_outliers.py)
- يُنتج المنظّف `course_outcome_status` من حالة الإنهاء، بينما يشتق قسم الميزات `is_fail` من `final_mark < 50`. قد تختلف نسبة الرسوب المطبوعة عند التعارض بين الحالة والعلامة. [التقسيم](../../src/data/building/build_temporal_split.py) · [الميزات](../../src/features/build_temporal_features.py)

## نتائج البناء الفعلي في 2026-11-21

كانت الملفات الستة تحت `data/raw/` قابلة للقراءة. استخدم البناء أربعة منها، وهي الخطة وسجل المقررات وحالة الطالب والمعلومات الأكاديمية. كانت مسارات المخرجات خالية قبل البناء. شُغّلت المراحل عبر `python -m src.main --step <name>` حسب ترتيب `--section data --dry-run` لفحص مخرجات كل مرحلة قبل تشغيل التالية. بقي حجم الملفات الخام وتاريخ تعديلها ثابتين طوال التشغيل، وتطابقت بصمات SHA-256 قبل التقسيم الزمني وبعد اكتمال قائمة التسجيل.

توقف فحصان مساعدان بعد اكتمال مرحلتي المقررات والشذوذ، أحدهما أثناء مقارنة الجداول والآخر أثناء طباعة إحصاءات الفصول. أعيد الفحص من ملفات Parquet المحفوظة ونجح قبل الانتقال للمرحلة التالية في الحالتين.

| المرحلة | المخرج | الصفوف | الأعمدة | الطلاب | الدرجات | المقررات |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | `data/clean/degree_course.parquet` | 4,006 | 14 | — | 58 | 1,503 |
| 2 | `data/clean/student_course_pre_common.parquet` | 459,620 | 14 | 13,082 | 50 | 884 |
| 3 | `data/clean/student_status_pre_common.parquet` | 108,974 | 36 | 13,415 | 50 | — |
| 4 | `data/clean/student_course.parquet` | 456,595 | 14 | 12,792 | 50 | 884 |
| 4 | `data/clean/student_status.parquet` | 107,939 | 36 | 12,792 | 50 | — |
| 5 | `data/clean/student_course_enriched.parquet` | 456,453 | 60 | 12,792 | 50 | 884 |
| 6 | `data/clean/student_diploma.parquet` | 32,524 | 3 | 32,524 | — | — |
| 6 | `data/merged/student_course_enriched_with_diploma.parquet` | 456,453 | 62 | 12,792 | 50 | 884 |
| 7 | `data/merged/student_course_enriched_without_outliers.parquet` | 424,562 | 62 | 12,036 | 50 | 884 |
| 7 | `data/merged/outlier_students.parquet` | 1,027 | 7 | 756 | — | — |
| 8 | `data/temporal/temporal_train.parquet` | 356,988 | 62 | 10,267 | 43 | 823 |
| 8 | `data/temporal/temporal_test.parquet` | 67,569 | 62 | 7,023 | 48 | 749 |
| 9 | `data/clean/registration_roster.parquet` | 474,410 | 15 | 12,036 | 50 | 903 |
| 9 | `data/temporal/temporal_train_roster.parquet` | 389,179 | 15 | 10,276 | 43 | 835 |
| 9 | `data/temporal/temporal_test_roster.parquet` | 74,850 | 15 | 7,145 | 48 | 761 |

أُعيدت قراءة الملفات الخمسة عشر وطابقت أبعادها بيانات Parquet الوصفية. لم تظهر صفوف مطابقة بالكامل أو قيم مفقودة أو تكرارات في المفاتيح المفحوصة (`degree_course_id`، مفتاح الخطة، `student_course_id`، `student_status_id`، مفتاح ربط الحالة، معرّف طالب الدبلوم، ومفتاح سجل قواعد الشذوذ). فُحصت القيم المفقودة لكل عمود. شملت 9 صفوف بلا ترتيب سنة أو فصل في الخطة، و9,529 قيمة `last_enrolled_gpa` مفقودة قبل التقاطع و8,929 بعده، وحقول الخطة والدبلوم عند غياب المطابقة، و10,150 تسجيلًا بلا حالة إنهاء في القائمة الكاملة.

### الفلاتر والربط

1. **الخطة.** بقيت الصفوف الـ4,006 بعد توحيد الحقول.
2. **المقررات.** من أصل 1,017,491 صفاً، اجتاز 867,706 شرط التسجيل أو الإنهاء الأولي، وبقي 867,705 بعد فحص مفتاحي المقرر والفصل. حُسبت المحاولات على 521,071 صفاً بعد حد الفصل. بقي 521,042 تسجيلاً `R/E`، ثم 459,629 بعد فلتر الإنهاء، ثم 459,620 بعد أعلام الإدراج. طابقت إعادة الحساب أرقام المحاولات لكل صف ناتج. امتدت القيم من 1 إلى 14، وشملت 785 قيمة أعلى من 5 قبل التقاطع والإثراء وعزل الشذوذ.
3. **الحالة.** من 189,158 إلى 113,106 بعد الحد الزمني، ثم 113,098 بعد استبعاد الفصل ذي اللاحقة `4`، ثم 110,386 بعد الحالة الدائمة، ثم 109,067 بعد استبعاد `WITHDRAWN`. أبقى شرط نمط الدراسة العدد نفسه، وبقي 108,974 بعد استبعاد الدرجة المفقودة.
4. **التقاطع.** تطابقت مجموعتا الطلاب عند 12,792 طالباً. انحصر 290 طالباً في سجل المقررات و623 في جدول الحالة قبل التقاطع، فخرج 3,025 صف مقرر و1,035 صف حالة.
5. **الإثراء.** طابقت الحالة 456,453 نتيجة من 456,595. خرجت 142 نتيجة بلا حالة مطابقة. طابق المنهاج 456,386 نتيجة، وبقيت 67 نتيجة بقيمة `plan_match = False` وحقول خطة مفقودة. وصلت النتائج الـ67 إلى ملف التدريب.
6. **الدبلوم.** من 32,548 إلى 32,524 صفاً بعد شرط النوع. ملأت القاعدة القائمة 446 معدلاً مفقوداً. طابقت 456,428 نتيجة من 456,453، وبقيت 25 نتيجة بلا بيانات دبلوم.
7. **الشذوذ.** استُبعد 756 طالباً و31,891 صف نتيجة. طابق سجل التدقيق إعادة تشغيل القواعد، واجتازت النتائج المتبقية إعادة فحصها.
8. **التقسيم.** تطابقت صفوف التدريب مع قائمة الفصول `20201–20243` والاختبار مع `20251` و`20252`. بلغ التوزيع 84.08% تدريباً و15.92% اختباراً من النتائج المقسّمة. لم تتداخل معرّفات النتائج، واستُبعدت 5 نتائج لـ`20253` من الملفين. لا توجد نتائج أخرى خارج قوائم الفصول الثلاث.
9. **التسجيل.** من 867,677 تسجيل `R/E` في الخام بقي 521,042 بعد حد الفصل، و515,368 بعد ربط الحالة، ثم 474,410 بعد إخراج 40,958 تسجيلاً لطلاب الشذوذ. بقي 129 تسجيلاً بلا منهاج. طابقت القائمة جميع التسجيلات الخام المؤهلة حسب معرّفها وحقولها. حفظت 49,848 تسجيلاً بلا نتيجة مقابلة في مجموعة النتائج بعد الشذوذ، منها 49,844 بحالة إنهاء خارج قائمة النتائج أو مفقودة و4 بأعلام إدراج `N` رغم حالة إنهاء مؤهلة. حفظت القائمتان الزمنيتان 32,191 تسجيلاً إضافياً للتدريب و7,281 للاختبار، ولكل نتيجة في التقسيم سجل تسجيل. بقي 10,381 تسجيلاً للفصل `20253` في القائمة الكاملة فقط.

| الفصل | نتائج التدريب | تسجيلات التدريب | نتائج الاختبار | تسجيلات الاختبار |
| --- | ---: | ---: | ---: | ---: |
| 20201 | 27,022 | 29,197 | — | — |
| 20202 | 25,841 | 27,981 | — | — |
| 20203 | 8,127 | 8,585 | — | — |
| 20211 | 30,761 | 33,522 | — | — |
| 20212 | 30,318 | 33,150 | — | — |
| 20213 | 9,038 | 9,668 | — | — |
| 20221 | 32,662 | 35,492 | — | — |
| 20222 | 31,596 | 34,964 | — | — |
| 20223 | 10,086 | 10,790 | — | — |
| 20231 | 34,597 | 37,428 | — | — |
| 20232 | 32,729 | 35,510 | — | — |
| 20233 | 9,737 | 10,513 | — | — |
| 20241 | 35,261 | 38,387 | — | — |
| 20242 | 31,624 | 35,778 | — | — |
| 20243 | 7,589 | 8,214 | — | — |
| 20251 | — | — | 34,425 | 38,010 |
| 20252 | — | — | 33,144 | 36,840 |

### مسائل اعتماد البيانات

- استبعدت قواعد الشذوذ 4,104 نتائج من فصول التدريب لـ107 طلاب لم تخرق بياناتهم أي قاعدة عند قصر التدقيق على فصول التدريب. بذلك تعتمد عضوية عينة التدريب على بيانات لاحقة. التصحيح المقترح هو تحديد النطاق الزمني الذي يجوز استخدامه لتحديد أهلية كل عينة قبل تطبيق العزل. [تدقيق الشذوذ وعزله](../../src/data/cleaning/clean_outliers.py#L86)
- ملأ `clean_student_diploma()` 446 قيمة `diploma_gpa` من القيمة السابقة وفق القاعدة الحالية، التي يمكن أن تورث معدل طالب آخر. أي تعديل على السياسة يحتاج موافقة، مثل إبقاء القيم مفقودة حيث لا يوجد مصدر موثّق للطالب نفسه. [تنظيف الدبلوم](../../src/data/cleaning/clean_student_diploma.py#L17)
- بقيت 532 نتيجة مصنّفة `F/FE` مع `final_mark >= 50` بعد استبعاد الشذوذ. تعدّها قاعدة حالة الإنهاء رسوباً، ويصنّفها شرط العلامة في بناء الميزات على نحو مختلف. المقترح حسم تعريف الرسوب المعتمد وتطبيقه على المصدرين قبل اعتماد التقييم. [تنظيف المقررات](../../src/data/cleaning/clean_student_course.py#L26) · [تعريف `is_fail`](../../src/features/build_temporal_features.py#L73)

## الاختبارات

- أُعيد تشغيل الاختبارات بعد اكتمال بناء البيانات في 2026-11-21. شمل التشغيل المركّز 12 ملفاً تحت `tests/unit/`، تلاه تشغيل مجموعة المشروع بـ`python -m pytest -q -ra -p no:cacheprovider`.
- المشغّل والمساعدات · `test_main_runner.py`، `test_clean_utils.py`، `test_academic_calendar.py`.
- التنظيف · `test_clean_degree_course.py`، `test_clean_student_course.py`، `test_clean_student_status.py`، `test_clean_student_diploma.py`، `test_clean_outliers.py`.
- البناء · `test_filter_common_students.py`، `test_build_student_course_enriched.py`، `test_build_temporal_split.py`، `test_build_registration_roster.py`.
- تغطي الاختبارات ترتيب المشغّل، وفلترة السجلات والمفاتيح، وعزل تاريخ الدرجة، وعدّ المحاولات، والربط، وقواعد الشذوذ، وحدود التقسيم، وملفات الحفظ التجريبية.
- أكّد `python -m src.main --section data --dry-run` ترتيب المراحل التسع.

| التشغيل | ناجحة | فاشلة | متخطّاة |
| --- | ---: | ---: | ---: |
| الاختبارات المباشرة للقسم | 283 | 0 | 0 |
| مجموعة المشروع الكاملة | 1,010 | 2 | 2 |

- الفشلان المعروفان في `test_cli_accepts_custom_source_by_contract_without_filename_label`. تنشئ الحالتان المصدر باسم `outcomes.parquet`، وتتوقعان `finalized_outcomes.parquet` و`export.parquet` على الترتيب. تطابقت بصمة الملف واختلف الاسم. لم يظهر فشل جديد مقارنة بالتشغيل الموثّق سابقًا. [الاختبار](../../tests/unit/test_frozen_history.py) · [نتيجة التشغيل السابق](../reports/PHASE_8A_TARGETED_CORRECTIONS.md)
- تخطّى `test_api_request_store.py` حالة صلاحيات الملفات على Windows، وتخطّى `test_two_stage_activation.py` حالة تفعيل أصول النماذج المثبّتة لغيابها. ظهر أيضًا تحذير تقادم من `Starlette TestClient`. [الصلاحيات](../../tests/unit/test_api_request_store.py) · [التفعيل](../../tests/unit/test_two_stage_activation.py)
- تعطّلت المحاولة الأولى للمجموعة الكاملة داخل العزل. أثبت فحص الاختبار `test_http_recommendation_runs_both_stages_and_alias` أن التوقف يقع عند إنشاء `socketpair` محلي في حلقة أحداث Windows أثناء تهيئة عميل FastAPI. اكتملت إعادة تشغيل المجموعة خارج العزل باستخدام البيانات الاصطناعية ومسارات الاختبار المؤقتة. [اختبار التكامل](../../tests/integration/test_api_stable.py)
