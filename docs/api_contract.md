# Stable integration and migration contract

The user's 2026-11-05 instruction, "Start Stable Migration — Preserve Business Logic",
authorizes preserving the existing approved cleaning, missing-value, history,
feature, training, scoring, constraint and ranking behavior while adapting paths,
imports, packaging and runtime integration. Stable cleaning remains authoritative.

The single recommendation path is TwoStagePlanRecommender: 31-feature candidate
scoring, feasible exact-credit plans, at most 50 shortlisted plans, then 43-feature
plan-context scoring. Preserve Pareto v1 at both stages and the existing
B_observed_middle_v1 soft Balance policy. Global Top-K optimality is not guaranteed.

## Serving history and readiness

Check `recommendation_readiness.ready` in `GET /health` for dependency
readiness. Recommendation requests also validate the requested cutoff and model
training cutoffs. Normal mode requires the immediately preceding academic
semester. Backtesting can request an older eligible cutoff when explicitly
enabled. The API verifies and captures one snapshot for the built-in engine.
If another worker changes the active history during inference, scoring continues
with the captured snapshot. A new request evaluates the current history selection
rules again and can receive `503 HISTORY_UNAVAILABLE` for an unavailable cutoff.

Serving requests and delta validation read history without publishing or
activating bundles. Durable preview, commit, activation, rollback and
finalization belong to the administrative workflow.

Recommendation results expose the target semester as `part_id` and the selected
Frozen History cutoff as `history_as_of_part`. Both are JSON integers at the top
level of the result and also appear in `metadata`. This includes empty plan
results and completed split-input results. Request-status lookups include them
inside the `result` object.

## Student response fields

The student adapter reads the diploma GPA and type from `data.studentAcademicInfo` using the configured diploma aliases. For older responses without that object, it reads the aliases from `data.studentDegreeInfo`.

| Model feature | Source in `data.studentDegreeInfo` |
| --- | --- |
| `prior_total_reg_courses` | `TOTAL_REG_COURSES` |
| `prior_total_reg_credits` | `TOTAL_REG_CREDITS` |
| `prior_total_fail_courses` | `TOTAL_FAIL_COURSES` |
| `prior_total_fail_credits` | `TOTAL_FAIL_CREDITS` |
| `prior_registered_semesters` | `REG_TOTAL_SEMESTERS` |

Present degree fields take precedence over legacy supplements for the model counters. The failure credit ratio divides the two mapped credit counters and is unavailable for a missing input or zero denominator. The current university response supplies `TOTAL_REG_CREDITS` as the beginning-of-semester GPA credit count. By default, the projection adds the recommended plan's credits to this count. Explicit sourced GPA-credit overrides and registered-credit timing evidence remain supported, including corrections to a documented end-of-semester total.

## Course response fields and elective limits

`ATTEMPTS_COUNT` counts attempts before the target semester. The candidate's `attempt_number` is this count plus one. `LAST_FINISH_STATUS` and `LAST_FINAL_MARK` describe the prior attempt. An omitted mark, JSON null, blank text, or the string `"null"` is treated as an absent `LAST_FINAL_MARK`. A supplied mark must be finite and nonnegative, and zero counts as a recorded mark. The official status controls repeat classification. `FINAL_MARK` and `FINISH_STATUS` describe the target semester and are excluded from prior-attempt classification. The latest registration semester may equal the target. A `previous_course_statuses` supplement can provide a sourced pre-target status when the official prior status is missing.

`allowRegisterAllOptional` accepts `Y` or `N` and applies to university (`2`), faculty (`4`), and degree (`6`) electives. The limit is calculated separately for each `REQUIREMENT_ID` in the student's degree.

- With `N`, the limit is `max(0, CREDITS_COUNT - REQUIREMENT_PASSED_CREDITS)`.
- With `Y` and a positive remaining balance, a plan may go over that balance if one selected course can complete the group. Removing that course must leave the selected credits below the remaining balance. For 8 remaining credits and 3-credit courses, the plan may use 9 credits from the group. Once the group is complete, its limit is zero.

The provider still supplies `registration_policy` for the load profile, repeat limits, and policies for other requirement groups. The elective flag governs the three elective types. The older `allow_register_all_optional_confirmed` field is accepted for compatibility.

## Python imports

Use `src.api.app:create_app` as the Uvicorn factory. Use the canonical paths
below for new in-process integrations. The older paths still forward imports.
The Phase 7 audit found no executable consumers in this repository. Usage in
independently deployed Python clients remains unverified.

| Compatibility import | Canonical implementation |
|---|---|
| `src.api.validation` | `src.api.validators.common` |
| `src.api.student_adapter` | `src.api.adapters.student` |
| `src.api.courses_adapter` | `src.api.adapters.courses` and `src.api.validators.courses` |
| `src.api.history_adapter` | `src.api.adapters.history` |

## Artifact and evaluation requirements

Fresh model artifacts and history are rebuilt only from Stable raw data. A fresh
manifest records their actual hashes, categories, features and training metadata.
An explicit migration approval reference authorizes retaining the ranking policy;
it does not claim that old validation reports validate newly trained models.
Without that explicit reference, publication retains the unapproved ranking gate.

Projected cumulative GPA retains the standard additive formula without official
repeat replacement. Eligibility relies on validated provider flags and policies.
Actual outcomes are evaluation-only and must never enter target-semester features.
Operational capacity limits and institution-level quality approval remain separate.
