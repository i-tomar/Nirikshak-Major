"""
NIRIKSHAK AI — Analytical Dataset Statistics Router (Phase 3)

Provides fast analytical metrics via DuckDB over the normalized Parquet store.
"""

import polars as pl
from app.ml.analyzer import get_analysis_paths, has_analysis_data
from app.pipeline.storage import get_dataset_analytics_summary
from app.schemas.transaction import DatasetStatsResponse
from fastapi import APIRouter, status

router = APIRouter()


@router.get("/stats", response_model=DatasetStatsResponse, status_code=status.HTTP_200_OK)
def get_dataset_stats():
    """
    Return high-level analytical statistics computed by DuckDB over the normalized Parquet storage.
    Includes transaction volume, wallet counts, network observations, time range, and top entities.
    """
    summary = get_dataset_analytics_summary()
    data_source = None
    if has_analysis_data():
        leads = get_analysis_paths()["leads"]
        if "data_source" in pl.scan_parquet(leads).collect_schema().names():
            sources = (
                pl.scan_parquet(leads)
                .select(pl.col("data_source").drop_nulls().unique())
                .collect()
                .get_column("data_source")
                .to_list()
            )
            if len(sources) == 1:
                data_source = str(sources[0])
            elif sources:
                data_source = "mixed"
    return DatasetStatsResponse(**summary, data_source=data_source)
