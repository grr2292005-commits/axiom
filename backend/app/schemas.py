from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class CampaignWeights(BaseModel):
    authority: float = 0.25
    service_relevance: float = 0.30
    company_fit: float = 0.20
    evidence_quality: float = 0.15
    contact_confidence: float = 0.10


class CampaignCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=160)
    description: str = ""
    offer_summary: str = ""
    target_industries: List[str] = Field(default_factory=list)
    target_role_keywords: List[str] = Field(default_factory=list)
    target_departments: List[str] = Field(default_factory=list)
    negative_role_keywords: List[str] = Field(default_factory=list)
    weights: CampaignWeights = Field(default_factory=CampaignWeights)
    is_default: bool = False


class CampaignUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    offer_summary: Optional[str] = None
    target_industries: Optional[List[str]] = None
    target_role_keywords: Optional[List[str]] = None
    target_departments: Optional[List[str]] = None
    negative_role_keywords: Optional[List[str]] = None
    weights: Optional[CampaignWeights] = None
    is_default: Optional[bool] = None


class CampaignOut(BaseModel):
    id: int
    name: str
    description: str
    offer_summary: str
    target_industries: List[str]
    target_role_keywords: List[str]
    target_departments: List[str]
    negative_role_keywords: List[str]
    weights_json: Dict[str, float]
    is_default: bool
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class ImportDomainsRequest(BaseModel):
    domains: List[str]
    batch_name: str = "Manual Import"
    campaign_id: Optional[int] = None
    run_search: bool = False


class SuppressionCreate(BaseModel):
    email: Optional[str] = None
    domain: Optional[str] = None
    reason: str = "opt_out_or_manual"


class LookupRequest(BaseModel):
    domain: str = Field(..., min_length=2, max_length=255)
    person_name: Optional[str] = Field(default=None, max_length=160)
    campaign_id: Optional[int] = None
    force_refresh: bool = False
    run_search: bool = False


class SystemStatusOut(BaseModel):
    database: str
    queue_mode: str
    crawler_default: str
    firecrawl_reachable: bool
    searxng_reachable: bool
    serper_configured: bool
    llm_enabled: bool
    llm_local_reachable: bool
    llm_model: str
    openrouter_configured: bool
    smtp_probe_enabled: bool
    pattern_min_support: int
    notes: List[str] = Field(default_factory=list)
    extras: Dict[str, Any] = Field(default_factory=dict)
