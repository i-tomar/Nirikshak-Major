"""Read-only behavioral clustering endpoints."""

import re
from pathlib import Path

import polars as pl
from app.ml import clustering
from app.schemas.clustering import (
    ClusterDetailResponse,
    ClusterProfilesResponse,
    SimilarWalletsResponse,
    WalletClusterAssignment,
    WalletClusterDetailResponse,
)
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

router = APIRouter()
ENTITY_DIR = Path(__file__).resolve().parents[2] / "data" / "analysis"


class EntityProfile(BaseModel):
    entity_cluster_id: str
    cluster_size: int
    cluster_volume: float
    first_seen: str
    last_seen: str
    dominant_asn: str | None
    dominant_country: str | None
    time_span_seconds: int
    mean_anomaly_score: float | None


class EntityPage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[EntityProfile]


class EntityWallet(BaseModel):
    wallet_address: str
    entity_cluster_id: str
    profile: EntityProfile


class EntitySuggestion(BaseModel):
    entity_cluster_id: str
    similarity: float
    evidence_type: str


def _entities() -> tuple[pl.DataFrame, pl.DataFrame]:
    paths = (
        ENTITY_DIR / "entity_assignments.parquet",
        ENTITY_DIR / "entity_profiles.parquet",
    )
    if not all(path.exists() for path in paths):
        raise HTTPException(404, "Entity analysis not found")
    return pl.read_parquet(paths[0]), pl.read_parquet(paths[1])


@router.get("/entities", response_model=EntityPage)
def list_entities(
    limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0, le=1_000_000)
) -> EntityPage:
    """Page inferred common-input cluster profiles."""
    _, profiles_table = _entities()
    page = profiles_table.sort("entity_cluster_id").slice(offset, limit)
    return EntityPage(
        total=len(profiles_table),
        limit=limit,
        offset=offset,
        items=[EntityProfile.model_validate(row) for row in page.to_dicts()],
    )


@router.get("/entities/wallet/{wallet}", response_model=EntityWallet)
def entity_for_wallet(wallet: str) -> EntityWallet:
    """Look up a wallet's inferred common-input cluster."""
    address = wallet_address(wallet)
    assignments, profiles_table = _entities()
    match = assignments.filter(pl.col("wallet_address") == address)
    if match.is_empty():
        raise HTTPException(404, "Wallet not found")
    cluster_id = match["entity_cluster_id"][0]
    profile = profiles_table.filter(pl.col("entity_cluster_id") == cluster_id).row(
        0, named=True
    )
    return EntityWallet(
        wallet_address=address,
        entity_cluster_id=cluster_id,
        profile=EntityProfile.model_validate(profile),
    )


@router.get("/entities/{entity_id}/similar", response_model=list[EntitySuggestion])
def similar_entities(
    entity_id: str, top_n: int = Query(5, ge=1, le=50)
) -> list[EntitySuggestion]:
    """Return two-step seeded random-walk suggestions, labelled inferred."""
    if not re.fullmatch(r"ec-[0-9]{1,20}", entity_id):
        raise HTTPException(400, "Invalid entity identifier")
    assignments, _ = _entities()
    if entity_id not in assignments["entity_cluster_id"]:
        raise HTTPException(404, "Entity not found")
    return [
        EntitySuggestion.model_validate(item)
        for item in clustering.similar_entity_suggestions(
            entity_id, assignments, top_n=top_n
        )
    ]


@router.get("/entities/{entity_id}", response_model=EntityProfile)
def entity_detail(entity_id: str) -> EntityProfile:
    """Return one entity profile by its stable cluster ID."""
    if not re.fullmatch(r"ec-[0-9]{1,20}", entity_id):
        raise HTTPException(400, "Invalid entity identifier")
    _, profiles_table = _entities()
    match = profiles_table.filter(pl.col("entity_cluster_id") == entity_id)
    if match.is_empty():
        raise HTTPException(404, "Entity not found")
    return EntityProfile.model_validate(match.row(0, named=True))


def wallet_address(value: str) -> str:
    address = value.removeprefix("wallet:")
    if not re.fullmatch(r"[A-Za-z0-9]{5,128}", address):
        raise HTTPException(400, "Invalid wallet identifier")
    return address


@router.get("", response_model=ClusterProfilesResponse)
def profiles() -> ClusterProfilesResponse:
    try:
        return clustering.load_cluster_profiles()
    except FileNotFoundError as exc:
        raise HTTPException(404, "Cluster analysis not found") from exc


@router.get("/wallet/{wallet}", response_model=WalletClusterDetailResponse)
def wallet_detail(wallet: str) -> WalletClusterDetailResponse:
    address = wallet_address(wallet)
    profiles()
    result = clustering.get_wallet_cluster(address)
    if result is None:
        raise HTTPException(404, "Wallet not found")
    return result


@router.get("/similar/{wallet}", response_model=SimilarWalletsResponse)
def similar(wallet: str, top_n: int = Query(5, ge=1, le=50)) -> SimilarWalletsResponse:
    address = wallet_address(wallet)
    profiles()
    try:
        return clustering.find_similar_wallets(address, top_n)
    except KeyError as exc:
        raise HTTPException(404, "Wallet not found") from exc


@router.get("/{cluster_id}", response_model=ClusterDetailResponse)
def detail(
    cluster_id: int,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    sort_by: str = "distance",
) -> ClusterDetailResponse:
    groups = profiles().clusters
    if not 0 <= cluster_id < len(groups):
        raise HTTPException(404, "Cluster not found")
    order = {"distance": "distance_to_centroid", "address": "wallet_address"}.get(
        sort_by
    )
    if order is None:
        raise HTTPException(400, "Invalid sort_by")
    members = clustering.load_cluster_assignments().filter(
        pl.col("cluster_id") == cluster_id
    )
    page = members.sort(order).slice(offset, limit).to_dicts()
    return ClusterDetailResponse(
        cluster=groups[cluster_id],
        total_wallets=len(members),
        returned_count=len(page),
        offset=offset,
        limit=limit,
        wallets=[WalletClusterAssignment.model_validate(row) for row in page],
    )
