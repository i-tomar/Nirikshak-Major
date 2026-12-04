"""
NIRIKSHAK AI — Model Evaluation & Explainability Router
Serves metrics, feature importance rankings, and confusion matrices for the ML evaluation dashboard.
"""

import json
import os
from pathlib import Path
from typing import Any, Literal

from app.ml.supervised import file_sha256
from fastapi import APIRouter
from pydantic import BaseModel, Field

router = APIRouter()

MODELS_DIR = Path(__file__).resolve().parent.parent.parent / "models"
DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"


class ModelFeatureImportance(BaseModel):
    name: str
    importance: float
    rank: int


class ModelFeaturesResponse(BaseModel):
    features: list[ModelFeatureImportance]


class MetricInterval(BaseModel):
    value: float | None
    ci95: tuple[float, float] | None


class CalibrationBin(BaseModel):
    lower: float
    upper: float
    count: int
    mean_probability: float | None
    mean_probability_ci95: tuple[float, float] | None
    observed_fraction: float | None
    observed_fraction_ci95: tuple[float, float] | None


class EvaluationTable(BaseModel):
    data_source: Literal["synthetic"]
    test_wallet_count: int
    test_positive_count: int
    metrics: dict[str, MetricInterval]
    calibration_bins: list[CalibrationBin] = Field(default_factory=list)
    validation_threshold: float | None = None


class EvaluationSeed(BaseModel):
    data_source: Literal["synthetic"]
    seed: int
    n_transactions: int
    test_positive_count: int
    tables: dict[str, EvaluationTable]


class EvaluationProfile(BaseModel):
    data_source: Literal["synthetic"]
    seeds: list[EvaluationSeed]
    mean_spread: dict[str, dict[str, float | None]]


class ModelMetricsResponse(BaseModel):
    status: Literal["evaluated"]
    data_source: Literal["synthetic"]
    methodology: str
    profiles: dict[str, EvaluationProfile]
    sparse: dict[str, Any]
    adversarial_transfer: dict[str, Any]
    label_shuffle: dict[str, Any]
    expansion_efficiency: dict[str, Any]
    reproducibility: dict[str, Any]
    scale: dict[str, Any]
    real_public: dict[str, Any]


class PendingEvaluation(BaseModel):
    status: Literal["not_evaluated"] = "not_evaluated"


class RealDataOverview(BaseModel):
    status: Literal["evaluated", "partial"]
    data_source: Literal["real_public"] = "real_public"
    datasets: dict[str, dict[str, Any]]


@router.get("/metrics", response_model=ModelMetricsResponse | PendingEvaluation)
def get_model_metrics() -> ModelMetricsResponse | PendingEvaluation:
    report = DATA_DIR / "analysis" / "evaluation_report.json"
    if not report.is_file():
        return PendingEvaluation()
    if report.stat().st_size > 5_000_000:
        raise ValueError("Evaluation report exceeds response bound")
    document = json.loads(report.read_text(encoding="utf-8"))
    forbidden = {"label", "labels", "ground_truth", "wallet", "wallet_address",
                 "address", "txid", "positive_wallets", "test_labels"}

    def check_aggregate(value: Any) -> None:
        if isinstance(value, dict):
            if any(key in forbidden for key in value):
                raise ValueError("Evaluation report contains row-level data")
            for child in value.values():
                check_aggregate(child)
        elif isinstance(value, list):
            for child in value:
                check_aggregate(child)

    check_aggregate(document)
    return ModelMetricsResponse.model_validate(document)


@router.get("/features", response_model=ModelFeaturesResponse)
def get_model_features() -> ModelFeaturesResponse:
    card = Path(os.environ.get("NIRIKSHAK_VERIFIED_MODEL_DIR",
                               str(MODELS_DIR / "phase3b"))) / "model_card.json"
    if not card.is_file():
        return ModelFeaturesResponse(features=[])
    metadata = json.loads(card.read_text(encoding="utf-8"))
    artifact = card.parent / "supervised_model.joblib"
    if not artifact.is_file() or file_sha256(artifact) != metadata.get("model_file_sha256"):
        raise ValueError("Supervised model hash mismatch")
    report = DATA_DIR / "analysis" / "feature_importance.json"
    if not report.is_file() or report.stat().st_size > 100_000:
        return ModelFeaturesResponse(features=[])
    measured = json.loads(report.read_text(encoding="utf-8"))
    if measured.get("model_file_sha256") != metadata["model_file_sha256"]:
        return ModelFeaturesResponse(features=[])
    allowed = set(metadata["features"])
    features = [item for item in measured.get("features", [])
                if item.get("name") in allowed]
    return ModelFeaturesResponse(features=features)



@router.get("/real-data", response_model=RealDataOverview | PendingEvaluation)
def get_real_data_results() -> RealDataOverview | PendingEvaluation:
    """Serve only bounded aggregate reports from the isolated public-label track."""
    reports: dict[str, dict[str, Any]] = {}
    allowed = {
        "status",
        "data_source",
        "dataset",
        "missing_files",
        "unit",
        "model",
        "feature_count",
        "source_rows",
        "excluded_cross_slice_rows",
        "splits",
        "comparison",
        "per_step",
        "per_family",
        "per_year",
        "early_test_steps_35_42",
        "late_test_steps_43_49",
        "late_recall_decline",
        "shap_sample_rows",
        "shap_top_features",
        "model_file_sha256",
        "data_sha256",
        "elapsed_seconds",
        "cumulative_process_peak_mib",
    }
    for name in ("elliptic", "bitcoinheist"):
        path = DATA_DIR / "analysis" / f"real_eval_{name}.json"
        if not path.is_file():
            continue
        if path.stat().st_size > 512_000:
            raise ValueError("Real-data result exceeds response bound")
        result = json.loads(path.read_text(encoding="utf-8"))
        if (
            not isinstance(result, dict)
            or result.get("data_source") != "real_public"
            or result.get("dataset") != name
            or result.get("status") not in {"evaluated", "not_available"}
        ):
            raise ValueError("Invalid real-data result")
        reports[name] = {key: value for key, value in result.items() if key in allowed}
    if not reports or all(
        report["status"] == "not_available" for report in reports.values()
    ):
        return PendingEvaluation()
    return RealDataOverview(
        status=(
            "evaluated"
            if len(reports) == 2
            and all(report["status"] == "evaluated" for report in reports.values())
            else "partial"
        ),
        datasets=reports,
    )
