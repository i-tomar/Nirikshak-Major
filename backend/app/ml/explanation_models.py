"""Lightweight response models for Phase 5 explanations."""

from pydantic import BaseModel, Field


class SignedContribution(BaseModel):
    feature: str
    value: float
    shap: float


class DeviationItem(BaseModel):
    feature: str
    value: float
    population_percentile: float = Field(ge=0, le=100)
    deviation_from_median: float


class AlertExplanation(BaseModel):
    status: str
    method: str | None = None
    base_value: float | None = None
    model_output: float | None = None
    all_shap_sum: float | None = None
    top_contributions: list[SignedContribution] = Field(default_factory=list, max_length=8)
    model_version: str | None = None
    model_file_sha256: str | None = None
    deviation_label: str = "deviation explanation"
    deviation_explanation: list[DeviationItem] = Field(default_factory=list, max_length=8)
