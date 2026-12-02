"""Run the verified archived model bundle in the local Streamlit demo."""
from concurrent.futures import ThreadPoolExecutor

from src import paths
from src.api.adapters.student import adapt_student
from src.api.catalog import load_catalog
from src.api.service import ApiService
from src.evaluation.observed_plan import predict_observed_plan
from src.recommendation.history_update import FrozenHistoryManager
from src.recommendation.ranking import RankingStrategy
from src.recommendation.two_stage_artifacts import (
    DEMO_GAP_DEFINITION, UNAPPROVED_RANKING, load_manifest_assets, read_artifact_json,
)
from src.recommendation.two_stage_engine import TwoStagePlanRecommender


class DemoService(ApiService):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._scoring_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="advisor-demo")

    def submit_recommendation(self, request):
        return self._scoring_worker.submit(self.recommend, request)

    def score_observed(self, snapshot, courses, *, history_as_of_part):
        return self._scoring_worker.submit(
            predict_observed_plan, self.engine, snapshot, courses, history_as_of_part=history_as_of_part,
        ).result()

    def _refresh_history_manager(self):
        """Keep the demo on the verified base history."""

    def validate_student(self, request):
        return adapt_student(request, settings=self.settings, grade_scale=self.grade_scale, gap_at_target=True)


def load_demo_service():
    """Load both trained stages using the shared manifest and artifact validation."""
    manifest = read_artifact_json(paths.DEMO_MANIFEST_PATH)
    if (manifest.get("student_gap_definition") != DEMO_GAP_DEFINITION
            or manifest.get("ranking_approval") != UNAPPROVED_RANKING):
        raise ValueError("Incompatible evaluation bundle.")
    artifacts = load_manifest_assets(manifest, project_root=paths.PROJECT_ROOT,
                                     shortlist_directory=paths.DEMO_MODEL_DIR)
    engine = TwoStagePlanRecommender(
        artifacts, FrozenHistoryManager.load(),
        stage1_shortlist_strategy=RankingStrategy(stage="stage1", name="pareto"),
        final_ranking_strategy=RankingStrategy(stage="final", name="pareto"),
    )
    return DemoService(engine=engine, catalog=load_catalog(), grade_scale=artifacts.grade_scale)
