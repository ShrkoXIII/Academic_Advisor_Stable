"""Select the verified two-stage bundle for the target academic year."""
from threading import Lock

from src import paths
from .serving import validate_pareto_serving_policy
from .two_stage_artifacts import load_manifest_assets, read_artifact_json
from .two_stage_engine import TwoStagePlanRecommender


HISTORICAL_CUTOFFS = {year: (year - 1) * 10 + 3 for year in paths.ANNUAL_HOLDOUT_YEARS}


def load_annual_artifacts(year, *, project_root=paths.PROJECT_ROOT):
    directory = paths.annual_model_dir(year, project_root=project_root)
    manifest = read_artifact_json(directory / "manifest.json")
    cutoff = HISTORICAL_CUTOFFS[year]
    if manifest.get("holdout_year") != year or any(
        manifest["stages"][stage]["training_as_of_part"] != cutoff
        for stage in ("stage1", "stage2")
    ):
        raise ValueError("Both models must match the requested historical training cutoff.")
    artifacts = load_manifest_assets(
        manifest, project_root=project_root, shortlist_directory=directory / "stage1",
        stage2_directory=directory / "stage2", target_part=year * 10 + 1,
    )
    validate_pareto_serving_policy(artifacts)
    return artifacts


class AnnualModels:
    """Cache immutable assets per worker. Never change the live engine for a replay."""

    def __init__(self):
        self._loaded = {}
        self._lock = Lock()

    def select(self, target, base, manager):
        year = paths.academic_part(target) // 10
        if year not in HISTORICAL_CUTOFFS:
            if year < min(HISTORICAL_CUTOFFS):
                raise ValueError("There is no pre-target bundle for this year.")
            return base
        with self._lock:
            if year not in self._loaded:
                self._loaded[year] = load_annual_artifacts(year)
            artifacts = self._loaded[year]
        return TwoStagePlanRecommender.from_loaded_artifacts(artifacts, manager)
