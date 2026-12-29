"""
NIRIKSHAK AI — Analysis & Alert Schemas (Phase 4)

Pydantic models representing ML analysis orchestration, alert ranking,
and explainable lead inspection payloads.
"""

from typing import Any, Literal

from app.ml.evidence import BlindSpot, EvidenceLedger, EvidenceReason
from app.ml.explanation_models import AlertExplanation
from app.ml.sufficiency import Sufficiency
from pydantic import BaseModel, Field


class AnalysisSummary(BaseModel):
    """Execution summary returned after running ML analysis."""

    status: str = Field(..., description="'SUCCESS' or 'FAILED'")
    analyzed_at: str
    wallets_analyzed: int
    anomalies_detected: int
    critical_risk_leads: int
    high_risk_leads: int
    medium_risk_leads: int
    low_risk_leads: int
    model_type: str = "IsolationForest"
    analysis_duration_seconds: float
    output_files: dict[str, str]
    # Phase 9 extensions:
    clustering_enabled: bool = True
    cluster_count: int = 6
    clustered_wallets: int = 0
    silhouette_score_k6: float | None = None
    clustering_runtime_ms: float = 0.0


class AnalysisStatusResponse(BaseModel):
    """Status metadata for existing analysis results on disk."""

    has_analysis: bool
    analyzed_at: str | None = None
    wallets_analyzed: int = 0
    anomalies_detected: int = 0
    high_risk_leads: int = 0
    critical_risk_leads: int = 0
    model_type: str | None = None
    cluster_count: int | None = None


class AlertItem(BaseModel):
    """Concise representation of an investigative lead in the alert review queue."""

    alert_id: str = Field(
        ..., description="Deterministic unique identifier (e.g. ALT-0001-bc1qa0fa)"
    )
    rank: int = Field(
        ..., description="Global priority rank within the analyzed population"
    )
    wallet_address: str = Field(..., description="Target wallet address")
    risk_score: float = Field(
        ..., description="Prioritization risk score (0.0 to 100.0)"
    )
    confidence: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Separate evidence and detector confidence, if evaluated",
    )
    risk_level: str = Field(
        ..., description="Priority tier: 'CRITICAL', 'HIGH', 'MEDIUM', or 'LOW'"
    )
    anomaly_score: float = Field(
        ..., description="Normalized Isolation Forest anomaly score (0.0 to 1.0)"
    )
    anomaly_percentile: float = Field(
        ..., description="Percentile rank (0.0 to 100.0%)"
    )
    transaction_count: int
    total_volume: float
    unique_ip_count: int
    unique_country_count: int
    primary_reason: str
    pattern_name: str | None = None
    data_source: str | None = None


class AlertsListResponse(BaseModel):
    """Paginated or filtered list of ranked investigative leads."""

    total_leads: int
    filtered_count: int
    returned_count: int
    leads: list[AlertItem]
    limit: int = 50
    offset: int = 0
    data_source: str | None = None


class AlertProvenance(BaseModel):
    dataset_sha256: str = ""
    parser_version: str = ""
    model_version: str = ""
    model_file_sha256: str | None = None
    rule_versions: list[str] = Field(default_factory=list, max_length=16)
    run_id: str = ""
    run_at: str = ""
    data_source: str = ""


class FeatureMovement(BaseModel):
    feature: str
    previous: float
    current: float
    delta: float


class AlertChangeResponse(BaseModel):
    status: Literal["changed", "unchanged", "no_previous_run"]
    previous_run_id: str | None = None
    current_run_id: str | None = None
    previous_priority: float | None = None
    current_priority: float | None = None
    previous_tier: str | None = None
    current_tier: str | None = None
    feature_movements: list[FeatureMovement] = Field(default_factory=list, max_length=8)
    features_appeared: list[str] = Field(default_factory=list, max_length=8)
    features_disappeared: list[str] = Field(default_factory=list, max_length=8)
    evidence_appeared: list[str] = Field(default_factory=list, max_length=20)
    evidence_disappeared: list[str] = Field(default_factory=list, max_length=20)
    explanation: str | None = None


class AlertDetailResponse(BaseModel):
    """In-depth dossier for investigating a flagged wallet lead."""

    alert_id: str
    rank: int
    wallet_address: str
    risk_score: float
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    risk_level: str
    anomaly_score: float
    anomaly_percentile: float
    subscores: dict[str, float]
    reasons: list[EvidenceReason]
    feature_metrics: dict[str, Any]
    transaction_summary: dict[str, Any]
    network_summary: dict[str, Any]
    explanation: AlertExplanation = Field(default_factory=lambda: AlertExplanation(status="not_available"))
    evidence_ledger: EvidenceLedger = Field(default_factory=EvidenceLedger)
    sufficiency: Sufficiency = Field(default_factory=lambda: Sufficiency(
        score=0, label="LOW", components={}
    ))
    blind_spots: list[BlindSpot] = Field(default_factory=list, max_length=12)
    provenance: AlertProvenance = Field(default_factory=AlertProvenance)
    how_to_read_this: str = "investigative lead, not proof; correlation is not identity"
