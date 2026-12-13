"""Temporal deployments must never tune or fit on the year being scored."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src import paths
from src.features.feature_contract import CATEGORICAL_FEATURES, CATEGORY_UNKNOWN, NUMERIC_FEATURES
from src.modeling import train_by_year as annual
from src.recommendation.two_stage_artifacts import validate_stage_metadata


@pytest.fixture
def history():
    parts = [year * 10 + term for year in range(2020, 2026) for term in (1, 2, 3)] * 2
    labels = [45] * 18 + [65] * 18
    return pd.DataFrame({
        **{name: np.arange(len(parts)) for name in NUMERIC_FEATURES},
        **{name: [str(part // 10) for part in parts] for name in CATEGORICAL_FEATURES},
        "part_id": parts, "final_mark": labels, "is_fail": np.less(labels, 50).astype(int),
    }).sample(frac=1, random_state=23)


@pytest.mark.parametrize("year,cutoff", [(2023, 20223), (2024, 20233)])
def test_annual_split_and_validation_levels(history, year, cutoff):
    train, test = annual.split_year(history, year)
    assert train.part_id.max() == cutoff
    assert set(test.part_id) == {year * 10 + i for i in (1, 2, 3)}
    assert len(test) == 6
    assert train.index.intersection(test.index).empty
    assert train.part_id.min() == 20201
    windows = annual.validation_windows(year)
    assert [window["valid_through"] for window in windows] == [cutoff - 10, cutoff]
    for window in windows:
        fold = annual.prepare_fold(train, window, annual.prepare_model_matrix)
        fit = history.loc[fold["fit_X"].index]
        valid = history.loc[fold["valid_X"].index]
        assert fit.part_id.max() < valid.part_id.min() <= valid.part_id.max() <= cutoff
        assert fold["valid_rows"] == 6
        np.testing.assert_array_equal(fold["fit_weight"], np.where(fit.part_id.lt(20221), .25, 1.))
        for column in CATEGORICAL_FEATURES:
            assert fold["valid_X"][column].eq(CATEGORY_UNKNOWN).all()


@pytest.mark.parametrize("missing", [20223, 20231, 20232, 20233])
def test_incomplete_splits_rejected(history, missing):
    with pytest.raises(ValueError, match="Incomplete"):
        annual.split_year(history.loc[history.part_id.ne(missing)], 2023)


@pytest.mark.parametrize("stage,feature_count", [("stage1", 31), ("stage2", 43)])
def test_fit_uses_only_training_rows_and_evaluates_only_holdout(
        history, stage, feature_count, monkeypatch, tmp_path):
    train, test = annual.split_year(history, 2024)
    calls = []

    def tune(folds, role):
        assert all(fold["valid_through"] <= 20233 for fold in folds)
        candidate = {"candidate": annual.training.PARAMETER_CANDIDATES[0],
                     "mean_primary_metric": .125, "mean_best_iteration": 3}
        return candidate, [candidate]

    class Model:
        def save_model(self, filename):
            Path(filename).write_bytes(b"synthetic model")

        def predict(self, matrix):
            assert matrix.index.equals(test.index)
            assert matrix.shape == (len(test), feature_count)
            for name in CATEGORICAL_FEATURES:
                assert matrix[name].eq(CATEGORY_UNKNOWN).all()
            return np.full(len(test), .5)

    def fit(matrix, target, weights, params, *, num_boost_round):
        assert matrix.index.equals(train.index)
        assert matrix.shape == (len(train), feature_count)
        assert num_boost_round == 3
        calls.append(params["objective"])
        label = "is_fail" if params["objective"] == "binary" else "final_mark"
        np.testing.assert_array_equal(target, train[label])
        np.testing.assert_array_equal(weights, annual.training_weights(train))
        return Model()

    monkeypatch.setattr(annual.training, "tune_model", tune)
    monkeypatch.setattr(annual.training, "train_one", fit)
    metadata, predictions = annual.fit_stage(stage, 2024, train, test, tmp_path / stage)
    assert validate_stage_metadata(stage, metadata)[0] == 20233
    assert metadata["course_history"]["test_history_cutoffs"] == {
        "20241": 20233, "20242": 20241, "20243": 20242,
    }
    assert calls == ["regression", "binary"]
    assert set(predictions) == {"grade", "fail"}
    assert len(metadata["artifact_sha256"]) == 3


def test_only_historical_deployments_and_no_overwrite(monkeypatch, tmp_path):
    for year in [2022, 2025, "../", "2024", True]:
        with pytest.raises(ValueError):
            paths.annual_model_dir(year, project_root=tmp_path)
    destination = paths.annual_model_dir(2023, project_root=tmp_path)
    assert destination == tmp_path / "models/by_year/2023"
    destination.mkdir(parents=True)
    monkeypatch.setattr(paths, "annual_model_dir", lambda year: destination)
    with pytest.raises(FileExistsError, match="overwrite"):
        annual.train_year(2023)
