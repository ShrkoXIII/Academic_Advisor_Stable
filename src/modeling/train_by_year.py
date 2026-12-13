"""Fit the two historical deployments with expanding, training-only validation.

Run `python -m src.modeling.train_by_year` once, or select a missing `--year`.
The original training features already roll course and student history forward
one semester at a time. Never use the base models' candidate selections, levels,
or 2025 test data for the earlier years.
"""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from src import paths
from src.features.feature_contract import (
    BASE_FEATURES, learn_category_levels, prepare_model_matrix, save_category_levels,
)
from src.features.frozen_history import file_sha256, previous_academic_part
from src.modeling import train_models as training
from src.modeling.build_artifact_manifest import assemble_manifest
from src.modeling.shortlist_features import prepare_course_matrix
from src.modeling.train_shortlist_models import write_json
from src.modeling.training_config import TARGET_FAIL, TARGET_GRADE, training_weights
from src.recommendation.ranking_policy import validate_ranking_policy
from src.recommendation.two_stage_artifacts import (
    artifact_relative_paths, load_manifest_assets, read_artifact_json, stage_feature_contract,
    verify_artifact_hash,
)


def split_year(frame, year):
    """Include the full training prefix and exactly the three holdout terms."""
    if year not in paths.ANNUAL_HOLDOUT_YEARS:
        raise ValueError("Unexpected holdout year.")
    start = year * 10 + 1
    train = frame.loc[frame.part_id.lt(start)]
    test = frame.loc[frame.part_id.between(start, start + 2)]
    if (train.empty or train.part_id.max() != previous_academic_part(start)
            or set(test.part_id) != set(range(start, start + 3))):
        raise ValueError("Incomplete annual split or invalid training cutoff.")
    return train, test


def validation_windows(year):
    """Shift the same two annual expanding folds strictly before the test year."""
    return [
        {"name": f"train_through_{valid - 1}_validate_{valid}",
         "train_through": (valid - 1) * 10 + 3,
         "valid_from": valid * 10 + 1, "valid_through": valid * 10 + 3}
        for valid in (year - 2, year - 1)
    ]


def prepare_fold(train, window, matrix):
    fit = train.loc[train.part_id.le(window["train_through"])]
    valid = train.loc[train.part_id.between(window["valid_from"], window["valid_through"])]
    if fit.empty or valid.empty or fit.part_id.max() >= valid.part_id.min():
        raise ValueError("Empty or overlapping validation fold.")
    levels = learn_category_levels(fit)
    fold = {**window, "fit_weight": training_weights(fit).to_numpy(dtype="float32")}
    for prefix, rows in (("fit", fit), ("valid", valid)):
        fold[f"{prefix}_X"] = matrix(rows, levels)
        fold[f"{prefix}_grade"] = rows[TARGET_GRADE].to_numpy(dtype="float64")
        fold[f"{prefix}_fail"] = rows[TARGET_FAIL].to_numpy(dtype="int64")
        fold[f"{prefix}_rows"] = len(rows)
    return fold


def fit_stage(stage, year, train, test, directory):
    directory.mkdir()
    matrix = prepare_course_matrix if stage == "stage1" else prepare_model_matrix
    windows = validation_windows(year)
    folds = [prepare_fold(train, window, matrix) for window in windows]
    levels = learn_category_levels(train)
    save_category_levels(levels, directory / "category_levels.json")
    train_x = matrix(train, levels)
    weights = training_weights(train).to_numpy(dtype="float32")
    cutoff = int(train.part_id.max())
    metadata = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "model_family": "LightGBM", "feature_contract": stage_feature_contract(stage),
        "training_as_of_part": cutoff, "holdout_year": year,
        "train_rows": len(train), "test_rows": len(test),
        "training_weight": {"before_2022": .25, "from_2022": 1., "applied_only_during_fit": True},
        "temporal_validation": windows,
        "course_history": {
            "training_walk_forward": True, "initial_history_cutoff": cutoff,
            "test_protocol": "sequential_roll_forward",
            "test_history_cutoffs": {str(part): previous_academic_part(part)
                                     for part in sorted(test.part_id.unique())},
        },
    }
    if stage == "stage2":
        logical = artifact_relative_paths(stage)
        metadata["artifacts"] = {
            "grade_model": logical["grade"], "fail_model": logical["fail"],
            "category_levels": logical["category_levels"],
            "model_metadata": paths.MODEL_METADATA_PATH.relative_to(paths.PROJECT_ROOT).as_posix(),
        }
        metadata["targets"] = {
            "grade_regressor": TARGET_GRADE, "fail_risk_classifier": "(final_mark < 50).astype(int)",
        }
    predictions = {}
    print(f"Holdout {year}, {stage}: {len(train):,} training rows through {cutoff}", flush=True)
    for role, name, target, objective, metric, evaluate, upper in (
        ("grade", "grade_regressor", TARGET_GRADE, "regression", "l1", training.regression_metrics, 100),
        ("fail", "fail_risk_classifier", TARGET_FAIL, "binary", "binary_logloss", training.classification_metrics, 1),
    ):
        best, candidates = training.tune_model(folds, role)
        params = {**training.shared_parameters(best["candidate"]), "objective": objective, "metric": metric}
        rounds = max(1, best["mean_best_iteration"])
        y = train[target].to_numpy(dtype="float64" if role == "grade" else "int64")
        model = training.train_one(train_x, y, weights, params, num_boost_round=rounds)
        model.save_model(str(directory / f"{name}.txt"))
        raw = model.predict(matrix(test, levels))
        if not np.isfinite(raw).all():
            raise ValueError("Non-finite holdout prediction.")
        predictions[role] = raw
        scores = evaluate(test[target], np.clip(raw, 0, upper))
        metadata[role if stage == "stage1" else name] = {
            "selected_candidate": best, "all_candidates": candidates,
            "parameters": params, "final_boost_rounds": rounds, f"test_{year}_metrics": scores,
        }
        print(f"Holdout {year}, {stage}, {role}: {scores}", flush=True)
    metadata["artifact_sha256"] = {p.name: file_sha256(p) for p in directory.iterdir()}
    return metadata, predictions


def train_year(year):
    """Publish only after source, manifest, and reloaded-prediction verification."""
    destination = paths.annual_model_dir(year)
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite an existing deployment for {year}.")
    root = paths.PROJECT_ROOT
    base = read_artifact_json(paths.TWO_STAGE_MANIFEST_PATH)
    validate_ranking_policy(base, require_approved=True)
    source_files = [
        paths.TEMPORAL_TRAIN_FEATURES_PATH, Path(__file__).resolve(),
        root / "src/modeling/train_models.py", root / "src/modeling/training_config.py",
        root / "src/features/feature_contract.py", root / "src/modeling/train_shortlist_models.py",
        root / "src/modeling/shortlist_features.py",
    ]
    evidence = {name: file_sha256(root / name) for name in (
        "src/modeling/training_config.py", "src/features/build_temporal_features.py", "src/grade_scale.py",
    )}
    signature = {p.relative_to(root).as_posix(): file_sha256(p) for p in source_files}
    frame = pd.read_parquet(paths.TEMPORAL_TRAIN_FEATURES_PATH,
                            columns=["part_id", TARGET_GRADE, TARGET_FAIL, *BASE_FEATURES],
                            filters=[("part_id", "<=", year * 10 + 3)])
    if (frame[[TARGET_GRADE, TARGET_FAIL, "part_id"]].isna().any().any()
            or not frame[TARGET_GRADE].between(0, 100).all()
            or not frame[TARGET_FAIL].eq(frame[TARGET_GRADE].lt(50)).all()):
        raise ValueError("Unfinalized or inconsistent training/holdout labels.")
    train, test = split_year(frame, year)
    destination.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(prefix=f".annual-{year}-", dir=destination.parent) as temp:
        bundle = Path(temp) / "bundle"
        bundle.mkdir()
        stage1, stage2 = bundle / "stage1", bundle / "stage2"
        official, expected2 = fit_stage("stage2", year, train, test, stage2)
        write_json(stage2 / "model_metadata.json", official)
        stage2_files = {f"stage2/{p.name}": p for p in stage2.iterdir()}
        short, expected1 = fit_stage("stage1", year, train, test, stage1)
        short["input_sha256"] = {**signature, **{k: file_sha256(p) for k, p in stage2_files.items()}}
        write_json(stage1 / "model_metadata.json", short)
        manifest = assemble_manifest(root, stage1, short, evidence, stage2_directory=stage2)
        # Preserve the exact existing ranking rule and approval evidence.
        for key in ("ranking_approval", "ranking_policy"):
            manifest[key] = deepcopy(base[key])
        manifest["holdout_year"] = year
        if manifest["grade_scale"] != base["grade_scale"]:
            raise ValueError("Grade scale differs from the active deployment.")
        for name, runtime in (("grade_regressor", "grade_model"), ("fail_risk_classifier", "fail_model")):
            (stage1 / f"{name}.txt").rename(stage1 / f"{runtime}.txt")
        write_json(bundle / "manifest.json", manifest)
        assets = load_manifest_assets(
            read_artifact_json(bundle / "manifest.json"), project_root=root,
            shortlist_directory=stage1, stage2_directory=stage2, target_part=year * 10 + 1,
        )
        for pair, matrix, expected in ((assets.stage1, prepare_course_matrix, expected1),
                                       (assets.stage2, prepare_model_matrix, expected2)):
            test_x = matrix(test, pair.category_levels)
            for role, model in (("grade", pair.grade_model), ("fail", pair.fail_model)):
                np.testing.assert_array_equal(model.predict(test_x), expected[role])
        for name, digest in {**evidence, **signature}.items():
            verify_artifact_hash(root / name, digest)
        for name, path in stage2_files.items():
            verify_artifact_hash(path, short["input_sha256"][name])
        if destination.exists():
            raise FileExistsError("Deployment appeared during validation.")
        bundle.rename(destination)
    print(f"Verified and published {year}: four models, {len(test):,} holdout rows.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, choices=paths.ANNUAL_HOLDOUT_YEARS)
    args = parser.parse_args()
    for holdout_year in ([args.year] if args.year else paths.ANNUAL_HOLDOUT_YEARS):
        train_year(holdout_year)
